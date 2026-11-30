"""SQLite persistence layer.

* Source tables hold the provided CampusFest sponsor workbook, de-duplicated by
  stable ID exactly as the dataset's Read-me instructs.
* App tables (tasks, initiatives, campaign plans, invoices, payments, audit log)
  hold execution data. Rows that are simulated or assumed are tagged in an
  `origin` column so the UI and the AI analyst can always tell evidence from
  assumption.
* Every user edit is appended (new history versions) rather than overwriting
  source rows, so as-of snapshots stay correct and nothing leaks backwards.
"""
from __future__ import annotations

import hashlib
import json
import random
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pandas as pd

from . import config

TS_FMT = "%Y-%m-%d %H:%M:%S"

# workbook sheet -> (table name, stable id column)
SHEETS = {
    "Event": ("src_event", None),
    "Targets": ("src_targets", None),
    "Brands": ("brands", "brand_id"),
    "Sponsor contacts": ("contacts", "contact_id"),
    "Sponsor campaigns": ("sponsor_campaigns", "sponsor_campaign_id"),
    "Sponsor interactions": ("interactions", "interaction_id"),
    "Brand qualification": ("qualification_history", "history_id"),
    "Partner opportunities": ("opportunities", "opportunity_id"),
    "Opportunity history": ("opportunity_history", "history_id"),
    "Sponsor activations": ("activations", "activation_id"),
}
SOURCE_TABLES = [t for t, _ in SHEETS.values()]
VERSIONED_TABLES = {"interactions", "qualification_history", "opportunity_history"}

APP_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS team (
    owner_id TEXT PRIMARY KEY, owner_name TEXT, role TEXT,
    weekly_capacity_hours REAL, origin TEXT);
CREATE TABLE IF NOT EXISTS campaign_plans (
    sponsor_campaign_id TEXT PRIMARY KEY, status TEXT, budget_inr REAL,
    spent_inr REAL, weekly_hours REAL, notes TEXT, origin TEXT, updated_at TEXT);
CREATE TABLE IF NOT EXISTS plan_targets (
    key TEXT PRIMARY KEY, label TEXT, value REAL, unit TEXT, origin TEXT,
    note TEXT, updated_at TEXT);
CREATE TABLE IF NOT EXISTS invoices (
    invoice_id TEXT PRIMARY KEY, opportunity_id TEXT, brand_id TEXT,
    brand_name TEXT, installment TEXT, terms TEXT, amount_inr REAL,
    issued_at TEXT, due_at TEXT, void_at TEXT, origin TEXT, recorded_at TEXT);
CREATE TABLE IF NOT EXISTS payments (
    payment_id TEXT PRIMARY KEY, invoice_id TEXT, opportunity_id TEXT,
    brand_id TEXT, amount_inr REAL, received_at TEXT, method TEXT,
    reference TEXT, origin TEXT, recorded_at TEXT);
CREATE TABLE IF NOT EXISTS initiatives (
    initiative_id TEXT PRIMARY KEY, rank INTEGER, name TEXT, concept TEXT,
    why_it_works TEXT, owner_id TEXT, budget_inr REAL, spent_inr REAL,
    start_date TEXT, end_date TEXT, expected_cash_base_inr REAL,
    expected_cash_stretch_inr REAL, primary_kpi TEXT, kpi_metric TEXT,
    scale_threshold REAL, stop_threshold REAL, threshold_note TEXT,
    linked_campaign_ids TEXT, status TEXT, decision_note TEXT,
    origin TEXT, updated_at TEXT);
CREATE TABLE IF NOT EXISTS tasks (
    task_id TEXT PRIMARY KEY, title TEXT, description TEXT, owner_id TEXT,
    due_date TEXT, status TEXT, priority TEXT, related_type TEXT,
    related_id TEXT, initiative_id TEXT, source TEXT, created_at TEXT,
    updated_at TEXT, completed_at TEXT);
CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT, actor TEXT, action TEXT,
    entity_type TEXT, entity_id TEXT, details TEXT);
