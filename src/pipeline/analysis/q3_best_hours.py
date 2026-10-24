"""Q3: When is the best time to run flexible electricity use?

1. Profile by hour of day (recent window): mean price and mean renewable
   share, which give the cheapest and the greenest hours.
2. Load-shifting scenario on historical prices: a fixed load of
   ``flex_load_mw`` running ``flex_duration_hours`` hours normally starts at
   ``flex_baseline_start_hour`` (local time). Each day it may instead start up
   to ``flex_max_shift_hours`` earlier or later. The cheapest start is chosen
   with the day-ahead prices, which are known the day before, so the
   strategy could really be followed. The saving is baseline cost minus best
   cost. Shifts are counted in real hours on the UTC axis, so daylight-saving
   days are handled correctly.

Savings are computed from past prices and are no promise about the future.
"""

from __future__ import annotations

from datetime import datetime

import duckdb
import numpy as np
import pandas as pd

from pipeline.analysis import SEASON_ORDER, cli_main, load_hourly, output_dir, recent, save, write_conclusion
from pipeline.analysis import style
from pipeline.config import Config

P, S = "price_eur_mwh", "renewable_share_load_pct"
# Number of hours named as "cheapest" / "greenest".
TOP_N = 3


def hourly_profile(df: pd.DataFrame) -> pd.DataFrame:
    g = df.groupby("hour_local")
    prof = pd.DataFrame({"mean_price": g[P].mean(), "mean_renewable_share": g[S].mean(),
                         "share_negative": g[P].apply(lambda x: (x < 0).mean())}).reset_index()
    prof["price_rank"] = prof["mean_price"].rank().astype(int)                       # 1 = cheapest
    prof["green_rank"] = prof["mean_renewable_share"].rank(ascending=False).astype(int)  # 1 = greenest
    return prof


def shift_scenario(df: pd.DataFrame, baseline_hour: int, duration: int, max_shift: int,
                   load_mw: float) -> pd.DataFrame:
    """Per day: cost at the baseline start, and the cheapest / greenest start within the window."""
    s = df.set_index("ts_utc").sort_index().asfreq("h")
    block_cost = s[P].rolling(duration).sum().shift(-(duration - 1)) * load_mw   # block starting at t
    block_share = s[S].rolling(duration).mean().shift(-(duration - 1))
    starts = s[s["hour_local"] == baseline_hour].reset_index().drop_duplicates("date_local")
    offsets = np.arange(-max_shift, max_shift + 1)
    idx = pd.DatetimeIndex(starts["ts_utc"])
    costs = np.column_stack([block_cost.reindex(idx + pd.Timedelta(hours=int(k))).to_numpy() for k in offsets])
    shares = np.column_stack([block_share.reindex(idx + pd.Timedelta(hours=int(k))).to_numpy() for k in offsets])
    ok = ~np.isnan(costs).any(axis=1) & ~np.isnan(shares).any(axis=1)
    costs, shares, starts = costs[ok], shares[ok], starts[ok]
    base_col = max_shift   # offset 0
    best, green = costs.argmin(axis=1), shares.argmax(axis=1)
    rows = np.arange(len(costs))
    out = pd.DataFrame({
        "date_local": starts["date_local"].to_numpy(),
        "baseline_cost_eur": costs[:, base_col], "best_offset_h": offsets[best], "best_cost_eur": costs[rows, best],
        "baseline_share_pct": shares[:, base_col], "green_offset_h": offsets[green],
        "green_cost_eur": costs[rows, green], "green_share_pct": shares[rows, green],
    })
    out["saving_eur"] = out["baseline_cost_eur"] - out["best_cost_eur"]
    return out


