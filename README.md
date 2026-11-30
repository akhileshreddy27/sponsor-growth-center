# CampusFest Sponsor Growth Center — Challenge B: Sponsorship Growth

**A. Akhilesh Reddy · IIT (BHU) Varanasi · RISA Labs Growth APM assignment**

| Deliverable | Where |
|---|---|
| 3-slide strategy (PDF) | [`slides/A_Akhilesh_Reddy_Sponsorship_Growth_Strategy.pdf`](slides/A_Akhilesh_Reddy_Sponsorship_Growth_Strategy.pdf) (source: `slides/strategy_deck.html`) |
| Working product (dashboard + campaign/task management + embedded AI analyst) | **Live app:** https://sponsor-growth-center-m3lgdmprqpeawyldhhmaz7.streamlit.app/ · run locally: see [Setup](#setup) |
| Target model (reproducible calculations) | [`strategy/target_model.py`](strategy/target_model.py) |
| Tests | [`tests/test_growth_center.py`](tests/test_growth_center.py) — 17 tests |

---

## 1. The choice: Challenge B in Bengaluru

**Goal:** maximise sponsorship **cash collected before the festival**.

**Why sponsorship (Challenge B):** the provided sponsor data shows something a team can act on immediately. **All 24 signed partnerships came from three warm channels.** Cold email, LinkedIn and revival touched 148 brands and signed none. That makes the bets clear, and the thresholds measurable.

**Why Bengaluru:**
- **Bengaluru Urban has the most colleges of any district in India**, roughly 1,100+ (AISHE), so the student audience brands pay to reach is large and dense.
- **It is India's startup capital, which means sponsor supply.** Counts range from 26 unicorns (Hurun 2025) to 57 (Bengaluru Innovation Report). Bengaluru startups raised about $4.6 B in 2025, the most of any city (Inc42). D2C, edtech, mobility and fintech brands want Gen Z: 377 M people with about $250 B of direct spend (Snap–BCG).

## 2. Headline numbers

All 2025 figures are computed by the app from the provided dataset as of the end of the records (20 Apr 2025).

| | 2025 (replay of the provided data) | 2026 base | 2026 stretch |
|---|---|---|---|
| Signed partnerships | 24 (goal 28) | 37.5 | 49.8 |
| Confirmed value | ₹22.4 L (₹20.0 L cash, ₹2.4 L in-kind) | ₹36.7 L | ₹53.0 L |
| **Cash collected before the fest** | **₹13.1 L** (simulated, 66% of confirmed cash) | **₹26.4 L** | **₹45.3 L** |
| Team hours | assumed ~37 h/week | ≈ 850 h (6 people) | ≈ 1,000 h (7 people) |

### What the 2025 data says (SOURCE)

| Channel | Brands touched | Positive | Qualified | Signed | Win rate | Value |
|---|---|---|---|---|---|---|
| Warm Partner Introductions | 8 | 8 | 8 | 8 | **100%** | ₹7.85 L |
| Creator Network Referrals | 19 | 17 | 15 | 9 | **47%** | ₹7.85 L |
| Partner Interest Form (inbound) | 17 | 17 | 13 | 7 | **41%** | ₹6.70 L |
| Brand Discovery Email (cold) | 91 | 14 | 7 | 0 | 0% | ₹0 |
| Brand Leader LinkedIn | 37 | 13 | 10 | 0 | 0% | ₹0 |
| Past Conversation Revival | 20 | 8 | 7 | 0 | 0% | ₹0 |

Brand funnel: 180 researched → 180 contacted → 109 responded → 77 positive → 60 meetings → 60 qualified → 57 with an opportunity → 45 proposals → 24 signed.
- **Deal speed:** the median deal takes 10 days from creation to signature, and 16 days from first touch.
- **Winning deals keep moving:** no deal that was eventually won ever sat more than 5 days in one stage. This is why the app flags a deal idle for 10 days as stalled.
- **Workload was concentrated:** one owner (Kabir Shah) held 126 of the 180 brands (70%) and ran 3 of the 6 campaigns, including the cold‑email campaign that signed nothing.

## 3. Strategy (the slides)

### Target model (`python -m strategy.target_model`)

Pre-fest cash for each bet = brands worked × win rate × average deal × cash share × pre-fest collection rate.

