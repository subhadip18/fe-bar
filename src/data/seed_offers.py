"""Seed synthetic retention-offer history (Aug-Nov 2026) into Lakebase retention_ops.retention_offers.

Usage:  python src/data/seed_offers.py --profile fevm [--n 6000]
Written through the same Postgres table the app writes to, so it reaches UC and Genie by the same
Lakehouse Sync path as real agent actions. Idempotent: skips if seeded rows exist (agents @northwave.example).

Story (what managers and Genie should discover): offers MATCHED to the subscriber's top churn reason are
accepted far more often (network credit for network complainers, renewal bonus near contract end, plan
upgrade for overage). Blanket loyalty discounts work modestly everywhere. 25% of offers are deliberately
off-script, so the data contains matched vs unmatched comparisons for each offer type.
Simplification: score-at-offer uses the current (Nov) score, and only currently active subscribers are sampled.
"""
import argparse, random
from datetime import datetime, timedelta
import psycopg
from databricks.sdk import WorkspaceClient

ENDPOINT = "projects/northwave-retention/branches/production/endpoints/primary"
OFFERS = ["network_credit", "contract_renewal_bonus", "plan_upgrade", "loyalty_discount", "device_upgrade"]
MATCH = [("Network", "network_credit"), ("Dropped calls", "network_credit"), ("Region with network", "network_credit"),
         ("Contract ends", "contract_renewal_bonus"), ("Month-to-month", "contract_renewal_bonus"),
         ("Overage", "plan_upgrade"), ("overage", "plan_upgrade"),
         ("late", "loyalty_discount"), ("autopay", "loyalty_discount"), ("support", "loyalty_discount")]
P_ACCEPT_MATCHED = {"network_credit": .42, "contract_renewal_bonus": .38, "plan_upgrade": .35,
                    "loyalty_discount": .24, "device_upgrade": .18}
P_ACCEPT_UNMATCHED = {"loyalty_discount": .20}  # discounts help a little anywhere; everything else ~12%
NOTE = {"network_credit": "Offered bill credit for network issues", "contract_renewal_bonus": "Offered renewal bonus",
        "plan_upgrade": "Offered bigger data plan at same price", "loyalty_discount": "Offered 15% loyalty discount",
        "device_upgrade": "Offered early device upgrade", "no_offer": "Customer not eligible / declined to talk"}

ap = argparse.ArgumentParser()
ap.add_argument("--profile", required=True)
ap.add_argument("--n", type=int, default=6000)
a = ap.parse_args()
w = WorkspaceClient(profile=a.profile)
conn = psycopg.connect(host=w.postgres.get_endpoint(ENDPOINT).status.hosts.host, dbname="databricks_postgres",
                       user=w.current_user.me().user_name, sslmode="require",
                       password=w.postgres.generate_database_credential(endpoint=ENDPOINT).token)

if conn.execute("SELECT count(*) FROM retention_ops.retention_offers WHERE agent_email LIKE '%%@northwave.example'"
                ).fetchone()[0]:
    raise SystemExit("seed already present: skipping (idempotent)")

subs = conn.execute("SELECT subscriber_id, top_reasons, churn_probability, risk_tier, model_version "
                    "FROM gold.lb_retention_scores WHERE risk_tier IN ('High', 'Medium')").fetchall()
rnd = random.Random(7)
start, span = datetime(2026, 8, 1, 8), (datetime(2026, 11, 30, 18) - datetime(2026, 8, 1, 8)).total_seconds()
rows = []
for sid, reasons, p, tier, ver in rnd.sample(subs, min(a.n, len(subs))):
    primary = (reasons or "").split(";")[0]
    matched = next((o for k, o in MATCH if k in primary), rnd.choice(OFFERS))
    if rnd.random() < 0.05:
        offer = "no_offer"
    else:
        offer = matched if rnd.random() < 0.75 else rnd.choice([o for o in OFFERS if o != matched])
    created = start + timedelta(seconds=rnd.random() * span)
    if offer == "no_offer":
        outcome = "declined"
    elif created > datetime(2026, 11, 23) and rnd.random() < 0.5:
        outcome = "pending"
    elif rnd.random() < 0.15:
        outcome = "no_answer"
    else:
        pa = P_ACCEPT_MATCHED[offer] if offer == matched else P_ACCEPT_UNMATCHED.get(offer, .12)
        outcome = "accepted" if rnd.random() < pa else "declined"
    updated = created if outcome == "pending" else created + timedelta(hours=rnd.random() * 72)
    rows.append((sid, f"agent{rnd.randint(1, 12):02d}@northwave.example", offer, outcome, p, tier, ver,
                 NOTE[offer], created, updated))

with conn.cursor() as cur:
    cur.executemany("INSERT INTO retention_ops.retention_offers (subscriber_id, agent_email, offer_type, outcome, "
                    "churn_probability_at_offer, risk_tier_at_offer, model_version, notes, created_at, updated_at) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)", rows)
conn.commit()
for r in conn.execute("SELECT offer_type, count(*) n, round(100.0 * avg((outcome = 'accepted')::int), 1) accept_pct "
                      "FROM retention_ops.retention_offers WHERE agent_email LIKE '%%@northwave.example' "
                      "GROUP BY 1 ORDER BY 3 DESC").fetchall():
    print("SEEDED", r)
print("SEEDED total", len(rows))
