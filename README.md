# Payment Reconciliation Engine

A reconciliation engine for Indian retail and F&B businesses. It matches point-of-sale (POS)
sales to the money that actually arrives, finds leakage, and explains every exception.

## Summary

A restaurant or retail chain in India is paid through many channels at once: UPI and cards
through a payment gateway, UPI straight to the store's bank QR, digital wallets, weekly
Swiggy and Zomato payouts, and daily cash deposits. Each channel reports in its own format
(rupees or paise, different date formats, free-text bank narrations, one row per order or one
row per week). Finance teams have to prove that every POS sale was paid, at the right amount,
and on time. This project builds that check end to end on synthetic data modelled on Indian
gateway and bank formats: it generates six months of sales and settlements for 25 stores,
loads them into DuckDB, matches them in four passes, routes anything uncertain to a human
review queue instead of guessing, and scores itself against a hidden answer key. A wrong
match is treated as worse than no match.

## Key results

Data: 100,000 POS orders (₹8.52 crore) from 1 Jan 2026 to 30 Jun 2026, 25 stores.

| Metric | Result | Source |
|---|---|---|
| Auto-match rate (orders) | **84.0%** (84,039 of 100,000 orders) | `sql/09_overview_kpis.sql` |
| Match precision | **100%** (85,640 of 85,640 links correct) | `src/evaluation/evaluate.py` |
| Match recall | **85.8%** (85,640 of 99,808 true links found) | `src/evaluation/evaluate.py` |
| False matches | **0** | `src/evaluation/evaluate.py` |
| Review decisions per week | **40.5** (1,047 decisions covering 1,397 payments) | `sql/08_review_decisions.sql` |
| Confirmed leakage | **₹17.14 lakh** (2.01% of sales) | `sql/11_leakage_share_of_sales.sql` |
| Money at risk | **₹6.54 lakh** (0.77% of sales) | `sql/11_leakage_share_of_sales.sql` |
| "missing" flag precision | **100%** (1,564 flagged, 0 false alarms; 1,564 of 1,587 caught = 98.6%) | `src/evaluation/evaluate.py` |

Notes on reading these numbers:

- **Auto-match rate and recall measure different things.** The auto-match rate counts orders
  and divides by every order, including the 1,940 orders that were never paid. Recall counts
  links (an order with a refund has two) and divides only by the links that really exist.
