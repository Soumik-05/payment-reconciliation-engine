"""Helpers that build tiny hand-made sales and settlement tables for tests."""

import pandas as pd

from src.ingest.parsers import STANDARD_COLUMNS

TIME_COLUMNS = ["txn_ts", "settlement_ts", "period_start", "period_end"]
TEXT_COLUMNS = ["settlement_id", "channel", "txn_type", "store_id", "reference",
                "narration", "batch_id", "source_file"]


def make_sales(rows):
    """rows: dicts with order_id, store_id, order_ts, amount, payment_method."""
    sales = pd.DataFrame(rows)
    sales["order_ts"] = pd.to_datetime(sales["order_ts"])
    sales["customer_ref"] = None
    return sales


def make_settlements(rows):
    """rows: dicts with any standard settlement columns; the rest are left blank."""
    settlements = pd.DataFrame(rows).reindex(columns=STANDARD_COLUMNS)
    for column in TIME_COLUMNS:
        settlements[column] = pd.to_datetime(settlements[column])
    for column in TEXT_COLUMNS:
        settlements[column] = settlements[column].astype(object)
    return settlements
