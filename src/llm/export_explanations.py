"""
export_explanations.py - entry point: saves the ai_explanations table to a committed CSV file.

Run from the project root (src/llm/explainer.py also runs it at the end of every run):

    python -m src.llm.export_explanations

Why: the deployed dashboard has no API key and must never call the model. When it builds
its database on first start (src/build_database.py), it loads the explanations from this
file instead. The file holds exactly what the table holds, including the evaluation columns.
"""

from src import config, db


def main():
    con = db.connect(config.DB_PATH, read_only=True)
    db.save_table_csv(con, "ai_explanations", config.AI_EXPLANATIONS_CSV)
    rows = con.execute("SELECT COUNT(*) FROM ai_explanations").fetchone()[0]
    con.close()
    print(f"Saved {rows:,} rows of ai_explanations to "
          f"{config.AI_EXPLANATIONS_CSV.relative_to(config.ROOT).as_posix()}")


if __name__ == "__main__":
    main()
