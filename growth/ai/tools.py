"""Tools the AI analyst can call. Every tool reads the *current* database
through the same analytics engine the dashboard uses, so answers change when
the data changes. Write tools never write directly: they create a pending
action that the user must confirm in the UI.
"""
from __future__ import annotations

import ast
import json
import math
import operator
import re
import sqlite3
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Callable

import numpy as np
import pandas as pd

from .. import actions, config, service
from ..analytics import initiative_scorecard

MAX_ROWS = 60


# ----------------------------------------------------------------- context
@dataclass
class ToolContext:
    conn: sqlite3.Connection
    as_of: date
    pending: list[dict] = field(default_factory=list)
    trace: list[dict] = field(default_factory=list)

    def snap(self, as_of: str | None = None):
        d = self.as_of
        if as_of:
            try:
                d = pd.to_datetime(as_of).date()
            except (ValueError, TypeError) as e:
                raise ToolError(f"Invalid as_of date '{as_of}'. Use YYYY-MM-DD.") from e
        return service.snapshot(self.conn, d)


class ToolError(Exception):
    pass


# ------------------------------------------------------------- serializing
def _clean(v: Any) -> Any:
    if isinstance(v, dict):
        return {str(k): _clean(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_clean(x) for x in v]
    if isinstance(v, pd.DataFrame):
        return _clean(v.to_dict("records"))
    if isinstance(v, (pd.Timestamp, datetime)):
        return None if pd.isna(v) else v.strftime("%Y-%m-%d %H:%M")
    if isinstance(v, date):
        return v.isoformat()
    if isinstance(v, (np.integer,)):
        return int(v)
    if isinstance(v, (np.floating, float)):
        if v is None or (isinstance(v, float) and math.isnan(v)) or (isinstance(v, np.floating) and np.isnan(v)):
            return None
        f = float(v)
        return int(f) if f.is_integer() and abs(f) < 1e15 else round(f, 4)
    if isinstance(v, np.bool_):
        return bool(v)
    if v is pd.NaT:
        return None
    try:
        if pd.isna(v):
            return None
    except (TypeError, ValueError):
        pass
    return v


def _rows(df: pd.DataFrame, limit: int = MAX_ROWS) -> dict:
    total = int(len(df))
    return {"row_count": total, "rows": _clean(df.head(limit)),
            "truncated": total > limit}


# ----------------------------------------------------------------- tools
def get_kpi_overview(ctx: ToolContext, as_of: str | None = None) -> dict:
    s = ctx.snap(as_of)
    k = s.kpis()
    c = s.cash_summary()
    return {"as_of": str(s.as_of), "kpis": k, "cash_simulated": c,
            "data_window": {"history_start": str(s.ds.history_start), "history_end": str(s.ds.history_end),
                            "event_starts_at": str(s.ds.event_start)}}


def get_funnel(ctx: ToolContext, as_of: str | None = None, campaign_id: str | None = None,
               industry: str | None = None, owner_id: str | None = None) -> dict:
    s = ctx.snap(as_of)
    return {"as_of": str(s.as_of), "filters": {"campaign_id": campaign_id, "industry": industry, "owner_id": owner_id},
            "brand_funnel_distinct_brands": s.brand_funnel(campaign_id, industry, owner_id),
            "deal_stage_counts_all_opportunities": s.deal_funnel(),
            "note": "Brand funnel counts distinct brands; campaign filter = brands with interactions/opportunities in that campaign (association, not causal attribution)."}


def compare_campaigns(ctx: ToolContext, as_of: str | None = None) -> dict:
    s = ctx.snap(as_of)
    df = s.campaign_table()
    return {"as_of": str(s.as_of), "campaigns": _clean(df),
            "verdict_rules": config.VERDICT_RULES,
            "notes": ["budget_inr_assumed / spent_inr_assumed / weekly_hours_assumed are planning ASSUMPTIONS, not source data.",
                      "cash_collected_inr_sim is SIMULATED.",
                      "Rates use distinct brands touched by the campaign as the denominator."]}


def get_pipeline(ctx: ToolContext, as_of: str | None = None, stage: str | None = None, campaign_id: str | None = None,
                 owner_id: str | None = None, only_open: bool = True, only_stale: bool = False,
                 sort_by: str = "proposed_value_inr") -> dict:
    s = ctx.snap(as_of)
    o = s.opportunities
    if stage:
        o = o[o["stage"] == stage]
    if campaign_id:
        o = o[o["sponsor_campaign_id"] == campaign_id]
    if owner_id:
        o = o[o["owner_id"] == owner_id]
    if only_open:
        o = o[o["is_open"]]
    if only_stale:
        o = o[o["is_stale"]]
    if sort_by in o.columns:
        o = o.sort_values(sort_by, ascending=sort_by == "days_in_stage" and False)
    cols = ["opportunity_id", "brand_id", "brand_name", "campaign_name", "sponsor_campaign_id", "stage",
            "proposed_value_inr", "confirmed_value_inr", "support_type", "owner_id", "owner_name", "stage_since",
            "days_in_stage", "is_stale", "industry"]

    def breakdown(col: str) -> list[dict]:
        g = o.groupby(col).agg(deals=("opportunity_id", "count"), value_inr=("proposed_value_inr", "sum"),
                               stale=("is_stale", "sum"), max_days_in_stage=("days_in_stage", "max"))
        return _clean(g.reset_index().sort_values("deals", ascending=False))

    return {"as_of": str(s.as_of), "stale_threshold_days": config.STALE_DEAL_DAYS,
            "total_deals": int(len(o)), "total_value_inr": float(o["proposed_value_inr"].sum()),
            "summary_by_owner": breakdown("owner_name"), "summary_by_stage": breakdown("stage"),
            "summary_by_campaign": breakdown("campaign_name"),
            "note": "Use the summary_* counts; do not count rows yourself.", **_rows(o[cols])}


def get_forecast(ctx: ToolContext, as_of: str | None = None) -> dict:
    s = ctx.snap(as_of)
    f = s.forecast()
    f["open_deals"] = f["open_deals"][:MAX_ROWS]
    f["win_probabilities"] = s.win_probabilities()
    return _clean({"as_of": str(s.as_of), **f})


def get_cash_status(ctx: ToolContext, as_of: str | None = None, status: str | None = None) -> dict:
    s = ctx.snap(as_of)
    inv = s.invoices
    if status:
        inv = inv[inv["status"] == status]
    cols = ["invoice_id", "opportunity_id", "brand_name", "installment", "terms", "amount_inr", "paid_inr",
            "outstanding_inr", "issued_at", "due_at", "status", "days_overdue", "origin"]
    return {"as_of": str(s.as_of), "summary": s.cash_summary(), "invoices": _rows(inv[cols].sort_values("due_at")),
            "warning": "Invoices and payments are SIMULATED (source has no bank-receipt data) unless origin='app_edit'."}


def get_owner_workload(ctx: ToolContext, as_of: str | None = None) -> dict:
    s = ctx.snap(as_of)
    return {"as_of": str(s.as_of), "owners": _clean(s.owner_table()),
            "note": "Brand owner (brands table) and deal owner (opportunity history) are different roles in the source data. Capacity hours are assumptions."}


def get_weekly_trend(ctx: ToolContext, as_of: str | None = None, last_n_weeks: int = 16) -> dict:
    s = ctx.snap(as_of)
    df = s.weekly_trend().tail(int(last_n_weeks))
    return {"as_of": str(s.as_of), "weeks": _clean(df),
            "note": "Weeks start Monday. deals_confirmed counts first confirmation per opportunity; cash is SIMULATED."}


def get_diagnostics(ctx: ToolContext, as_of: str | None = None) -> dict:
    s = ctx.snap(as_of)
    return {"as_of": str(s.as_of), "alerts": _clean(s.insights()),
            "positive_replies_without_meeting": _rows(s.follow_up_gaps(), 25),
            "engaged_brands_awaiting_qualification_decision": _rows(s.qualification_backlog(), 25),
            "qualified_brands_without_opportunity": _rows(s.qualified_without_opportunity(), 25),
            "thresholds": {"stale_deal_days": config.STALE_DEAL_DAYS, "follow_up_gap_days": config.FOLLOW_UP_GAP_DAYS,
                           "qualification_review_gap_days": config.QUAL_REVIEW_GAP_DAYS}}


def find_brand(ctx: ToolContext, query: str) -> dict:
    b = service.dataset(ctx.conn)["brands"]
    q = (query or "").strip().lower()
    if not q:
        raise ToolError("query is required")
    m = b[b["brand_name"].str.lower().str.contains(re.escape(q)) | (b["brand_id"].str.lower() == q)]
    o = service.dataset(ctx.conn)["opportunities"]
    om = o[o["opportunity_id"].str.lower() == q]
    out = _rows(m[["brand_id", "brand_name", "industry", "owner_name"]], 25)
    if len(om):
        out["opportunity_match"] = _clean(om[["opportunity_id", "opportunity_name", "brand_id"]])
    if not out["row_count"] and not len(om):
        out["message"] = f"No brand matches '{query}'. Brand names are fictional (e.g. 'Cedar Studio')."
    return out


def get_brand_detail(ctx: ToolContext, brand_id: str, as_of: str | None = None) -> dict:
    s = ctx.snap(as_of)
    r = s.brand_timeline(brand_id)
    if "error" in r:
        raise ToolError(r["error"] + " - call find_brand first to get the brand_id.")
    return _clean({"as_of": str(s.as_of), **r})


def list_tasks(ctx: ToolContext, owner_id: str | None = None, status: str | None = None,
               overdue_only: bool = False, as_of: str | None = None) -> dict:
    s = ctx.snap(as_of)
    t = s.ds["tasks"].merge(s.ds["team"][["owner_id", "owner_name"]], on="owner_id", how="left")
    if owner_id:
        t = t[t["owner_id"] == owner_id]
    if status:
        t = t[t["status"] == status]
    t = t.assign(is_overdue=(t["status"] != "done") & (t["due_date"] < s.cutoff.normalize()))
    if overdue_only:
        t = t[t["is_overdue"]]
    cols = ["task_id", "title", "owner_id", "owner_name", "due_date", "status", "priority", "related_type",
            "related_id", "initiative_id", "source", "is_overdue"]
    return {"as_of": str(s.as_of), **_rows(t[cols].sort_values("due_date"))}


def get_initiatives(ctx: ToolContext, as_of: str | None = None) -> dict:
    s = ctx.snap(as_of)
    return {"as_of": str(s.as_of), "initiatives": _clean(initiative_scorecard(s)),
            "note": ("The 5 ranked bets from the strategy. kpi_value is measured live on the linked campaigns of the loaded "
                     "data (2025 history acts as the pilot/proxy). expected_cash_* are plan assumptions for the next edition.")}


# ---- read-only SQL over an as-of snapshot -------------------------------
SQL_SCHEMA_DOC = """Tables available to query_data (already filtered to the as-of cutoff, deduplicated, latest versions applied):
- brands(brand_id, brand_name, industry, owner_id, owner_name, created_at, qualification_status, qualification_at, qualification_campaign_id, origin)
- contacts(contact_id, contact_name, job_title, brand_id, brand_name, created_at)
- campaigns(sponsor_campaign_id, campaign_name, channel, objective, audience, owner_id, owner_name, status, budget_inr, spent_inr, weekly_hours)  [budget/spent/hours = ASSUMPTIONS]
- interactions(interaction_id, attempt_id, origin_interaction_id, brand_id, brand_name, contact_id, contact_name, sponsor_campaign_id, campaign_name, channel, event_type, outcome, summary, occurred_at)
- qualification_history(history_id, brand_id, qualification_status, reason, sponsor_campaign_id, effective_at)
- opportunities(opportunity_id, opportunity_name, brand_id, brand_name, sponsor_campaign_id, campaign_name, channel, support_type, created_at, stage, proposed_value_inr, confirmed_value_inr, owner_id, owner_name, stage_since, days_in_stage, is_open, is_won, is_stale, reached_proposal, industry)  [CURRENT stage as of cutoff]
- opportunity_history(history_id, opportunity_id, brand_id, stage, proposed_value_inr, confirmed_value_inr, owner_id, effective_at)
- invoices(invoice_id, opportunity_id, brand_id, brand_name, installment, terms, amount_inr, paid_inr, outstanding_inr, issued_at, due_at, status, days_overdue, origin)  [SIMULATED]
- payments(payment_id, invoice_id, opportunity_id, brand_id, amount_inr, received_at, method, origin)  [SIMULATED]
- tasks(task_id, title, description, owner_id, due_date, status, priority, related_type, related_id, initiative_id, source, created_at)
- initiatives(initiative_id, rank, name, owner_id, budget_inr, spent_inr, expected_cash_base_inr, expected_cash_stretch_inr, primary_kpi, scale_threshold, stop_threshold, status)
- team(owner_id, owner_name, role, weekly_capacity_hours)
- targets(effective_at, qualified_brands_goal, confirmed_partnerships_goal, target_version)  [source target versions effective by cutoff]
- activations(activation_id, brand_name, opportunity_id, attendee_campaign_name, linked_at)
Dates are text 'YYYY-MM-DD HH:MM' in IST. Booleans are 0/1. event_type values: outreach_sent, delivered, replied, meeting_booked, meeting_held, opt_out, introduction_received, web_inbound. Reply outcomes: positive, neutral, not_interested, wrong_contact. Stages: prospecting, contacted, proposal_sent, negotiating, partner_confirmed, lost, withdrawn."""


def _snapshot_db(s) -> sqlite3.Connection:
    mem = sqlite3.connect(":memory:")
    ds = s.ds
    camps = ds["sponsor_campaigns"].merge(ds["campaign_plans"], on="sponsor_campaign_id", how="left")
    q = ds["qualification_history"]
    oh = s.opp_history
    acts = ds["activations"]
    frames = {
        "brands": s.brands, "contacts": ds["contacts"][ds["contacts"]["created_at"] <= s.cutoff],
        "campaigns": camps, "interactions": s.interactions,
        "qualification_history": q[q["effective_at"] <= s.cutoff],
        "opportunities": s.opportunities.drop(columns=["max_stage_rank"], errors="ignore"),
        "opportunity_history": oh, "invoices": s.invoices, "payments": s.payments,
        "tasks": ds["tasks"], "initiatives": ds["initiatives"], "team": ds["team"],
        "targets": ds["src_targets"][ds["src_targets"]["effective_at"] <= s.cutoff],
        "activations": acts[acts["linked_at"] <= s.cutoff],
    }
    for name, df in frames.items():
        df = df.copy()
        for c in df.columns:
            if pd.api.types.is_datetime64_any_dtype(df[c]):
                df[c] = df[c].dt.strftime("%Y-%m-%d %H:%M")
            elif df[c].dtype == bool:
                df[c] = df[c].astype(int)
        df.to_sql(name, mem, index=False)
    return mem


_FORBIDDEN = re.compile(r"\b(insert|update|delete|drop|alter|create|attach|detach|pragma|replace|vacuum|reindex)\b", re.I)


def query_data(ctx: ToolContext, sql: str, as_of: str | None = None) -> dict:
    sql = (sql or "").strip().rstrip(";")
    if not re.match(r"^(select|with)\b", sql, re.I) or ";" in sql or _FORBIDDEN.search(sql):
        raise ToolError("Only a single read-only SELECT/WITH statement is allowed.")
    s = ctx.snap(as_of)
    mem = _snapshot_db(s)
    steps = {"n": 0}

    def guard():
        steps["n"] += 1
        return 1 if steps["n"] > 2000 else 0  # abort runaway queries

    mem.set_progress_handler(guard, 1000)
    try:
        cur = mem.execute(sql)
        cols = [d[0] for d in cur.description]
        data = cur.fetchmany(200)
    except sqlite3.Error as e:
        raise ToolError(f"SQL error: {e}. Check table/column names in the schema.") from e
    finally:
        mem.close()
    df = pd.DataFrame(data, columns=cols)
    return {"as_of": str(s.as_of), "sql": sql, **_rows(df, 100)}


# ---- safe calculator ------------------------------------------------------
_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
        ast.Pow: operator.pow, ast.Mod: operator.mod, ast.FloorDiv: operator.floordiv,
        ast.USub: operator.neg, ast.UAdd: operator.pos}
