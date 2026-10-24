"""Q2: How strongly does the share of renewable power move the price?

OLS on hourly data:

    price = b * renewable_share/10 + c * load_GW + d * temperature
            + hour-of-day + weekday + national holiday + year-month effects + error

- ``renewable_share`` is "Renewable share of load" in percent, scaled so that
  ``b`` is the price change for a 10-percentage-point higher share.
- Year-month effects absorb slow changes the data does not contain, above all
  gas and CO2 prices (the 2022 crisis would otherwise dominate everything).
- Standard errors are Newey-West (HAC), robust to heteroscedasticity and to
  the autocorrelation of hourly data.
- An alternative model replaces share and load by residual load (load minus
  wind and solar), the other common way to describe the same mechanism.
  Residual load is not combined with share and load because it is almost a
  function of the two (collinear).

The estimates are associations, not causal effects.
"""

from __future__ import annotations

from datetime import datetime

import duckdb
import numpy as np
import pandas as pd
import statsmodels.formula.api as smf

from pipeline.analysis import cli_main, load_hourly, output_dir, save, write_conclusion
from pipeline.analysis import style
from pipeline.config import Config

CONTROLS = "C(hour_local) + C(weekday) + is_national_holiday + C(year_month)"
MODELS = {
    "share_load": f"price_eur_mwh ~ ren_share_10 + load_gw + temp_mean_c + {CONTROLS}",
    "residual_load": f"price_eur_mwh ~ residual_load_gw + temp_mean_c + {CONTROLS}",
}
KEY_TERMS = ["ren_share_10", "load_gw", "residual_load_gw", "temp_mean_c", "is_national_holiday[T.True]"]
# Width of the renewable-share bins for the descriptive chart, in percentage points.
BIN_WIDTH = 5


def prepare(df: pd.DataFrame) -> pd.DataFrame:
    """Add the scaled regressors and drop hours with any missing input."""
    out = df.dropna(subset=["price_eur_mwh", "renewable_share_load_pct", "load_mw", "residual_load_mw",
                            "temp_mean_c"]).copy()
    out["ren_share_10"] = out["renewable_share_load_pct"] / 10
    out["load_gw"] = out["load_mw"] / 1000
    out["residual_load_gw"] = out["residual_load_mw"] / 1000
    out["year_month"] = out["date_local"].dt.strftime("%Y-%m")
    return out


def fit(df: pd.DataFrame, formula: str, maxlags: int):
    """OLS with Newey-West standard errors."""
    return smf.ols(formula, data=df).fit(cov_type="HAC", cov_kwds={"maxlags": maxlags})


def tidy(res, model: str, sample: str) -> pd.DataFrame:
    """Coefficient table for the terms of interest (fixed effects are left out)."""
    ci = res.conf_int()
    terms = [t for t in KEY_TERMS if t in res.params.index]
    return pd.DataFrame({
        "model": model, "sample": sample, "term": terms, "coef": res.params[terms].values,
        "std_err": res.bse[terms].values, "ci_low": ci.loc[terms, 0].values, "ci_high": ci.loc[terms, 1].values,
        "p_value": res.pvalues[terms].values, "n_obs": int(res.nobs), "r2": res.rsquared,
    })


def compare_samples(all_row: pd.Series, recent_row: pd.Series) -> str:
    """One sentence comparing the two estimates, based on whether their intervals overlap."""
    overlap = all_row["ci_low"] <= recent_row["ci_high"] and recent_row["ci_low"] <= all_row["ci_high"]
    if overlap:
        return "the two estimates are statistically indistinguishable, so the relationship has been stable."
    bigger = "the whole period" if abs(all_row["coef"]) > abs(recent_row["coef"]) else "the recent period"
    return f"the intervals do not overlap; the association is stronger in {bigger}."


