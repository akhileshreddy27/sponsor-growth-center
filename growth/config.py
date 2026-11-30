"""Central configuration: paths, business vocabulary and the thresholds the
dashboard and the AI analyst both use. Keeping them in one place means a
threshold change shows up everywhere (UI verdicts, alerts and chatbot answers).
"""
from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
SOURCE_XLSX = DATA_DIR / "source" / "campusfest_sponsor_dataset.xlsx"
DB_PATH = Path(os.environ.get("GROWTH_DB_PATH", DATA_DIR / "growth_center.db"))

# Festival framing used in the strategy (the source event is fictional).
FEST_CITY = "Bengaluru"

# --------------------------------------------------------------------------
# Stage vocabulary (from the source field guide)
# --------------------------------------------------------------------------
OPP_STAGES = [
    "prospecting",
    "contacted",
    "proposal_sent",
    "negotiating",
    "partner_confirmed",
    "lost",
    "withdrawn",
]
OPEN_STAGES = ["prospecting", "contacted", "proposal_sent", "negotiating"]
CLOSED_STAGES = ["partner_confirmed", "lost", "withdrawn"]
STAGE_RANK = {s: i for i, s in enumerate(OPEN_STAGES + ["partner_confirmed"])}

QUAL_STATUSES = ["unreviewed", "engaged", "qualified", "unqualified", "dormant"]

INTERACTION_EVENTS = [
    "outreach_sent",
    "delivered",
    "replied",
    "meeting_booked",
    "meeting_held",
    "opt_out",
    "introduction_received",
    "web_inbound",
]
ROOT_EVENTS = ["outreach_sent", "introduction_received", "web_inbound"]
OUTCOMES_BY_EVENT = {
    "outreach_sent": ["sent"],
    "delivered": ["delivered"],
    "replied": ["positive", "neutral", "not_interested", "wrong_contact"],
    "meeting_booked": ["scheduled"],
    "meeting_held": ["attended"],
    "opt_out": ["do_not_contact"],
    "introduction_received": ["introduced"],
    "web_inbound": ["interest_submitted"],
}

TASK_STATUSES = ["todo", "in_progress", "blocked", "done"]
TASK_PRIORITIES = ["high", "medium", "low"]

# --------------------------------------------------------------------------
# Decision thresholds (documented in README -> "Decision rules")
# --------------------------------------------------------------------------
STALE_DEAL_DAYS = 10            # open deal with no stage change for this long
                                # (evidence: no confirmed deal ever sat > 5 days in one stage)
STALLED_WIN_FACTOR = 0.15       # P(win) multiplier for stalled deals (assumption)
FOLLOW_UP_GAP_DAYS = 5          # positive reply with no meeting booked after this
QUAL_REVIEW_GAP_DAYS = 7        # engaged brand not yet qualified/unqualified
INVOICE_GRACE_DAYS = 0          # unpaid after due date -> overdue

# Campaign verdict rules (evaluated in analytics.campaign_verdict)
VERDICT_RULES = {
    "min_touched_for_verdict": 8,      # below this the sample is too small
    "scale_min_win_rate": 0.35,        # confirmed / touched brands
    "fix_min_qualified_rate": 0.15,    # qualifies brands but does not close
    "stop_max_positive_rate": 0.10,    # positive-reply brands / touched brands
    "stop_min_touched": 30,
}

# Forecast model assumptions (documented, editable here)
STAGE_PRIOR_WIN = {             # prior P(win | current stage) before data
    "prospecting": 0.10,
    "contacted": 0.20,
    "proposal_sent": 0.40,
    "negotiating": 0.60,
}
FORECAST_SMOOTHING_K = 3        # weight of the prior vs observed outcomes
TYPICAL_DAYS_TO_CLOSE = 10      # median created -> confirmed in source data
SIM_COLLECTION_PROBABILITY = 0.80   # chance an invoice due pre-event is paid pre-event
NEW_DEAL_ADVANCE_SHARE = 0.50       # share of a newly signed cash deal paid in advance

# --------------------------------------------------------------------------
# AI analyst configuration
# --------------------------------------------------------------------------
def _load_dotenv() -> dict:
    """Minimal .env reader (KEY=VALUE lines) so no extra dependency is needed."""
    out: dict = {}
    path = ROOT / ".env"
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            v = v.split(" #", 1)[0].strip().strip('"').strip("'")
            if v:
                out[k.strip()] = v
    return out


def ai_settings() -> dict:
    """Read provider settings from env / .env / Streamlit secrets at call time."""
    dotenv = _load_dotenv()
    secrets = {}
    try:  # Streamlit secrets are optional
        import streamlit as st

        secrets = dict(st.secrets) if hasattr(st, "secrets") else {}
    except Exception:  # noqa: BLE001 - secrets file absent is fine
        secrets = {}

    def get(key: str, default: str = "") -> str:
        return str(os.environ.get(key) or dotenv.get(key) or secrets.get(key, default) or default)

    provider = get("AI_PROVIDER", "").lower()
    gemini_key = get("GEMINI_API_KEY") or get("GOOGLE_API_KEY")
    anthropic_key = get("ANTHROPIC_API_KEY")
    compat_key = get("OPENAI_COMPAT_API_KEY")
    if not provider:
        provider = "gemini" if gemini_key else ("anthropic" if anthropic_key else ("openai_compat" if compat_key else "none"))
    return {
        "provider": provider,
        "gemini_key": gemini_key,
        "gemini_model": get("GEMINI_MODEL", ""),  # empty -> auto-discover newest Flash model
        "anthropic_key": anthropic_key,
        "anthropic_model": get("ANTHROPIC_MODEL", "claude-opus-5-5"),
        "compat_key": compat_key,
        "compat_base_url": get("OPENAI_COMPAT_BASE_URL", ""),
        "compat_model": get("OPENAI_COMPAT_MODEL", ""),
    }
