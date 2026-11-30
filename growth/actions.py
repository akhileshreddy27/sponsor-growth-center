"""All writes go through here: validated, versioned, audited.

Edits to history-based entities (opportunity stage, brand qualification) are
appended as new full-state versions dated at the chosen effective date
(23:59:59 IST of that day). recorded_at breaks ties so the newest edit wins.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import date, datetime
from typing import Any

import pandas as pd

from . import config
from .db import TS_FMT, bump_version, now_str


class ActionError(ValueError):
    """Raised for invalid user/AI actions; message is shown to the user."""


def _audit(conn, action: str, entity_type: str, entity_id: str, details: dict, actor: str = "user") -> None:
    conn.execute(
        "INSERT INTO audit_log(at, actor, action, entity_type, entity_id, details) VALUES (?,?,?,?,?,?)",
        (now_str(), actor, action, entity_type, entity_id, json.dumps(details, default=str)),
    )


def _eod(d: date | str) -> str:
    if isinstance(d, str):
        d = pd.to_datetime(d).date()
    if isinstance(d, datetime):
        d = d.date()
    return datetime(d.year, d.month, d.day, 23, 59, 59).strftime(TS_FMT)


def _next_id(conn, table: str, col: str, prefix: str, width: int = 3) -> str:
    rows = conn.execute(f'SELECT "{col}" FROM "{table}" WHERE "{col}" LIKE ?', (prefix + "%",)).fetchall()
    nums = [int(r[0][len(prefix):]) for r in rows if r[0][len(prefix):].isdigit()]
    return f"{prefix}{(max(nums) + 1 if nums else 1):0{width}d}"


def _owner(conn, owner_id: str | None) -> tuple[str | None, str | None]:
    if not owner_id:
        return None, None
    r = conn.execute("SELECT owner_id, owner_name FROM team WHERE owner_id=? OR lower(owner_name)=lower(?)",
                     (owner_id, owner_id)).fetchone()
    if not r:
        raise ActionError(f"Unknown owner '{owner_id}'. Valid: " + ", ".join(
            f"{x['owner_id']} ({x['owner_name']})" for x in conn.execute("SELECT * FROM team")))
    return r["owner_id"], r["owner_name"]


# ---------------------------------------------------------------- tasks
def create_task(conn: sqlite3.Connection, title: str, owner_id: str | None = None, due_date: str | None = None,
                priority: str = "medium", description: str = "", related_type: str | None = None,
                related_id: str | None = None, initiative_id: str | None = None, source: str = "manual",
                actor: str = "user") -> str:
    title = (title or "").strip()
    if len(title) < 3:
        raise ActionError("Task title is required.")
    if priority not in config.TASK_PRIORITIES:
        raise ActionError(f"Priority must be one of {config.TASK_PRIORITIES}.")
    oid, _ = _owner(conn, owner_id)
    if due_date:
        due_date = pd.to_datetime(due_date).strftime("%Y-%m-%d")
    with conn:
        tid = _next_id(conn, "tasks", "task_id", "TSK")
        ts = now_str()
        conn.execute("INSERT INTO tasks VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                     (tid, title, description, oid, due_date, "todo", priority, related_type, related_id,
                      initiative_id, source, ts, ts, None))
        _audit(conn, "create_task", "task", tid, {"title": title, "owner_id": oid, "due_date": due_date,
                                                   "source": source}, actor)
        bump_version(conn)
    return tid


def update_task(conn: sqlite3.Connection, task_id: str, actor: str = "user", **fields: Any) -> None:
    allowed = {"title", "description", "owner_id", "due_date", "status", "priority", "related_type",
               "related_id", "initiative_id"}
    bad = set(fields) - allowed
    if bad:
        raise ActionError(f"Cannot update fields: {bad}")
    row = conn.execute("SELECT * FROM tasks WHERE task_id=?", (task_id,)).fetchone()
    if not row:
        raise ActionError(f"No task {task_id}")
    if "status" in fields and fields["status"] not in config.TASK_STATUSES:
        raise ActionError(f"Status must be one of {config.TASK_STATUSES}")
    if "priority" in fields and fields["priority"] not in config.TASK_PRIORITIES:
        raise ActionError(f"Priority must be one of {config.TASK_PRIORITIES}")
    if fields.get("owner_id"):
        fields["owner_id"], _ = _owner(conn, fields["owner_id"])
    if fields.get("due_date"):
        fields["due_date"] = pd.to_datetime(fields["due_date"]).strftime("%Y-%m-%d")
    changes = {k: (row[k], v) for k, v in fields.items() if row[k] != v}
    if not changes:
        return
    sets = ", ".join(f"{k}=?" for k in changes)
    vals = [v[1] for v in changes.values()]
    completed = now_str() if fields.get("status") == "done" and row["status"] != "done" else row["completed_at"]
    if fields.get("status") and fields["status"] != "done":
        completed = None
    with conn:
        conn.execute(f"UPDATE tasks SET {sets}, updated_at=?, completed_at=? WHERE task_id=?",
                     vals + [now_str(), completed, task_id])
        _audit(conn, "update_task", "task", task_id, {k: {"from": a, "to": b} for k, (a, b) in changes.items()}, actor)
        bump_version(conn)


def delete_task(conn: sqlite3.Connection, task_id: str, actor: str = "user") -> None:
    with conn:
        n = conn.execute("DELETE FROM tasks WHERE task_id=?", (task_id,)).rowcount
        if not n:
            raise ActionError(f"No task {task_id}")
        _audit(conn, "delete_task", "task", task_id, {}, actor)
        bump_version(conn)


# -------------------------------------------------------- opportunities
def update_opportunity(conn: sqlite3.Connection, opportunity_id: str, effective_date: date | str,
                       stage: str | None = None, proposed_value_inr: float | None = None,
                       owner_id: str | None = None, note: str = "", actor: str = "user") -> str:
    """Append a new full-state version of the opportunity."""
    hist = pd.read_sql("SELECT * FROM opportunity_history WHERE opportunity_id=?", conn, params=(opportunity_id,))
    if hist.empty:
        raise ActionError(f"No opportunity {opportunity_id}")
    eff = _eod(effective_date)
    hist["_rec"] = hist["recorded_at"].fillna("")
    prior = hist[hist["effective_at"] <= eff].sort_values(["effective_at", "_rec"])
    base = (prior if not prior.empty else hist.sort_values(["effective_at", "_rec"])).iloc[-1]
    new_stage = stage or base["stage"]
    if new_stage not in config.OPP_STAGES:
        raise ActionError(f"Stage must be one of {config.OPP_STAGES}")
    value = float(proposed_value_inr if proposed_value_inr is not None else base["proposed_value_inr"])
    if value < 0:
        raise ActionError("Value cannot be negative.")
    oid, oname = (owner_id, None)
    if owner_id:
        oid, oname = _owner(conn, owner_id)
    else:
        oid, oname = base["owner_id"], base["owner_name"]
    confirmed = value if new_stage == "partner_confirmed" else 0.0
    if (new_stage, value, oid) == (base["stage"], float(base["proposed_value_inr"]), base["owner_id"]):
        raise ActionError("Nothing changed.")
    with conn:
        hid = _next_id(conn, "opportunity_history", "history_id", "OH-APP-", 4)
        conn.execute(
            """INSERT INTO opportunity_history (opportunity_name, brand_name, stage, proposed_value_inr,
               confirmed_value_inr, owner_name, effective_at, history_id, opportunity_id, brand_id, owner_id,
               origin, recorded_at, note) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (base["opportunity_name"], base["brand_name"], new_stage, value, confirmed, oname, eff, hid,
             opportunity_id, base["brand_id"], oid, "app_edit", now_str(), note),
        )
        later = hist[hist["effective_at"] > eff]
        _audit(conn, "update_opportunity", "opportunity", opportunity_id, {
            "history_id": hid, "effective_at": eff,
            "from": {"stage": base["stage"], "value": base["proposed_value_inr"], "owner": base["owner_name"]},
            "to": {"stage": new_stage, "value": value, "owner": oname}, "note": note,
            "later_source_versions": int(len(later)),
        }, actor)
        if new_stage == "partner_confirmed" and base["stage"] != "partner_confirmed":
            _auto_invoice(conn, opportunity_id, eff, value)
        bump_version(conn)
    return hid


