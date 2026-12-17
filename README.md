# NorthWave Mobile: churn retention on Databricks (FE Bar build)

**Customer problem (telco, synthetic):** NorthWave, a mid-size mobile operator, loses about 1.9% of its ~40k postpaid subscribers
every month (about 760 customers and $40k of monthly recurring revenue). The retention team only learns about a loss after the
port-out, and agents have no risk view during calls. **Goal:** find who will churn *next month*, explain why, make the right offer,
and measure what works. **Target:** monthly churn 1.9% → 1.6%.
**Users:** retention agents (call queue, live score, offer logging) and the retention manager (KPIs, capacity, Genie questions).

How it is built, with code excerpts and the run order: [`BUILD.md`](BUILD.md). Run output: `evidence/01..08_*.md`.

## Architecture (one integrated journey)
```mermaid
flowchart LR
  V[(UC Volume<br/>raw CSV/JSON)] -->|Auto Loader| B[Lakeflow SDP<br/>bronze→silver→gold<br/>+ ai_query on tickets]
  B --> UC{{Unity Catalog<br/>masks · per-table grants}}
  B --> F[gold features] --> ML[LightGBM · MLflow<br/>UC model @champion]
  ML --> S[(gold.churn_scores)]
  ML --> RT[Model Serving<br/>real-time + inference table]
  S -->|synced table| LB[(Lakebase Postgres)]
  APP[Databricks App<br/>agent + manager] --> LB
  APP --> RT
  APP --> MV[Metric views]
  LB -->|Lakehouse Sync CDC| OF[gold.retention_offers]
  OF --> MV --> G[Genie space]
```

## Proof it ran (workspace `fevm`, 2026-12-14 to 17, synthetic data)
| Stage | Result | Evidence |
|---|---|---|
| Data | 50k subscribers, 540k subscriber-months, ~1% planted defects; Coastal network incident drives churn a month later | `01_data` |
| Lakeflow | 5 pipeline updates COMPLETED; every expectation catches its planted defect (e.g. 1,094 orphan bills dropped, 1,615 bad meter readings nulled) | `02_pipeline` |
| GenAI labels | `ai_query` on 109,922 tickets: category 98.85%, sentiment 99.01% vs hidden labels; re-runs re-send 0 tickets | `02_pipeline` |
| Unity Catalog | Same query, agent vs non-agent: `Megan Chang +1-555-604-8764` vs `M*** C*** ***-***-8764`; grants read back per table | `03_governance` |
| Model | Out-of-time test: AUC 0.716, lift 3.08× vs baseline 0.673 / 2.68×; ceiling 0.724 → 96% of achievable; v4 @champion | `04_model` |
| Serving | Live equals batch (max diff 0.000000); model 15 ms server-side; 117-172 ms end to end in the app | `05_serving` |
| Lakebase | Synced 39,245 scores (no PII); offers write + JOIN in Postgres; CHECK rejects bad values; Lakehouse Sync: 6,030 inserts in UC | `06_lakebase` |
| Genie | 12-question benchmark 8/12 → 11/12; a wrong "why" answer was diagnosed and fixed; metric-view grants re-applied by the job | `07_genie` |
| App | Browser click-through, deployment log, offers #6004/#6012 visible in UC; AI talking points eval 15/20 → 17-20/20, holdout 20/20 | `08_app` |

## Key decisions and trade-offs
- **Synthetic data with a story.** I planted a backhaul incident (complaints first, churn a month later) and ~1% defects, so every
  expectation has something real to catch. Hidden ticket labels let me *measure* the GenAI step instead of trusting it.
- **GenAI labelling in the pipeline.** One `ai_query` per ticket with JSON-schema output inside a streaming table, so each ticket is
  paid for once. The Claude endpoints here rejected `responseFormat` (tested one row each), so `gpt-oss-120b` labels tickets.
- **Data quality from run output.** DROP on bad meter readings hid 108 customers from scoring, so I switched it to WARN. A month-parse
  bug nulled every billing feature without failing, so I added a FAIL-UPDATE guard. I caught it by checking business numbers.
