"""Review queue page: how much review work there is, and each payment with its possible orders."""

import streamlit as st

from charts import bar_chart
from formatting import LAKH_FORMAT, RUPEE_FORMAT, rupees, to_lakh
from queries import run_query

decisions = run_query("08_review_decisions.sql")
cases = run_query("10_review_candidates.sql")

total = decisions[decisions["breakdown"] == "total"].iloc[0]
by_tier = decisions[decisions["breakdown"] == "by tier"]
by_tier_and_channel = decisions[decisions["breakdown"] == "by tier and channel"]

# --- Headline cards ----------------------------------------------------------------------
with st.container(horizontal=True):
    st.metric(
        "Decisions waiting",
        f"{total['decisions']:,.0f}",
        help="Payments that share a possible order are decided together, so they count "
             "as one decision. Source: sql/08_review_decisions.sql",
        border=True,
    )
    st.metric(
        "Decisions per week",
        f"{total['decisions_per_week']:.1f}",
        help="Decisions divided by the number of weeks of sales. "
             "Source: sql/08_review_decisions.sql",
        border=True,
    )
    st.metric(
        "Payments in review",
        f"{total['payments']:,.0f}",
        help="Rows in review_queue: one per payment. Source: sql/08_review_decisions.sql",
        border=True,
    )
    st.metric(
        "Money in review",
        rupees(total["amount_rs"]),
        help="Payments already received but not yet tied to a sale. "
             "Source: sql/08_review_decisions.sql",
        border=True,
    )

# --- Decisions by tier -------------------------------------------------------------------
with st.container(border=True):
    st.subheader("Decisions by tier and channel")
    st.caption(
        "**1 quick confirm:** one payment, one possible order, a yes or no check. "
        "**2 pairing only:** equal payments and orders with the same amounts, so totals are "
        "right whichever way they are paired. **3 money question:** a possible duplicate, "
        "an unpaid order, or an amount that differs. Source: sql/08_review_decisions.sql"
    )
    largest_tier = by_tier.sort_values("decisions", ascending=False).iloc[0]["tier"]
    # One row per channel and one column per tier, so each tier is its own bar.
    # A channel with no decisions in a tier gets 0.
    decisions_by_channel = (
        by_tier_and_channel.pivot(index="channel", columns="tier", values="decisions")
        .fillna(0)
        .reset_index()
    )
    chart_col, table_col = st.columns([3, 2])
    with chart_col:
        bar_chart(
            decisions_by_channel,
            category="channel",
            series=list(by_tier["tier"]),
            axis_title="Decisions",
            value_format="%d",
            alt=f"Review decisions by channel and tier, the largest tier is {largest_tier}",
        )
    with table_col:
        st.dataframe(
            to_lakh(by_tier, ["amount_rs"]),
            hide_index=True,
            column_order=["tier", "decisions", "decisions_per_week", "payments", "amount_rs"],
            column_config={
                "tier": "Tier",
                "decisions": st.column_config.NumberColumn("Decisions", format="localized"),
                "decisions_per_week": st.column_config.NumberColumn("Per week", format="%.1f"),
                "payments": st.column_config.NumberColumn("Payments", format="localized"),
                "amount_rs": st.column_config.NumberColumn("Amount", format=LAKH_FORMAT),
            },
            alt="Decisions, decisions per week, payments and amount for each review tier",
        )

# --- Review cases ------------------------------------------------------------------------
with st.container(border=True):
    st.subheader("Review cases")
    st.caption(
        "Each row is one payment and one order it might belong to, so a payment with two "
        "possible orders shows as two rows. Source: sql/10_review_candidates.sql"
    )
    with st.container(horizontal=True, vertical_alignment="bottom"):
        channels = st.pills(
            "Channel",
            sorted(cases["channel"].unique()),
            selection_mode="multi",
            key="review_channel",
        )
        sub_reasons = st.pills(
            "Why it is in review",
            sorted(cases["sub_reason"].unique()),
            selection_mode="multi",
            format_func=lambda code: code.replace("_", " "),
            key="review_sub_reason",
        )
        search = st.text_input(
            "Payment or order ID",
            placeholder="e.g. ORD0000281",
            key="review_search",
        )

    # Filtering only hides rows; an empty filter shows everything.
    shown = cases
    if channels:
        shown = shown[shown["channel"].isin(channels)]
    if sub_reasons:
        shown = shown[shown["sub_reason"].isin(sub_reasons)]
    if search:
        text = search.strip()
        shown = shown[
            shown["settlement_id"].str.contains(text, case=False, regex=False)
            | shown["possible_order_id"].str.contains(text, case=False, regex=False)
        ]

    st.caption(
        f"Rows shown: {len(shown):,} of {len(cases):,}. "
        f"Payments shown: {shown['settlement_id'].nunique():,}."
    )
    st.dataframe(
        shown,
        hide_index=True,
        column_config={
            "settlement_id": st.column_config.TextColumn("Payment", pinned=True),
            "channel": "Channel",
            "reason": "Reason",
            "sub_reason": "Why",
            "payment_store_id": "Payment store",
            "settlement_ts": st.column_config.DatetimeColumn("Paid on", format="D MMM YYYY"),
            "settled_amount": st.column_config.NumberColumn("Paid", format=RUPEE_FORMAT),
            "possible_order_id": "Possible order",
            "order_store_id": "Order store",
            "order_ts": st.column_config.DatetimeColumn("Ordered at", format="D MMM YYYY, HH:mm"),
            "order_amount": st.column_config.NumberColumn("Order amount", format=RUPEE_FORMAT),
            "payment_method": "Method",
            "amount_gap_rs": st.column_config.NumberColumn(
                "Gap (₹, paid − order)", format="%.2f"),
            "candidate_count": st.column_config.NumberColumn("Possible orders"),
            "detail": "Detail",
        },
        alt="Payments waiting for review, each with an order it might belong to",
    )