| Bet | Brands (base / stretch) | Win rate | Avg deal | Pre-fest cash |
|---|---|---|---|---|
| I3 Renew & upsell 2025 partners | 24 / 24 | 45% / 55% | ₹1.05 L / ₹1.2 L | ₹6.7 L / ₹9.9 L |
| I2 Warm-intro engine | 20 / 25 | 55% / 65% | ₹1.0 L / ₹1.1 L | ₹6.5 L / ₹11.1 L |
| I4 Creator & community referrals | 20 / 24 | 40% / 45% | ₹0.9 L / ₹0.95 L | ₹4.2 L / ₹6.4 L |
| I5 Inbound page + 30-brand ABM pilot | 50 / 50 | 15.5% / 19% (blend of 35–41% inbound and 3–4% ABM) | ₹0.92 L / ₹0.95 L | ₹4.2 L / ₹5.6 L |
| I1 Cash-collection discipline | all deals | collection 66% → 80% / 90% | – | ₹4.8 L / ₹12.3 L |
| **Total** | | cash share 90% / 95% | | **₹26.4 L / ₹45.3 L** |

To avoid double counting, the sales bets are valued at the 2025 pre‑fest collection rate (65.5%), and I1 adds only the lift from 65.5% to 80% (or 90%). The contributions therefore add up exactly to the total.

**Why the assumptions are conservative:**
- **Warm intros:** the 2026 base uses 55%. 2025 was 8 out of 8, and even the one‑sided 95% lower bound (0.05^(1/8)) is 69%.
- **Creator referrals:** 40% in the base vs 47% in 2025.
- **Cold outbound:** after 0 out of 91, the rule of three puts the 95% upper bound at ≤ 3.3%, so the ABM pilot is modelled at 3–4%.
- **Renewal rate:** this is an explicit assumption (the data has no renewal history), so its confidence score is lower.

**Capacity:** each brand worked costs 3.5–6 hours, plus 8 hours per signed deal. The base case needs about 811 hours plus 40 for I1. Five people at 15 h/week for 10 weeks give 750 hours, so the base needs one more volunteer and the stretch needs two.

**Timeline:** it takes about 16 days from first touch to signature, so new pitches stop at D‑20 and signatures at D‑10. Balance invoices fall due at D‑4.

### Prioritisation framework

**Score = expected pre‑fest ₹ ÷ team‑hours × confidence.** Confidence reflects how strong the 2025 evidence is: I1 0.9, I2 0.85, I3 0.7, I4 0.8, I5 0.6.

| Rank | Bet | Expected ₹ (base) | Hours | Score |
|---|---|---|---|---|
| 1 | I1 Cash-collection discipline | ₹4.8 L | 40 | 10,767 |
| 2 | I2 Warm-intro engine | ₹6.5 L | 208 | 2,650 |
| 3 | I3 Renew & upsell | ₹6.7 L | 182 | 2,565 |
| 4 | I4 Creator referrals | ₹4.2 L | 184 | 1,845 |
| 5 | I5 Inbound + ABM pilot | ₹4.2 L | 237 | 1,064 |

**Rejected or deprioritised:**
- **Mass cold email:** 0 signed out of 91 brands.
- **Revival of dormant conversations:** 0 signed out of 20 brands.
- **LinkedIn cold DMs at scale:** 0 signed out of 37 brands.
- **A single title‑sponsor bet:** one point of failure with a long sales cycle.
- **In‑kind deals as a goal:** they are not cash. Accept one only if it replaces a budgeted cost.
- **Post‑event payment terms:** the cash arrives after the deadline.

### Experiment thresholds (Slide 3)

These are stored in the `initiatives` table and evaluated live on the **Strategy & Experiments** page.

| Bet | Primary KPI | Scale if | Stop / change if |
|---|---|---|---|
| I1 | Collection rate (collected ÷ confirmed cash) | ≥ 80% | < 50% |
| I2 | Intro → qualified rate | ≥ 60% | < 30% |
| I3 | Warm-channel win rate (proxy until renewals start) | ≥ 45% | < 20% |
| I4 | Referral → confirmed win rate | ≥ 40% | < 15% |
| I5 | Positive-reply rate (inbound + ABM) | ≥ 30% | < 10% after 2 weeks |
| Whole plan | Projected pre-fest cash vs ₹26.4 L | ≥ 100% | < 85% at week 5 → re-allocate hours |

---

## 4. The product: Growth Center

The app is a Streamlit app backed by SQLite. Every page reads the same as‑of analytics engine (`growth/analytics.py`), so the dashboard and the AI analyst can never disagree.

