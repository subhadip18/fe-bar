# Evidence 02: Lakeflow pipeline (bronze → silver + GenAI → gold)

- **Pipeline:** `northwave-02-churn-pipeline` (serverless, batch / triggered), id `2475582b-f63c-4e78-a8cc-91d1b22652ed`.
- **Source:** `src/pipeline/{bronze,silver,silver_tickets_ai,gold}.sql`, deployed by the bundle. Run date 2026-12-14, profile `fevm`.
- **Update 1** `1c26a2`: COMPLETED, 13 flows. `silver.tickets_enriched` took 14.5 min (110k LLM calls) and everything else under 10 s.
- **Update 2** `e0353b`: COMPLETED after two changes, column masks and the usage-rule fix below. **0 tickets re-sent to the LLM.**
- **Updates 3-4** `b1e9d0`, `b663ba` (2026-12-15): billing-month parse fix + `valid_month` FAIL-UPDATE guard. **Update 5** `3a7689`
  (2026-12-16): `gold.retention_offers` moved out of the pipeline (its source only exists after Lakehouse Sync). All 5 COMPLETED.

## Expectations in the latest update `3a7689` (event_log TVF, 2026-12-16)
```
silver.billing      has_subscriber DROP 1,094 · non_negative_amount DROP 1,647 · valid_month FAIL-UPDATE 0 of 539,770
silver.subscribers  region_present WARN 240 · valid_contract 0 · valid_subscriber_id 0
silver.usage        valid_meter_reading WARN 1,615 (nulled, rows kept) · has_subscriber 0 · valid_month FAIL-UPDATE 0
```

## Run log (update 1, abridged)
```
06:47:46 Flow 'bronze.{subscribers,usage,billing,tickets,network_incidents}' has COMPLETED.
06:47:56 Flow 'silver.{subscribers,usage,billing,network_incidents}' has COMPLETED.
07:02:24 Flow 'silver.tickets_enriched' has COMPLETED.
07:02:33 Flow 'gold.{subscriber_monthly_features,churn_kpis_monthly,subscriber_current}' has COMPLETED.
07:02:33 Update 1c26a2 is COMPLETED.
```

## Row counts after update 2
| Table | Rows | Note |
|---|---|---|
| bronze.subscribers → silver.subscribers | 50,250 → 50,000 | 250 CRM duplicates removed |
| bronze.usage → silver.usage | 540,802 → 539,770 | 1,032 duplicate records removed; 1,615 bad readings nulled, rows kept |
| bronze.billing → silver.billing | 539,770 → 537,031 | orphan + negative invoices dropped |
| bronze.tickets → silver.tickets_enriched | 110,252 → 109,922 | 330 empty tickets dropped before any LLM call |
| gold.subscriber_monthly_features | 538,155 (upd 1) → 539,770 | 489,770 labelled rows, 2.06% next-month churn |
| gold.subscriber_current | 39,245 | matches active subscribers at end of Nov 2026 exactly |
| gold.churn_kpis_monthly | 855 | month × region × plan × contract |

## Expectations (event log, update 1). Every injected defect class was caught.
| Dataset | Expectation | Action | Passed | Failed | Injected |
|---|---|---|---|---|---|
| silver.subscribers | valid_subscriber_id | DROP | 50,000 | 0 | n/a |
| silver.subscribers | region_present | WARN | 49,760 | 240 | 240 null regions |
| silver.billing | has_subscriber | DROP | 538,676 | 1,094 | 1,094 orphans |
| silver.billing | non_negative_amount | DROP | 538,123 | 1,647 | 1,647 negatives |
| silver.usage | non_negative_data | DROP | 538,155 | 1,615 | 1,620 (5 were duplicates) |
| silver.tickets_enriched | has_text | DROP | 109,922 | 330 | 330 empty |
| silver.tickets_enriched | ai_labeled | WARN | 109,922 | 330 | same 330. 0 LLM errors on real tickets |

**Decision, made after reviewing run 1:** `non_negative_data` DROP removed 108 subscribers' November row, so they
vanished from `gold.subscriber_current` and agents could never see them (39,137 instead of 39,245). One bad meter
reading should not hide a customer, so the rule became `valid_meter_reading` WARN with the value nulled. Update 2
restored all 39,245. Bills keep DROP, because a negative invoice is corrupt as a whole.

## GenAI step: ai_query accuracy against the hidden ground truth (109,922 tickets)
Endpoint `databricks-gpt-oss-120b`, one call per ticket, JSON-schema structured output. The Claude endpoints on this
workspace rejected every `responseFormat` (json_schema, json_object, DDL), tested one row each before the pipeline was built.

| Metric | Value |
|---|---|
| LLM errors (`ai_error` not null) | 0 |
| Category accuracy | **98.85%** |
| Sentiment accuracy | **99.01%** |
| cancel_intent recall (true cancellations caught) | 100.0% |
| cancel_intent "precision" vs cancellation category | 36.0%, see note |

| Category | Precision | Recall | Support |
|---|---|---|---|
| billing | 97.2 | 100.0 | 44,127 |
| network | 100.0 | 100.0 | 27,403 |
| device | 100.0 | 100.0 | 13,239 |
| general | 100.0 | 100.0 | 10,731 |
| plan | 100.0 | 89.9 | 10,655 |
| cancellation | 100.0 | 95.2 | 3,767 |

Top confusions: plan→billing 1,079 ("promo price on {plan} ended and my bill jumped" is genuinely both) and
cancellation→billing 181.
Note on cancel_intent: the model also flags threats to leave inside billing and network complaints ("Fix this or I am
leaving", "thinking about switching carriers"). Ground truth only marks explicit cancellation requests, so this
"false positive" is a real churn signal, and it is kept as a model feature.

## Cost control
`silver.tickets_enriched` is a streaming table. Update 2 processed 0 new ticket rows (event log: all 109,922 output
rows belong to update 1), so each ticket is paid for once and later batch runs only label new tickets.
