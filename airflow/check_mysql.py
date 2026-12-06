"""Fail fast with a clear message when MySQL is unreachable (usually the VPN)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from db_config import get_connection  # noqa: E402

try:
    conn = get_connection(connect_timeout=20)
except Exception as e:
    print(f"MySQL unreachable: {e}")
    print("The server only accepts connections over the Clarkson VPN. Connect it and retry.")
    sys.exit(1)

with conn.cursor() as cur:
    cur.execute("SELECT DATABASE(), VERSION()")
    db, version = cur.fetchone()
    cur.execute("SHOW TABLES")
    tables = {row[0] for row in cur.fetchall()}
conn.close()

missing = {"hm_transactions", "hm_customers", "hm_articles"} - tables
if missing:
    print(f"Connected to {db}, but these source tables are missing: {sorted(missing)}")
    sys.exit(1)
print(f"MySQL OK: {db} (MySQL {version}), {len(tables)} tables")
