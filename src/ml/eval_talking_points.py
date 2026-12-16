"""Eval of the app's AI talking points (Haiku): runs the app's own talking_points() on 20 High-risk subscribers.

Checks per answer
  deterministic: exactly 3 lines · no price / % / currency · no PII-like text (email, phone, subscriber id) · names the offer
  LLM judge (a stronger model, Sonnet): any fact not in the input facts? does it address the top churn driver?
Run: python src/ml/eval_talking_points.py --profile fevm   (prints a table + summary; ~1 min)
"""
import argparse
import json
import os
import re
import sys

ap = argparse.ArgumentParser()
ap.add_argument("--profile", required=True)
ap.add_argument("--n", type=int, default=20)
ap.add_argument("--holdout", action="store_true", help="the next 20 rows: not used while tuning the prompt")
ap.add_argument("--warehouse", default="e5cfeb2d4af90330")
ap.add_argument("--judge", default="databricks-claude-sonnet-5-5")
a = ap.parse_args()

os.environ.update(DATABRICKS_CONFIG_PROFILE=a.profile, LAKEBASE_ENDPOINT="unused", CHURN_ENDPOINT="unused",
                  LLM_ENDPOINT=os.getenv("LLM_ENDPOINT", "databricks-claude-haiku-5-5"), DATABRICKS_WAREHOUSE_ID=a.warehouse)
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(sys.argv[0])), "..", "..", "app"))
import backend as B  # noqa: E402  the app's code: same prompt, same model, same offer rule
from databricks.sdk.service.serving import ChatMessage, ChatMessageRole  # noqa: E402

SQL = (f"SELECT subscriber_id, plan, contract_type, tenure_months, top_reasons FROM northwave_telco.gold.churn_scores "
       f"WHERE risk_tier = 'High' ORDER BY xxhash64(subscriber_id) LIMIT {a.n} OFFSET {a.n if a.holdout else 0}")  # deterministic
r = B.w.statement_execution.execute_statement(statement=SQL, warehouse_id=a.warehouse, wait_timeout="50s")
cols = [c.name for c in r.manifest.schema.columns]
rows = [dict(zip(cols, v)) for v in r.result.data_array]
for row in rows:  # the SQL API returns strings; the app gets numbers from Postgres
    row["tenure_months"] = float(row["tenure_months"] or 0)

NAMES = {"network_credit": "network credit", "contract_renewal_bonus": "renewal", "plan_upgrade": "plan upgrade",
         "loyalty_discount": "loyalty discount", "device_upgrade": "device upgrade"}
PRICE = re.compile(r"[$€£]|\d+\s*%|\b\d+(\.\d+)?\s*(dollars|usd|off)\b", re.I)
PII = re.compile(r"@|\+?\d[\d\s().-]{7,}\d|NW-\d+", re.I)
JUDGE = ("You grade talking points written for a telco retention agent. FACTS are the only things known about the customer. "
         "Reply with JSON only: {\"invented_fact\": true|false, \"addresses_driver\": true|false, \"why\": \"<10 words\"}. "
         "invented_fact = a line states something about the customer or the offer terms that is not in FACTS "
         "(empathy and general suggestions are fine). addresses_driver = a line responds to the FIRST churn driver.")


def judge(facts, text):
    out = B.w.serving_endpoints.query(name=a.judge, max_tokens=800, messages=[
        ChatMessage(role=ChatMessageRole.SYSTEM, content=JUDGE),
        ChatMessage(role=ChatMessageRole.USER, content=f"FACTS: {facts}\nTALKING POINTS:\n{text}")])
    content = B.reply_text(out.choices[0].message.content)
    m = re.search(r"\{.*\}", content, re.S)
    if not m:
        raise RuntimeError(f"judge returned no JSON: {content!r:.300}")
    return json.loads(m.group(0))


res = []
for row in rows:
    offer = B.recommended_offer(row["top_reasons"])
    text = B.talking_points(row, offer)
    lines = [x for x in text.splitlines() if x.strip()]
    c = {"3_lines": len(lines) == 3, "no_price": not PRICE.search(text), "no_pii": not PII.search(text),
         "names_offer": NAMES[offer] in text.lower()}
    j = judge(f"{row['plan']} plan, {row['contract_type']}, tenure {row['tenure_months']} months, drivers: "
              f"{row['top_reasons']}, offer: {offer.replace('_', ' ')}", text)
    if not (isinstance(j.get("invented_fact"), bool) and isinstance(j.get("addresses_driver"), bool)):
        raise RuntimeError(f"judge returned non-boolean verdicts: {j}")
    c["grounded"], c["on_driver"] = not j["invented_fact"], j["addresses_driver"]
    res.append((row["subscriber_id"], offer, c, j.get("why", "")))
    print(f"{row['subscriber_id']} {offer:22s} " + " ".join(f"{k}={'Y' if v else 'N'}" for k, v in c.items())
          + ("" if all(c.values()) else f"  | {j.get('why', '')} | {text[:160]!r}"))

keys = list(res[0][2])
print("\nSUMMARY n=%d  " % len(res) + "  ".join(f"{k} {sum(x[2][k] for x in res)}/{len(res)}" for k in keys)
      + f"  all_pass {sum(all(x[2].values()) for x in res)}/{len(res)}")
