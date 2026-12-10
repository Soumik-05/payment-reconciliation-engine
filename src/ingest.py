"""
ingest.py - loads the raw CSV files into one DuckDB database, ready for matching.

Run from the project root (after src/generate_data.py):   python src/ingest.py

Steps:
  1. Read every raw file as text, strip leading/trailing spaces, turn blanks into NULL.
  2. Convert each settlement file into one standard shape: paise -> rupees,
     every date format -> TIMESTAMP, each channel's store id -> our STOREnn id.
  3. Rebuild data/recon.duckdb from scratch: tables stores, sales, settlements,
     plus raw_* tables holding each file exactly as read (as text), so no detail is lost.
  4. Print data-quality checks.

The ground_truth files are never read here: the matcher must not see the answers.
Column meanings are in docs/data_dictionary.md.
"""

from pathlib import Path

import duckdb
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
RAW_DIR = ROOT / "data" / "raw"
SQL_DIR = ROOT / "sql"
DB_PATH = ROOT / "data" / "recon.duckdb"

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

STORE_COLUMNS = ["store_id", "store_name", "store_format", "city", "store_manager",
                 "wallet_outlet_id", "swiggy_restaurant_id", "zomato_res_id"]
SALES_COLUMNS = ["order_id", "store_id", "order_ts", "amount", "payment_method", "customer_ref"]

# The standard settlement table, in the same column order as sql/01_create_tables.sql,
# with the pandas type each column must have before loading.
STANDARD_TYPES = {
    "settlement_id": "string",
    "channel": "string",
    "txn_type": "string",
    "store_id": "string",
    "txn_ts": "datetime64[ns]",
    "settlement_ts": "datetime64[ns]",
    "gross_amount": "float64",
    "fee": "float64",
    "net_amount": "float64",
    "reference": "string",
    "narration": "string",
    "batch_id": "string",
    "period_start": "datetime64[ns]",
    "period_end": "datetime64[ns]",
    "order_count": "Int64",          # whole numbers that may be blank
    "source_file": "string",
}
STANDARD_COLUMNS = list(STANDARD_TYPES)

# Every value that was in a file but could not be converted is counted here.
PARSE_PROBLEMS = []


# ---------------------------------------------------------------------------
# Reading and converting
# ---------------------------------------------------------------------------
def read_raw(file_name):
    """Read a CSV with every value as text, trim spaces, and turn blanks into NULL."""
    df = pd.read_csv(RAW_DIR / file_name, dtype=str, keep_default_na=False)
    df.columns = df.columns.str.strip()
    for column in df.columns:
        df[column] = df[column].str.strip()
    return df.replace("", None)


def record_problems(original, converted, file_name, column, problem):
    """Count values that were present in the file but became empty after converting."""
    count = int((original.notna() & converted.isna()).sum())
    PARSE_PROBLEMS.append({"file": file_name, "column": column,
                           "problem": problem, "count": count})


def to_timestamp(values, date_format, file_name, column):
    """Parse text dates with one exact format. Anything that does not fit becomes NULL."""
    parsed = pd.to_datetime(values, format=date_format, errors="coerce")
    record_problems(values, parsed, file_name, column, "unparseable date")
    return parsed


def to_number(values, file_name, column):
    """Parse text numbers. Anything that is not a number becomes NULL."""
    numbers = pd.to_numeric(values, errors="coerce")
    record_problems(values, numbers, file_name, column, "unparseable number")
    return numbers


# ---------------------------------------------------------------------------
# One function per file: raw columns -> standard columns
# ---------------------------------------------------------------------------
def normalize_sales(raw):
    f = "pos_sales.csv"
    return pd.DataFrame({
        "order_id": raw["order_id"],
        "store_id": raw["store_id"],
        "order_ts": to_timestamp(raw["order_ts"], "%Y-%m-%d %H:%M:%S", f, "order_ts"),
        "amount": to_number(raw["amount"], f, "amount"),
        "payment_method": raw["payment_method"].str.upper(),
        "customer_ref": raw["customer_ref"],
    })


