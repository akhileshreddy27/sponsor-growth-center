import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from growth import actions, ui

s = ui.snap()
ui.page_header("Command Center",
               f"Sponsorship growth as of end of {s.as_of:%d %b %Y} (IST) · goal: maximise sponsorship cash collected before the fest")
ui.show_flash()

k = s.kpis()
cash = s.cash_summary()
fc = s.forecast()

c = st.columns(6)
q = k["qualified_brands"]
ui.kpi_card(c[0], "Qualified brands", f"{q['actual']}", f"goal {q['goal']:.0f} · {k['target_version'] or 'no target yet'}" if q["goal"] else "no source target yet",
            q["pace_status"], "SOURCE")
p = k["confirmed_partnerships"]
ui.kpi_card(c[1], "Confirmed partners", f"{p['actual']}",
            f"goal {p['goal']:.0f} · projected {fc['projected_confirmed_at_event']:.1f} at fest" if p["goal"] else "", p["pace_status"], "SOURCE")
cc = k["cash_collected_inr_sim"]
ui.kpi_card(c[2], "Cash collected", ui.inr(cc["actual"]),
            f"goal {ui.inr(cc['goal'])} · projected {ui.inr(cc.get('projected_before_event'))} pre-fest", cc["pace_status"], "SIM")
ui.kpi_card(c[3], "Confirmed value", ui.inr(k["confirmed_value_inr"]),
            f"cash {ui.inr(cash['confirmed_cash_value_inr'])} · in-kind {ui.inr(cash['confirmed_in_kind_value_inr'])}", None, "SOURCE")
ui.kpi_card(c[4], "Open pipeline", ui.inr(k["open_pipeline_inr"]),
            f"{k['open_opportunities']} open deals · {k['stale_open_opportunities']} stalled", None, "SOURCE")
ui.kpi_card(c[5], "Weighted pipeline", ui.inr(fc["weighted_pipeline_inr"]),
            f"{fc['days_to_event']} days to fest · model", None, "ASSUMP")

st.write("")
left, right = st.columns([1.15, 1])
with left:
    st.subheader("Brand funnel (distinct brands)")
    f = pd.DataFrame(s.brand_funnel())
    fig = go.Figure(go.Funnel(
        y=f["stage"], x=f["brands"], textinfo="value+percent initial",
        marker={"color": ["#C9D6FB", "#B3C5FA", "#9BB3F7", "#839FF3", "#6C8CF0", "#5579EC", "#3F66E8", "#2F5BEA", "#1E9E6A"]},
        connector={"line": {"color": "#E3E8F2"}}))
    fig.update_layout(height=420, margin=dict(l=10, r=10, t=10, b=10), font=dict(size=13))
    st.plotly_chart(fig, width="stretch")
    worst = f.iloc[2:].dropna(subset=["conv_from_prev"]).sort_values("conv_from_prev").head(1)
    if len(worst):
        w = worst.iloc[0]
        st.caption(f"Biggest drop-off: **{w['stage']}** converts {ui.pct(w['conv_from_prev'])} from the previous stage. "
                   "The Campaigns page shows which channels cause it.")

with right:
    st.subheader("What needs attention")
    alerts = s.insights()
    if not alerts:
        st.info("No alerts for this date.")
    for i, a in enumerate(alerts[:7]):
        st.markdown(f"<div class='alert {a['severity']}'><b>{a['title']}</b><br><span class='small'>{a['evidence']}</span>"
                    f"<br><span class='small'>→ {a['action']}</span></div>", unsafe_allow_html=True)
        if a.get("task"):
            t = a["task"]
            if st.button("➕ Create task from this", key=f"alert_task_{i}"):
                try:
                    due = (pd.Timestamp(s.as_of) + pd.Timedelta(days=3)).date()
                    tid = actions.create_task(ui.conn(), t["title"], owner_id=t.get("owner_id"), due_date=str(due),
                                              priority=t.get("priority", "medium"), description=a["evidence"],
                                              related_type=t.get("related_type"), related_id=t.get("related_id"),
                                              source="alert")
                    ui.toast_ok(f"Created {tid}: {t['title']}")
                    st.rerun()
                except actions.ActionError as e:
                    st.error(str(e))

st.subheader("Weekly momentum")
w = s.weekly_trend()
fig = go.Figure()
fig.add_bar(x=w["week_starting"], y=w["positive_replies"], name="Positive replies", marker_color="#9BB3F7")
fig.add_bar(x=w["week_starting"], y=w["meetings_held"], name="Meetings held", marker_color="#5579EC")
fig.add_bar(x=w["week_starting"], y=w["deals_confirmed"], name="Deals confirmed", marker_color="#1E9E6A")
fig.add_scatter(x=w["week_starting"], y=w["cash_collected_inr_sim"].cumsum() / 1e5, name="Cumulative cash (₹L, sim)",
                yaxis="y2", mode="lines+markers", line=dict(color="#E39B1B", width=3))
fig.update_layout(barmode="group", height=340, margin=dict(l=10, r=10, t=10, b=10),
                  yaxis=dict(title="count"), yaxis2=dict(title="₹ lakh", overlaying="y", side="right", showgrid=False),
                  legend=dict(orientation="h", y=1.12))
st.plotly_chart(fig, width="stretch")

st.subheader("Channel verdicts")
ct = s.campaign_table()
view = ct[["campaign", "channel", "brands_touched", "qualified_brands", "confirmed_deals", "confirmed_value_inr",
           "win_rate", "open_pipeline_inr", "verdict", "verdict_reason"]].copy()
st.dataframe(view, hide_index=True, width="stretch", column_config={
    "confirmed_value_inr": st.column_config.NumberColumn("confirmed ₹", format="₹%d"),
    "open_pipeline_inr": st.column_config.NumberColumn("open pipeline ₹", format="₹%d"),
    "win_rate": st.column_config.ProgressColumn("win rate", min_value=0, max_value=1, format="percent"),
    "verdict_reason": st.column_config.TextColumn("why", width="large"),
})
st.caption("Win rate = confirmed deals ÷ distinct brands the campaign touched. Campaign association is observational, not causal. "
           "Cash figures are simulated (the source has no payment records).")