def chart_binned(df: pd.DataFrame, path, period: str) -> None:
    """Mean price per renewable-share bin (descriptive, no controls)."""
    bins = (df["renewable_share_load_pct"] // BIN_WIDTH * BIN_WIDTH).clip(upper=100)
    g = df.groupby(bins)["price_eur_mwh"].agg(["mean", "count"])
    g = g[g["count"] >= 50]
    fig, ax = style.new_figure()
    ax.plot(g.index + BIN_WIDTH / 2, g["mean"], color=style.SERIES[0], marker="o", markersize=5)
    ax.axhline(0, color=style.TEXT_2, linewidth=0.8)
    ax.set_xlabel("Renewable share of load (%), bins of 5 points (100 = 100 % or more)")
    ax.set_ylabel("Mean price (EUR/MWh)")
    style.finish(fig, path, "The greener the hour, the lower the price",
                 f"Mean day-ahead price by renewable share, {period}, no controls")


def chart_effects(coefs: pd.DataFrame, path) -> None:
    """Estimated effect of +10 points renewable share, per sample, with 95 % intervals."""
    c = coefs[(coefs["model"] == "share_load") & (coefs["term"] == "ren_share_10")].reset_index(drop=True)
    fig, ax = style.new_figure(8, 3)
    y = np.arange(len(c))
    ax.errorbar(c["coef"], y, xerr=[c["coef"] - c["ci_low"], c["ci_high"] - c["coef"]], fmt="o",
                color=style.SERIES[0], markersize=8, capsize=4, linewidth=2)
    for yi, row in zip(y, c.itertuples()):
        ax.annotate(f"{row.coef:.1f}", (row.coef, yi), xytext=(0, 10), textcoords="offset points",
                    ha="center", fontsize=9, color=style.TEXT)
    ax.set_yticks(y, [f"{s}\n(n = {n:,})" for s, n in zip(c["sample"], c["n_obs"])])
    ax.set_ylim(-0.7, len(c) - 0.3)
    ax.axvline(0, color=style.TEXT_2, linewidth=0.8)
    ax.set_xlabel("Change in price (EUR/MWh) for +10 points renewable share")
    ax.grid(axis="y", visible=False)
    style.finish(fig, path, "Each 10 extra points of renewable share go with a lower price",
                 "OLS with load, temperature, hour, weekday, holiday and month effects; 95 % Newey-West intervals")


def run(con: duckdb.DuckDBPyConnection, cfg: Config, now: datetime) -> str:
    out = output_dir(cfg, "q2_regression")
    data = prepare(load_hourly(con))
    recent_start = pd.Timestamp(cfg.analysis.regression_recent_start)
    samples = {
        f"all ({data['date_local'].min():%Y-%m} to {data['date_local'].max():%Y-%m})": data,
        f"since {recent_start:%Y-%m}": data[data["date_local"] >= recent_start],
    }
    tables, fits = [], {}
    for sample, df in samples.items():
        for model, formula in MODELS.items():
            res = fit(df, formula, cfg.analysis.hac_maxlags)
            fits[(model, sample)] = res
            tables.append(tidy(res, model, sample))
    coefs = pd.concat(tables, ignore_index=True)
    save(con, coefs, out, "q2_coefficients")
    with open(out / "q2_model_summaries.txt", "w", encoding="utf-8") as f:
        for (model, sample), res in fits.items():
            f.write(f"===== model={model} sample={sample} =====\n{res.summary()}\n\n")

    rec_sample = list(samples)[1]
    rec = samples[rec_sample]
    chart_binned(rec, out / "q2_price_by_renewable_share.png", rec_sample)
    chart_effects(coefs, out / "q2_effect_renewable_share.png")

    def term(model: str, sample: str, name: str) -> pd.Series:
        return coefs[(coefs["model"] == model) & (coefs["sample"] == sample) & (coefs["term"] == name)].iloc[0]

    all_sample = list(samples)[0]
    ra, rr = term("share_load", all_sample, "ren_share_10"), term("share_load", rec_sample, "ren_share_10")
    la, ta = term("share_load", rec_sample, "load_gw"), term("share_load", rec_sample, "temp_mean_c")
    res_l = term("residual_load", rec_sample, "residual_load_gw")
    mean_price = rec["price_eur_mwh"].mean()
    write_conclusion(out, "Q2 - How strongly does the share of renewable power move the price?", f"""
Model: OLS of the hourly day-ahead price on the renewable share of load, load and temperature, with
hour-of-day, weekday, national-holiday and year-month effects. Year-month effects take out slow
changes in fuel and CO2 prices that are not in the data. Standard errors are Newey-West (HAC,
{cfg.analysis.hac_maxlags} lags). Full results: `q2_coefficients.csv`, `q2_model_summaries.txt`.

**Main result.** Since {recent_start:%Y-%m}, an hour with a 10-percentage-point higher renewable share
has a price that is on average **{abs(rr['coef']):.1f} EUR/MWh {'lower' if rr['coef'] < 0 else 'higher'}**
(95 % interval {rr['ci_low']:.1f} to {rr['ci_high']:.1f}), with load, temperature, time of day,
weekday, holidays and the month held fixed. The mean price in that period was {mean_price:.0f} EUR/MWh,
so the change that goes with 10 points of share is about {100 * abs(rr['coef']) / mean_price:.0f} % of the average price.
Over the whole period the estimate is {ra['coef']:.1f} EUR/MWh ({ra['ci_low']:.1f} to {ra['ci_high']:.1f});
{compare_samples(ra, rr)} R-squared: {rr['r2']:.2f} (recent), {ra['r2']:.2f} (all).

**Other drivers (recent).** Each extra GW of load goes with {la['coef']:+.1f} EUR/MWh; each extra
degree Celsius with {ta['coef']:+.2f} EUR/MWh. In the alternative model, each GW of residual load
(load not covered by wind and solar) goes with {res_l['coef']:+.1f} EUR/MWh
({res_l['ci_low']:.1f} to {res_l['ci_high']:.1f}), which tells the same story from the other side.

**How to read this.** These are associations, not proof of cause. The mechanism is plausible (wind and
solar have near-zero running costs and push expensive plants out of the merit order), but the model
leaves out cross-border flows, fuel prices within a month, plant outages and the forecasts traders
actually use, and the renewable share itself depends partly on load. Temperature enters linearly,
although its true effect is U-shaped (heating and cooling). The descriptive chart
`q2_price_by_renewable_share.png` shows the raw relationship without controls; `q2_effect_renewable_share.png`
shows the estimates with their intervals.
""")
    return f"+10 pp renewable share: {rr['coef']:.1f} EUR/MWh (since {recent_start:%Y-%m}), {ra['coef']:.1f} (all)"


if __name__ == "__main__":
    cli_main(run)