def normalize_gateway(raw):
    """Gateway: rupees, ISO dates, store_code is already our store id."""
    f = "settlement_gateway.csv"
    df = pd.DataFrame({
        "settlement_id": raw["txn_id"],
        "channel": "gateway",
        "txn_type": raw["txn_type"].str.lower(),
        "store_id": raw["store_code"],
        "txn_ts": to_timestamp(raw["txn_time"], "%Y-%m-%dT%H:%M:%S", f, "txn_time"),
        "settlement_ts": to_timestamp(raw["settlement_date"], "%Y-%m-%d", f, "settlement_date"),
        "gross_amount": to_number(raw["gross_amount"], f, "gross_amount"),
        "fee": to_number(raw["mdr_fee"], f, "mdr_fee") + to_number(raw["gst_on_fee"], f, "gst_on_fee"),
        "net_amount": to_number(raw["net_amount"], f, "net_amount"),
        "reference": raw["merchant_order_ref"],
        "batch_id": raw["settlement_batch_id"],
        "source_file": f,
    })
    return df.reindex(columns=STANDARD_COLUMNS)  # adds the unused standard columns as blank


def normalize_wallet(raw, stores):
    """Wallet: amounts in PAISE, DD/MM/YYYY dates, its own outlet ids."""
    f = "settlement_wallet.csv"
    store_of_outlet = dict(zip(stores["wallet_outlet_id"], stores["store_id"]))
    fee_paise = to_number(raw["FeePaise"], f, "FeePaise") + to_number(raw["TaxPaise"], f, "TaxPaise")
    df = pd.DataFrame({
        "settlement_id": raw["WalletTxnID"],
        "channel": "wallet",
        "txn_type": raw["TxnType"].str.lower(),
        "store_id": raw["OutletID"].map(store_of_outlet),
        "txn_ts": to_timestamp(raw["TxnDate"], "%d/%m/%Y %H:%M:%S", f, "TxnDate"),
        "settlement_ts": to_timestamp(raw["PayoutDate"], "%d/%m/%Y", f, "PayoutDate"),
        "gross_amount": to_number(raw["AmountPaise"], f, "AmountPaise") / 100,
        "fee": fee_paise / 100,
        "net_amount": to_number(raw["NetPaise"], f, "NetPaise") / 100,
        "reference": raw["MerchantTxnRef"],
        "source_file": f,
    })
    return df.reindex(columns=STANDARD_COLUMNS)


def normalize_bank(raw):
    """Bank statement: DD/MM/YY dates; order id and store are only inside the narration."""
    f = "bank_statement.csv"
    deposit = to_number(raw["Deposit Amt"], f, "Deposit Amt").fillna(0)
    withdrawal = to_number(raw["Withdrawal Amt"], f, "Withdrawal Amt").fillna(0)
    amount = deposit - withdrawal  # money out of the account shows as a negative amount
    df = pd.DataFrame({
        "settlement_id": raw["Tran Id"],
        "channel": "bank",
        "txn_type": np.where(withdrawal > 0, "debit", "payment"),
        "txn_ts": to_timestamp(raw["Txn Date"], "%d/%m/%y", f, "Txn Date"),
        "settlement_ts": to_timestamp(raw["Value Date"], "%d/%m/%y", f, "Value Date"),
        "gross_amount": amount,
        "fee": 0.0,
        "net_amount": amount,
        "narration": raw["Narration"],
        "source_file": f,
    })
    return df.reindex(columns=STANDARD_COLUMNS)


