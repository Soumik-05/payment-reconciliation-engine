"""
build_database.py - entry point: builds data/recon.duckdb from committed files only.

Run from the project root:

    python -m src.build_database

The dashboard runs this itself on first start when data/recon.duckdb is missing, for example
on Streamlit Community Cloud, where the database is not in the repository. Steps:
  1. Ingest: load the raw CSV files from data/raw (src/ingest/run_ingest.py).
  2. Match: run the four matching passes (src/matching/pipeline.py).
  3. Load the saved AI explanations from data/ai/ai_explanations.csv into ai_explanations.

The model is never called here and no API key is needed: the explanations were written
earlier by src/llm/explainer.py and saved by src/llm/export_explanations.py. The ground truth
is never read here either.
"""

import time

from src import config, db
from src.ingest import run_ingest
from src.matching import pipeline


def load_saved_explanations():
    """Recreate the ai_explanations table and fill it from the committed CSV file."""
    con = db.connect(config.DB_PATH)
    db.run_sql_file(con, "12_create_ai_explanations.sql")
    db.load_table_csv(con, "ai_explanations", config.AI_EXPLANATIONS_CSV)
    rows = con.execute("SELECT COUNT(*) FROM ai_explanations").fetchone()[0]
    con.close()
    print(f"\nLoaded {rows:,} saved AI explanations from "
          f"{config.AI_EXPLANATIONS_CSV.relative_to(config.ROOT).as_posix()}")


def main():
    start = time.perf_counter()
    try:
        run_ingest.main()
        pipeline.main()
        load_saved_explanations()
    except Exception:
        # A half-built database would look finished to the next start, so remove it.
        db.delete_database(config.DB_PATH)
        raise
    print(f"Built {config.DB_PATH.relative_to(config.ROOT).as_posix()} "
          f"in {time.perf_counter() - start:.1f} s")


if __name__ == "__main__":
    main()