| Brief requirement | Where it lives |
|---|---|
| **1. Measure performance** | **Command Center:** KPI cards vs targets (source target versions switch on 15 Mar), brand funnel, weekly momentum, projections. **Campaigns:** campaign KPIs, budgets. **Cash Collection:** confirmed → invoiced → collected. |
| **2. Diagnose performance** | Rule-based alerts with evidence (behind target, stalled deals, weak campaigns, overdue invoices, positive replies without a meeting, owner overload, qualified brands without a deal). Campaign verdicts: Scale / Keep / Fix conversion / Stop. Campaign drill-down funnel. |
| **3. Support decisions** | Forecast to the fest (win probability per deal), initiative scorecard vs scale/stop thresholds, target model and prioritisation scores, decision log per bet. |
| **4. Manage execution** | Tasks (create, edit inline, assign owners, due dates, delete), deal stage, value and owner updates (versioned), log outreach, change qualification, add brands and opportunities, record payments, edit campaign plans and budgets. **Every change is saved, audited and immediately reflected in all analytics.** |
| **5. Embedded AI analyst** | **AI Growth Analyst** page (see below). |

### The as-of date

The sidebar sets the snapshot date. Each date means the end of that day in IST. Every number on every page is computed with **only** the data known at that moment:
- **Latest version wins:** for each brand and opportunity, the latest full‑state history version with `effective_at ≤ cutoff`.
- **Actuals only:** only interactions that had already occurred by the cutoff.
- **Targets as of that date:** the source target version in force at the cutoff.

Example: Cobalt Learning is a confirmed partner on 19 Mar and withdrawn on 20 Mar, and a test checks this.

Edits made in the app are **appended as new history versions** dated at the chosen effective date. The source data is never overwritten, so earlier snapshots stay correct. An audit log records every change.

### AI Growth Analyst

**How it works:** the analyst is a tool‑calling agent (`growth/ai/`). The model never sees a data dump. It calls **20 tools** that run on the live database:

| Kind | Tools |
|---|---|
| Overview & KPIs | `get_kpi_overview`, `get_funnel`, `compare_campaigns`, `get_weekly_trend` |
| Pipeline & cash | `get_pipeline`, `get_forecast`, `get_cash_status` |
| Diagnosis & strategy | `get_diagnostics`, `get_owner_workload`, `get_initiatives` |
| Records | `find_brand`, `get_brand_detail`, `list_tasks` |
| Free-form | `query_data` (read-only SQL over as-of snapshot tables), `calculate` (exact arithmetic), `get_data_dictionary` |
| Actions (need your confirmation) | `propose_task`, `propose_task_update`, `propose_opportunity_update`, `propose_campaign_status` |

**How it stays grounded and honest:**
- **Numbers only come from tool calls.** The system prompt (`growth/ai/prompts.py`) forbids estimating figures or counting rows by hand. Every answer shows a "Data used" panel listing the tool calls and their results.
- **Every number is labelled** SOURCE, SIMULATED, ASSUMPTION or PLAN.
- **It says when the data can't answer.** `get_data_dictionary` lists what the data lacks: loss reasons, brand budgets, email open rates, real bank receipts and more.
- **Execution needs your confirmation.** The `propose_*` tools only create a pending card. Nothing is written until you click **Confirm**. Afterwards the confirmation is fed back to the model on the next turn.
- **Changed data shows up immediately.** Tools read the current database, so editing a deal and asking again changes the answer (covered by a test).

**Demo workflow** (the one requested in the brief):
1. "How are we doing against targets?" — 24 of 28 partnerships; cash ₹13.1 L vs ₹22 L goal (simulated).
2. "Where is the biggest bottleneck?" — Cold channels qualify brands but never close: 0 signed out of 148. 26 open deals have stalled.
3. "Which open deals are stalled and who owns them?" — The count by owner comes from tool summaries.
4. "Create a task for the owner of the biggest stalled deal." — Proposes: Cedar Pantry, ₹1.1 L, idle 33 days, owner Riya Kapoor. You click **Confirm**, the task appears on Tasks & Owners and the analytics update.
5. Follow-up: "And for the cold email campaign, what did its team time produce?" — Answered from the earlier context.
6. "Why did we lose deals to competitors?" — **The data cannot answer this.** Only stages are recorded, not loss reasons or competitors. It suggests what to capture.