def _auto_invoice(conn, opportunity_id: str, confirmed_at: str, value: float) -> None:
    """Policy from initiative I1 (cash-collection discipline): on confirmation of a cash deal, raise a 50%
    advance invoice (due in 10 days) and a 50% balance invoice (due D-4)."""
    o = conn.execute("SELECT * FROM opportunities WHERE opportunity_id=?", (opportunity_id,)).fetchone()
    if not o or o["support_type"] != "cash":
        return
    ev = conn.execute("SELECT event_starts_at FROM src_event").fetchone()
    event_start = pd.to_datetime(ev["event_starts_at"])
    issued = pd.to_datetime(confirmed_at).normalize() + pd.Timedelta(hours=18)
    adv_due = issued + pd.Timedelta(days=10)
    bal_due = max(event_start.normalize() - pd.Timedelta(days=4) + pd.Timedelta(hours=18), adv_due)
    for installment, share, due in (("advance", 0.5, adv_due), ("balance", 0.5, bal_due)):
        iid = _next_id(conn, "invoices", "invoice_id", "INV")
        conn.execute("INSERT INTO invoices VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                     (iid, opportunity_id, o["brand_id"], o["brand_name"], installment,
                      "50% advance / 50% before event (app policy)", round(value * share),
                      issued.strftime(TS_FMT), due.strftime(TS_FMT), None, "app_edit", now_str()))
        _audit(conn, "auto_invoice", "invoice", iid, {"opportunity_id": opportunity_id, "amount": round(value * share)}, "system")


