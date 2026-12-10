"""
generate_data.py - creates all synthetic data for the Payment Reconciliation Engine.

Run from the project root:   python src/generate_data.py

Files written (all synthetic, modelled on Indian payment formats):
  data/raw/stores.csv                  store master, incl. each channel's own store id
  data/raw/pos_sales.csv               POS sales ledger (~100,000 orders)
  data/raw/settlement_gateway.csv      UPI + card gateway: one row per transaction, rupees, ISO dates
  data/raw/settlement_wallet.csv       wallet: one row per transaction, PAISE, DD/MM/YYYY dates
  data/raw/bank_statement.csv          UPI paid to the store's bank QR, with narration text
  data/raw/payout_swiggy.csv           weekly batched payouts, one row = many orders
  data/raw/payout_zomato.csv           weekly batched payouts, different column names/dates
  data/raw/cash_deposits.csv           one cash deposit per store per day
  data/ground_truth/labels.csv         true order -> settlement row mapping + injected issue
  data/ground_truth/cash_shortages.csv deposits that were short, and by how much

The script always starts from the same seed, so every run produces identical files.
"""

from pathlib import Path

import numpy as np
import pandas as pd
from faker import Faker

# ---------------------------------------------------------------------------
# CONFIG: every setting that controls the data lives here.
# ---------------------------------------------------------------------------
CONFIG = {
    "seed": 42,
    "n_orders": 100_000,
    "start_date": "2026-01-01",
    "end_date": "2026-06-30",
    "n_retail_stores": 12,
    "n_fnb_stores": 13,

    # Share of orders paid by each method. Retail stores are not on Swiggy/Zomato.
    "payment_mix": {
        "Retail": {"UPI": 0.50, "CARD": 0.25, "WALLET": 0.08, "CASH": 0.17},
        "F&B": {"UPI": 0.35, "CARD": 0.12, "WALLET": 0.06, "CASH": 0.12,
                "SWIGGY": 0.18, "ZOMATO": 0.17},
    },
    # Order amounts follow a log-normal curve: most orders near the median, a few big ones.
    "amount_median": {"Retail": 900, "F&B": 450},
    "amount_spread": {"Retail": 0.7, "F&B": 0.6},
    "amount_min": 20,
    "amount_max": 50_000,
    "open_hours": {"Retail": (10, 22), "F&B": (11, 23)},  # stores close by 23:00
    "weekend_boost": 1.3,               # Sat/Sun get 30% more orders
    "n_customers": 40_000,
    "customer_ref_blank_rate": 0.30,    # walk-in customers with no loyalty id

    # UPI orders either go through the card/UPI gateway or straight to the bank QR.
    "upi_via_gateway_share": 0.60,

    # Fees. MDR = merchant discount rate, the % the gateway keeps. GST is charged on the fee.
    "mdr_rate": {"UPI": 0.004, "CARD": 0.018, "WALLET": 0.019},
    "gst_rate": 0.18,

    # Days between the order and the money being settled (T+1, T+2, ...).
    "settlement_delay": {
        "gateway": {"days": [1, 2], "probs": [0.70, 0.30]},
        "wallet": {"days": [1, 2, 3, 4, 5], "probs": [0.35, 0.25, 0.20, 0.12, 0.08]},
    },
    # Share of settlement rows where the channel did not send our order_id back.
    "ref_missing_rate": {"gateway": 0.05, "wallet": 0.20},

    # Issue rates: the chance that an eligible order gets each issue.
    "issue_rates": {
        "missing_settlement": 0.02,
        "duplicate_settlement": 0.01,
        "amount_mismatch": 0.03,
        "rounding_difference": 0.015,
        "refund": 0.015,
        "chargeback": 0.001,
        "narration_truncated": 0.05,     # bank statement only
        "narration_misspelled": 0.03,    # bank statement only
    },
    "wallet_issue_multiplier": 2.5,      # the wallet behaves worse than everyone else
    "refund_full_share": 0.60,           # 60% of refunds are full, the rest partial
    # Which issues can happen in which settlement channel. Cash is handled separately.
    "issues_allowed": {
        "gateway": ["missing_settlement", "duplicate_settlement", "amount_mismatch",
                    "rounding_difference", "refund", "chargeback"],
        "wallet": ["missing_settlement", "duplicate_settlement", "amount_mismatch",
                   "rounding_difference", "refund", "chargeback"],
        "bank": ["missing_settlement", "duplicate_settlement",
                 "narration_truncated", "narration_misspelled"],
        "swiggy": ["missing_settlement", "duplicate_settlement", "amount_mismatch", "refund"],
        "zomato": ["missing_settlement", "duplicate_settlement", "amount_mismatch", "refund"],
    },

    # Pairs of orders with the same store, day, amount and method (false-match traps).
    "n_lookalike_pairs": 300,

    # Delivery platforms pay weekly (Mon-Sun cycle) after keeping a commission.
    "platforms": {
        "swiggy": {"commission_rate": 0.22, "payout_lag_days": 3, "id_prefix": "SWGPAY"},
        "zomato": {"commission_rate": 0.20, "payout_lag_days": 4, "id_prefix": "ZP-"},
    },

    "cash_short_rate": 0.04,             # 4% of daily cash deposits are short
    "bank_opening_balance": 250_000.00,
}

