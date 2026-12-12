"""Review queue page: how much review work there is, and each payment with its possible orders."""

import duckdb
import pandas as pd
import streamlit as st

from charts import bar_chart
from formatting import LAKH_FORMAT, RUPEE_FORMAT, rupees, to_lakh
from queries import run_query

decisions = run_query("08_review_decisions.sql")
cases = run_query("10_review_candidates.sql")

# AI explanations: one per decision. The table exists after src/llm/explainer.py has run, or
# after src/build_database.py has loaded the saved copy (data/ai/ai_explanations.csv).
try:
    explanations = run_query("13_ai_explanations.sql")
except duckdb.CatalogException:
    explanations = pd.DataFrame(
        columns=["decision_id", "ai_explanation", "suggested_action", "action_check",
                 "explanation_source"])
cases = cases.merge(explanations, on="decision_id", how="left")
# Rows written by the model first. The key turns each value into True/False ("not model"),
# and False sorts first; "stable" keeps the SQL file's order inside each group.
cases = cases.sort_values(
    "explanation_source", key=lambda source: source != "model", kind="stable", ignore_index=True)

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
        "possible orders shows as two rows. Payments that share a possible order form one "
        "decision. Source: sql/10_review_candidates.sql"
    )
    st.caption(
        "**AI explanation** and **Suggested action** are advice for the reviewer, one per "
        "decision; nothing is matched automatically. The model is asked only about a "
        "stratified evaluation sample of decisions, and writes from the evidence only. Every "
        "other decision, and any sample answer the guardrail rejects, shows a template built "
        "from the evidence and the rule's action, marked **Written by: template**. The "
        "suggested action is always the rule's: when the model suggested a different one, its "
        "text is still shown but the row is marked **model disagreed**. "
        "Source: sql/13_ai_explanations.sql"
    )
    if explanations.empty:
        st.info("No AI explanations yet. Run `python -m src.llm.explainer` to add them.")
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
        sources = st.pills(
            "Written by",
            ["model", "template"],
            selection_mode="multi",
            key="review_source",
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
    if sources:
        shown = shown[shown["explanation_source"].isin(sources)]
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
        column_order=[
            "settlement_id", "suggested_action", "action_check", "ai_explanation",
            "explanation_source",
            "decision_id", "channel", "reason", "sub_reason", "payment_store_id",
            "settlement_ts", "settled_amount", "possible_order_id", "order_store_id",
            "order_ts", "order_amount", "payment_method", "amount_gap_rs",
            "candidate_count", "detail",
        ],
        column_config={
            "settlement_id": st.column_config.TextColumn("Payment", pinned=True),
            "suggested_action": st.column_config.TextColumn(
                "Suggested action",
                help="The action the review reason implies (the rule). Advice only: the "
                     "reviewer decides."),
            # A fixed width: sized to fit the contents, it would fit the first rows shown,
            # whose flag is almost always empty, and cut "model disagreed" short.
            "action_check": st.column_config.TextColumn(
                "Model check", width=130,
                help="model disagreed: the model suggested a different action from the rule's. "
                     "The rule's action is shown; read the AI explanation with care."),
            "ai_explanation": st.column_config.TextColumn(
                "AI explanation", width="large",
                help="Checked by the guardrail: every number and ID is in the evidence."),
            "explanation_source": st.column_config.TextColumn(
                "Written by",
                help="model: the model's text (evaluation sample, passed the guardrail). "
                     "template: built from the evidence by code, not by the model."),
            "decision_id": "Decision",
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
