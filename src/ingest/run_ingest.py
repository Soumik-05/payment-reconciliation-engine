"""
run_ingest.py - entry point: loads the raw CSV files into data/recon.duckdb.

Run from the project root (after src/generate_data.py):

    python -m src.ingest.run_ingest

Steps:
  1. Read every raw file as text; trim spaces and turn blanks into NULL.
  2. Convert each settlement file into one standard shape (see parsers.py).
  3. Rebuild the database from scratch: stores, sales, settlements, plus raw_* copies.
  4. Print data-quality checks (see quality.py).

The ground_truth files are never read here: the matcher must not see the answers.
Column meanings are in docs/data_dictionary.md.
"""

from src import config, db
from src.ingest import parsers, quality

RAW_FILES = [
    "stores.csv",
    "pos_sales.csv",
    "settlement_gateway.csv",
    "settlement_wallet.csv",
    "bank_statement.csv",
    "payout_swiggy.csv",
    "payout_zomato.csv",
    "cash_deposits.csv",
]


def main():
    # 1. Read every raw file (never the ground_truth folder).
    raw_files = {}
    for file_name in RAW_FILES:
        raw_files[file_name] = parsers.clean_text(db.read_csv_as_text(config.RAW_DIR / file_name))
    stores = raw_files["stores.csv"]

    # 2. Convert to the standard shapes. Each parser also reports values it could not parse.
    sales, problems = parsers.parse_sales(raw_files["pos_sales.csv"])
    parsed = [
        parsers.parse_gateway(raw_files["settlement_gateway.csv"]),
        parsers.parse_wallet(raw_files["settlement_wallet.csv"], stores),
        parsers.parse_bank(raw_files["bank_statement.csv"]),
        parsers.parse_swiggy(raw_files["payout_swiggy.csv"], stores),
        parsers.parse_zomato(raw_files["payout_zomato.csv"], stores),
        parsers.parse_cash(raw_files["cash_deposits.csv"]),
    ]
    frames = []
    for table, file_problems in parsed:
        frames.append(table)
        problems = problems + file_problems
    settlements = parsers.combine_settlements(frames)

    # 3. Rebuild the database from scratch so the script is safe to re-run.
    con = db.fresh_database(config.DB_PATH)
    db.run_sql_file(con, "01_create_tables.sql")
    db.load_table(con, "stores", stores[parsers.STORE_COLUMNS])
    db.load_table(con, "sales", sales[parsers.SALES_COLUMNS])
    db.load_table(con, "settlements", settlements[parsers.STANDARD_COLUMNS])
    for file_name, raw in raw_files.items():
        db.save_raw_copy(con, "raw_" + file_name.removesuffix(".csv"), raw)
    loaded_counts = db.query_sql_file(con, "02_row_counts.sql")
    con.close()

    # 4. Report.
    rows_read = {file_name: len(raw) for file_name, raw in raw_files.items()}
    print(f"Loaded into {config.DB_PATH.relative_to(config.ROOT)}")
    print(quality.build_report(rows_read, loaded_counts, sales, settlements, problems))


if __name__ == "__main__":
    main()
