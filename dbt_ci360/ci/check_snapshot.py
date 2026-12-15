"""Check that snap_customers records profile changes, deletions and new customers.

The H&M extract never changes, so the real snapshot never sees a change. This replays
three extracts of the sample customers into a throwaway database (the `snapshot_test`
target) and checks the history after each:

  1. the sample as it is                       -> one current version per customer
  2. a changed extract: customer A leaves the club, B changes news frequency,
     C is missing, D is new                    -> A and B get a second version,
                                                  C's version is closed, D is added
  3. the same changed extract again            -> nothing changes (idempotent)

    python ci/check_snapshot.py               # run from dbt_ci360/
"""
import csv
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import duckdb

PROJECT = Path(__file__).resolve().parent.parent
SAMPLE = PROJECT / "ci" / "sample_data" / "customers.csv"
DB = PROJECT / "ci360_snapshot_test.duckdb"
DBT = (shutil.which("dbt", path=str(Path(sys.executable).parent)) or shutil.which("dbt"))
TABLE = "main_snapshots.snap_customers"


def snapshot(data_dir):
    cmd = [DBT, "snapshot", "--select", "snap_customers", "--target", "snapshot_test",
           "--profiles-dir", str(PROJECT), "--project-dir", str(PROJECT),
           "--target-path", str(PROJECT / "target_snapshot_test"), "--quiet",
           "--vars", f"{{data_dir: '{data_dir.as_posix()}'}}"]
    if subprocess.run(cmd).returncode != 0:
        sys.exit("FAILED: dbt snapshot")


def write_extract(path, rows, header):
    path.mkdir(parents=True, exist_ok=True)
    with open(path / "customers.csv", "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(header)
        writer.writerows(rows)


def main():
    DB.unlink(missing_ok=True)
    with open(SAMPLE, newline="", encoding="utf-8") as f:
        reader = csv.reader(f)
        header = next(reader)
        rows = list(reader)
    col = {name: i for i, name in enumerate(header)}
    a, b, c = rows[0][0], rows[1][0], rows[2][0]
    d = "d" * 64

    changed = [list(r) for r in rows if r[0] != c]
    changed[0][col["club_member_status"]] = "LEFT CLUB"
    changed[1][col["fashion_news_frequency"]] = "Regularly"
    changed.append([d, "", "", "ACTIVE", "NONE", "30", "p" * 64])

    tmp = Path(tempfile.mkdtemp())
    write_extract(tmp / "v1", rows, header)
    write_extract(tmp / "v2", changed, header)
    n = len(rows)

    def q(sql):
        con = duckdb.connect(str(DB), read_only=True)
        try:
            return con.execute(sql).fetchone()[0]
        finally:
            con.close()

    def versions(cid, where="true"):
        return q(f"select count(*) from {TABLE} where customer_id = '{cid}' and {where}")

    snapshot(tmp / "v1")
    after_v1 = q(f"select count(*) from {TABLE}")
    current_v1 = q(f"select count(*) from {TABLE} where dbt_valid_to is null")
    snapshot(tmp / "v2")
    after_v2 = q(f"select count(*) from {TABLE}")
    snapshot(tmp / "v2")
    after_v2_again = q(f"select count(*) from {TABLE}")

    checks = [
        ("first run: one current version per customer",
         after_v1 == n and current_v1 == n),
        ("after the change: 1 closed by deletion, so n current",
         q(f"select count(*) from {TABLE} where dbt_valid_to is null") == n - 1 + 1),
        ("A left the club: old version closed, new one current",
         versions(a) == 2 and versions(a, "dbt_valid_to is null and club_member_status = 'LEFT CLUB'") == 1),
        ("B changed news frequency: two versions, one current",
         versions(b) == 2 and versions(b, "dbt_valid_to is null and fashion_news_frequency = 'Regularly'") == 1),
        ("C missing from the extract: version closed, none current",
         versions(c) == 1 and versions(c, "dbt_valid_to is null") == 0),
        ("D is new: one current version", versions(d) == 1 and versions(d, "dbt_valid_to is null") == 1),
        ("unchanged customers keep one version",
         q(f"select count(*) from (select customer_id from {TABLE} group by 1 having count(*) > 1)") == 2),
        (f"rows: {n} + 2 changed + 1 new", after_v2 == n + 3),
        ("same extract again adds nothing", after_v2_again == after_v2),
    ]

    failed = False
    for label, ok in checks:
        failed |= not ok
        print(f"  {'OK' if ok else 'MISMATCH':8} {label}")
    shutil.rmtree(tmp, ignore_errors=True)
    if failed:
        sys.exit("Snapshot history is wrong.")
    print("Snapshot records changes, deletions and new customers.")


if __name__ == "__main__":
    main()
