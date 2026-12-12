"""
transform.py - the "T" in ETL.

Cleans and validates raw expense rows. Everything here is plain pandas:
no database and no files, so it is easy to test (see tests/test_transform.py).
"""
import pandas as pd

REQUIRED_COLUMNS = [
    "transaction_date",
    "description",
    "merchant",
    "category",
    "amount",
    "payment_method",
]

TEXT_COLUMNS = ["description", "merchant", "category", "payment_method"]

# Different apps write the same payment method in different ways.
# Every spelling we accept is mapped to the name used in the database.
PAYMENT_METHOD_ALIASES = {
    "cash": "Cash",
    "e-wallet": "E-wallet",
    "ewallet": "E-wallet",
    "e wallet": "E-wallet",
    "gcash": "E-wallet",
    "maya": "E-wallet",
    "debit card": "Debit card",
    "debit": "Debit card",
}


def check_columns(df: pd.DataFrame) -> None:
    """Stop early if the file is missing a column we need."""
    missing = [col for col in REQUIRED_COLUMNS if col not in df.columns]
    if missing:
        raise ValueError(f"CSV is missing required columns: {missing}")


def clean_text(series: pd.Series) -> pd.Series:
    """Trim spaces, squash double spaces, and turn empty strings into missing values."""
    cleaned = (
        series.astype("string")
        .str.strip()
        .str.replace(r"\s+", " ", regex=True)
    )
    return cleaned.replace("", pd.NA)


def parse_amount(series: pd.Series) -> pd.Series:
    """'₱1,250.50' -> 1250.5. Anything that is not a number becomes NaN."""
    cleaned = (
        series.astype("string")
        .str.replace("₱", "", regex=False)
        .str.replace("PHP", "", regex=False)
        .str.replace(",", "", regex=False)
        .str.strip()
    )
    return pd.to_numeric(cleaned, errors="coerce").round(2)


def parse_date(series: pd.Series) -> pd.Series:
    """Accepts 2026-12-01, 12/01/2026 (month first) and Dec 1, 2026. Bad dates become NaT."""
    return pd.to_datetime(series.astype("string").str.strip(), format="mixed", errors="coerce")


def transform(raw: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """
    Clean a raw DataFrame and split it into good rows and rejected rows.

    Returns (clean, rejected):
      clean    - rows ready to load, with proper types
      rejected - the original rows that failed, plus a 'reason' column
    """
    check_columns(raw)
    df = raw[REQUIRED_COLUMNS].copy()

    # 1. Clean every column
    for col in TEXT_COLUMNS:
        df[col] = clean_text(df[col])
    df["category"] = df["category"].str.title()  # "food" -> "Food"
    df["payment_method"] = df["payment_method"].str.lower().map(PAYMENT_METHOD_ALIASES)
    df["amount"] = parse_amount(df["amount"])
    df["transaction_date"] = parse_date(df["transaction_date"])

    # 2. Validate: each check is (rows that fail, reason). A row keeps its first reason.
    today = pd.Timestamp.today().normalize()
    checks = [
        (df["transaction_date"].isna(), "bad or missing date"),
        (df["transaction_date"] > today, "date is in the future"),
        (df["amount"].isna(), "amount is not a number"),
        (df["amount"] <= 0, "amount must be greater than 0"),
        (df["merchant"].isna(), "missing merchant"),
        (df["category"].isna(), "missing category"),
        (df["payment_method"].isna(), "unknown payment method"),
        (df.duplicated(keep="first"), "duplicate row in file"),
    ]
    reason = pd.Series(pd.NA, index=df.index, dtype="string")
    for failed, message in checks:
        reason = reason.mask(failed.fillna(False) & reason.isna(), message)

    is_bad = reason.notna()

    # 3. Split. Rejected rows keep their ORIGINAL values so you can see what was wrong.
    rejected = raw.loc[is_bad].copy()
    rejected.insert(0, "reason", reason[is_bad])
    rejected.insert(0, "csv_line", rejected.index + 2)  # +2 = header line + 0-based index

    clean = df.loc[~is_bad].reset_index(drop=True)
    return clean, rejected
