"""Q4: Can I forecast tomorrow's hourly prices better than a simple rule?

Setting: the forecast for delivery day D is made at noon on D-1, the
deadline of the day-ahead auction. Only information available then may be
used:

- prices: all of D-1 is known (published at noon on D-2), so lags of 24 h
  and more are allowed;
- power and weather actuals: known up to about noon on D-1, so only lags of
  48 h and more are used (for 23:00 on D, 48 h back is 23:00 on D-2);
- the calendar (hour, weekday, month, holidays) is known in advance.

Baseline: "same hour last week" (lag 168 h). Model: gradient boosting
(scikit-learn ``HistGradientBoostingRegressor``) with absolute-error loss,
because MAE is the metric and price spikes should not dominate training.
Time-based split: the newest ``forecast_test_weeks`` weeks are the test set;
training uses the hours from ``forecast_train_start`` up to the test set.

Lags are counted in UTC hours, so on the two daylight-saving days per year
"24 h earlier" is one local hour off; this affects 2 of 365 days.
"""

from __future__ import annotations

from datetime import datetime

import duckdb
import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor

from pipeline.analysis import cli_main, load_hourly, output_dir, save, write_conclusion
from pipeline.analysis import style
from pipeline.config import Config

P = "price_eur_mwh"
PRICE_LAG_H, ACTUALS_LAG_H, WEEK_H = 24, 48, 168
ACTUALS = ["wind_onshore_mw", "wind_offshore_mw", "solar_mw", "load_mw", "renewable_share_load_pct", "temp_mean_c"]
CALENDAR = ["hour_local", "weekday", "month", "is_weekend", "is_national_holiday", "n_states_holiday"]
# Days of the test set shown in the forecast-vs-actual chart.
CHART_DAYS = 14


def build_features(df: pd.DataFrame) -> pd.DataFrame:
    """Feature table indexed by ts_utc; every feature uses only data known at noon on D-1."""
    s = df.set_index("ts_utc").sort_index().asfreq("h")
    price = s[P]
    f = pd.DataFrame(index=s.index)
    f["price_lag24"] = price.shift(PRICE_LAG_H)
    f["price_lag48"] = price.shift(2 * PRICE_LAG_H)
    f["price_lag168"] = price.shift(WEEK_H)
    prev_day = price.shift(PRICE_LAG_H).rolling(24, min_periods=20)
    f["price_prev24_mean"], f["price_prev24_min"], f["price_prev24_max"] = prev_day.mean(), prev_day.min(), prev_day.max()
    for col in ACTUALS:
        f[f"{col}_lag48"] = s[col].shift(ACTUALS_LAG_H)
    f["wind_total_mw_lag48"] = f["wind_onshore_mw_lag48"] + f["wind_offshore_mw_lag48"]
    for col in CALENDAR:
        f[col] = s[col].astype("float64")
    f["target"] = price
    f["baseline"] = price.shift(WEEK_H)
    return f