def chart_profile(prof: pd.DataFrame, path, period: str) -> None:
    """Two panels with a shared hour axis (no dual axis): price on top, renewable share below."""
    fig, (a1, a2) = style.new_figure(8, 6, nrows=2, sharex=True)
    cheap = prof["price_rank"] <= TOP_N
    green = prof["green_rank"] <= TOP_N
    a1.bar(prof["hour_local"], prof["mean_price"], color=np.where(cheap, style.SERIES[0], "#b7d3f6"), width=0.8)
    a1.set_ylabel("Mean price (EUR/MWh)")
    a1.set_title(f"Price - darker bars: the {TOP_N} cheapest hours", fontsize=10, color=style.TEXT_2)
    a2.bar(prof["hour_local"], prof["mean_renewable_share"], color=np.where(green, style.SERIES[2], "#a9e2c9"), width=0.8)
    a2.set_ylabel("Renewable share of load (%)")
    a2.set_title(f"Renewable share - darker bars: the {TOP_N} greenest hours", fontsize=10, color=style.TEXT_2)
    a2.set_xticks(range(0, 24, 2))
    a2.set_xlabel("Hour of day (Berlin time)")
    for ax in (a1, a2):
        ax.grid(axis="x", visible=False)
    overlap = len(set(prof.loc[cheap, "hour_local"]) & set(prof.loc[green, "hour_local"]))
    title = "The cheapest hours are also the greenest" if overlap >= 2 else "Cheap hours and green hours differ"
    style.finish(fig, path, title, f"Mean by hour of day, {period}")


def chart_offsets(daily: pd.DataFrame, max_shift: int, baseline: int, path, period: str) -> None:
    counts = daily["best_offset_h"].value_counts().reindex(range(-max_shift, max_shift + 1), fill_value=0)
    fig, ax = style.new_figure(8, 4)
    bars = ax.bar(counts.index, counts.values, color=style.SERIES[0], width=0.7)
    ax.bar_label(bars, padding=2, fontsize=8, color=style.TEXT)
    ax.set_xticks(counts.index, [f"{k:+d}" if k else "0" for k in counts.index])
    ax.set_xlabel(f"Best shift in hours from the {baseline}:00 start (negative = earlier)")
    ax.set_ylabel("Number of days")
    ax.grid(axis="x", visible=False)
    top = int(counts.idxmax())
    direction = "earlier" if top < 0 else "later"
    title = ("Most days, keeping the usual start is best" if top == 0
             else f"Most often, the best start is {abs(top)} h {direction}")
    style.finish(fig, path, title,
                 f"Cheapest start within +/-{max_shift} h, per day, {period}")


def chart_by_start(by_start: pd.DataFrame, path, duration: int, max_shift: int, period: str) -> None:
    fig, ax = style.new_figure(8, 4)
    ax.bar(by_start["baseline_hour"], by_start["mean_saving_eur"], color=style.SERIES[0], width=0.7)
    ax.set_xticks(range(0, 24, 2))
    ax.set_xlabel("Usual start hour (Berlin time)")
    ax.set_ylabel("Mean saving per run (EUR)")
    ax.grid(axis="x", visible=False)
    best = int(by_start.loc[by_start["mean_saving_eur"].idxmax(), "baseline_hour"])
    style.finish(fig, path, f"Loads that usually start at {best}:00 gain the most from flexibility",
                 f"Mean saving per run of a 1 MW, {duration}-hour load when it may move up to +/-{max_shift} h, {period}")


