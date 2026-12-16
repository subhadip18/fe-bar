# Evidence 01: Synthetic data generation

- **Job:** `northwave-01-generate-data` (bundle `northwave-churn`, target `dev`), serverless. Tasks `simulate` → `land_raw`.
- **Run date:** 2026-12-14, workspace profile `fevm`. Output: `/Volumes/northwave_telco/raw/landing/`.
- **Command:** `databricks bundle run generate_data -t dev`. Both tasks succeeded.

## Job output (task `land_raw`): monthly churn, all subscribers vs Coastal
```
SIMULATED 539770 subscriber-months
+----------+------+-------+---------+-----------+
|month     |active|churned|churn_pct|coastal_pct|
+----------+------+-------+---------+-----------+
|2025-12-01|50000 |682    |1.36     |1.2        |
|2026-01-01|49318 |1019   |2.07     |1.79       |
|2026-02-01|48299 |984    |2.04     |1.81       |
|2026-03-01|47315 |988    |2.09     |2.15       |
|2026-04-01|46327 |919    |1.98     |1.99       |
|2026-05-01|45408 |882    |1.94     |1.96       |
|2026-06-01|44526 |873    |1.96     |1.89       |
|2026-07-01|43653 |1059   |2.43     |4.09       |
|2026-08-01|42594 |1034   |2.43     |4.5        |
|2026-09-01|41560 |790    |1.9      |1.95       |
|2026-10-01|40770 |770    |1.89     |1.65       |
|2026-11-01|40000 |755    |1.89     |1.75       |
+----------+------+-------+---------+-----------+
DONE /Volumes/northwave_telco/raw/landing
```
How to read it: the baseline is about 2.0% a month. The Coastal backhaul incident (INC-0601, Jun 3 to Jul 28)
roughly doubles Coastal churn in Jul and Aug, because the hazard reacts to last month's dropped calls and
complaints. Dec 2025 is low because it has no prior-month signals.

## Independent validation (SQL over the landed files, `read_files`)
| Feed | Format | Rows |
|---|---|---|
| subscribers | CSV | 50,250 (50,000 + 250 injected duplicates) |
| usage | JSON | 540,802 |
| billing | CSV | 539,770 |
| tickets | JSON | 110,252 |
| _eval/ticket_labels | JSON | 110,252 (hidden ground truth for GenAI eval) |
| network_incidents | JSON | 5 |

Injected data-quality defects (the pipeline expectations must catch these):
| dup_subscribers | null_region | neg_data_gb | neg_amount | null_bill_sub | empty_ticket_text |
|---|---|---|---|---|---|
| 250 | 240 | 1,620 | 1,647 | 1,094 | 330 |

Ticket mix (true labels). The raw feed has free text only, with no category or sentiment:
| category | tickets | % negative |
|---|---|---|
| billing | 44,248 | 57.3 |
| network | 27,487 | 43.1 |
| device | 13,291 | 20.4 |
| general | 10,757 | 20.7 |
| plan | 10,686 | 20.5 |
| cancellation | 3,783 | 79.2 |

Referential integrity: 0 orphan tickets (every ticket's subscriber_id exists in subscribers).

Sample raw tickets:
```
TK-5be2647cf4 | NW-000017 | call | Noticed a few dropped calls near the train station in Coastal, can you…
TK-89fa9e3c04 | NW-000036 | call | Is there maintenance planned in Coastal? Signal was weak this morning.
```
All PII is synthetic (Faker): emails use `@example.com` and phone numbers use the reserved `555` exchange.
