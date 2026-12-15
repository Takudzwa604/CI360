# CI360 dbt project

[![dbt CI](https://github.com/Takudzwa604/CI360/actions/workflows/dbt-ci.yml/badge.svg)](https://github.com/Takudzwa604/CI360/actions/workflows/dbt-ci.yml)
[dbt docs: lineage graph, models, columns and tests](https://takudzwa604.github.io/CI360/)

The CI360 analytics layer, built as a [dbt](https://www.getdbt.com/) project on DuckDB:
staging models for the data cleaning, CRM marts for the metrics and segments the API
serves, a star schema with a type 2 segment history for analysis, and dbt tests that
validate every build.

This is the build step of CI360. It reads the customer and article CSVs from the
project root, and transactions from month-partitioned Parquet landed by
`../land_transactions.py`, into `ci360_dbt.duckdb`; `../push_metrics.py` then copies the tested results to MySQL,
and refuses to unless the last `dbt build` passed every test.

## Lineage

```
sources            staging              intermediate / marts
transactions/*   ─> stg_transactions ─┬─> marts/crm:  article_summary, monthly_revenue,
customers.csv    ─> stg_customers   ──┤               customer_metrics ─> customer_segments ─> exposure: CI360 API
articles.csv     ─> stg_articles    ──┤
                                      ├─> marts/core: fct_sales, dim_date, dim_articles, dim_customers
                                      └─> int_customer_month_state ─> dim_customer_segment_history
```

`transactions/*` is `../data/transactions/month=YYYY-MM-01/*.parquet`, written from
`transactions.csv` by `python ../land_transactions.py` (about 20 s; run it once before
the first build, and again whenever a new extract arrives).

The interactive version is published at **https://takudzwa604.github.io/CI360/** (built by CI from the synthetic sample, so model and column docs, tests and lineage are real; row counts are not). Locally, `dbt docs generate && dbt docs serve`.

| Layer | Model | What it does |
|---|---|---|
| Staging | `stg_transactions` | Typed on landing; price as DECIMAL(10,5) to match MySQL; duplicates kept (no quantity column) (incremental) |
| | `stg_customers` | Blank / "NULL" / non-numeric ages and postal codes become NULL; placeholder postal code flagged |
| | `stg_articles` | Leading-zero `article_id` cast to BIGINT; empty descriptions become NULL |
| Marts: CRM (`marts/crm`) | `article_summary` | Units, unique buyers and revenue per product |
| | `monthly_revenue` | Revenue per month |
| | `customer_metrics` | Lifetime value, counts, first/last purchase, recency, tenure, cohort |
| | `customer_segments` | Value + recency segment and expected 90-day spend per purchasing customer |
| Intermediate | `int_customer_month_state` | Each customer's spend to date and recency at every month-end (incremental) |
| Marts: core (`marts/core`) | `fct_sales` | Sales fact: one row per unit sold (31.8M), keyed to the three dimensions (incremental) |
| | `dim_customers` | One row per customer: age band, cohort, lifetime value, current segment |
| | `dim_articles` | One row per product, with readable attribute names |
| | `dim_date` | One row per calendar day: year, quarter, month, ISO week, weekend flag |
| | `dim_customer_segment_history` | Type 2 history: one row per period a customer spent in a segment |

The CRM marts are what `push_metrics.py` copies to MySQL for the API; they build in the
`main` schema exactly as before. The core layer builds in `main_core` and is for analysis
and BI tools: it does not change anything the API serves.

### Star schema

```
                 dim_date (date_day)
                        │
dim_customers ──── fct_sales ──── dim_articles
(customer_id)    sales_line_id    (article_id)
      │          date_day, customer_id, article_id,
      │          sales_channel, quantity, revenue
      │
dim_customer_segment_history (customer_id, valid_from, valid_to, is_current)
```

`relationships` tests check every one of the 31.8M fact rows against all three dimensions.

### Segment history (SCD type 2)

`customer_segments` only says where each customer is now. `dim_customer_segment_history`
says where they were at every month-end, so you can see movement: which High-Value Loyal
customers slipped to At-Risk, and when. Segments are evaluated with the **same rules**
(the `segment_case` macro in `macros/`, shared with `customer_segments`), consecutive
months in the same segment are collapsed into one row, and each row has `valid_from`,
`valid_to` (exclusive, NULL while current) and `previous_segment`.

The H&M data is a fixed two-year extract, so the history is rebuilt from the transactions
rather than captured over time with a dbt snapshot; on a live source the same table would
come from a snapshot of `customer_segments` taken after each refresh.

Example: which customers are At-Risk now but were once High-Value Loyal (the ones most
worth winning back)?

```sql
select distinct cur.customer_id
from main_core.dim_customer_segment_history as cur
inner join main_core.dim_customer_segment_history as past
    on past.customer_id = cur.customer_id and past.segment = 'High-Value Loyal'
where cur.is_current and cur.segment = 'At-Risk'
```

On the full data that is **16,666** customers. The table has 6.47M periods for the
1,361,697 buyers (about 4.8 each); the most common move is One-Time → At-Risk (1.56M).

## Tests

`dbt build` runs every model and then its tests; a failing test stops downstream models.

- **Generic:** `unique` and `not_null` on every key; `relationships` from all 31.8M
  transactions to customers and articles (no orphans), and from `fct_sales` to all three
  dimensions; `accepted_values` on sales channel, age band and segment.
- **dbt_utils** ([package](https://hub.getdbt.com/dbt-labs/dbt_utils/latest/), pinned in
  `package-lock.yml`):
  - `mutually_exclusive_ranges`: each customer's history periods tile time exactly, with
    no gaps and no overlaps
  - `expression_is_true`: a new history period always has a different segment from the
    previous one; a product never has more buyers than units sold; first purchase is
    never after last purchase; expected 90-day spend never exceeds lifetime value
  - `unique_combination_of_columns`: exactly one current history row per customer
  - `sequential_values`: `dim_date` has no missing days
  - `accepted_range`: ages 16–99, positive revenue, lifetime value and units sold
- **Custom** (`tests/`):
  - `assert_transactions_match_source`: row count equals transactions.csv (31,788,324)
  - `assert_revenue_reconciles`: transactions, article summary and monthly revenue agree exactly
  - `assert_every_purchaser_segmented`: every buyer has exactly one segment
  - `assert_no_future_purchases`: no negative recency or tenure
  - `assert_segment_history_matches_current`: every customer's current history row has
    the same segment as `customer_segments`, so the history and the API never disagree
- **Unit tests** (`_staging_unit_tests.yml`, `crm/_marts_unit_tests.yml`, `core/_core.yml`): small hand-written
  inputs with known answers, run before each model is built:
  - `segment_rules_at_every_boundary`: each segment rule at 29/30/31, 90/91 and 180/181 days
    and at the value thresholds; non-buyers excluded
  - `expected_spend_uses_at_least_90_days_of_tenure`: new customers are not over-extrapolated
  - `recency_is_measured_from_the_dataset_end`: recency counts back from the last date in
    the data, not from today
  - `customer_cleaning_rules`: blank / "NULL" / non-numeric ages and postal codes become NULL
  - `segment_history_collapses_unchanged_months`: unchanged months merge into one period,
    a change opens a new one, and only the last period is current
  - `month_state_carries_forward_incrementally`: on an incremental run, existing customers
    continue from their stored totals, new customers start fresh, and transactions already
    loaded are not counted twice

The boundary unit test caught a real bug: the rules used `< 30` days for High-Value Loyal
and `31–90` for Growth Potential, so a high-value customer last seen exactly 30 days before
the end date fell through to One-Time (1,240 customers). The rule is now `<= 30`.

## Contracts, access and freshness

- **Contracts.** The four CRM tables (`article_summary`, `monthly_revenue`,
  `customer_metrics`, `customer_segments`) are read by `push_metrics.py` and the API, so
  their columns and types are declared in `models/marts/crm/_marts.yml` with
  `contract: {enforced: true}`, plus `primary_key` and `not_null` constraints that DuckDB
  checks on insert. Changing a column without updating the contract fails the build:

  ```
  This model has an enforced contract that failed.
  | column_name | definition_type | contract_type | mismatch_reason    |
  | revenue     | DOUBLE          | DECIMAL(38,5) | data type mismatch |
  ```

- **Groups and access** (`models/_groups.yml`, `dbt_project.yml`): the CRM marts belong to
  the `crm` group and the star schema to `analytics`; both are `public`. Staging is
  `protected`, and `int_customer_month_state` is `private` to `analytics`, so only the star
  schema can build on it.

- **Source freshness.** `dbt source freshness` warns when the newest transaction is more
  than 8 days old (the Airflow refresh is weekly). The H&M file is a fixed extract ending
  2020-09-22, so here it always reports `WARN`; on a live feed it would flag a stalled
  load before a refresh republished stale numbers. It warns rather than errors, so it
  never blocks a build.

## Incremental models

The transaction path is incremental end to end: `stg_transactions` and the two largest
models, `fct_sales` (31.8M rows) and `int_customer_month_state` (23.9M customer-months).
A refresh only processes new months.

- **Whole months are replaced.** A pre-hook deletes the most recent month in the table
  (it may be partial: the data ends 2020-09-22), then the model appends everything after
  the latest date still there (`macros/incremental_months.sql`). The sales fact has no
  natural key (identical rows are separate units), so replacing whole days is safer than
  merging rows. For late-arriving data, `--vars "{reprocess_months: 3}"` reloads the last
  three months; `dbt build --full-refresh` rebuilds everything, e.g. after a rule change.
- **State is carried forward.** The month-state model starts each existing customer from
  their stored totals instead of re-reading their history. Spend is carried as an exact
  decimal and only rounded at the end, so the result is identical to a full rebuild.
- **The segment history stays a full rebuild,** but now reads the month-state table
  instead of 31.8M transactions (about 50 s, down from about 3 minutes). Making an SCD2
  table incremental means updating the previous current row, which is more complexity
  than 50 s justifies.
- **Proved equal to a full rebuild.** `ci/check_incremental.py` replays the data: a build
  as if it ended mid-month (`transactions_through`), then an incremental run with the
  rest, compared row for row with a from-scratch build (`EXCEPT ALL` both ways). It runs
  in CI on the sample, and passed on the full data:

  ```
  OK  stg_transactions:              31,788,324 rows, 0 differences
  OK  int_customer_month_state:      23,851,308 rows, 0 differences
  OK  fct_sales:                     31,788,324 rows, 0 differences
  OK  dim_customer_segment_history:  6,474,464 rows, 0 differences
  ```

| Build | Before | Now |
|---|---:|---:|
| Weekly refresh (`dbt build`) | 3.8 min | 1.6 min |
| `fct_sales` | ~80 s | 5 s |
| `int_customer_month_state` + history | ~3 min | ~1 min |
| From scratch (`--full-refresh`) | 3.8 min | 3.1 min |

### Incremental staging

A CSV can only be read whole, so `stg_transactions` used to re-read 3.5 GB on every run.
`../land_transactions.py` now lands it as Parquet, one folder per month
(`data/transactions/month=YYYY-MM-01/`, 0.42 GB in all, about 20 s), and the staging
model reads only the folders from the last stored month on:

- **Same month rule as the models downstream.** The input file replaces every month it
  contains, and the model replaces its last month, so a "month to date" extract or a
  late correction can be landed on its own.
- **A constant filter, so DuckDB skips folders.** The first month to reload is looked up
  when the model compiles (`reprocess_from_literal`), because DuckDB prunes Parquet
  partitions for a literal but not for a subquery. A refresh reads 1 of 25 files.
- **Checked like the rest.** `ci/check_incremental.py` compares `stg_transactions` with a
  full rebuild, and CI lands the sample through the same script.

Measured back to back on the same machine (15 Dec 2026, which ran slower overall than
the table above):

| Weekly refresh (`dbt build`) | CSV source | Parquet, incremental staging |
|---|---:|---:|
| `stg_transactions` | 20 s | 1.5 s |
| Whole build | 157 s | ~128 s |

`stg_customers` and `stg_articles` still read their CSVs whole: they are small (1.37M
and 105K rows) and have no date to partition on.

## CI

`.github/workflows/dbt-ci.yml` runs on every push and pull request that touches this folder:

1. **Lint** the SQL with sqlfluff (`.sqlfluff`: DuckDB dialect, lowercase keywords), then
   install dbt packages (`dbt deps`).
2. **Build** every model and run all data and unit tests on a small synthetic dataset
   (`ci/make_sample_data.py`, committed in `ci/sample_data/`), because the 3.5 GB H&M CSVs
   are not in the repo. The sample has the same columns and includes the edge cases:
   never-buyers, messy ages and postal codes, duplicates and customers on every segment
   boundary. It uses the separate `ci` target, so it never touches `ci360_dbt.duckdb`.
   The sample CSV is landed as Parquet first, so the landing script is tested too.
3. **Check the incremental models** against the full build (`ci/check_incremental.py`).
4. **Publish** the dbt docs site to GitHub Pages (on `main`).

## Run it

```bash
cd dbt_ci360
py -3.13 -m venv .venv                # dbt does not support Python 3.14 yet
.venv\Scripts\activate
pip install -r requirements-ci.txt    # dbt-duckdb + sqlfluff, pinned
dbt deps                              # dbt_utils, pinned in package-lock.yml
python ../land_transactions.py        # transactions.csv -> ../data/transactions (Parquet)
dbt build                             # models, data tests and unit tests, about 1.5 minutes
                                      # (~3 min the first time or with --full-refresh)
python ci/check_incremental.py --reference ci360_dbt.duckdb   # incremental == full rebuild
dbt source freshness                  # warns: the H&M extract ends 2020-09-22
sqlfluff lint models tests macros     # SQL style checks
dbt docs generate && dbt docs serve   # lineage graph (run dbt build again before pushing:
                                      # docs generate overwrites the results push checks)
```

## What stays outside dbt

- **Raw load into MySQL:** `resume_transactions_load.py` (row-by-row, resumable).
- **Push to MySQL:** `push_metrics.py` (checks `target/run_results.json` first).
- **Churn model:** `churn_pipeline.py`, `score_churn.py` (Python model training, not SQL).
- **`crm_customers`:** adds churn scores and revenue at risk to the pushed segments in MySQL (`build_crm_customers.py`).
