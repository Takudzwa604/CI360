"""Check that the semantic layer's metrics agree with the tables the API serves.

Queries metrics through MetricFlow (`mf query`) and compares them with the same
numbers computed directly in SQL from the built marts:

  1. revenue by month            == monthly_revenue (the mart the API reads)
  2. revenue and units, in total == every row of stg_transactions
  3. revenue by segment at time of purchase sums to total revenue (the type 2 join
     neither drops nor duplicates sales)
  4. revenue_ytd at each December == that calendar year's revenue
  5. new_customers, in total     == purchasing customers in dim_customers

    python ci/check_metrics.py                 # dev target, full data
    python ci/check_metrics.py --target ci     # CI, on the synthetic sample

Run from dbt_ci360/ after `dbt build`. Re-parses the project for the target first,
because the manifest's table names include the DuckDB file name.
"""
import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import duckdb

PROJECT = Path(__file__).resolve().parent.parent
DATABASES = {"dev": "ci360_dbt.duckdb", "ci": "ci360_ci.duckdb"}
BIN = Path(sys.executable).parent
TOLERANCE = 1e-6  # MetricFlow returns doubles; the marts keep DECIMAL(…, 5)


def run(cmd, env):
    result = subprocess.run(cmd, cwd=PROJECT, env=env, capture_output=True, text=True)
    if result.returncode != 0:
        sys.exit(f"FAILED: {' '.join(cmd[:3])}\n{result.stdout[-2000:]}\n{result.stderr[-2000:]}")


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--target", default="dev", choices=DATABASES)
    args = parser.parse_args()

    env = {**os.environ, "DBT_PROFILES_DIR": str(PROJECT), "DBT_TARGET": args.target}
    dbt = shutil.which("dbt", path=str(BIN)) or "dbt"
    mf = shutil.which("mf", path=str(BIN)) or "mf"
    run([dbt, "parse", "--quiet", "--target", args.target], env)

    tmp = Path(tempfile.mkdtemp())
    def mf_query(name, metrics, group_by=None):
        out = tmp / f"{name}.csv"
        cmd = [mf, "query", "--metrics", metrics, "--csv", str(out)]
        if group_by:
            cmd += ["--group-by", group_by]
        run(cmd, env)
        # On Windows mf writes "\r\r\n" line ends (text mode on top of csv's "\r\n").
        out.write_bytes(out.read_bytes().replace(b"\r\r\n", b"\n"))
        return f"read_csv('{out.as_posix()}', header=true)"

    queries = {
        "by_month": mf_query("by_month", "revenue", "metric_time__month"),
        "totals": mf_query("totals", "revenue,units_sold,new_customers"),
        "by_segment": mf_query("by_segment", "revenue", "customer__segment"),
        "ytd": mf_query("ytd", "revenue_ytd", "metric_time__month"),
    }
    con = duckdb.connect(str(PROJECT / DATABASES[args.target]), read_only=True)

    checks = [
        ("revenue by month == monthly_revenue", f"""
            select count(*) from (select strftime(metric_time__month, '%Y-%m') as month, revenue
                                  from {queries['by_month']}) as m
            full join main.monthly_revenue as r using (month)
            where abs(coalesce(m.revenue, -1) - coalesce(r.revenue, -2)) > {TOLERANCE}"""),
        ("total revenue == stg_transactions", f"""
            select count(*) from {queries['totals']}
            where abs(revenue - (select sum(price) from main_staging.stg_transactions)) > {TOLERANCE}"""),
        ("total units == stg_transactions rows", f"""
            select count(*) from {queries['totals']}
            where units_sold != (select count(*) from main_staging.stg_transactions)"""),
        ("revenue by segment sums to total", f"""
            select count(*) from {queries['totals']}
            where abs(revenue - (select sum(revenue) from {queries['by_segment']})) > {TOLERANCE}"""),
        ("revenue_ytd in December == calendar year", f"""
            select count(*) from {queries['ytd']} as y
            join (select year(date_day) as yr, sum(revenue) as revenue
                  from main_core.fct_sales group by 1) as f
              on year(y.metric_time__month) = f.yr
            where month(y.metric_time__month) = 12
              and abs(y.revenue_ytd - f.revenue) > {TOLERANCE}"""),
        ("new_customers == purchasers", f"""
            select count(*) from {queries['totals']}
            where new_customers != (select count(*) from main_core.dim_customers where is_purchaser)"""),
    ]

    failed = False
    for label, sql in checks:
        bad = con.execute(sql).fetchone()[0]
        failed |= bad != 0
        print(f"  {'OK' if bad == 0 else 'MISMATCH':8} {label}" + (f" ({bad} rows differ)" if bad else ""))
    shutil.rmtree(tmp, ignore_errors=True)
    if failed:
        sys.exit("Metrics disagree with the marts.")
    print("Metrics agree with the marts.")


if __name__ == "__main__":
    main()
