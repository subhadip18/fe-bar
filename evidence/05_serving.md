# Evidence 05: Real-time Model Serving endpoint

- **Endpoint:** `dev_subhadip_chanda_northwave-churn-scoring` (bundle resource `churn_endpoint`; development mode adds the prefix).
- **Serves:** `northwave_telco.gold.churn_model` **v4** (= @champion), workload Small, **scale-to-zero off**, so the live
  customer demo has no cold start. It bills continuously and is stopped after the review.
- **Monitoring:** AI Gateway inference table `northwave_telco.gold.churn_endpoint_payload` (not granted to either group).
- **Check:** `python src/ml/endpoint_check.py --profile fevm --endpoint <name>`, run 2026-12-15 from my laptop. State on 2026-12-16: `READY`, v4.

## Output
```
ENDPOINT: 100 sequential single-subscriber requests (client-side, laptop -> Azure, incl. network)
  latency ms  p50=354  p95=443  min=336  max=498
  batch of 50 subscribers in one request: 406 ms (50 predictions)
  live vs batch score: max |diff| = 0.000000 across 100 subscribers
NETWORK BASELINE (lightweight GET to the same workspace, 30 calls): p50=332 ms  min=318 ms

Server side, from the inference table (execution_duration_ms):
  Databricks App (service principal)   n=  6  p50=16 ms  p95=20 ms  max=20 ms  ok=6
  laptop (endpoint_check.py)           n=103  p50=15 ms  p95=35 ms  max=74 ms  ok=103
```

## Sample request / response (top-ranked subscriber, no PII)
```json
{"dataframe_records": [{"data_gb": 6.15, "voice_minutes": 525.0, "dropped_calls": 11.0, "roaming_days": 0.0, "plan_fee": 35.0,
  "overage_charge": 11.5, "amount_due": 76.5, "days_late": 0.0, "tickets": 1.0, "network_tickets": 1.0, "billing_tickets": 0.0,
  "negative_tickets": 1.0, "cancel_intent": 0.0, "tenure_months": 19.0, "months_to_contract_end": null, "dropped_calls_3m": 7.0,
  "network_tickets_3m": 2.0, "negative_tickets_3m": 1.0, "late_payments_3m": 0.0, "overage_months_3m": 2.0, "autopay": 0.0,
  "region": "Rural East", "plan": "Basic", "contract_type": "month-to-month", "device_tier": "Premium"}]}
```
```json
{"predictions": [{"churn_probability": 0.2516,
  "top_reasons": "Dropped calls this month; Network complaint this month; Unhappy support contact this month"}]}
```

## How to read this
- **Correctness:** live equals batch for 100 subscribers: one registered artifact, one input contract (numerics as DOUBLE),
  no train/serve skew. Every score explains itself with the top-3 reasons.
- **Latency:** the model takes about 15 ms. The laptop's 354 ms is network (a no-op call costs 332 ms). The target was score
  latency *from the app*: measured in the app at **117-172 ms end to end** (evidence 08), so the < 300 ms target is met.
- **Batching:** 50 subscribers cost about the same as one, so refreshing a whole queue page in one call is cheap.

## Promotion (an endpoint does not follow the alias)
Train → gate → `@champion` moves → set bundle variable `champion_version` → `bundle deploy` → re-run `endpoint_check.py`
(live must equal batch) → re-run `batch_score`.
