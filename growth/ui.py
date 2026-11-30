"""Shared Streamlit helpers: connection, as-of date, formatting, badges."""
from __future__ import annotations

from datetime import date

import pandas as pd
import streamlit as st

from . import db, service

PALETTE = {
    "primary": "#2F5BEA", "good": "#1E9E6A", "warn": "#E39B1B", "bad": "#D64545",
    "muted": "#8A93A6", "ink": "#1B2333", "soft": "#EEF2FD",
}
VERDICT_COLORS = {"Scale": PALETTE["good"], "Keep": PALETTE["primary"], "Fix conversion": PALETTE["warn"],
                  "Stop / shrink": PALETTE["bad"], "Too early": PALETTE["muted"],
                  "Continue & iterate": PALETTE["primary"], "Stop / change": PALETTE["bad"], "No data": PALETTE["muted"]}


@st.cache_resource
def get_conn():
    return db.ensure_db()


def conn():
    return get_conn()


def ds():
    return service.dataset(conn())


def as_of() -> date:
    return st.session_state.get("as_of") or ds().history_end


def snap():
    return service.snapshot(conn(), as_of())


def sidebar_controls() -> None:
    d = ds()
    lo = d.history_start
    hi = max(d.latest_activity_date(), d.history_end)
    if "as_of" not in st.session_state:
        st.session_state["as_of"] = d.history_end
    with st.sidebar:
        st.markdown("### As-of date")
        presets = {
            "End of records (20 Apr)": d.history_end,
            "Festival eve (11 Apr)": (pd.Timestamp(d.event_start) - pd.Timedelta(days=1)).date(),
            "Revised plan (15 Mar)": date(2025, 3, 15),
            "Mid-campaign (1 Mar)": date(2025, 3, 1),
        }
        cols = st.columns(2)
        for i, (label, val) in enumerate(presets.items()):
            if cols[i % 2].button(label.split(" (")[0], key=f"preset_{i}", width="stretch",
                                  help=label):
                st.session_state["as_of"] = val
                st.session_state["as_of_picker"] = val
        if "as_of_picker" not in st.session_state:
            st.session_state["as_of_picker"] = st.session_state["as_of"]
        st.date_input("Snapshot at end of day (IST)", min_value=lo, max_value=hi, key="as_of_picker",
                      on_change=lambda: st.session_state.update(as_of=st.session_state["as_of_picker"]))
        st.caption("Every number is computed as of this date: later replies, stage changes or payments "
                   "are never visible in earlier snapshots.")
        st.divider()
        st.caption(f"Data version **{d.version}** · records {d.history_start:%d %b} – {d.history_end:%d %b %Y} · "
                   f"fest {d.event_start:%d %b %Y}")
        st.caption("Legend: **SOURCE** = provided dataset · **SIM** = simulated · **ASSUMP** = planning assumption")


def inr(v, short: bool = True) -> str:
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return "–"
    v = float(v)
    if short:
        if abs(v) >= 1e7:
            return f"₹{v / 1e7:.2f} Cr"
        if abs(v) >= 1e5:
            return f"₹{v / 1e5:.2f} L"
        if abs(v) >= 1e3:
            return f"₹{v / 1e3:.0f}k"
    return f"₹{v:,.0f}"


def pct(v) -> str:
    return "–" if v is None or pd.isna(v) else f"{float(v) * 100:.0f}%"


def badge(text: str, color: str) -> str:
    return (f"<span style='background:{color}1A;color:{color};border:1px solid {color}55;"
            f"padding:2px 8px;border-radius:999px;font-size:0.78rem;font-weight:600'>{text}</span>")


def origin_tag(kind: str) -> str:
    c = {"SOURCE": PALETTE["primary"], "SIM": PALETTE["warn"], "ASSUMP": PALETTE["muted"], "PLAN": PALETTE["good"]}[kind]
    return badge(kind, c)


def status_color(status: str) -> str:
    s = (status or "").lower()
    if s in ("achieved", "on pace", "on track (projected)"):
        return PALETTE["good"]
    if s == "at risk":
        return PALETTE["warn"]
    if s == "behind":
        return PALETTE["bad"]
    return PALETTE["muted"]


def kpi_card(col, title: str, value: str, sub: str = "", status: str | None = None, tag: str | None = None) -> None:
    color = status_color(status) if status else PALETTE["muted"]
    tag_html = origin_tag(tag) if tag else ""
    status_html = badge(status, color) if status else ""
    col.markdown(
        f"""<div class='kpi'><div class='kpi-title'>{title} {tag_html}</div>
        <div class='kpi-value'>{value}</div><div class='kpi-sub'>{sub}</div>
        <div style='margin-top:6px'>{status_html}</div></div>""",
        unsafe_allow_html=True)


CSS = """
<style>
.block-container {padding-top: 1.6rem; max-width: 1400px;}
.kpi {background: #FFFFFF; border: 1px solid #E3E8F2; border-radius: 12px; padding: 14px 16px; height: 100%;
      box-shadow: 0 1px 2px rgba(20,30,60,0.04);}
.kpi-title {font-size: 0.80rem; color: #5B6478; font-weight: 600; text-transform: uppercase; letter-spacing: .02em;}
.kpi-value {font-size: 1.65rem; font-weight: 700; color: #1B2333; margin-top: 4px;}
.kpi-sub {font-size: 0.82rem; color: #6B7487; margin-top: 2px;}
.alert {border-left: 4px solid #D64545; background: #FFF7F7; padding: 10px 14px; border-radius: 8px; margin-bottom: 8px;}
.alert.medium {border-color: #E39B1B; background: #FFFBF2;}
.alert.low {border-color: #8A93A6; background: #F7F8FA;}
.alert b {color: #1B2333;}
.small {font-size: 0.85rem; color: #5B6478;}
h1, h2, h3 {color: #1B2333;}
</style>
"""


def page_header(title: str, subtitle: str = "") -> None:
    st.markdown(CSS, unsafe_allow_html=True)
    st.title(title)
    if subtitle:
        st.caption(subtitle)


def toast_ok(msg: str) -> None:
    st.session_state["_flash"] = msg


def show_flash() -> None:
    msg = st.session_state.pop("_flash", None)
    if msg:
        st.success(msg)
