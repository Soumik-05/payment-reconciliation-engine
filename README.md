# Payment Reconciliation Engine

A reconciliation engine for Indian retail and F&B businesses. It matches point-of-sale (POS)
sales to the money that actually arrives, finds leakage, and explains every exception.

**Live demo:** https://soumik-recon-engine.streamlit.app (a free Streamlit Community Cloud app,
so it may take a minute to wake up if nobody has opened it recently).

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
        SQL["sql/04–13<br/>match rate · leakage · delay · workload"]
        DASH["Streamlit dashboard<br/>Overview · Channels · Review queue"]
        SQL --> DASH
    end

    EVAL["5 · Evaluation · evaluate.py<br/>precision · recall · false matches"]

    LLM["AI explainer · src/llm/<br/>gpt-oss-20b via Groq<br/>guardrails: number/ID, claim and action checks"]

    POS --> PAR
    SET --> PAR
    DQ --> DB --> P1
    CFG -.-> MATCH
    AN --> OUT
    OUT --> SQL
    OUT -->|review_queue| REV
    OUT -->|review_queue| LLM
    LLM -->|"ai_explanations<br/>Review queue page"| DASH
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

## AI exception explainer

Each review decision gets a short plain-English explanation and a suggested next step, so a
reviewer can see at a glance why a payment is waiting and what to check. The explainer
(`src/llm/`) only writes text about results the matcher has already computed. It never
matches, never changes an amount and never calculates: its only output is text in the
`ai_explanations` table (and `ai_explanations_v2`, `ai_explanations_v3` for the prompt re-runs,
`ai_explanations_v3_holdout` for the held-out check), and the reviewer makes every decision.

**How it works**

1. **Evidence from the database only.** For each decision, code builds an evidence packet: the
   payments, their possible orders, amounts, dates and review reasons, and for every
   payment-order pair the gap (paid minus order), whether it was paid less, more or the same,
   and whether the reference and the store match (the reference uses the matcher's own pass-1
   rule). Every comparison is worked out in Python, so the model has nothing to calculate.
2. **The model** (`openai/gpt-oss-20b` through the Groq API) answers in a strict JSON format
   that the API enforces: an explanation of at most two sentences, one suggested action from a
   fixed list (`confirm_match`, `pick_between_orders`, `raise_short_payment_claim`,
   `check_overpayment`, `check_duplicate`, `investigate_missing`) and three true/false claims
   (`reference_matches`, `store_matches`, `amount_matches`). Temperature is 0 with a fixed
   seed, and every answer is cached locally, so a re-run makes no new API calls.
3. **Guardrails.** An answer is shown only if it passes two checks:
   - *Number and ID check:* every number and ID in the explanation must appear in its evidence.
   - *Claim check:* each true/false claim must agree with the evidence. Words cannot be checked
     by pattern matching: an earlier explanation said a reference matched when the evidence
     showed none, and every number in it was correct. The claims make that kind of error
     checkable.

   If an answer fails a check, or the model is unavailable, the reviewer sees a template
   explanation built from the evidence by code, with the action the review reason implies,
   marked "template".

   *Action guardrail (every prompt version):* the suggested action shown is always the one the
   review reason implies. If the model's text is shown but it suggested a different action,
   the row is marked "model disagreed" (added after the held-out check below).

**Evaluation** (`src/llm/evaluate_explanations.py`)

The model was asked about a stratified sample of 150 of the 1,047 review decisions,
proportional across tiers, channels and review reasons: every share is within 0.4 points of
all decisions, and the sample includes 9 of the 60 `possible_duplicate` decisions. All 150
answers come from the same model. The yardstick is the action each decision's review reason
implies by a fixed rule; no ground truth is used.

| Measure | Result |
|---|---|
| Valid replies | 150 of 150 |
| Suggested action agrees with the rule: first rule | 146 of 150 (97.3%) |
| Suggested action agrees with the rule: refined rule | **148 of 150 (98.7%)** |
| Rejected: number or ID not in evidence | 0 of 150 |
| Rejected: claim contradicts evidence | 1 of 150 (0.7%) |
| API requests, including retries after rate limits | 274 |
| Tokens | 129,510 (103,154 prompt + 26,356 completion) |
| Time waiting for the API | 515.7 s (1.88 s per request) |

