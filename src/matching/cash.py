"""
cash.py - Pass 4: daily POS cash per store vs the cash deposit for that day.

Status per store and day:
  ok          deposit equals POS cash (within tolerance)
  short       deposit is less than POS cash
  over        deposit is more than POS cash
  no_deposit  POS has cash sales but nothing was deposited
  no_sales    a deposit with no POS cash sales that day

Cash orders are linked to their day's deposit slip; the link is less confident when the
deposit does not agree with POS.

Pure function: DataFrames in, DataFrames out.
"""

import numpy as np

from src import config
from src.matching.schema import CASH_COLUMNS, MATCH_COLUMNS

DAY_KEYS = ["store_id", "business_date"]


def check_cash(sales, settlements):
    """Returns (matches for cash orders, cash_results with one row per store per day)."""
    pos = sales[sales["payment_method"] == "CASH"].copy()
    pos["business_date"] = pos["order_ts"].dt.normalize()
    daily = pos.groupby(DAY_KEYS, as_index=False).agg(
        pos_orders=("order_id", "count"), pos_cash=("amount", "sum"))

    deposits = settlements[settlements["channel"] == "cash"]
    deposits = deposits[["settlement_id", "store_id", "period_start", "settlement_ts", "gross_amount"]]
    deposits = deposits.rename(columns={"period_start": "business_date", "gross_amount": "deposited"})

    days = deposits.merge(daily, on=DAY_KEYS, how="outer")
    days["pos_orders"] = days["pos_orders"].fillna(0).astype(int)
    days["pos_cash"] = days["pos_cash"].fillna(0).round(2)
    days["deposited"] = days["deposited"].fillna(0).round(2)
    days["difference"] = (days["deposited"] - days["pos_cash"]).round(2)
    days["status"] = np.select(
        [days["settlement_id"].isna(),
         days["pos_orders"] == 0,
         days["difference"] < -config.CASH_TOLERANCE,
         days["difference"] > config.CASH_TOLERANCE],
        ["no_deposit", "no_sales", "short", "over"],
        default="ok",
    )

    # Link every cash order to its day's deposit slip.
    with_deposit = days[days["settlement_id"].notna()]
    matches = pos.merge(with_deposit[DAY_KEYS + ["settlement_id", "settlement_ts", "status"]],
                        on=DAY_KEYS)
    matches["channel"] = "cash"
    matches["link_type"] = "sale"
    matches["match_pass"] = 4
    matches["confidence"] = np.where(matches["status"] == "ok",
                                     config.CONFIDENCE["cash_ok"], config.CONFIDENCE["cash_mismatch"])
    matches["order_amount"] = matches["amount"]
    matches["settled_amount"] = None   # one deposit covers many orders
    matches["amount_diff"] = None
    matches["delay_days"] = (matches["settlement_ts"].dt.normalize() - matches["business_date"]).dt.days

    return matches[MATCH_COLUMNS], days[CASH_COLUMNS].reset_index(drop=True)