def create_opportunity(conn, brand_id: str, sponsor_campaign_id: str, proposed_value_inr: float,
                       support_type: str = "cash", owner_id: str | None = None,
                       created_date: date | str | None = None, actor: str = "user") -> str:
    b = conn.execute("SELECT * FROM brands WHERE brand_id=?", (brand_id,)).fetchone()
    if not b:
        raise ActionError(f"No brand {brand_id}")
    c = conn.execute("SELECT * FROM sponsor_campaigns WHERE sponsor_campaign_id=?", (sponsor_campaign_id,)).fetchone()
    if not c:
        raise ActionError(f"No campaign {sponsor_campaign_id}")
    if support_type not in ("cash", "in_kind"):
        raise ActionError("support_type must be cash or in_kind")
    contact = conn.execute("SELECT * FROM contacts WHERE brand_id=? ORDER BY created_at LIMIT 1", (brand_id,)).fetchone()
    oid, oname = _owner(conn, owner_id or "T03")
    eff = _eod(created_date or date.today())
    with conn:
        opp_id = _next_id(conn, "opportunities", "opportunity_id", "O-APP-", 3)
        name = f"{b['brand_name']} festival partnership"
        conn.execute(
            """INSERT INTO opportunities (opportunity_name, brand_name, primary_contact_name, originating_campaign_name,
               support_type, created_at, opportunity_id, brand_id, primary_contact_id, sponsor_campaign_id, origin)
               VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            (name, b["brand_name"], contact["contact_name"] if contact else None, c["campaign_name"], support_type,
             eff, opp_id, brand_id, contact["contact_id"] if contact else None, sponsor_campaign_id, "app_edit"))
        hid = _next_id(conn, "opportunity_history", "history_id", "OH-APP-", 4)
        conn.execute(
            """INSERT INTO opportunity_history (opportunity_name, brand_name, stage, proposed_value_inr,
               confirmed_value_inr, owner_name, effective_at, history_id, opportunity_id, brand_id, owner_id,
               origin, recorded_at, note) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (name, b["brand_name"], "prospecting", float(proposed_value_inr), 0.0, oname, eff, hid, opp_id, brand_id,
             oid, "app_edit", now_str(), "created in app"))
        _audit(conn, "create_opportunity", "opportunity", opp_id, {"brand": b["brand_name"], "value": proposed_value_inr}, actor)
        bump_version(conn)
    return opp_id