The rule was refined after reviewing the model's disagreements. When every payment in a
decision is more than every possible order, no order fits, so choosing between orders is the
wrong first step: the refined rule gives `check_overpayment` where the first rule gave
`pick_between_orders`. This changed the rule's action for 2 of the 150 sample decisions, and
the agreement was recomputed from the cached answers with no new API calls. Of the 2
remaining disagreements, one is a model error (`check_duplicate` for two equal payments and
two equal orders) and the other is the answer the claim check rejected.

**Human review** ([`docs/ai_explanation_review.md`](docs/ai_explanation_review.md))

20 explanations, picked at random (seed 42) from the 150, were marked by hand as clear and
correct or not: **15 of 20 yes**. All 20 had passed both guardrails, so the 5 failures are the
kind the automatic checks cannot see:

- **Overconfident "confirmed" wording on truncated narrations** (4 of the 11
  `narration_truncated` explanations reviewed). The bank narration was cut off, so the store
  is unknown, which is exactly why the payment is in review. Yet the explanation says the
  payment should be confirmed because the amount matches. The numbers and the claims were
  right (`store_matches` false), so neither check fails: the problem is the conclusion, not a
  fact.
- **Wrong channel vocabulary** (1 of 20). The explanation of a wallet payment mentions a "bank
  narration". The claims say nothing about the channel, and the text has no wrong number or ID.

**Prompt v2** (`src/llm/review_rerun.py`, [`docs/ai_explanation_review_v2.md`](docs/ai_explanation_review_v2.md))

A second prompt version was written from the human review and run on the same 20 decisions
only, not on all 1,047. Prompt v1, its answers and every v1 figure above are kept unchanged;
the v2 answers are stored separately (table `ai_explanations_v2`,
`data/ai/ai_explanations_v2.csv`, each row labelled `prompt_version = v2`).

- **What changed:** the explanation must say what the reviewer has to check and never call a
  match "confirmed", "correct" or "linked"; each payment's record is named by its channel, with
  "bank narration" only for bank payments; `check_overpayment` is described as "paid more than
  every possible order".
- **Wording guardrail (v2):** an explanation is rejected, and the template shown instead, if
  it contains "confirmed", "is linked to" or "correct match" (whole words, so "unconfirmed"
  passes), or "bank narration" when no payment in the decision is a bank payment. Run
  afterwards on the 20 v1 answers, it flags exactly the 5 marked "no".

| Same 20 decisions | v1 | v2 |
|---|---|---|
| Human review: clear and correct | 15 of 20 | **18 of 20** |
| Rejected by the guardrail | 0 | 0 |
| Model text breaking a v2 wording rule | 5 | 0 |
| Suggested action agrees with the refined rule | 20 of 20 | 20 of 20 |
| Tokens per decision (mean) | 858.8 | 968.5 |

The v2 human review found two problems:

- **(a) The guardrail blocks only the exact phrase "bank narration".** The explanation of a
  wallet payment says the store "matches the narration"; without the word "bank" it passed the
  guardrail, and only the human review caught it.
- **(b) Safer but vaguer.** v2 no longer calls a match confirmed, but it often drops the
  numbers: 2 of 20 v2 explanations state an amount, against 17 of 20 in v1, and of the 3
  decisions with a gap between payment and order, v2 states the gap in 1 (v1: 2). One v2
  explanation only repeats the example sentence from the prompt.

v2 was written after reading these 20 answers and checked on the same 20, so 18 of 20 is not
an independent test; a fresh sample is needed for that.

**Prompt v3** (`src/llm/review_rerun.py v3`, [`docs/ai_explanation_review_v3.md`](docs/ai_explanation_review_v3.md))

Prompt v3 is v2 plus three instructions, written from the v2 review and again run on the same
20 decisions only. The v1 and v2 answers and figures are kept unchanged; the v3 answers are
stored separately (table `ai_explanations_v3`, `data/ai/ai_explanations_v3.csv`, each row
labelled `prompt_version = v3`).

