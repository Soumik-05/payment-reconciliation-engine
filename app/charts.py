"""
charts.py - the one bar chart every page uses, so all charts look and behave the same.

Drawn with st.echarts_chart (part of Streamlit). Each category gets its own labelled row,
so a label always sits next to its own bars, and the chart does not zoom or pan when you
scroll over it. Colours come from .streamlit/config.toml.
"""

import pandas as pd
import streamlit as st


def bar_chart(data: pd.DataFrame, category: str, series: list[str], axis_title: str,
              value_format: str, alt: str) -> None:
    """Horizontal bars: one row per category, one bar per series, series side by side.

    data          one row per category, one column per series (column name = legend name)
    category      the column with the row labels, e.g. "channel"
    series        the columns to draw as bars
    axis_title    the name under the value axis, e.g. "₹ lakh"
    value_format  how a value is written on its bar and in the tooltip, e.g. "₹%.2f lakh"
    alt           a short takeaway for screen readers
    """
    bars = []
    for name in series:
        bars.append({
            "type": "bar",
            "name": name,
            "encode": {"x": name, "y": category},
            # The value is written at the end of each bar, so a zero still shows "0".
            "label": {"show": True, "position": "right", "formatter": value_format},
        })

    has_legend = len(series) > 1   # one series needs no legend: the axis title names it
    option = {
        "dataset": {"source": data[[category, *series]]},
        "tooltip": {"trigger": "axis", "valueFormatter": value_format},
        # right: room for the value written after the longest bar.
        # top: room for the legend, if there is one.
        "grid": {"top": 36 if has_legend else 12, "right": 90},
        # min 0: a bar's length must show its whole value, so the axis always starts at 0.
        "xAxis": {"type": "value", "min": 0, "name": axis_title, "nameLocation": "middle",
                  "nameGap": 28},
        # inverse puts the first row of the data at the top, in the same order as the table.
        "yAxis": {"type": "category", "inverse": True, "axisLabel": {"interval": 0}},
        "series": bars,
    }
    if has_legend:
        option["legend"] = {"top": 0}

    # Every category row needs room for all its bars side by side.
    height = max(220, 100 + 24 * len(data) * len(series))
    st.echarts_chart(option, height=height, alt=alt)
