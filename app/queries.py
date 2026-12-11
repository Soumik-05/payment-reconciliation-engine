"""
queries.py - runs the SQL files in /sql for the dashboard and caches the results.

The dashboard writes no SQL of its own: every number on a page comes from one of these
files, so the dashboard and the SQL a reviewer reads can never disagree. The database is
opened read-only, so the dashboard can never change it.
"""

import pandas as pd
import streamlit as st

from src import config, db


@st.cache_data(ttl="10m", show_spinner="Running query...")
def run_query(file_name: str) -> pd.DataFrame:
    """Run one SQL file from /sql against data/recon.duckdb and return its result.

    Results are cached for 10 minutes, so re-running the pipeline shows up after that
    (or straight away with "Clear cache" in the app menu).
    """
    con = db.connect(config.DB_PATH, read_only=True)
    try:
        return db.query_sql_file(con, file_name)
    finally:
        con.close()