- **What v3 adds:** state the payment amount, the order amount and, if they differ, the gap,
  copied from the evidence; never use the word "narration" for a non-bank payment; never copy
  example sentences from the instructions.
- **Guardrail (v3):** on top of v2's checks, an explanation is rejected if it uses the word
  "narration" on its own when no payment in the decision is a bank payment (fixing finding
  (a)), or if it states none of the evidence's amounts: what was paid, what was ordered, or a
  gap that is not zero (digits inside IDs and dates do not count). Run afterwards on the v2
  answers, these rules flag 19 of 20, including both marked "no".

| Same 20 decisions | v1 | v2 | v3 |
|---|---|---|---|
| Human review: clear and correct | 15 of 20 | 18 of 20 | **20 of 20** |
| Explanations stating an amount from the evidence | 17 | 2 | **20** |
| Of the 3 decisions with a gap, the gap stated | 2 | 1 | 3 |
| Rejected by the guardrail | 0 | 0 | 0 |
| Suggested action agrees with the refined rule | 20 of 20 | 20 of 20 | 20 of 20 |
| Tokens per decision (mean) | 858.8 | 968.5 | 1,081.8 |

All 20 v3 explanations were marked clear and correct, 6 of them with a note: 2 still reuse
the example phrase from the instructions (now after the amounts, so the "never copy"
instruction only partly worked, and no guardrail checks for copying), 3 are slightly vague
about what to check, and 1 has odd wording ("amount was truncated" for a short wallet
payment).

**Caveat: these scores are not an independent test.** All three prompts were refined on the
same 20 decisions: v2 was written from the v1 review, v3 from the v2 review, and each was
scored on those 20 again. So 15 → 18 → 20 of 20 shows that v3 fixes the problems found in
these answers, not how well it explains decisions it has never seen. The held-out check below
tests that: v3, unchanged, on 20 decisions that were not used for tuning, marked the same way.

**Held-out check** (`src/llm/holdout.py`, [`docs/ai_explanation_review_v3_holdout.md`](docs/ai_explanation_review_v3_holdout.md))

Prompt v3, unchanged, was run on 20 decisions never used for tuning: a stratified sample (by
tier, channel and review reason, seed 7) of the 130 sample decisions that were not in the
earlier reviews. They cover 7 of the 11 groups, including 3 groups the reviewed 20 did not
have. The answers are stored separately (table `ai_explanations_v3_holdout`,
`data/ai/ai_explanations_v3_holdout.csv`), and every earlier result is unchanged.

| Prompt v3 | Tuning set (the 20 reviewed) | Held-out 20 |
|---|---|---|
| Human review: clear and correct | 20 of 20 | **19 of 20** |
| Explanations stating an amount from the evidence | 20 | 20 |
| Of the 3 decisions with a gap, the gap stated | 3 | 3 |
| Rejected by the guardrail | 0 | 0 |
| Suggested action agrees with the refined rule | 20 of 20 | 19 of 20 |
| Tokens per decision (mean) | 1,081.8 | 1,089.7 |

The amounts and the guardrail results hold on decisions v3 was not written for. The one
failure is a wrong action, not a wrong fact: two bank payments of ₹493.23, each possible for
two orders of ₹493.23, is a pairing case (rule: `pick_between_orders`), but the model
suggested `check_duplicate` and wrote about "duplicate charges". Every amount, ID and claim in
it was right, so it passed the fact guardrail; only the action comparison and the human review
caught it. Its group (bank, pairing only) was not among the 20 decisions the prompts were
refined on. v1 made the same mistake once in the 150-decision sample (the `check_duplicate`
disagreement above), and the dashboard showed that action until the action guardrail was
added. Two more held-out explanations were marked yes with a note: one says the payments match
"the order dates" when the orders are a day earlier, and one again reuses the example phrase
from the instructions.

