"""Target model for the next edition (CampusFest, Bengaluru).

Run:  python -m strategy.target_model      (prints the tables used in the slides/README)

Evidence = 2025 source data computed by the same analytics engine as the app.
Every other input is an explicit ASSUMPTION listed in BETS / GLOBAL below.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

from growth import db, service

# ------------------------------------------------------------------ inputs
GLOBAL = {
    "weeks": 10,                       # active selling window before the fest
    "team_people": 5,                  # core sponsorship team
    "hours_per_person_week": 15,       # student team capacity (assumption)
    "hours_per_won_deal": 8,           # proposal, negotiation, contract, invoice, activation
    "cash_share": {"base": 0.90, "stretch": 0.95},          # policy: in-kind only if it replaces a cost
    "pre_fest_collection": {"base": 0.80, "stretch": 0.90},  # with advance terms (I3); 2025 sim = 65.5%
}


@dataclass
class Bet:
    key: str
    name: str
    evidence: str
    reach: tuple[int, int]          # brands worked (base, stretch)
    win: tuple[float, float]        # brand -> confirmed
    acv: tuple[float, float]        # average confirmed value (INR)
    hours_per_brand: float
    confidence: float               # 0-1 strength of evidence
    budget_inr: int


BETS = [
    Bet("I3", "Renew & upsell 2025 partners",
        "24 brands confirmed in 2025; renewal rate itself is an assumption (no renewal data)",
        (24, 24), (0.45, 0.55), (105_000, 120_000), 4, 0.70, 15_000),
    Bet("I2", "Warm-intro engine (alumni, faculty, recruiters)",
        "Warm Partner Introductions: 8/8 touched brands confirmed (95% lower bound 69%), avg Rs 98k",
        (20, 25), (0.55, 0.65), (100_000, 110_000), 6, 0.85, 15_000),
    Bet("I4", "Creator & community referral network",
        "Creator Network Referrals: 9/19 confirmed (47%), avg Rs 87k",
        (20, 24), (0.40, 0.45), (90_000, 95_000), 6, 0.80, 40_000),
    Bet("I5", "Inbound partner page + 30-brand ABM pilot",
        "Partner Interest Form: 7/17 (41%), avg Rs 96k; cold email 0/91 so ABM modelled at 3-6%",
        (50, 50), (0.155, 0.19), (92_000, 95_000), 3.5, 0.60, 25_000),
]
# I5 blended: base 20 inbound x 35% + 30 ABM x 3% = 7.9 deals / 50 brands = 15.8%;
# stretch 20 x 41% + 30 x 4% = 9.4 / 50 = 19%. Rounded in BETS.


def evidence_2025() -> dict:
    """Pull the 2025 benchmarks from the live engine (as of end of records)."""
    conn = db.ensure_db()
    d = service.dataset(conn)
    s = service.snapshot(conn, d.history_end)
    ct = s.campaign_table().set_index("sponsor_campaign_id")
    cash = s.cash_summary()
    k = s.kpis()
    out = {
        "confirmed_deals": k["confirmed_partnerships"]["actual"],
        "confirmed_value": k["confirmed_value_inr"],
        "confirmed_cash": cash["confirmed_cash_value_inr"],
        "pre_fest_cash_sim": cash["collected_before_event_inr"],
        "pre_fest_collection_rate_sim": cash["collected_before_event_inr"] / max(cash["confirmed_cash_value_inr"], 1),
        "channels": ct[["campaign", "brands_touched", "confirmed_deals", "confirmed_value_inr", "win_rate"]].to_dict("index"),
    }
    # one-sided 95% lower bound for 8/8 successes: 0.05 ** (1/n)
    n = int(ct.loc["SC02", "brands_touched"])
    out["warm_intro_lower_bound_95"] = 0.05 ** (1 / n) if n else None
    # rule of three: 0 successes in n -> 95% upper bound ~ 3/n
    out["cold_email_upper_bound_95"] = 3 / int(ct.loc["SC01", "brands_touched"])
    return out


def run(scenario: str) -> dict:
    i = 0 if scenario == "base" else 1
    rows, tot_val, tot_deals, tot_hours = [], 0.0, 0.0, 0.0
    for b in BETS:
        deals = b.reach[i] * b.win[i]
        value = deals * b.acv[i]
        hours = b.reach[i] * b.hours_per_brand + deals * GLOBAL["hours_per_won_deal"]
        rows.append({"bet": b.key, "name": b.name, "reach": b.reach[i], "win": b.win[i], "acv": b.acv[i],
                     "deals": deals, "confirmed_value": value, "hours": hours,
                     "value_per_hour": value / hours, "confidence": b.confidence, "budget": b.budget_inr})
        tot_val += value
        tot_deals += deals
        tot_hours += hours
    cash_share = GLOBAL["cash_share"][scenario]
    coll = GLOBAL["pre_fest_collection"][scenario]
    confirmed_cash = tot_val * cash_share
    collected = confirmed_cash * coll
    capacity = GLOBAL["weeks"] * GLOBAL["team_people"] * GLOBAL["hours_per_person_week"]
    return {"scenario": scenario, "rows": rows, "deals": tot_deals, "confirmed_value": tot_val,
            "confirmed_cash": confirmed_cash, "collected_pre_fest": collected, "hours": tot_hours,
            "capacity_hours": capacity, "people_needed": math.ceil(tot_hours / (GLOBAL["weeks"] * GLOBAL["hours_per_person_week"]))}


def i3_contribution(m: dict, ev: dict) -> float:
    """I1 cash-collection discipline: lift pre-fest collection from the 2025 simulated
    rate to the plan rate, applied to the scenario's confirmed cash."""
    return m["confirmed_cash"] * (GLOBAL["pre_fest_collection"][m["scenario"]] - ev["pre_fest_collection_rate_sim"])


