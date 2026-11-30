import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from growth import actions, config, ui
from growth.analytics import initiative_scorecard
from strategy import target_model as tm

s = ui.snap()
ui.page_header("Strategy & Experiments",
               "The 5 ranked bets, their live KPI vs scale/stop thresholds, and the target model behind the plan")
ui.show_flash()

sc = initiative_scorecard(s)
st.subheader("Bet scorecard (live)")
st.caption(f"KPIs measured on the loaded data as of {s.as_of:%d %b %Y}; the 2025 history acts as the pilot/proxy for each bet. "
           "Signal: ≥ scale threshold → Scale · ≤ stop threshold → Stop/change · in between → Continue & iterate · "
           f"< {config.VERDICT_RULES['min_touched_for_verdict']} brands → Too early.")
for _, r in sc.iterrows():
    with st.container(border=True):
        a, b, c, d = st.columns([2.4, 1.1, 1.1, 1.4])
        a.markdown(f"**#{r['rank']} · {r['name']}** ({r['initiative_id']})  \n<span class='small'>{r['primary_kpi']}</span>",
                   unsafe_allow_html=True)
        val = "–" if r["kpi_value"] is None or pd.isna(r["kpi_value"]) else f"{r['kpi_value']:.0%}"
        b.metric("KPI now", val, help=r["basis"])
        c.markdown(f"<span class='small'>scale ≥ {r['scale_threshold']:.0%}<br>stop ≤ {r['stop_threshold']:.0%}</span>", unsafe_allow_html=True)
        d.markdown(ui.badge(r["signal"], ui.VERDICT_COLORS.get(r["signal"], "#888")) +
                   f"<br><span class='small'>plan status: <b>{r['status']}</b></span>", unsafe_allow_html=True)
        st.caption(f"{r['basis']} · {r['threshold_note']}")

with st.expander("Record a decision on a bet (scale / continue / change / stop)"):
    ini = ui.ds()["initiatives"].sort_values("rank")
    with st.form("decision"):
        pick = st.selectbox("Initiative", list(ini["initiative_id"]),
                            format_func=lambda x: f"{x} · {ini.set_index('initiative_id').loc[x, 'name']}")
        row = ini.set_index("initiative_id").loc[pick]
        stt = st.selectbox("Decision", ["scale", "continue", "change", "stop", "not_started"],
                           index=["scale", "continue", "change", "stop", "not_started"].index(row["status"]))
        note = st.text_input("Why (evidence)", value=row["decision_note"] or "")
        x, y = st.columns(2)
        budget = x.number_input("Budget ₹", min_value=0, step=1000, value=int(row["budget_inr"] or 0))
        spent = y.number_input("Spent ₹", min_value=0, step=1000, value=int(row["spent_inr"] or 0))
        if st.form_submit_button("Save decision", type="primary"):
            actions.update_initiative(ui.conn(), pick, status=stt, decision_note=note, budget_inr=float(budget), spent_inr=float(spent))
            ui.toast_ok(f"Saved decision for {pick}")
            st.rerun()

st.divider()
st.subheader("How high can we aim? — target model for the next edition (Bengaluru)")
st.caption("Inputs: 2025 channel conversion from the source data (computed live) + explicit assumptions in `strategy/target_model.py`. "
           "Pre-fest cash = confirmed value × cash share × pre-fest collection rate.")
