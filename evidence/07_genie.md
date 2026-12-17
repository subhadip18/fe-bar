# Evidence 07: Semantic layer + Genie space

- **Semantic layer:** `src/03_semantic_layer.sql`, applied by bundle job `northwave-04-semantic-layer` (TERMINATED SUCCESS).
  Metric views `gold.churn_metrics`, `gold.risk_metrics`, `gold.offer_metrics` plus view `gold.network_incidents`.
- **Latest run 2026-12-16**, after `gold.retention_offers` moved from the pipeline into this job (its source only exists once
  Lakehouse Sync runs): SUCCESS; `gold.retention_offers` 6,027 rows (max offer_id 6032); `offer_metrics` acceptance matched
  35.6% (1,252 of 3,519 resolved) vs unmatched 12.9% (148 of 1,151, `no_offer` excluded); the 2 group grants re-applied.
- **Incident 2026-12-17:** that re-run dropped every grant on the 3 metric views: `CREATE OR REPLACE` on a metric view makes a new
  object. The manager view failed (`INSUFFICIENT_PERMISSIONS ... does not have SELECT on ... gold.churn_metrics`, warehouse query
  history). Fix: task `reapply_grants` (`src/03b_view_grants.sql`) now runs after every apply; re-run, then SHOW GRANTS:
  `churn_metrics | risk_metrics | offer_metrics: app SP SELECT, retention_agents SELECT, retention_analysts SELECT`.
- **Genie space:** "NorthWave Retention Analyst", id `01f1f858fde016c0bf0ffdb69c5f347f`, built by `src/04_genie.py` (idempotent).
  Sources: the 3 metric views + incidents view only (raw facts left out so KPIs cannot be re-derived differently; no PII reachable).
- **Offers reach Genie natively:** app writes → Lakebase `retention_ops.retention_offers` → **Lakehouse Sync** (CDC, Beta)
  → `silver.lb_retention_offers_history` (6,000 seeded inserts landed in about 1 min) → view `gold.retention_offers` (latest image, no notes).

## Metric views checked against the six business questions (MEASURE queries, 2026-12-15)
```
Q2 High tier, contract ending next 60 days: Basic 210 | Plus 183 | Unlimited 29 | Family 12
Q3 High tier with a network complaint in the last 3 months: 33.2% (1,304)
Q4 acceptance (High tier at offer): network_credit 37.7% | plan_upgrade 31.1% | renewal_bonus 28.6% | loyalty_discount 25.4% | device 8.8%
   matched to primary churn reason: 35.6% vs unmatched 12.9%
Q5 High-tier MRR: $200,880 (expected next-month loss $10,373)
Q6 churn rate: month-to-month 2.80% | 12-month 1.92% | 24-month 0.93%
Coastal churn: Jun 1.86% → Jul 4.08% → Aug 4.49% → Sep 1.96%
```
Data-quality catch: Region 'Unknown' (240 records with a missing CRM region) topped the Q1 ranking (+2.11 pt) purely from small-sample noise,
so an instruction excludes it from regional rankings unless asked.

## Benchmark: 12 questions (2 phrasings × 6), native Genie eval (Beta), every SQL executed before upload
| Run | Correct | What changed before the run |
|---|---|---|
| 1 `01f1f858ffea…` | **8/12** | baseline |
| 2 `01f1f859ea1d…` | **11/12** | +2 instructions (plural "which regions" = full ranking; ratios stay fractions), fixed one wrong ground truth |
| 3 `01f1f85c376b…` | **11/12** | +1 instruction ('no_offer' is not an incentive, so exclude it from offer rankings) |
| 4 `01f1f86c2030…` | **11/12** | +2 instructions (incident overlap, 1-month churn lag) + 1 example: regression check |

Diagnosis of every miss (from `genie-get-eval-result-details`: generated SQL vs expected result):
- Run 1, Q1 ×2: Genie returned only the top region → missing rows. Fixed by the ranking instruction.
- Run 1, "Percentage of high-risk… complaint": Genie returned 33.2 vs 0.332 (`SINGLE_CELL_DIFFERENCE`). Fixed by the fraction convention.
- Run 1, "Which offer has **the** highest…": **my ground truth was wrong** (returned all 5 offers for a singular question). Fixed to `LIMIT 1`.
- Run 2, "Rank offer types…": Genie ranked 'no_offer' as a 6th type (`RESULT_EXTRA_ROWS`). Fixed by the no_offer rule.
- Run 3, "Compare churn rate by region… **where did it rise most?**": returns either the full ranking (run 2, pass) or the single
  top region (run 3, fail). The wording supports both readings, so tuning stopped here rather than over-fitting one sentence.

Status per question across runs: 9 questions passed every run after their fix; the one remaining miss is wording-ambiguous.

## Free-form "why" question: a quality finding (not covered by the benchmark)
Q: *"Why did Coastal churn spike in July 2026?"* Genie answer, verbatim excerpt:
> churned subscribers rose from **166** in **2026-06-01** to **358** in **2026-07-01**, and churn rate increased from **1.86%** to **4.08%**
> … There are **no July network incidents recorded** … average dropped calls changed only slightly from **5.40** to **5.48**, so this
> result does not show a clear network-driven reason for the July spike.

The numbers are right but **the conclusion is wrong**: INC-0601 (Coastal backhaul degradation) ran **Jun 3 to Jul 28**, so it overlapped
July but did not *start* in July. June was already degraded, and churn lags the network problem by about a month.
Genie compared two degraded months and filtered incidents by start date. Verified with `churn_metrics` (Coastal):
```
month       avg dropped calls   churn %
2026-04     0.76                1.99
2026-05     0.75                1.95
2026-06     5.40  <- incident   1.86
2026-07     5.48  <- incident   4.08  <- churn reacts
2026-08     0.75                4.49  <- churn reacts
2026-09     0.78                1.96
```

**Fix (2026-12-15):** two instructions, *"an incident affects every month it OVERLAPS"* and *"churn reacts with about a
1-month lag: compare with months BEFORE the incident"*, plus one worked example of the overlap pattern on a *different* region
(Rural East), so Genie learns the method, not the Coastal answer. Space content now lives in `src/genie_content.py`.
Same question asked again, Genie answer verbatim:
> Coastal's churn spike in **July 2026** coincided with the same **major network incident** that was already affecting the region in
> **June**: **INC-0601** (backhaul fiber degradation affecting **41 cell sites**). In July, churn rose to **4.08%** with **358** churned
> subscribers and **19,760 USD** in lost monthly revenue, while network complaint share stayed elevated at **17.3%** and average dropped
> calls remained high at **5.48**, versus **1.95%**, **4.6%**, and **0.75** in May before the incident. This pattern suggests the July
> spike aligned with sustained network disruption rather than a one-month issue.

Correct cause, correct baseline (May), correct overlap. Regression check after this change: **eval 4 `01f1f86c2030…` = 11/12**,
the same single miss (the ambiguous "where did it rise most?" wording), so the new instructions broke nothing.
