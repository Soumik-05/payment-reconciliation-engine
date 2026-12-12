"""
config.py - project-wide settings, in one place.

File locations, plus every threshold, tolerance, fee rate and delay window the matcher uses.

Note: the data generator keeps its own settings inside src/generate_data.py on purpose.
The matcher must never import from generate_data.py, so it cannot "peek" at how the
problems in the data were made. The fee rates below are what the merchant's contracts say,
which is what a real reconciliation team would know.
"""

from pathlib import Path

# ---------------------------------------------------------------------------
# Files
# ---------------------------------------------------------------------------
ROOT = Path(__file__).resolve().parent.parent
RAW_DIR = ROOT / "data" / "raw"
SQL_DIR = ROOT / "sql"
DB_PATH = ROOT / "data" / "recon.duckdb"
GROUND_TRUTH_DIR = ROOT / "data" / "ground_truth"   # read ONLY by src/evaluation
PROCESSED_DIR = ROOT / "data" / "processed"
# The ai_explanations table saved as a committed file, so the dashboard can rebuild its
# database (src/build_database.py) without calling the model or needing an API key.
AI_EXPLANATIONS_CSV = ROOT / "data" / "ai" / "ai_explanations.csv"

# ---------------------------------------------------------------------------
# Channels
# ---------------------------------------------------------------------------
# Channels that report one row per transaction, and which ones each payment method can use.
PER_TRANSACTION_CHANNELS = ["gateway", "wallet", "bank"]
CHANNELS_FOR_METHOD = {
    "UPI": ["gateway", "bank"],   # UPI via the gateway terminal, or straight to the bank QR
    "CARD": ["gateway"],
    "WALLET": ["wallet"],
}
# Delivery platforms pay in weekly batches.
PLATFORM_FOR_METHOD = {"SWIGGY": "swiggy", "ZOMATO": "zomato"}

# ---------------------------------------------------------------------------
# Fees (from the merchant's contracts): fee = amount x rate, plus GST on the fee.
# ---------------------------------------------------------------------------
FEE_RATE = {
    "gateway": {"UPI": 0.004, "CARD": 0.018},
    "wallet": {"WALLET": 0.019},
    "bank": {"UPI": 0.0},
}
GST_ON_FEE_RATE = 0.18

# ---------------------------------------------------------------------------
# Tolerances (rupees)
# ---------------------------------------------------------------------------
ROUNDING_TOLERANCE = 0.01   # a gap of 1 paisa or less is rounding, not a mismatch
NET_AMOUNT_TOLERANCE = 0.05  # pass 2: allowed gap between actual net and expected net
BATCH_AMOUNT_TOLERANCE = 0.05  # pass 3: payout gross vs POS gross for the week
CASH_TOLERANCE = 1.00       # pass 4: cash deposit vs POS cash for the day
# Unconfirmed check: a same-store row with no reference is a *possible* settlement when its
# gross is within this share of the order amount (it is never matched, only sent to review).
PLAUSIBLE_AMOUNT_GAP_RATE = 0.20

# ---------------------------------------------------------------------------
# Delay windows (days from order date to settlement date)
# ---------------------------------------------------------------------------
# Pass 2 only looks for a settlement inside this window: (earliest, latest).
SETTLEMENT_WINDOW_DAYS = {"gateway": (0, 4), "wallet": (0, 7), "bank": (0, 1)}
# The channel's promised settlement time. Later than this is flagged "delayed".
EXPECTED_DELAY_DAYS = {"gateway": 2, "wallet": 2, "bank": 0}

# ---------------------------------------------------------------------------
# Confidence of each kind of match (0 to 1)
# ---------------------------------------------------------------------------
CONFIDENCE = {
    "reference_exact": 1.00,            # pass 1: our order id + same amount
    "reference_rounding": 0.99,         # pass 1: our order id + amount within 1 paisa
    "reference_amount_differs": 0.95,   # pass 1: our order id, but a different amount
    "rules_unique": 0.85,               # pass 2: the only candidate on store, amount and date
    "batch_clean": 0.90,                # pass 3: order inside a payout whose totals agree
    "cash_ok": 0.90,                    # pass 4: cash order inside a deposit that agrees
    "cash_mismatch": 0.70,              # pass 4: cash order inside a deposit that does not agree
}

# ---------------------------------------------------------------------------
# AI explanations of review decisions (src/llm)
# ---------------------------------------------------------------------------
# The model only writes text about results the matcher already computed. It never matches.
LLM_MODEL = "openai/gpt-oss-20b"      # Groq production model; has its own daily token limit
LLM_REASONING_EFFORT = "low"          # this model thinks before it answers; "low" keeps that short
LLM_TEMPERATURE = 0                   # always pick the most likely words, so answers repeat
LLM_SEED = 42                         # fixed seed, like the rest of the project
LLM_MAX_OUTPUT_TOKENS = 1000          # thinking + answer; the answer itself is about 80 tokens
LLM_TIMEOUT_SECONDS = 30              # give up on one request after this long
LLM_MAX_ATTEMPTS = 6                  # first try + 5 retries
LLM_RETRY_WAIT_SECONDS = 2            # waits of 2, 4, 8, 16, 32 seconds (about 1 minute)
LLM_MAX_WAIT_SECONDS = 120            # a longer wait asked by the API means a daily limit: stop
LLM_MAX_EXPLANATION_CHARS = 400       # "1-2 sentences": a longer explanation is not accepted
LLM_CACHE_DIR = PROCESSED_DIR / "llm_cache"   # one JSON file per answered prompt
LLM_SAMPLE_SIZE = 150                 # decisions the model is asked about (stratified sample);
                                      # about 130K tokens, under the 200K-a-day limit
LLM_REVIEW_EXPORT_SIZE = 20           # sample explanations exported for a person to mark
LLM_REVIEW_EXPORT_PATH = ROOT / "docs" / "ai_explanation_review.md"      # v1, marked by a person
# Prompt v2 (src/llm/review_rerun.py): the same reviewed decisions asked again. Kept apart
# from every v1 result, which stays as it is.
AI_EXPLANATIONS_V2_CSV = ROOT / "data" / "ai" / "ai_explanations_v2.csv"
LLM_REVIEW_EXPORT_V2_PATH = ROOT / "docs" / "ai_explanation_review_v2.md"      # v2, marked by a person
# Prompt v3: the same decisions again, kept apart from every v1 and v2 result.
AI_EXPLANATIONS_V3_CSV = ROOT / "data" / "ai" / "ai_explanations_v3.csv"
LLM_REVIEW_EXPORT_V3_PATH = ROOT / "docs" / "ai_explanation_review_v3.md"
# Held-out check of prompt v3 (src/llm/holdout.py): sample decisions that were not used to
# write any prompt, picked with a different seed. Kept apart from every other result.
LLM_HOLDOUT_SIZE = 20
LLM_HOLDOUT_SEED = 7
AI_EXPLANATIONS_V3_HOLDOUT_CSV = ROOT / "data" / "ai" / "ai_explanations_v3_holdout.csv"
LLM_REVIEW_EXPORT_V3_HOLDOUT_PATH = ROOT / "docs" / "ai_explanation_review_v3_holdout.md"
