"""Tests: counting rules, as-of correctness, edits flowing into analytics,
AI tool grounding and the confirm-before-write workflow.

Expected values were cross-checked with an independent pandas script over the
raw workbook (dedupe by stable ID, latest version per entity).
Run: python -m pytest -q
"""
from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from growth import actions, db, service
from growth.ai import agent
from growth.ai.tools import TOOLS, ToolContext, execute_pending, run_tool


@pytest.fixture()
def conn(tmp_path):
    c = db.connect(tmp_path / "test.db")
    db.seed(c)
    yield c
    c.close()


def snap(conn, d="2025-04-20"):
    return service.snapshot(conn, d)


# ------------------------------------------------------------ data quality
def test_duplicates_removed(conn):
    rep = {r["table"]: r for r in db.get_meta(conn, "quality_report")}
    assert rep["interactions"]["exact_duplicates_removed"] == 3
    assert rep["qualification_history"]["exact_duplicates_removed"] == 1
    assert rep["opportunity_history"]["exact_duplicates_removed"] == 2
    assert rep["interactions"]["rows_kept"] == 950


# --------------------------------------------------------- headline numbers
def test_final_snapshot_headlines(conn):
    k = snap(conn).kpis()
    assert k["qualified_brands"]["actual"] == 60
    assert k["confirmed_partnerships"]["actual"] == 24
    assert k["confirmed_value_inr"] == 2_240_000
    assert k["confirmed_in_kind_value_inr"] == 240_000
    assert k["open_pipeline_inr"] == 1_440_000
    assert k["target_version"] == "Sponsor revised plan"
    assert k["confirmed_partnerships"]["goal"] == 28


def test_target_version_switches_on_15_march(conn):
    assert snap(conn, "2025-03-14").targets["target_version"] == "Sponsor launch plan"
    assert snap(conn, "2025-03-15").targets["target_version"] == "Sponsor revised plan"


def test_no_future_leakage_withdrawn_partner(conn):
    """Cobalt Learning was confirmed, then withdrawn on 20 Mar: it must count as
    confirmed on 19 Mar and not after."""
    o19 = snap(conn, "2025-03-19").opportunities
    o20 = snap(conn, "2025-03-20").opportunities
    cob19 = o19[o19["brand_name"] == "Cobalt Learning"].iloc[0]
    cob20 = o20[o20["brand_name"] == "Cobalt Learning"].iloc[0]
    assert cob19["stage"] == "partner_confirmed"
    assert cob20["stage"] == "withdrawn"


def test_campaign_table_channel_truths(conn):
    ct = snap(conn).campaign_table().set_index("sponsor_campaign_id")
    assert ct.loc["SC01", "brands_touched"] == 91 and ct.loc["SC01", "confirmed_deals"] == 0
    assert ct.loc["SC02", "confirmed_deals"] == 8 and ct.loc["SC02", "confirmed_value_inr"] == 785_000
    assert ct.loc["SC05", "confirmed_deals"] == 9
    assert ct.loc["SC04", "confirmed_deals"] == 7
    assert ct.loc["SC02", "verdict"] == "Scale"
    assert ct.loc["SC01", "verdict"] == "Stop / shrink"


def test_funnel_is_monotonic_where_expected(conn):
    f = {r["stage"]: r["brands"] for r in snap(conn).brand_funnel()}
    assert f["Target brands (in research)"] == 180
    assert f["Confirmed partner"] == 24
    assert f["Qualified"] >= f["Confirmed partner"]


def test_cash_layer_is_consistent(conn):
    c = snap(conn).cash_summary()
    assert c["confirmed_cash_value_inr"] == 2_000_000
    assert c["invoiced_inr"] == 2_000_000          # void invoices excluded
    assert c["collected_before_event_inr"] <= c["collected_inr"] <= c["invoiced_inr"]
    assert "SIMULATED" in c["data_origin"]


# ------------------------------------------------------ edits -> analytics
def test_stage_edit_updates_analytics_and_respects_dates(conn):
    before = snap(conn).kpis()["confirmed_partnerships"]["actual"]
    o = snap(conn).opportunities
    oid = o[(o["stage"] == "negotiating")].iloc[0]["opportunity_id"]
    actions.update_opportunity(conn, oid, "2025-04-20", stage="partner_confirmed", note="test")
    after = snap(conn).kpis()["confirmed_partnerships"]["actual"]
    assert after == before + 1
    # an earlier snapshot must not see the change
    assert snap(conn, "2025-04-19").kpis()["confirmed_partnerships"]["actual"] == before
    # cash deal confirmation auto-raises two invoices
    inv = pd.read_sql("SELECT * FROM invoices WHERE opportunity_id=?", conn, params=(oid,))
    assert len(inv) == 2


def test_task_crud_and_audit(conn):
    tid = actions.create_task(conn, "Call Cedar Pantry", owner_id="T01", due_date="2025-04-22", priority="high")
    actions.update_task(conn, tid, status="done")
    row = conn.execute("SELECT status, completed_at FROM tasks WHERE task_id=?", (tid,)).fetchone()
    assert row["status"] == "done" and row["completed_at"]
    n = conn.execute("SELECT COUNT(*) FROM audit_log WHERE entity_id=?", (tid,)).fetchone()[0]
    assert n == 2
    with pytest.raises(actions.ActionError):
        actions.create_task(conn, "x", owner_id="NOPE")