def run(con: duckdb.DuckDBPyConnection, cfg: Config, now: datetime) -> str:
    a = cfg.analysis
    out = output_dir(cfg, "q3_best_hours")
    rec = recent(load_hourly(con), a.recent_days)
    rec = rec[rec[P].notna()]
    period = f"{rec['date_local'].min():%Y-%m-%d} to {rec['date_local'].max():%Y-%m-%d}"

    prof = hourly_profile(rec)
    by_season = pd.concat([hourly_profile(rec[rec["season"] == s]).assign(season=s) for s in SEASON_ORDER
                           if (rec["season"] == s).any()])
    daily = shift_scenario(rec, a.flex_baseline_start_hour, a.flex_duration_hours, a.flex_max_shift_hours, a.flex_load_mw)
    by_start = pd.DataFrame([
        {"baseline_hour": h, "mean_saving_eur": d["saving_eur"].mean(), "mean_baseline_cost_eur": d["baseline_cost_eur"].mean()}
        for h in range(24)
        for d in [shift_scenario(rec, h, a.flex_duration_hours, a.flex_max_shift_hours, a.flex_load_mw)]
    ])
    n_days = len(daily)
    summary = pd.DataFrame([{
        "period": period, "load_mw": a.flex_load_mw, "duration_h": a.flex_duration_hours,
        "baseline_start_hour": a.flex_baseline_start_hour, "max_shift_h": a.flex_max_shift_hours, "days": n_days,
        "mean_baseline_cost_eur": daily["baseline_cost_eur"].mean(), "mean_best_cost_eur": daily["best_cost_eur"].mean(),
        "mean_saving_eur": daily["saving_eur"].mean(),
        "saving_pct": 100 * daily["saving_eur"].sum() / daily["baseline_cost_eur"].sum(),
        "total_saving_eur": daily["saving_eur"].sum(),
        "share_days_moved": (daily["best_offset_h"] != 0).mean(),
        "mean_green_cost_eur": daily["green_cost_eur"].mean(),
        "mean_baseline_share_pct": daily["baseline_share_pct"].mean(),
        "mean_green_share_pct": daily["green_share_pct"].mean(),
    }])
    for name, table in [("q3_hourly_profile", prof), ("q3_hourly_profile_by_season", by_season),
                        ("q3_shift_daily", daily), ("q3_shift_summary", summary), ("q3_saving_by_start_hour", by_start)]:
        save(con, table, out, name)

    chart_profile(prof, out / "q3_cheapest_greenest_hours.png", period)
    chart_offsets(daily, a.flex_max_shift_hours, a.flex_baseline_start_hour, out / "q3_best_shift.png", period)
    chart_by_start(by_start, out / "q3_saving_by_start_hour.png", a.flex_duration_hours, a.flex_max_shift_hours, period)

    sm = summary.iloc[0]
    cheapest = ", ".join(f"{h}:00" for h in prof.nsmallest(TOP_N, "price_rank")["hour_local"])
    greenest = ", ".join(f"{h}:00" for h in prof.nsmallest(TOP_N, "green_rank")["hour_local"])
    priciest = ", ".join(f"{h}:00" for h in prof.nlargest(TOP_N, "price_rank")["hour_local"])
    top_offset = int(daily["best_offset_h"].mode().iloc[0])
    best_start = by_start.loc[by_start["mean_saving_eur"].idxmax()]
    corr = prof["mean_price"].corr(prof["mean_renewable_share"])
    write_conclusion(out, "Q3 - When is the best time to run flexible electricity use?", f"""
Window: {period}. Hours are Berlin local time.

**Cheapest and greenest hours.** The cheapest hours on average are {cheapest}; the greenest
(highest renewable share of load) are {greenest}. The most expensive are {priciest}. Across the 24 hours,
mean price and mean renewable share are strongly negatively correlated (r = {corr:.2f}): in today's
German market, cheap and green mostly coincide, because solar power drives both.

**Shifting a fixed load.** Scenario: {sm['load_mw']:g} MW for {sm['duration_h']} hours, normally started at
{sm['baseline_start_hour']}:00, may start up to {sm['max_shift_h']} hours earlier or later. The start is chosen
each day from the day-ahead prices, which are published the day before, so this could be done in practice.
Over {n_days} days, the run costs on average {sm['mean_baseline_cost_eur']:.0f} EUR at the usual time and
{sm['mean_best_cost_eur']:.0f} EUR at the best time: a saving of **{sm['mean_saving_eur']:.0f} EUR per run
({sm['saving_pct']:.0f} %)**, or {sm['total_saving_eur']:,.0f} EUR over the window. Moving paid off on
{100 * sm['share_days_moved']:.0f} % of days; the most frequent best shift was {top_offset:+d} h.
Choosing the greenest start instead raises the renewable share of the run from
{sm['mean_baseline_share_pct']:.0f} % to {sm['mean_green_share_pct']:.0f} % at an average cost of
{sm['mean_green_cost_eur']:.0f} EUR.

**Which loads gain most.** With the same rules, the saving depends on the usual start hour; it is largest
for loads that normally start at {int(best_start['baseline_hour'])}:00
({best_start['mean_saving_eur']:.0f} EUR per run), see `q3_saving_by_start_hour.png`.

**Limits.** Savings are computed on past prices with perfect knowledge of the next day's auction
result; they are not a promise about the future. The scenario ignores network charges and taxes,
which make up most of a retail bill and do not change by hour for most customers, and it assumes the
load can really be moved (no process or comfort constraints).
""")
    return f"cheapest {cheapest}; saving {sm['mean_saving_eur']:.0f} EUR/run ({sm['saving_pct']:.0f} %)"


if __name__ == "__main__":
    cli_main(run)