**Providers:**
- **Default: Google Gemini (free tier),** called through Google's OpenAI‑compatible endpoint. The model is auto‑discovered: newest Flash models first, then Flash‑Lite.
- **Optional: Claude** through the official Anthropic Python SDK (`claude-opus-5-5`, server‑side refusal fallback enabled).
- **Optional: any OpenAI‑compatible endpoint.**
- **Fallbacks:** the app rotates through all configured keys and providers. A model that hits a quota or timeout is remembered and skipped. The free Gemini tier allows only about 20 requests per day per model per project, so you can put several keys in `GEMINI_API_KEY`, separated by commas.

---

## 5. Data: sources, cleaning, simulation, assumptions

**Source data:** `data/source/campusfest_sponsor_dataset.xlsx`, the original provided workbook, kept unchanged for testing. It is loaded into SQLite on first run.

| Cleaning rule (from the dataset Read‑me) | Result |
|---|---|
| Deduplicate identical rows that share a stable ID (import retries) | 3 interactions, 1 qualification version and 2 opportunity versions removed |
| Latest full-state version per entity as of the cutoff; never sum history states | `analytics._latest_versions` |
| Distinct populations (attempts ≠ contacts ≠ brands ≠ qualified ≠ partnerships) | Funnel counts distinct brands; deal metrics count distinct opportunities |
| A positive reply is not qualification; confirmed value is not cash; an activation does not prove uplift | Enforced in the metric definitions and the AI prompt |
| Campaign association is observational | The campaign recorded on the interaction, qualification or opportunity; stated as an association, not a cause |

**Simulated: invoices and payments** (`db._seed_invoices_and_payments`). The dataset says confirmed value is not proof of cash and contains no payments. So for every deal ever confirmed with `support_type = cash`, an invoice is issued 2 days after confirmation. Payment terms are assigned by a seeded hash of the opportunity ID, so the result is reproducible:
- 45% of deals: 50% advance due in 10 days, plus 50% balance due D‑4.
- 30% of deals: 100% advance, net 15.
- 25% of deals: 100% due 30 days after the event.

Payment timing varies from 6 days early to 12 days late, or never. Payments after the data window are left unpaid. Deals that are later withdrawn have their invoices voided. Payments you record in the app are real app data.

**Assumptions (editable in the app):**
- Campaign budget, spend and weekly hours. Total assumed 2025 spend is ₹1.07 L.
- Team roles and capacity of 15 h/week each.
- Cash goal of ₹22 L, derived as 28 partnerships × ₹93k average deal × 85% cash share.
- Forecast parameters in `growth/config.py`.

### Forecast method and backtest

**For each open deal:** P(win) is the win share of closed deals from the same campaign that reached the same stage, shrunk toward a stage prior (k = 3). It is multiplied by **0.15** if the deal is stalled (10 or more days in its stage), and by a time factor if fewer than 10 days remain before the fest.

**Cash projection:** collected cash + 80% of outstanding pre‑event invoices + a 50% advance on the expected new cash deals.

| As of | Signed then | Projected at fest | Actual |
|---|---|---|---|
| 15 Feb | 2 | 6.3 | 24 |
| 1 Mar | 10 | 15.7 | 24 |
| **15 Mar** | 17 | **24.4** | **24** |
| 25 Mar | 21 | 26.3 | 24 |
| 5 Apr | 24 | 24.7 | 24 |

The model only projects deals already in the pipeline. It does not count deals that haven't been created yet, so projections made early in the campaign come out low.

---

## 6. Setup

```bash
git clone <this repo> && cd sponsor-growth-center
python -m pip install -r requirements.txt
cp .env.example .env        # paste GEMINI_API_KEY (free: https://aistudio.google.com/apikey)
streamlit run app.py        # builds data/growth_center.db from the source workbook on first run
python -m pytest -q         # 17 tests
python -m strategy.target_model   # prints the slide-1 model
```

**Deploy (free) on Streamlit Community Cloud:**
1. Push the repo to GitHub.
2. Go to share.streamlit.io, choose **New app**, select the repo, and set the main file to `app.py`.
3. Under **Advanced settings → Secrets**, add `GEMINI_API_KEY = "key1,key2"`.

**Reset or reload data:** on the **Data & Audit** page you can export everything to Excel, upload a modified workbook with the same sheets (to test changed data), or reset to the original dataset.

## 7. Repository map