**Action guardrail** (`sql/13_ai_explanations.sql`, `src/llm/guardrail.py`). The fact checks
cannot judge an action, so the rule's action now always wins, for every prompt version: the
suggested action shown is the one the review reason implies. When the model's text is shown
but its action differs, the dashboard keeps the text and marks the row "model disagreed" in a
**Model check** column (a rejected answer shows the template, which already follows the rule).
The saved answers are not changed; the rule is applied when the dashboard reads them. Of the
1,047 decisions on the dashboard, 1 is marked: the v1 `check_duplicate` answer above.

**Limitations**

- **Free-tier token limits.** The free Groq tier allows 200,000 tokens a day per model and
  8,000 a minute (from the API's rate-limit responses). The first model tried,
  `openai/gpt-oss-120b`, reached its daily limit before the sample was finished, so the
  evaluation was run on `openai/gpt-oss-20b`, which has its own limit. The 150-decision sample
  used 129,510 tokens; explaining every decision would not fit in one day's free limit, so
  decisions outside the sample show the template.
- **Sample-based evaluation.** The figures cover 150 of 1,047 decisions. Agreement is measured
  against a rule, not against ground truth, and each human review covers 20 explanations marked
  by one person.
- **The refined rule was checked on the same sample.** It was changed after looking at this
  sample's disagreements, so the 148 of 150 figure is not an independent test; the 146 of 150
  figure is the one measured before any change.
- **Answers can change between runs.** The answer cache is not committed. A fresh run, or an
  update to the model behind the API, can produce different wording.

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
  table of every payment in review with its candidate orders (filter by channel, by reason, by
  "Written by", or search by payment or order id). Each row also shows the **AI explanation**
  and **Suggested action** for its decision, and a "Written by" column that says whether the
  text came from the model or from the template. The suggested action is always the rule's;
  a **Model check** column marks "model disagreed" where the model's text is shown but it
  suggested a different action. Rows written by the model are listed first, and the "Written
  by" filter (model / template) shows only one kind.

  ![Review queue page](docs/images/review_queue.png)

- **About:** what the project does, the synthetic-data notice and the main limitations.

### Deploying on Streamlit Community Cloud

The database is not in the repository (`*.duckdb` is ignored), so the app builds it itself:

- **First start:** if `data/recon.duckdb` is missing, `app/streamlit_app.py` runs
  `src/build_database.py` behind a spinner. It ingests the committed raw files, runs the
  matching pipeline, and loads the saved AI explanations. `st.cache_resource` makes this run
  once per server: a visitor who arrives during the build waits for the same build, and later
  visitors skip it. On the development laptop the build printed `Built data/recon.duckdb in
  9.3 s` (8.4 s on a second run); Community Cloud's shared machines may be slower.
- **No API key:** the deployed app never calls the model or needs `GROQ_API_KEY`. The AI
  explanations come from `data/ai/ai_explanations.csv`, a committed copy of the
  `ai_explanations` table written by `src/llm/export_explanations.py` (the explainer runs it
  at the end of every run). The app therefore shows the explanations of the last explainer
  run.
- **Settings:** repository `Soumik-05/payment-reconciliation-engine`, branch `main`, main file
  `app/streamlit_app.py`, and Python 3.13 under Advanced settings. No secrets are needed.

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
#    Or steps 3 and 4 plus the saved AI explanations in one command
#    (what the dashboard runs on first start when data/recon.duckdb is missing):
python -m src.build_database

# 5. Evaluate against the answer key (writes data/processed/evaluation_*.csv)
python -m src.evaluation.evaluate

# 6. Optional: AI explanations for the review queue. Needs a Groq API key in a
#    .env file in the project root (GROQ_API_KEY=...); .env is never committed.
python -m src.llm.explainer               # asks the model about the sample, writes ai_explanations
                                          # and saves it to data/ai/ai_explanations.csv
python -m src.llm.export_explanations     # saves the table to that file again (no API calls)
python -m src.llm.evaluate_explanations   # writes data/processed/llm_evaluation_*.csv
python -m src.llm.review_export           # writes docs/ai_explanation_review.md (never overwrites it)
python -m src.llm.review_rerun v2         # prompt v2 on the same reviewed decisions (v1 untouched)
python -m src.llm.review_export_v2        # writes docs/ai_explanation_review_v2.md (never overwrites it)
python -m src.llm.review_rerun v3         # prompt v3 on the same decisions (v1 and v2 untouched)
python -m src.llm.review_export_v3        # writes docs/ai_explanation_review_v3.md (never overwrites it)
python -m src.llm.holdout                 # prompt v3 on 20 held-out decisions (no other version touched)
python -m src.llm.review_export_v3_holdout # writes docs/ai_explanation_review_v3_holdout.md (never overwrites it)

# 7. Run the tests (no API calls: the explainer tests use a fake model)
python -m pytest

# 8. Run the dashboard (opens at http://localhost:8501; builds data/recon.duckdb first
#    if it is missing)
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

## Future work

- **Explain all 1,047 decisions with prompt v3.** Today the dashboard shows v1's answers for
  the 150-decision sample and the template for every other decision. At about 1,090 tokens per
  decision (v3's mean: 1,081.8 on the 20 reviewed, 1,089.7 on the 20 held out), all 1,047
  would not fit in one day's free limit: it takes several daily runs (the answer cache lets
  each run continue where the last one stopped), or one run on a paid tier. The action
  guardrail keeps the rule's action on every row either way.
- **Pairing versus duplicate in the prompt.** Both action errors seen so far (v1 in the sample,
  v3 held out) call two payments with two possible orders a duplicate. A v4 prompt could say
  that two payments and two orders is a pairing case; it would then need a new held-out sample,
  not these 40 decisions.
- **A check for copied instruction phrases.** The "never copy" instruction only partly works:
  2 of the 20 reviewed and 1 of the 20 held-out v3 explanations reuse the example phrase. A
  guardrail could reject text that repeats a sentence from the prompt.
- **Learning from reviewer feedback.** Every decision a reviewer makes is a label. Collected
  over time, these labels could re-tune the tolerances and delay windows in `src/config.py`,
  validated on held-out labelled data rather than the data they were tuned on, and train a
  supervised model that ranks the candidate orders for ambiguous cases, so the reviewer sees
  the most likely order first. The reviewer would still make the decision.
- **LLM-proposed rule changes, under control.** A model could read reviewer decisions and
  propose rule changes, such as a new tolerance. Each proposal would be stored as data rather
  than code, validated on a held-out set, run in shadow mode next to the live rules without
  affecting any match, approved by a person, and versioned rather than deleted. Matching rules
  in finance must be auditable and reversible: it must always be possible to say which rule
  version produced a match, and to roll a change back.
- **Rule follow-up.** Decide whether a payment that is less than every possible order should
  become a short-payment check; today it goes to `pick_between_orders`. (The instructions for
  `check_overpayment`, "paid more than every possible order", were updated in prompt v2.)

## Tech stack

- Python 3.13
- pandas 3.1.2, NumPy 2.5.5: data handling and the matching passes
- Faker 40.69.0: synthetic data generation
- DuckDB 2.0.1: single-file database (`data/recon.duckdb`); all SQL is standard and portable
  to PostgreSQL
- Streamlit 1.68.0: dashboard
- groq 1.7.0, python-dotenv 1.2.4: AI exception explainer (Groq API; the key is read from `.env`)
- pytest 9.2.0: 131 tests with small hand-made examples for every matching module, and a fake
  model for the explainer

## Project structure

```
data/raw/              synthetic POS and settlement files
data/ground_truth/     answer key, read only by src/evaluation
data/processed/        evaluation results and the model's answer cache (generated)
data/ai/               saved AI explanations (ai_explanations.csv is loaded by the dashboard's
                       first-start build; the v2 and v3 files are the prompt re-runs)
sql/                   table definitions and analysis queries
src/generate_data.py   synthetic data generator
src/build_database.py  builds data/recon.duckdb from committed files (no API calls)
src/ingest/            parsers and data-quality checks
src/matching/          the four passes, unconfirmed check, anomalies, pipeline
src/evaluation/        scoring against the answer key
src/llm/               AI exception explainer: model client, guardrail, sample, evaluation,
                       held-out check, exports
src/config.py          every threshold, tolerance, fee rate and delay window
tests/                 pytest tests
app/                   Streamlit dashboard
docs/                  data dictionary, human review of AI explanations
```