def contributions(m: dict, ev: dict) -> list[dict]:
    """Pre-fest cash per bet. Sales bets are valued at the 2025 collection rate;
    I1 adds the lift to the plan rate, so the parts sum to the scenario total."""
    rate = ev["pre_fest_collection_rate_sim"]
    share = GLOBAL["cash_share"][m["scenario"]]
    rows = [{"bet": r["bet"], "name": r["name"], "expected_inr": r["confirmed_value"] * share * rate,
             "hours": r["hours"], "confidence": r["confidence"], "budget": r["budget"]} for r in m["rows"]]
    rows.append({"bet": "I1", "name": "Cash-collection discipline", "expected_inr": i3_contribution(m, ev),
                 "hours": 40, "confidence": 0.90, "budget": 5_000})
    return rows


def priority_table(base: dict, ev: dict) -> list[dict]:
    """Prioritisation = expected pre-fest Rs per team-hour x confidence (evidence-weighted ROI)."""
    rows = contributions(base, ev)
    for r in rows:
        r["score"] = r["expected_inr"] / r["hours"] * r["confidence"]
    return sorted(rows, key=lambda r: r["score"], reverse=True)


def L(v: float) -> str:
    return f"Rs {v / 1e5:.1f}L"


if __name__ == "__main__":
    ev = evidence_2025()
    print("2025 evidence:", {k: v for k, v in ev.items() if k != "channels"})
    for c, r in ev["channels"].items():
        print(f"  {c} {r['campaign']:<28} touched {r['brands_touched']:>3}  won {r['confirmed_deals']:>2}  value {L(r['confirmed_value_inr'])}")
    for sc in ("base", "stretch"):
        m = run(sc)
        print(f"\n== {sc.upper()} ==")
        for r in m["rows"]:
            print(f"  {r['bet']} {r['name']:<48} reach {r['reach']:>3} x win {r['win']:.0%} x {L(r['acv'])} = "
                  f"{r['deals']:.1f} deals, {L(r['confirmed_value'])}, {r['hours']:.0f} h")
        print(f"  deals {m['deals']:.1f} | confirmed {L(m['confirmed_value'])} | cash {L(m['confirmed_cash'])} | "
              f"collected pre-fest {L(m['collected_pre_fest'])} | hours {m['hours']:.0f} vs capacity {m['capacity_hours']} "
              f"-> people needed {m['people_needed']}")
    base, stretch = run("base"), run("stretch")
    sc = {r["bet"]: r["expected_inr"] for r in contributions(stretch, ev)}
    print("\nPre-fest cash contribution base / stretch:")
    for r in contributions(base, ev):
        print(f"  {r['bet']} {r['name']:<48} {L(r['expected_inr'])} / {L(sc[r['bet']])}")
    print("  total", L(sum(r["expected_inr"] for r in contributions(base, ev))), "/", L(sum(sc.values())))
    print("\nPriority (Rs per hour x confidence):")
    for r in priority_table(base, ev):
        print(f"  {r['bet']} {r['name']:<48} {L(r['expected_inr'])}  {r['hours']:.0f}h  conf {r['confidence']}  score {r['score']:.0f}")
