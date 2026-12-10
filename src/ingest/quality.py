"""
quality.py - data-quality checks on the ingested tables.

Pure functions only: DataFrames in, results out. build_report() turns the results into
the text the entry-point script prints.
"""

import pandas as pd

# Two settlement rows with the same values in all of these are probably the same money
# settled twice (only the channel's row id differs).
SAME_CONTENT_COLUMNS = ["channel", "txn_type", "store_id", "txn_ts", "period_start",
                        "gross_amount", "reference", "narration"]


def rows_in_vs_out(rows_read, loaded_counts):
    """Compare rows read from each file with rows that reached the database."""
    loaded = dict(zip(loaded_counts["source_file"], loaded_counts["rows_loaded"]))
    result = pd.DataFrame({"file": list(rows_read), "rows_in": list(rows_read.values())})
    result["rows_out"] = [loaded.get(file_name, 0) for file_name in result["file"]]
    result["status"] = ["OK" if rows_in == rows_out else "MISMATCH"
                        for rows_in, rows_out in zip(result["rows_in"], result["rows_out"])]
    return result


def null_counts_by_channel(settlements):
    """Number of NULLs in each settlements column, one column per channel."""
    return settlements.isna().groupby(settlements["channel"]).sum().T


def repeated_settlement_ids(settlements):
    """Rows whose (channel, settlement_id) already appeared earlier."""
    return int(settlements.duplicated(["channel", "settlement_id"]).sum())


def same_content_repeats(settlements):
    """Rows identical to an earlier row except for the settlement_id."""
    return settlements[settlements.duplicated(SAME_CONTENT_COLUMNS)]


def parse_problem_table(problems):
    """All parse problems as a table: file, column, problem, count."""
    return pd.DataFrame(problems)


def indent(text):
    return "  " + text.replace("\n", "\n  ")


def build_report(rows_read, loaded_counts, sales, settlements, problems):
    """Run every check and return the printable report."""
    lines = ["\n1. Rows in vs out per file"]
    for row in rows_in_vs_out(rows_read, loaded_counts).itertuples(index=False):
        lines.append(f"  {row.file:<26} in {row.rows_in:>8,}   out {row.rows_out:>8,}   {row.status}")

    lines.append("\n2. Null counts")
    lines.append("  settlements, by channel (blanks by design are listed in docs/data_dictionary.md):")
    lines.append(indent(null_counts_by_channel(settlements).to_string()))
    lines.append("  sales:")
    lines.append(indent(sales.isna().sum().to_string()))

    lines.append("\n3. Duplicates")
    lines.append(f"  sales: repeated order_id                    {sales['order_id'].duplicated().sum():>6,}")
    lines.append(f"  settlements: repeated settlement_id         {repeated_settlement_ids(settlements):>6,}")
    repeats = same_content_repeats(settlements)
    lines.append(f"  settlements: same content, different id     {len(repeats):>6,}")
    for channel, count in repeats["channel"].value_counts().items():
        lines.append(f"      {channel:<10} {count:>6,}")

    lines.append("\n4. Unparseable dates (value present in file but did not parse)")
    table = parse_problem_table(problems)
    dates = table[table["problem"] == "unparseable date"]
    for row in dates.itertuples(index=False):
        lines.append(f"  {row.file:<26} {row.column:<18} {row.count:>6,}")
    numbers = table[table["problem"] == "unparseable number"]
    lines.append(f"  (unparseable numbers across all files: {numbers['count'].sum():,})")
    return "\n".join(lines)
