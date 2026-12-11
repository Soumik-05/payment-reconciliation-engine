"""
streamlit_app.py - entry point of the reconciliation dashboard.

Run from the project root:

    .venv\\Scripts\\python -m streamlit run app/streamlit_app.py

If data/recon.duckdb is missing (for example on Streamlit Community Cloud, where it is not in
the repository), the first start builds it from the committed raw files with
src/build_database.py. That build never calls the model or needs an API key: the AI
explanations come from a saved file. After that, the pages only read the database
(read-only). Every number on every page comes from a SQL file in /sql, run by
app/queries.py. Nothing here reads the ground truth.
"""

import sys
from pathlib import Path

import streamlit as st

# Let the app import the project's src package (src.config, src.db).
ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src import build_database, config  # noqa: E402  (needs the path above)

st.set_page_config(layout="wide")


@st.cache_resource(
    show_spinner="First start: building the database from the raw files. This runs only once.",
    show_time=True,
)
def ensure_database():
    """Build data/recon.duckdb if it is missing, and return its path.

    st.cache_resource runs this once per server, not once per visitor: on Streamlit Community
    Cloud only the first visit waits, and a visit that arrives during the build waits for
    that same build instead of starting another one.
    """
    if not config.DB_PATH.exists():
        build_database.main()
    return config.DB_PATH


ensure_database()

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
