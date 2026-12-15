"""Check that the exposures (models/exposures.yml) match what the code really reads.

Exposures are hand-written, so they go stale silently when the API or the push
script changes. This compares them with the code, both ways:

  1. every table the API reads (FROM / JOIN in api/main_optimized.py) is listed in
     some exposure's meta.mysql_tables, and every listed table is really read;
  2. every dbt model push_metrics.py copies to MySQL (FROM / JOIN main.<model>) is
     in some exposure's depends_on, and every depends_on model is really copied.

    python ci/check_exposures.py           # run from dbt_ci360/
"""
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
ROOT = PROJECT.parent
DBT = shutil.which("dbt", path=str(Path(sys.executable).parent)) or shutil.which("dbt")
NOT_TABLES = {"information_schema"}


def tables_read(path, pattern):
    # Case-sensitive: the SQL in both files uses upper-case FROM / JOIN, and this
    # keeps Python's `from x import y` out.
    code = path.read_text(encoding="utf-8")
    return {m.lower() for m in re.findall(pattern, code)} - NOT_TABLES


def main():
    cmd = [DBT, "parse", "--quiet", "--profiles-dir", str(PROJECT), "--project-dir", str(PROJECT)]
    if subprocess.run(cmd).returncode != 0:
        sys.exit("FAILED: dbt parse")
    manifest = json.loads((PROJECT / "target" / "manifest.json").read_text(encoding="utf-8"))
    exposures = manifest["exposures"].values()
    if not exposures:
        sys.exit("No exposures found.")

    declared_tables, declared_models = set(), set()
    for e in exposures:
        meta = e.get("config", {}).get("meta") or e.get("meta") or {}
        if not meta.get("mysql_tables"):
            sys.exit(f"Exposure {e['name']} has no meta.mysql_tables.")
        declared_tables |= set(meta["mysql_tables"])
        declared_models |= {n.split(".")[-1] for n in e["depends_on"]["nodes"]}

    api_tables = tables_read(ROOT / "api" / "main_optimized.py", r"\b(?:FROM|JOIN)\s+`?(\w+)`?")
    pushed = tables_read(ROOT / "push_metrics.py", r"\b(?:FROM|JOIN)\s+main\.(\w+)")
    # push_metrics.py copies these two by name from a dict, not in a FROM clause.
    pushed |= set(re.findall(r'^\s+"(\w+)": \[', (ROOT / "push_metrics.py").read_text(encoding="utf-8"),
                             flags=re.MULTILINE))

    checks = [
        ("API tables not in any exposure", api_tables - declared_tables),
        ("exposure tables the API never reads", declared_tables - api_tables),
        ("pushed models not in any exposure", pushed - declared_models),
        ("exposure models push_metrics.py never copies", declared_models - pushed),
    ]
    print(f"  exposures: {', '.join(sorted(e['name'] for e in exposures))}")
    print(f"  API reads: {', '.join(sorted(api_tables))}")
    print(f"  push_metrics.py copies: {', '.join(sorted(pushed))}")
    failed = False
    for label, diff in checks:
        failed |= bool(diff)
        print(f"  {'OK' if not diff else 'MISMATCH':8} {label}" + (f": {', '.join(sorted(diff))}" if diff else ""))
    if failed:
        sys.exit("Exposures are out of date: update models/exposures.yml.")
    print("Exposures match the API and push_metrics.py.")


if __name__ == "__main__":
    main()
