"""Real-time endpoint check: correctness against batch scores + latency (the app's call pattern).

Usage:  python src/ml/endpoint_check.py --profile fevm --endpoint <name> [--warehouse <id>] [--n 100]
Auth goes through the Databricks SDK profile (no tokens handled here). Reads feature rows from
gold.subscriber_current cast to DOUBLE (the model's input contract), sends single-subscriber requests
like the app does, and compares each live score with gold.churn_scores from the batch job.
"""
import argparse, json, statistics, time
from databricks.sdk import WorkspaceClient

NUMERIC = ["data_gb", "voice_minutes", "dropped_calls", "roaming_days", "plan_fee", "overage_charge",
           "amount_due", "days_late", "tickets", "network_tickets", "billing_tickets", "negative_tickets",
           "cancel_intent", "tenure_months", "months_to_contract_end", "dropped_calls_3m",
           "network_tickets_3m", "negative_tickets_3m", "late_payments_3m", "overage_months_3m", "autopay"]
CATEGORICAL = ["region", "plan", "contract_type", "device_tier"]

ap = argparse.ArgumentParser()
ap.add_argument("--profile", required=True)
ap.add_argument("--endpoint", required=True)
ap.add_argument("--warehouse", default="e5cfeb2d4af90330")
ap.add_argument("--catalog", default="northwave_telco")
ap.add_argument("--n", type=int, default=100)
a = ap.parse_args()
w = WorkspaceClient(profile=a.profile)

cols = ", ".join([f"CAST(c.{c} AS DOUBLE) AS {c}" for c in NUMERIC] + [f"c.{c}" for c in CATEGORICAL])
sql = (f"SELECT c.subscriber_id, s.churn_probability AS batch_p, {cols} FROM {a.catalog}.gold.subscriber_current c "
       f"JOIN {a.catalog}.gold.churn_scores s USING (subscriber_id) ORDER BY s.risk_rank LIMIT {a.n}")
res = w.statement_execution.execute_statement(statement=sql, warehouse_id=a.warehouse, wait_timeout="50s")
names = [c.name for c in res.manifest.schema.columns]
rows = [dict(zip(names, r)) for r in res.result.data_array]


def record(r):
    return {k: (None if r[k] is None else float(r[k])) for k in NUMERIC} | {k: r[k] for k in CATEGORICAL}


def call(records):
    t = time.perf_counter()
    out = w.serving_endpoints.query(name=a.endpoint, dataframe_records=records)
    return (time.perf_counter() - t) * 1000, out.predictions


call([record(rows[0])])  # warm-up (endpoint is always-on; this only primes the client connection)
lat, diffs, sample = [], [], None
for r in rows:
    ms, pred = call([record(r)])
    lat.append(ms)
    diffs.append(abs(pred[0]["churn_probability"] - float(r["batch_p"])))
    sample = sample or (r["subscriber_id"], record(r), pred[0])
batch_ms, batch_pred = call([record(r) for r in rows[:50]])

q = statistics.quantiles(lat, n=20)
print(f"ENDPOINT {a.endpoint}: {len(lat)} sequential single-subscriber requests (client-side, incl. network)")
print(f"  latency ms  p50={statistics.median(lat):.0f}  p95={q[18]:.0f}  min={min(lat):.0f}  max={max(lat):.0f}")
print(f"  batch of 50 subscribers in one request: {batch_ms:.0f} ms ({len(batch_pred)} predictions)")
print(f"  live vs batch score: max |diff| = {max(diffs):.6f} across {len(diffs)} subscribers")
sid, req, resp = sample
print(f"\nSAMPLE REQUEST ({sid}, no PII):\n{json.dumps({'dataframe_records': [req]})}")
print(f"SAMPLE RESPONSE:\n{json.dumps({'predictions': [resp]})}")
