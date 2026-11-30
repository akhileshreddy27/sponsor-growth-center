"""As-of analytics engine for sponsor acquisition.

Every number in the dashboard and every number the AI analyst quotes comes
from this module, so the two can never disagree.

Counting rules (from the dataset Read-me, applied everywhere):
1. A selected date means the END of that day in Asia/Kolkata (23:59:59 IST).
2. Duplicate source IDs are import retries and count once (done at load).
3. History tables are full-state versions: use the latest version whose
   effective_at <= cutoff (ties broken by recorded_at for app edits).
   Never sum history states; never let a later version leak into an earlier date.
4. Outreach attempts, contacts, responding brands, qualified brands and
   confirmed partnerships are different populations; brand funnels count
   distinct brands, deal funnels count distinct opportunities.
5. A positive reply is not qualification; confirmed value is not cash.
6. Planned dates are plans; only completed interactions are actuals.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from functools import cached_property

import numpy as np
import pandas as pd

from . import config
from .db import TS_FMT

DT_COLS = {
    "brands": ["created_at"],
    "contacts": ["created_at"],
    "sponsor_campaigns": ["planned_start_at", "planned_end_at", "created_at"],
    "interactions": ["occurred_at", "recorded_at"],
    "qualification_history": ["effective_at", "recorded_at"],
    "opportunities": ["created_at"],
    "opportunity_history": ["effective_at", "recorded_at"],
    "activations": ["linked_at"],
    "src_targets": ["effective_at"],
    "src_event": ["history_start", "history_end", "event_starts_at", "event_ends_at"],
    "invoices": ["issued_at", "due_at", "void_at", "recorded_at"],
    "payments": ["received_at", "recorded_at"],
    "tasks": ["due_date", "created_at", "updated_at", "completed_at"],
}
TABLES = list(DT_COLS) + ["team", "campaign_plans", "plan_targets", "initiatives", "audit_log"]


@dataclass
class Dataset:
    """All tables loaded into pandas once per data version."""
    tables: dict[str, pd.DataFrame]
    version: int = 0

    @classmethod
    def load(cls, conn, version: int = 0) -> "Dataset":
        out: dict[str, pd.DataFrame] = {}
        for t in TABLES:
            df = pd.read_sql(f'SELECT * FROM "{t}"', conn)
            for c in DT_COLS.get(t, []):
                if c in df.columns:
                    df[c] = pd.to_datetime(df[c], errors="coerce")
            out[t] = df
        return cls(out, version)

    def __getitem__(self, key: str) -> pd.DataFrame:
        return self.tables[key]

    @property
    def event(self) -> pd.Series:
        return self.tables["src_event"].iloc[0]

    @property
    def history_start(self) -> date:
        return self.event["history_start"].date()

    @property
    def history_end(self) -> date:
        return self.event["history_end"].date()

    @property
    def event_start(self) -> datetime:
        return self.event["event_starts_at"].to_pydatetime()

    def latest_activity_date(self) -> date:
        cands = [self.history_end]
        for t, c in (("opportunity_history", "effective_at"), ("qualification_history", "effective_at"),
                     ("interactions", "occurred_at"), ("payments", "received_at")):
            s = self.tables[t][c].dropna()
            if len(s):
                cands.append(s.max().date())
        return max(cands)


def end_of_day(d: date | str | datetime) -> pd.Timestamp:
    if isinstance(d, str):
        d = pd.to_datetime(d).date()
    if isinstance(d, datetime):
        d = d.date()
    return pd.Timestamp(datetime.combine(d, time(23, 59, 59)))


def _latest_versions(df: pd.DataFrame, key: str, cutoff: pd.Timestamp, ts: str = "effective_at") -> pd.DataFrame:
    """Latest full-state version per key with ts <= cutoff."""
    d = df[df[ts] <= cutoff].copy()
    if d.empty:
        return d
    d["_rec"] = pd.to_datetime(d["recorded_at"]).fillna(pd.Timestamp("1900-01-01")) if "recorded_at" in d else pd.Timestamp("1900-01-01")
    d = d.sort_values([key, ts, "_rec"])
    return d.groupby(key, as_index=False).tail(1).drop(columns="_rec")


def _rate(n: float, d: float) -> float | None:
    return None if not d else round(float(n) / float(d), 4)


def _inr(v) -> float:
    return float(round(float(v or 0), 0))


@dataclass
class Snapshot:
    """Everything known at the end of `as_of` (IST)."""
    ds: Dataset
    as_of: date
    cutoff: pd.Timestamp = field(init=False)

    def __post_init__(self):
        if isinstance(self.as_of, str):
            self.as_of = pd.to_datetime(self.as_of).date()
        self.cutoff = end_of_day(self.as_of)

    # ------------------------------------------------------------------ base
    @cached_property
    def brands(self) -> pd.DataFrame:
        b = self.ds["brands"]
        b = b[b["created_at"] <= self.cutoff].copy()
        q = self.qualification_latest[["brand_id", "qualification_status", "effective_at", "sponsor_campaign_id"]]
        q = q.rename(columns={"effective_at": "qualification_at", "sponsor_campaign_id": "qualification_campaign_id"})
        b = b.merge(q, on="brand_id", how="left")
        b["qualification_status"] = b["qualification_status"].fillna("not_in_research")
        return b

    @cached_property
    def interactions(self) -> pd.DataFrame:
        i = self.ds["interactions"]
        return i[i["occurred_at"] <= self.cutoff].copy()

    @cached_property
    def qualification_latest(self) -> pd.DataFrame:
        return _latest_versions(self.ds["qualification_history"], "brand_id", self.cutoff)

    @cached_property
    def opp_history(self) -> pd.DataFrame:
        h = self.ds["opportunity_history"]
        return h[h["effective_at"] <= self.cutoff].copy()

    @cached_property
    def opportunities(self) -> pd.DataFrame:
        """Opportunities created by the cutoff with their latest stage."""
        o = self.ds["opportunities"]
        o = o[o["created_at"] <= self.cutoff].copy()
        latest = _latest_versions(self.ds["opportunity_history"], "opportunity_id", self.cutoff)
        cols = ["opportunity_id", "stage", "proposed_value_inr", "confirmed_value_inr",
                "owner_id", "owner_name", "effective_at"]
        o = o.merge(latest[cols], on="opportunity_id", how="left")
        o["stage"] = o["stage"].fillna("prospecting")
        o["proposed_value_inr"] = o["proposed_value_inr"].fillna(0.0)
        o["confirmed_value_inr"] = o["confirmed_value_inr"].fillna(0.0)
        o = o.rename(columns={"effective_at": "stage_since"})
        o["stage_since"] = o["stage_since"].fillna(o["created_at"])
        o["days_in_stage"] = (self.cutoff - o["stage_since"]).dt.days
        # ever-reached flags (from history up to cutoff)
        h = self.opp_history
        reached = h.assign(rank=h["stage"].map(config.STAGE_RANK)).groupby("opportunity_id")["rank"].max()
        o["max_stage_rank"] = o["opportunity_id"].map(reached).fillna(0)
        o["reached_proposal"] = o["max_stage_rank"] >= config.STAGE_RANK["proposal_sent"]
        o["is_open"] = o["stage"].isin(config.OPEN_STAGES)
        o["is_won"] = o["stage"] == "partner_confirmed"
        o["is_stale"] = o["is_open"] & (o["days_in_stage"] >= config.STALE_DEAL_DAYS)
        camp = self.ds["sponsor_campaigns"][["sponsor_campaign_id", "campaign_name", "channel"]]
        o = o.merge(camp, on="sponsor_campaign_id", how="left")
        o = o.merge(self.ds["brands"][["brand_id", "industry"]], on="brand_id", how="left")
        return o

    # ---------------------------------------------------------------- targets
    @cached_property
    def targets(self) -> dict:
        t = self.ds["src_targets"]
        t = t[t["effective_at"] <= self.cutoff].sort_values("effective_at")
        plan = {r["key"]: r["value"] for _, r in self.ds["plan_targets"].iterrows()}
        out = {
            "target_version": None, "effective_at": None,
            "qualified_brands_goal": None, "confirmed_partnerships_goal": None,
            "cash_collected_goal_inr": plan.get("cash_collected_goal_inr"),
            "cash_collected_stretch_inr": plan.get("cash_collected_stretch_inr"),
            "min_cash_share": plan.get("min_cash_share"),
            "source": "src_targets (source) + plan_targets (assumption)",
        }
        if not t.empty:
            r = t.iloc[-1]
            out.update({
                "target_version": r["target_version"],
                "effective_at": r["effective_at"].strftime(TS_FMT),
                "qualified_brands_goal": float(r["qualified_brands_goal"]),
                "confirmed_partnerships_goal": float(r["confirmed_partnerships_goal"]),
            })
        return out

    def _pace_fraction(self) -> float:
        start = pd.Timestamp(self.ds.history_start)
        end = pd.Timestamp(self.ds.event_start)
        frac = (self.cutoff - start) / (end - start)
        return float(min(max(frac, 0.0), 1.0))

    # ------------------------------------------------------------------- cash
    @cached_property
    def invoices(self) -> pd.DataFrame:
        inv = self.ds["invoices"]
        inv = inv[inv["issued_at"] <= self.cutoff].copy()
        pay = self.payments.groupby("invoice_id")["amount_inr"].sum()
        inv["paid_inr"] = pd.to_numeric(inv["invoice_id"].map(pay), errors="coerce").fillna(0.0).astype(float)
        inv["outstanding_inr"] = (inv["amount_inr"] - inv["paid_inr"]).clip(lower=0)
        voided = inv["void_at"].notna() & (inv["void_at"] <= self.cutoff)

        def status(r, v):
            if v:
                return "void"
            if r["outstanding_inr"] <= 0:
                return "paid"
            if r["due_at"] + timedelta(days=config.INVOICE_GRACE_DAYS) < self.cutoff:
                return "overdue"
            return "partially_paid" if r["paid_inr"] > 0 else "open"

        inv["status"] = [status(r, v) for (_, r), v in zip(inv.iterrows(), voided)]
        inv["days_overdue"] = np.where(inv["status"] == "overdue", (self.cutoff - inv["due_at"]).dt.days, 0)
        return inv

    @cached_property
    def payments(self) -> pd.DataFrame:
        p = self.ds["payments"]
        return p[p["received_at"] <= self.cutoff].copy()

    def cash_summary(self) -> dict:
        inv, pay = self.invoices, self.payments
        live = inv[inv["status"] != "void"]
        opps = self.opportunities
        won = opps[opps["is_won"]]
        cash_conf = float(won.loc[won["support_type"] == "cash", "confirmed_value_inr"].sum())
        collected = float(pay["amount_inr"].sum())
        pre_event_cut = end_of_day(self.ds.event_start.date() - timedelta(days=1))
        collected_pre = float(pay.loc[pay["received_at"] <= pre_event_cut, "amount_inr"].sum())
        return {
            "confirmed_cash_value_inr": _inr(cash_conf),
            "confirmed_in_kind_value_inr": _inr(won.loc[won["support_type"] != "cash", "confirmed_value_inr"].sum()),
            "invoiced_inr": _inr(live["amount_inr"].sum()),
            "collected_inr": _inr(collected),
            "collected_before_event_inr": _inr(collected_pre),
            "outstanding_inr": _inr(live["outstanding_inr"].sum()),
            "overdue_inr": _inr(live.loc[live["status"] == "overdue", "outstanding_inr"].sum()),
            "overdue_invoices": int((live["status"] == "overdue").sum()),
            "due_before_event_outstanding_inr": _inr(
                live.loc[(live["due_at"] < pd.Timestamp(self.ds.event_start)), "outstanding_inr"].sum()),
            "collection_rate_of_confirmed_cash": _rate(collected, cash_conf),
            "not_yet_invoiced_cash_inr": _inr(max(cash_conf - live["amount_inr"].sum(), 0)),
            "data_origin": "SIMULATED (source has no payment records; confirmed value is not proof of bank receipt)",
        }

    # ----------------------------------------------------------------- funnel
    def brand_funnel(self, campaign_id: str | None = None, industry: str | None = None,
                     owner_id: str | None = None) -> list[dict]:
        """Distinct-brand funnel. Campaign filter uses the interaction campaign
        (observational association, not causal attribution)."""
        b = self.brands
        i = self.interactions
        if industry:
            b = b[b["industry"].str.lower() == industry.lower()]
        if owner_id:
            b = b[b["owner_id"] == owner_id]
        if campaign_id:
            ids = set(i.loc[i["sponsor_campaign_id"] == campaign_id, "brand_id"])
            ids |= set(self.ds["opportunities"].loc[self.ds["opportunities"]["sponsor_campaign_id"] == campaign_id, "brand_id"])
            b = b[b["brand_id"].isin(ids)]
            i = i[i["sponsor_campaign_id"] == campaign_id]
        ids = set(b["brand_id"])
        i = i[i["brand_id"].isin(ids)]
        o = self.opportunities
        o = o[o["brand_id"].isin(ids)]
        if campaign_id:
            o = o[o["sponsor_campaign_id"] == campaign_id]

        touched = set(i.loc[i["event_type"].isin(config.ROOT_EVENTS), "brand_id"])
        responded = set(i.loc[(i["event_type"] == "replied") | i["event_type"].isin(["web_inbound", "meeting_held"]), "brand_id"])
        positive = set(i.loc[(i["outcome"] == "positive") | (i["event_type"] == "web_inbound"), "brand_id"])
        met = set(i.loc[i["event_type"] == "meeting_held", "brand_id"])
        qualified = set(b.loc[b["qualification_status"] == "qualified", "brand_id"])
        with_opp = set(o["brand_id"])
        proposal = set(o.loc[o["reached_proposal"], "brand_id"])
        won = set(o.loc[o["is_won"], "brand_id"])
        stages = [
            ("Target brands (in research)", ids, "brands created by cutoff"),
            ("Contacted", touched, "first touch: outreach, intro or inbound"),
            ("Responded", responded, "any reply, inbound form or meeting"),
            ("Positive interest", positive, "positive reply or inbound interest"),
            ("Meeting held", met, "discovery meeting took place"),
            ("Qualified", qualified, "latest qualification = qualified"),
            ("Opportunity open/created", with_opp, "has a partnership opportunity"),
            ("Proposal sent", proposal, "opportunity reached proposal_sent or later"),
            ("Confirmed partner", won, "latest stage = partner_confirmed"),
        ]
        out, top, prev = [], len(ids) or 0, None
        for name, s, definition in stages:
            n = len(s)
            out.append({"stage": name, "brands": n, "definition": definition,
                        "conv_from_prev": _rate(n, prev) if prev is not None else None,
                        "conv_from_top": _rate(n, top)})
            prev = n
        return out

    def deal_funnel(self) -> list[dict]:
        o = self.opportunities
        rows = []
        for st in config.OPP_STAGES:
            d = o[o["stage"] == st]
            rows.append({"stage": st, "opportunities": int(len(d)),
                         "proposed_value_inr": _inr(d["proposed_value_inr"].sum()),
                         "confirmed_value_inr": _inr(d["confirmed_value_inr"].sum())})
        return rows

    # -------------------------------------------------------------- campaigns
    def campaign_table(self) -> pd.DataFrame:
        camps = self.ds["sponsor_campaigns"].merge(self.ds["campaign_plans"], on="sponsor_campaign_id", how="left")
        i, o, b = self.interactions, self.opportunities, self.brands
        pay = self.payments.merge(self.ds["opportunities"][["opportunity_id", "sponsor_campaign_id"]], on="opportunity_id", how="left")
        rows = []
        for _, c in camps.iterrows():
            cid = c["sponsor_campaign_id"]
            ci = i[i["sponsor_campaign_id"] == cid]
            co = o[o["sponsor_campaign_id"] == cid]
            touched = ci.loc[ci["event_type"].isin(config.ROOT_EVENTS), "brand_id"].nunique()
            positive = ci.loc[(ci["outcome"] == "positive") | (ci["event_type"] == "web_inbound"), "brand_id"].nunique()
            replied = ci.loc[ci["event_type"] == "replied", "brand_id"].nunique()
            qual = b[(b["qualification_status"] == "qualified") & (b["qualification_campaign_id"] == cid)]
            won = co[co["is_won"]]
            closed_lost = co[co["stage"].isin(["lost", "withdrawn"])]
            open_ = co[co["is_open"]]
            collected = float(pay.loc[pay["sponsor_campaign_id"] == cid, "amount_inr"].sum())
            spent = float(c.get("spent_inr") or 0)
            rows.append({
                "sponsor_campaign_id": cid, "campaign": c["campaign_name"], "channel": c["channel"],
                "owner": c["owner_name"], "status": c.get("status"),
                "attempts": int(ci.loc[ci["event_type"].isin(config.ROOT_EVENTS), "attempt_id"].nunique()),
                "brands_touched": int(touched),
                "brands_replied": int(replied),
                "brands_positive": int(positive),
                "meetings_held": int(ci.loc[ci["event_type"] == "meeting_held", "brand_id"].nunique()),
                "opt_outs": int((ci["event_type"] == "opt_out").sum()),
                "qualified_brands": int(len(qual)),
                "opportunities": int(len(co)),
                "open_opps": int(len(open_)),
                "open_pipeline_inr": _inr(open_["proposed_value_inr"].sum()),
                "stale_open_opps": int(co["is_stale"].sum()),
                "confirmed_deals": int(len(won)),
                "lost_or_withdrawn": int(len(closed_lost)),
                "confirmed_value_inr": _inr(won["confirmed_value_inr"].sum()),
                "confirmed_cash_inr": _inr(won.loc[won["support_type"] == "cash", "confirmed_value_inr"].sum()),
                "cash_collected_inr_sim": _inr(collected),
                "positive_rate": _rate(positive, touched),
                "qualified_rate": _rate(len(qual), touched),
                "win_rate": _rate(len(won), touched),
                "close_rate_of_closed": _rate(len(won), len(won) + len(closed_lost)),
                "avg_deal_inr": _inr(won["confirmed_value_inr"].mean()) if len(won) else 0.0,
                "budget_inr_assumed": float(c.get("budget_inr") or 0),
                "spent_inr_assumed": spent,
                "weekly_hours_assumed": float(c.get("weekly_hours") or 0),
                "cost_per_confirmed_deal_inr": _inr(spent / len(won)) if len(won) else None,
                "confirmed_value_per_rupee": round(float(won["confirmed_value_inr"].sum()) / spent, 2) if spent else None,
            })
        df = pd.DataFrame(rows)
        if not df.empty:
            v = [campaign_verdict(r) for _, r in df.iterrows()]
            df["verdict"] = [x[0] for x in v]
            df["verdict_reason"] = [x[1] for x in v]
        return df

    # ----------------------------------------------------------------- owners
    def owner_table(self) -> pd.DataFrame:
        team = self.ds["team"]
        b, o = self.brands, self.opportunities
        t = self.ds["tasks"]
        cut = self.cutoff
        rows = []
        for _, m in team.iterrows():
            oid = m["owner_id"]
            ot = t[t["owner_id"] == oid]
            open_t = ot[ot["status"] != "done"]
            mo = o[o["owner_id"] == oid]
            rows.append({
                "owner_id": oid, "owner": m["owner_name"], "role": m["role"],
                "brands_owned": int((b["owner_id"] == oid).sum()),
                "brands_engaged_unqualified_decision": int(((b["owner_id"] == oid) & (b["qualification_status"] == "engaged")).sum()),
                "open_opps": int(mo["is_open"].sum()),
                "stale_open_opps": int(mo["is_stale"].sum()),
                "open_pipeline_inr": _inr(mo.loc[mo["is_open"], "proposed_value_inr"].sum()),
                "confirmed_deals": int(mo["is_won"].sum()),
                "confirmed_value_inr": _inr(mo.loc[mo["is_won"], "confirmed_value_inr"].sum()),
                "open_tasks": int(len(open_t)),
                "overdue_tasks": int((open_t["due_date"] < cut.normalize()).sum()),
                "weekly_capacity_hours_assumed": float(m["weekly_capacity_hours"] or 0),
            })
        df = pd.DataFrame(rows)
        total_b = max(int(df["brands_owned"].sum()), 1)
        df["share_of_brands"] = (df["brands_owned"] / total_b).round(3)
        return df

    # --------------------------------------------------------------- forecast
    def win_probabilities(self) -> dict:
        """P(win | stage, campaign): smoothed fraction of CLOSED opportunities
        (known by the cutoff) from the same campaign that reached at least that
        stage and were won. Uses only information available at the cutoff."""
        o = self.opportunities
        closed = o[o["stage"].isin(config.CLOSED_STAGES)]
        k = config.FORECAST_SMOOTHING_K
        out: dict = {}
        overall: dict = {}
        for st, prior in config.STAGE_PRIOR_WIN.items():
            r = config.STAGE_RANK[st]
            c = closed[closed["max_stage_rank"] >= r]
            overall[st] = (float(c["is_won"].sum()) + k * prior) / (len(c) + k)
        # campaign estimates shrink toward the documented stage prior, not the
        # pooled rate: early closed deals are mostly fast wins (censoring bias)
        for cid, g in o.groupby("sponsor_campaign_id"):
            cg = g[g["stage"].isin(config.CLOSED_STAGES)]
            out[cid] = {}
            for st, prior in config.STAGE_PRIOR_WIN.items():
                r = config.STAGE_RANK[st]
                c = cg[cg["max_stage_rank"] >= r]
                out[cid][st] = round((float(c["is_won"].sum()) + k * prior) / (len(c) + k), 3)
        return {"by_campaign": out, "overall": {k2: round(v, 3) for k2, v in overall.items()},
                "prior": config.STAGE_PRIOR_WIN}

    def forecast(self) -> dict:
        o = self.opportunities
        probs = self.win_probabilities()
        event = pd.Timestamp(self.ds.event_start)
        days_left = max((event - self.cutoff).days, 0)
        time_factor = 1.0 if days_left >= config.TYPICAL_DAYS_TO_CLOSE else days_left / config.TYPICAL_DAYS_TO_CLOSE
        open_ = o[o["is_open"]].copy()
        open_["p_win"] = [
            probs["by_campaign"].get(r["sponsor_campaign_id"], config.STAGE_PRIOR_WIN).get(r["stage"], config.STAGE_PRIOR_WIN[r["stage"]])
            * (config.STALLED_WIN_FACTOR if r["is_stale"] else 1.0)
            for _, r in open_.iterrows()
        ]
        open_["p_win_before_event"] = open_["p_win"] * time_factor
        exp_deals = float(open_["p_win_before_event"].sum())
        exp_value = float((open_["p_win_before_event"] * open_["proposed_value_inr"]).sum())
        exp_cash_value = float((open_["p_win_before_event"] * open_["proposed_value_inr"] * (open_["support_type"] == "cash")).sum())
        won = o[o["is_won"]]
        cash = self.cash_summary()
        if self.cutoff >= event:
            proj_cash = cash["collected_before_event_inr"]
        else:
            proj_cash = (cash["collected_inr"]
                         + cash["due_before_event_outstanding_inr"] * config.SIM_COLLECTION_PROBABILITY
                         + exp_cash_value * config.NEW_DEAL_ADVANCE_SHARE)
        t = self.targets
        return {
            "days_to_event": days_left,
            "confirmed_now": int(len(won)),
            "expected_additional_confirmations": round(exp_deals, 1),
            "projected_confirmed_at_event": round(len(won) + exp_deals, 1),
            "confirmed_value_now_inr": _inr(won["confirmed_value_inr"].sum()),
            "projected_confirmed_value_at_event_inr": _inr(won["confirmed_value_inr"].sum() + exp_value),
            "projected_cash_collected_before_event_inr": _inr(proj_cash),
            "goal_confirmed_partnerships": t["confirmed_partnerships_goal"],
            "goal_cash_collected_inr": t["cash_collected_goal_inr"],
            "open_pipeline_inr": _inr(open_["proposed_value_inr"].sum()),
            "weighted_pipeline_inr": _inr(exp_value),
            "open_deals": open_[["opportunity_id", "brand_name", "campaign_name", "stage", "proposed_value_inr",
                                 "days_in_stage", "p_win", "p_win_before_event"]].round(3).to_dict("records"),
            "method": ("P(win) per open deal = win share of closed deals from the same campaign that reached "
                       f"the same stage, shrunk toward a stage prior (k={config.FORECAST_SMOOTHING_K}); x {config.STALLED_WIN_FACTOR} if the deal "
                       f"is stalled (>= {config.STALE_DEAL_DAYS} days in stage; no won deal ever sat > 5 days); x time factor if fewer than "
                       f"{config.TYPICAL_DAYS_TO_CLOSE} days remain. Cash projection adds {int(config.SIM_COLLECTION_PROBABILITY*100)}% "
                       f"of outstanding pre-event invoices and {int(config.NEW_DEAL_ADVANCE_SHARE*100)}% advance on expected new cash deals. "
                       "Model = assumption, not source data."),
        }

    # -------------------------------------------------------------- overview
    def kpis(self) -> dict:
        b, o = self.brands, self.opportunities
        t = self.targets
        pace = self._pace_fraction()
        qualified = int((b["qualification_status"] == "qualified").sum())
        won = o[o["is_won"]]
        cash = self.cash_summary()

        def vs(actual, goal):
            if goal in (None, 0) or pd.isna(goal):
                return {"actual": actual, "goal": None, "attainment": None, "expected_by_now": None, "pace_status": "no target"}
            exp = goal * pace
            att = actual / goal
            status = "achieved" if actual >= goal else ("on pace" if actual >= exp * 0.95 else ("at risk" if actual >= exp * 0.8 else "behind"))
            return {"actual": actual, "goal": goal, "attainment": round(att, 3),
                    "expected_by_now": round(exp, 1), "pace_status": status}

        # Cash lands late in a sponsorship cycle, so a straight-line pace is
        # misleading; judge cash by its projection to the event instead.
        fc = self.forecast()
        after_event = self.cutoff >= pd.Timestamp(self.ds.event_start)
        cash_actual = cash["collected_before_event_inr"] if after_event else cash["collected_inr"]
        cash_kpi = vs(cash_actual, t["cash_collected_goal_inr"])
        if cash_kpi["goal"]:
            ratio = fc["projected_cash_collected_before_event_inr"] / cash_kpi["goal"]
            cash_kpi["expected_by_now"] = None
            cash_kpi["projected_before_event"] = fc["projected_cash_collected_before_event_inr"]
            cash_kpi["pace_status"] = ("achieved" if cash_actual >= cash_kpi["goal"] else
                                       "on track (projected)" if ratio >= 1 else
                                       "at risk" if ratio >= 0.85 else "behind")
        return {
            "as_of": str(self.as_of),
            "cutoff": self.cutoff.strftime(TS_FMT) + " IST",
            "target_version": t["target_version"],
            "pace_fraction_of_campaign_elapsed": round(pace, 3),
            "qualified_brands": vs(qualified, t["qualified_brands_goal"]),
            "confirmed_partnerships": vs(int(len(won)), t["confirmed_partnerships_goal"]),
            "cash_collected_inr_sim": cash_kpi,
            "projected_confirmed_at_event": fc["projected_confirmed_at_event"],
            "confirmed_value_inr": _inr(won["confirmed_value_inr"].sum()),
            "confirmed_cash_value_inr": cash["confirmed_cash_value_inr"],
            "confirmed_in_kind_value_inr": cash["confirmed_in_kind_value_inr"],
            "open_pipeline_inr": _inr(o.loc[o["is_open"], "proposed_value_inr"].sum()),
            "open_opportunities": int(o["is_open"].sum()),
            "stale_open_opportunities": int(o["is_stale"].sum()),
            "brands_in_research": int(len(b)),
            "brands_contacted": int(self.interactions.loc[self.interactions["event_type"].isin(config.ROOT_EVENTS), "brand_id"].nunique()),
            "outreach_attempts": int(self.interactions.loc[self.interactions["event_type"].isin(config.ROOT_EVENTS), "attempt_id"].nunique()),
            "qualification_mix": b["qualification_status"].value_counts().to_dict(),
        }

    # ----------------------------------------------------------------- trends
    def weekly_trend(self) -> pd.DataFrame:
        i = self.interactions
        start = pd.Timestamp(self.ds.history_start)
        weeks = pd.date_range(start - pd.Timedelta(days=start.dayofweek), self.cutoff, freq="W-MON")
        qh = self.ds["qualification_history"]
        qh = qh[(qh["effective_at"] <= self.cutoff) & (qh["qualification_status"] == "qualified")]
        oh = self.opp_history
        conf = oh[oh["stage"] == "partner_confirmed"].sort_values("effective_at").groupby("opportunity_id").head(1)
        pay = self.payments

        def bucket(s: pd.Series) -> pd.Series:
            return (s - pd.to_timedelta(s.dt.day_of_week, unit="D")).dt.normalize()

        frames = {
            "outreach_attempts": bucket(i.loc[i["event_type"].isin(config.ROOT_EVENTS), "occurred_at"]).value_counts(),
            "positive_replies": bucket(i.loc[i["outcome"] == "positive", "occurred_at"]).value_counts(),
            "meetings_held": bucket(i.loc[i["event_type"] == "meeting_held", "occurred_at"]).value_counts(),
            "brands_qualified": bucket(qh["effective_at"]).value_counts(),
            "deals_confirmed": bucket(conf["effective_at"]).value_counts(),
        }
        df = pd.DataFrame(index=weeks.normalize())
        for k, v in frames.items():
            df[k] = v.reindex(df.index).fillna(0).astype(int)
        cash = pay.groupby(bucket(pay["received_at"]))["amount_inr"].sum() if len(pay) else pd.Series(dtype=float)
        df["cash_collected_inr_sim"] = cash.reindex(df.index).fillna(0.0)
        df.index.name = "week_starting"
        return df.reset_index()

    # ----------------------------------------------------------- diagnostics
    def follow_up_gaps(self) -> pd.DataFrame:
        """Positive replies with no meeting booked within FOLLOW_UP_GAP_DAYS."""
        i = self.interactions
        pos = i[i["outcome"] == "positive"].sort_values("occurred_at").groupby("brand_id").tail(1)
        booked = i[i["event_type"].isin(["meeting_booked", "meeting_held"])].groupby("brand_id")["occurred_at"].max()
        pos = pos.assign(last_booking=pd.to_datetime(pos["brand_id"].map(booked.to_dict())))
        gap = pos[(pos["last_booking"].isna() | (pos["last_booking"] < pos["occurred_at"]))
                  & ((self.cutoff - pos["occurred_at"]).dt.days >= config.FOLLOW_UP_GAP_DAYS)]
        gap = gap.assign(days_since_reply=(self.cutoff - gap["occurred_at"]).dt.days)
        return gap[["brand_id", "brand_name", "contact_name", "campaign_name", "occurred_at", "days_since_reply"]]

    def qualification_backlog(self) -> pd.DataFrame:
        b = self.brands
        d = b[(b["qualification_status"] == "engaged")].copy()
        d["days_engaged"] = (self.cutoff - d["qualification_at"]).dt.days
        return d[d["days_engaged"] >= config.QUAL_REVIEW_GAP_DAYS][["brand_id", "brand_name", "industry", "owner_name", "days_engaged"]]

    def qualified_without_opportunity(self) -> pd.DataFrame:
        b = self.brands
        has_opp = set(self.opportunities["brand_id"])
        d = b[(b["qualification_status"] == "qualified") & (~b["brand_id"].isin(has_opp))]
        return d[["brand_id", "brand_name", "industry", "owner_name", "qualification_at"]]

    def insights(self) -> list[dict]:
        """Rule-based alerts: each has evidence and a suggested action/task."""
        out: list[dict] = []
        k = self.kpis()
        o = self.opportunities
        for key, label in (("confirmed_partnerships", "Confirmed partnerships"), ("qualified_brands", "Qualified brands"),
                           ("cash_collected_inr_sim", "Cash collected (simulated)")):
            m = k[key]
            if m["pace_status"] in ("behind", "at risk"):
                ref = (f"expected ~{m['expected_by_now']:,.0f} by now" if m.get("expected_by_now") is not None
                       else f"projected {m.get('projected_before_event', 0):,.0f} before the event")
                out.append({
                    "severity": "high" if m["pace_status"] == "behind" else "medium",
                    "title": f"{label} {m['pace_status']} vs target",
                    "evidence": f"{m['actual']:,.0f} vs goal {m['goal']:,.0f} ({ref}; {k['target_version'] or 'no source target yet'}).",
                    "action": "Shift team hours to the channels with the highest win rate (see Campaigns).",
                    "task": None,
                })
        stale = o[o["is_stale"]].sort_values("proposed_value_inr", ascending=False)
        if len(stale):
            top = stale.iloc[0]
            out.append({
                "severity": "high",
                "title": f"{len(stale)} open deals stalled >= {config.STALE_DEAL_DAYS} days (Rs {stale['proposed_value_inr'].sum():,.0f})",
                "evidence": f"Largest: {top['brand_name']} ({top['stage']}, Rs {top['proposed_value_inr']:,.0f}, {int(top['days_in_stage'])} days in stage).",
                "action": "Owner calls each stalled deal this week; mark lost if no next step agreed.",
                "task": {"title": f"Unblock stalled deal: {top['brand_name']}", "owner_id": top["owner_id"],
                         "related_type": "opportunity", "related_id": top["opportunity_id"], "priority": "high"},
            })
        ct = self.campaign_table()
        for _, c in ct.iterrows():
            if c["verdict"] in ("Stop / shrink", "Fix conversion"):
                out.append({
                    "severity": "medium",
                    "title": f"{c['campaign']}: {c['verdict']}",
                    "evidence": c["verdict_reason"],
                    "action": "Re-allocate hours to Scale campaigns" if c["verdict"] == "Stop / shrink" else "Review why qualified brands do not close (offer, decision-maker, pricing).",
                    "task": {"title": f"Review {c['campaign']} ({c['verdict']})", "owner_id": None,
                             "related_type": "campaign", "related_id": c["sponsor_campaign_id"], "priority": "medium"},
                })
        cash = self.cash_summary()
        if cash["overdue_invoices"]:
            out.append({
                "severity": "high",
                "title": f"{cash['overdue_invoices']} overdue invoices (Rs {cash['overdue_inr']:,.0f}, simulated)",
                "evidence": "Simulated cash layer: invoices past due date with an unpaid balance.",
                "action": "Chase finance contacts; hold deliverables until advance is paid.",
                "task": {"title": "Chase overdue sponsor invoices", "owner_id": "T03",
                         "related_type": "initiative", "related_id": "I1", "priority": "high"},
            })
        gaps = self.follow_up_gaps()
        if len(gaps):
            out.append({
                "severity": "medium",
                "title": f"{len(gaps)} positive replies without a meeting booked (>{config.FOLLOW_UP_GAP_DAYS} days)",
                "evidence": ", ".join(gaps["brand_name"].head(5)) + (" ..." if len(gaps) > 5 else ""),
                "action": "Book discovery calls within 48h of a positive reply.",
                "task": {"title": "Book meetings for positive replies", "owner_id": None,
                         "related_type": "brand", "related_id": gaps.iloc[0]["brand_id"], "priority": "medium"},
            })
        ow = self.owner_table()
        heavy = ow[ow["share_of_brands"] >= 0.5]
        for _, r in heavy.iterrows():
            out.append({
                "severity": "medium",
                "title": f"Workload concentration: {r['owner']} owns {r['share_of_brands']:.0%} of brands",
                "evidence": f"{r['brands_owned']} brands owned; {r['open_tasks']} open tasks.",
                "action": "Re-assign engaged/qualified brands to deal owners with capacity.",
                "task": None,
            })
        nq = self.qualified_without_opportunity()
        if len(nq):
            out.append({
                "severity": "low",
                "title": f"{len(nq)} qualified brands without an opportunity",
                "evidence": ", ".join(nq["brand_name"].head(5)),
                "action": "Create an opportunity and send a proposal.",
                "task": None,
            })
        order = {"high": 0, "medium": 1, "low": 2}
        return sorted(out, key=lambda x: order[x["severity"]])

    # ------------------------------------------------------------ brand view
    def brand_timeline(self, brand_id: str) -> dict:
        b = self.ds["brands"]
        row = b[b["brand_id"] == brand_id]
        if row.empty:
            return {"error": f"No brand with id {brand_id}"}
        r = row.iloc[0]
        i = self.interactions[self.interactions["brand_id"] == brand_id].sort_values("occurred_at")
        q = self.ds["qualification_history"]
        q = q[(q["brand_id"] == brand_id) & (q["effective_at"] <= self.cutoff)].sort_values("effective_at")
        o = self.opportunities[self.opportunities["brand_id"] == brand_id]
        h = self.opp_history[self.opp_history["brand_id"] == brand_id].sort_values("effective_at")
        c = self.ds["contacts"][self.ds["contacts"]["brand_id"] == brand_id]
        inv = self.invoices[self.invoices["brand_id"] == brand_id]
        return {
            "brand": {"brand_id": brand_id, "brand_name": r["brand_name"], "industry": r["industry"],
                      "owner": r["owner_name"], "created_at": str(r["created_at"])},
            "contacts": c[["contact_id", "contact_name", "job_title"]].to_dict("records"),
            "interactions": i[["occurred_at", "campaign_name", "contact_name", "event_type", "outcome", "summary"]].astype(str).to_dict("records"),
            "qualification_history": q[["effective_at", "qualification_status", "reason", "source_campaign_name"]].astype(str).to_dict("records"),
            "opportunities": o[["opportunity_id", "opportunity_name", "stage", "proposed_value_inr", "confirmed_value_inr",
                                "support_type", "campaign_name", "owner_name", "days_in_stage"]].to_dict("records"),
            "stage_history": h[["opportunity_id", "effective_at", "stage", "proposed_value_inr", "owner_name"]].astype(str).to_dict("records"),
            "invoices_simulated": inv[["invoice_id", "installment", "amount_inr", "due_at", "status", "paid_inr"]].astype(str).to_dict("records"),
        }


def initiative_scorecard(s: "Snapshot") -> pd.DataFrame:
    """Evaluate each strategic bet's primary KPI against its scale/stop
    thresholds using the live (as-of) data. KPIs on the 2025 replay are
    proxies measured on the linked campaigns."""
    ini = s.ds["initiatives"].sort_values("rank")
    ct = s.campaign_table().set_index("sponsor_campaign_id")
    cash = s.cash_summary()
    rows = []
    for _, r in ini.iterrows():
        metric = str(r["kpi_metric"] or "")
        kind, _, ids = metric.partition(":")
        camps = [c for c in ids.split(",") if c and c in ct.index]
        value, n, basis = None, 0, ""
        if kind == "collection_rate":
            after = s.cutoff >= pd.Timestamp(s.ds.event_start)
            got = cash["collected_before_event_inr"] if after else cash["collected_inr"]
            value = _rate(got, cash["confirmed_cash_value_inr"])
            n = int(s.invoices.shape[0])
            basis = (f"collected {'before the fest ' if after else ''}Rs {got:,.0f} / confirmed cash "
                     f"Rs {cash['confirmed_cash_value_inr']:,.0f} (simulated)")
        elif camps:
            sub = ct.loc[camps]
            touched = int(sub["brands_touched"].sum())
            num = {"win_rate": sub["confirmed_deals"].sum(), "qualified_rate": sub["qualified_brands"].sum(),
                   "positive_rate": sub["brands_positive"].sum()}.get(kind)
            if num is not None and touched:
                value = round(float(num) / touched, 3)
            n = touched
            basis = f"{kind} on {', '.join(sub['campaign'])}: {int(num or 0)}/{touched} brands"
        scale, stop = r["scale_threshold"], r["stop_threshold"]
        if value is None:
            signal = "No data"
        elif n < config.VERDICT_RULES["min_touched_for_verdict"]:
            signal = "Too early"
        elif value >= scale:
            signal = "Scale"
        elif value <= stop:
            signal = "Stop / change"
        else:
            signal = "Continue & iterate"
        rows.append({
            "initiative_id": r["initiative_id"], "rank": int(r["rank"]), "name": r["name"],
            "owner_id": r["owner_id"], "status": r["status"], "primary_kpi": r["primary_kpi"],
            "kpi_value": value, "sample_n": n, "scale_threshold": scale, "stop_threshold": stop,
            "signal": signal, "basis": basis, "threshold_note": r["threshold_note"],
            "budget_inr": r["budget_inr"], "spent_inr": r["spent_inr"],
            "expected_cash_base_inr": r["expected_cash_base_inr"],
            "expected_cash_stretch_inr": r["expected_cash_stretch_inr"],
        })
    return pd.DataFrame(rows)


def campaign_verdict(r) -> tuple[str, str]:
    """Scale / Keep / Fix conversion / Stop-shrink, with the evidence."""
    v = config.VERDICT_RULES
    touched = r["brands_touched"]
    win = r["win_rate"] or 0
    qrate = r["qualified_rate"] or 0
    prate = r["positive_rate"] or 0
    if touched < v["min_touched_for_verdict"]:
        return "Too early", f"Only {touched} brands touched (< {v['min_touched_for_verdict']}); not enough evidence."
    if r["confirmed_deals"] > 0 and win >= v["scale_min_win_rate"]:
        return "Scale", f"{r['confirmed_deals']}/{touched} touched brands confirmed ({win:.0%} >= {v['scale_min_win_rate']:.0%})."
    if r["confirmed_deals"] == 0 and touched >= v["stop_min_touched"] and prate < v["stop_max_positive_rate"]:
        return "Stop / shrink", f"0 confirmed from {touched} brands and only {prate:.0%} positive."
    if r["confirmed_deals"] == 0 and qrate >= v["fix_min_qualified_rate"]:
        return "Fix conversion", (f"{r['qualified_brands']} brands qualified ({qrate:.0%}) but 0 confirmed; "
                                  f"{r['lost_or_withdrawn']} lost, {r['open_opps']} still open.")
    if r["confirmed_deals"] == 0:
        return "Stop / shrink", f"0 confirmed from {touched} brands touched ({r['attempts']} attempts)."
    return "Keep", f"{r['confirmed_deals']} confirmed ({win:.0%} of touched); below the scale bar."