# Folders, worked out from this file's location so the script runs from anywhere.
ROOT = Path(__file__).resolve().parent.parent
RAW_DIR = ROOT / "data" / "raw"
TRUTH_DIR = ROOT / "data" / "ground_truth"

# One random generator for numbers, one Faker for names. Both use the fixed seed.
rng = np.random.default_rng(CONFIG["seed"])
Faker.seed(CONFIG["seed"])
fake = Faker("en_IN")

# Which settlement channel each payment method lands in (UPI is decided per order).
CHANNEL_OF_METHOD = {"CARD": "gateway", "WALLET": "wallet", "CASH": "cash",
                     "SWIGGY": "swiggy", "ZOMATO": "zomato"}

# Typos a bank might introduce into a narration: (text to find, text to put instead).
NARRATION_TYPOS = [("STORE", "STOER"), ("STORE", "ST0RE"), ("ORD", "0RD"), ("ORD", "OD")]


# ---------------------------------------------------------------------------
# 1. Stores and POS orders
# ---------------------------------------------------------------------------
def make_stores():
    """25 stores. Each channel knows the store by a different id, like in real life."""
    formats = ["Retail"] * CONFIG["n_retail_stores"] + ["F&B"] * CONFIG["n_fnb_stores"]
    rows = []
    for i, store_format in enumerate(formats, start=1):
        is_fnb = store_format == "F&B"
        rows.append({
            "store_id": f"STORE{i:02d}",
            "store_name": f"{fake.last_name()} {'Kitchen' if is_fnb else 'Mart'}",
            "store_format": store_format,
            "city": fake.city(),
            "store_manager": fake.name(),
            "wallet_outlet_id": f"OUT-{i:04d}",
            "swiggy_restaurant_id": str(550000 + i) if is_fnb else "",
            "zomato_res_id": str(18200 + i) if is_fnb else "",
        })
    return pd.DataFrame(rows)


