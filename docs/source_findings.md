# Source findings (tested 2026-10-24)

Everything below was checked with real requests, not assumed.

## Energy-Charts (api.energy-charts.info)

| Topic | Finding |
|---|---|
| Generation unit | **MW**. The API docs (`/openapi.json`, endpoint `/public_power`) say: "Returns the public net electricity production in Megawatt (MW)". The response has no unit field, so the unit is in `config/settings.yaml`. |
| Share series | `Renewable share of load` and `Renewable share of generation` are **percent**. Observed 0–111; the share of load goes above 100 when renewables exceed domestic load. |
| Signed series | `Hydro pumped storage consumption` and `Cross border electricity trading` are negative for consumption and net export. |
| Price history | DE-LU prices start on **2018-10-01**. Earlier dates return HTTP 404 (the DE-LU zone did not exist before). |
| Price step | **60 min until 2025-09-30, 15 min from 2025-10-01.** Raw tables therefore key on the timestamp, not a fixed grid. |
| Power history | Available from at least 2015 at 15-minute steps, 21 series. |
| Daylight saving | Visible in the data: 2020-03-29 has 47 hourly prices; 2025-10-26 has 100 quarter-hours. Timestamps are unix seconds (UTC), so there are no ambiguous local times. |
| `end` parameter | Inclusive: `start=2026-10-20&end=2026-10-20` returns that whole day. |
| Tomorrow | Next-day prices are available once the day-ahead auction is published (2026-10-25 prices were available on 2026-10-24). |
| Window size | A full year in one request works for both endpoints (8,784 hourly prices for 2024; 35,136 power timestamps). |
| Rate limit | `/price` returns **HTTP 429 with `Retry-After`** (13–27 s) after 3–4 quick requests. At one request per 4 s about 1 in 10 was still rejected. `/public_power` was not limited at the same moment, so the limit looks per endpoint. No limit is documented. |
| Missing values | No nulls seen in the samples; the loader stores any null as SQL NULL. |
| License | DE-LU prices: CC BY 4.0 from Bundesnetzagentur / SMARD.de (stated in `license_info`). |

## DWD hourly air temperature (opendata.dwd.de)

| Topic | Finding |
|---|---|
| Folders | `recent/` has the last ~500 days (`stundenwerte_TU_<id>_akt.zip`, e.g. 2025-04-22 to 2026-10-23). `historical/` has quality-checked data up to 2025-12-31 (`stundenwerte_TU_<id>_<from>_<to>_hist.zip`). The two overlap, so both are kept in `raw.weather` with their own `source`. |
| File content | ZIP with metadata files plus one `produkt_tu_stunde_*.txt`: `;`-separated, columns `STATIONS_ID;MESS_DATUM;QN_9;TT_TU;RF_TU;eor`. |
| Time zone | `MESS_DATUM` (YYYYMMDDHH) is **UTC**. The station metadata says "Stundenwerte in UTC" for automatic stations since 1995/2001. Older analogue data is in MEZ, but it is before our start date. |
| Units | `TT_TU` air temperature in °C, `RF_TU` relative humidity in %. |
| Missing values | `-999`. Berlin-Tempelhof `recent/` had 37 of 13,200 rows with `-999`. Raw keeps the marker; cleaning will turn it into NULL. |
| Quality flag | `QN_9`: 3 for checked rows, 1 for the newest, not yet checked rows. |
| Station list | Fixed width in ISO-8859-1, but the dashed header line does **not** match the data columns. Parsed by whitespace instead. Its `bis_datum` is the last observation and is used for the stale filter. |
| Stale stations | e.g. 00954 UFS Deutsche Bucht last updated 2026-05-20. All six configured city stations were updated 2026-10-23. |

## SMARD fallback (smard.de)

Checked on real exports for October 2025 (prices DE-LU, generation, consumption)
and one power plant export (Heizkraftwerk Berlin-Mitte, 2018-2023).