- **Governance.** PII lives only in `silver.subscribers`, the only granted PII table. Gold, Lakebase, Genie and LLM prompts carry no customer PII.
  Recreating a metric view drops its grants: a re-run cut the app off (`INSUFFICIENT_PERMISSIONS`), so the job now re-applies them.
- **The model target changed with evidence.** I planned AUC 0.80. The simulator's true probabilities cap any model at 0.724, so
  0.80 was impossible. The gate is now: beat the baseline, AUC ≥ 0.70, lift ≥ 2.8× (about 90% of the ceiling). Caveat: I set these
  after seeing test results, so the pilot's first labelled month is the clean holdout.
- **Serving.** The endpoint is always on, so there is no cold start in a live call (it is stopped after the review). Reasons come from LightGBM's own SHAP
  values. One input contract (doubles) is used for training, batch and real time, so there is no train/serve skew.
- **Lakebase.** A snapshot sync of all active subscribers, because the app re-scores anyone live and 39k rows copy in seconds. Offers
  return through Lakehouse Sync, not custom ETL. The app can SELECT and INSERT offers, never UPDATE or DELETE them.
- **Semantic layer before Genie.** Genie reads governed metric views, so KPI definitions cannot drift. I added instructions only for
  diagnosed failures (the remaining miss is ambiguous wording). One fix came after Genie gave a confident wrong "why" answer.
- **App.** Dash, because the retention team is Python-only and the app is two screens. A React (apx) front end is the upgrade path.
  **Limit:** phase 1 runs as the app's service principal, so contact details show masked to agents too; phase 2 is on-behalf-of-user auth.
- **AI talking points are measured.** 20 High-risk customers, rule checks plus a Sonnet judge for grounding. The eval found a
  real bug (the model returned content blocks instead of text) and drove two prompt fixes: 15/20 → 17-20/20 across reruns and 20/20 on a holdout set, with 0 prices or PII in 100 answers.

## Business case
- **Who to call:** the top 10% risk list (about 3,900 customers) holds ~30% of next month's churners (best possible ~32%).
- **Value:** at today's capacity (about 4,000 contacts at a 25% save rate) that is ~51 saves a month. Each save keeps ~$615 a year of plan
  revenue, so a year of monthly campaigns keeps ~$380k, before agent time and offer cost. "Save rate" = churners reached who stay.
- **Target:** 1.6% needs ~105 saves a month, twice today's: ~12,400 contacts at today's 25% save rate, or ~9,300 if matched
  offers lift the save rate to 30% (~$770k a year). The capacity planner in the app shows this. The model finds the people;
  capacity and save rate are the retention team's decision.
- **Offers:** offers matched to the churn reason are accepted 35.6% vs 12.9% unmatched. **This offer history is synthetic seed data**
  (I seeded those rates), so it shows the mechanism, not a finding. The pilot measures the real rates.
- **Recommendation:** a national High-tier pilot in January, eight weeks, to measure the save rate, then size the team for 1.6%.

## Platform-first
Lakeflow SDP, Auto Loader, AI Functions, UC masks and grants, MLflow + UC registry, Model Serving + AI Gateway inference tables,
Lakebase synced tables + Lakehouse Sync, metric views, Genie + native benchmark, Databricks Apps resources. Custom code is the app,
the model training and these platform gaps:
the synced table and Lakehouse Sync (`src/02_lakebase.py`; the bundle's `synced_database_tables` targets a deprecated API, and the
newer `postgres_*` bundle resources are the next step), metric views (no bundle resource; a bundle SQL job), offer seeding.

## Phase 2 (designed, not built)
- **Per-agent identity:** on-behalf-of-user auth, so UC masks decide per agent (agents see contact details, analysts do not).
- **Live scoring that earns its cost:** feed same-day events (dropped calls, new tickets) into the live score; until then, scale the
  endpoint to zero after the demo.
- **Better offers from real outcomes:** agents record the reason the customer gives; pilot outcomes train an uplift model
  ("which offer works for whom"), replacing the seeded acceptance rates.
- **Production:** AI Gateway guardrails on the LLM, Lakebase objects as `postgres_*` bundle resources, and a `prod` target with its
  own catalog, promoted by CI (`bundle validate` + tests).
