"""
evaluate.py - scores the matcher against the answer key.

This is the ONLY code in the project that reads data/ground_truth/. It runs after the
matcher has finished and never feeds anything back into it.

Run from the project root (after src.matching.pipeline):

    python -m src.evaluation.evaluate

Link metrics compare (order_id, settlement_id) pairs:
  precision   share of the links we made that are right
  recall      share of the true links we found
  false links links we made that are wrong (the number that must stay near zero)
Results are written to data/processed/evaluation_*.csv.
"""

import pandas as pd

from src import config, db

PER_TRANSACTION_FILES = ["settlement_gateway.csv", "settlement_wallet.csv", "bank_statement.csv"]
# Delivery platforms pay one row per store-week, so their orders are matched per batch.
PLATFORM_PAYOUTS = ["payout_swiggy", "payout_zomato"]

# Which reason code the matcher should give each injected issue (order-level only).
EXPECTED_REASON = {
    "missing_settlement": ["missing"],
    "duplicate_settlement": ["duplicate"],
    "amount_mismatch": ["short_paid", "over_paid"],
    "refund": ["refund"],
    "chargeback": ["chargeback"],
}


# ---------------------------------------------------------------------------
# Pure metric functions
# ---------------------------------------------------------------------------
def true_links(labels):
    """The answer key's (order_id, settlement_id) pairs, without repeats."""
    linked = labels[labels["settlement_row_id"] != ""]
    pairs = linked[["order_id", "settlement_row_id"]].rename(columns={"settlement_row_id": "settlement_id"})
    return pairs.drop_duplicates()


def link_metrics(predicted, truth):
    """Precision, recall and counts for two tables of (order_id, settlement_id) pairs."""
    predicted_pairs = set(zip(predicted["order_id"], predicted["settlement_id"]))
    true_pairs = set(zip(truth["order_id"], truth["settlement_id"]))
    correct = len(predicted_pairs & true_pairs)
    return {
        "predicted_links": len(predicted_pairs),
        "true_links": len(true_pairs),
        "correct_links": correct,
        "false_links": len(predicted_pairs - true_pairs),
        "missed_links": len(true_pairs - predicted_pairs),
        "precision": correct / len(predicted_pairs) if predicted_pairs else None,
        "recall": correct / len(true_pairs) if true_pairs else None,
    }


def metrics_by_group(predicted, labels, group_column, review_ids):
    """link_metrics for each value of a label column (e.g. issue_type), plus review counts."""
    truth = true_links(labels)
    order_groups = labels.drop_duplicates("order_id")[["order_id", group_column]]
    results = []
    for group, orders in order_groups.groupby(group_column):
        ids = set(orders["order_id"])
        row = {group_column: group, "orders": len(ids)}
        row.update(link_metrics(predicted[predicted["order_id"].isin(ids)],
                                truth[truth["order_id"].isin(ids)]))
        row["orders_in_review"] = len(ids & review_ids)
        results.append(row)
    return pd.DataFrame(results)


def order_detection(labels, found):
    """For order-level issues in per-transaction files: did we flag the right reason code?

    precision       share of flagged orders that really have the issue
    detection_rate  share of injected issues we flagged (the recall of the flag)
    """
    orders = labels[labels["settlement_file"].isin(PER_TRANSACTION_FILES)].drop_duplicates("order_id")
    flagged = found[found["order_id"].notna()]
    results = []
    for issue, codes in EXPECTED_REASON.items():
        injected = set(orders.loc[orders["issue_type"] == issue, "order_id"])
        flagged_ids = set(flagged.loc[flagged["reason_code"].isin(codes), "order_id"])
        flagged_ids = flagged_ids & set(orders["order_id"])
        caught = injected & flagged_ids
        results.append({
            "issue_type": issue,
            "reason_codes": "/".join(codes),
            "injected": len(injected),
            "flagged": len(flagged_ids),
            "caught": len(caught),
            "false_alarms": len(flagged_ids - injected),
            "precision": len(caught) / len(flagged_ids) if flagged_ids else None,
            "detection_rate": len(caught) / len(injected) if injected else None,
        })
    return pd.DataFrame(results)


def cash_detection(cash_shortages, found):
    """Short deposit slips in the answer key vs slips flagged cash_short."""
    injected = set(cash_shortages["slip_no"])
    flagged = set(found.loc[found["reason_code"] == "cash_short", "settlement_id"])
    caught = injected & flagged
    return pd.DataFrame([{
        "issue_type": "deposit_short",
        "reason_codes": "cash_short",
        "injected": len(injected),
        "flagged": len(flagged),
        "caught": len(caught),
        "false_alarms": len(flagged - injected),
        "precision": len(caught) / len(flagged) if flagged else None,
        "detection_rate": len(caught) / len(injected) if injected else None,
    }])