def make_orders(stores):
    """Base POS orders. Lookalike twins are added later to reach n_orders."""
    n = CONFIG["n_orders"] - CONFIG["n_lookalike_pairs"]

    # Pick a store for every order. Random weights make some stores busier.
    store_weights = rng.gamma(shape=4.0, scale=1.0, size=len(stores))
    store_weights = store_weights / store_weights.sum()
    store_index = rng.choice(len(stores), size=n, p=store_weights)
    orders = pd.DataFrame({
        "store_id": stores["store_id"].to_numpy()[store_index],
        "store_format": stores["store_format"].to_numpy()[store_index],
    })

    # Pick a day for every order. Weekends are busier.
    days = pd.date_range(CONFIG["start_date"], CONFIG["end_date"], freq="D")
    day_weights = np.where(days.day_of_week >= 5, CONFIG["weekend_boost"], 1.0)
    day_weights = day_weights / day_weights.sum()
    order_day = days[rng.choice(len(days), size=n, p=day_weights)]

    # Payment method, amount and time of day depend on the store format.
    orders["payment_method"] = ""
    orders["amount"] = 0.0
    seconds_into_day = np.zeros(n, dtype=int)
    for store_format in ["Retail", "F&B"]:
        mask = (orders["store_format"] == store_format).to_numpy()
        count = mask.sum()

        mix = CONFIG["payment_mix"][store_format]
        orders.loc[mask, "payment_method"] = rng.choice(list(mix.keys()), size=count,
                                                        p=list(mix.values()))

        median = CONFIG["amount_median"][store_format]
        spread = CONFIG["amount_spread"][store_format]
        amounts = rng.lognormal(mean=np.log(median), sigma=spread, size=count)
        orders.loc[mask, "amount"] = np.clip(amounts, CONFIG["amount_min"],
                                             CONFIG["amount_max"]).round(2)

        open_hour, close_hour = CONFIG["open_hours"][store_format]
        seconds_into_day[mask] = rng.integers(open_hour * 3600, close_hour * 3600, size=count)

    orders["order_ts"] = order_day + pd.to_timedelta(seconds_into_day, unit="s")
    orders["customer_ref"] = random_customer_refs(n)

    # Decide where each order will be settled.
    orders["settlement_channel"] = orders["payment_method"].map(CHANNEL_OF_METHOD)
    is_upi = orders["payment_method"] == "UPI"
    via_gateway = rng.random(n) < CONFIG["upi_via_gateway_share"]
    orders.loc[is_upi & via_gateway, "settlement_channel"] = "gateway"
    orders.loc[is_upi & ~via_gateway, "settlement_channel"] = "bank"

    orders["issue_type"] = "none"
    orders["issue_amount"] = np.nan
    return orders


def random_customer_refs(n):
    """Loyalty ids like CUST001234; some are blank (walk-in customers)."""
    numbers = rng.integers(1, CONFIG["n_customers"] + 1, size=n)
    refs = pd.Series([f"CUST{number:06d}" for number in numbers])
    blank = rng.random(n) < CONFIG["customer_ref_blank_rate"]
    return refs.where(~blank, "")


def add_lookalike_twins(orders):
    """Copy some orders so the copy has the same store, day, amount and method.

    A careless matcher could pair an order with its twin's settlement. Only
    per-transaction channels are used, because batched payouts have no rows per order.
    """
    per_txn = orders["settlement_channel"].isin(["gateway", "wallet", "bank"])
    originals = orders[per_txn].sample(n=CONFIG["n_lookalike_pairs"], random_state=rng)

    twins = originals.copy()
    minutes_later = rng.integers(2, 46, size=len(twins))
    twins["order_ts"] = twins["order_ts"] + pd.to_timedelta(minutes_later, unit="m")
    twins["customer_ref"] = random_customer_refs(len(twins)).to_numpy()
    # Stores close by 23:00 and the shift is under 46 minutes, so the twin stays on the same day.
    assert (twins["order_ts"].dt.date == originals["order_ts"].dt.date).all()

    orders.loc[originals.index, "issue_type"] = "lookalike_pair"
    twins["issue_type"] = "lookalike_pair"

    # Combine, put in time order, and give every order its final id.
    orders = pd.concat([orders, twins], ignore_index=True)
    orders = orders.sort_values("order_ts", kind="stable").reset_index(drop=True)
    orders["order_id"] = [f"ORD{i:07d}" for i in range(1, len(orders) + 1)]
    return orders


def add_rrn(orders):
    """Every UPI payment gets a unique 12-digit RRN (the UPI reference number)."""
    is_upi = orders["payment_method"] == "UPI"
    numbers = rng.integers(10**11, 10**12, size=is_upi.sum())
    assert len(set(numbers)) == len(numbers), "RRNs must be unique"
    orders["rrn"] = ""
    orders.loc[is_upi, "rrn"] = [str(number) for number in numbers]
    return orders