- **Most missed links are Swiggy and Zomato orders.** Of the 14,168 missed links, 12,663
  (89.4%) belong to weekly platform payouts, which can only be matched at store-week level (see
  [Limitations](#limitations-and-honest-notes)). Without those two platforms, recall is 98.2%
  (81,658 of 83,163 links). Both shares are printed by `src/evaluation/evaluate.py`.
- **Leakage** is the full order value of orders with no possible payment, plus the shortfall on
  short payments and short cash deposits. **Money at risk** is the order value of orders that
  have a possible payment that could not be proven; these sit in the review queue.

## Architecture

```mermaid
flowchart TB
    subgraph SRC["1 · Data sources (synthetic)"]
        GEN["generate_data.py<br/>fixed seed"]
        POS["POS sales<br/>100,000 orders"]
        SET["6 settlement files<br/>gateway · wallet · bank<br/>Swiggy · Zomato · cash"]
        GT[("Ground truth<br/>labels.csv")]
        GEN --> POS
        GEN --> SET
        GEN --> GT
    end

    subgraph ING["2 · Ingestion · src/ingest/"]
        PAR["parsers.py<br/>one parser per file format"]
        DQ["quality.py<br/>rows in = rows out · nulls<br/>duplicates · parse errors"]
        PAR --> DQ
    end

    DB[("DuckDB · recon.duckdb<br/>stores · sales · settlements")]

    subgraph MATCH["3 · Matching engine · src/matching/"]
        P1["Pass 1 · exact order reference"]
        P2["Pass 2 · rules<br/>store + net amount + date window"]
        P3["Pass 3 · Swiggy / Zomato<br/>store-week batch check"]
        P4["Pass 4 · daily cash deposits"]
        UC["Unconfirmed check<br/>possible but not proven"]
        AN["Anomalies<br/>reason codes"]
        P1 --> P2 --> P3 --> P4 --> UC --> AN
    end

    CFG["config.py<br/>tolerances · fee rates · delay windows"]
    OUT[("Result tables<br/>matches · review_queue · anomalies<br/>unmatched · batch_exceptions")]
    REV["Finance reviewer<br/>ambiguous + unconfirmed cases"]

    subgraph ANA["4 · Analytics"]
        SQL["sql/04–11<br/>match rate · leakage · delay · workload"]
        DASH["Streamlit dashboard<br/>Overview · Channels · Review queue"]
        SQL --> DASH
    end

    EVAL["5 · Evaluation · evaluate.py<br/>precision · recall · false matches"]

    POS --> PAR
    SET --> PAR
    DQ --> DB --> P1
    CFG -.-> MATCH
    AN --> OUT
    OUT --> SQL
    OUT -->|review_queue| REV
    OUT --> EVAL
    GT -.->|only evaluation reads this| EVAL
```

### Design decisions

- **Wrong match is worse than no match.** Any payment that fits more than one order, or fits one but can't be proven, goes to a human review queue with its candidates attached.
- **Passes are pure functions.** Each matching pass takes DataFrames in and returns DataFrames out, so it can be tested in isolation. Only the pipeline touches the database.
- **One place for every threshold.** Tolerances, fee rates and delay windows live in `src/config.py`, separate from the data generator's settings.
- **The answer key is isolated.** Only `evaluate.py` reads `data/ground_truth/`, and nothing flows back into the matcher.
- **One source of truth for numbers.** The dashboard runs the same SQL files as the analysis, so a chart can never disagree with a query.
- **Standard SQL.** DuckDB keeps the project to a single local file, and the SQL would move to PostgreSQL unchanged.

## How it works

### 1. Data generation (`src/generate_data.py`)

A fixed random seed produces identical files on every run:

- `pos_sales.csv`: 100,000 POS orders across 25 stores, paid by UPI, card, wallet, Swiggy,
  Zomato or cash.
- Six settlement files in realistic, inconsistent formats:

| File | Rows | Format |
|---|---|---|
| `settlement_gateway.csv` | 44,400 | UPI and card, one row per transaction, rupees, ISO dates |
| `settlement_wallet.csv` | 7,227 | one row per transaction, amounts in paise, DD/MM/YYYY dates |
| `bank_statement.csv` | 16,956 | UPI paid to the store's bank QR, order id only inside free-text narration |
| `payout_swiggy.csv` | 351 | one row per store per week |
| `payout_zomato.csv` | 351 | one row per store per week, different column names and dates |
| `cash_deposits.csv` | 4,222 | one deposit per store per day |

About 10% of orders carry an injected problem: amount mismatch (2,313), missing settlement
(1,940), refund (1,159), duplicate settlement (946), rounding difference (911), truncated
bank narration (890), short cash deposit (605 orders, 187 deposits), look-alike order pairs
(600), misspelled narration (537) and chargeback (51). On top of that, 2,628 gateway rows and
1,507 wallet rows carry no order reference at all. The true order-to-settlement mapping is
written to `data/ground_truth/labels.csv` (102,156 rows).

### 2. Ingestion (`src/ingest/`)

Every raw file is read as text, cleaned, and converted into one standard `settlements` table
(73,507 rows) next to `sales` and `stores`. Data-quality checks run on every load: rows in vs
rows out (all eight files match), null counts per channel, duplicate ids (none), the same
payment repeated under a different id (770, which are the injected duplicates) and values
that failed to parse (0 dates, 0 numbers). Column meanings are in
[`docs/data_dictionary.md`](docs/data_dictionary.md).

### 3. Matching (`src/matching/`)

Each pass is a pure function (DataFrames in, DataFrames out) and only works on what earlier
passes left unmatched. All thresholds, fee rates and delay windows live in `src/config.py`.

| Pass | Channels | How it matches | Links made |
|---|---|---|---|
| 1. Exact reference | gateway, wallet, bank | our order id echoed back by the channel; bank narrations are trusted only when they end with a complete order id | 61,560 sales + 848 refunds + 710 duplicates + 43 chargebacks |
| 2. Rules | gateway, wallet, bank | same store, net amount within ₹0.05 of the expected net after the contracted fee, settled inside the channel's delay window; matched only when both sides have exactly one candidate | 3,917 |
| 3. Batch | Swiggy, Zomato | per store and week, the payout's order count and gross are compared with POS; orders are linked only when both agree | 3,982 |
| 4. Cash | cash deposits | POS cash per store per day compared with that day's deposit (₹1.00 tolerance) | 14,580 |

Every problem found gets a reason code in the `anomalies` table: `missing`, `unconfirmed`,
`short_paid`, `over_paid`, `duplicate`, `delayed`, `refund`, `chargeback`, `cash_short`.

### 4. Review queue: ambiguous vs unconfirmed

Nothing uncertain is auto-matched. Instead, the payment goes to `review_queue` with every order
it could belong to:

| Reason | Sub-reason | Meaning | Rows |
|---|---|---|---|
| ambiguous | `twin_pair` | several orders fit the payment on store, amount and date | 526 |
| ambiguous | `possible_duplicate` | the payment's only possible order also fits another payment | 120 |
| unconfirmed | `narration_truncated` | bank narration cut off before the store code; amount and date fit | 576 |
| unconfirmed | `amount_differs` | same store and date window, no reference, amount differs | 175 |

Splitting "no payment found" into two flags keeps the leakage figure honest: an order is
flagged `missing` only when no settlement row in any channel could be its payment, and
`unconfirmed` when a plausible row exists but cannot be proven. Of the 773 orders flagged
unconfirmed, 750 (97.0%) had their true payment among the review candidates
(`src/evaluation/evaluate.py`).

### 5. Evaluation (`src/evaluation/evaluate.py`)

After matching, the results are compared with the answer key: precision and recall of
(order, settlement) links overall, by injected issue type and by channel, and whether each
injected issue received the right reason code. Results are written to
`data/processed/evaluation_*.csv`. This is the only code that reads `data/ground_truth/`, and
nothing flows back into the matcher.

## Key findings from the SQL analysis

All queries are plain SQL files in `sql/`, each starting with the business question it answers.

**Match rate by channel** (`sql/04_match_rate_by_channel.sql`): share of payment rows linked to
an order.

| Channel | Payment rows | Matched | Match rate |
|---|---|---|---|
| bank | 16,956 | 16,307 | 96.2% |
| wallet | 6,921 | 6,688 | 96.6% |
| gateway | 43,728 | 43,192 | 98.8% |

The bank has the lowest rate because the order id is buried in free-text narration. Of its
649 unmatched rows, 628 (576 unconfirmed + 52 ambiguous) are waiting in the review queue
(`sql/07_review_queue_workload.sql`).

**Leakage by channel** (`sql/05_leakage_by_channel.sql`): ₹17.14 lakh confirmed, ₹6.54 lakh at
risk.

| Channel | Confirmed | At risk | Cases |
|---|---|---|---|
| gateway/bank | ₹7.44 lakh | ₹5.27 lakh | 818 |
| gateway | ₹4.42 lakh | ₹0.26 lakh | 992 |
| wallet | ₹3.22 lakh | ₹1.02 lakh | 548 |
| zomato | ₹0.81 lakh | ₹0.00 lakh | 159 |
| swiggy | ₹0.80 lakh | ₹0.00 lakh | 150 |
| cash | ₹0.45 lakh | ₹0.00 lakh | 187 |
| bank | ₹0.00 lakh | ₹0.00 lakh | 0 |

Confirmed leakage is 2.01% of sales and money at risk 0.77%
(`sql/11_leakage_share_of_sales.sql`). The largest bucket (43.4% of confirmed leakage) is
"gateway/bank": UPI orders that could have
been paid through either the gateway terminal or the bank QR, so a missing payment cannot be
pinned to one channel. Bank shows ₹0 because its only exceptions are duplicate payments, which
are not a loss.

**Settlement delay** (`sql/06_settlement_delay.sql`): days from sale to payment, matched
payments only.

| Channel | Payments | Average days | Longest | Slower than 2 days |
|---|---|---|---|---|
| zomato | 1,858 | 6.80 | 10 | 100.0% |
| swiggy | 2,124 | 5.80 | 9 | 100.0% |
| wallet | 6,535 | 2.32 | 5 | 39.8% |
| gateway | 42,790 | 1.30 | 2 | 0.0% |
| cash | 14,580 | 1.00 | 1 | 0.0% |
| bank | 16,152 | 0.00 | 0 | 0.0% |

Delivery-platform money arrives about a week after the sale by design (weekly payouts). Among
the per-transaction channels, the wallet is the slowest: 39.8% of its payments take longer
than 2 days.

**Review workload** (`sql/07_review_queue_workload.sql`, `sql/08_review_decisions.sql`): the
1,397 payments in review hold ₹12.71 lakh. Payments that share a possible order are decided
together, so they reduce to 1,047 separate decisions, or 40.5 per week:

| Tier | Decisions | Per week | Payments | Amount |
|---|---|---|---|---|
| 1 quick confirm (one payment, one order, amount fits) | 518 | 20.0 | 518 | ₹4.45 lakh |
| 2 pairing only (equal payments and orders, same amounts) | 278 | 10.8 | 556 | ₹5.39 lakh |
| 3 money question (duplicate, unpaid order or amount differs) | 251 | 9.7 | 323 | ₹2.87 lakh |

Nearly half of the decisions (518 of 1,047, 49.5%, all bank payments) are yes/no
confirmations. Only the 251 money questions, 9.7 a week, need real investigation, most of them
in the wallet (133) and gateway (91) channels.

## Dashboard

A Streamlit dashboard in `app/` opens `data/recon.duckdb` read-only and gets its numbers by
running the SQL files in `sql/`. Each chart sits next to a table of the same numbers, and each
card names the SQL file behind it.

- **Overview:** headline cards (total sales, auto-match rate, confirmed leakage, money at risk,
  review decisions per week) and leakage by channel, confirmed vs at risk.

  ![Overview page](docs/images/overview.png)

- **Channels:** payment match rate, leakage in rupees and settlement delay for each channel,
  each chart with a table of the same numbers.

  ![Channels page](docs/images/channels.png)

- **Review queue:** review workload cards, decisions by tier and channel, and a filterable
  table of every payment in review with its candidate orders (filter by channel, by reason, or
  search by payment or order id).

  ![Review queue page](docs/images/review_queue.png)

- **About:** what the project does, the synthetic-data notice and the main limitations.

## How to run

Requires Python 3.13. Run every command from the project root.

```bash
# 1. Set up
git clone https://github.com/Soumik-05/payment-reconciliation-engine.git
cd payment-reconciliation-engine
python -m venv .venv
.venv\Scripts\activate            # Windows
# source .venv/bin/activate       # macOS / Linux
pip install -r requirements.txt

# 2. Generate data (optional: data/raw and data/ground_truth are committed,
#    and the fixed seed regenerates identical files)
python src/generate_data.py

# 3. Ingest into data/recon.duckdb (prints data-quality checks)
python -m src.ingest.run_ingest

# 4. Match (prints links per pass, review queue and anomalies)
python -m src.matching.pipeline

# 5. Evaluate against the answer key (writes data/processed/evaluation_*.csv)
python -m src.evaluation.evaluate

# 6. Run the tests
python -m pytest

# 7. Run the dashboard (opens at http://localhost:8501)
streamlit run app/streamlit_app.py
```

Each step rebuilds its outputs from scratch, so the whole chain can be re-run at any time.

## Limitations and honest notes

- **The data is synthetic.** The generator and the matcher were written together, so the
  matcher only faces the kinds of problems the generator injects. The 100% precision and 0
  false matches show that the rules are conservative on this data; they are not a measurement of
  real-world accuracy.
- **Thresholds were tuned on the same synthetic data.** Amount tolerances, delay windows, fee
  rates and the 20% "plausible amount" gap in `src/config.py` fit this data. Real data would
  need them re-tuned on a labelled sample, and re-checked as contracts change.
- **Swiggy and Zomato are matched at store-week level only.** If a weekly payout disagrees
  with POS, none of its orders are linked, because it is impossible to tell which order is at
  fault. This is why order-level recall is 24.7% for Swiggy and 23.1% for Zomato: 13,016
  platform orders are left unlinked because their store-week disagreed with POS (542
  store-weeks are flagged in `batch_exceptions`). An order-level payout report from the
  platforms would allow per-order matching.
- **UPI can arrive through two channels.** A missing UPI payment cannot be attributed to the
  gateway or the bank, so it is reported as "gateway/bank".
- **Look-alike orders are never auto-matched.** All 600 injected look-alike orders (same store,
  amount and time) go to review. A reference that ties each payment to exactly one order on
  both sides (the order id, or a UPI transaction reference recorded at the POS) would remove
  the ambiguity.
- **The review workload counts decisions, not time.** How long a reviewer needs per tier is
  not measured.

With real data, the main changes would be: parsers for each provider's actual report
formats (which change over time), bank-holiday-aware settlement windows, fee rates that vary
by card type and contract, chargebacks that arrive weeks after the sale, and a labelled
sample of real transactions to measure precision and recall honestly.

## Tech stack

- Python 3.13
- pandas 3.1.2, NumPy 2.5.5: data handling and the matching passes
- Faker 40.69.0: synthetic data generation
- DuckDB 2.0.1: single-file database (`data/recon.duckdb`); all SQL is standard and portable
  to PostgreSQL
- Streamlit 1.68.0: dashboard
- pytest 9.2.0: 38 tests with small hand-made examples for every matching module

## Project structure

```
data/raw/              synthetic POS and settlement files
data/ground_truth/     answer key, read only by src/evaluation
data/processed/        evaluation results (generated)
sql/                   table definitions and analysis queries
src/generate_data.py   synthetic data generator
src/ingest/            parsers and data-quality checks
src/matching/          the four passes, unconfirmed check, anomalies, pipeline
src/evaluation/        scoring against the answer key
src/config.py          every threshold, tolerance, fee rate and delay window
tests/                 pytest tests
app/                   Streamlit dashboard
docs/                  data dictionary
```