def split(features: pd.DataFrame, train_start: pd.Timestamp, test_weeks: int) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Time-based split: the newest ``test_weeks`` weeks with a known price are the test set."""
    known = features[features["target"].notna()]
    test_start = known.index.max() - pd.Timedelta(weeks=test_weeks) + pd.Timedelta(hours=1)
    train = known[(known.index >= train_start) & (known.index < test_start)]
    test = known[known.index >= test_start]
    return train, test.dropna(subset=["baseline"])


def metrics(y: pd.Series, pred: pd.Series) -> dict[str, float]:
    err = y - pred
    return {"mae": float(err.abs().mean()), "rmse": float(np.sqrt((err ** 2).mean())), "n_hours": int(len(err))}


def chart_actual_vs_forecast(pred: pd.DataFrame, path, model_wins: bool) -> None:
    last = pred[pred["ts_local"] > pred["ts_local"].max() - pd.Timedelta(days=CHART_DAYS)]
    fig, ax = style.new_figure(10, 4.5)
    for i, (col, label) in enumerate([("actual", "Actual"), ("baseline", "Same hour last week"),
                                      ("model", "Gradient boosting")]):
        ax.plot(last["ts_local"], last[col], color=style.SERIES[i], label=label,
                linewidth=2 if col != "baseline" else 1.5)
    ax.axhline(0, color=style.TEXT_2, linewidth=0.8)
    ax.set_ylabel("Price (EUR/MWh)")
    style.legend_above(ax, ncol=3)
    fig.autofmt_xdate()
    title = ("Gradient boosting tracks the price more closely than last week's prices" if model_wins
             else "Gradient boosting does not beat last week's prices")
    style.finish(fig, path, title,
                 f"Hourly day-ahead price, last {CHART_DAYS} days of the test set (Berlin time)")


def chart_mae_by_hour(by_hour: pd.DataFrame, path) -> None:
    fig, ax = style.new_figure(9, 4)
    w = 0.38
    ax.bar(by_hour["hour_local"] - w / 2, by_hour["mae_baseline"], width=w, color=style.SERIES[1],
           label="Same hour last week")
    ax.bar(by_hour["hour_local"] + w / 2, by_hour["mae_model"], width=w, color=style.SERIES[2], label="Gradient boosting")
    ax.set_xticks(range(0, 24, 2))
    ax.set_xlabel("Hour of day (Berlin time)")
    ax.set_ylabel("Mean absolute error (EUR/MWh)")
    ax.grid(axis="x", visible=False)
    style.legend_above(ax, ncol=2)
    worst = int(by_hour.loc[by_hour["mae_model"].idxmax(), "hour_local"])
    style.finish(fig, path, f"Forecast errors are largest around {worst}:00", "Test set, by hour of day")


def run(con: duckdb.DuckDBPyConnection, cfg: Config, now: datetime) -> str:
    a = cfg.analysis
    out = output_dir(cfg, "q4_forecast")
    hourly = load_hourly(con)
    features = build_features(hourly)
    train, test = split(features, pd.Timestamp(a.forecast_train_start), a.forecast_test_weeks)
    cols = [c for c in features.columns if c not in ("target", "baseline")]
    model = HistGradientBoostingRegressor(loss="absolute_error", max_iter=a.forecast_max_iter,
                                          learning_rate=a.forecast_learning_rate, random_state=a.random_seed)
    model.fit(train[cols], train["target"])

    local = hourly.set_index("ts_utc")[["ts_local", "hour_local"]]
    pred = pd.DataFrame({"actual": test["target"], "baseline": test["baseline"],
                         "model": model.predict(test[cols])}, index=test.index).join(local)
    pred.index.name = "ts_utc"
    pred = pred.reset_index()
    m_base, m_model = metrics(pred["actual"], pred["baseline"]), metrics(pred["actual"], pred["model"])
    skill = 1 - m_model["mae"] / m_base["mae"]
    test_period = f"{pred['ts_local'].min():%Y-%m-%d} to {pred['ts_local'].max():%Y-%m-%d}"
    summary = pd.DataFrame([
        {"method": "same hour last week", **m_base, "test_period": test_period},
        {"method": "gradient boosting", **m_model, "test_period": test_period},
    ])
    by_hour = pred.assign(e_b=(pred["actual"] - pred["baseline"]).abs(), e_m=(pred["actual"] - pred["model"]).abs()
                          ).groupby("hour_local").agg(mae_baseline=("e_b", "mean"), mae_model=("e_m", "mean")).reset_index()
    by_week = pred.assign(week=pred["ts_local"].dt.to_period("W").dt.start_time,
                          e_b=(pred["actual"] - pred["baseline"]).abs(), e_m=(pred["actual"] - pred["model"]).abs()
                          ).groupby("week").agg(mae_baseline=("e_b", "mean"), mae_model=("e_m", "mean")).reset_index()
    for name, table in [("q4_metrics", summary), ("q4_predictions", pred), ("q4_mae_by_hour", by_hour),
                        ("q4_mae_by_week", by_week)]:
        save(con, table, out, name)
    chart_actual_vs_forecast(pred, out / "q4_forecast_vs_actual.png", skill > 0)
    chart_mae_by_hour(by_hour, out / "q4_mae_by_hour.png")

    worst = by_hour.loc[by_hour["mae_model"].idxmax()]
    weeks_better = int((by_week["mae_model"] < by_week["mae_baseline"]).sum())
    verdict = ("beats" if skill > 0 else "does not beat")
    write_conclusion(out, "Q4 - Can I forecast tomorrow's hourly prices better than a simple rule?", f"""
Setup: forecast every hour of day D at noon on D-1 (the auction deadline), using only what is known then:
prices up to the end of D-1, power and weather actuals lagged by 48 h, and the calendar.
Training: {train.index.min():%Y-%m-%d} to {train.index.max():%Y-%m-%d} ({len(train):,} hours).
Test: the newest {a.forecast_test_weeks} weeks, {test_period} ({m_model['n_hours']:,} hours), never seen in training.

| Method | MAE (EUR/MWh) | RMSE (EUR/MWh) |
|---|---|---|
| Same hour last week | {m_base['mae']:.1f} | {m_base['rmse']:.1f} |
| Gradient boosting | {m_model['mae']:.1f} | {m_model['rmse']:.1f} |

**Result.** Gradient boosting **{verdict}** the simple rule: its mean absolute error is
{m_model['mae']:.1f} EUR/MWh against {m_base['mae']:.1f} EUR/MWh, a {100 * abs(skill):.0f} %
{'reduction' if skill > 0 else 'increase'}. It was better in {weeks_better} of {len(by_week)} test weeks
(`q4_mae_by_week.csv`). The largest model errors are at {int(worst['hour_local'])}:00
({worst['mae_model']:.1f} EUR/MWh); `q4_mae_by_hour.png` shows the error for every hour.

**Why it is not better still.** Real traders use wind, solar and load *forecasts* for day D; this model
only sees actuals from two days earlier, because forecasts are not in the pipeline. Adding SMARD's
day-ahead generation forecasts would be the most promising next step. Gas and CO2 prices are also missing.

Charts: `q4_forecast_vs_actual.png`, `q4_mae_by_hour.png`. Predictions: `q4_predictions.csv`.
""")
    return f"MAE model {m_model['mae']:.1f} vs baseline {m_base['mae']:.1f} EUR/MWh ({100 * skill:+.0f} % skill)"


if __name__ == "__main__":
    cli_main(run)
