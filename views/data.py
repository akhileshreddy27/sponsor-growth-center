import io
import json
import tempfile
from pathlib import Path

import pandas as pd
import streamlit as st

from growth import config, db, ui

ui.page_header("Data & Audit", "Where every number comes from, what was cleaned, what changed, and how to reset or load new data")
ui.show_flash()
conn = ui.conn()
d = ui.ds()

st.subheader("Data quality report (last load)")
rep = db.get_meta(conn, "quality_report", [])
st.dataframe(pd.DataFrame(rep), hide_index=True, width="stretch")
st.caption(f"Source file: `{db.get_meta(conn, 'source_file')}` · loaded {db.get_meta(conn, 'seeded_at')} · data version {d.version}. "
           "Exact repeated rows with the same stable ID are import retries and are counted once.")

st.subheader("Evidence vs assumption")
st.markdown(f"""
| Layer | Tables | Origin |
|---|---|---|
| {ui.origin_tag('SOURCE')} Provided dataset | brands, contacts, campaigns, interactions, qualification & opportunity history, activations, targets | CampusFest 2025 workbook (fictional) |
| {ui.origin_tag('SIM')} Simulated | invoices, payments, seed tasks | Generated reproducibly; the source has **no** payment records |
| {ui.origin_tag('ASSUMP')} Assumptions | campaign budget/spend/hours, team roles & capacity, cash goal, forecast parameters | Planning inputs, editable in the app |
| {ui.origin_tag('PLAN')} Strategy | initiatives (5 bets) | From the strategy deck |
| App edits | any row with origin = `app_edit` | Changes made in this app (versioned + audited) |
""", unsafe_allow_html=True)

st.subheader("Audit log (most recent first)")
log = pd.read_sql("SELECT * FROM audit_log ORDER BY id DESC LIMIT 300", conn)
st.dataframe(log, hide_index=True, width="stretch", height=300)

st.subheader("Browse tables")
tables = ["brands", "contacts", "sponsor_campaigns", "interactions", "qualification_history", "opportunities",
          "opportunity_history", "activations", "src_targets", "src_event", "campaign_plans", "plan_targets", "team",
          "initiatives", "tasks", "invoices", "payments"]
t = st.selectbox("Table", tables)
df = pd.read_sql(f'SELECT * FROM "{t}"', conn)
st.caption(f"{len(df)} rows")
st.dataframe(df, hide_index=True, width="stretch", height=320)

st.subheader("Plan targets " + ui.origin_tag("ASSUMP"), help="Source targets (qualified brands, confirmed partnerships) are read-only; the cash goal is ours.")
pt = d["plan_targets"]
with st.form("targets"):
    vals = {}
    for _, r in pt.iterrows():
        vals[r["key"]] = st.number_input(f"{r['label']} ({r['unit']})", value=float(r["value"]), help=r["note"],
                                         step=0.05 if r["unit"] == "ratio" else 50000.0)
    if st.form_submit_button("Save targets"):
        from growth import actions
        for k, v in vals.items():
            if float(pt.set_index("key").loc[k, "value"]) != v:
                actions.update_plan_target(conn, k, v)
        ui.toast_ok("Targets saved")
        st.rerun()

st.divider()
st.subheader("Export / import / reset")
c1, c2, c3 = st.columns(3)
with c1:
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as xw:
        for tname in tables + ["audit_log"]:
            pd.read_sql(f'SELECT * FROM "{tname}"', conn).to_excel(xw, sheet_name=tname[:31], index=False)
    st.download_button("⬇️ Export current data (.xlsx)", buf.getvalue(), file_name="growth_center_export.xlsx",
                       width="stretch")
    with open(config.SOURCE_XLSX, "rb") as fh:
        st.download_button("⬇️ Original source workbook", fh.read(), file_name=config.SOURCE_XLSX.name, width="stretch")
with c2:
    up = st.file_uploader("Load a sponsor workbook (same sheets as the original)", type=["xlsx"])
    keep = st.checkbox("Keep my tasks, initiatives and targets", value=True)
    if up is not None and st.button("Load workbook", type="primary", width="stretch"):
        with tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False) as tmp:
            tmp.write(up.getvalue())
            path = Path(tmp.name)
        try:
            rep = db.seed(conn, path, keep_app_data=keep)
            db.set_meta(conn, "source_file", up.name)
            conn.commit()
            ui.toast_ok(f"Loaded {up.name}: " + ", ".join(f"{r['table']} {r['rows_kept']}" for r in rep))
            st.rerun()
        except ValueError as e:
            st.error(f"Could not load workbook: {e}")
        finally:
            path.unlink(missing_ok=True)
with c3:
    st.markdown("**Reset to the original dataset**")
    st.caption("Rebuilds everything from the provided workbook and discards all app edits, tasks and decisions.")
    sure = st.checkbox("I understand this discards changes")
    if st.button("♻️ Reset demo data", disabled=not sure, width="stretch"):
        db.seed(conn)
        for k in ("chat", "chat_hist", "pending", "notes"):
            st.session_state.pop(k, None)
        ui.toast_ok("Reset to the original dataset.")
        st.rerun()

with st.expander("Metric definitions & counting rules"):
    from growth.ai.tools import get_data_dictionary, ToolContext
    dd = get_data_dictionary(ToolContext(conn, ui.as_of()))
    st.json({k: dd[k] for k in ("counting_rules", "metric_definitions", "simulated_or_assumed", "not_available_in_data")})
