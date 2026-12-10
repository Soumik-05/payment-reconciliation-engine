"""
parsers.py - turns each raw file into a standard table.

Pure functions only: DataFrames in, DataFrames out. No files, no database.
Each parse_* function returns (table, problems), where problems lists every value that
was present in the file but could not be converted (an unparseable date or number).
"""

import numpy as np
import pandas as pd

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


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def clean_text(raw):
    """Trim spaces from column names and every value, and turn blanks into NULL."""
    df = raw.copy()
    df.columns = df.columns.str.strip()
    for column in df.columns:
        df[column] = df[column].str.strip()
    return df.replace("", None)


def record_problems(original, converted, file_name, column, problem, problems):
    """Count values that were present in the file but became empty after converting."""
    count = int((original.notna() & converted.isna()).sum())
    problems.append({"file": file_name, "column": column, "problem": problem, "count": count})


def to_timestamp(values, date_format, file_name, column, problems):
    """Parse text dates with one exact format. Anything that does not fit becomes NULL."""
    parsed = pd.to_datetime(values, format=date_format, errors="coerce")
    record_problems(values, parsed, file_name, column, "unparseable date", problems)
    return parsed


def to_number(values, file_name, column, problems):
    """Parse text numbers. Anything that is not a number becomes NULL."""
    numbers = pd.to_numeric(values, errors="coerce")
    record_problems(values, numbers, file_name, column, "unparseable number", problems)
    return numbers


# ---------------------------------------------------------------------------
# One function per file
# ---------------------------------------------------------------------------
def parse_sales(raw):
    f = "pos_sales.csv"
    problems = []
    df = pd.DataFrame({
        "order_id": raw["order_id"],
        "store_id": raw["store_id"],
        "order_ts": to_timestamp(raw["order_ts"], "%Y-%m-%d %H:%M:%S", f, "order_ts", problems),
        "amount": to_number(raw["amount"], f, "amount", problems),
        "payment_method": raw["payment_method"].str.upper(),
        "customer_ref": raw["customer_ref"],
    })
    return df, problems


def parse_gateway(raw):
    """Gateway: rupees, ISO dates, store_code is already our store id."""
    f = "settlement_gateway.csv"
    problems = []
    df = pd.DataFrame({
        "settlement_id": raw["txn_id"],
        "channel": "gateway",
        "txn_type": raw["txn_type"].str.lower(),
        "store_id": raw["store_code"],
        "txn_ts": to_timestamp(raw["txn_time"], "%Y-%m-%dT%H:%M:%S", f, "txn_time", problems),
        "settlement_ts": to_timestamp(raw["settlement_date"], "%Y-%m-%d", f,
                                      "settlement_date", problems),
        "gross_amount": to_number(raw["gross_amount"], f, "gross_amount", problems),
        "fee": (to_number(raw["mdr_fee"], f, "mdr_fee", problems)
                + to_number(raw["gst_on_fee"], f, "gst_on_fee", problems)),
        "net_amount": to_number(raw["net_amount"], f, "net_amount", problems),
        "reference": raw["merchant_order_ref"],
        "batch_id": raw["settlement_batch_id"],
        "source_file": f,
    })
    return df.reindex(columns=STANDARD_COLUMNS), problems  # reindex adds unused columns as blank


def parse_wallet(raw, stores):
    """Wallet: amounts in PAISE, DD/MM/YYYY dates, its own outlet ids."""
    f = "settlement_wallet.csv"
    problems = []
    store_of_outlet = dict(zip(stores["wallet_outlet_id"], stores["store_id"]))
    df = pd.DataFrame({
        "settlement_id": raw["WalletTxnID"],
        "channel": "wallet",
        "txn_type": raw["TxnType"].str.lower(),
        "store_id": raw["OutletID"].map(store_of_outlet),
        "txn_ts": to_timestamp(raw["TxnDate"], "%d/%m/%Y %H:%M:%S", f, "TxnDate", problems),
        "settlement_ts": to_timestamp(raw["PayoutDate"], "%d/%m/%Y", f, "PayoutDate", problems),
        "gross_amount": to_number(raw["AmountPaise"], f, "AmountPaise", problems) / 100,
        "fee": (to_number(raw["FeePaise"], f, "FeePaise", problems)
                + to_number(raw["TaxPaise"], f, "TaxPaise", problems)) / 100,
        "net_amount": to_number(raw["NetPaise"], f, "NetPaise", problems) / 100,
        "reference": raw["MerchantTxnRef"],
        "source_file": f,
    })
    return df.reindex(columns=STANDARD_COLUMNS), problems


