"""
loader.py - Expense auto-loader: Extract -> Transform -> Load.

Reads every CSV in data/incoming/, cleans it (transform.py), writes bad rows
to data/rejected/, and loads good rows into the expense_tracker PostgreSQL database.

Safe to run again and again:
  - a file that was already loaded is skipped (checked with its SHA-256 hash in load_log)
  - a transaction that is already in the database is not inserted twice

Usage:
    python loader.py             # load every CSV in data/incoming
    python loader.py --dry-run   # clean + validate only, no database needed
"""
import argparse
import hashlib
import logging
import os
import sys
from pathlib import Path

import pandas as pd
import psycopg
from dotenv import load_dotenv

from transform import transform

BASE_DIR = Path(__file__).parent
INCOMING_DIR = BASE_DIR / "data" / "incoming"
REJECTED_DIR = BASE_DIR / "data" / "rejected"
LOG_DIR = BASE_DIR / "logs"
LOAD_LOG_SQL = BASE_DIR / "sql" / "create_load_log.sql"

log = logging.getLogger("loader")

# Insert a transaction only if the same one (date, merchant, amount, description) is not there yet.
INSERT_TRANSACTION_SQL = """
INSERT INTO transactions
    (transaction_date, description, amount, category_id, merchant_id, payment_method_id)
SELECT %(date)s::date, %(description)s::varchar, %(amount)s::numeric,
       %(category_id)s::int, %(merchant_id)s::int, %(payment_method_id)s::int
WHERE NOT EXISTS (
    SELECT 1 FROM transactions
    WHERE transaction_date = %(date)s::date
      AND merchant_id      = %(merchant_id)s::int
      AND amount           = %(amount)s::numeric
      AND description IS NOT DISTINCT FROM %(description)s::varchar
)
"""

INSERT_LOAD_LOG_SQL = """
INSERT INTO load_log (file_name, file_hash, rows_read, rows_loaded, rows_skipped, rows_rejected)
VALUES (%s, %s, %s, %s, %s, %s)
"""


# ---------- setup ----------

def setup_logging() -> None:
    """Log to the screen AND to logs/loader.log, so every run leaves a record."""
    LOG_DIR.mkdir(exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)-7s %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
        handlers=[
            logging.StreamHandler(),
            logging.FileHandler(LOG_DIR / "loader.log", encoding="utf-8"),
        ],
    )


def connect() -> psycopg.Connection:
    """Connect using settings from .env (the password is never written in the code)."""
    load_dotenv(BASE_DIR / ".env")
    return psycopg.connect(
        host=os.getenv("DB_HOST", "localhost"),
        port=os.getenv("DB_PORT", "5432"),
        dbname=os.getenv("DB_NAME", "expense_tracker"),
        user=os.getenv("DB_USER", "postgres"),
        password=os.getenv("DB_PASSWORD"),
        autocommit=True,  # we open our own transaction per file below
    )


# ---------- extract ----------

def extract(path: Path) -> pd.DataFrame:
    """Read a CSV as plain text. dtype=str: we decide the types ourselves in transform.py.
    utf-8-sig: also handles CSVs saved by Excel (they start with a hidden BOM character)."""
    return pd.read_csv(path, dtype=str, keep_default_na=False, encoding="utf-8-sig")