# ---------------------------------------------------------------------------
# 2. Issue injection
# ---------------------------------------------------------------------------
def assign_issues(orders):
    """Give each order at most one issue, using the rates in CONFIG."""
    for channel, allowed in CONFIG["issues_allowed"].items():
        multiplier = CONFIG["wallet_issue_multiplier"] if channel == "wallet" else 1.0
        rates = [CONFIG["issue_rates"][issue] * multiplier for issue in allowed]
        options = allowed + ["none"]
        probs = rates + [1 - sum(rates)]

        # Lookalike orders are left alone so they stay clean traps.
        eligible = (orders["settlement_channel"] == channel) & (orders["issue_type"] == "none")
        orders.loc[eligible, "issue_type"] = rng.choice(options, size=eligible.sum(), p=probs)
    return orders


def assign_issue_amounts(orders):
    """Work out the money involved in each issue (blank when there is none)."""
    n = len(orders)
    amount = orders["amount"]
    issue = orders["issue_type"]

    # Amount mismatch: the channel reports 1%-15% more or less (at least Rs 1).
    sign = rng.choice([-1, 1], size=n)
    mismatch = np.maximum((amount * rng.uniform(0.01, 0.15, size=n)).round(2), 1.0) * sign
    # Rounding difference: off by exactly one paisa.
    one_paisa = rng.choice([-0.01, 0.01], size=n)
    # Refund: full refund or a partial refund of 20%-80%.
    is_full = rng.random(n) < CONFIG["refund_full_share"]
    partial = (amount * rng.uniform(0.2, 0.8, size=n)).round(2)
    refund = np.where(is_full, amount, partial)

    orders["issue_amount"] = np.select(
        [issue == "amount_mismatch",
         issue == "rounding_difference",
         issue == "refund",
         issue.isin(["missing_settlement", "duplicate_settlement", "chargeback"])],
        [mismatch, one_paisa, refund, amount],
        default=np.nan,
    )
    return orders


def make_label(order, file_name, row_id, link_type):
    """One row of the answer key: which settlement row belongs to which order."""
    return {
        "order_id": order.order_id,
        "payment_method": order.payment_method,
        "settlement_file": file_name,
        "settlement_row_id": row_id,
        "link_type": link_type,          # sale / duplicate / refund / chargeback / missing
        "issue_type": order.issue_type,
        "issue_amount": order.issue_amount,
    }


# ---------------------------------------------------------------------------
# 3. Per-transaction settlements: gateway and wallet
# ---------------------------------------------------------------------------
def txn_row(row_id, order, txn_type, gross, txn_ts, settle_date, has_ref):
    """One settlement row in a common shape; each channel formats it differently later."""
    if txn_type == "payment":
        fee = round(gross * CONFIG["mdr_rate"][order.payment_method], 2)
    else:
        fee = 0.0  # the fee is not returned on refunds and chargebacks
    gst = round(fee * CONFIG["gst_rate"], 2)
    return {
        "row_id": row_id,
        "order_ref": order.order_id if has_ref else "",
        "store_id": order.store_id,
        "payment_method": order.payment_method,
        "txn_type": txn_type,
        "txn_ts": txn_ts,
        "gross": gross,
        "fee": fee,
        "gst": gst,
        "net": round(gross - fee - gst, 2),
        "settle_date": settle_date,
        "rrn": order.rrn,
    }


