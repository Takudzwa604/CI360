"""Check that the incremental models give exactly the same result as a full rebuild.

Replays the data in two steps into a separate DuckDB file (the `replay` target):
  1. full build of the incremental models as if the data ended on --through
     (mid-month by default, so the last month is partial, like the real data);
  2. a normal incremental run with all the data, which must replace the partial
     month and add the later ones.
It then compares the result with a reference database built from scratch (the CI or
dev build) and fails on any difference.

    python ci/check_incremental.py --reference ci360_ci.duckdb \
        --vars "{data_dir: ci/sample_data}"          # CI, on the synthetic sample
    python ci/check_incremental.py --reference ci360_dbt.duckdb   # full data, locally

Run from dbt_ci360/. Uses its own target path, so target/run_results.json (which
push_metrics.py checks) is left alone.
"""
import argparse
import shutil
import subprocess
import sys
import time
from pathlib import Path

import duckdb

PROJECT = Path(__file__).resolve().parent.parent
MODELS = "stg_transactions int_customer_month_state fct_sales dim_customer_segment_history"

# (relation, columns to compare). sales_line_id is excluded: it is a surrogate key,
# unique but not stable across rebuilds (identical rows are interchangeable).
CHECKS = [
    ("main_staging.stg_transactions", "*"),
    ("main_intermediate.int_customer_month_state", "*"),
    ("main_core.fct_sales",
     "date_day, customer_id, article_id, sales_channel, quantity, revenue"),
    ("main_core.dim_customer_segment_history", "*"),
]


# dbt runs as a subprocess: in-process it keeps the DuckDB file open and locked.
DBT = (shutil.which("dbt", path=str(Path(sys.executable).parent))
       or shutil.which("dbt"))


def dbt(args, step):
    started = time.time()
    if subprocess.run([DBT, *args]).returncode != 0:
        sys.exit(f"FAILED: {step}")
    print(f"  {step}: {time.time() - started:.0f}s")


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--reference", required=True, help="DuckDB file built from scratch")
    parser.add_argument("--through", default="2020-08-15", help="replay cutoff date")
    parser.add_argument("--vars", default="{}", help="extra dbt vars, YAML")
    args = parser.parse_args()

    extra = args.vars.strip().strip("{}").strip()
    def dbt_vars(through=None):
        parts = [extra] if extra else []
        if through:
            parts.append(f"transactions_through: '{through}'")
        return "{" + ", ".join(parts) + "}"

    common = ["--profiles-dir", str(PROJECT), "--project-dir", str(PROJECT),
              "--target", "replay", "--target-path", str(PROJECT / "target_replay"),
              "--quiet"]
    print(f"Replaying: data through {args.through}, then the rest incrementally")
    dbt(["run", "--select", f"+{MODELS.replace(' ', ' +')}", "--full-refresh",
         "--vars", dbt_vars(args.through), *common], f"full build through {args.through}")
    dbt(["run", "--select", MODELS,
         "--vars", dbt_vars(), *common], "incremental run with all data")

    replay = duckdb.connect(str(PROJECT / "ci360_replay.duckdb"), read_only=True)
    replay.execute(f"attach '{(PROJECT / args.reference).as_posix()}' as ref (read_only)")
    failed = False
    for relation, cols in CHECKS:
        counts = [replay.execute(f"select count(*) from {db}{relation}").fetchone()[0]
                  for db in ("", "ref.")]
        # Multiset comparison, both ways (EXCEPT ALL keeps duplicate rows).
        diff = replay.execute(f"""
            select count(*) from (
                (select {cols} from {relation} except all select {cols} from ref.{relation})
                union all
                (select {cols} from ref.{relation} except all select {cols} from {relation})
            )""").fetchone()[0]
        status = "OK" if diff == 0 and counts[0] == counts[1] else "MISMATCH"
        failed |= status != "OK"
        print(f"  {status:8} {relation}: {counts[0]:,} rows (full rebuild {counts[1]:,}), "
              f"{diff:,} differing rows")

    dupes = replay.execute("select count(*) - count(distinct sales_line_id) "
                           "from main_core.fct_sales").fetchone()[0]
    print(f"  {'OK' if dupes == 0 else 'MISMATCH':8} fct_sales.sales_line_id: {dupes} duplicates")
    failed |= dupes != 0
    if failed:
        sys.exit("Incremental result differs from a full rebuild.")
    print("Incremental result matches a full rebuild.")


if __name__ == "__main__":
    main()
