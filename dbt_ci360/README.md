# CI360 dbt project

[![dbt CI](https://github.com/Takudzwa604/CI360/actions/workflows/dbt-ci.yml/badge.svg)](https://github.com/Takudzwa604/CI360/actions/workflows/dbt-ci.yml)
[dbt docs: lineage graph, models, columns and tests](https://takudzwa604.github.io/CI360/)

The CI360 analytics layer, built as a [dbt](https://www.getdbt.com/) project on DuckDB:
staging models for the data cleaning, marts for the metrics and segments, and dbt tests
that validate every build.

This is the build step of CI360. It reads the CSVs from the project root into
`ci360_dbt.duckdb`; `../push_metrics.py` then copies the tested results to MySQL,
and refuses to unless the last `dbt build` passed every test.

## Lineage

```
CSVs (sources)          staging                 marts
transactions.csv  ──>  stg_transactions  ──┬──> article_summary ──┐
customers.csv     ──>  stg_customers    ──┤──> monthly_revenue ──┤
articles.csv      ──>  stg_articles     ──┘──> customer_metrics ─┼──> exposure: CI360 API
                                                   └─> customer_segments ┘
```

The interactive version is published at **https://takudzwa604.github.io/CI360/** (built by CI from the synthetic sample, so model and column docs, tests and lineage are real; row counts are not). Locally, `dbt docs generate && dbt docs serve`.

| Layer | Model | What it does |
|---|---|---|
| Staging | `stg_transactions` | Typed on read; price as DECIMAL(10,5) to match MySQL; duplicates kept (no quantity column) |
| | `stg_customers` | Blank / "NULL" / non-numeric ages and postal codes become NULL; placeholder postal code flagged |
| | `stg_articles` | Leading-zero `article_id` cast to BIGINT; empty descriptions become NULL |
| Marts | `article_summary` | Units, unique buyers and revenue per product |
| | `monthly_revenue` | Revenue per month |
| | `customer_metrics` | Lifetime value, counts, first/last purchase, recency, tenure, cohort |
| | `customer_segments` | Value + recency segment and expected 90-day spend per purchasing customer |

## Tests

`dbt build` runs every model and then its tests; a failing test stops downstream models.

- **Generic:** `unique` and `not_null` on every key; `relationships` from all 31.8M
  transactions to customers and articles (no orphans); `accepted_values` on sales
  channel and segment.
- **Custom** (`tests/`):
  - `assert_transactions_match_source`: row count equals transactions.csv (31,788,324)
  - `assert_revenue_reconciles`: transactions, article summary and monthly revenue agree exactly
  - `assert_every_purchaser_segmented`: every buyer has exactly one segment
  - `assert_no_future_purchases`: no negative recency or tenure
- **Unit tests** (`_staging_unit_tests.yml`, `_marts_unit_tests.yml`): small hand-written
  inputs with known answers, run before each model is built:
  - `segment_rules_at_every_boundary`: each segment rule at 29/30/31, 90/91 and 180/181 days
    and at the value thresholds; non-buyers excluded
  - `expected_spend_uses_at_least_90_days_of_tenure`: new customers are not over-extrapolated
  - `recency_is_measured_from_the_dataset_end`: recency counts back from the last date in
    the data, not from today
  - `customer_cleaning_rules`: blank / "NULL" / non-numeric ages and postal codes become NULL

The boundary unit test caught a real bug: the rules used `< 30` days for High-Value Loyal
and `31–90` for Growth Potential, so a high-value customer last seen exactly 30 days before
the end date fell through to One-Time (1,240 customers). The rule is now `<= 30`.

## CI

`.github/workflows/dbt-ci.yml` runs on every push and pull request that touches this folder:

1. **Lint** the SQL with sqlfluff (`.sqlfluff`: DuckDB dialect, lowercase keywords).
2. **Build** every model and run all data and unit tests on a small synthetic dataset
   (`ci/make_sample_data.py`, committed in `ci/sample_data/`), because the 3.5 GB H&M CSVs
   are not in the repo. The sample has the same columns and includes the edge cases:
   never-buyers, messy ages and postal codes, duplicates and customers on every segment
   boundary. It uses the separate `ci` target, so it never touches `ci360_dbt.duckdb`.
3. **Publish** the dbt docs site to GitHub Pages (on `main`).

## Run it

```bash
cd dbt_ci360
py -3.13 -m venv .venv                # dbt does not support Python 3.14 yet
.venv\Scripts\activate
pip install -r requirements-ci.txt    # dbt-duckdb + sqlfluff, pinned
dbt build                             # models, data tests and unit tests, about a minute
sqlfluff lint models tests            # SQL style checks
dbt docs generate && dbt docs serve   # lineage graph (run dbt build again before pushing:
                                      # docs generate overwrites the results push checks)
```

## What stays outside dbt

- **Raw load into MySQL:** `resume_transactions_load.py` (row-by-row, resumable).
- **Push to MySQL:** `push_metrics.py` (checks `target/run_results.json` first).
- **Churn model:** `churn_pipeline.py`, `score_churn.py` (Python model training, not SQL).
- **`crm_customers`:** adds churn scores and revenue at risk to the pushed segments in MySQL (`build_crm_customers.py`).
