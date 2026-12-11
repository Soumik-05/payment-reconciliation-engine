"""
streamlit_app.py - entry point of the reconciliation dashboard.

Run from the project root, after the pipeline has built data/recon.duckdb:

    .venv\\Scripts\\python -m streamlit run app/streamlit_app.py

The dashboard only reads the database (read-only). Every number on every page comes from
a SQL file in /sql, run by app/queries.py. Nothing here reads the ground truth.
"""

import sys
from pathlib import Path

import streamlit as st

# Let the app import the project's src package (src.config, src.db).
ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src import config  # noqa: E402  (needs the path above)

st.set_page_config(layout="wide")

if not config.DB_PATH.exists():
    st.error(
        "Build it first from the project root:\n\n"
        "`python src/generate_data.py`, then `python -m src.ingest.run_ingest`, "
        "then `python -m src.matching.pipeline`.",
        title="data/recon.duckdb was not found",
    )
    st.stop()

page = st.navigation(
    [
        st.Page(
            "app_pages/overview.py",
            title="Overview",
            icon=":material/dashboard:",
            help="Headline numbers: sales, auto-match rate, leakage, money at risk "
                 "and review workload, with leakage by channel.",
        ),
        st.Page(
            "app_pages/channels.py",
            title="Channels",
            icon=":material/account_balance:",
            help="Match rate, leakage and settlement delay for each payment channel.",
        ),
        st.Page(
            "app_pages/review_queue.py",
            title="Review queue",
            icon=":material/fact_check:",
            help="Payments a person must decide on: decisions by tier and channel, and "
                 "a filterable list of each payment with its possible orders.",
        ),
        st.Page(
            "app_pages/about.py",
            title="About",
            icon=":material/info:",
            help="What the project does, where the numbers come from, and its limits.",
        ),
    ],
    position="top",
)

st.title(page.title, icon=page.icon)
page.run()
