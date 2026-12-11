"""formatting.py - Indian-style labels for rupee amounts on the dashboard (no calculations)."""

import pandas as pd

ONE_LAKH = 1e5
ONE_CRORE = 1e7

# Table and chart format for amounts already converted with to_lakh(): 7.44 -> "₹7.44 lakh".
LAKH_FORMAT = "₹%.2f lakh"
# Table format for single payments, all far below one lakh, where Indian and international
# digit grouping are the same: 5828.8 -> "₹5,828.80".
RUPEE_FORMAT = "₹%,.2f"


def rupees(amount: float) -> str:
    """Short form for a card: ₹8.52 crore, ₹17.14 lakh, or ₹44,878 below one lakh."""
    if abs(amount) >= ONE_CRORE:
        return f"₹{amount / ONE_CRORE:.2f} crore"
    if abs(amount) >= ONE_LAKH:
        return f"₹{amount / ONE_LAKH:.2f} lakh"
    return f"₹{amount:,.0f}"   # below one lakh, Indian and international grouping are the same


def to_lakh(data: pd.DataFrame, columns: list[str]) -> pd.DataFrame:
    """A copy of data with the given rupee columns in lakh (744138.97 -> 7.44).

    The numbers stay numbers, so tables still sort correctly; LAKH_FORMAT adds "₹" and "lakh".
    """
    converted = data.copy()
    converted[columns] = converted[columns] / ONE_LAKH
    return converted
