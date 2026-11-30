import pandas as pd
import streamlit as st

from growth import actions, config, ui

s = ui.snap()
ui.page_header("Tasks & Owners", "Who is doing what, by when — edits save instantly and feed the analytics and the AI analyst")
ui.show_flash()

d = ui.ds()
team = d["team"]
names = dict(zip(team["owner_id"], team["owner_name"]))
t = d["tasks"].copy()
today = pd.Timestamp(s.as_of)
t["overdue"] = (t["status"] != "done") & (t["due_date"] < today)

c = st.columns(4)
ui.kpi_card(c[0], "Open tasks", f"{int((t['status'] != 'done').sum())}", f"{len(t)} total")
ui.kpi_card(c[1], "Overdue", f"{int(t['overdue'].sum())}", f"vs as-of {s.as_of:%d %b}", "behind" if t["overdue"].any() else None)
ui.kpi_card(c[2], "Done", f"{int((t['status'] == 'done').sum())}", "")
ui.kpi_card(c[3], "Created by AI analyst", f"{int((t['source'] == 'ai_analyst').sum())}", "after user confirmation")

st.write("")
st.subheader("Task board")
f1, f2, f3 = st.columns(3)
fo = f1.multiselect("Owner", list(names), format_func=lambda x: names[x])
fs = f2.multiselect("Status", config.TASK_STATUSES, default=["todo", "in_progress", "blocked"])
only_over = f3.toggle("Overdue only")
v = t.copy()
if fo:
    v = v[v["owner_id"].isin(fo)]
if fs:
    v = v[v["status"].isin(fs)]
if only_over:
    v = v[v["overdue"]]
v = v.sort_values(["overdue", "due_date"], ascending=[False, True])
edit_cols = ["task_id", "title", "owner_id", "due_date", "status", "priority", "related_type", "related_id", "initiative_id", "source", "overdue"]
edited = st.data_editor(
    v[edit_cols], hide_index=True, width="stretch", key="task_editor",
    disabled=["task_id", "related_type", "related_id", "initiative_id", "source", "overdue"],
    column_config={
        "title": st.column_config.TextColumn("title", width="large"),
        "owner_id": st.column_config.SelectboxColumn("owner", options=list(names), help=", ".join(f"{k}={v}" for k, v in names.items())),
        "due_date": st.column_config.DateColumn("due", format="DD MMM YYYY"),
        "status": st.column_config.SelectboxColumn("status", options=config.TASK_STATUSES),
        "priority": st.column_config.SelectboxColumn("priority", options=config.TASK_PRIORITIES),
        "overdue": st.column_config.CheckboxColumn("overdue"),
    })
if st.button("💾 Save task changes", type="primary"):
    orig = v.set_index("task_id")
    n = 0
    try:
        for _, r in edited.iterrows():
            o = orig.loc[r["task_id"]]
            changes = {}
            for col in ("title", "owner_id", "status", "priority"):
                if r[col] != o[col] and not (pd.isna(r[col]) and pd.isna(o[col])):
                    changes[col] = r[col]
            nd = None if pd.isna(r["due_date"]) else pd.Timestamp(r["due_date"])
            od = None if pd.isna(o["due_date"]) else pd.Timestamp(o["due_date"])
            if nd != od and nd is not None:
                changes["due_date"] = nd.strftime("%Y-%m-%d")
            if changes:
                actions.update_task(ui.conn(), r["task_id"], **changes)
                n += 1
        ui.toast_ok(f"Saved {n} task(s).")
        st.rerun()
    except actions.ActionError as e:
        st.error(str(e))

with st.expander("➕ New task", expanded=False):
    with st.form("new_task"):
        title = st.text_input("Title")
        a, b, c3 = st.columns(3)
        owner = a.selectbox("Owner", list(names), format_func=lambda x: names[x])
        due = b.date_input("Due", value=(today + pd.Timedelta(days=3)).date())
        prio = c3.selectbox("Priority", config.TASK_PRIORITIES, index=1)
        desc = st.text_area("Description", height=70)
        x, y, z = st.columns(3)
        rtype = x.selectbox("Linked to", ["", "opportunity", "brand", "campaign", "initiative", "invoice"])
        rid = y.text_input("Linked id (e.g. O012, SC01, I3)")
        ini = z.selectbox("Initiative", [""] + list(d["initiatives"]["initiative_id"]))
        if st.form_submit_button("Create task", type="primary"):
            try:
                tid = actions.create_task(ui.conn(), title, owner, str(due), prio, desc, rtype or None, rid or None, ini or None)
                ui.toast_ok(f"Created {tid}")
                st.rerun()
            except actions.ActionError as e:
                st.error(str(e))

with st.expander("🗑️ Delete a task"):
    if len(t):
        dpick = st.selectbox("Task", list(t["task_id"]), format_func=lambda x: f"{x} · {t.set_index('task_id').loc[x, 'title']}")
        if st.button("Delete permanently"):
            actions.delete_task(ui.conn(), dpick)
            ui.toast_ok(f"Deleted {dpick}")
            st.rerun()

st.divider()
st.subheader("Owner workload")
ow = s.owner_table()
st.dataframe(ow, hide_index=True, width="stretch", column_config={
    "open_pipeline_inr": st.column_config.NumberColumn("open pipeline ₹", format="₹%d"),
    "confirmed_value_inr": st.column_config.NumberColumn("confirmed ₹", format="₹%d"),
    "share_of_brands": st.column_config.ProgressColumn("share of brands", min_value=0, max_value=1, format="percent"),
})
st.caption("Brand owner (who researches/contacts the brand) and deal owner (who runs the opportunity) are different roles in the source data. "
           "Roles and capacity hours are assumptions.")