try:
    ev = tm.evidence_2025()
    base, stretch = tm.run("base"), tm.run("stretch")
    c = st.columns(4)
    ui.kpi_card(c[0], "2025 actual (replay)", ui.inr(ev["pre_fest_cash_sim"]), f"pre-fest cash · {ev['confirmed_deals']} deals · {ui.inr(ev['confirmed_cash'])} confirmed cash", None, "SIM")
    ui.kpi_card(c[1], "Base case", ui.inr(base["collected_pre_fest"]), f"{base['deals']:.0f} deals · {ui.inr(base['confirmed_value'])} confirmed", None, "ASSUMP")
    ui.kpi_card(c[2], "Stretch", ui.inr(stretch["collected_pre_fest"]), f"{stretch['deals']:.0f} deals · {ui.inr(stretch['confirmed_value'])} confirmed", None, "ASSUMP")
    ui.kpi_card(c[3], "Team hours needed", f"{base['hours']:.0f} / {stretch['hours']:.0f}",
                f"capacity {base['capacity_hours']} h → {base['people_needed']} / {stretch['people_needed']} people", None, "ASSUMP")
    rows = []
    cb = {r["bet"]: r for r in tm.contributions(base, ev)}
    cs = {r["bet"]: r for r in tm.contributions(stretch, ev)}
    for r_b, r_s in zip(base["rows"], stretch["rows"]):
        rows.append({"bet": r_b["bet"], "name": r_b["name"], "brands (base/stretch)": f"{r_b['reach']} / {r_s['reach']}",
                     "win rate": f"{r_b['win']:.0%} / {r_s['win']:.0%}", "avg deal": f"{ui.inr(r_b['acv'])} / {ui.inr(r_s['acv'])}",
                     "deals": f"{r_b['deals']:.1f} / {r_s['deals']:.1f}",
                     "pre-fest cash": f"{ui.inr(cb[r_b['bet']]['expected_inr'])} / {ui.inr(cs[r_b['bet']]['expected_inr'])}",
                     "hours (base)": round(r_b["hours"])})
    rows.append({"bet": "I1", "name": "Cash-collection discipline (lift 65.5% → 80% / 90%)", "brands (base/stretch)": "all deals",
                 "win rate": "–", "avg deal": "–", "deals": "–",
                 "pre-fest cash": f"{ui.inr(cb['I1']['expected_inr'])} / {ui.inr(cs['I1']['expected_inr'])}", "hours (base)": 40})
    st.dataframe(pd.DataFrame(rows).sort_values("bet"), hide_index=True, width="stretch")

    pr = tm.priority_table(base, ev)
    fig = go.Figure(go.Bar(x=[p["score"] for p in pr], y=[f"{p['bet']} {p['name'][:38]}" for p in pr], orientation="h",
                           marker_color=["#1E9E6A", "#2F5BEA", "#5579EC", "#839FF3", "#C9D6FB"],
                           text=[f"{ui.inr(p['expected_inr'])} · {p['hours']:.0f}h · conf {p['confidence']}" for p in pr],
                           textposition="auto"))
    fig.update_layout(height=280, margin=dict(l=10, r=10, t=30, b=10), yaxis=dict(autorange="reversed"),
                      title="Prioritisation score = expected pre-fest ₹ per team-hour × confidence")
    st.plotly_chart(fig, width="stretch")
except Exception as e:  # noqa: BLE001 - model page should never break the app
    st.error(f"Target model unavailable: {e}")

with st.expander("Forecast method & decision thresholds"):
    st.markdown(s.forecast()["method"])
    st.json({"stale_deal_days": config.STALE_DEAL_DAYS, "stalled_win_factor": config.STALLED_WIN_FACTOR,
             "stage_prior_win": config.STAGE_PRIOR_WIN, "verdict_rules": config.VERDICT_RULES,
             "follow_up_gap_days": config.FOLLOW_UP_GAP_DAYS})
    st.markdown("**Backtest:** projecting from 15 Mar 2025 gives 24.4 confirmed partnerships at the fest vs 24 actual "
                "(pipeline-only model — it does not count deals not yet created, so earlier dates under-project).")

st.subheader("What we deliberately do NOT do")
st.markdown("""
| Rejected / deprioritised | Evidence | Instead |
|---|---|---|
| Mass cold email | 91 brands, 224 attempts → **0** confirmed (95% upper bound 3.3%) | Capped 30-brand ABM pilot inside I5 |
| Past-conversation revival | 20 brands → 7 qualified → **0** confirmed | Fold revived brands into I2 intros |
| LinkedIn cold DMs at scale | 37 brands → 10 qualified → **0** confirmed, 3 lost | Use LinkedIn only to find intro paths |
| In-kind deals as a goal | ₹2.4L of 2025 value was in-kind → not cash | Accept only if it replaces a budgeted cost |
| Post-event payment terms | Cash lands after the deadline | Advance + D-7 balance by default (I1) |
""")
