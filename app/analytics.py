"""Analytical reads via the SQL warehouse: governed metric views (manager KPIs) and UC contact lookup.
Runs as the app's service principal, so UC column masks on silver.subscribers always apply (phase 2: on-behalf-of user)."""
import time
from functools import lru_cache

from databricks import sql

from backend import G, WAREHOUSE, pg, w


def wh(query, params=None):
    cfg = w.config
    with sql.connect(server_hostname=cfg.host.replace("https://", ""), http_path=f"/sql/1.0/warehouses/{WAREHOUSE}",
                     credentials_provider=lambda: cfg.authenticate) as conn, conn.cursor() as cur:
        cur.execute(query, params or {})
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, r)) for r in cur.fetchall()]


def contact(sid):
    rows = wh("SELECT first_name, last_name, phone FROM northwave_telco.silver.subscribers WHERE subscriber_id = :sid",
              {"sid": sid})
    return rows[0] if rows else None


@lru_cache(maxsize=1)
def manager_kpis(_bucket):  # _bucket = time slot, so results refresh every 10 min
    k = wh(f"SELECT `Month` m, MEASURE(`Churn Rate`) cr, MEASURE(`MRR Lost`) lost, MEASURE(`Active Subscribers`) n "
           f"FROM {G}.churn_metrics GROUP BY ALL ORDER BY m DESC LIMIT 2")
    r = wh(f"SELECT MEASURE(`MRR`) mrr, MEASURE(`Expected MRR Loss`) exp FROM {G}.risk_metrics WHERE `Risk Tier`='High'")
    trend = wh(f"SELECT `Month` m, `Region` region, MEASURE(`Churn Rate`) cr FROM {G}.churn_metrics "
               f"WHERE `Region` <> 'Unknown' GROUP BY ALL ORDER BY m")
    offers = wh(f"SELECT `Offer Type` offer, `Matched To Primary Reason` matched, MEASURE(`Acceptance Rate`) ar FROM "
                f"{G}.offer_metrics WHERE `Offer Type` <> 'no_offer' GROUP BY ALL")
    return k, r[0], trend, offers


@lru_cache(maxsize=1)
def score_curve(_bucket):
    """Churn probabilities sorted desc: expected churners reached by working the top-N list."""
    with pg() as c:
        return [float(r["churn_probability"]) for r in
                c.execute("SELECT churn_probability FROM gold.lb_retention_scores ORDER BY churn_probability DESC")]


def slot():
    return int(time.time() // 600)
