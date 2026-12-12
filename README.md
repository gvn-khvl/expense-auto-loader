# Expense Auto-Loader

![tests](../../actions/workflows/tests.yml/badge.svg)

A Python ETL script that takes messy expense CSV files, cleans and validates them, and loads them into a PostgreSQL database without ever creating duplicates.

This is the follow-up to my [Expense Tracker Database](https://github.com/gvn-khvl/expense-tracker-db) project. There I loaded the data by hand in pgAdmin. Here a script does it automatically.

## What it does
```mermaid
flowchart LR
    A[CSV files<br/>data/incoming] -->|Extract<br/>pandas| B[Transform<br/>clean + validate]
    B -->|good rows| C[(PostgreSQL<br/>expense_tracker)]
    B -->|bad rows + reason| D[data/rejected/*.csv]
    C --> E[(load_log<br/>history of every load)]
```

1. **Extract**: reads every CSV in `data/incoming/`.
2. **Transform** (`transform.py`): cleans the data:
   - trims extra spaces, fixes capitalisation (`food` → `Food`)
   - reads amounts like `₱1,250.00`
   - reads mixed date formats (`2026-12-08`, `12/08/2026`, `Dec 8, 2026`)
   - standardises payment methods (`gcash`, `Maya`, `E-WALLET` → `E-wallet`)
3. **Validate**: rejects bad rows and says why: bad date, future date, amount that isn't a number or is ≤ 0, missing merchant/category, unknown payment method, duplicate row.
4. **Load**: inserts good rows into the database:
   - new merchants/categories are added to their lookup tables automatically
   - a transaction already in the database is **skipped**, not inserted twice
   - each file loads inside **one database transaction**: all of it or nothing
   - a file that was already loaded is skipped (checked by its SHA-256 hash)
   - every load is recorded in the `load_log` table

## Data engineering skills shown
| Skill | Where |
|---|---|
| ETL pipeline (extract, transform, load) | `loader.py` |
| Data cleaning and validation with pandas | `transform.py` |
| Idempotent loads (safe to re-run) | file hash + `WHERE NOT EXISTS` in `loader.py` |
| Database transactions | `with conn.transaction()` in `loader.py` |
| Bad-data handling (quarantine) | `data/rejected/` |
| Logging and an audit table | `logs/loader.log`, `sql/create_load_log.sql` |
| Secrets kept out of code | `.env` + `.env.example` |
| Unit tests + CI | `tests/`, `.github/workflows/tests.yml` |

## Tech used
Python 3.13 · pandas · psycopg 3 · PostgreSQL 18 · pytest · GitHub Actions

## How to run it
You need the `expense_tracker` database from the [first project](https://github.com/gvn-khvl/expense-tracker-db).

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env        # then put your Postgres password in .env

pytest                        # run the tests
python loader.py --dry-run    # clean + validate only, no database
python loader.py              # load into PostgreSQL
```
Run `python loader.py` a second time: it skips both files, because they were already loaded.

## Sample data
`data/incoming/` has two **fake** files:
- `expenses_2026-12_week1.csv`: 14 clean rows
- `expenses_2026-12_week2_messy.csv`: 14 rows full of problems on purpose. 7 are cleaned and loaded, 7 are rejected, and 1 is already in week 1, so it is skipped.

## Project structure
```
expense-auto-loader/
├── loader.py              # runs the pipeline (extract + load)
├── transform.py           # cleaning and validation rules
├── sql/create_load_log.sql
├── tests/test_transform.py
├── data/incoming/         # CSVs waiting to be loaded
├── requirements.txt
└── .env.example           # copy to .env (never committed)
```

## What I learned
- Real data is messy. Most of the code is cleaning, not loading.
- A pipeline must be safe to run twice (idempotent).
- Bad rows should be saved with a reason, not silently dropped.
- Keeping cleaning logic separate from the database makes it easy to test.