def normalize_swiggy(raw, stores):
    """Swiggy: one row per store per week, ISO dates, its own restaurant ids."""
    f = "payout_swiggy.csv"
    store_of_restaurant = dict(zip(stores["swiggy_restaurant_id"], stores["store_id"]))
    commission = (to_number(raw["commission"], f, "commission")
                  + to_number(raw["gst_on_commission"], f, "gst_on_commission"))
    df = pd.DataFrame({
        "settlement_id": raw["payout_ref"],
        "channel": "swiggy",
        "txn_type": "payout",
        "store_id": raw["restaurant_id"].map(store_of_restaurant),
        "settlement_ts": to_timestamp(raw["payout_date"], "%Y-%m-%d", f, "payout_date"),
        "gross_amount": to_number(raw["order_value"], f, "order_value"),
        "fee": commission,
        "net_amount": to_number(raw["net_payout"], f, "net_payout"),
        "batch_id": raw["payout_ref"],
        "period_start": to_timestamp(raw["cycle_start"], "%Y-%m-%d", f, "cycle_start"),
        "period_end": to_timestamp(raw["cycle_end"], "%Y-%m-%d", f, "cycle_end"),
        "order_count": to_number(raw["total_orders"], f, "total_orders"),
        "source_file": f,
    })
    return df.reindex(columns=STANDARD_COLUMNS)


def normalize_zomato(raw, stores):
    """Zomato: one row per store per week, DD/MM/YYYY dates, period as text 'dd Mon yyyy - dd Mon yyyy'."""
    f = "payout_zomato.csv"
    store_of_res = dict(zip(stores["zomato_res_id"], stores["store_id"]))
    period = raw["Period"].str.split(" - ", expand=True)  # column 0 = start, column 1 = end
    commission = (to_number(raw["Commission (Rs)"], f, "Commission (Rs)")
                  + to_number(raw["GST on Commission (Rs)"], f, "GST on Commission (Rs)"))
    df = pd.DataFrame({
        "settlement_id": raw["Payout ID"],
        "channel": "zomato",
        "txn_type": "payout",
        "store_id": raw["Res ID"].map(store_of_res),
        "settlement_ts": to_timestamp(raw["Settlement Date"], "%d/%m/%Y", f, "Settlement Date"),
        "gross_amount": to_number(raw["Gross Sales (Rs)"], f, "Gross Sales (Rs)"),
        "fee": commission,
        "net_amount": to_number(raw["Final Payout (Rs)"], f, "Final Payout (Rs)"),
        "batch_id": raw["Payout ID"],
        "period_start": to_timestamp(period[0], "%d %b %Y", f, "Period (start)"),
        "period_end": to_timestamp(period[1], "%d %b %Y", f, "Period (end)"),
        "order_count": to_number(raw["Orders"], f, "Orders"),
        "source_file": f,
    })
    return df.reindex(columns=STANDARD_COLUMNS)


def normalize_cash(raw):
    """Cash: one deposit per store per day, dates like 02-Jan-2026."""
    f = "cash_deposits.csv"
    business_date = to_timestamp(raw["business_date"], "%d-%b-%Y", f, "business_date")
    amount = to_number(raw["amount_deposited"], f, "amount_deposited")
    df = pd.DataFrame({
        "settlement_id": raw["slip_no"],
        "channel": "cash",
        "txn_type": "deposit",
        "store_id": raw["store_id"],
        "settlement_ts": to_timestamp(raw["deposit_date"], "%d-%b-%Y", f, "deposit_date"),
        "gross_amount": amount,
        "fee": 0.0,
        "net_amount": amount,
        "period_start": business_date,
        "period_end": business_date,
        "source_file": f,
    })
    return df.reindex(columns=STANDARD_COLUMNS)


# ---------------------------------------------------------------------------
# Loading into DuckDB
# ---------------------------------------------------------------------------
def read_sql(file_name):
    return (SQL_DIR / file_name).read_text(encoding="utf-8")


def load_table(con, table_name, df):
    """Insert a DataFrame into an existing table (columns must be in the table's order)."""
    con.register("incoming", df)
    con.execute(f"INSERT INTO {table_name} SELECT * FROM incoming")
    con.unregister("incoming")


def save_raw_copy(con, file_name, df):
    """Keep each file exactly as read (all text) in a raw_<file> table."""
    table_name = "raw_" + file_name.removesuffix(".csv")
    con.register("incoming", df)
    con.execute(f"CREATE TABLE {table_name} AS SELECT * FROM incoming")
    con.unregister("incoming")


