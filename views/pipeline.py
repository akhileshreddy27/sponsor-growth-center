import pandas as pd
import plotly.express as px
import streamlit as st

from growth import actions, config, ui

s = ui.snap()
ui.page_header("Deal Pipeline", f"Every partnership opportunity and its latest stage as of {s.as_of:%d %b %Y}")
ui.show_flash()

o = s.opportunities.copy()
fc = s.forecast()
pw = {d["opportunity_id"]: d["p_win_before_event"] for d in fc["open_deals"]}
o["p_win_before_fest"] = o["opportunity_id"].map(pw)

c = st.columns(4)
ui.kpi_card(c[0], "Open deals", f"{int(o['is_open'].sum())}", ui.inr(o.loc[o["is_open"], "proposed_value_inr"].sum()) + " proposed", None, "SOURCE")
ui.kpi_card(c[1], "Stalled ≥ %d days" % config.STALE_DEAL_DAYS, f"{int(o['is_stale'].sum())}",
            ui.inr(o.loc[o["is_stale"], "proposed_value_inr"].sum()) + " at risk", None, "SOURCE")
ui.kpi_card(c[2], "Confirmed", f"{int(o['is_won'].sum())}", ui.inr(o.loc[o["is_won"], "confirmed_value_inr"].sum()), None, "SOURCE")
ui.kpi_card(c[3], "Expected extra wins", f"{fc['expected_additional_confirmations']:.1f}",
            f"weighted {ui.inr(fc['weighted_pipeline_inr'])} · model", None, "ASSUMP")

st.write("")
stage_order = config.OPP_STAGES
agg = o.groupby("stage").agg(deals=("opportunity_id", "count"), value=("proposed_value_inr", "sum")).reindex(stage_order).fillna(0).reset_index()
fig = px.bar(agg, x="stage", y="value", text="deals", color="stage",
             color_discrete_sequence=["#C9D6FB", "#9BB3F7", "#6C8CF0", "#2F5BEA", "#1E9E6A", "#D64545", "#8A93A6"])
fig.update_traces(texttemplate="%{text} deals", textposition="outside")
fig.update_layout(height=300, showlegend=False, margin=dict(l=10, r=10, t=20, b=10), yaxis_title="proposed value ₹", xaxis_title="")
st.plotly_chart(fig, width="stretch")

f1, f2, f3, f4 = st.columns(4)
stages = f1.multiselect("Stage", stage_order, default=config.OPEN_STAGES)
camps = f2.multiselect("Campaign", sorted(o["campaign_name"].dropna().unique()))
owners = f3.multiselect("Deal owner", sorted(o["owner_name"].dropna().unique()))
stale_only = f4.toggle("Stalled only", value=False)
v = o[o["stage"].isin(stages)] if stages else o
if camps:
    v = v[v["campaign_name"].isin(camps)]
if owners:
    v = v[v["owner_name"].isin(owners)]
if stale_only:
    v = v[v["is_stale"]]
st.dataframe(v[["opportunity_id", "brand_name", "campaign_name", "industry", "support_type", "stage", "proposed_value_inr",
                "confirmed_value_inr", "owner_name", "stage_since", "days_in_stage", "is_stale", "p_win_before_fest"]]
             .sort_values(["is_stale", "proposed_value_inr"], ascending=[False, False]),
             hide_index=True, width="stretch", column_config={
                 "proposed_value_inr": st.column_config.NumberColumn("proposed ₹", format="₹%d"),
                 "confirmed_value_inr": st.column_config.NumberColumn("confirmed ₹", format="₹%d"),
                 "stage_since": st.column_config.DatetimeColumn("in stage since", format="DD MMM"),
                 "p_win_before_fest": st.column_config.ProgressColumn("P(win) pre-fest", min_value=0, max_value=1, format="percent"),
             })
st.caption(f"Stalled = no stage change for ≥ {config.STALE_DEAL_DAYS} days. Evidence: in the source data no confirmed deal ever sat "
           "more than 5 days in one stage. P(win) is a model estimate (see Strategy & Experiments → Forecast method).")