"""


# --------------------------------------------------------------------------
# connection helpers
# --------------------------------------------------------------------------
def connect(path: Path | str | None = None) -> sqlite3.Connection:
    path = Path(path or config.DB_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, check_same_thread=False, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=OFF")
    return conn


def now_str() -> str:
    return datetime.now().strftime(TS_FMT)


def get_meta(conn: sqlite3.Connection, key: str, default: Any = None) -> Any:
    row = conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    if row is None:
        return default
    try:
        return json.loads(row["value"])
    except (TypeError, json.JSONDecodeError):
        return row["value"]


def set_meta(conn: sqlite3.Connection, key: str, value: Any) -> None:
    conn.execute(
        "INSERT INTO meta(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, json.dumps(value, default=str)),
    )


def bump_version(conn: sqlite3.Connection) -> int:
    v = int(get_meta(conn, "data_version", 0)) + 1
    set_meta(conn, "data_version", v)
    return v


def data_version(conn: sqlite3.Connection) -> int:
    try:
        return int(get_meta(conn, "data_version", 0))
    except sqlite3.OperationalError:
        return 0


def is_seeded(conn: sqlite3.Connection) -> bool:
    try:
        return bool(get_meta(conn, "seeded_at"))
    except sqlite3.OperationalError:
        return False


# --------------------------------------------------------------------------
# workbook loading + cleaning
# --------------------------------------------------------------------------
def _fmt_dt(series: pd.Series) -> pd.Series:
    s = pd.to_datetime(series, errors="coerce")
    return s.dt.strftime(TS_FMT).where(s.notna(), None)


def load_workbook(path: Path | str) -> tuple[dict[str, pd.DataFrame], list[dict]]:
    """Read the sponsor workbook, dedupe by stable ID and return tables plus a
    data-quality report. Raises ValueError on a structurally wrong file."""
    xl = pd.read_excel(path, sheet_name=None)
    missing = [s for s in SHEETS if s not in xl]
    if missing:
        raise ValueError(f"Workbook is missing sheets: {', '.join(missing)}")

    tables: dict[str, pd.DataFrame] = {}
    report: list[dict] = []
    for sheet, (table, id_col) in SHEETS.items():
        df = xl[sheet].copy()
        df.columns = [str(c).strip() for c in df.columns]
        raw = len(df)
        exact_dupes = int(df.duplicated().sum())
        df = df.drop_duplicates()
        conflicting = 0
        if id_col:
            if id_col not in df.columns:
                raise ValueError(f"Sheet '{sheet}' has no '{id_col}' column")
            df = df[df[id_col].notna()]
            conflicting = int(df[id_col].duplicated().sum())
            df = df.drop_duplicates(subset=[id_col], keep="first")
        for col in df.columns:
            if col.endswith("_at") or col in ("history_start", "history_end"):
                df[col] = _fmt_dt(df[col])
        # numeric clean-up
        for col in ("proposed_value_inr", "confirmed_value_inr", "qualified_brands_goal",
                    "confirmed_partnerships_goal"):
            if col in df.columns:
                df[col] = pd.to_numeric(df[col], errors="coerce").fillna(0).astype(float)
        df = df.astype(object).where(pd.notna(df), None)
        tables[table] = df.reset_index(drop=True)
        report.append({
            "sheet": sheet, "table": table, "raw_rows": raw,
            "exact_duplicates_removed": exact_dupes,
            "conflicting_id_duplicates_removed": conflicting,
            "rows_kept": len(df),
        })
    return tables, report


def _write_source(conn: sqlite3.Connection, tables: dict[str, pd.DataFrame]) -> None:
    for table, df in tables.items():
        df = df.copy()
        if table not in ("src_event", "src_targets"):
            df["origin"] = "source"
        if table in VERSIONED_TABLES:
            df["recorded_at"] = None
        if table == "opportunity_history":
            df["note"] = None
        conn.execute(f'DROP TABLE IF EXISTS "{table}"')
        df.to_sql(table, conn, index=False)
    idx = [
        ("interactions", "brand_id"), ("interactions", "occurred_at"),
        ("qualification_history", "brand_id"), ("opportunity_history", "opportunity_id"),
        ("opportunities", "brand_id"), ("contacts", "brand_id"),
    ]
    for t, c in idx:
        conn.execute(f'CREATE INDEX IF NOT EXISTS ix_{t}_{c} ON "{t}"("{c}")')


# --------------------------------------------------------------------------
# simulated / assumed layers
# --------------------------------------------------------------------------
def _rng(key: str) -> random.Random:
    return random.Random(int(hashlib.sha256(key.encode()).hexdigest()[:12], 16))


def _seed_team(conn: sqlite3.Connection) -> None:
    owners: dict[str, str] = {}
    for q in (
        "SELECT owner_id, owner_name FROM brands",
        "SELECT owner_id, owner_name FROM sponsor_campaigns",
        "SELECT owner_id, owner_name FROM opportunity_history",
    ):
        for r in conn.execute(q):
            if r["owner_id"]:
                owners[r["owner_id"]] = r["owner_name"]
    roles = {  # assumption: roles inferred from what each owner holds in the data
        "T01": "Partnerships lead - warm intros & LinkedIn",
        "T02": "Outreach & inbound coordinator",
        "T03": "Deal manager",
        "T05": "Creator & community partnerships",
    }
    conn.execute("DELETE FROM team")
    conn.execute(
        "INSERT INTO team VALUES (?,?,?,?,?)",
        ("T00", "A. Akhilesh Reddy", "Growth APM (campaign owner)", 20, "assumption"),
    )
    for oid, name in sorted(owners.items()):
        conn.execute(
            "INSERT INTO team VALUES (?,?,?,?,?)",
            (oid, name, roles.get(oid, "Sponsorship team member"), 15, "assumption"),
        )


CAMPAIGN_PLAN_ASSUMPTIONS = {
    # id: (budget, spent, weekly hours, note)
    "SC01": (30000, 26000, 12, "Email tool + bought contact list (assumed)"),
    "SC02": (15000, 9000, 4, "Alumni meet-ups & thank-you gifts (assumed)"),
    "SC03": (25000, 21000, 8, "LinkedIn Sales Navigator seats (assumed)"),
    "SC04": (20000, 14000, 3, "Partner landing page + media kit design (assumed)"),
    "SC05": (40000, 32000, 6, "Creator referral fees (assumed)"),
    "SC06": (8000, 5000, 4, "CRM clean-up / revival sequences (assumed)"),
}


def _seed_campaign_plans(conn: sqlite3.Connection) -> None:
    conn.execute("DELETE FROM campaign_plans")
    for r in conn.execute("SELECT sponsor_campaign_id FROM sponsor_campaigns").fetchall():
        cid = r["sponsor_campaign_id"]
        b, s, h, note = CAMPAIGN_PLAN_ASSUMPTIONS.get(cid, (0, 0, 0, "No plan recorded"))
        conn.execute(
            "INSERT INTO campaign_plans VALUES (?,?,?,?,?,?,?,?)",
            (cid, "active", b, s, h, note, "assumption", now_str()),
        )


def _seed_plan_targets(conn: sqlite3.Connection) -> None:
    conn.execute("DELETE FROM plan_targets")
    rows = [
        ("cash_collected_goal_inr", "Cash collected before festival (goal)", 2_200_000, "INR",
         "Derived assumption: source goal of 28 confirmed partnerships x Rs 93k average confirmed deal x 85% cash share = ~Rs 22L."),
        ("cash_collected_stretch_inr", "Cash collected before festival (stretch)", 2_600_000, "INR",
         "Assumption: goal + ~20% from advance-payment terms and upsells."),
        ("min_cash_share", "Minimum cash share of confirmed value", 0.85, "ratio",
         "Policy: in-kind deals only when they replace a budgeted cost."),
    ]
    for k, label, v, unit, note in rows:
        conn.execute("INSERT INTO plan_targets VALUES (?,?,?,?,?,?,?)",
                     (k, label, v, unit, "assumption", note, now_str()))


def _seed_invoices_and_payments(conn: sqlite3.Connection) -> None:
    """SIMULATED cash layer. The source data says confirmed value is *not* proof
    of bank receipt, so collection is simulated deterministically from each
    confirmed cash deal using common college-fest payment terms."""
    conn.execute("DELETE FROM invoices")
    conn.execute("DELETE FROM payments")
    hist = pd.read_sql("SELECT * FROM opportunity_history", conn, parse_dates=["effective_at"])
    opps = pd.read_sql("SELECT * FROM opportunities", conn)
    ev = conn.execute("SELECT * FROM src_event").fetchone()
    event_start = datetime.strptime(ev["event_starts_at"], TS_FMT)
    history_end = datetime.strptime(ev["history_end"], TS_FMT).replace(hour=23, minute=59, second=59)

    inv_n = pay_n = 0
    hist = hist.sort_values(["opportunity_id", "effective_at"])
    for opp_id, h in hist.groupby("opportunity_id"):
        conf = h[h["stage"] == "partner_confirmed"]
        if conf.empty:
            continue
        o = opps[opps["opportunity_id"] == opp_id].iloc[0]
        if o["support_type"] != "cash":
            continue
        first_conf = conf.iloc[0]
        confirm_at = first_conf["effective_at"].to_pydatetime()
        value = float(first_conf["confirmed_value_inr"] or first_conf["proposed_value_inr"])
        later = h[h["effective_at"] > confirm_at]
        void_at = None
        if not later.empty and later.iloc[-1]["stage"] in ("lost", "withdrawn"):
            void_at = later.iloc[-1]["effective_at"].to_pydatetime()
        r = _rng(opp_id)
        issued = (confirm_at + timedelta(days=2)).replace(hour=10, minute=0, second=0)
        roll = r.random()
        if roll < 0.45:
            terms = "50% advance / 50% before event"
            plan = [("advance", 0.5, issued + timedelta(days=10)),
                    ("balance", 0.5, event_start - timedelta(days=4))]
        elif roll < 0.75:
            terms = "100% advance, net 15"
            plan = [("full", 1.0, issued + timedelta(days=15))]
        else:
            terms = "100% net 30 after event"
            plan = [("full", 1.0, event_start + timedelta(days=31))]
        for installment, share, due in plan:
            inv_n += 1
            inv_id = f"INV{inv_n:03d}"
            amount = round(value * share)
            due = due.replace(hour=18, minute=0, second=0)
            conn.execute(
                "INSERT INTO invoices VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (inv_id, opp_id, o["brand_id"], o["brand_name"], installment, terms, amount,
                 issued.strftime(TS_FMT), due.strftime(TS_FMT),
                 void_at.strftime(TS_FMT) if void_at else None, "simulated", None),
            )
            if void_at is not None:
                continue
            lag = r.choice([-6, -4, -2, -1, 0, 1, 3, 6, 12, None])
            if lag is None:
                continue  # never paid within the record window
            received = max(due + timedelta(days=lag), issued + timedelta(days=1))
            received = received.replace(hour=15, minute=0, second=0)
            if received > history_end:
                continue  # beyond the data window -> still outstanding
            pay_n += 1
            conn.execute(
                "INSERT INTO payments VALUES (?,?,?,?,?,?,?,?,?,?)",
                (f"PAY{pay_n:03d}", inv_id, opp_id, o["brand_id"], amount,
                 received.strftime(TS_FMT), r.choice(["bank transfer", "UPI", "cheque"]),
                 f"SIM-{inv_id}", "simulated", None),
            )


INITIATIVES = [
    dict(
        initiative_id="I1", rank=1, name="Cash-collection discipline",
        concept="50% advance on signing, balance invoiced 7 days pre-fest, payment link + owner reminders, deliverables unlocked on payment; post-event terms only by exception.",
        why_it_works="Confirmed value is not cash. In the 2025 replay only 65.5% of confirmed cash landed before the fest (simulated); post-event terms push cash past the deadline. Near-zero cost, applies to every deal.",
        owner_id="T03", budget_inr=5000, spent_inr=0, start_date="2025-01-20", end_date="2025-04-11",
        expected_cash_base_inr=480000, expected_cash_stretch_inr=1230000,
        primary_kpi="Collection rate (collected / confirmed cash)", kpi_metric="collection_rate",
        scale_threshold=0.80, stop_threshold=0.50,
        threshold_note="On track if >= 80% of confirmed cash is collected by D-1; at < 50% escalate, hold deliverables and stop offering post-event terms.",
        linked_campaign_ids="", status="scale", decision_note="Rank 1: highest expected cash per team-hour (score 10.8k).",
    ),
    dict(
        initiative_id="I2", rank=2, name="Warm-intro engine (alumni, faculty, recruiters)",
        concept="Ask 40 alumni, placement-cell recruiters and faculty for one named intro each into Bengaluru D2C/startup brands; intros routed to the partnerships lead within 24h.",
        why_it_works="Warm Partner Introductions converted 8/8 touched brands (Rs 7.85L; 95% lower bound 69%) in the source data - best channel by every metric.",
        owner_id="T01", budget_inr=15000, spent_inr=0, start_date="2025-01-20", end_date="2025-03-25",
        expected_cash_base_inr=650000, expected_cash_stretch_inr=1110000,
        primary_kpi="Intro -> qualified rate", kpi_metric="qualified_rate:SC02",
        scale_threshold=0.60, stop_threshold=0.30,
        threshold_note="Scale (recruit more introducers) if >= 60% of intros qualify within 10 days; below 30% re-brief introducers on fit criteria.",
        linked_campaign_ids="SC02", status="scale", decision_note="Rank 2: proven channel; capacity-limited, so add introducers.",
    ),
    dict(
        initiative_id="I3", rank=3, name="Renew & upsell 2025 partners",
        concept="Personal renewal pitch to every confirmed 2025 partner with a results recap and tiered upsell packages, opened 10 weeks before the fest.",
        why_it_works="Warmest list possible: 24 brands already said yes; warm paths close at 41-100% vs 0% for cold outreach. Renewal rate itself is an assumption (no renewal data).",
        owner_id="T01", budget_inr=15000, spent_inr=0, start_date="2025-01-20", end_date="2025-03-10",
        expected_cash_base_inr=670000, expected_cash_stretch_inr=990000,
        primary_kpi="Warm-channel win rate (proxy until renewals start)", kpi_metric="win_rate:SC02,SC04,SC05",
        scale_threshold=0.45, stop_threshold=0.20,
        threshold_note="Scale (add upsell tiers) if win rate >= 45% after 8 pitches; 20-45% change the pitch; < 20% stop chasing non-responders after 2 follow-ups.",
        linked_campaign_ids="SC02", status="scale", decision_note="Rank 3: biggest single cash pool; confidence lower (renewal rate assumed).",
    ),
    dict(
        initiative_id="I4", rank=4, name="Creator & community referral network",
        concept="Bengaluru creator collectives and startup communities refer brands they already work with; referral fee paid only on collected cash.",
        why_it_works="Creator Network Referrals: 19 brands touched -> 15 qualified -> 9 confirmed (Rs 7.85L) in source data.",
        owner_id="T05", budget_inr=40000, spent_inr=0, start_date="2025-02-01", end_date="2025-03-31",
        expected_cash_base_inr=420000, expected_cash_stretch_inr=640000,
        primary_kpi="Referral -> confirmed win rate", kpi_metric="win_rate:SC05",
        scale_threshold=0.40, stop_threshold=0.15,
        threshold_note="Scale if win rate >= 40% after 10 referrals; below 15% drop referral partners with no closes.",
        linked_campaign_ids="SC05", status="continue", decision_note="Rank 4: pay on collected cash to protect budget.",
    ),
    dict(
        initiative_id="I5", rank=5, name="Inbound partner page + 30-brand ABM pilot",
        concept="Public partner page with verified 2025 footfall and tiered packages, promoted in Bengaluru startup/D2C circles; mass cold email replaced by a capped 30-brand account-based pilot.",
        why_it_works="Partner Interest Form: 17 brands -> 13 qualified -> 7 confirmed. Mass cold email: 91 brands -> 0 confirmed (95% upper bound 3.3%), so outbound is only re-tested small.",
        owner_id="T02", budget_inr=25000, spent_inr=0, start_date="2025-02-01", end_date="2025-04-05",
        expected_cash_base_inr=420000, expected_cash_stretch_inr=560000,
        primary_kpi="Positive-reply rate on inbound + ABM brands", kpi_metric="positive_rate:SC04,SC01",
        scale_threshold=0.30, stop_threshold=0.10,
        threshold_note="Stop the ABM pilot if positive-reply rate < 10% after 2 weeks; scale page promotion if inbound >= 30% positive.",
        linked_campaign_ids="SC04,SC01", status="change", decision_note="Rank 5: lowest confidence; cold email cut to a capped pilot.",
    ),
]


def _seed_initiatives(conn: sqlite3.Connection) -> None:
    conn.execute("DELETE FROM initiatives")
    cols = [r[1] for r in conn.execute("PRAGMA table_info(initiatives)")]
    for ini in INITIATIVES:
        row = {**ini, "origin": "plan", "updated_at": now_str()}
        conn.execute(
            f"INSERT INTO initiatives ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
            [row.get(c) for c in cols],
        )


SEED_TASKS = [
    # title, description, owner, due, status, priority, related_type, related_id, initiative
    ("Send renewal recap deck to 2025 partners", "Results recap + tiered upsell package to every confirmed partner.", "T01", "2025-03-21", "in_progress", "high", "initiative", "I3", "I3"),
    ("Collect 10 alumni intros for Bengaluru D2C brands", "One named intro per alumnus; log each as introduction_received.", "T01", "2025-03-25", "todo", "high", "campaign", "SC02", "I2"),
    ("Chase overdue advance invoices", "Call finance contacts for every overdue advance; share payment link.", "T03", "2025-03-28", "todo", "high", "initiative", "I1", "I1"),
    ("Cap Brand Discovery Email at 30 hand-picked brands", "Pause bulk sends; build ABM list with decision makers.", "T02", "2025-03-18", "done", "medium", "campaign", "SC01", "I5"),
    ("Brief creator partners on sponsor fit criteria", "Share the qualification brief so referrals match the partnership brief.", "T05", "2025-03-20", "todo", "medium", "campaign", "SC05", "I4"),
]


def _seed_tasks(conn: sqlite3.Connection) -> None:
    conn.execute("DELETE FROM tasks")
    for i, t in enumerate(SEED_TASKS, start=1):
        title, desc, owner, due, status, prio, rtype, rid, ini = t
        created = "2025-03-15 10:00:00"
        conn.execute(
            "INSERT INTO tasks VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (f"TSK{i:03d}", title, desc, owner, due, status, prio, rtype, rid, ini,
             "seed (simulated)", created, created, "2025-03-17 18:00:00" if status == "done" else None),
        )


# --------------------------------------------------------------------------
# public API
# --------------------------------------------------------------------------
def seed(conn: sqlite3.Connection, xlsx: Path | str | None = None, *, keep_app_data: bool = False) -> list[dict]:
    """(Re)build the database from a workbook. Returns the data-quality report."""
    tables, report = load_workbook(xlsx or config.SOURCE_XLSX)
    with conn:
        conn.executescript(APP_SCHEMA)
        _write_source(conn, tables)
        _seed_team(conn)
        _seed_campaign_plans(conn)
        if not keep_app_data:
            _seed_plan_targets(conn)
            _seed_initiatives(conn)
            _seed_tasks(conn)
            conn.execute("DELETE FROM audit_log")
        _seed_invoices_and_payments(conn)
        set_meta(conn, "quality_report", report)
        set_meta(conn, "seeded_at", now_str())
        set_meta(conn, "source_file", Path(xlsx or config.SOURCE_XLSX).name)
        bump_version(conn)
        conn.execute(
            "INSERT INTO audit_log(at, actor, action, entity_type, entity_id, details) VALUES (?,?,?,?,?,?)",
            (now_str(), "system", "seed_database", "database", "-",
             json.dumps({"source_file": Path(xlsx or config.SOURCE_XLSX).name, "report": report})),
        )
    return report


def ensure_db(path: Path | str | None = None) -> sqlite3.Connection:
    conn = connect(path)
    if not is_seeded(conn):
        seed(conn)
    return conn


def read_table(conn: sqlite3.Connection, table: str) -> pd.DataFrame:
    return pd.read_sql(f'SELECT * FROM "{table}"', conn)
