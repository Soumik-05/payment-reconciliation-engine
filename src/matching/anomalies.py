"""
anomalies.py - gives every problem found by the passes a reason code.

Reason codes:
  duplicate   the same order was settled more than once (or a payout counts extra orders)
  short_paid  settled less than the order amount (beyond rounding)
  over_paid   settled more than the order amount (beyond rounding)
  delayed     settled later than the channel promises
  missing     no settlement row could be this order's payment, in any channel
              (or a payout counts fewer orders / is absent)
  unconfirmed a possible settlement row exists but the match could not be proven
              (narration cut off before the store, or amount differs with no reference);
              the row and its candidate orders are in review_queue
  refund      money returned to the customer
  chargeback  money taken back by the card network / wallet after a dispute
  cash_short  cash deposit is less than POS cash for the day

Refunds and chargebacks are their own types: they are never reported as amount mismatches.

Pure function: DataFrames in, DataFrame out.
"""

import pandas as pd

from src import config
from src.matching.schema import ANOMALY_COLUMNS


def rows(table, reason_code, amount, detail):
    """Build anomaly rows from a table that has channel and store_id columns."""
    return pd.DataFrame({
        "reason_code": reason_code,
        "channel": table["channel"],
        "store_id": table["store_id"],
        "order_id": table["order_id"] if "order_id" in table else None,
        "settlement_id": table["settlement_id"] if "settlement_id" in table else None,
        "amount": amount,
        "detail": detail,
    })


def from_matches(matches):
    """duplicate, short_paid, over_paid, delayed, refund, chargeback on linked rows."""
    found = []

    duplicates = matches[matches["link_type"] == "duplicate"]
    found.append(rows(duplicates, "duplicate", duplicates["settled_amount"],
                      "order settled more than once"))

    # Amount and delay checks only make sense for single-transaction sale links.
    sales_links = matches[(matches["link_type"] == "sale")
                          & matches["channel"].isin(config.PER_TRANSACTION_CHANNELS)]

    short = sales_links[sales_links["amount_diff"] < -config.ROUNDING_TOLERANCE]
    found.append(rows(short, "short_paid", short["amount_diff"],
                      [f"settled {s:.2f} for an order of {o:.2f}"
                       for s, o in zip(short["settled_amount"], short["order_amount"])]))

    over = sales_links[sales_links["amount_diff"] > config.ROUNDING_TOLERANCE]
    found.append(rows(over, "over_paid", over["amount_diff"],
                      [f"settled {s:.2f} for an order of {o:.2f}"
                       for s, o in zip(over["settled_amount"], over["order_amount"])]))

    promised = sales_links["channel"].map(config.EXPECTED_DELAY_DAYS)
    late = sales_links[sales_links["delay_days"] > promised]
    found.append(rows(late, "delayed", late["order_amount"],
                      [f"settled T+{int(d)}, promised by T+{config.EXPECTED_DELAY_DAYS[c]}"
                       for d, c in zip(late["delay_days"], late["channel"])]))

    for link_type in ["refund", "chargeback"]:
        linked = matches[matches["link_type"] == link_type]
        found.append(rows(linked, link_type, linked["settled_amount"], f"{link_type} linked to its order"))
    return found


def from_unmatched(unmatched_sales, unmatched_settlements):
    """missing and unconfirmed orders, and refunds / chargebacks we could not link to an order."""
    found = []

    for status, reason_code, detail in [
        ("no_settlement_found", "missing", "no settlement row could be this order's payment"),
        ("unconfirmed", "unconfirmed", "possible settlement row found but not proven; see review_queue"),
    ]:
        orders = unmatched_sales[unmatched_sales["status"] == status].copy()
        # The order's channel is not known for sure (UPI may go to the gateway or the bank).
        orders["channel"] = ["/".join(config.CHANNELS_FOR_METHOD.get(method, [method.lower()]))
                             for method in orders["payment_method"]]
        found.append(rows(orders, reason_code, orders["amount"], detail))

    for link_type in ["refund", "chargeback"]:
        unlinked = unmatched_settlements[unmatched_settlements["status"] == f"{link_type}_no_reference"]
        unlinked = unlinked.assign(order_id=None)
        found.append(rows(unlinked, link_type, unlinked["gross_amount"],
                          f"{link_type} with no order reference"))
    return found


def from_batches(batch_exceptions):
    """Payout-level problems for Swiggy / Zomato (no single order can be named)."""
    found = []
    b = batch_exceptions.assign(order_id=None)

    def flagged(name):
        return b[b["flags"].str.contains(name, regex=False)]

    over = flagged("over_count")
    found.append(rows(over, "duplicate", over["gross_diff"],
                      [f"payout counts {p} orders, POS has {q}"
                       for p, q in zip(over["payout_orders"], over["pos_orders"])]))
    under = flagged("under_count")
    found.append(rows(under, "missing", under["gross_diff"],
                      [f"payout counts {p} orders, POS has {q}"
                       for p, q in zip(under["payout_orders"], under["pos_orders"])]))
    no_payout = flagged("missing_payout")
    found.append(rows(no_payout, "missing", -no_payout["pos_gross"], "no payout for this week"))
    gap = flagged("amount_gap")
    found.append(rows(gap[gap["gross_diff"] < 0], "short_paid", gap.loc[gap["gross_diff"] < 0, "gross_diff"],
                      "same order count, payout gross below POS"))
    found.append(rows(gap[gap["gross_diff"] > 0], "over_paid", gap.loc[gap["gross_diff"] > 0, "gross_diff"],
                      "same order count, payout gross above POS"))
    refunds = flagged("refund")
    found.append(rows(refunds, "refund", -refunds["refund_deducted"], "refunds deducted from payout"))
    return found


def from_cash(cash_results):
    """cash_short for deposits below POS cash, or days with no deposit at all."""
    c = cash_results.assign(channel="cash", order_id=None)
    short = c[c["status"].isin(["short", "no_deposit"])]
    detail = [f"POS cash {p:.2f}, deposited {d:.2f}" for p, d in zip(short["pos_cash"], short["deposited"])]
    return [rows(short, "cash_short", short["difference"], detail)]


def find_anomalies(matches, unmatched_sales, unmatched_settlements, batch_exceptions, cash_results):
    """All anomalies, one row each, with a reason code."""
    found = (from_matches(matches)
             + from_unmatched(unmatched_sales, unmatched_settlements)
             + from_batches(batch_exceptions)
             + from_cash(cash_results))
    found = [table for table in found if len(table) > 0]
    if not found:
        return pd.DataFrame(columns=ANOMALY_COLUMNS)
    return pd.concat(found, ignore_index=True)[ANOMALY_COLUMNS]