| Topic | Finding |
|---|---|
| How to download | The download centre is a JavaScript app. Its "Download" button POSTs to `smard.de/nip-download-manager/nip/download/market-data` with module IDs from `smard.de/app/chart_configuration/market_data_configuration.json`, e.g. 8004169 = DE-LU price, 1004067 = wind onshore. Read from SMARD's own page script, so not guessed, but **not a documented API**. `scripts/download_smard.py` wraps it. |
| Firewall | SMARD's firewall can reject requests ("The requested URL was rejected", saved by the browser as `export.txt`). Keep to a few downloads at a time. |
| File format | CSV with `;`, UTF-8 with BOM, CRLF line endings. Header `Datum von;Datum bis;<series> [<unit>] <note>`. German numbers (`11.299,82`); `-` means missing. |
| File name | `<category>_<from yyyymmddHHMM>_<to>_<resolution>.csv`, e.g. `Gro_handelspreise_202510010000_202511010000_Viertelstunde.csv` (the "ss" in Großhandelspreise becomes `_`). |
| Time zone | **Berlin local time without offset.** On 2025-10-26 the rows 02:00-02:45 appear twice; only the order tells summer time (first) from winter time. October 2025 has 2,980 rows = 31 × 96 + 4. |
| Units | Market generation is **MWh per 15 min** (multiply by 4 for MW); the power plant export is **MW**. The loader reads the unit from each column header. |
| Agreement with Energy-Charts | Prices: all 2,980 quarter-hours identical (max difference 0.00 EUR/MWh). Wind onshore: correlation 1.0000, SMARD 0.4 % (74 MW) higher on average. So prices can be swapped between the sources; generation should not be mixed within one analysis. |
| Use in the pipeline | `ingest_smard` loads every CSV in `data/manual/` into `raw.smard`. Cleaning uses SMARD prices only for hours that Energy-Charts lacks (`price_source = 'smard'`), and the run then reports a warning. |
| Power plant data | Per plant (≥100 MW) by plant code, not by city; not needed for Q1-Q5. In the Berlin-Mitte example only one of three units had values. |

## Results of the first full backfill (2026-10-24)

Full run from 2018-10-01: 23 minutes, all stages `success`. The client hit
HTTP 429 28 times, and every one was retried successfully after `Retry-After`.

| Table | Rows | Range (UTC) | Notes |
|---|---|---|---|
| `raw.prices` | 98,812 | 2018-09-30 22:00 to 2026-10-25 22:45 | No gaps, no nulls. Steps: 61,368 × 60 min, then 37,443 × 15 min from 2025-09-30 22:00 UTC (= 2025-10-01 00:00 Berlin). Min −500 (auction floor), max 936.28 EUR/MWh. |
| `raw.power` | 5,987,798 | 2018-09-30 22:00 to 2026-10-24 18:15 | Continuous 15-min grid, no missing timestamps. **22 series, not 21**: `Nuclear` appears until 2023-05-07 (null from 2023-04-15, the nuclear exit). `Fossil coal-derived gas` is absent from some periods and null 2019-08-06 to 2022-12-31. Today's data is near real time and partial. |
| `raw.weather` | 460,656 | 2018-10-01 00:00 to 2026-10-23 23:00 | Every hour present for all 6 stations. `-999` counts are low (34–172 per file) except **Stuttgart historical: 1,955** (≈3 %). |

Second (incremental) run straight after: 46 s, rewrote 85,246 rows, and the
row counts were unchanged. That confirms the loads are idempotent.

Note: `rows_loaded` in `ops.run_log` counts rows **written** (inserted or
replaced), not net new rows.

### Consequences for stage 2 (cleaning)
- A series can be **absent** for a period (no rows) or **null**. Both must count as missing, not zero.
- Stuttgart's temperature gaps need a rule (drop the station for those hours, or use the mean of the other stations).
- Prices before 2025-10-01 are already hourly. The hourly mean of the 15-min values applies only after that date.
