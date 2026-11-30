import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

from growth import actions, ui

s = ui.snap()
ui.page_header("Campaigns", f"Which acquisition channels earn their team time · as of {s.as_of:%d %b %Y}")
ui.show_flash()

ct = s.campaign_table()

st.subheader("Scorecard")
cols = ["campaign", "channel", "owner", "status", "attempts", "brands_touched", "brands_positive", "meetings_held",
        "qualified_brands", "opportunities", "confirmed_deals", "lost_or_withdrawn", "confirmed_value_inr",
        "cash_collected_inr_sim", "open_pipeline_inr", "stale_open_opps", "positive_rate", "qualified_rate", "win_rate",
        "spent_inr_assumed", "weekly_hours_assumed", "confirmed_value_per_rupee", "verdict"]
st.dataframe(ct[cols], hide_index=True, width="stretch", column_config={
    "confirmed_value_inr": st.column_config.NumberColumn("confirmed ₹", format="₹%d"),
    "cash_collected_inr_sim": st.column_config.NumberColumn("cash ₹ (sim)", format="₹%d"),
    "open_pipeline_inr": st.column_config.NumberColumn("open ₹", format="₹%d"),
    "spent_inr_assumed": st.column_config.NumberColumn("spent ₹ (assump)", format="₹%d"),
    "weekly_hours_assumed": st.column_config.NumberColumn("hrs/wk (assump)"),
    "positive_rate": st.column_config.NumberColumn("positive %", format="percent"),
    "qualified_rate": st.column_config.NumberColumn("qualified %", format="percent"),
    "win_rate": st.column_config.NumberColumn("win %", format="percent"),
    "confirmed_value_per_rupee": st.column_config.NumberColumn("₹ value / ₹ spent"),
})

a, b = st.columns(2)
with a:
    st.markdown("**Effort vs outcome** — bubble size = brands touched")
    fig = px.scatter(ct, x="attempts", y="confirmed_value_inr", size="brands_touched", color="verdict",
                     text="campaign", color_discrete_map=ui.VERDICT_COLORS, size_max=45)
    fig.update_traces(textposition="top center")
    fig.update_layout(height=380, margin=dict(l=10, r=10, t=10, b=10), yaxis_title="confirmed value ₹",
                      xaxis_title="outreach attempts", legend=dict(orientation="h", y=-0.2))
    st.plotly_chart(fig, width="stretch")
with b:
    st.markdown("**Brand conversion by channel**")
    long = ct.melt(id_vars="campaign", value_vars=["brands_touched", "brands_positive", "qualified_brands", "confirmed_deals"],
                   var_name="stage", value_name="brands")
    fig = px.bar(long, x="campaign", y="brands", color="stage", barmode="group",
                 color_discrete_sequence=["#C9D6FB", "#839FF3", "#2F5BEA", "#1E9E6A"])
    fig.update_layout(height=380, margin=dict(l=10, r=10, t=10, b=10), legend=dict(orientation="h", y=-0.3), xaxis_title="")
    st.plotly_chart(fig, width="stretch")

st.divider()
st.subheader("Drill into a campaign")
names = dict(zip(ct["campaign"], ct["sponsor_campaign_id"]))
pick = st.selectbox("Campaign", list(names))
cid = names[pick]
row = ct[ct["sponsor_campaign_id"] == cid].iloc[0]
camp = ui.ds()["sponsor_campaigns"].set_index("sponsor_campaign_id").loc[cid]
plan = ui.ds()["campaign_plans"].set_index("sponsor_campaign_id").loc[cid]

c1, c2 = st.columns([1.1, 1])
with c1:
    st.markdown(f"{ui.badge(row['verdict'], ui.VERDICT_COLORS.get(row['verdict'], '#888'))} &nbsp; {row['verdict_reason']}",
                unsafe_allow_html=True)
    st.markdown(f"**Objective:** {camp['objective']}  \n**Audience:** {camp['audience']}  \n"
                f"**Owner:** {camp['owner_name']} · **Channel:** {camp['channel']} · planned {camp['planned_start_at']:%d %b} – {camp['planned_end_at']:%d %b}")
    f = pd.DataFrame(s.brand_funnel(campaign_id=cid))
    fig = go.Figure(go.Funnel(y=f["stage"], x=f["brands"], textinfo="value+percent initial", marker={"color": "#5579EC"}))
    fig.update_layout(height=360, margin=dict(l=10, r=10, t=10, b=10))
    st.plotly_chart(fig, width="stretch")
with c2:
    st.markdown("**Plan & budget** " + ui.origin_tag("ASSUMP"), unsafe_allow_html=True)
    with st.form(f"plan_{cid}"):
        status = st.selectbox("Status", ["active", "scaling", "paused", "stopped"],
                              index=["active", "scaling", "paused", "stopped"].index(plan["status"]))
        budget = st.number_input("Budget ₹", min_value=0, step=1000, value=int(plan["budget_inr"] or 0))
        spent = st.number_input("Spent ₹", min_value=0, step=1000, value=int(plan["spent_inr"] or 0))
        hours = st.number_input("Team hours / week", min_value=0.0, step=1.0, value=float(plan["weekly_hours"] or 0))
        notes = st.text_input("Notes", value=plan["notes"] or "")
        if st.form_submit_button("Save plan", type="primary"):
            try:
                actions.update_campaign_plan(ui.conn(), cid, status=status, budget_inr=float(budget),
                                             spent_inr=float(spent), weekly_hours=float(hours), notes=notes)
                ui.toast_ok(f"Saved plan for {pick}")
                st.rerun()
            except actions.ActionError as e:
                st.error(str(e))
    st.metric("Budget used", ui.pct((plan["spent_inr"] or 0) / plan["budget_inr"]) if plan["budget_inr"] else "–")
    cpd = row["cost_per_confirmed_deal_inr"]
    st.metric("Cost per confirmed deal (assumed spend)", ui.inr(cpd) if cpd else "no deals yet")

st.markdown("**Open deals from this campaign**")
o = s.opportunities
o = o[(o["sponsor_campaign_id"] == cid) & o["is_open"]]
st.dataframe(o[["opportunity_id", "brand_name", "stage", "proposed_value_inr", "owner_name", "days_in_stage", "is_stale"]],
             hide_index=True, width="stretch",
             column_config={"proposed_value_inr": st.column_config.NumberColumn("value ₹", format="₹%d")})