```
app.py                     Streamlit entry + navigation
growth/config.py           thresholds, forecast parameters, AI provider settings
growth/db.py               load/clean workbook -> SQLite; simulated cash; seeded plan data
growth/analytics.py        as-of engine: funnel, campaigns, owners, cash, forecast, alerts, scorecard
growth/actions.py          validated + versioned + audited writes
growth/ai/tools.py         20 tools for the analyst (+ confirm-before-write actions)
growth/ai/agent.py         provider-neutral tool loop (Gemini / Claude / OpenAI-compatible)
growth/ai/prompts.py       analyst rules (grounding, labelling, uncertainty, actions)
views/*.py                 9 pages
strategy/target_model.py   Slide 1-2 model, contributions, prioritisation scores
slides/                    3-slide deck (HTML source + PDF)
tests/                     17 automated tests
```

## 8. Testing

`python -m pytest -q` runs 17 tests, all passing. They cover:
- **Data cleaning:** duplicate removal counts.
- **Headline numbers:** 60 qualified, 24 confirmed, ₹22.4 L confirmed value, ₹14.4 L open pipeline.
- **As‑of correctness:** target version switches on 15 Mar; Cobalt Learning's withdrawal doesn't leak into earlier dates.
- **Channel results:** per‑channel figures and verdicts.
- **Edits flow through:** a stage edit updates KPIs, leaves earlier snapshots untouched and auto‑raises invoices; task CRUD with the audit log; payments move cash.
- **AI tools:** every tool runs; SQL is read‑only and respects the as‑of date; proposals write nothing until confirmed; changed data changes the tool output.
- **Agent loop:** the tool‑calling loop runs end to end with a scripted fake model.

The expected values were cross‑checked against an independent pandas pass over the raw workbook.

**Manual checks:**
- **Every page** was opened and checked in a browser at several as‑of dates, including the very first day.
- **The live AI analyst** was tested on scale/stop advice, a follow‑up question, a question the data can't answer, and a task proposal.

## 9. Tools used

| Tool | Use |
|---|---|
| Python 3.12, pandas, NumPy | data cleaning and analytics |
| Streamlit (Community Cloud, free) | web app and hosting |
| Plotly | charts |
| SQLite | persistence, versioned history, audit log |
| Google Gemini API (AI Studio free tier) | default LLM for the analyst |
| Anthropic Python SDK (optional) | Claude as an alternative analyst model |
| Microsoft Edge (headless) | HTML slides → PDF |
| Claude Code (AI coding assistant) | implementation and drafting support. Numbers are verified by the test suite and by an independent pandas pass over the raw data |

## 10. Known limitations

- **Cash collection is simulated.** The dataset has no payment records. The method is documented above and easy to swap for real receipts by recording payments in the app or uploading data.
- **Persistence:** SQLite persists on a normal server. On Streamlit Community Cloud the file can reset when the app restarts or sleeps. Use **Export** to keep a copy; a hosted database such as Postgres would be the next step.
- **Free‑tier AI quota:** about 20 requests per day per model per project. One question uses 1–4 requests. The app rotates models and keys, but heavy testing can exhaust a key. A paid key or a second key removes this limit.
- **LLM variability:** answers are grounded in tool output, but wording and choice of tools can vary. The lite fallback models are weaker than Flash.
- **Single user:** there is no login or role‑based access.
- **The 2026 model is a projection.** It takes conversion rates from one fictional season. Renewal rate and deal‑size uplift are assumptions and are flagged as such.

## 11. Sources

- **Provided data:** CampusFest 2025 sponsor dataset (fictional, synthetic). All 2025 numbers above are computed from it.
- **AISHE district college counts:** [Deccan Herald — Bengaluru Urban has the most colleges](https://www.deccanherald.com/india/bangalore-urban-district-tops-list-with-highest-number-of-colleges-1186213.html)
- **Unicorn counts:** [Hurun India Unicorn Report 2025 via CIOL](https://www.ciol.com/startups/11-startups-enter-unicorn-club-in-2025-bengaluru-leads-hurun-report-10472486); [Bengaluru Innovation Report via YourStory](https://yourstory.com/2026/11/bengaluru-leads-india-in-ai-startup-funding-innovation-report-2026)
- **Startup funding:** [Inc42 — Top funded startups in Bengaluru](https://inc42.com/lists/top-30-funded-startups-in-bengaluru-2026/)
- **Gen Z spend:** [Snap–BCG, "How Gen Z is shaping the new India"](https://newsroom.snap.com/how-gen-z-is-shaping-the-new-india)
- **Gemini quotas and models:** [Google AI Studio rate limits](https://aistudio.google.com/docs/rate-limits)