def build_txn_settlements(orders, channel, file_name, id_prefix):
    """Settlement rows for a channel that reports every transaction separately."""
    delay = CONFIG["settlement_delay"][channel]
    ref_missing_rate = CONFIG["ref_missing_rate"][channel]
    rows, labels = [], []

    for o in orders[orders["settlement_channel"] == channel].itertuples(index=False):
        if o.issue_type == "missing_settlement":
            labels.append(make_label(o, file_name, "", "missing"))
            continue

        # The amount the channel says it received.
        gross = o.amount
        if o.issue_type in ("amount_mismatch", "rounding_difference"):
            gross = round(o.amount + o.issue_amount, 2)

        days = int(rng.choice(delay["days"], p=delay["probs"]))
        settle_date = o.order_ts.normalize() + pd.Timedelta(days=days)
        # Lookalikes never carry our order id, so only amount/store/time could match them.
        has_ref = rng.random() >= ref_missing_rate and o.issue_type != "lookalike_pair"

        row_id = f"{id_prefix}{len(rows) + 1:09d}"
        rows.append(txn_row(row_id, o, "payment", gross, o.order_ts, settle_date, has_ref))
        labels.append(make_label(o, file_name, row_id, "sale"))

        if o.issue_type == "duplicate_settlement":
            # The same payment settled a second time under a new transaction id.
            row_id = f"{id_prefix}{len(rows) + 1:09d}"
            rows.append(txn_row(row_id, o, "payment", gross, o.order_ts, settle_date, has_ref))
            labels.append(make_label(o, file_name, row_id, "duplicate"))

        if o.issue_type in ("refund", "chargeback"):
            # Refunds come 3-20 days later, chargebacks 15-60 days later, as negative rows.
            if o.issue_type == "refund":
                days_later = int(rng.integers(3, 21))
            else:
                days_later = int(rng.integers(15, 61))
            event_ts = o.order_ts + pd.Timedelta(days=days_later)
            event_settle = event_ts.normalize() + pd.Timedelta(days=1)
            row_id = f"{id_prefix}{len(rows) + 1:09d}"
            rows.append(txn_row(row_id, o, o.issue_type, -o.issue_amount,
                                event_ts, event_settle, has_ref))
            labels.append(make_label(o, file_name, row_id, o.issue_type))

    settlements = pd.DataFrame(rows).sort_values(["settle_date", "txn_ts"], kind="stable")
    return settlements, labels


def format_gateway(rows):
    """Gateway style: snake_case columns, ISO dates, amounts in rupees."""
    return pd.DataFrame({
        "txn_id": rows["row_id"],
        "merchant_order_ref": rows["order_ref"],
        "store_code": rows["store_id"],
        "payment_mode": rows["payment_method"].str.lower(),
        "txn_type": rows["txn_type"],
        "txn_time": rows["txn_ts"].dt.strftime("%Y-%m-%dT%H:%M:%S"),
        "gross_amount": rows["gross"],
        "mdr_fee": rows["fee"],
        "gst_on_fee": rows["gst"],
        "net_amount": rows["net"],
        "settlement_date": rows["settle_date"].dt.strftime("%Y-%m-%d"),
        "settlement_batch_id": "GWB" + rows["settle_date"].dt.strftime("%Y%m%d"),
        "rrn": rows["rrn"],
    })


def to_paise(rupees):
    return (rupees * 100).round().astype(int)


def format_wallet(rows, stores):
    """Wallet style: CamelCase columns, DD/MM/YYYY dates, amounts in PAISE, own outlet ids."""
    outlet_of_store = dict(zip(stores["store_id"], stores["wallet_outlet_id"]))
    amount = to_paise(rows["gross"])
    fee = to_paise(rows["fee"])
    tax = to_paise(rows["gst"])
    return pd.DataFrame({
        "WalletTxnID": rows["row_id"],
        "MerchantTxnRef": rows["order_ref"],
        "OutletID": rows["store_id"].map(outlet_of_store),
        "TxnDate": rows["txn_ts"].dt.strftime("%d/%m/%Y %H:%M:%S"),
        "TxnType": rows["txn_type"].str.upper(),
        "AmountPaise": amount,
        "FeePaise": fee,
        "TaxPaise": tax,
        "NetPaise": amount - fee - tax,
        "PayoutDate": rows["settle_date"].dt.strftime("%d/%m/%Y"),
    })


