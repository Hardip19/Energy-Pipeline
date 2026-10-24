"""Tests for the analysis logic (Q1-Q5) on small synthetic data with known answers."""

from __future__ import annotations

from datetime import datetime

import numpy as np
import pandas as pd
import pytest

from pipeline.analysis.q1_price_patterns import daily_volatility, summarise
from pipeline.analysis.q2_regression import MODELS, compare_samples, fit, prepare
from pipeline.analysis.q3_best_hours import hourly_profile, shift_scenario
from pipeline.analysis.q4_forecast import build_features, split
from pipeline.analysis.q5_pipeline_health import completeness
from pipeline.clean import add_calendar, run_clean
from pipeline.runlog import Stage

from helpers import TRUE_EFFECT_PER_10PP, synthetic_market


def _hourly(start: str, hours: int, price, share=50.0) -> pd.DataFrame:
    """Minimal clean.hourly-like frame with calendar columns."""
    ts = pd.date_range(start, periods=hours, freq="h")
    df = pd.DataFrame({"ts_utc": ts, "price_eur_mwh": np.asarray(price, dtype=float),
                       "renewable_share_load_pct": np.broadcast_to(np.asarray(share, dtype=float), hours)})
    return add_calendar(df, "Europe/Berlin")


def test_q1_summary_and_volatility() -> None:
    df = _hourly("2024-01-01 23:00", 48, [-10, 10] * 24)      # two local days, alternating prices
    s = summarise(df, ["hour_local"])
    assert s["share_negative"].mean() == pytest.approx(0.5)
    v = daily_volatility(df, ["year"])
    assert v["mean_daily_spread"].iloc[0] == pytest.approx(20)


def test_q2_recovers_the_true_effect(con, cfg) -> None:
    synthetic_market(con, "2024-01-01 00:00", "2024-07-01 00:00", [s.id for s in cfg.dwd.stations])
    run_clean(con, cfg, Stage("c"))
    data = prepare(con.execute("SELECT * FROM clean.hourly").df())
    res = fit(data, MODELS["share_load"], cfg.analysis.hac_maxlags)
    assert res.params["ren_share_10"] == pytest.approx(TRUE_EFFECT_PER_10PP, abs=1.0)
    lo, hi = res.conf_int().loc["ren_share_10"]
    assert lo < TRUE_EFFECT_PER_10PP < hi


def test_q2_sample_comparison_text() -> None:
    a = pd.Series({"coef": -16.0, "ci_low": -17.0, "ci_high": -15.0})
    assert "indistinguishable" in compare_samples(a, pd.Series({"coef": -15.5, "ci_low": -16.5, "ci_high": -14.5}))
    assert "whole period" in compare_samples(a, pd.Series({"coef": -8.0, "ci_low": -9.0, "ci_high": -7.0}))


def test_q3_shift_finds_the_cheap_block() -> None:
    # Winter (UTC+1): local hour = UTC hour + 1. Price 100 except local 12:00-14:59 = 0.
    df = _hourly("2024-01-09 23:00", 24 * 4, 100.0)
    df.loc[df["hour_local"].isin([12, 13, 14]), "price_eur_mwh"] = 0.0
    daily = shift_scenario(df, baseline_hour=18, duration=3, max_shift=6, load_mw=2.0)
    assert len(daily) > 0
    assert (daily["baseline_cost_eur"] == 600).all()       # 3 h x 100 EUR/MWh x 2 MW
    assert (daily["best_offset_h"] == -6).all()            # 12:00 start
    assert (daily["saving_eur"] == 600).all()


def test_q3_profile_ranks() -> None:
    df = _hourly("2024-01-09 23:00", 48, np.tile(np.arange(24, 0, -1), 2), share=np.tile(np.arange(24), 2))
    prof = hourly_profile(df).set_index("hour_local")
    assert prof["price_rank"].idxmin() == 23 and prof["green_rank"].idxmin() == 23


def test_q4_features_do_not_see_the_future() -> None:
    rng = np.random.default_rng(0)
    df = _hourly("2024-01-01 00:00", 24 * 30, rng.normal(80, 20, 24 * 30))
    for col in ["wind_onshore_mw", "wind_offshore_mw", "solar_mw", "load_mw", "temp_mean_c"]:
        df[col] = rng.normal(1000, 100, len(df))
    df["is_national_holiday"], df["n_states_holiday"] = False, 0
    before = build_features(df).drop(columns=["target"])
    t = df["ts_utc"].iloc[24 * 20]
    changed = df.copy()
    # change everything that is unknown at noon the day before hour t: prices >= t-23h, actuals >= t-47h
    changed.loc[changed["ts_utc"] > t - pd.Timedelta(hours=24), "price_eur_mwh"] += 500
    for col in ["wind_onshore_mw", "solar_mw", "load_mw", "temp_mean_c"]:
        changed.loc[changed["ts_utc"] > t - pd.Timedelta(hours=48), col] += 500
    after = build_features(changed).drop(columns=["target"])
    pd.testing.assert_series_equal(before.loc[t], after.loc[t])


def test_q4_split_is_time_based() -> None:
    f = pd.DataFrame({"target": 1.0, "baseline": 1.0}, index=pd.date_range("2024-01-01", periods=24 * 70, freq="h"))
    train, test = split(f, pd.Timestamp("2024-01-01"), test_weeks=2)
    assert train.index.max() < test.index.min()
    assert len(test) == 24 * 14


def test_q5_completeness_respects_publication_delay(con, cfg) -> None:
    synthetic_market(con, "2024-01-01 00:00", "2024-01-11 00:00", [s.id for s in cfg.dwd.stations])
    run_clean(con, cfg, Stage("c"))
    con.execute("UPDATE clean.hourly SET temp_mean_c = NULL WHERE ts_utc >= '2024-01-10 12:00'")  # DWD not yet out
    now = datetime(2024, 1, 10, 23, 0)
    c = completeness(con, cfg, now).iloc[0]
    assert c["complete_temp_mean_c"] == 1.0          # the last 11 h are within the 48 h allowance
    con.execute("UPDATE clean.hourly SET temp_mean_c = NULL WHERE ts_utc = '2024-01-05 00:00'")
    assert completeness(con, cfg, now).iloc[0]["complete_temp_mean_c"] < 1.0
