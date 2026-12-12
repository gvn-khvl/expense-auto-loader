"""Tests for transform.py. Run with:  pytest"""
import pandas as pd
import pytest

from transform import parse_amount, parse_date, transform


def make_df(*rows):
    """Build a raw DataFrame (all text, like a CSV) from tuples."""
    columns = ["transaction_date", "description", "merchant", "category", "amount", "payment_method"]
    return pd.DataFrame(rows, columns=columns, dtype=str)


GOOD_ROW = ("2026-12-01", "Lunch", "Campus Canteen", "Food", "95.00", "Cash")


def test_good_row_passes():
    clean, rejected = transform(make_df(GOOD_ROW))
    assert len(clean) == 1
    assert rejected.empty


def test_amount_with_peso_sign_and_comma():
    assert parse_amount(pd.Series(["₱1,250.50"])).iloc[0] == 1250.50


def test_mixed_date_formats():
    dates = parse_date(pd.Series(["2026-12-08", "12/08/2026", "Dec 8, 2026"]))
    assert dates.nunique() == 1  # all three mean the same day


def test_text_is_trimmed_and_category_title_cased():
    clean, _ = transform(make_df(("2026-12-01", "  Coffee  ", " Corner Cafe ", "food", "120", "cash")))
    row = clean.iloc[0]
    assert row["description"] == "Coffee"
    assert row["merchant"] == "Corner Cafe"
    assert row["category"] == "Food"


def test_payment_method_aliases():
    clean, _ = transform(make_df(
        ("2026-12-01", "a", "Shop", "Food", "10", "gcash"),
        ("2026-12-01", "b", "Shop", "Food", "10", "DEBIT"),
    ))
    assert list(clean["payment_method"]) == ["E-wallet", "Debit card"]


@pytest.mark.parametrize("bad_row, expected_reason", [
    (("2026-13-01", "x", "Shop", "Food", "10", "Cash"), "bad or missing date"),
    (("2099-01-01", "x", "Shop", "Food", "10", "Cash"), "date is in the future"),
    (("2026-12-01", "x", "Shop", "Food", "abc", "Cash"), "amount is not a number"),
    (("2026-12-01", "x", "Shop", "Food", "-5", "Cash"), "amount must be greater than 0"),
    (("2026-12-01", "x", "", "Food", "10", "Cash"), "missing merchant"),
    (("2026-12-01", "x", "Shop", "Food", "10", "Crypto"), "unknown payment method"),
])
def test_bad_rows_are_rejected_with_reason(bad_row, expected_reason):
    clean, rejected = transform(make_df(GOOD_ROW, bad_row))
    assert len(clean) == 1
    assert rejected["reason"].tolist() == [expected_reason]
    assert rejected["csv_line"].tolist() == [3]  # header is line 1, GOOD_ROW is line 2


def test_duplicate_rows_are_rejected():
    clean, rejected = transform(make_df(GOOD_ROW, GOOD_ROW))
    assert len(clean) == 1
    assert rejected["reason"].tolist() == ["duplicate row in file"]


def test_missing_column_raises_error():
    with pytest.raises(ValueError, match="missing required columns"):
        transform(pd.DataFrame({"amount": ["10"]}))
