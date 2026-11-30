import json

import streamlit as st

from growth import actions, config, ui
from growth.ai import agent, prompts
from growth.ai.tools import ToolContext, ToolError, execute_pending

ui.page_header("AI Growth Analyst",
               "Ask about performance, diagnose problems, get data-backed recommendations, and turn them into tasks (you confirm every change).")
ui.show_flash()

settings = config.ai_settings()
ss = st.session_state
ss.setdefault("chat", [])          # what the user sees
ss.setdefault("chat_hist", [])     # plain-text memory sent to the model
ss.setdefault("pending", [])       # proposed actions awaiting confirmation
ss.setdefault("notes", [])         # confirmations to tell the model next turn

d = ui.ds()
top = st.columns([3, 1])
with top[0]:
    if settings["provider"] == "none":
        st.error("No AI key configured. Add `GEMINI_API_KEY=...` to `.env` (local) or Streamlit **Secrets** (cloud). "
                 "Free key: https://aistudio.google.com/apikey")
    else:
        st.caption(f"Model provider: **{settings['provider']}** · answers use live app data as of **{ui.as_of():%d %b %Y}** "
                   f"(data version {d.version}) · every number comes from a tool call you can inspect.")
with top[1]:
    if st.button("🧹 New conversation", width="stretch"):
        for k in ("chat", "chat_hist", "pending", "notes"):
            ss[k] = []
        st.rerun()

SUGGESTED = [
    "How are we doing against our targets, and what is the projected outcome at the fest?",
    "Which campaigns should we scale and which should we stop? Show the evidence.",
    "Where is the biggest bottleneck in the funnel right now?",
    "Which open deals are stalled, and who owns them?",
    "How much confirmed cash is still uncollected, and which invoices are overdue?",
    "Why did we lose deals to competitors?",
]
if not ss["chat"]:
    st.markdown("**Try a question** — or the demo workflow: *targets → bottleneck → stalled deals → create a follow-up task*.")
    cols = st.columns(3)
    for i, q in enumerate(SUGGESTED):
        if cols[i % 3].button(q, key=f"sugg_{i}", width="stretch"):
            ss["_queued"] = q
            st.rerun()

# ------------------------------------------------------------------ history
for i, m in enumerate(ss["chat"]):
    with st.chat_message(m["role"], avatar="🧑‍💼" if m["role"] == "user" else "🤖"):
        st.markdown(m["content"])
        if m.get("trace"):
            with st.expander(f"Data used · {len(m['trace'])} tool call(s)" + (f" · {m.get('model')}" if m.get("model") else "")):
                for t in m["trace"]:
                    st.markdown(f"`{t['tool']}` {'✅' if t['ok'] else '⚠️'} — args: `{json.dumps(t['args'], default=str)}`")
                    st.code(t["preview"], language="json")
        if m.get("error"):
            st.error(m["error"])

# ----------------------------------------------------------- pending actions
live = [p for p in ss["pending"] if p["status"] == "pending"]
if live:
    st.markdown("#### Proposed actions — need your confirmation")
for p in live:
    with st.container(border=True):
        st.markdown(f"**{p['summary']}**  \n<span class='small'>Why: {p['rationale']}</span>", unsafe_allow_html=True)
        a, b, _ = st.columns([1, 1, 4])
        if a.button("✅ Confirm", key=f"ok_{p['action_id']}", type="primary"):
            try:
                res = execute_pending(ui.conn(), p)
                p["status"] = "confirmed"
                ss["notes"].append(f"User CONFIRMED action {p['action_id']} ({p['summary']}): {res}.")
                ui.toast_ok(f"{res} — analytics updated.")
            except (actions.ActionError, ToolError) as e:
                p["status"] = "failed"
                ss["notes"].append(f"Action {p['action_id']} FAILED: {e}.")
                st.error(str(e))
            st.rerun()
        if b.button("✖ Dismiss", key=f"no_{p['action_id']}"):
            p["status"] = "dismissed"
            ss["notes"].append(f"User DISMISSED action {p['action_id']} ({p['summary']}).")
            st.rerun()

# -------------------------------------------------------------------- input
user_q = st.chat_input("Ask the analyst… e.g. 'What if we close the 3 biggest negotiating deals — do we hit the cash goal?'")
user_q = user_q or ss.pop("_queued", None)
if user_q:
    if settings["provider"] == "none":
        st.warning("Configure an AI key first (see above).")
        st.stop()
    ss["chat"].append({"role": "user", "content": user_q})
    with st.chat_message("user", avatar="🧑‍💼"):
        st.markdown(user_q)
    model_q = user_q
    if ss["notes"]:
        model_q = "(Since your last answer: " + " ".join(ss["notes"]) + ")\n\n" + user_q
        ss["notes"] = []
    ctx = ToolContext(ui.conn(), ui.as_of())
    ctx_msg = prompts.context_message(str(ui.as_of()), d.version, f"{d.event_start:%Y-%m-%d %H:%M}", str(d.history_end))
    with st.chat_message("assistant", avatar="🤖"):
        with st.spinner("Analysing live data…"):
            reply = agent.ask(model_q, ss["chat_hist"][-16:], ctx, ctx_msg, settings)
        if reply.error:
            st.error(f"AI provider error: {reply.error}")
        else:
            st.markdown(reply.text)
    ss["chat"].append({"role": "assistant", "content": reply.text or "_(no answer)_", "trace": reply.tool_trace,
                       "model": reply.model, "error": reply.error})
    if not reply.error:
        ss["chat_hist"] += agent.history_entry(model_q, reply)
    for p in ctx.pending:
        ss["pending"].append(p)
    st.rerun()

with st.sidebar:
    st.divider()
    st.markdown("**How the analyst stays honest**")
    st.caption("• Numbers only from tool calls on live data (inspect under *Data used*).  \n"
               "• Labels SOURCE / SIMULATED / ASSUMPTION.  \n"
               "• Says when the data can't answer.  \n"
               "• Changes are proposals until you click Confirm.")