# ---------------------------------------------------------------------------
# 4. Bank statement (UPI paid straight to the store's bank QR)
# ---------------------------------------------------------------------------
def build_bank_statement(orders):
    file_name = "bank_statement.csv"
    rows, labels = [], []

    for o in orders[orders["settlement_channel"] == "bank"].itertuples(index=False):
        if o.issue_type == "missing_settlement":
            labels.append(make_label(o, file_name, "", "missing"))
            continue

        narration = f"UPI/{o.rrn}/{o.store_id}/{o.order_id}"
        # Lookalikes are truncated too, so their order id is lost like in a real trap.
        if o.issue_type in ("narration_truncated", "lookalike_pair"):
            narration = narration[:rng.integers(18, 30)]
        elif o.issue_type == "narration_misspelled":
            old, new = NARRATION_TYPOS[rng.integers(len(NARRATION_TYPOS))]
            narration = narration.replace(old, new, 1)

        copies = 2 if o.issue_type == "duplicate_settlement" else 1
        for copy_number in range(copies):
            row_id = f"S{len(rows) + 1:09d}"
            rows.append({"row_id": row_id, "txn_ts": o.order_ts, "narration": narration,
                         "ref_no": o.rrn, "deposit": o.amount})
            link_type = "sale" if copy_number == 0 else "duplicate"
            labels.append(make_label(o, file_name, row_id, link_type))

    rows = pd.DataFrame(rows).sort_values("txn_ts", kind="stable")
    statement = pd.DataFrame({
        "Tran Id": rows["row_id"],
        "Txn Date": rows["txn_ts"].dt.strftime("%d/%m/%y"),
        "Value Date": rows["txn_ts"].dt.strftime("%d/%m/%y"),
        "Narration": rows["narration"],
        "Chq/Ref No": rows["ref_no"],
        "Withdrawal Amt": 0.0,
        "Deposit Amt": rows["deposit"],
        "Closing Balance": (CONFIG["bank_opening_balance"] + rows["deposit"].cumsum()).round(2),
    })
    return statement, labels


# ---------------------------------------------------------------------------
# 5. Swiggy / Zomato weekly batched payouts
# ---------------------------------------------------------------------------
def build_platform_batches(orders, platform, file_name):
    """One payout row per store per week (Mon-Sun), after commission and GST on it."""
    settings = CONFIG["platforms"][platform]
    p = orders[orders["settlement_channel"] == platform].copy()
    p["week_start"] = (p["order_ts"].dt.normalize()
                       - pd.to_timedelta(p["order_ts"].dt.day_of_week, unit="D"))

    # How each order is counted inside the platform's payout.
    issue = p["issue_type"]
    p["orders_counted"] = np.select(
        [issue == "missing_settlement", issue == "duplicate_settlement"], [0, 2], default=1)
    p["value_counted"] = np.select(
        [issue == "missing_settlement",
         issue == "duplicate_settlement",
         issue == "amount_mismatch"],
        [0.0, 2 * p["amount"], p["amount"] + p["issue_amount"]],
        default=p["amount"])
    p["refund_counted"] = np.where(issue == "refund", p["issue_amount"], 0.0)

    batches = p.groupby(["store_id", "week_start"], as_index=False).agg(
        total_orders=("orders_counted", "sum"),
        order_value=("value_counted", "sum"),
        refunds=("refund_counted", "sum"),
    )
    batches = batches[batches["total_orders"] > 0].reset_index(drop=True)
    batches["payout_id"] = [f"{settings['id_prefix']}{i:06d}" for i in range(1, len(batches) + 1)]
    batches["order_value"] = batches["order_value"].round(2)
    batches["refunds"] = batches["refunds"].round(2)
    batches["commission"] = (batches["order_value"] * settings["commission_rate"]).round(2)
    batches["gst_on_commission"] = (batches["commission"] * CONFIG["gst_rate"]).round(2)
    batches["net_payout"] = (batches["order_value"] - batches["commission"]
                             - batches["gst_on_commission"] - batches["refunds"]).round(2)
    batches["cycle_end"] = batches["week_start"] + pd.Timedelta(days=6)
    batches["payout_date"] = batches["cycle_end"] + pd.Timedelta(days=settings["payout_lag_days"])

    # Answer key: every counted order points at its payout row.
    p = p.merge(batches[["store_id", "week_start", "payout_id"]],
                on=["store_id", "week_start"], how="left")
    labels = []
    for o in p.itertuples(index=False):
        if o.issue_type == "missing_settlement":
            labels.append(make_label(o, file_name, "", "missing"))
            continue
        labels.append(make_label(o, file_name, o.payout_id, "sale"))
        if o.issue_type == "duplicate_settlement":
            labels.append(make_label(o, file_name, o.payout_id, "duplicate"))
        if o.issue_type == "refund":
            labels.append(make_label(o, file_name, o.payout_id, "refund"))
    return batches, labels