def unconfirmed_check(labels, review_queue):
    """What the orders flagged unconfirmed really are, according to the answer key.

    truly_missing            the order was never settled (should have been "missing")
    true_row_in_candidates   its real settlement row is one of the rows sent to review with it
    paid_through_other_row   it was settled, but by a row not offered as a candidate
    """
    rows = review_queue[review_queue["reason"] == "unconfirmed"]
    candidate_pairs = set()
    for settlement_id, text in zip(rows["settlement_id"], rows["candidate_order_ids"]):
        for order_id in text.split(", "):
            candidate_pairs.add((order_id, settlement_id))
    flagged = {order_id for order_id, _ in candidate_pairs}

    missing = set(labels.loc[labels["issue_type"] == "missing_settlement", "order_id"])
    truth = true_links(labels)
    true_pairs = set(zip(truth["order_id"], truth["settlement_id"]))
    found_true_row = {order_id for order_id, settlement_id in candidate_pairs & true_pairs}
    return pd.DataFrame([{
        "unconfirmed_orders": len(flagged),
        "truly_missing": len(flagged & missing),
        "true_row_in_candidates": len(flagged & found_true_row),
        "paid_through_other_row": len(flagged - missing - found_true_row),
        "review_rows": len(rows),
    }])


def summary_shares(by_channel, unconfirmed):
    """Three shares worked out from the tables above, each with its part and whole.

    missed links in platform payouts   how many missed links are Swiggy/Zomato orders
    recall without platform payouts    recall over every other channel
    unconfirmed with true row offered  unconfirmed orders whose real payment was a candidate
    """
    platform = by_channel[by_channel["channel"].isin(PLATFORM_PAYOUTS)]
    others = by_channel[~by_channel["channel"].isin(PLATFORM_PAYOUTS)]
    flagged = unconfirmed.iloc[0]
    rows = [
        ("missed links in platform payouts",
         platform["missed_links"].sum(), by_channel["missed_links"].sum()),
        ("recall without platform payouts",
         others["correct_links"].sum(), others["true_links"].sum()),
        ("unconfirmed with true row offered",
         flagged["true_row_in_candidates"], flagged["unconfirmed_orders"]),
    ]
    table = pd.DataFrame(rows, columns=["measure", "part", "whole"])
    table["share"] = table["part"] / table["whole"]
    return table


def review_order_ids(review_queue):
    order_ids = set()
    for text in review_queue["candidate_order_ids"]:
        order_ids.update(text.split(", "))
    return order_ids


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------
def print_table(title, table):
    print(f"\n{title}")
    print(table.to_string(index=False, float_format=lambda x: f"{x:.4f}"))


def main():
    labels = db.read_csv_as_text(config.GROUND_TRUTH_DIR / "labels.csv")
    cash_shortages = db.read_csv_as_text(config.GROUND_TRUTH_DIR / "cash_shortages.csv")

    con = db.connect(config.DB_PATH, read_only=True)
    matches = db.read_table(con, "matches")
    review_queue = db.read_table(con, "review_queue")
    found = db.read_table(con, "anomalies")
    con.close()

    review_ids = review_order_ids(review_queue)
    labels["channel"] = labels["settlement_file"].str.removesuffix(".csv")

    overall = pd.DataFrame([link_metrics(matches, true_links(labels))])
    overall["orders_in_review"] = len(review_ids)
    by_issue = metrics_by_group(matches, labels, "issue_type", review_ids)
    by_channel = metrics_by_group(matches, labels, "channel", review_ids)
    detection = pd.concat([order_detection(labels, found), cash_detection(cash_shortages, found)],
                          ignore_index=True)
    unconfirmed = unconfirmed_check(labels, review_queue)
    summary = summary_shares(by_channel, unconfirmed)

    print_table("Overall link quality", overall)
    print_table("By injected issue type", by_issue)
    print_table("By settlement channel", by_channel)
    print_table("Issue detection (did we give the right reason code?)", detection)
    print_table("Orders flagged unconfirmed: what they really are", unconfirmed)
    print_table("Summary shares (share = part / whole)", summary)

    config.PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
    outputs = {"overall": overall, "by_issue": by_issue, "by_channel": by_channel,
               "detection": detection, "unconfirmed": unconfirmed, "summary": summary}
    for name, table in outputs.items():
        table.to_csv(config.PROCESSED_DIR / f"evaluation_{name}.csv", index=False)
    print(f"\nSaved to {config.PROCESSED_DIR.relative_to(config.ROOT)}/evaluation_*.csv")


if __name__ == "__main__":
    main()
