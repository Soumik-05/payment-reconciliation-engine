"""Channels page: match rate, leakage and settlement delay for each payment channel."""

import streamlit as st

from charts import bar_chart
from formatting import LAKH_FORMAT, to_lakh
from queries import run_query

match_rate = run_query("04_match_rate_by_channel.sql")
leakage = run_query("05_leakage_by_channel.sql")
delay = run_query("06_settlement_delay.sql")

# --- Match rate --------------------------------------------------------------------------
with st.container(border=True):
    st.subheader("Payment match rate")
    st.caption(
        "Share of payment rows each channel sent that the engine linked to an order. This "
        "counts payments; the auto-match rate on the Overview page counts orders. Covers "
        "gateway, wallet and bank only: Swiggy, Zomato and cash are checked in weekly and "
        "daily batches instead. Source: sql/04_match_rate_by_channel.sql"
    )
    lowest = match_rate.iloc[0]["channel"]  # sql/04 sorts by match rate, lowest first
    chart_col, table_col = st.columns([3, 2])
    with chart_col:
        bar_chart(
            match_rate.rename(columns={"match_rate_pct": "Match rate"}),
            category="channel",
            series=["Match rate"],
            axis_title="Payments auto-matched (%)",
            value_format="%.1f%%",
            alt=f"Payment match rate by channel, lowest for {lowest}",
        )
    with table_col:
        st.dataframe(
            match_rate,
            hide_index=True,
            column_config={
                "channel": "Channel",
                "total_settlements": st.column_config.NumberColumn("Payments", format="localized"),
                "matched_settlements": st.column_config.NumberColumn("Matched", format="localized"),
                "match_rate_pct": st.column_config.NumberColumn("Match rate", format="%.1f%%"),
            },
            alt="Payments received, payments matched and match rate for each channel",
        )

# --- Leakage -----------------------------------------------------------------------------
with st.container(border=True):
    st.subheader("Leakage")
    st.caption(
        "Confirmed = money not received (missing orders, short payments, short cash "
        "deposits). At risk = a possible payment exists but is not proven. 'gateway/bank' "
        "are UPI orders that could have been paid either way. Amounts are in ₹ lakh. "
        "Source: sql/05_leakage_by_channel.sql"
    )
    # The table and the chart show the same rupee amounts, in ₹ lakh.
    leakage_lakh = to_lakh(leakage, ["confirmed_leakage_rs", "at_risk_rs"])
    top_channel = leakage.iloc[0]["channel"]  # sql/05 sorts by confirmed leakage, largest first
    chart_col, table_col = st.columns([3, 2])
    with chart_col:
        bar_chart(
            leakage_lakh.rename(
                columns={"confirmed_leakage_rs": "Confirmed", "at_risk_rs": "At risk"}
            ),
            category="channel",
            series=["Confirmed", "At risk"],
            axis_title="₹ lakh",
            value_format=LAKH_FORMAT,
            alt=f"Leakage by channel in rupees, largest for {top_channel}",
        )
    with table_col:
        st.dataframe(
            leakage_lakh,
            hide_index=True,
            column_config={
                "channel": "Channel",
                "confirmed_leakage_rs": st.column_config.NumberColumn(
                    "Confirmed", format=LAKH_FORMAT),
                "at_risk_rs": st.column_config.NumberColumn("At risk", format=LAKH_FORMAT),
                "leakage_cases": st.column_config.NumberColumn("Cases", format="localized"),
            },
            alt="Confirmed leakage, money at risk and number of cases for each channel",
        )

# --- Settlement delay --------------------------------------------------------------------
with st.container(border=True):
    st.subheader("Settlement delay")
    st.caption(
        "Days from the sale to the payment, for matched payments only. Swiggy and Zomato pay "
        "once a week, so their orders wait longer by design. The 'slower than 2 days' column "
        "uses the same 2-day line for every channel. Source: sql/06_settlement_delay.sql"
    )
    slowest = delay.iloc[0]["channel"]  # sql/06 sorts by average delay, slowest first
    chart_col, table_col = st.columns([3, 2])
    with chart_col:
        bar_chart(
            delay.rename(columns={"avg_delay_days": "Average days"}),
            category="channel",
            series=["Average days"],
            axis_title="Average days to be paid",
            value_format="%.2f days",
            alt=f"Average settlement delay by channel, slowest for {slowest}",
        )
    with table_col:
        st.dataframe(
            delay,
            hide_index=True,
            column_config={
                "channel": "Channel",
                "matched_payments": st.column_config.NumberColumn("Payments", format="localized"),
                "avg_delay_days": st.column_config.NumberColumn("Average days", format="%.2f"),
                "max_delay_days": st.column_config.NumberColumn("Longest (days)"),
                "pct_slower_than_2_days": st.column_config.NumberColumn(
                    "Slower than 2 days", format="%.1f%%"),
            },
            alt="Payments, average and longest delay, and share slower than 2 days, by channel",
        )
