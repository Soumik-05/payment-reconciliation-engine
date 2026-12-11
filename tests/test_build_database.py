"""Tests for building the database from committed files (src/build_database.py, src/db.py)."""

import subprocess
import sys

from src import config, db


def test_table_csv_round_trip_keeps_values_types_and_nulls(tmp_path):
    # A small table with the kinds of values ai_explanations holds: text with commas and
    # quotes (JSON), booleans, whole numbers, decimals, and NULLs.
    create = """CREATE TABLE t (id VARCHAR NOT NULL, evidence VARCHAR, ok BOOLEAN,
                                attempts INTEGER, seconds DECIMAL(8,3))"""
    rows = [
        ("A1", '{"paid_rs":"799.39","reason":"twin_pair"}', True, 2, 1.25),
        ("A2", "says, with a comma", False, None, None),
        ("A3", None, None, 1, 0.5),
    ]
    con = db.connect(tmp_path / "first.duckdb")
    con.execute(create)
    con.executemany("INSERT INTO t VALUES (?, ?, ?, ?, ?)", rows)
    db.save_table_csv(con, "t", tmp_path / "saved" / "t.csv")
    saved = con.execute("SELECT * FROM t ORDER BY id").fetchall()
    con.close()

    con = db.connect(tmp_path / "second.duckdb")
    con.execute(create)
    db.load_table_csv(con, "t", tmp_path / "saved" / "t.csv")
    loaded = con.execute("SELECT * FROM t ORDER BY id").fetchall()
    con.close()

    assert loaded == saved
    assert loaded[1][3] is None and loaded[2][1] is None   # NULLs stay NULL


def test_saved_explanations_file_fits_the_table(tmp_path):
    # The committed file must load into the table sql/12 creates; if sql/12 changes,
    # the file has to be exported again (python -m src.llm.export_explanations).
    con = db.connect(tmp_path / "check.duckdb")
    db.run_sql_file(con, "12_create_ai_explanations.sql")
    db.load_table_csv(con, "ai_explanations", config.AI_EXPLANATIONS_CSV)
    rows, decisions = con.execute(
        "SELECT COUNT(*), COUNT(DISTINCT decision_id) FROM ai_explanations").fetchone()
    con.close()
    assert rows > 0
    assert rows == decisions   # one row per review decision


def test_build_never_loads_the_model_client():
    # The deployed dashboard has no API key: building the database must not even import
    # the model client (src/llm/client.py) or the groq library.
    code = ("import sys, src.build_database; "
            "print(sorted(m for m in sys.modules if m == 'groq' or m.startswith('src.llm')))")
    result = subprocess.run([sys.executable, "-c", code], cwd=config.ROOT,
                            capture_output=True, text=True, check=True)
    assert result.stdout.strip() == "[]"


def test_dashboard_code_never_uses_the_model():
    # The pages may mention the explainer in help text, but never import it or read the key.
    for path in (config.ROOT / "app").rglob("*.py"):
        code = path.read_text(encoding="utf-8")
        imports = [line.strip() for line in code.splitlines()
                   if line.strip().startswith(("import ", "from "))]
        assert not [line for line in imports if "src.llm" in line or "groq" in line], path
        assert "GROQ_API_KEY" not in code, path
