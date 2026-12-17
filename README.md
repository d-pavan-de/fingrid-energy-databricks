# fingrid-energy-databricks

Finnish electricity data from the [Fingrid open-data API](https://data.fingrid.fi) on Databricks: a medallion lakehouse with an anomaly flag, an LLM daily summary, a published AI/BI dashboard and a Genie space.

Built on **Databricks Free Edition**, December 2026. It is a portfolio project and runs as a **manual batch**; scheduling is listed under [Next steps](#next-steps).

![Dashboard](docs/images/dashboard_full.png)

## Architecture

```mermaid
flowchart LR
    A[Fingrid REST API<br/>datasets 124, 74, 165] -->|ingest_fingrid.py<br/>monthly NDJSON| B[Unity Catalog Volume<br/>fingrid.bronze.landing]
    B -->|Auto Loader| C[bronze<br/>raw rows + file name]
    C --> D[silver<br/>UTC, 15-min grid, dedup,<br/>hourly + completeness flags]
    D --> E[gold<br/>hourly fact, trends + anomaly flag,<br/>daily summary, AI summary]
    E --> F[AI/BI dashboard]
    E --> G[Genie space]
```

| Layer | File | What it does |
|---|---|---|
| Ingestion | `ingestion/ingest_fingrid.py` | Calls the API month by month for consumption (124), production (74) and consumption forecast (165); 3 s between calls, retry on HTTP 429/5xx; writes one NDJSON file per dataset and month. Backfill from 1.5.2024: 96 files, 275,152 rows. |
| Setup | `notebooks/00_setup.ipynb` | Catalog `fingrid`, schemas `bronze` / `silver` / `gold`, Volumes for landing files and checkpoints. |
| Bronze | `notebooks/01_bronze_autoloader.ipynb` | Auto Loader reads the landing Volume incrementally; keeps the source file name and ingest time. |
| Silver | `notebooks/02_silver.ipynb` | UTC timestamps, alignment to a 15-minute grid, `row_number` dedup, hourly averages and completeness flags for gaps in the source. |
| Gold | `notebooks/03_gold.ipynb` | `fact_energy_hourly` (wide hourly fact: consumption, production, forecast, net import, forecast error); `energy_trends_hourly` (24 h and 7-day moving averages, day-over-day, week-over-week, z-score and `is_anomaly`); `energy_daily_summary` (daily totals and MAPE). Table and column comments, informational primary and foreign keys. |
| AI | `notebooks/04_ai_summary.ipynb` | `ai_query` (Llama 3.3 70B) writes a two-sentence summary per complete day into `energy_daily_ai_summary`. |
| Dashboard | `dashboards/*.lvdash.json` | AI/BI dashboard definition, kept in Git. |

## Design decisions

- **Anomaly flag:** an hour is flagged when |z| > 4 against the same local hour on the same day type (weekday or weekend) over the previous 14 days, with at least 10 days of history. The limit is a parameter (`Z_LIMIT`), not hard-coded.
- **Wide fact, no star schema:** the only dimension is time, so one hourly fact is simpler. A `dim_date` (weekday, Finnish holidays, season) would come first if the model grew.
- **Logic lives in gold:** the dashboard datasets and Genie only slice the gold tables, so both give the same answer.
- **The LLM writes words, SQL does the maths:** every number in the AI summary is calculated in SQL and passed to the model; the prompt forbids guessing causes. The numbers were checked against the gold tables.
- **Full days only:** daily views use days with at least 23 hours, so a partly loaded day never looks like a drop in consumption.

## Dashboard and Genie

| | |
|---|---|
| ![KPIs and consumption vs forecast](docs/images/dashboard_overview.png) | ![Net import and anomalies](docs/images/dashboard_net_import_anomalies.png) |
| ![AI summary](docs/images/dashboard_ai_summary.png) | ![Genie answer with SQL](docs/images/genie_question_sql.png) |

The **Genie space** covers the three gold tables, with instructions (including "never suggest causes; the data has no weather or price columns") and curated example queries. Genie found the join between the trends table and the fact table from the Unity Catalog foreign key. It was tested with plain-English questions, and its answers were checked against the gold tables and the dashboard.

## How to run

1. Get a free API key from the [Fingrid open-data portal](https://data.fingrid.fi).
2. Download the data:
   ```bash
   pip install -r requirements.txt
   export FINGRID_API_KEY=<your key>
   python ingestion/ingest_fingrid.py --start 2024-05-01
   ```
3. Run `notebooks/00_setup.ipynb` in Databricks, then upload the files to the landing Volume:
   ```bash
   databricks fs cp -r data/landing dbfs:/Volumes/fingrid/bronze/landing
   ```
4. Run notebooks `01` to `04` in order.
5. Import the dashboard from `dashboards/`, and create a Genie space on the gold tables.

## Next steps

- Daily ingestion with a **GitHub Actions** schedule, and a **Lakeflow Job** for notebooks 01 to 04.
- `ai_query` only for new days, to control token cost.
- Temperature data from the Finnish Meteorological Institute (FMI) to explain anomalies instead of guessing.
- A global date-range filter on the dashboard, and deployment with Databricks Asset Bundles.

## How it was built

I used **Claude Code** as a coding assistant for the code and SQL. The design decisions above are mine, and I can explain each of them.
