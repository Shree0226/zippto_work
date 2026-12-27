# ZIPPTO NIGHT OWL — India AI Open Round 2

**Question:** Are late-night orders making or losing money?

Zippto Night Owl is a data-led business intelligence case study analysing the economics, customer behaviour and free-delivery experiment behind a midnight-to-4 AM grocery delivery service.

## Live dashboard

Deploy the `frontend/` folder as a static site (Vercel: Framework Preset **Other**, Build Command empty, Output Directory `.`). The dashboard reads the verified JSON exports in `frontend/data/` and provides seven views: Executive Overview, Night vs Day, Profitability, Customer Insights, Experiment, Data Quality and the 12 Business Questions.

## Dashboard preview

![Zippto Night Owl executive dashboard](screenshots/overview.png)

![Profitability dashboard](screenshots/profitability.png)

## Key findings

- 316,981 delivered orders remain after cleaning.
- Post-launch night orders are 16.89% of delivered volume.
- Night repeat rate is 85.72% among customers who placed at least one night order.
- Fully loaded night contribution is **−₹25.62 per order**, versus **+₹94.88** during the day.
- Night variable contribution before fixed store costs is +₹45.87/order. The 16 night-enabled stores incur ₹2,097,600 across 912 store-nights (57 nights), including 16 zero-order store-nights.
- Free delivery increased night orders per assigned user from 0.6501 to 0.7467 (+14.85%; bootstrap 95% CI 10.15%–19.67%). This is an order-frequency result, not proof of incremental profit: free delivery lowers variable contribution/order.
- Hyderabad has the lowest city-level fully loaded night contribution per order (−₹56.49); Gurugram is close (−₹55.24).

## Technology

- Python, Pandas, NumPy, SciPy and Statsmodels for cleaning, analysis and experiment statistics.
- DuckDB SQL setup and 12 independently executable question queries.
- Static HTML, CSS and JavaScript dashboard with SVG charts. This no-build static frontend was selected to reduce deployment friction under the competition deadline; no live backend is required by the brief.
- ReportLab for PDF reporting.

## Repository structure

```text
analysis/                 Reproducible Python analysis pipeline
sql/                      SQL setup + q01.sql ... q12.sql
data/processed/            Sample cleaned output
data/exports/               JSON analytical exports
frontend/index.html         Static dashboard entry point
frontend/assets/            Dashboard CSS and JavaScript
frontend/data/               JSON files loaded by dashboard
reports/                    Business report and CFO memo PDFs
screenshots/                 Captures of the rendered dashboard
questions.md                 Competition's 12 business questions
README.md                    This file
```

## Run analysis locally

From the repository root:

```bash
python -m pip install -r requirements.txt
python analysis/build_analysis.py
```

The analysis reads the supplied CSV/JSON files in the repository root. If raw CSVs are absent, it extracts `source_data.zip` automatically. It writes JSON exports to `data/exports/` and `frontend/public/data/`, and writes SQL files to `sql/`. The script's SQL cross-check uses DuckDB; install dependencies from `requirements.txt` first.

## Run dashboard locally

From the repository root:

```bash
python -m http.server 8000 --directory frontend
```

Open `http://localhost:8000`.

## Deploy dashboard

1. Push this repository to a **public GitHub repository**.
2. In Vercel, import the repository.
3. Set Root Directory to `frontend`.
4. Framework Preset: `Other`.
5. Build Command: leave empty; Output Directory: `.`.
6. Deploy and test the public URL in an incognito browser. Confirm all seven navigation views and city filter work.

The dashboard is static and reads local JSON assets; no API server, credentials or authentication are required. Global controls are provided for city, hour band, week and experiment group; hour-band/week controls affect the operations and experiment views, while city and experiment controls apply to their relevant breakdowns.

## Analysis definitions

- Night = order placed from 00:00 through 03:59 IST. 04:00 is day.
- Launch = 28 September 2026, 00:00 IST.
- Delivered-order metrics exclude cancelled and refund event rows. Refund events are linked to their parent order using the `-R` suffix.
- Net revenue = 22% × (GMV − discount + linked refund GMV) + delivery fee.
- Variable contribution = net revenue − hour-specific rider cost − ₹7 packaging.
- Fully loaded night contribution also deducts ₹2,300 for every night-enabled store for every night since launch, including store-nights with zero orders.

## Important interpretation notes

The 85.72% repeat rate is conditional on customers who tried night delivery and is descriptive, not causal. The experiment's primary metric is night orders per assigned user, including users with zero night orders. The reported lift should be interpreted subject to assignment integrity and possible interference. The conversion-rate comparison is not statistically significant (p = 0.377). Do not equate order lift with profit lift.

## Deliverables

- `reports/Zippto_Night_Owl_Business_Report.pdf`
- `reports/Zippto_CFO_Memo.pdf`
- `docs/Walkthrough_20_Minutes.md`
- `sql/q01.sql` through `sql/q12.sql`

All numerical outputs are generated from the supplied competition dataset. Screenshots in the report are captured from the rendered dashboard, not concept mockups.