# ------------------------------------------------------------- brands
def set_qualification(conn, brand_id: str, status: str, effective_date: date | str, reason: str = "",
                      actor: str = "user") -> str:
    if status not in config.QUAL_STATUSES:
        raise ActionError(f"Status must be one of {config.QUAL_STATUSES}")
    b = conn.execute("SELECT * FROM brands WHERE brand_id=?", (brand_id,)).fetchone()
    if not b:
        raise ActionError(f"No brand {brand_id}")
    last = conn.execute("SELECT * FROM qualification_history WHERE brand_id=? ORDER BY effective_at DESC, recorded_at DESC LIMIT 1",
                        (brand_id,)).fetchone()
    eff = _eod(effective_date)
    with conn:
        hid = _next_id(conn, "qualification_history", "history_id", "BQ-APP-", 4)
        conn.execute(
            """INSERT INTO qualification_history (brand_name, qualification_status, reason, source_campaign_name,
               effective_at, history_id, brand_id, sponsor_campaign_id, origin, recorded_at)
               VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (b["brand_name"], status, reason or "Updated in Growth Center", last["source_campaign_name"] if last else None,
             eff, hid, brand_id, last["sponsor_campaign_id"] if last else None, "app_edit", now_str()))
        _audit(conn, "set_qualification", "brand", brand_id,
               {"from": last["qualification_status"] if last else None, "to": status, "effective_at": eff}, actor)
        bump_version(conn)
    return hid


def add_brand(conn, brand_name: str, industry: str, owner_id: str, created_date: date | str | None = None,
              contact_name: str = "", job_title: str = "Partnerships Manager", actor: str = "user") -> str:
    if not brand_name.strip():
        raise ActionError("Brand name required")
    oid, oname = _owner(conn, owner_id)
    eff = _eod(created_date or date.today())
    with conn:
        bid = _next_id(conn, "brands", "brand_id", "A-APP-", 3)
        conn.execute("INSERT INTO brands (brand_name, industry, owner_name, created_at, brand_id, owner_id, origin) VALUES (?,?,?,?,?,?,?)",
                     (brand_name.strip(), industry, oname, eff, bid, oid, "app_edit"))
        hid = _next_id(conn, "qualification_history", "history_id", "BQ-APP-", 4)
        conn.execute(
            """INSERT INTO qualification_history (brand_name, qualification_status, reason, source_campaign_name,
               effective_at, history_id, brand_id, sponsor_campaign_id, origin, recorded_at) VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (brand_name.strip(), "unreviewed", "Brand added to sponsorship research; fit has not been assessed.",
             None, eff, hid, bid, None, "app_edit", now_str()))
        if contact_name.strip():
            cid = _next_id(conn, "contacts", "contact_id", "SCON-APP-", 3)
            conn.execute("INSERT INTO contacts (contact_name, job_title, brand_name, created_at, contact_id, brand_id, origin) VALUES (?,?,?,?,?,?,?)",
                         (contact_name.strip(), job_title, brand_name.strip(), eff, cid, bid, "app_edit"))
        _audit(conn, "add_brand", "brand", bid, {"brand_name": brand_name, "industry": industry}, actor)
        bump_version(conn)
    return bid