def parse_bank(raw):
    """Bank statement: DD/MM/YY dates; order id and store are only inside the narration."""
    f = "bank_statement.csv"
    problems = []
    deposit = to_number(raw["Deposit Amt"], f, "Deposit Amt", problems).fillna(0)
    withdrawal = to_number(raw["Withdrawal Amt"], f, "Withdrawal Amt", problems).fillna(0)
    amount = deposit - withdrawal  # money out of the account shows as a negative amount
    df = pd.DataFrame({
        "settlement_id": raw["Tran Id"],
        "channel": "bank",
        "txn_type": np.where(withdrawal > 0, "debit", "payment"),
        "txn_ts": to_timestamp(raw["Txn Date"], "%d/%m/%y", f, "Txn Date", problems),
        "settlement_ts": to_timestamp(raw["Value Date"], "%d/%m/%y", f, "Value Date", problems),
        "gross_amount": amount,
        "fee": 0.0,
        "net_amount": amount,
        "narration": raw["Narration"],
        "source_file": f,
    })
    return df.reindex(columns=STANDARD_COLUMNS), problems


def parse_swiggy(raw, stores):
    """Swiggy: one row per store per week, ISO dates, its own restaurant ids."""
    f = "payout_swiggy.csv"
    problems = []
    store_of_restaurant = dict(zip(stores["swiggy_restaurant_id"], stores["store_id"]))
    df = pd.DataFrame({
        "settlement_id": raw["payout_ref"],
        "channel": "swiggy",
        "txn_type": "payout",
        "store_id": raw["restaurant_id"].map(store_of_restaurant),
        "settlement_ts": to_timestamp(raw["payout_date"], "%Y-%m-%d", f, "payout_date", problems),
        "gross_amount": to_number(raw["order_value"], f, "order_value", problems),
        "fee": (to_number(raw["commission"], f, "commission", problems)
                + to_number(raw["gst_on_commission"], f, "gst_on_commission", problems)),
        "net_amount": to_number(raw["net_payout"], f, "net_payout", problems),
        "batch_id": raw["payout_ref"],
        "period_start": to_timestamp(raw["cycle_start"], "%Y-%m-%d", f, "cycle_start", problems),
        "period_end": to_timestamp(raw["cycle_end"], "%Y-%m-%d", f, "cycle_end", problems),
        "order_count": to_number(raw["total_orders"], f, "total_orders", problems),
        "source_file": f,
    })
    return df.reindex(columns=STANDARD_COLUMNS), problems


def parse_zomato(raw, stores):
    """Zomato: one row per store per week, DD/MM/YYYY dates, period as text 'dd Mon yyyy - dd Mon yyyy'."""
    f = "payout_zomato.csv"
    problems = []
    store_of_res = dict(zip(stores["zomato_res_id"], stores["store_id"]))
    period = raw["Period"].str.split(" - ", expand=True)  # column 0 = start, column 1 = end
    df = pd.DataFrame({
        "settlement_id": raw["Payout ID"],
        "channel": "zomato",
        "txn_type": "payout",
        "store_id": raw["Res ID"].map(store_of_res),
        "settlement_ts": to_timestamp(raw["Settlement Date"], "%d/%m/%Y", f,
                                      "Settlement Date", problems),
        "gross_amount": to_number(raw["Gross Sales (Rs)"], f, "Gross Sales (Rs)", problems),
        "fee": (to_number(raw["Commission (Rs)"], f, "Commission (Rs)", problems)
                + to_number(raw["GST on Commission (Rs)"], f, "GST on Commission (Rs)", problems)),
        "net_amount": to_number(raw["Final Payout (Rs)"], f, "Final Payout (Rs)", problems),
        "batch_id": raw["Payout ID"],
        "period_start": to_timestamp(period[0], "%d %b %Y", f, "Period (start)", problems),
        "period_end": to_timestamp(period[1], "%d %b %Y", f, "Period (end)", problems),
        "order_count": to_number(raw["Orders"], f, "Orders", problems),
        "source_file": f,
    })
    return df.reindex(columns=STANDARD_COLUMNS), problems


def parse_cash(raw):
    """Cash: one deposit per store per day, dates like 02-Jan-2026."""
    f = "cash_deposits.csv"
    problems = []
    business_date = to_timestamp(raw["business_date"], "%d-%b-%Y", f, "business_date", problems)
    deposit_date = to_timestamp(raw["deposit_date"], "%d-%b-%Y", f, "deposit_date", problems)
    amount = to_number(raw["amount_deposited"], f, "amount_deposited", problems)
    df = pd.DataFrame({
        "settlement_id": raw["slip_no"],
        "channel": "cash",
        "txn_type": "deposit",
        "store_id": raw["store_id"],
        "settlement_ts": deposit_date,
        "gross_amount": amount,
        "fee": 0.0,
        "net_amount": amount,
        "period_start": business_date,
        "period_end": business_date,
        "source_file": f,
    })
    return df.reindex(columns=STANDARD_COLUMNS), problems


def combine_settlements(frames):
    """Stack the per-file tables into one, with fixed column types and money rounded to paise."""
    settlements = pd.concat(frames, ignore_index=True).astype(STANDARD_TYPES)
    for money_column in ["gross_amount", "fee", "net_amount"]:
        settlements[money_column] = settlements[money_column].round(2)
    return settlements
