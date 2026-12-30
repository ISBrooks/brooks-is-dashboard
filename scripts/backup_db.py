"""Make a checked copy of the dashboard database while the site keeps running.

    python backup_db.py [--db PATH] [--out FOLDER] [--name LABEL]

Reads the live database and writes only the new copy; it never replaces an
earlier one. Prints OK with the path, or stops with the reason.
"""
import argparse
import shutil
import sqlite3
import sys
import time
from pathlib import Path

ap = argparse.ArgumentParser()
ap.add_argument("--db", default="/home/isdash/brooks-is-dash/data/isadash.sqlite")
ap.add_argument("--out", default="")
ap.add_argument("--name", default="backup")
a = ap.parse_args()

db = Path(a.db)
if not db.is_file():
    sys.exit(f"STOP: no database at {db}")
folder = Path(a.out) if a.out else db.parent / "backups"
folder.mkdir(parents=True, exist_ok=True)
copy = folder / f"isadash-{a.name}-{time.strftime('%Y%m%d-%H%M%S')}.sqlite"
need, free = db.stat().st_size * 2, shutil.disk_usage(folder).free
if free < need:
    sys.exit(f"STOP: {free // 2**20} MB free, and a copy needs {need // 2**20} MB to be safe")

src = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True, timeout=60)
dst = sqlite3.connect(copy)
src.backup(dst)
check = dst.execute("PRAGMA quick_check").fetchone()[0]
if check != "ok":
    sys.exit(f"STOP: the copy did not pass its check: {check}")
for t in ("subscriptions", "calls", "users"):
    print(f"{t}: {dst.execute(f'SELECT COUNT(*) FROM {t}').fetchone()[0]:,} rows")
dst.close()
src.close()
copy.chmod(0o600)
print(f"OK: {copy} ({copy.stat().st_size // 2**20} MB)")
