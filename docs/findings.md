# Findings (snapshot of 2026-10-25)

This is a frozen copy of the results of the pipeline run on 2026-10-25, for the
report. The pipeline rewrites the live versions in `outputs/qN_*/conclusion.md`
on every run, so those numbers will move as new data arrives.

Data: DE-LU day-ahead prices 2018-10-01 to 2026-10-25 (70,729 hours),
Energy-Charts public power, DWD temperature for six cities, public holidays.
"Recent" means 2025-10-26 to 2026-10-25. Hours are Berlin local time.

## Q1 - How do prices change by hour, weekday and season?

- **Hour of day (recent):** cheapest at 13:00 (50.8 EUR/MWh on average), most
  expensive at 19:00 (160.9 EUR/MWh). Solar power pushes midday prices down;
  the evening peak follows when solar fades while demand is still high.
- **Weekday (recent):** weekends are 27 % cheaper than weekdays (85.9 vs 117.8 EUR/MWh).
- **Season:** negative prices are a spring and summer phenomenon (5.5 % and
  4.7 % of hours, against 2.3 % in winter). The midday dip is deepest in spring.
- **Trend:** the share of negative-price hours rose from 2.4 % (2019) to 6.6 %
  (2025), and the mean daily spread (highest minus lowest hour) from 30 to
  124 EUR/MWh. The 2022 gas crisis (mean 235 EUR/MWh) dominates any average
  that pools all years.

![](figures/q1_hour_by_season.png)
![](figures/q1_heatmap_weekday_hour.png)
![](figures/q1_negative_share_by_year.png)
![](figures/q1_daily_spread_by_year.png)

## Q2 - How strongly does the renewable share move the price?

OLS of the hourly price on the renewable share of load, load and temperature,
with hour, weekday, holiday and year-month effects; Newey-West standard errors.

| Sample | Effect of +10 points renewable share | 95 % interval | R² |
|---|---|---|---|
| Since 2024-01 (24,649 h) | **−15.8 EUR/MWh** | −16.4 to −15.2 | 0.76 |
| 2018-10 to 2026-10 (70,680 h) | −16.3 EUR/MWh | −16.9 to −15.7 | 0.82 |

The two estimates are statistically indistinguishable, so the relationship has
been stable. In the recent period, 15.8 EUR/MWh is about 17 % of the average
price. Each extra GW of load goes with +1.9 EUR/MWh; in the alternative model,
each GW of residual load with +3.1 EUR/MWh.

**This is an association, not proof of cause.** The model leaves out
cross-border flows, fuel prices within a month, plant outages and the
forecasts that traders actually use. Temperature enters linearly although its
true effect is U-shaped.

![](figures/q2_price_by_renewable_share.png)
![](figures/q2_effect_renewable_share.png)

## Q3 - When is the best time to run flexible electricity use?

- The three cheapest hours (12:00-14:00) are also the three greenest. Across
  the day, mean price and renewable share correlate at r = −0.90.
- **Scenario:** a 1 MW load running 3 hours, normally from 18:00, may start up
  to 6 hours earlier or later, chosen each day from the day-ahead prices
  (known the day before). Over 363 days it costs on average 466 EUR at 18:00
  and 138 EUR at the best time: **328 EUR saved per run (70 %)**, 119,069 EUR
  over the year. The best start was 12:00 (6 h earlier) on 188 days and
  midnight (6 h later) on 93 days.
- Choosing the greenest start instead raises the renewable share of the run
  from 47 % to 90 %, at almost the same cost (145 EUR).

Limits: past prices with perfect knowledge of the auction result; network
charges and taxes ignored; assumes the load really can be moved.

![](figures/q3_cheapest_greenest_hours.png)
![](figures/q3_saving_by_start_hour.png)

## Q4 - Can I forecast tomorrow's prices better than a simple rule?

Forecast for every hour of day D, made at noon on D-1 with only the
information available then. Test set: the newest 8 weeks (2026-08-31 to
2026-10-25, 1,344 hours), never used in training (2023-01-01 onwards).

| Method | MAE (EUR/MWh) | RMSE (EUR/MWh) |
|---|---|---|
| Same hour last week | 63.4 | 84.1 |
| Gradient boosting | **47.5** | 60.7 |

Gradient boosting cuts the mean absolute error by 25 % and was better in 7
of 8 test weeks. Its errors are largest at 19:00. The main missing input is
wind, solar and load *forecasts* for day D (SMARD publishes day-ahead
generation forecasts); gas and CO2 prices are also missing.

![](figures/q4_forecast_vs_actual.png)
![](figures/q4_mae_by_hour.png)

## Q5 - Does the pipeline run reliably?

- **Freshness:** prices reach into tomorrow (as day-ahead prices should),
  power lags about 2 hours, DWD weather about 23 hours.
- **Completeness:** 100 % of hours in the last 30 days for prices, power and
  temperature (allowing for publication delays). The lowest month in the
  whole history is 99.73 %: two hours at the very start (2018-10-01 00:00 to
  01:00 Berlin time) that fell before the first UTC day of DWD data. The
  loader now keeps one extra day; a `--full` weather reload fills them.
- **Runs:** 6 runs so far, all successful except one run that was killed
  during testing; the pipeline recorded it as *abandoned* when the next run
  started. All 19 data-quality checks pass.
- With only one day of history, Q5 is a demonstration of the monitoring. It
  becomes a real answer once the daily schedule has run for some weeks.

![](figures/q5_completeness_by_month.png)
