"""
db.py - the only module (besides entry-point scripts) that reads files or touches DuckDB.

Every other module works on DataFrames only, which keeps it easy to test.
"""

from pathlib import Path

import duckdb
import pandas as pd

from src import config


def read_csv_as_text(path):
    """Read a CSV with every value as text, exactly as written (no cleaning)."""
    return pd.read_csv(path, dtype=str, keep_default_na=False)


def read_sql(file_name):
    """Read one SQL file from the /sql folder."""
    return (config.SQL_DIR / file_name).read_text(encoding="utf-8")


def fresh_database(db_path):
    """Delete the old database (and its write-ahead log) and open a new, empty one."""
    for old_file in [db_path, Path(str(db_path) + ".wal")]:
        old_file.unlink(missing_ok=True)
    return duckdb.connect(str(db_path))


def connect(db_path, read_only=False):
    """Open the existing database."""
    return duckdb.connect(str(db_path), read_only=read_only)


def read_table(con, table_name):
    """A whole table as a DataFrame."""
    return con.execute(f"SELECT * FROM {table_name}").df()


def run_sql_file(con, file_name):
    """Run every statement in a SQL file, e.g. CREATE TABLE statements."""
    con.execute(read_sql(file_name))


def query_sql_file(con, file_name):
    """Run a SQL file that ends in a SELECT and return the result as a DataFrame."""
    return con.execute(read_sql(file_name)).df()


def load_table(con, table_name, df):
    """Insert a DataFrame into an existing table (columns must be in the table's order)."""
    con.register("incoming", df)
    con.execute(f"INSERT INTO {table_name} SELECT * FROM incoming")
    con.unregister("incoming")


def save_raw_copy(con, table_name, df):
    """Create a new table holding the DataFrame exactly as it is (used for raw_* tables)."""
    con.register("incoming", df)
    con.execute(f"CREATE TABLE {table_name} AS SELECT * FROM incoming")
    con.unregister("incoming")
