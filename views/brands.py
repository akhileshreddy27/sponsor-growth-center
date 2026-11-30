import pandas as pd
import plotly.express as px
import streamlit as st

from growth import actions, config, ui

s = ui.snap()
ui.page_header("Brands & Outreach", f"Target brands, contacts and every touch · as of {s.as_of:%d %b %Y}")
ui.show_flash()

b = s.brands.copy()
i = s.interactions
last_touch = i.groupby("brand_id")["occurred_at"].max()
touches = i[i["event_type"].isin(config.ROOT_EVENTS)].groupby("brand_id")["attempt_id"].nunique()
b["last_touch"] = pd.to_datetime(b["brand_id"].map(last_touch.to_dict()))
b["attempts"] = b["brand_id"].map(touches).fillna(0).astype(int)
opp_stage = s.opportunities.sort_values("stage_since").groupby("brand_id")["stage"].last()
b["deal_stage"] = b["brand_id"].map(opp_stage)

a, c = st.columns([1, 1])
with a:
    mix = b["qualification_status"].value_counts().reset_index()
    mix.columns = ["status", "brands"]
    fig = px.bar(mix, x="brands", y="status", orientation="h", color="status",
                 color_discrete_map={"qualified": "#1E9E6A", "engaged": "#2F5BEA", "dormant": "#8A93A6",
                                     "unqualified": "#D64545", "unreviewed": "#C9D6FB"})
    fig.update_layout(height=260, showlegend=False, margin=dict(l=10, r=10, t=30, b=10), title="Latest qualification status")
    st.plotly_chart(fig, width="stretch")
with c:
    ind = b.groupby("industry").agg(brands=("brand_id", "count"),
                                    qualified=("qualification_status", lambda x: (x == "qualified").sum())).reset_index()
    won = s.opportunities[s.opportunities["is_won"]].groupby("industry")["confirmed_value_inr"].sum()
    ind["confirmed_value"] = ind["industry"].map(won).fillna(0)
    fig = px.bar(ind, x="industry", y=["brands", "qualified"], barmode="group", title="Brands by industry",
                 color_discrete_sequence=["#C9D6FB", "#2F5BEA"])
    fig.update_layout(height=260, margin=dict(l=10, r=10, t=30, b=10), legend=dict(orientation="h", y=-0.35), xaxis_title="")
    st.plotly_chart(fig, width="stretch")

f1, f2, f3 = st.columns(3)
q = f1.text_input("Search brand")
qs = f2.multiselect("Qualification", sorted(b["qualification_status"].unique()))
inds = f3.multiselect("Industry", sorted(b["industry"].dropna().unique()))
v = b
if q:
    v = v[v["brand_name"].str.contains(q, case=False)]
if qs:
    v = v[v["qualification_status"].isin(qs)]
if inds:
    v = v[v["industry"].isin(inds)]
st.dataframe(v[["brand_id", "brand_name", "industry", "owner_name", "qualification_status", "attempts", "last_touch", "deal_stage", "origin"]]
             .sort_values("last_touch", ascending=False), hide_index=True, width="stretch",
             column_config={"last_touch": st.column_config.DatetimeColumn(format="DD MMM")})

st.divider()
st.subheader("Brand timeline")
lab = {f"{r.brand_name} ({r.brand_id})": r.brand_id for r in b.sort_values("brand_name").itertuples()}
pick = st.selectbox("Brand", list(lab))
bid = lab[pick]
tl = s.brand_timeline(bid)
x, y = st.columns([1.3, 1])
with x:
    st.markdown(f"**{tl['brand']['brand_name']}** · {tl['brand']['industry']} · owner {tl['brand']['owner']}")
    events = pd.DataFrame(tl["interactions"])
    if len(events):
        st.dataframe(events, hide_index=True, width="stretch")
    else:
        st.info("No interactions by this date.")
    st.markdown("**Qualification history**")
    st.dataframe(pd.DataFrame(tl["qualification_history"]), hide_index=True, width="stretch")
    if tl["opportunities"]:
        st.markdown("**Opportunities**")
        st.dataframe(pd.DataFrame(tl["opportunities"]), hide_index=True, width="stretch")
with y:
    st.markdown("**Log a touch**")
    contacts = ui.ds()["contacts"]
    bc = contacts[contacts["brand_id"] == bid]
    camps = ui.ds()["sponsor_campaigns"]
    with st.form("log_touch"):
        ev = st.selectbox("Event", config.INTERACTION_EVENTS)
        oc = st.selectbox("Outcome", sum(config.OUTCOMES_BY_EVENT.values(), []),
                          help="Must match the event, e.g. replied → positive/neutral/not_interested/wrong_contact")
        ct = st.selectbox("Contact", list(bc["contact_id"]) or ["(no contact)"],
                          format_func=lambda c: bc.set_index("contact_id").loc[c, "contact_name"] + f" ({c})" if c in set(bc["contact_id"]) else c)
        cp = st.selectbox("Campaign", list(camps["sponsor_campaign_id"]),
                          format_func=lambda c: camps.set_index("sponsor_campaign_id").loc[c, "campaign_name"])
        dt = st.date_input("Date", value=s.as_of)
        summ = st.text_input("Summary")
        if st.form_submit_button("Log touch", type="primary"):
            try:
                iid = actions.log_interaction(ui.conn(), bid, ct, cp, ev, oc, dt, summ)
                ui.toast_ok(f"Logged {iid}")
                st.rerun()
            except actions.ActionError as e:
                st.error(str(e))
    st.markdown("**Update qualification**")
    with st.form("qual"):
        stt = st.selectbox("Status", config.QUAL_STATUSES, index=config.QUAL_STATUSES.index("qualified"))
        reason = st.text_input("Reason", placeholder="Audience and partnership fit confirmed in call")
        dt2 = st.date_input("Effective date", value=s.as_of, key="qd")
        if st.form_submit_button("Save qualification"):
            try:
                hid = actions.set_qualification(ui.conn(), bid, stt, dt2, reason)
                ui.toast_ok(f"Saved {hid}")
                st.rerun()
            except actions.ActionError as e:
                st.error(str(e))

with st.expander("➕ Add a new target brand"):
    team = ui.ds()["team"]
    with st.form("add_brand"):
        n1, n2, n3 = st.columns(3)
        nm = n1.text_input("Brand name")
        indus = n2.selectbox("Industry", sorted(ui.ds()["brands"]["industry"].dropna().unique()))
        own = n3.selectbox("Owner", list(team["owner_id"]), format_func=lambda o: team.set_index("owner_id").loc[o, "owner_name"])
        m1, m2, m3 = st.columns(3)
        cn = m1.text_input("Contact name")
        jt = m2.text_input("Job title", value="Partnerships Manager")
        cd = m3.date_input("Added on", value=s.as_of)
        if st.form_submit_button("Add brand", type="primary"):
            try:
                nb = actions.add_brand(ui.conn(), nm, indus, own, cd, cn, jt)
                ui.toast_ok(f"Added {nb}")
                st.rerun()
            except actions.ActionError as e:
                st.error(str(e))