def test_payment_moves_cash(conn):
    s = snap(conn)
    open_inv = s.invoices[s.invoices["status"].isin(["open", "overdue", "partially_paid"])].iloc[0]
    before = s.cash_summary()["collected_inr"]
    actions.record_payment(conn, open_inv["invoice_id"], open_inv["outstanding_inr"], "2025-04-20")
    assert snap(conn).cash_summary()["collected_inr"] == before + open_inv["outstanding_inr"]


# ------------------------------------------------------------- AI tools
def test_every_tool_runs(conn):
    ctx = ToolContext(conn, date(2025, 4, 20))
    samples = {"find_brand": {"query": "cedar"}, "get_brand_detail": {"brand_id": "A001"},
               "query_data": {"sql": "SELECT stage, COUNT(*) n FROM opportunities GROUP BY stage"},
               "calculate": {"expression": "785000/8"},
               "propose_task": {"title": "Follow up", "rationale": "test", "owner_id": "T01"},
               "propose_task_update": {"task_id": "TSK001", "rationale": "t", "status": "done"},
               "propose_opportunity_update": {"opportunity_id": "O028", "rationale": "t", "stage": "lost"},
               "propose_campaign_status": {"sponsor_campaign_id": "SC01", "status": "paused", "rationale": "t"}}
    for t in TOOLS:
        out = run_tool(ctx, t["name"], samples.get(t["name"], {}))
        assert "error" not in out, (t["name"], out)
    assert run_tool(ctx, "calculate", {"expression": "785000/8"})["result"] == 98125


def test_sql_tool_is_read_only_and_as_of(conn):
    ctx = ToolContext(conn, date(2025, 4, 20))
    assert "error" in run_tool(ctx, "query_data", {"sql": "DELETE FROM tasks"})
    assert "error" in run_tool(ctx, "query_data", {"sql": "SELECT 1; DROP TABLE tasks"})
    early = run_tool(ctx, "query_data", {"sql": "SELECT COUNT(*) n FROM interactions", "as_of": "2025-02-01"})
    late = run_tool(ctx, "query_data", {"sql": "SELECT COUNT(*) n FROM interactions"})
    assert early["rows"][0]["n"] < late["rows"][0]["n"] == 950


def test_ai_proposals_need_confirmation(conn):
    ctx = ToolContext(conn, date(2025, 4, 20))
    n_before = conn.execute("SELECT COUNT(*) FROM tasks").fetchone()[0]
    out = run_tool(ctx, "propose_task", {"title": "Chase Cedar Pantry", "rationale": "stalled 33 days", "owner_id": "T01"})
    assert out["status"] == "awaiting_user_confirmation"
    assert conn.execute("SELECT COUNT(*) FROM tasks").fetchone()[0] == n_before      # nothing written yet
    execute_pending(conn, ctx.pending[0])                                              # user clicks Confirm
    assert conn.execute("SELECT COUNT(*) FROM tasks").fetchone()[0] == n_before + 1


def test_changed_data_changes_ai_answer(conn):
    ctx = ToolContext(conn, date(2025, 4, 20))
    v1 = run_tool(ctx, "get_kpi_overview", {})["kpis"]["confirmed_partnerships"]["actual"]
    actions.update_opportunity(conn, "O028", "2025-04-20", stage="partner_confirmed")
    v2 = run_tool(ctx, "get_kpi_overview", {})["kpis"]["confirmed_partnerships"]["actual"]
    assert v2 == v1 + 1


def test_agent_loop_with_fake_model(conn, monkeypatch):
    """Drive the OpenAI-compatible loop with a scripted model: tool call -> answer."""
    calls = iter([
        {"choices": [{"message": {"role": "assistant", "content": None, "tool_calls": [
            {"id": "c1", "type": "function", "function": {"name": "compare_campaigns", "arguments": "{}"}}]}}]},
        {"choices": [{"message": {"role": "assistant", "content": "Scale Warm Partner Introductions (8/8)."}}]},
    ])
    monkeypatch.setattr(agent, "_chat_openai", lambda *a, **k: next(calls))
    ctx = ToolContext(conn, date(2025, 4, 20))
    settings = {"provider": "openai_compat", "compat_base_url": "http://x", "compat_key": "k", "compat_model": "m"}
    r = agent.ask("Which campaign to scale?", [], ctx, "[ctx]", settings)
    assert r.error is None and "8/8" in r.text
    assert [t["tool"] for t in r.tool_trace] == ["compare_campaigns"]


# ------------------------------------------------------------- UI smoke
@pytest.mark.parametrize("as_of", [date(2025, 1, 15), date(2025, 4, 20)])
def test_every_page_renders(tmp_path, monkeypatch, as_of):
    """Run every Streamlit page headless on the first and last day of records."""
    from streamlit.testing.v1 import AppTest
    monkeypatch.setenv("GROWTH_DB_PATH", str(tmp_path / "ui.db"))
    from growth import config
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "ui.db")
    for page in ["overview", "campaigns", "pipeline", "cash", "analyst", "tasks", "brands", "strategy_page", "data"]:
        at = AppTest.from_file(str(Path(__file__).resolve().parent.parent / "views" / f"{page}.py"), default_timeout=90)
        at.session_state["as_of"] = as_of
        at.run()
        assert not at.exception, (page, at.exception[0].message if at.exception else "")