def format_swiggy(batches, stores):
    restaurant_of_store = dict(zip(stores["store_id"], stores["swiggy_restaurant_id"]))
    return pd.DataFrame({
        "payout_ref": batches["payout_id"],
        "restaurant_id": batches["store_id"].map(restaurant_of_store),
        "cycle_start": batches["week_start"].dt.strftime("%Y-%m-%d"),
        "cycle_end": batches["cycle_end"].dt.strftime("%Y-%m-%d"),
        "payout_date": batches["payout_date"].dt.strftime("%Y-%m-%d"),
        "total_orders": batches["total_orders"],
        "order_value": batches["order_value"],
        "commission": batches["commission"],
        "gst_on_commission": batches["gst_on_commission"],
        "customer_refunds": batches["refunds"],
        "net_payout": batches["net_payout"],
    })


def format_zomato(batches, stores):
    res_of_store = dict(zip(stores["store_id"], stores["zomato_res_id"]))
    period = (batches["week_start"].dt.strftime("%d %b %Y") + " - "
              + batches["cycle_end"].dt.strftime("%d %b %Y"))
    return pd.DataFrame({
        "Payout ID": batches["payout_id"],
        "Res ID": batches["store_id"].map(res_of_store),
        "Period": period,
        "Settlement Date": batches["payout_date"].dt.strftime("%d/%m/%Y"),
        "Orders": batches["total_orders"],
        "Gross Sales (Rs)": batches["order_value"],
        "Commission (Rs)": batches["commission"],
        "GST on Commission (Rs)": batches["gst_on_commission"],
        "Refund Deductions (Rs)": batches["refunds"],
        "Final Payout (Rs)": batches["net_payout"],
    })


# ---------------------------------------------------------------------------
# 6. Cash: one deposit per store per day, sometimes short
# ---------------------------------------------------------------------------
def build_cash_deposits(orders, stores):
    file_name = "cash_deposits.csv"
    cash = orders[orders["settlement_channel"] == "cash"].copy()
    cash["business_date"] = cash["order_ts"].dt.normalize()

    deposits = cash.groupby(["store_id", "business_date"], as_index=False).agg(
        expected_amount=("amount", "sum"))
    deposits["expected_amount"] = deposits["expected_amount"].round(2)
    deposits["slip_no"] = [f"DS{i:07d}" for i in range(1, len(deposits) + 1)]

    # Some deposits are short by Rs 10-500 (never more than half the day's cash).
    n = len(deposits)
    is_short = rng.random(n) < CONFIG["cash_short_rate"]
    shortage = rng.integers(1, 51, size=n) * 10.0
    shortage = np.minimum(shortage, (deposits["expected_amount"] * 0.5).round(2))
    deposits["shortage"] = np.where(is_short, shortage, 0.0)
    deposits["amount_deposited"] = (deposits["expected_amount"] - deposits["shortage"]).round(2)
    deposits["deposit_date"] = deposits["business_date"] + pd.Timedelta(days=1)

    manager_of_store = dict(zip(stores["store_id"], stores["store_manager"]))
    cash_file = pd.DataFrame({
        "slip_no": deposits["slip_no"],
        "store_id": deposits["store_id"],
        "business_date": deposits["business_date"].dt.strftime("%d-%b-%Y"),
        "deposit_date": deposits["deposit_date"].dt.strftime("%d-%b-%Y"),
        "amount_deposited": deposits["amount_deposited"],
        "deposited_by": deposits["store_id"].map(manager_of_store),
    })

    shortages = deposits[deposits["shortage"] > 0].copy()
    shortages["business_date"] = shortages["business_date"].dt.strftime("%Y-%m-%d")
    shortages = shortages[["slip_no", "store_id", "business_date",
                           "expected_amount", "amount_deposited", "shortage"]]

    # Answer key: each cash order points at its day's deposit slip.
    cash = cash.merge(deposits[["store_id", "business_date", "slip_no", "shortage"]],
                      on=["store_id", "business_date"], how="left")
    cash["issue_type"] = np.where(cash["shortage"] > 0, "deposit_short", "none")
    labels = [make_label(o, file_name, o.slip_no, "sale") for o in cash.itertuples(index=False)]
    return cash_file, shortages, labels


