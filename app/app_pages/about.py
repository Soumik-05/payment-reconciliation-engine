"""About page: what the project does, where the numbers come from, and its limits."""

import streamlit as st

from src import config

st.markdown(
    """
### What it does

A payment reconciliation engine for Indian retail and food businesses. It matches every
POS sale to the money that should arrive for it: UPI and card payments through a gateway,
UPI straight to the bank, wallet payments, Swiggy and Zomato weekly payouts, and daily
cash deposits. Then it reports money that never arrived, money that arrived short or
late, and payments a person still has to decide on.

### How matching works

1. **Exact:** the channel sent back our order ID.
2. **Rules:** same store, the amount we expect after fees, and a date inside the
   channel's settlement window. A match is made only when exactly one order fits.
3. **Batches:** Swiggy and Zomato weekly payouts are compared with POS totals.
4. **Cash:** each day's POS cash is compared with that day's bank deposit.

Anything uncertain goes to the review queue instead of being matched. A wrong match is
worse than no match.

### Where the numbers come from

Every number on these pages comes from a SQL file in `/sql`, run read-only against
`data/recon.duckdb`. Each chart and card names its file. The dashboard has no query
logic of its own.
"""
)

st.info(
    "All data is synthetic: generated with a fixed random seed and modelled on Indian "
    "gateway, wallet, bank and delivery-platform formats. No real business, customer or "
    "payment is shown.",
    title="Synthetic data",
    icon=":material/science:",
)

st.markdown(
    f"""
### Main limitations

- **Swiggy and Zomato orders are linked only for weeks whose payout agrees with POS.**
  Other weeks are reported as batch exceptions, so these channels' match rates and
  delays describe the clean weeks only.
- **The "unconfirmed" amount limit ({config.PLAUSIBLE_AMOUNT_GAP_RATE:.0%}) was chosen
  knowing how the test data was generated.** A real deployment should set it from the
  business's own history of short payments.
- **Leakage and money at risk are order values,** before gateway fees and platform
  commission, so the cash actually lost is somewhat lower.
- **"gateway/bank" is not a channel:** it means UPI orders whose payment could have come
  through either one.
- **Review decisions are counted, not timed.** Reviewer minutes per decision must be
  measured before planning staff hours.
- **The dashboard shows the last pipeline run.** Results are cached for 10 minutes; use
  "Clear cache" in the app menu after re-running the pipeline.
- **Match quality is checked separately.** `src/evaluation/evaluate.py` compares the
  results with the generator's answer key; the dashboard never reads that answer key.
"""
)