def log_interaction(conn, brand_id: str, contact_id: str, sponsor_campaign_id: str, event_type: str,
                    outcome: str, occurred_date: date | str, summary: str = "", attempt_id: str | None = None,
                    actor: str = "user") -> str:
    if event_type not in config.INTERACTION_EVENTS:
        raise ActionError(f"event_type must be one of {config.INTERACTION_EVENTS}")
    if outcome not in config.OUTCOMES_BY_EVENT[event_type]:
        raise ActionError(f"Outcome for {event_type} must be one of {config.OUTCOMES_BY_EVENT[event_type]}")
    b = conn.execute("SELECT * FROM brands WHERE brand_id=?", (brand_id,)).fetchone()
    ct = conn.execute("SELECT * FROM contacts WHERE contact_id=? AND brand_id=?", (contact_id, brand_id)).fetchone()
    c = conn.execute("SELECT * FROM sponsor_campaigns WHERE sponsor_campaign_id=?", (sponsor_campaign_id,)).fetchone()
    if not (b and ct and c):
        raise ActionError("Brand, contact (of that brand) and campaign must exist.")
    ts = pd.to_datetime(occurred_date).strftime("%Y-%m-%d") + " 12:00:00"
    with conn:
        iid = _next_id(conn, "interactions", "interaction_id", "SI-APP-", 4)
        origin_iid = None
        if event_type in config.ROOT_EVENTS:
            attempt_id = _next_id(conn, "interactions", "attempt_id", "SA-APP-", 4)
        else:
            if not attempt_id:
                r = conn.execute("""SELECT attempt_id, interaction_id FROM interactions WHERE contact_id=? AND origin_interaction_id IS NULL
                                    AND occurred_at<=? ORDER BY occurred_at DESC LIMIT 1""", (contact_id, ts)).fetchone()
                if not r:
                    raise ActionError("A reply/meeting needs an earlier outreach, intro or inbound for this contact.")
                attempt_id, origin_iid = r["attempt_id"], r["interaction_id"]
            else:
                r = conn.execute("SELECT interaction_id FROM interactions WHERE attempt_id=? AND origin_interaction_id IS NULL",
                                 (attempt_id,)).fetchone()
                origin_iid = r["interaction_id"] if r else None
        conn.execute(
            """INSERT INTO interactions (brand_name, contact_name, campaign_name, channel, event_type, outcome, summary,
               occurred_at, interaction_id, attempt_id, origin_interaction_id, brand_id, contact_id, sponsor_campaign_id,
               owner_id, origin, recorded_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (b["brand_name"], ct["contact_name"], c["campaign_name"], c["channel"], event_type, outcome,
             summary or "Logged in Growth Center", ts, iid, attempt_id, origin_iid, brand_id, contact_id,
             sponsor_campaign_id, c["owner_id"], "app_edit", now_str()))
        _audit(conn, "log_interaction", "interaction", iid, {"brand": b["brand_name"], "event": event_type, "outcome": outcome}, actor)
        bump_version(conn)
    return iid


# ------------------------------------------------------------- cash
def record_payment(conn, invoice_id: str, amount_inr: float, received_date: date | str, method: str = "bank transfer",
                   reference: str = "", actor: str = "user") -> str:
    inv = conn.execute("SELECT * FROM invoices WHERE invoice_id=?", (invoice_id,)).fetchone()
    if not inv:
        raise ActionError(f"No invoice {invoice_id}")
    if inv["void_at"]:
        raise ActionError("Invoice is void.")
    paid = conn.execute("SELECT COALESCE(SUM(amount_inr),0) FROM payments WHERE invoice_id=?", (invoice_id,)).fetchone()[0]
    amount = float(amount_inr)
    if amount <= 0 or amount > inv["amount_inr"] - paid + 0.5:
        raise ActionError(f"Amount must be between 1 and outstanding Rs {inv['amount_inr'] - paid:,.0f}")
    ts = pd.to_datetime(received_date).strftime("%Y-%m-%d") + " 15:00:00"
    with conn:
        pid = _next_id(conn, "payments", "payment_id", "PAY")
        conn.execute("INSERT INTO payments VALUES (?,?,?,?,?,?,?,?,?,?)",
                     (pid, invoice_id, inv["opportunity_id"], inv["brand_id"], amount, ts, method, reference,
                      "app_edit", now_str()))
        _audit(conn, "record_payment", "payment", pid, {"invoice_id": invoice_id, "amount": amount}, actor)
        bump_version(conn)
    return pid


# ------------------------------------------------------ plans & initiatives
def update_campaign_plan(conn, sponsor_campaign_id: str, actor: str = "user", **fields) -> None:
    allowed = {"status", "budget_inr", "spent_inr", "weekly_hours", "notes"}
    if set(fields) - allowed:
        raise ActionError(f"Allowed fields: {allowed}")
    if "status" in fields and fields["status"] not in ("active", "paused", "stopped", "scaling"):
        raise ActionError("Status must be active, scaling, paused or stopped")
    row = conn.execute("SELECT * FROM campaign_plans WHERE sponsor_campaign_id=?", (sponsor_campaign_id,)).fetchone()
    if not row:
        raise ActionError(f"No campaign {sponsor_campaign_id}")
    changes = {k: v for k, v in fields.items() if row[k] != v}
    if not changes:
        return
    with conn:
        conn.execute(f"UPDATE campaign_plans SET {', '.join(f'{k}=?' for k in changes)}, origin='app_edit', updated_at=? WHERE sponsor_campaign_id=?",
                     list(changes.values()) + [now_str(), sponsor_campaign_id])
        _audit(conn, "update_campaign_plan", "campaign", sponsor_campaign_id,
               {k: {"from": row[k], "to": v} for k, v in changes.items()}, actor)
        bump_version(conn)


def update_initiative(conn, initiative_id: str, actor: str = "user", **fields) -> None:
    allowed = {"status", "decision_note", "budget_inr", "spent_inr", "owner_id", "scale_threshold", "stop_threshold"}
    if set(fields) - allowed:
        raise ActionError(f"Allowed fields: {allowed}")
    if "status" in fields and fields["status"] not in ("scale", "continue", "change", "stop", "not_started"):
        raise ActionError("Status must be scale, continue, change, stop or not_started")
    row = conn.execute("SELECT * FROM initiatives WHERE initiative_id=?", (initiative_id,)).fetchone()
    if not row:
        raise ActionError(f"No initiative {initiative_id}")
    changes = {k: v for k, v in fields.items() if row[k] != v}
    if not changes:
        return
    with conn:
        conn.execute(f"UPDATE initiatives SET {', '.join(f'{k}=?' for k in changes)}, updated_at=? WHERE initiative_id=?",
                     list(changes.values()) + [now_str(), initiative_id])
        _audit(conn, "update_initiative", "initiative", initiative_id,
               {k: {"from": row[k], "to": v} for k, v in changes.items()}, actor)
        bump_version(conn)


def update_plan_target(conn, key: str, value: float, actor: str = "user") -> None:
    row = conn.execute("SELECT * FROM plan_targets WHERE key=?", (key,)).fetchone()
    if not row:
        raise ActionError(f"No plan target {key}")
    with conn:
        conn.execute("UPDATE plan_targets SET value=?, origin='app_edit', updated_at=? WHERE key=?", (float(value), now_str(), key))
        _audit(conn, "update_plan_target", "plan_target", key, {"from": row["value"], "to": value}, actor)
        bump_version(conn)
