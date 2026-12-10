"""
config.py - project-wide settings, in one place.

Holds file locations now. Matcher thresholds, tolerances, fee rates and delay windows
will be added here as the matcher is built.

Note: the data generator keeps its own settings inside src/generate_data.py on purpose.
The matcher must never import from generate_data.py, so it cannot "peek" at how the
problems in the data were made.
"""

from pathlib import Path

# Folders and files, worked out from this file's location so code runs from anywhere.
ROOT = Path(__file__).resolve().parent.parent
RAW_DIR = ROOT / "data" / "raw"
SQL_DIR = ROOT / "sql"
DB_PATH = ROOT / "data" / "recon.duckdb"