def file_hash(path: Path) -> str:
    """A fingerprint of the file. Same content -> same hash, even if renamed."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


# ---------- load ----------

def get_lookup_ids(cur, table: str, id_col: str, names) -> dict[str, int]:
    """
    Return {name: id} for a lookup table (categories, merchants, payment_methods).
    Names are matched ignoring upper/lower case; new names are inserted.
    (table and id_col come from our own code, never from the CSV, so the f-string is safe.)
    """
    cur.execute(f"SELECT name, {id_col} FROM {table}")
    existing = {name.lower(): id_ for name, id_ in cur.fetchall()}

    ids = {}
    for name in names:
        key = name.lower()
        if key not in existing:
            cur.execute(f"INSERT INTO {table} (name) VALUES (%s) RETURNING {id_col}", (name,))
            existing[key] = cur.fetchone()[0]
            log.info("  new value added to %s: %s", table, name)
        ids[name] = existing[key]
    return ids


def load(cur, clean: pd.DataFrame) -> tuple[int, int]:
    """Insert clean rows. Returns (rows_loaded, rows_skipped_as_already_in_db)."""
    category_ids = get_lookup_ids(cur, "categories", "category_id", clean["category"].unique())
    merchant_ids = get_lookup_ids(cur, "merchants", "merchant_id", clean["merchant"].unique())
    payment_ids = get_lookup_ids(
        cur, "payment_methods", "payment_method_id", clean["payment_method"].unique()
    )

    loaded = 0
    for row in clean.itertuples(index=False):
        cur.execute(INSERT_TRANSACTION_SQL, {
            "date": row.transaction_date.date(),
            "description": None if pd.isna(row.description) else row.description,
            "amount": float(row.amount),
            "category_id": category_ids[row.category],
            "merchant_id": merchant_ids[row.merchant],
            "payment_method_id": payment_ids[row.payment_method],
        })
        loaded += cur.rowcount  # 1 if inserted, 0 if it was already there
    return loaded, len(clean) - loaded


# ---------- one file, start to finish ----------

def process_file(conn, path: Path, dry_run: bool) -> None:
    log.info("Processing %s", path.name)
    digest = file_hash(path)

    if not dry_run:
        already = conn.execute("SELECT 1 FROM load_log WHERE file_hash = %s", (digest,)).fetchone()
        if already:
            log.info("  already loaded before, skipping")
            return

    raw = extract(path)
    clean, rejected = transform(raw)
    log.info("  read %d rows: %d clean, %d rejected", len(raw), len(clean), len(rejected))

    if not rejected.empty:
        REJECTED_DIR.mkdir(parents=True, exist_ok=True)
        out = REJECTED_DIR / f"{path.stem}_rejected.csv"
        rejected.to_csv(out, index=False)
        log.warning("  rejected rows saved to %s", out.relative_to(BASE_DIR))
        for reason, count in rejected["reason"].value_counts().items():
            log.warning("    %d x %s", count, reason)

    if dry_run:
        log.info("  dry run: nothing written to the database")
        return

    # One database transaction per file: either the whole file loads, or nothing does.
    with conn.transaction():
        with conn.cursor() as cur:
            loaded, skipped = load(cur, clean) if not clean.empty else (0, 0)
            cur.execute(INSERT_LOAD_LOG_SQL,
                        (path.name, digest, len(raw), loaded, skipped, len(rejected)))
    log.info("  loaded %d new rows, skipped %d already in database", loaded, skipped)


def main() -> int:
    parser = argparse.ArgumentParser(description="Load expense CSVs into PostgreSQL.")
    parser.add_argument("--dry-run", action="store_true",
                        help="clean and validate only, do not touch the database")
    args = parser.parse_args()

    setup_logging()
    files = sorted(INCOMING_DIR.glob("*.csv"))
    if not files:
        log.warning("No CSV files found in %s", INCOMING_DIR)
        return 0
    log.info("Found %d file(s)%s", len(files), " (DRY RUN)" if args.dry_run else "")

    conn = None
    if not args.dry_run:
        try:
            conn = connect()
        except psycopg.OperationalError as error:
            log.error("Could not connect to the database. Check your .env file.\n%s", error)
            return 1
        conn.execute(LOAD_LOG_SQL.read_text(encoding="utf-8"))  # creates load_log if missing

    failed = 0
    for path in files:
        try:
            process_file(conn, path, args.dry_run)
        except Exception:
            failed += 1
            log.exception("  FAILED: %s (nothing from this file was saved)", path.name)

    if conn:
        conn.close()
    log.info("Done. %d file(s) ok, %d failed.", len(files) - failed, failed)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
