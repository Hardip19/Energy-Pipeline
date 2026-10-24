"""Q1: How do prices change by hour, weekday and season?

Measures: mean price (EUR/MWh), volatility and the share of hours with a
negative price. Volatility is the standard deviation of the 24 (23/25)
hourly prices within a local day, averaged over days; it describes how much
prices swing within a day, which is what flexible consumers care about.
"""

from __future__ import annotations

from datetime import datetime

import duckdb
import numpy as np
import pandas as pd

from pipeline.analysis import SEASON_ORDER, WEEKDAYS, cli_main, load_hourly, output_dir, recent, save, write_conclusion
from pipeline.analysis import style
from pipeline.config import Config

P = "price_eur_mwh"


def summarise(df: pd.DataFrame, by: list[str]) -> pd.DataFrame:
    """Mean, standard deviation, min/max and negative-hour share of the price per group."""
    g = df.groupby(by)[P]
    return pd.DataFrame({
        "mean_price": g.mean(), "std_price": g.std(), "min_price": g.min(), "max_price": g.max(),
        "share_negative": df.assign(neg=df[P] < 0).groupby(by)["neg"].mean(), "n_hours": g.count(),
    }).reset_index()


def daily_volatility(df: pd.DataFrame, by: list[str]) -> pd.DataFrame:
    """Mean within-day standard deviation and mean daily spread (max - min) per group."""
    daily = df.groupby(["date_local"] + by)[P].agg(day_std="std", day_min="min", day_max="max").reset_index()
    daily["day_spread"] = daily["day_max"] - daily["day_min"]
    return daily.groupby(by).agg(mean_daily_std=("day_std", "mean"),
                                 mean_daily_spread=("day_spread", "mean")).reset_index()


def chart_hour_by_season(prof: pd.DataFrame, path, period: str) -> None:
    fig, ax = style.new_figure()
    for i, season in enumerate(SEASON_ORDER):
        s = prof[prof["season"] == season]
        if s.empty:
            continue
        ax.plot(s["hour_local"], s["mean_price"], color=style.SERIES[i], label=season.capitalize())
        style.label_line_end(ax, s["hour_local"].iloc[-1], s["mean_price"].iloc[-1], season.capitalize(), style.SERIES[i])
    ax.set_xticks(range(0, 24, 3))
    ax.set_xlim(0, 25.5)
    ax.set_xlabel("Hour of day (Berlin time)")
    ax.set_ylabel("Mean price (EUR/MWh)")
    ax.axhline(0, color=style.TEXT_2, linewidth=0.8)
    style.legend_above(ax, ncol=4)
    style.finish(fig, path, "Prices dip at midday and peak in the evening",
                 f"Mean day-ahead price by hour and season, DE-LU, {period}")


def chart_heatmap(hw: pd.DataFrame, path, period: str) -> None:
    grid = hw.pivot(index="weekday", columns="hour_local", values="mean_price").reindex(range(7))
    lo, hi = np.nanmin(grid.values), np.nanmax(grid.values)
    if lo < 0:   # polarity matters: diverging around zero
        bound = max(abs(lo), abs(hi))
        cmap, vmin, vmax = style.DIVERGING, -bound, bound
    else:
        cmap, vmin, vmax = style.SEQUENTIAL, lo, hi
    fig, ax = style.new_figure(9, 3.8)
    im = ax.imshow(grid.values, aspect="auto", cmap=cmap, vmin=vmin, vmax=vmax)
    ax.grid(False)
    ax.set_yticks(range(7), WEEKDAYS)
    ax.set_xticks(range(0, 24, 2))
    ax.set_xlabel("Hour of day (Berlin time)")
    for spine in ax.spines.values():
        spine.set_visible(False)
    bar = fig.colorbar(im, ax=ax, fraction=0.03, pad=0.02)
    bar.set_label("Mean price (EUR/MWh)")
    bar.outline.set_visible(False)
    style.finish(fig, path, "Weekend middays are the cheapest hours of the week",
                 f"Mean day-ahead price by weekday and hour, DE-LU, {period}")


def chart_by_year(by_year: pd.DataFrame, column: str, ylabel: str, title: str, subtitle: str, path,
                  fmt: str = "{:.0f}") -> None:
    fig, ax = style.new_figure(8, 4)
    bars = ax.bar(by_year["year"].astype(str), by_year[column], color=style.SERIES[0], width=0.6)
    ax.bar_label(bars, labels=[fmt.format(v) for v in by_year[column]], padding=3, fontsize=9, color=style.TEXT)
    ax.set_ylabel(ylabel)
    ax.grid(axis="x", visible=False)
    style.finish(fig, path, title, subtitle)


