"""
pipeline.py - entry point: runs the four matching passes and saves the results.

Run from the project root (after src.ingest.run_ingest):

    python -m src.matching.pipeline

run_matching() is pure (DataFrames in, DataFrames out); main() reads and writes DuckDB.
The ground truth is never read here.
"""

import pandas as pd

from src import config, db
from src.matching import anomalies, batch, cash, exact, rules, unconfirmed, unmatched

OUTPUT_TABLES = ["matches", "review_queue", "unmatched_sales", "unmatched_settlements",
                 "batch_exceptions", "anomalies"]


def run_matching(sales, settlements):
    """Run every pass in order and return a dict of result tables."""
    # Pass 1: our order id echoed back by the channel.
    pass1 = exact.match_exact(sales, settlements)

    # Pass 2: only orders without a sale link, and settlement rows not yet used.
    sold_in_pass1 = pass1.loc[pass1["link_type"] == "sale", "order_id"]
    left_sales = sales[~sales["order_id"].isin(sold_in_pass1)]
    left_settlements = settlements[~settlements["settlement_id"].isin(pass1["settlement_id"])]
    pass2, review_queue = rules.match_rules(left_sales, left_settlements)

    # Passes 3 and 4 work on channels passes 1 and 2 never touch.
    pass3, batch_exceptions = batch.check_batches(sales, settlements)
    pass4, cash_results = cash.check_cash(sales, settlements)

    matches = pd.concat([pass1, pass2, pass3, pass4], ignore_index=True)

    # Orders still unsettled: is there a possible (but unproven) settlement for them?
    # Only orders and rows not linked and not already in review are considered.
    in_review = unmatched.review_order_ids(review_queue)
    sold = matches.loc[matches["link_type"] == "sale", "order_id"]
    open_orders = sales[~sales["order_id"].isin(sold) & ~sales["order_id"].isin(in_review)]
    used_rows = set(matches["settlement_id"]) | set(review_queue["settlement_id"])
    open_rows = settlements[~settlements["settlement_id"].isin(used_rows)]
    review_queue = pd.concat([review_queue, unconfirmed.find_unconfirmed(open_orders, open_rows)],
                             ignore_index=True)

    unmatched_sales = unmatched.find_unmatched_sales(sales, matches, review_queue)
    unmatched_settlements = unmatched.find_unmatched_settlements(settlements, matches, review_queue)
    found = anomalies.find_anomalies(matches, unmatched_sales, unmatched_settlements,
                                     batch_exceptions, cash_results)
    return {
        "matches": matches,
        "review_queue": review_queue,
        "unmatched_sales": unmatched_sales,
        "unmatched_settlements": unmatched_settlements,
        "batch_exceptions": batch_exceptions,
        "anomalies": found,
    }


def print_summary(sales, settlements, results):
    matches = results["matches"]
    print("Rows written")
    for name in OUTPUT_TABLES:
        print(f"  {name:<24} {len(results[name]):>8,}")

    print("\nLinks by pass and type")
    print(matches.groupby(["match_pass", "link_type"]).size().to_string())

    sold = matches.loc[matches["link_type"] == "sale", "order_id"].nunique()
    print(f"\nOrders with a sale link: {sold:,} of {len(sales):,} ({sold / len(sales):.2%})")
    print(f"Settlement rows linked:  {matches['settlement_id'].nunique():,} of {len(settlements):,}")

    print("\nReview queue rows by reason")
    print(results["review_queue"].groupby(["reason", "sub_reason"]).size().to_string())
    print("\nUnmatched sales by status")
    print(results["unmatched_sales"]["status"].value_counts().to_string())
    print("\nUnmatched settlement rows by status")
    print(results["unmatched_settlements"]["status"].value_counts().to_string())
    print("\nAnomalies by reason code")
    print(results["anomalies"]["reason_code"].value_counts().to_string())


def main():
    con = db.connect(config.DB_PATH)
    sales = db.read_table(con, "sales")
    settlements = db.read_table(con, "settlements")

    results = run_matching(sales, settlements)

    db.run_sql_file(con, "03_create_result_tables.sql")
    for name in OUTPUT_TABLES:
        db.load_table(con, name, results[name])
    con.close()

    print_summary(sales, settlements, results)


if __name__ == "__main__":
    main()