_FUNCS = {"round": round, "min": min, "max": max, "abs": abs, "sqrt": math.sqrt}


def _eval(node):
    if isinstance(node, ast.Expression):
        return _eval(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return node.value
    if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
        return _OPS[type(node.op)](_eval(node.left), _eval(node.right))
    if isinstance(node, ast.UnaryOp) and type(node.op) in _OPS:
        return _OPS[type(node.op)](_eval(node.operand))
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _FUNCS:
        return _FUNCS[node.func.id](*[_eval(a) for a in node.args])
    raise ToolError("Unsupported expression; use numbers, + - * / ** %, round/min/max/abs/sqrt.")


def calculate(ctx: ToolContext, expression: str) -> dict:
    expr = (expression or "").replace(",", "").replace("_", "")
    if len(expr) > 300:
        raise ToolError("Expression too long")
    try:
        val = _eval(ast.parse(expr, mode="eval"))
    except ZeroDivisionError as e:
        raise ToolError("Division by zero") from e
    except SyntaxError as e:
        raise ToolError(f"Could not parse expression: {e}") from e
    return {"expression": expression, "result": _clean(float(val))}


def get_data_dictionary(ctx: ToolContext) -> dict:
    ds = service.dataset(ctx.conn)
    from .. import db
    return {
        "dataset": "CampusFest 2025 sponsor acquisition (fictional, synthetic). Event 12-13 Apr 2025; records 15 Jan-20 Apr 2025.",
        "festival_city_for_strategy": config.FEST_CITY,
        "data_quality_report": db.get_meta(ctx.conn, "quality_report"),
        "data_version": ds.version,
        "counting_rules": [
            "A date means end of that day IST; nothing after it is visible.",
            "Duplicate source IDs (import retries) counted once.",
            "Latest full-state history version per entity as of the date; never sum history states.",
            "Brands, contacts, attempts, responding brands, qualified brands and confirmed partnerships are different populations.",
            "Positive reply != qualified; confirmed value != cash collected; activations != causal uplift.",
            "Campaign association is observational (the campaign recorded on the interaction/qualification/opportunity).",
        ],
        "metric_definitions": {
            "qualified_brands": "brands whose latest qualification status is 'qualified' (target metric)",
            "confirmed_partnerships": "opportunities whose latest stage is 'partner_confirmed' (target metric)",
            "win_rate (campaign)": "confirmed opportunities / distinct brands touched by the campaign",
            "positive_rate": "brands with a positive reply or inbound form / brands touched",
            "stale deal": f"open opportunity with no stage change for >= {config.STALE_DEAL_DAYS} days",
            "collection rate": "payments received / confirmed cash value (SIMULATED cash layer)",
        },
        "simulated_or_assumed": {
            "invoices, payments": "SIMULATED from confirmed cash deals with common fest payment terms (seeded, reproducible).",
            "campaign budget/spent/weekly_hours": "ASSUMPTIONS for planning.",
            "team roles & capacity": "ASSUMPTIONS.",
            "plan_targets (cash goal)": "ASSUMPTION derived from source goal x average deal size.",
            "initiatives": "PLAN (strategy bets), not observed data.",
            "seed tasks": "SIMULATED examples; new tasks are real app data.",
        },
        "not_available_in_data": [
            "bank receipts / actual cash collected (only simulated)",
            "reasons why deals were lost (only the stage)",
            "contact emails, phone numbers, company size, funding or marketing budgets of brands",
            "per-brand sponsorship spend history outside this fest, competitor fests",
            "attendee/visitor numbers (separate attendee dataset; only 3 activation links here)",
            "message content, email open/click rates, LinkedIn engagement",
            "campaign costs (only planning assumptions)",
        ],
    }


# ---- write proposals (require user confirmation) ---------------------------
def _pend(ctx: ToolContext, kind: str, params: dict, summary: str, rationale: str) -> dict:
    aid = f"A{len(ctx.pending) + 1}-{datetime.now().strftime('%H%M%S')}"
    ctx.pending.append({"action_id": aid, "type": kind, "params": params, "summary": summary,
                        "rationale": rationale, "status": "pending"})
    return {"status": "awaiting_user_confirmation", "action_id": aid, "summary": summary,
            "instruction": "Tell the user what you propose and that they must click Confirm in the chat panel. Do not say it is done."}


def propose_task(ctx: ToolContext, title: str, rationale: str, owner_id: str | None = None,
                 due_date: str | None = None, priority: str = "medium", description: str = "",
                 related_type: str | None = None, related_id: str | None = None,
                 initiative_id: str | None = None) -> dict:
    if priority not in config.TASK_PRIORITIES:
        raise ToolError(f"priority must be one of {config.TASK_PRIORITIES}")
    if owner_id:
        try:
            owner_id, oname = actions._owner(ctx.conn, owner_id)
        except actions.ActionError as e:
            raise ToolError(str(e)) from e
    else:
        oname = "unassigned"
    if due_date:
        try:
            due_date = pd.to_datetime(due_date).strftime("%Y-%m-%d")
        except (ValueError, TypeError) as e:
            raise ToolError("due_date must be YYYY-MM-DD") from e
    valid_ini = {r[0] for r in ctx.conn.execute("SELECT initiative_id FROM initiatives")}
    if initiative_id not in valid_ini:
        initiative_id = None  # ignore invented ids; the model may only link real initiatives
    params = dict(title=title, owner_id=owner_id, due_date=due_date, priority=priority, description=description,
                  related_type=related_type, related_id=related_id, initiative_id=initiative_id)
    return _pend(ctx, "create_task", params,
                 f"Create task '{title}' for {oname}, due {due_date or 'no date'}, priority {priority}", rationale)


def propose_task_update(ctx: ToolContext, task_id: str, rationale: str, status: str | None = None,
                        owner_id: str | None = None, due_date: str | None = None, priority: str | None = None) -> dict:
    row = ctx.conn.execute("SELECT * FROM tasks WHERE task_id=?", (task_id,)).fetchone()
    if not row:
        raise ToolError(f"No task {task_id}; call list_tasks first.")
    fields = {k: v for k, v in dict(status=status, owner_id=owner_id, due_date=due_date, priority=priority).items() if v}
    if not fields:
        raise ToolError("Nothing to update")
    if status and status not in config.TASK_STATUSES:
        raise ToolError(f"status must be one of {config.TASK_STATUSES}")
    return _pend(ctx, "update_task", {"task_id": task_id, **fields},
                 f"Update task {task_id} '{row['title']}': " + ", ".join(f"{k}={v}" for k, v in fields.items()), rationale)


def propose_opportunity_update(ctx: ToolContext, opportunity_id: str, rationale: str, stage: str | None = None,
                               proposed_value_inr: float | None = None, owner_id: str | None = None,
                               note: str = "") -> dict:
    s = ctx.snap()
    o = s.opportunities
    row = o[o["opportunity_id"] == opportunity_id]
    if row.empty:
        raise ToolError(f"No opportunity {opportunity_id} as of {s.as_of}; call get_pipeline first.")
    if stage and stage not in config.OPP_STAGES:
        raise ToolError(f"stage must be one of {config.OPP_STAGES}")
    if not (stage or proposed_value_inr is not None or owner_id):
        raise ToolError("Nothing to update")
    r = row.iloc[0]
    params = dict(opportunity_id=opportunity_id, stage=stage, proposed_value_inr=proposed_value_inr,
                  owner_id=owner_id, note=note, effective_date=str(ctx.as_of))
    changes = ", ".join(x for x in [f"stage {r['stage']} -> {stage}" if stage else "",
                                    f"value -> Rs {proposed_value_inr:,.0f}" if proposed_value_inr is not None else "",
                                    f"owner -> {owner_id}" if owner_id else ""] if x)
    return _pend(ctx, "update_opportunity", params,
                 f"{r['brand_name']} ({opportunity_id}): {changes}, effective {ctx.as_of}", rationale)


def propose_campaign_status(ctx: ToolContext, sponsor_campaign_id: str, status: str, rationale: str) -> dict:
    if status not in ("active", "scaling", "paused", "stopped"):
        raise ToolError("status must be active, scaling, paused or stopped")
    row = ctx.conn.execute("SELECT campaign_name FROM sponsor_campaigns WHERE sponsor_campaign_id=?",
                           (sponsor_campaign_id,)).fetchone()
    if not row:
        raise ToolError(f"No campaign {sponsor_campaign_id}")
    return _pend(ctx, "update_campaign_plan", {"sponsor_campaign_id": sponsor_campaign_id, "status": status},
                 f"Set campaign '{row['campaign_name']}' status to {status}", rationale)


def execute_pending(conn, action: dict, actor: str = "ai_confirmed_by_user") -> str:
    """Run a confirmed pending action. Returns a human-readable result."""
    p = dict(action["params"])
    t = action["type"]
    if t == "create_task":
        tid = actions.create_task(conn, source="ai_analyst", actor=actor, **p)
        return f"Created task {tid}"
    if t == "update_task":
        tid = p.pop("task_id")
        actions.update_task(conn, tid, actor=actor, **p)
        return f"Updated task {tid}"
    if t == "update_opportunity":
        hid = actions.update_opportunity(conn, p["opportunity_id"], p["effective_date"], stage=p.get("stage"),
                                         proposed_value_inr=p.get("proposed_value_inr"), owner_id=p.get("owner_id"),
                                         note=p.get("note") or "Confirmed from AI analyst", actor=actor)
        return f"Saved new version {hid} for {p['opportunity_id']}"
    if t == "update_campaign_plan":
        actions.update_campaign_plan(conn, p["sponsor_campaign_id"], actor=actor, status=p["status"])
        return f"Campaign {p['sponsor_campaign_id']} set to {p['status']}"
    raise ToolError(f"Unknown action type {t}")


# ------------------------------------------------------------- registry
_AS_OF = {"type": "string", "description": "Optional YYYY-MM-DD. Defaults to the date selected in the app."}

TOOLS: list[dict] = [
    {"name": "get_kpi_overview", "fn": get_kpi_overview,
     "description": "Headline KPIs vs targets (qualified brands, confirmed partnerships, simulated cash collected), pace status, confirmed value, open pipeline, projection and cash summary.",
     "parameters": {"as_of": _AS_OF}, "required": []},
    {"name": "get_funnel", "fn": get_funnel,
     "description": "Distinct-brand funnel (research -> contacted -> responded -> positive -> meeting -> qualified -> opportunity -> proposal -> confirmed) with conversion rates, plus deal counts by stage. Optional filters.",
     "parameters": {"as_of": _AS_OF, "campaign_id": {"type": "string", "description": "SC01..SC06"},
                    "industry": {"type": "string"}, "owner_id": {"type": "string", "description": "Brand owner id e.g. T02"}},
     "required": []},
    {"name": "compare_campaigns", "fn": compare_campaigns,
     "description": "Per-campaign KPIs: attempts, brands touched/replied/positive, meetings, qualified, opportunities, confirmed deals and value, win/qualified/positive rates, open & stale pipeline, assumed budget/spend, simulated cash, and a Scale/Keep/Fix/Stop verdict with reason.",
     "parameters": {"as_of": _AS_OF}, "required": []},
    {"name": "get_pipeline", "fn": get_pipeline,
     "description": "List opportunities (default: open ones) with stage, value, owner, days in stage and stale flag. Filter by stage, campaign, deal owner, stale only.",
     "parameters": {"as_of": _AS_OF, "stage": {"type": "string", "enum": config.OPP_STAGES},
                    "campaign_id": {"type": "string"}, "owner_id": {"type": "string"},
                    "only_open": {"type": "boolean", "description": "default true"},
                    "only_stale": {"type": "boolean"},
                    "sort_by": {"type": "string", "enum": ["proposed_value_inr", "days_in_stage"]}},
     "required": []},
    {"name": "get_forecast", "fn": get_forecast,
     "description": "Projection to the event: expected additional confirmations, projected confirmed value and pre-event cash, with per-deal win probabilities and the method/assumptions.",
     "parameters": {"as_of": _AS_OF}, "required": []},
    {"name": "get_cash_status", "fn": get_cash_status,
     "description": "SIMULATED invoices and payments: invoiced, collected, collected before event, outstanding, overdue; invoice list. Filter by status (open, partially_paid, paid, overdue, void).",
     "parameters": {"as_of": _AS_OF, "status": {"type": "string", "enum": ["open", "partially_paid", "paid", "overdue", "void"]}},
     "required": []},
    {"name": "get_owner_workload", "fn": get_owner_workload,
     "description": "Per team member: brands owned, open/stale deals, pipeline, confirmed deals, open/overdue tasks, assumed capacity.",
     "parameters": {"as_of": _AS_OF}, "required": []},
    {"name": "get_weekly_trend", "fn": get_weekly_trend,
     "description": "Weekly time series: outreach attempts, positive replies, meetings held, brands qualified, deals confirmed, simulated cash collected.",
     "parameters": {"as_of": _AS_OF, "last_n_weeks": {"type": "integer"}}, "required": []},
    {"name": "get_diagnostics", "fn": get_diagnostics,
     "description": "Bottleneck diagnostics and alerts: behind-target metrics, stalled deals, weak campaigns, overdue invoices, positive replies without meetings, engaged brands awaiting qualification, qualified brands without opportunities, workload concentration. Each alert has evidence and a suggested action.",
     "parameters": {"as_of": _AS_OF}, "required": []},
    {"name": "find_brand", "fn": find_brand,
     "description": "Search brands by (partial) name or id; returns brand_ids. Use before get_brand_detail.",
     "parameters": {"query": {"type": "string"}}, "required": ["query"]},
    {"name": "get_brand_detail", "fn": get_brand_detail,
     "description": "Full as-of timeline for one brand: contacts, interactions, qualification history, opportunities and stage history, simulated invoices.",
     "parameters": {"brand_id": {"type": "string"}, "as_of": _AS_OF}, "required": ["brand_id"]},
    {"name": "list_tasks", "fn": list_tasks,
     "description": "Execution tasks with owner, due date, status, priority, links; filter by owner/status/overdue.",
     "parameters": {"owner_id": {"type": "string"}, "status": {"type": "string", "enum": config.TASK_STATUSES},
                    "overdue_only": {"type": "boolean"}, "as_of": _AS_OF}, "required": []},
    {"name": "get_initiatives", "fn": get_initiatives,
     "description": "The 5 ranked strategic bets with budgets, expected contribution, primary KPI measured live, scale/stop thresholds and the resulting signal.",
     "parameters": {"as_of": _AS_OF}, "required": []},
    {"name": "query_data", "fn": query_data,
     "description": "Run ONE read-only SQLite SELECT over as-of snapshot tables for questions the other tools do not cover. " + SQL_SCHEMA_DOC,
     "parameters": {"sql": {"type": "string"}, "as_of": _AS_OF}, "required": ["sql"]},
    {"name": "calculate", "fn": calculate,
     "description": "Exact arithmetic (e.g. '785000/8', '(24/28)*100'). Use it for any computation you report instead of mental math.",
     "parameters": {"expression": {"type": "string"}}, "required": ["expression"]},
    {"name": "get_data_dictionary", "fn": get_data_dictionary,
     "description": "Counting rules, metric definitions, data-quality report, which fields are simulated/assumed, and what the data does NOT contain. Use when unsure whether data can answer a question.",
     "parameters": {}, "required": []},
    {"name": "propose_task", "fn": propose_task,
     "description": "Propose a new task in the management tool. Does NOT create it - the user must confirm in the UI. Always include a data-based rationale.",
     "parameters": {"title": {"type": "string"}, "rationale": {"type": "string"},
                    "owner_id": {"type": "string", "description": "T00, T01, T02, T03, T05 (see get_owner_workload)"},
                    "due_date": {"type": "string", "description": "YYYY-MM-DD"},
                    "priority": {"type": "string", "enum": config.TASK_PRIORITIES},
                    "description": {"type": "string"},
                    "related_type": {"type": "string", "enum": ["opportunity", "brand", "campaign", "initiative", "invoice"]},
                    "related_id": {"type": "string"}, "initiative_id": {"type": "string"}},
     "required": ["title", "rationale"]},
    {"name": "propose_task_update", "fn": propose_task_update,
     "description": "Propose changing a task's status/owner/due date/priority. Requires user confirmation.",
     "parameters": {"task_id": {"type": "string"}, "rationale": {"type": "string"},
                    "status": {"type": "string", "enum": config.TASK_STATUSES}, "owner_id": {"type": "string"},
                    "due_date": {"type": "string"}, "priority": {"type": "string", "enum": config.TASK_PRIORITIES}},
     "required": ["task_id", "rationale"]},
    {"name": "propose_opportunity_update", "fn": propose_opportunity_update,
     "description": "Propose a new version of an opportunity (stage, value or deal owner), effective on the selected date. Requires user confirmation.",
     "parameters": {"opportunity_id": {"type": "string"}, "rationale": {"type": "string"},
                    "stage": {"type": "string", "enum": config.OPP_STAGES},
                    "proposed_value_inr": {"type": "number"}, "owner_id": {"type": "string"}, "note": {"type": "string"}},
     "required": ["opportunity_id", "rationale"]},
    {"name": "propose_campaign_status", "fn": propose_campaign_status,
     "description": "Propose scaling, pausing or stopping a sponsor campaign. Requires user confirmation.",
     "parameters": {"sponsor_campaign_id": {"type": "string"},
                    "status": {"type": "string", "enum": ["active", "scaling", "paused", "stopped"]},
                    "rationale": {"type": "string"}},
     "required": ["sponsor_campaign_id", "status", "rationale"]},
]
TOOL_MAP: dict[str, dict] = {t["name"]: t for t in TOOLS}


def json_schema(t: dict) -> dict:
    return {"type": "object", "properties": t["parameters"], "required": t["required"]}


def run_tool(ctx: ToolContext, name: str, args: dict | None) -> dict:
    """Execute a tool safely; errors come back as data so the model can recover."""
    args = dict(args or {})
    t = TOOL_MAP.get(name)
    if not t:
        out = {"error": f"Unknown tool {name}"}
    else:
        allowed = set(t["parameters"])
        args = {k: v for k, v in args.items() if k in allowed and v not in (None, "")}
        try:
            out = t["fn"](ctx, **args)
        except ToolError as e:
            out = {"error": str(e)}
        except Exception as e:  # noqa: BLE001 - surface unexpected errors to the model, not a crash
            out = {"error": f"{type(e).__name__}: {e}"}
    out = _clean(out)
    ctx.trace.append({"tool": name, "args": args, "ok": "error" not in out,
                      "preview": json.dumps(out, default=str)[:600]})
    return out


def to_json(result: dict) -> str:
    s = json.dumps(result, default=str, separators=(",", ":"))
    if len(s) > 24000:
        s = s[:24000] + '..."[truncated: narrow the query]"'
    return s