def run(con: duckdb.DuckDBPyConnection, cfg: Config, now: datetime) -> str:
    out = output_dir(cfg, "q1_price_patterns")
    df = load_hourly(con, f"{P} IS NOT NULL")
    rec = recent(df, cfg.analysis.recent_days)
    period = f"{rec['date_local'].min():%Y-%m-%d} to {rec['date_local'].max():%Y-%m-%d}"

    by_hour = pd.concat([summarise(df, ["hour_local"]).assign(period="all"),
                         summarise(rec, ["hour_local"]).assign(period="recent")])
    by_weekday = pd.concat([summarise(df, ["weekday"]).assign(period="all"),
                            summarise(rec, ["weekday"]).assign(period="recent")])
    by_weekday["weekday_name"] = by_weekday["weekday"].map(dict(enumerate(WEEKDAYS)))
    by_season = summarise(df, ["season"]).merge(daily_volatility(df, ["season"]), on="season")
    by_year = summarise(df, ["year"]).merge(daily_volatility(df, ["year"]), on="year")
    hour_season = summarise(rec, ["season", "hour_local"])
    hour_weekday = summarise(rec, ["weekday", "hour_local"])
    for name, table in [("q1_by_hour", by_hour), ("q1_by_weekday", by_weekday), ("q1_by_season", by_season),
                        ("q1_by_year", by_year), ("q1_hour_season", hour_season), ("q1_hour_weekday", hour_weekday)]:
        save(con, table, out, name)

    # Charts by year show complete years only (8,000 of ~8,760 hours), unless there are none yet.
    full_years = by_year[by_year["n_hours"] >= 8000]
    if full_years.empty:
        full_years = by_year
    chart_hour_by_season(hour_season, out / "q1_hour_by_season.png", period)
    chart_heatmap(hour_weekday, out / "q1_heatmap_weekday_hour.png", period)
    chart_by_year(full_years.assign(pct=100 * full_years["share_negative"]), "pct", "Share of hours (%)",
                  "Negative prices have become far more common", "Share of hours with a negative day-ahead price, DE-LU",
                  out / "q1_negative_share_by_year.png", "{:.1f} %")
    chart_by_year(full_years, "mean_daily_spread", "EUR/MWh",
                  "Prices swing much more within a day than before 2021",
                  "Mean daily spread (highest minus lowest hourly price), DE-LU", out / "q1_daily_spread_by_year.png")
    chart_by_year(full_years, "mean_price", "EUR/MWh", "The 2022 energy crisis dominates the price level",
                  "Mean day-ahead price per year, DE-LU", out / "q1_mean_price_by_year.png")

    r = by_hour[by_hour["period"] == "recent"].set_index("hour_local")
    rw = by_weekday[by_weekday["period"] == "recent"].set_index("weekday")
    weekday_mean, weekend_mean = rw.loc[0:4, "mean_price"].mean(), rw.loc[5:6, "mean_price"].mean()
    ys = full_years.set_index("year")
    first_y, last_y = ys.index.min(), ys.index.max()
    seas = by_season.set_index("season")
    rec_neg = (rec[P] < 0).mean()
    write_conclusion(out, "Q1 - How do prices change by hour, weekday and season?", f"""
Data: hourly day-ahead prices for DE-LU, {df['date_local'].min():%Y-%m-%d} to {df['date_local'].max():%Y-%m-%d}
({len(df):,} hours). "Recent" means {period}. Hours are Berlin local time.

**Hour of day (recent).** The cheapest hour is {r['mean_price'].idxmin()}:00 at
{r['mean_price'].min():.1f} EUR/MWh on average, the most expensive is {r['mean_price'].idxmax()}:00 at
{r['mean_price'].max():.1f} EUR/MWh. The midday dip comes from solar power; the evening peak comes
when solar fades while demand is still high.

**Weekday (recent).** Weekdays average {weekday_mean:.1f} EUR/MWh, weekends {weekend_mean:.1f} EUR/MWh
({100 * (1 - weekend_mean / weekday_mean):.0f} % lower), because industry and offices use less power.

**Season (all years).** Mean price: winter {seas.loc['winter', 'mean_price']:.1f}, spring
{seas.loc['spring', 'mean_price']:.1f}, summer {seas.loc['summer', 'mean_price']:.1f}, autumn
{seas.loc['autumn', 'mean_price']:.1f} EUR/MWh. Negative prices are mostly a spring and summer
phenomenon (share of negative hours: spring {100 * seas.loc['spring', 'share_negative']:.1f} %,
summer {100 * seas.loc['summer', 'share_negative']:.1f} %, winter {100 * seas.loc['winter', 'share_negative']:.1f} %).

**Over the years.** The share of negative-price hours went from {100 * ys.loc[first_y, 'share_negative']:.1f} %
in {first_y} to {100 * ys.loc[last_y, 'share_negative']:.1f} % in {last_y}; in the recent window it is
{100 * rec_neg:.1f} %. The mean daily spread rose from {ys.loc[first_y, 'mean_daily_spread']:.0f} to
{ys.loc[last_y, 'mean_daily_spread']:.0f} EUR/MWh. The yearly mean price peaked in
{int(ys['mean_price'].idxmax())} at {ys['mean_price'].max():.0f} EUR/MWh (gas crisis), so results that
pool all years are pulled up by 2021-2023; the recent window is the better guide to today's pattern.

Charts: `q1_hour_by_season.png`, `q1_heatmap_weekday_hour.png`, `q1_negative_share_by_year.png`,
`q1_daily_spread_by_year.png`, `q1_mean_price_by_year.png`. Tables: `q1_*.csv`.
""")
    return (f"cheapest hour {r['mean_price'].idxmin()}:00, priciest {r['mean_price'].idxmax()}:00, "
            f"negative hours recent {100 * rec_neg:.1f} %")


if __name__ == "__main__":
    cli_main(run)
