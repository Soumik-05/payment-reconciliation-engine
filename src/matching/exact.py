"""
exact.py - Pass 1: match on our order id, echoed back by the channel.

Gateway and wallet send our order id in `reference`. The bank only has it inside the
narration, and we only trust it when the narration ends with a complete id (ORD + 7 digits),
so truncated or misspelled narrations are left for pass 2.

Pure function: DataFrames in, DataFrame out.
"""

import numpy as np
import pandas as pd

from src import config
from src.matching.schema import MATCH_COLUMNS

ORDER_ID_AT_END = r"(ORD\d{7})$"


def order_reference(settlements):
    """The order id each settlement row points to: `reference`, else a clean id in the narration."""
    from_narration = settlements["narration"].str.extract(ORDER_ID_AT_END, expand=False)
    return settlements["reference"].fillna(from_narration)


def allowed_channel(methods, channels):
    """True where the payment method can settle through that channel (e.g. CARD -> gateway only)."""
    allowed = [channel in config.CHANNELS_FOR_METHOD.get(method, [])
               for method, channel in zip(methods, channels)]
    return pd.Series(allowed, index=methods.index, dtype=bool)


def match_exact(sales, settlements):
    """Link settlement rows to orders through the order id the channel sent back.

    Payment rows become 'sale' links (or 'duplicate' if the order was already settled).
    Refund and chargeback rows become 'refund' / 'chargeback' links to their order.
    """
    rows = settlements[settlements["channel"].isin(config.PER_TRANSACTION_CHANNELS)].copy()
    rows["order_ref"] = order_reference(rows)
    rows = rows.drop(columns="store_id")  # the match uses the order's store

    order_columns = ["order_id", "store_id", "order_ts", "amount", "payment_method"]
    linked = rows.merge(sales[order_columns], left_on="order_ref", right_on="order_id")
    linked = linked[allowed_channel(linked["payment_method"], linked["channel"])].copy()

    linked["match_pass"] = 1
    linked["order_amount"] = linked["amount"]
    linked["settled_amount"] = linked["gross_amount"]
    linked["delay_days"] = (linked["settlement_ts"].dt.normalize()
                            - linked["order_ts"].dt.normalize()).dt.days

    # Payments: compare the amount. The earliest row is the sale; any later copy is a duplicate.
    payments = linked[linked["txn_type"] == "payment"].copy()
    payments["amount_diff"] = (payments["gross_amount"] - payments["amount"]).round(2)
    payments = payments.sort_values(["order_id", "settlement_ts", "settlement_id"])
    payments["link_type"] = np.where(payments["order_id"].duplicated(), "duplicate", "sale")
    gap = payments["amount_diff"].abs()
    payments["confidence"] = np.select(
        [gap == 0, gap <= config.ROUNDING_TOLERANCE],
        [config.CONFIDENCE["reference_exact"], config.CONFIDENCE["reference_rounding"]],
        default=config.CONFIDENCE["reference_amount_differs"],
    )

    # Refunds and chargebacks: their own link types, never treated as amount mismatches.
    adjustments = linked[linked["txn_type"].isin(["refund", "chargeback"])].copy()
    adjustments["link_type"] = adjustments["txn_type"]
    adjustments["confidence"] = config.CONFIDENCE["reference_exact"]
    adjustments["amount_diff"] = np.nan
    adjustments["delay_days"] = np.nan

    return pd.concat([payments[MATCH_COLUMNS], adjustments[MATCH_COLUMNS]], ignore_index=True)
