# Data dictionary

All data is synthetic. `src/generate_data.py` writes the CSVs in `data/raw/`, and the `src/ingest/`
package loads them into `data/recon.duckdb` (run `python -m src.ingest.run_ingest`). Table definitions are in `sql/01_create_tables.sql`.

Money is `DECIMAL(12,2)` in rupees. Moments in time are `TIMESTAMP`, calendar periods are `DATE`.
Text is trimmed of leading/trailing spaces, and blank text is stored as NULL.

**Not in the database:** `data/ground_truth/` (the answer key) is never loaded, so the matcher
cannot see the answers. It is only used later to score the matcher.

## Tables

| Table | Grain | Source |
|---|---|---|
| `sales` | one POS order | `pos_sales.csv` |
| `settlements` | one row of any settlement file, in a standard shape | the six settlement files |
| `stores` | one store, with the id each channel uses for it | `stores.csv` |
| `raw_<file>` | one row of a file exactly as read (all text) | every file in `data/raw/` |

The `raw_` tables keep the details the standard table drops, such as UPI RRNs, the commission/GST
split, refund deductions and who made a cash deposit.

## `sales`

| Column | Meaning |
|---|---|
| `order_id` | POS order id, unique (`ORD0000001`) |
| `store_id` | our store id (`STORE01` to `STORE25`) |
| `order_ts` | when the order was paid |
| `amount` | order amount in rupees |
| `payment_method` | `UPI`, `CARD`, `WALLET`, `CASH`, `SWIGGY`, `ZOMATO` |
| `customer_ref` | loyalty id; NULL for walk-in customers |

## `settlements`

| Column | Meaning |
|---|---|
| `settlement_id` | the channel's own row id |
| `channel` | `gateway` (UPI + card), `wallet`, `bank` (UPI to bank QR), `swiggy`, `zomato`, `cash` |
| `txn_type` | `payment`, `refund`, `chargeback`, `payout`, `deposit` (`debit` for bank withdrawals) |
| `store_id` | our store id, translated from the channel's own store id via `stores` |
| `txn_ts` | when the customer paid, if the file says (bank gives the date only) |
| `settlement_ts` | when the money was settled, paid out or deposited |
| `gross_amount` | amount before deductions; refunds and chargebacks are negative |
| `fee` | the channel's fee or commission **plus GST on it** |
| `net_amount` | amount actually paid to us |
| `reference` | our `order_id`, when the channel sends it back |
| `narration` | bank statement description, e.g. `UPI/412345678901/STORE12/ORD0001234` |
| `batch_id` | gateway settlement batch, or the payout id for Swiggy/Zomato |
| `period_start`, `period_end` | business days a payout or deposit covers |
| `order_count` | number of orders the platform says a payout covers |
| `source_file` | the raw file the row came from |

### Blank by design

| Column | Blank for | Why |
|---|---|---|
| `store_id` | bank | the store is only inside the narration text |
| `txn_ts` | swiggy, zomato, cash | these rows cover many orders |
| `reference` | bank, swiggy, zomato, cash; **some** gateway/wallet rows | the channel did not send the order id |
| `narration` | all except bank | only the bank writes free text |
| `batch_id` | bank, wallet, cash | the file has no batch id |
| `period_start/end` | gateway, wallet, bank | these rows are single transactions |
| `order_count` | all except swiggy, zomato | only platforms report it |

For Swiggy and Zomato, `gross_amount - fee - net_amount` equals the customer refunds the platform
deducted (kept in the `raw_` tables). For every other channel it is zero.

## How each source file maps in

| File | Format quirks | Store id column | Dates |
|---|---|---|---|
| `settlement_gateway.csv` | rupees; fee = `mdr_fee + gst_on_fee` | `store_code` (already ours) | ISO `2026-01-02`, `2026-01-01T10:03:03` |
| `settlement_wallet.csv` | **paise** (divided by 100) | `OutletID` -> `wallet_outlet_id` | `DD/MM/YYYY HH:MM:SS` |
| `bank_statement.csv` | credits only; narrations can be truncated or misspelled | none | `DD/MM/YY` |
| `payout_swiggy.csv` | one row per store per week; fee = commission + GST | `restaurant_id` -> `swiggy_restaurant_id` | ISO |
| `payout_zomato.csv` | as Swiggy, different column names | `Res ID` -> `zomato_res_id` | `DD/MM/YYYY`; period as text `29 Dec 2025 - 04 Jan 2026` |
| `cash_deposits.csv` | one deposit per store per day | `store_id` (already ours) | `02-Jan-2026` |

## Matcher output tables

Written by `python -m src.matching.pipeline` (definitions in `sql/03_create_result_tables.sql`).
Settings such as tolerances, fee rates and delay windows are in `src/config.py`.

| Table | Grain | Key columns |
|---|---|---|
| `matches` | one link between an order and a settlement row, payout or deposit | `link_type` (sale, duplicate, refund, chargeback), `match_pass` (1 exact, 2 rules, 3 batch, 4 cash), `confidence`, `amount_diff`, `delay_days` |
| `review_queue` | one settlement row a person must decide on | `candidate_order_ids`, `candidate_count`, `reason`: ambiguous (more than one order fits) or unconfirmed (a possible settlement for an otherwise-missing order, not proven); `sub_reason`: twin_pair, possible_duplicate (ambiguous) or narration_truncated, amount_differs (unconfirmed); `detail` is the sub_reason in plain words |
| `unmatched_sales` | one order with no sale link | `status`: in_review, unconfirmed, batch_exception, no_settlement_found |
| `unmatched_settlements` | one settlement row linked to no order | `status`: in_review, batch_exception, refund_no_reference, chargeback_no_reference, no_order_found |
| `batch_exceptions` | one Swiggy/Zomato store-week that disagrees with POS or had refunds | `flags`: over_count, under_count, missing_payout, amount_gap, refund |
| `anomalies` | one problem | `reason_code`: duplicate, short_paid, over_paid, delayed, missing (no possible settlement row in any channel), unconfirmed (a possible row exists but is not proven), refund, chargeback, cash_short; `order_id` is NULL for payout- or deposit-level problems |

The ground truth is never loaded into this database. `python -m src.evaluation.evaluate` reads it
separately and writes scores to `data/processed/evaluation_*.csv`.