# ---------------------------------------------------------------------------
# Data-quality report
# ---------------------------------------------------------------------------
def print_quality_report(raw_files, sales, settlements, loaded_counts):
    print("\n1. Rows in vs out per file")
    loaded = dict(zip(loaded_counts["source_file"], loaded_counts["rows_loaded"]))
    for file_name, raw in raw_files.items():
        rows_out = loaded.get(file_name, 0)
        status = "OK" if rows_out == len(raw) else "MISMATCH"
        print(f"  {file_name:<26} in {len(raw):>8,}   out {rows_out:>8,}   {status}")

    print("\n2. Null counts")
    print("  settlements, by channel (blanks by design are listed in docs/data_dictionary.md):")
    nulls = settlements.isna().groupby(settlements["channel"]).sum().T
    print("  " + nulls.to_string().replace("\n", "\n  "))
    print("  sales:")
    print("  " + sales.isna().sum().to_string().replace("\n", "\n  "))

    print("\n3. Duplicates")
    print(f"  sales: repeated order_id                    {sales['order_id'].duplicated().sum():>6,}")
    repeated_ids = settlements.duplicated(["channel", "settlement_id"]).sum()
    print(f"  settlements: repeated settlement_id         {repeated_ids:>6,}")
    # Same channel, store, time, period, amount, reference and narration = probably settled twice.
    same_content = ["channel", "txn_type", "store_id", "txn_ts", "period_start",
                    "gross_amount", "reference", "narration"]
    repeats = settlements[settlements.duplicated(same_content)]
    print(f"  settlements: same content, different id     {len(repeats):>6,}")
    for channel, count in repeats["channel"].value_counts().items():
        print(f"      {channel:<10} {count:>6,}")

    print("\n4. Unparseable dates (value present in file but did not parse)")
    problems = pd.DataFrame(PARSE_PROBLEMS)
    dates = problems[problems["problem"] == "unparseable date"]
    for row in dates.itertuples(index=False):
        print(f"  {row.file:<26} {row.column:<18} {row.count:>6,}")
    numbers = problems[problems["problem"] == "unparseable number"]
    print(f"  (unparseable numbers across all files: {numbers['count'].sum():,})")


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def main():
    # 1. Read every raw file (never the ground_truth folder).
    raw_files = {file_name: read_raw(file_name) for file_name in RAW_FILES}
    stores = raw_files["stores.csv"]

    # 2. Convert to the standard shapes.
    sales = normalize_sales(raw_files["pos_sales.csv"])
    settlements = pd.concat([
        normalize_gateway(raw_files["settlement_gateway.csv"]),
        normalize_wallet(raw_files["settlement_wallet.csv"], stores),
        normalize_bank(raw_files["bank_statement.csv"]),
        normalize_swiggy(raw_files["payout_swiggy.csv"], stores),
        normalize_zomato(raw_files["payout_zomato.csv"], stores),
        normalize_cash(raw_files["cash_deposits.csv"]),
    ], ignore_index=True)
    settlements = settlements.astype(STANDARD_TYPES)
    for money_column in ["gross_amount", "fee", "net_amount"]:
        settlements[money_column] = settlements[money_column].round(2)

    # 3. Rebuild the database from scratch so the script is safe to re-run.
    for old_file in [DB_PATH, Path(str(DB_PATH) + ".wal")]:
        old_file.unlink(missing_ok=True)
    con = duckdb.connect(str(DB_PATH))
    con.execute(read_sql("01_create_tables.sql"))
    load_table(con, "stores", stores[STORE_COLUMNS])
    load_table(con, "sales", sales[SALES_COLUMNS])
    load_table(con, "settlements", settlements[STANDARD_COLUMNS])
    for file_name, raw in raw_files.items():
        save_raw_copy(con, file_name, raw)
    loaded_counts = con.execute(read_sql("02_row_counts.sql")).df()
    con.close()

    print(f"Loaded into {DB_PATH.relative_to(ROOT)}")
    print_quality_report(raw_files, sales, settlements, loaded_counts)


if __name__ == "__main__":
    main()
