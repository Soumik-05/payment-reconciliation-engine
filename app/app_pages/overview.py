"""Overview page: headline numbers and leakage by channel."""

import streamlit as st

from charts import bar_chart
from formatting import LAKH_FORMAT, rupees, to_lakh
from queries import run_query

kpis = run_query("09_overview_kpis.sql").iloc[0]
leakage = run_query("05_leakage_by_channel.sql")
decisions = run_query("08_review_decisions.sql")
review_total = decisions[decisions["breakdown"] == "total"].iloc[0]

st.caption(
    f"POS sales from {kpis['first_day']:%d %b %Y} to {kpis['last_day']:%d %b %Y}. "
    "All data is synthetic."
)

# Headline cards. Leakage and money at risk are the totals of sql/05, so the cards always
# agree with the chart below.
with st.container(horizontal=True):
    st.metric(
        "Total sales",
        rupees(kpis["total_sales_rs"]),
        help=f"{kpis['total_orders']:,.0f} POS orders. Source: sql/09_overview_kpis.sql",
        border=True,
    )
    st.metric(
        "Auto-match rate",
        f"{kpis['auto_match_rate_pct']:.1f}%",
        help=(
            f"{kpis['auto_matched_orders']:,.0f} of {kpis['total_orders']:,.0f} POS orders have "
            "a sale link that the engine made on its own, with no person involved. It counts "
            "orders, not links, so refund, duplicate and chargeback links are left out. It "
            "divides by every POS order, including orders that were never paid, orders "
            "waiting in review, and Swiggy or Zomato orders in a payout that did not agree "
            "with POS. This is why it is lower than the recall in evaluate.py, which counts "
            "links and divides only by the links that really exist. "
            "Source: sql/09_overview_kpis.sql"
        ),
        border=True,
    )
    st.metric(
        "Confirmed leakage",
        rupees(leakage["confirmed_leakage_rs"].sum()),
        help="Money not received: orders with no possible payment, short payments and "
             "short cash deposits. Total of sql/05_leakage_by_channel.sql",
        border=True,
    )
    st.metric(
        "Money at risk",
        rupees(leakage["at_risk_rs"].sum()),
        help="Orders with a possible payment that could not be proven. Most may turn out "
             "to be paid once reviewed. Total of sql/05_leakage_by_channel.sql",
        border=True,
    )
    st.metric(
        "Review decisions per week",
        f"{review_total['decisions_per_week']:.1f}",
        help="Separate decisions a reviewer must make each week (payments that share a "
             "possible order count once). Source: sql/08_review_decisions.sql",
        border=True,
    )

with st.container(border=True):
    st.subheader("Leakage by channel")
    st.caption(
        "Confirmed = money not received. At risk = a possible payment exists but is not "
        "proven. 'gateway/bank' are UPI orders that could have been paid either way. "
        "bank shows ₹0 because its only exceptions are duplicate payments, which are not a "
        "loss. Amounts are order values, before fees and platform commission."
    )
    # The table and the chart show the same numbers, in ₹ lakh like the cards above.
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
            alt=f"Leakage by channel, largest for {top_channel}",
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
