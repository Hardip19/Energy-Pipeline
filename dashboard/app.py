"""Streamlit dashboard for the German electricity market pipeline.

Run from the repository root:  ``streamlit run dashboard/app.py``

The app only reads the database (``analysis.*`` and ``clean.hourly``). Each
query opens a short read-only connection and closes it again, so the daily
pipeline can still write to the file. Results are cached for a few minutes.
"""

from __future__ import annotations

import os
from pathlib import Path

import altair as alt
import duckdb
import pandas as pd
import streamlit as st

from pipeline.analysis.q3_best_hours import shift_scenario
from pipeline.config import load_config

ROOT = Path(__file__).resolve().parents[1]
CFG = load_config(ROOT / "config" / "settings.yaml")
# The environment variables let the tests point the app at a temporary database.
DB_PATH = Path(os.environ.get("ENERGY_PIPELINE_DB", ROOT / CFG.db_path))
OUTPUTS = Path(os.environ.get("ENERGY_PIPELINE_OUTPUTS", ROOT / CFG.analysis.output_dir))
CACHE_SECONDS = 300

# Validated reference palette (categorical slots in fixed order) and status colours.
SERIES = ["#2a78d6", "#eb6834", "#1baf7a", "#eda100"]
STATUS = {"success": "#0ca30c", "warning": "#fab219", "failed": "#d03b3b", "abandoned": "#ec835a", "skipped": "#a3a29b", "running": "#2a78d6"}
SEQ_BLUE = ["#cde2fb", "#9ec5f4", "#6da7ec", "#3987e5", "#256abf", "#184f95", "#0d366b"]
WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]

st.set_page_config(page_title="German Power Market", layout="wide")


@st.cache_data(ttl=CACHE_SECONDS, show_spinner=False)
def query(sql: str, params: tuple = ()) -> pd.DataFrame:
    """Run ``sql`` on a short-lived read-only connection."""
    con = duckdb.connect(str(DB_PATH), read_only=True)
    try:
        return con.execute(sql, list(params)).df()
    finally:
        con.close()


def conclusion(name: str) -> None:
    path = OUTPUTS / name / "conclusion.md"
    with st.expander("Written conclusion", expanded=False):
        st.markdown(path.read_text(encoding="utf-8") if path.exists() else "_Run the pipeline to create it._")


def line(df: pd.DataFrame, x: str, y: str, color: str, x_title: str, y_title: str, domain: list[str]) -> alt.Chart:
    """Multi-series line chart with a crosshair tooltip and the fixed series colours."""
    base = alt.Chart(df).encode(
        x=alt.X(x, title=x_title),
        y=alt.Y(y, title=y_title),
        color=alt.Color(color, title=None, scale=alt.Scale(domain=domain, range=SERIES[:len(domain)]),
                        legend=alt.Legend(orient="top")),
    )
    hover = alt.selection_point(fields=[x], nearest=True, on="pointerover", empty=False)
    lines = base.mark_line(strokeWidth=2)
    points = base.mark_point(size=60, filled=True).encode(
        opacity=alt.condition(hover, alt.value(1), alt.value(0)),
        tooltip=[alt.Tooltip(x, title=x_title), alt.Tooltip(color, title="Series"),
                 alt.Tooltip(y, title=y_title, format=".1f")],
    ).add_params(hover)
    rule = alt.Chart(df).mark_rule(color="#a3a29b").encode(x=x).transform_filter(hover)
    return (lines + points + rule).properties(height=340)


def bars(df: pd.DataFrame, x: str, y: str, x_title: str, y_title: str, color: str = SERIES[0],
         fmt: str = ".1f") -> alt.Chart:
    return alt.Chart(df).mark_bar(color=color, cornerRadiusTopLeft=3, cornerRadiusTopRight=3).encode(
        x=alt.X(x, title=x_title), y=alt.Y(y, title=y_title),
        tooltip=[alt.Tooltip(x, title=x_title), alt.Tooltip(y, title=y_title, format=fmt)],
    ).properties(height=300)


