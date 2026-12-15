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
transactions/*   ─> stg_transactions ─┬─> marts/crm:  article_summary, monthly_revenue ─────────> exposure: revenue_dashboard
customers.csv    ─> stg_customers   ──┤               customer_metrics ─> customer_segments ─> exposure: customer_crm
articles.csv     ─> stg_articles    ──┤               (customer_metrics also feeds revenue_dashboard)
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

## Snapshot: customer profile history

`snapshots/_snapshots.yml` defines `snap_customers`, a native dbt snapshot of the raw
customer profile: club status, fashion-news frequency, `FN`, `Active`, age and postal
code. Each extract overwrites these, so without the snapshot a change such as **leaving
the club or unsubscribing from fashion news** would be lost, and it is a CRM signal.
It uses the `check` strategy on every column (the extract has no `updated_at`), and a
customer missing from an extract gets their version closed (`hard_deletes: invalidate`).
It runs with every `dbt build` (weekly in Airflow): 16 s for the first run on 1.37M
customers, 8 s for a run with no changes.

**Why not snapshot segments?** A snapshot only records history from its first run.
`dim_customer_segment_history` rebuilds segments for every month back to 2018 from the
transactions, which a snapshot cannot. Snapshots are for what cannot be rebuilt.

**Keep `ci360_dbt.duckdb`.** Every model can be rebuilt from the source files; the
snapshot cannot. Back the file up instead of deleting it.

**Checked with changing extracts.** The H&M extract never changes, so on it every
customer has one version. `ci/check_snapshot.py` replays three extracts of the sample
into a throwaway database: as is, then one where a customer leaves the club, another
changes news frequency, one is missing and one is new, then the same again. It checks
that exactly the right versions are opened and closed and that the repeat adds nothing.
It fails if deleted customers are not closed (`hard_deletes: ignore`). Tests on the
snapshot: no overlapping versions per customer, at most one current version each.

## Semantic layer (metrics)

`models/semantic/` describes the star schema to [MetricFlow](https://docs.getdbt.com/docs/build/about-metricflow),
so each metric is defined once and can be sliced by any dimension reachable through a join,
instead of being re-written in every query, mart and dashboard.

| Semantic model | Built on | Gives |
|---|---|---|
| `sales` | `fct_sales` | Measures: revenue, units sold, purchasing customers; `sales_channel` |
| `customers` | `dim_customers` | Measures: new customers, lifetime value; age band, current segment |
| `articles` | `dim_articles` | Product group, index group, garment group (revenue mix only) |
| `customer_segment_history` | `dim_customer_segment_history` | `segment` **at the time of each sale** (type 2 join on the validity window) |

The time spine is `dim_date`. Metrics (`models/semantic/_metrics.yml`):

| Revenue | Customers |
|---|---|
| `revenue`, `units_sold`, `average_unit_price` | `purchasing_customers`, `revenue_per_customer` |
| `online_revenue`, `online_revenue_share` | `new_customers` (by first purchase) |
| `revenue_mom_growth` (offset 1 month), `revenue_ytd` (cumulative) | `average_lifetime_value` (by first-purchase cohort) |

```bash
mf query --metrics revenue,revenue_mom_growth,online_revenue_share --group-by metric_time__month
mf query --metrics revenue,purchasing_customers --group-by customer__segment \
    --where "{{ TimeDimension('metric_time', 'day') }} >= '2020-01-01'"
```

The second query splits 2020 revenue by the segment each customer was in **when they bought**,
something the current-segment column in `dim_customers` cannot answer. One-Time buyers
brought 83.1K and High-Value Loyal customers 78.4K, from 389,598 and 106,264 customers.
A blank segment means the purchase came before the customer's first month-end.

**Checked against the marts.** `ci/check_metrics.py` queries the metrics through MetricFlow
and compares them with the tables the API serves: revenue by month equals
`monthly_revenue`, total revenue and units equal every staged transaction, revenue by
segment adds up to the total (the type 2 join neither drops nor duplicates sales),
`revenue_ytd` in December equals the calendar year, and `new_customers` equals the
purchasers in `dim_customers`. Every check passes on the full data and on the CI sample.
When `revenue_ytd` was first written with the default `period_agg: first`, which shows a
month's first day instead of its total, the check flagged both Decembers.

`mf validate-configs` prints one warning about `revenue_ytd` having "both a measure and
a metric". dbt adds the metric when it converts the v1 YAML, and the measure is the form
this dbt version requires, so the warning cannot be fixed in this project.

## Exposures

`models/exposures.yml` records what uses the dbt tables outside dbt: the two kinds of
screen in the CI360 API, which reads MySQL after `push_metrics.py` copies the models
there.

| Exposure | Screens | MySQL tables | dbt models |
|---|---|---|---|
| `revenue_dashboard` | Revenue panels of `/dashboard`, `/api/revenue/*`, top products, `/article/{id}` | `monthly_revenue`, `article_summary`, `crm_customers` (customer count) | `monthly_revenue`, `article_summary`, `customer_metrics` |
| `customer_crm` | At-Risk Worklist, customer profiles, segments, churn risk | `crm_customers`, `hm_customers` | `customer_metrics`, `customer_segments` |

`dbt ls --select +exposure:customer_crm` lists everything the worklist depends on, and
`dbt build --select +exposure:revenue_dashboard` rebuilds and tests only what the
dashboard needs. The churn model is not an exposure: it trains on the raw MySQL
transactions, not on dbt tables.

**Kept in step with the code.** Exposures are hand-written, so they go stale silently.
`ci/check_exposures.py` (in CI) compares them with the code both ways: every table the
API reads is listed in some exposure's `meta.mysql_tables` and every listed table is
read, and every model `push_metrics.py` copies is in some exposure's `depends_on` and
every `depends_on` model is copied. It fails if `article_summary` is left out. CI now
also runs when `api/` or `push_metrics.py` change.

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

1. **Lint** the SQL with sqlfluff (`.sqlfluff`: DuckDB dialect, lowercase keywords),
   install dbt packages (`dbt deps`), and check the exposures match what the API and
   `push_metrics.py` read (`ci/check_exposures.py`).
2. **Build** every model and run all data and unit tests on a small synthetic dataset
   (`ci/make_sample_data.py`, committed in `ci/sample_data/`), because the 3.5 GB H&M CSVs
   are not in the repo. The sample has the same columns and includes the edge cases:
   never-buyers, messy ages and postal codes, duplicates and customers on every segment
   boundary. It uses the separate `ci` target, so it never touches `ci360_dbt.duckdb`.
   The sample CSV is landed as Parquet first, so the landing script is tested too.
3. **Check the incremental models** against the full build (`ci/check_incremental.py`).
4. **Check the snapshot** records changes, deletions and new customers (`ci/check_snapshot.py`).
5. **Check the semantic layer:** the metrics must agree with the marts (`ci/check_metrics.py`)
   and `mf validate-configs` must pass against the warehouse.
6. **Publish** the dbt docs site to GitHub Pages (on `main`).

## Run it

```bash
cd dbt_ci360
py -3.13 -m venv .venv                # dbt does not support Python 3.14 yet
.venv\Scripts\activate
pip install -r requirements-ci.txt    # dbt-duckdb, MetricFlow CLI (mf), sqlfluff; pinned
dbt deps                              # dbt_utils, pinned in package-lock.yml
python ../land_transactions.py        # transactions.csv -> ../data/transactions (Parquet)
dbt build                             # models, data tests and unit tests, about 1.5 minutes
                                      # (~3 min the first time or with --full-refresh)
python ci/check_incremental.py --reference ci360_dbt.duckdb   # incremental == full rebuild
python ci/check_snapshot.py           # snapshot history on changing extracts (sample)
python ci/check_exposures.py          # exposures == what the API and push_metrics.py read
set DBT_PROFILES_DIR=.                # mf reads profiles.yml from here
python ci/check_metrics.py            # metrics == marts (about 2 minutes on the full data)
mf query --metrics revenue --group-by metric_time__month      # any metric, any dimension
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
