"""
Land transactions as month-partitioned Parquet, the source dbt reads.

A CSV can only be read whole, so every dbt run used to re-read all 3.5 GB. Parquet
partitioned by month (data/transactions/month=YYYY-MM-01/part_0.parquet) lets the
incremental stg_transactions open only the months it needs.

The input file is authoritative for every month it contains: those months are
replaced whole, the others are left alone. That matches how the incremental models
treat months, so an extract covering "month to date" (or a late correction for one
month) can be landed on its own. It is written to a staging folder first and swapped
in month by month, so a failed run leaves the landed data unchanged.

    python land_transactions.py                               # transactions.csv -> data/transactions
    python land_transactions.py --data-dir dbt_ci360/ci/sample_data   # CI sample
    python land_transactions.py --source new_extract.csv      # replace the months it covers
"""
import argparse
import shutil
import time
from pathlib import Path

import duckdb

ROOT = Path(__file__).resolve().parent
COLUMNS = ("{'t_dat': 'DATE', 'customer_id': 'VARCHAR', 'article_id': 'BIGINT', "
           "'price': 'DECIMAL(10,5)', 'sales_channel_id': 'INTEGER'}")


def main():
    parser = argparse.ArgumentParser(description=__doc__.strip().splitlines()[0])
    parser.add_argument("--data-dir", type=Path, default=ROOT,
                        help="folder holding transactions.csv; output goes to <data-dir>/data/transactions")
    parser.add_argument("--source", type=Path, help="CSV to land (default <data-dir>/transactions.csv)")
    args = parser.parse_args()

    source = (args.source or args.data_dir / "transactions.csv").resolve()
    dest = (args.data_dir / "data" / "transactions").resolve()
    staging = dest.parent / "_landing_transactions"
    shutil.rmtree(staging, ignore_errors=True)
    dest.mkdir(parents=True, exist_ok=True)

    started = time.time()
    con = duckdb.connect()
    # Rows keep the file's order (no sort): dbt does not depend on it.
    con.execute(f"""
        copy (
            select *, cast(date_trunc('month', t_dat) as date) as month
            from read_csv('{source.as_posix()}', header=true, columns={COLUMNS})
        ) to '{staging.as_posix()}'
        (format parquet, partition_by (month), filename_pattern 'part_{{i}}',
         per_thread_output false, compression zstd)
    """)

    months = sorted(p.name for p in staging.iterdir() if p.name.startswith("month="))
    for name in months:
        target = dest / name
        if target.exists():
            shutil.rmtree(target)
        (staging / name).rename(target)
    shutil.rmtree(staging)

    rows = con.execute(f"""
        select count(*) from read_parquet('{dest.as_posix()}/*/*.parquet', hive_partitioning=true)
        where month between date '{months[0][6:]}' and date '{months[-1][6:]}'
    """).fetchone()[0]
    print(f"landed {len(months)} months ({months[0][6:]} to {months[-1][6:]}), "
          f"{rows:,} rows, into {dest} in {time.time() - started:.0f}s")


if __name__ == "__main__":
    main()