# ---------------------------------------------------------------------------
# 7. Main
# ---------------------------------------------------------------------------
def write_csv(df, path):
    df.to_csv(path, index=False, float_format="%.2f")


def print_summary(files, labels, gateway, wallet, shortages, n_deposits):
    print("\nRows written")
    for path, df in files.items():
        print(f"  {path:<42} {len(df):>8,}")

    one_row_per_order = labels.drop_duplicates("order_id")
    total_orders = len(one_row_per_order)
    print(f"\nOrders by injected issue (out of {total_orders:,} orders)")
    for issue, count in one_row_per_order["issue_type"].value_counts().items():
        print(f"  {issue:<24} {count:>8,}  {count / total_orders:6.2%}")

    print("\nOrders by issue and settlement file")
    table = pd.crosstab(one_row_per_order["issue_type"], one_row_per_order["settlement_file"])
    print(table.to_string())

    print("\nOther noise")
    print(f"  gateway rows with no order ref   {(gateway['merchant_order_ref'] == '').sum():>6,}")
    print(f"  wallet rows with no order ref    {(wallet['MerchantTxnRef'] == '').sum():>6,}")
    print(f"  short cash deposits              {len(shortages):>6,} of {n_deposits:,} "
          f"(total short Rs {shortages['shortage'].sum():,.2f})")


def main():
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    TRUTH_DIR.mkdir(parents=True, exist_ok=True)

    # Build orders and decide their issues.
    stores = make_stores()
    orders = make_orders(stores)
    orders = add_lookalike_twins(orders)
    orders = add_rrn(orders)
    orders = assign_issues(orders)
    orders = assign_issue_amounts(orders)

    # Build each settlement file from the orders.
    gateway_rows, gateway_labels = build_txn_settlements(
        orders, "gateway", "settlement_gateway.csv", "GW")
    wallet_rows, wallet_labels = build_txn_settlements(
        orders, "wallet", "settlement_wallet.csv", "WLT")
    bank, bank_labels = build_bank_statement(orders)
    swiggy_batches, swiggy_labels = build_platform_batches(orders, "swiggy", "payout_swiggy.csv")
    zomato_batches, zomato_labels = build_platform_batches(orders, "zomato", "payout_zomato.csv")
    cash, shortages, cash_labels = build_cash_deposits(orders, stores)

    gateway = format_gateway(gateway_rows)
    wallet = format_wallet(wallet_rows, stores)
    pos = orders[["order_id", "store_id", "order_ts", "amount", "payment_method", "customer_ref"]].copy()
    pos["order_ts"] = pos["order_ts"].dt.strftime("%Y-%m-%d %H:%M:%S")

    all_labels = (gateway_labels + wallet_labels + bank_labels
                  + swiggy_labels + zomato_labels + cash_labels)
    labels = pd.DataFrame(all_labels).sort_values("order_id", kind="stable")

    files = {
        "data/raw/stores.csv": stores,
        "data/raw/pos_sales.csv": pos,
        "data/raw/settlement_gateway.csv": gateway,
        "data/raw/settlement_wallet.csv": wallet,
        "data/raw/bank_statement.csv": bank,
        "data/raw/payout_swiggy.csv": format_swiggy(swiggy_batches, stores),
        "data/raw/payout_zomato.csv": format_zomato(zomato_batches, stores),
        "data/raw/cash_deposits.csv": cash,
        "data/ground_truth/labels.csv": labels,
        "data/ground_truth/cash_shortages.csv": shortages,
    }
    for path, df in files.items():
        write_csv(df, ROOT / path)

    print_summary(files, labels, gateway, wallet, shortages, len(cash))


if __name__ == "__main__":
    main()