def tab_prices() -> None:
    by_hour = query("SELECT * FROM analysis.q1_by_hour WHERE period = 'recent' ORDER BY hour_local")
    by_year = query("SELECT * FROM analysis.q1_by_year ORDER BY year")
    c1, c2, c3 = st.columns(3)
    c1.metric("Cheapest hour (last 12 months)", f"{int(by_hour.loc[by_hour.mean_price.idxmin(), 'hour_local'])}:00",
              f"{by_hour.mean_price.min():.0f} EUR/MWh", delta_color="off")
    c2.metric("Most expensive hour", f"{int(by_hour.loc[by_hour.mean_price.idxmax(), 'hour_local'])}:00",
              f"{by_hour.mean_price.max():.0f} EUR/MWh", delta_color="off")
    c3.metric(f"Negative-price hours, {int(by_year.year.iloc[-1])} so far", f"{100 * by_year.share_negative.iloc[-1]:.1f} %")

    hs = query("SELECT * FROM analysis.q1_hour_season ORDER BY season, hour_local")
    hs["season"] = hs["season"].str.capitalize()
    st.subheader("Mean price by hour and season (last 12 months)")
    st.altair_chart(line(hs, "hour_local:Q", "mean_price:Q", "season:N", "Hour (Berlin time)", "EUR/MWh",
                         ["Winter", "Spring", "Summer", "Autumn"]), use_container_width=True)

    hw = query("SELECT * FROM analysis.q1_hour_weekday")
    hw["weekday_name"] = hw["weekday"].map(dict(enumerate(WEEKDAYS)))
    st.subheader("Mean price by weekday and hour (last 12 months)")
    st.altair_chart(alt.Chart(hw).mark_rect(stroke="#fcfcfb", strokeWidth=1).encode(
        x=alt.X("hour_local:O", title="Hour (Berlin time)"),
        y=alt.Y("weekday_name:N", sort=WEEKDAYS, title=None),
        color=alt.Color("mean_price:Q", title="EUR/MWh", scale=alt.Scale(range=SEQ_BLUE)),
        tooltip=[alt.Tooltip("weekday_name:N", title="Day"), alt.Tooltip("hour_local:O", title="Hour"),
                 alt.Tooltip("mean_price:Q", title="Mean price", format=".1f"),
                 alt.Tooltip("share_negative:Q", title="Negative hours", format=".1%")],
    ).properties(height=260), use_container_width=True)

    metric = st.radio("By year", ["mean_price", "mean_daily_spread", "share_negative"], horizontal=True,
                      format_func={"mean_price": "Mean price", "mean_daily_spread": "Daily spread",
                                   "share_negative": "Share of negative hours"}.get)
    st.altair_chart(bars(by_year.assign(year=by_year.year.astype(str)), "year:N", f"{metric}:Q", "Year",
                         metric.replace("_", " "), fmt=".1%" if metric == "share_negative" else ".1f"),
                    use_container_width=True)
    conclusion("q1_price_patterns")


def tab_renewables() -> None:
    years = query("SELECT min(year) AS a, max(year) AS b FROM clean.hourly").iloc[0]
    y0, y1 = st.slider("Years", int(years.a), int(years.b), (max(int(years.a), int(years.b) - 2), int(years.b)))
    binned = query(
        """SELECT least(floor(renewable_share_load_pct / 5) * 5, 100) + 2.5 AS share_bin,
                  avg(price_eur_mwh) AS mean_price, count(*) AS hours
           FROM clean.hourly WHERE year BETWEEN ? AND ? AND price_eur_mwh IS NOT NULL
             AND renewable_share_load_pct IS NOT NULL
           GROUP BY 1 HAVING count(*) >= 50 ORDER BY 1""", (y0, y1))
    st.subheader(f"Mean price by renewable share, {y0}-{y1} (no controls)")
    st.altair_chart(alt.Chart(binned).mark_line(point=alt.OverlayMarkDef(size=60), color=SERIES[0]).encode(
        x=alt.X("share_bin:Q", title="Renewable share of load (%)"),
        y=alt.Y("mean_price:Q", title="Mean price (EUR/MWh)"),
        tooltip=[alt.Tooltip("share_bin:Q", title="Share bin centre"), alt.Tooltip("mean_price:Q", format=".1f"),
                 alt.Tooltip("hours:Q", title="Hours")],
    ).properties(height=340), use_container_width=True)

    coefs = query("SELECT * FROM analysis.q2_coefficients")
    main = coefs[(coefs.model == "share_load") & (coefs.term == "ren_share_10")]
    cols = st.columns(len(main))
    for col, row in zip(cols, main.itertuples()):
        col.metric(f"+10 pp renewable share, {row.sample}", f"{row.coef:.1f} EUR/MWh",
                   f"95 % CI {row.ci_low:.1f} to {row.ci_high:.1f}", delta_color="off")
    st.caption("OLS with load, temperature, hour, weekday, holiday and year-month effects; Newey-West standard "
               "errors. An association, not proof of cause.")
    st.dataframe(coefs.round(3), hide_index=True, width="stretch")
    conclusion("q2_regression")