team = ui.ds()["team"]
with st.expander("➕ Create a new opportunity for a qualified brand"):
    nq = s.qualified_without_opportunity()
    if nq.empty:
        st.info("Every qualified brand already has an opportunity.")
    else:
        with st.form("new_opp"):
            bl = {f"{x.brand_name} ({x.brand_id})": x.brand_id for x in nq.itertuples()}
            bpick = st.selectbox("Qualified brand without a deal", list(bl))
            camps_df = ui.ds()["sponsor_campaigns"]
            cpick = st.selectbox("Originating campaign", list(camps_df["sponsor_campaign_id"]),
                                 format_func=lambda x: camps_df.set_index("sponsor_campaign_id").loc[x, "campaign_name"])
            val = st.number_input("Proposed value ₹", min_value=0, step=5000, value=90000)
            stype = st.radio("Support type", ["cash", "in_kind"], horizontal=True)
            owner = st.selectbox("Deal owner", list(team["owner_id"]), index=3,
                                 format_func=lambda x: team.set_index("owner_id").loc[x, "owner_name"])
            if st.form_submit_button("Create opportunity", type="primary"):
                try:
                    nid = actions.create_opportunity(ui.conn(), bl[bpick], cpick, float(val), stype, owner, s.as_of)
                    ui.toast_ok(f"Created {nid}")
                    st.rerun()
                except actions.ActionError as e:
                    st.error(str(e))

st.divider()
st.subheader("Update a deal")
st.caption("Saves a new full-state version effective at the end of the chosen date — history is never overwritten, "
           "so earlier snapshots stay correct. Confirming a cash deal auto-raises 50% advance + 50% pre-fest invoices.")
labels = {f"{r.opportunity_id} · {r.brand_name} · {r.stage} · ₹{r.proposed_value_inr:,.0f}": r.opportunity_id for r in o.itertuples()}
if not labels:
    st.info("No opportunities exist yet on this date. Create one below from a qualified brand, or pick a later date.")
    st.stop()
pick = st.selectbox("Opportunity", list(labels))
oid = labels[pick]
r = o[o["opportunity_id"] == oid].iloc[0]
team = ui.ds()["team"]
with st.form("deal_form"):
    a, b, c2, d = st.columns(4)
    new_stage = a.selectbox("Stage", stage_order, index=stage_order.index(r["stage"]))
    new_val = b.number_input("Proposed value ₹", min_value=0, step=5000, value=int(r["proposed_value_inr"]))
    owner_opts = list(team["owner_id"])
    new_owner = c2.selectbox("Deal owner", owner_opts, format_func=lambda x: team.set_index("owner_id").loc[x, "owner_name"],
                             index=owner_opts.index(r["owner_id"]) if r["owner_id"] in owner_opts else 0)
    eff = d.date_input("Effective date", value=s.as_of)
    note = st.text_input("Note (why)", placeholder="e.g. Verbal yes from brand head; PO expected Friday")
    if st.form_submit_button("Save new version", type="primary"):
        try:
            hid = actions.update_opportunity(ui.conn(), oid, eff, stage=new_stage, proposed_value_inr=float(new_val),
                                             owner_id=new_owner, note=note)
            later = ui.ds()["opportunity_history"]
            later = later[(later["opportunity_id"] == oid) & (later["effective_at"] > pd.Timestamp(eff) + pd.Timedelta(hours=23, minutes=59))]
            msg = f"Saved {hid} for {r['brand_name']}."
            if len(later):
                msg += f" Note: {len(later)} later version(s) exist and override this from {later['effective_at'].min():%d %b}."
            ui.toast_ok(msg)
            st.rerun()
        except actions.ActionError as e:
            st.error(str(e))

with st.expander("Stage history for this deal"):
    h = s.ds["opportunity_history"]
    h = h[h["opportunity_id"] == oid].sort_values(["effective_at", "recorded_at"])
    st.dataframe(h[["history_id", "effective_at", "stage", "proposed_value_inr", "confirmed_value_inr", "owner_name", "origin", "note"]],
                 hide_index=True, width="stretch")

