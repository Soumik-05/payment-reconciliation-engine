"""Tests for src/ingest/parsers.py, using tiny hand-made samples."""

import pandas as pd
import pytest

from src.ingest import parsers


def test_parse_wallet_converts_paise_dates_stores_and_blanks():
    # Two wallet rows written as text, the way they arrive from the CSV.
    raw = pd.DataFrame({
        "WalletTxnID": ["WLT1", "WLT2"],
        "MerchantTxnRef": [" ORD0000001 ", ""],          # padded with spaces / blank
        "OutletID": ["OUT-0001", "OUT-0002"],
        "TxnDate": ["05/01/2026 14:30:00", "31/02/2026 09:00:00"],  # 31 Feb does not exist
        "TxnType": ["PAYMENT", "REFUND"],
        "AmountPaise": ["126228", "-50000"],
        "FeePaise": ["2398", "0"],
        "TaxPaise": ["432", "0"],
        "NetPaise": ["123398", "-50000"],
        "PayoutDate": ["06/01/2026", "07/01/2026"],
    })
    stores = pd.DataFrame({
        "store_id": ["STORE01", "STORE02"],
        "wallet_outlet_id": ["OUT-0001", "OUT-0002"],
    })

    table, problems = parsers.parse_wallet(parsers.clean_text(raw), stores)

    # Output has exactly the standard columns, in order.
    assert list(table.columns) == parsers.STANDARD_COLUMNS

    # Paise -> rupees; fee includes the tax on it.
    assert table["gross_amount"].tolist() == pytest.approx([1262.28, -500.00])
    assert table["fee"].tolist() == pytest.approx([28.30, 0.00])
    assert table["net_amount"].tolist() == pytest.approx([1233.98, -500.00])

    # Outlet ids become our store ids; types are lower-case.
    assert table["store_id"].tolist() == ["STORE01", "STORE02"]
    assert table["txn_type"].tolist() == ["payment", "refund"]

    # Spaces trimmed, blank reference becomes NULL.
    assert table.loc[0, "reference"] == "ORD0000001"
    assert pd.isna(table.loc[1, "reference"])

    # Dates are day-first: 06/01/2026 is 6 January, not 1 June.
    assert table.loc[0, "txn_ts"] == pd.Timestamp("2026-01-05 14:30:00")
    assert table.loc[0, "settlement_ts"] == pd.Timestamp("2026-01-06")

    # The impossible date becomes NULL and is counted as a problem.
    assert pd.isna(table.loc[1, "txn_ts"])
    date_problems = {p["column"]: p["count"] for p in problems if p["problem"] == "unparseable date"}
    assert date_problems == {"TxnDate": 1, "PayoutDate": 0}