def tab_best_hours() -> None:
    prof = query("SELECT * FROM analysis.q3_hourly_profile ORDER BY hour_local")
    c1, c2 = st.columns(2)
    c1.subheader("Mean price by hour")
    c1.altair_chart(bars(prof, "hour_local:O", "mean_price:Q", "Hour (Berlin time)", "EUR/MWh"),
                    use_container_width=True)
    c2.subheader("Mean renewable share by hour")
    c2.altair_chart(bars(prof, "hour_local:O", "mean_renewable_share:Q", "Hour (Berlin time)", "%",
                         color=SERIES[2]), use_container_width=True)

    st.subheader("Try your own flexible load (last 12 months of prices)")
    a = CFG.analysis
    c1, c2, c3, c4 = st.columns(4)
    load = c1.number_input("Load (MW)", 0.1, 100.0, float(a.flex_load_mw), 0.1)
    duration = c2.slider("Duration (h)", 1, 8, a.flex_duration_hours)
    start = c3.slider("Usual start (h)", 0, 23, a.flex_baseline_start_hour)
    shift = c4.slider("Max shift (h)", 1, 12, a.flex_max_shift_hours)
    hourly = query(
        """SELECT ts_utc, date_local, hour_local, price_eur_mwh, renewable_share_load_pct FROM clean.hourly
           WHERE ts_utc > (SELECT max(ts_utc) FROM clean.hourly WHERE price_eur_mwh IS NOT NULL) - to_days(CAST(? AS INTEGER))
           ORDER BY ts_utc""", (a.recent_days,))
    daily = shift_scenario(hourly, start, duration, shift, load)
    if daily.empty:
        st.info("Not enough data for this scenario.")
    else:
        m1, m2, m3 = st.columns(3)
        m1.metric("Mean cost at usual time", f"{daily.baseline_cost_eur.mean():,.0f} EUR")
        m2.metric("Mean cost at best time", f"{daily.best_cost_eur.mean():,.0f} EUR")
        m3.metric("Saving", f"{daily.saving_eur.mean():,.0f} EUR per run",
                  f"{100 * daily.saving_eur.sum() / daily.baseline_cost_eur.sum():.0f} % - "
                  f"{daily.saving_eur.sum():,.0f} EUR over {len(daily)} days", delta_color="off")
        counts = daily.best_offset_h.value_counts().reindex(range(-shift, shift + 1), fill_value=0).reset_index()
        counts.columns = ["offset", "days"]
        st.altair_chart(bars(counts, "offset:O", "days:Q", "Best shift (h, negative = earlier)", "Days", fmt="d"),
                        use_container_width=True)
    st.caption("Computed on past day-ahead prices, which are known the day before. Not a promise about the future; "
               "network charges and taxes are ignored.")
    conclusion("q3_best_hours")


def tab_forecast() -> None:
    metrics = query("SELECT * FROM analysis.q4_metrics")
    pred = query("SELECT * FROM analysis.q4_predictions ORDER BY ts_utc")
    cols = st.columns(len(metrics))
    for col, row in zip(cols, metrics.itertuples()):
        col.metric(f"MAE, {row.method}", f"{row.mae:.1f} EUR/MWh", f"RMSE {row.rmse:.1f}", delta_color="off")
    st.caption(f"Test period {metrics.test_period.iloc[0]}: the newest weeks, never used for training. "
               "Forecast made at noon the day before, with only information available then.")
    days = st.slider("Days to show", 3, max(3, int(len(pred) / 24)), 14)
    last = pred[pred.ts_local > pred.ts_local.max() - pd.Timedelta(days=days)]
    long = last.melt(id_vars="ts_local", value_vars=["actual", "baseline", "model"], var_name="series",
                     value_name="price").replace({"series": {"actual": "Actual", "baseline": "Same hour last week",
                                                             "model": "Gradient boosting"}})
    st.altair_chart(line(long, "ts_local:T", "price:Q", "series:N", "Time (Berlin)", "EUR/MWh",
                         ["Actual", "Same hour last week", "Gradient boosting"]), use_container_width=True)
    by_hour = query("SELECT * FROM analysis.q4_mae_by_hour").melt(
        id_vars="hour_local", var_name="method", value_name="mae").replace(
        {"method": {"mae_baseline": "Same hour last week", "mae_model": "Gradient boosting"}})
    st.subheader("Mean absolute error by hour")
    st.altair_chart(alt.Chart(by_hour).mark_bar().encode(
        x=alt.X("hour_local:O", title="Hour (Berlin time)"), xOffset="method:N",
        y=alt.Y("mae:Q", title="MAE (EUR/MWh)"),
        color=alt.Color("method:N", title=None, scale=alt.Scale(domain=["Same hour last week", "Gradient boosting"],
                                                                range=[SERIES[1], SERIES[2]]),
                        legend=alt.Legend(orient="top")),
        tooltip=["hour_local", "method", alt.Tooltip("mae:Q", format=".1f")],
    ).properties(height=300), use_container_width=True)
    conclusion("q4_forecast")


