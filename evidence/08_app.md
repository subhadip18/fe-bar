# Evidence 08: Databricks App "northwave-retention" (Dash, gunicorn)

- **Bundle resource** `apps.retention_app`, source `app/` (`app.py` callbacks, `views.py` layouts, `backend.py` data access).
- **Identity (phase 1):** the app's service principal. Every permission it holds is declared in `databricks.yml`: warehouse
  CAN_USE, churn endpoint + LLM CAN_QUERY, Genie CAN_RUN, Lakebase CONNECT, `uc_securable` SELECT on `silver.subscribers` + the
  3 metric views. Postgres grants come from `src/02_lakebase.py --grant-app`: SELECT on scores, SELECT+INSERT on offers.
- **Access:** bundle `permissions` give CAN_USE to `retention_agents` and `retention_analysts` only.

## Deployment log (`databricks apps logs northwave-retention`, 2026-12-16, after the talking-points fix)
```
02:47:54Z [BUILD] Updated file: python/source_code/backend.py
02:47:54Z [BUILD] Requirements have not changed. Skipping installation.
02:47:54Z [BUILD] Starting app with command: [gunicorn app:server --workers 2 --threads 4 --bind 0.0.0.0:8000 --timeout 60]
02:47:55Z [APP] [INFO] Starting gunicorn 23.0.0 | Listening at: http://0.0.0.0:8000 | Using worker: gthread
02:47:57Z [BUILD] Deployment successful            (app_status RUNNING, deployment SUCCEEDED)
```
Earlier request log from my click-through (2026-12-15, IP removed): `"POST /_dash-update-component HTTP/1.1" 200 20115` ...

## Click-through in the browser (2026-12-15)
| View | Check | Result |
|---|---|---|
| Agent | High-risk queue (Lakebase), region + "contract ending" filters | 25 rows, filters work, last-offer badges |
| Agent | Live re-score from the champion endpoint, timed in the app | **117-172 ms** end to end (target < 300 ms met) |
| Agent | Contact via UC as the app SP | `K*** N*** · ***-***-2450`: masked (SP is not in `retention_agents`) |
| Agent | Recommended offer + evidence | "Network credit · accepted 42.7% when matched to this reason" |
| Agent | Save offer → history + queue badge | "Saved offer #6012", history refreshes, highlight kept |
| Manager | KPI tiles from metric views | Nov churn 1.89% (observed), MRR lost $40,355, High-tier MRR $200,880 |
| Manager | Capacity planner (expected churn from model scores) | today 1.87% expected; 4k @ 25% → 1.74%; 12k @ 36% → 1.49% (1.6% needs ~105 saves: evidence 04) |

"Save rate" in the planner = share of the *expected churners reached* that are saved, not share of contacts.

## Write path: app → Lakebase → Lakehouse Sync → Unity Catalog (Genie-visible)
```
SELECT offer_id, subscriber_id, offer_type, outcome, risk_tier_at_offer, created_at FROM gold.retention_offers WHERE offer_id >= 6004
6004 NW-046702 network_credit   pending High 2026-12-15T08:40:57Z
6012 NW-048333 loyalty_discount pending High 2026-12-15T09:45:20Z
```
The agent identity comes from the `X-Forwarded-Email` header (agent column omitted here), so every offer is attributable.

## AI talking points: measured (`src/ml/eval_talking_points.py`, 20 High-risk subscribers, 2026-12-16)
The script runs the app's own `talking_points()` (Haiku). Checks: 3 lines, no price, no PII, names the offer; a Sonnet judge
checks grounding (no fact outside the input) and that line 1 answers the first churn driver.
```
tuning set (20 fixed rows)
  run 1 original prompt           3_lines 18/20 no_price 20/20 no_pii 20/20 names_offer 19/20 grounded 19/20 on_driver 19/20  all_pass 15/20
  run 2 format + driver rules     3_lines 20/20 no_price 20/20 no_pii 20/20 names_offer 20/20 grounded 18/20 on_driver 20/20  all_pass 18/20
  run 3 + "no offer terms"        all checks 20/20 except grounded 19/20                                                   all_pass 19/20
  run 4 same prompt, stricter offer-name check   3_lines 19/20 grounded 18/20, rest 20/20                                  all_pass 17/20
holdout (next 20 rows, never used for tuning)
  run 5 final prompt              3_lines 20/20 no_price 20/20 no_pii 20/20 names_offer 20/20 grounded 20/20 on_driver 20/20  all_pass 20/20
```
Runs 3 and 4 differ only by model randomness, so I report 17-20/20 rather than one number. Across all 100 answers: 0 prices, 0 PII.
Typical miss: the judge flags an unstated claim, e.g. "Claims plan 'fits your needs'".
Bug found by run 1: the model sometimes returns content blocks instead of a string, which broke the panel. Fixed with
`backend.reply_text()` and a regression test (`tests/test_app_wiring.py`, now 7 tests). Sample for the demo customer:
```
- I'm sorry the dropped calls this month have been frustrating, especially when reliable calling is what you depend on.
- Your network complaint and the unhappy support contact both show this has been a real struggle, and I appreciate you telling us about it.
- I'd recommend the network credit offer for you, as a way to show we value your 19 months with us while we work on your connection.
```

## Bugs found in the click-through, each fixed test-first (`tests/test_app_wiring.py`, offline, < 1 s)
1. Empty queue: it listened to an output that only exists after a customer is opened → listens to a static `saved` store.
2. Endless manager spinners: the loader fired before the page existed → a ready-store inside the page triggers it.
3. History not refreshing: the same class of bug → a ready-store inside the detail panel.
4. Cursor jumping in notes: `dcc.Loading` re-mounted the panel per keystroke → `target_components` + debounced notes.
5. Double save: a disabled-button guard needed 2 clicks → a **server-side** guard (identical offer within 60 s is not written;
   live test: #6024 created, identical resubmit → "already saved", different notes → #6025).

## Review gate, 2026-12-15
Before calling the build done I had a separate AI code-review agent (not the session that wrote the code) review it read-only.
Scope: app code, bundle permissions, governance SQL, Lakebase DDL and grants, AI prompts, secrets. **No secrets found.** It raised
13 findings (3 blocking); I fixed 12, re-verified each, and deferred 1 (LLM guardrails) to phase 2. The ones that changed the design:
| # | Finding (severity) | Fix | Verified |
|---|---|---|---|
| 1 | Dedupe race across gunicorn threads (BLOCKING) | `pg_advisory_xact_lock` per subscriber+agent in the same txn | PASS |
| 2 | Offers saved with a fallback identity (BLOCKING) | save refused without `X-Forwarded-Email` | PASS |
| 3 | No app access control declared (BLOCKING) | bundle `permissions`: CAN_USE for the 2 groups only | PASS |
| 4 | Analysts could read raw ticket text | REVOKE on `silver.tickets_enriched` for analysts | PASS |
| 5 | Browser value entered the LLM prompt | validated against `OFFERS`; SYSTEM/USER split | PASS |
| 6 | Schema-wide gold SELECT exposed the inference log | per-table grants | PASS |
| 7 | String-built GRANT; unneeded sequence USAGE | `psycopg.sql.Identifier`; temp role: INSERT OK, DELETE denied | PASS |
Smaller fixes: DB error text no longer logged (type + SQLSTATE only), notes length CHECK in the DB, contact label, host cache.
Phase 2: AI Gateway guardrails on the LLM, plus the reviewer's suggestions (request-id idempotency column, on-behalf-of-user auth).