def tab_health() -> None:
    fresh = query("SELECT * FROM analysis.q5_freshness")
    cols = st.columns(len(fresh))
    for col, row in zip(cols, fresh.itertuples()):
        col.metric(f"{row.source}: last load", f"{row.hours_since_last_load:.1f} h ago",
                   f"newest data {row.newest_data_utc:%Y-%m-%d %H:%M} UTC", delta_color="off")
    runs = query("""SELECT started_at, status, rows_loaded, round(epoch(finished_at - started_at) / 60, 1) AS minutes,
                           error_message FROM ops.run_log WHERE stage = 'run' ORDER BY started_at DESC LIMIT 60""")
    st.subheader("Runs")
    st.altair_chart(alt.Chart(runs).mark_bar(width=14).encode(
        x=alt.X("started_at:T", title="Start (UTC)"), y=alt.Y("minutes:Q", title="Duration (min)"),
        color=alt.Color("status:N", scale=alt.Scale(domain=list(STATUS), range=list(STATUS.values())),
                        legend=alt.Legend(orient="top", title=None)),
        tooltip=["started_at:T", "status:N", "minutes:Q", "rows_loaded:Q", "error_message:N"],
    ).properties(height=240), use_container_width=True)
    st.dataframe(runs, hide_index=True, width="stretch")

    monthly = query("SELECT * FROM analysis.q5_completeness_monthly ORDER BY period")
    long = monthly.melt(id_vars="period", value_vars=[c for c in monthly if c.startswith("complete_")],
                        var_name="dataset", value_name="share").replace({"dataset": {
                            "complete_price_eur_mwh": "Price", "complete_load_mw": "Power (load)",
                            "complete_temp_mean_c": "Temperature"}})
    long["share"] *= 100
    st.subheader("Completeness by month (%)")
    st.altair_chart(line(long, "period:T", "share:Q", "dataset:N", "Month", "% of hours with a value",
                         ["Price", "Power (load)", "Temperature"]), use_container_width=True)
    st.subheader("Latest data-quality checks")
    dq = query("SELECT status, check_name, table_name, detail FROM analysis.q5_latest_dq ORDER BY status, check_name")
    st.dataframe(dq, hide_index=True, width="stretch")
    conclusion("q5_pipeline_health")


def main() -> None:
    st.title("German day-ahead electricity market")
    try:
        span = query("SELECT min(date_local) AS a, max(date_local) AS b, count(*) AS n FROM clean.hourly").iloc[0]
    except duckdb.Error as exc:
        st.error(f"Cannot read {DB_PATH.name}: {exc}. Run `python -m pipeline.run` first; if it is running now, "
                 "wait until it finishes and reload.")
        st.stop()
    st.caption(f"DE-LU bidding zone, {span.a:%Y-%m-%d} to {span.b:%Y-%m-%d} ({span.n:,} hours). "
               "Sources: Energy-Charts (Fraunhofer ISE; prices CC BY 4.0 Bundesnetzagentur | SMARD.de), "
               "Deutscher Wetterdienst, holidays package.")
    tabs = st.tabs(["Price patterns", "Renewable share vs price", "Best hours", "Forecast vs actual",
                    "Pipeline health"])
    for tab, render in zip(tabs, [tab_prices, tab_renewables, tab_best_hours, tab_forecast, tab_health]):
        with tab:
            render()


main()
