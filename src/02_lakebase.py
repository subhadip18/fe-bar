"""Lakebase (operational serving) setup + read/write check. Idempotent.

Usage:  python src/02_lakebase.py --profile fevm [--check]

1. Synced table (SNAPSHOT) gold.churn_scores -> Postgres gold.lb_retention_scores: scores, tiers, reasons and model
   features for every active subscriber, NO PII. Created with the CLI/SDK because DABs `synced_database_tables`
   targets a deprecated API. The UC target lives in the existing catalog: the metastore is at its 1,000-catalog quota,
   so a dedicated Lakebase catalog could not be registered.
2. Native Postgres table retention_ops.retention_offers: the agents' writes (OLTP). CHECK constraints keep
   offer types and outcomes clean, so manager KPIs and Genie never see free-form values.
3. Lakehouse Sync (CDC): Postgres schema retention_ops -> UC northwave_telco.silver (lb_<table>_history), so offers
   logged in the app reach gold.retention_offers, the metric views and Genie without custom ETL.
4. --check: write a test offer, read it back JOINed to the synced score inside Postgres, then delete it.
Postgres auth = short-lived OAuth credential from the SDK (generate_database_credential); nothing is stored.
"""
import argparse, time
import psycopg
from psycopg import sql
from databricks.sdk import WorkspaceClient
from databricks.sdk.errors import NotFound
from databricks.sdk.service.postgres import CdfConfig, SyncedTable

PROJECT, BRANCH = "northwave-retention", "projects/northwave-retention/branches/production"
ENDPOINT = f"{BRANCH}/endpoints/primary"
SYNCED = "northwave_telco.gold.lb_retention_scores"

DDL = """
CREATE SCHEMA IF NOT EXISTS retention_ops;
CREATE TABLE IF NOT EXISTS retention_ops.retention_offers (
  offer_id        BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  subscriber_id   TEXT NOT NULL,
  agent_email     TEXT NOT NULL,
  offer_type      TEXT NOT NULL CHECK (offer_type IN ('loyalty_discount', 'plan_upgrade', 'device_upgrade',
                                                      'network_credit', 'contract_renewal_bonus', 'no_offer')),
  outcome         TEXT NOT NULL DEFAULT 'pending' CHECK (outcome IN ('pending', 'accepted', 'declined', 'no_answer')),
  churn_probability_at_offer NUMERIC(6, 4),   -- the score the agent saw: lets managers audit decisions later
  risk_tier_at_offer TEXT,
  model_version   INT,
  notes           TEXT,                       -- free text: agents are told not to enter contact details here
  created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS retention_offers_sub_idx ON retention_ops.retention_offers (subscriber_id, created_at DESC);
-- Lakehouse Sync (CDC Postgres -> UC Delta, so Genie sees offers) requires full row images.
ALTER TABLE retention_ops.retention_offers REPLICA IDENTITY FULL;
DO $$ BEGIN  -- notes length enforced by the database, not only the app
  ALTER TABLE retention_ops.retention_offers ADD CONSTRAINT notes_len CHECK (char_length(notes) <= 500);
EXCEPTION WHEN duplicate_object THEN NULL; END $$;
"""

ap = argparse.ArgumentParser()
ap.add_argument("--profile", required=True)
ap.add_argument("--check", action="store_true")
ap.add_argument("--grant-app", metavar="SP_CLIENT_ID", help="least-privilege grants for the app service principal")
a = ap.parse_args()
w = WorkspaceClient(profile=a.profile)

# 1. Synced table (create if missing)
try:
    st = w.postgres.get_synced_table(f"synced_tables/{SYNCED}")
    print("synced table exists:", st.status.detailed_state)
except NotFound:
    w.postgres.create_synced_table(synced_table_id=SYNCED, synced_table=SyncedTable.from_dict({"spec": {
        "source_table_full_name": "northwave_telco.gold.churn_scores", "primary_key_columns": ["subscriber_id"],
        "scheduling_policy": "SNAPSHOT", "branch": BRANCH, "postgres_database": "databricks_postgres",
        "create_database_objects_if_missing": True,
        "new_pipeline_spec": {"storage_catalog": "northwave_telco", "storage_schema": "raw"}}}))
    print("synced table created; waiting for the first sync")
    for _ in range(60):  # up to 30 min: --check and --grant-app need the Postgres table
        state = str(w.postgres.get_synced_table(f"synced_tables/{SYNCED}").status.detailed_state)
        if "ONLINE" in state or "FAILED" in state:
            break
        time.sleep(30)
    print("synced table state:", state)

# 2. Native OLTP table
host = w.postgres.get_endpoint(ENDPOINT).status.hosts.host
token = w.postgres.generate_database_credential(endpoint=ENDPOINT).token
user = w.current_user.me().user_name
conn = psycopg.connect(host=host, dbname="databricks_postgres", user=user, password=token,
                       sslmode="require", autocommit=True)
conn.execute(DDL)
print("retention_ops.retention_offers ready")

# 3. Lakehouse Sync (needs the table first, with REPLICA IDENTITY FULL from the DDL above)
DB = f"{BRANCH}/databases/databricks-postgres"
try:
    w.postgres.get_cdf_config(f"{DB}/cdf-configs/retention_ops_to_uc")
    print("lakehouse sync exists: retention_ops -> northwave_telco.silver")
except NotFound:
    w.postgres.create_cdf_config(DB, CdfConfig(catalog="northwave_telco", schema="silver", postgres_schema="retention_ops"),
                                 cdf_config_id="retention_ops_to_uc")
    print("lakehouse sync created: retention_ops -> northwave_telco.silver")

if a.grant_app:  # read scores; append offers only. No UPDATE/DELETE, no sequence USAGE (identity inserts don't need it)
    r = sql.Identifier(a.grant_app)
    for q in ("GRANT USAGE ON SCHEMA gold TO {r}", "GRANT SELECT ON gold.lb_retention_scores TO {r}",
              "GRANT USAGE ON SCHEMA retention_ops TO {r}", "GRANT SELECT, INSERT ON retention_ops.retention_offers TO {r}",
              "REVOKE USAGE ON ALL SEQUENCES IN SCHEMA retention_ops FROM {r}"):
        conn.execute(sql.SQL(q).format(r=r))
    print("granted app role", a.grant_app, conn.execute(
        "SELECT table_schema, table_name, string_agg(privilege_type, ',' ORDER BY privilege_type) FROM"
        " information_schema.role_table_grants WHERE grantee = %s GROUP BY 1, 2", (a.grant_app,)).fetchall())

if a.check:
    sid = conn.execute("SELECT subscriber_id FROM gold.lb_retention_scores ORDER BY risk_rank LIMIT 1").fetchone()[0]
    t = time.perf_counter()
    oid = conn.execute(
        "INSERT INTO retention_ops.retention_offers (subscriber_id, agent_email, offer_type, churn_probability_at_offer,"
        " risk_tier_at_offer, model_version, notes) SELECT subscriber_id, %s, 'network_credit', churn_probability,"
        " risk_tier, model_version, 'lakebase check' FROM gold.lb_retention_scores WHERE subscriber_id = %s"
        " RETURNING offer_id", (user, sid)).fetchone()[0]
    write_ms = (time.perf_counter() - t) * 1000
    t = time.perf_counter()
    row = conn.execute(
        "SELECT o.offer_id, o.subscriber_id, o.offer_type, o.outcome, s.risk_tier, s.churn_probability, s.top_reasons"
        " FROM retention_ops.retention_offers o JOIN gold.lb_retention_scores s USING (subscriber_id)"
        " WHERE o.offer_id = %s", (oid,)).fetchone()
    read_ms = (time.perf_counter() - t) * 1000
    lat = []
    for _ in range(20):  # the agent-queue query the app runs on every page load
        t = time.perf_counter()
        conn.execute("SELECT subscriber_id, churn_probability, top_reasons FROM gold.lb_retention_scores"
                     " WHERE risk_tier = 'High' ORDER BY risk_rank LIMIT 25").fetchall()
        lat.append((time.perf_counter() - t) * 1000)
    counts = conn.execute("SELECT risk_tier, count(*) FROM gold.lb_retention_scores GROUP BY 1 ORDER BY 1").fetchall()
    try:  # negative test: the CHECK constraint must reject free-form offer types
        conn.execute("INSERT INTO retention_ops.retention_offers (subscriber_id, agent_email, offer_type)"
                     " VALUES (%s, %s, 'free iphone')", (sid, user))
        rejected = "NOT rejected (constraint missing!)"
    except psycopg.errors.CheckViolation:
        rejected = "rejected by CHECK constraint"
    print(f"CHECK invalid offer_type 'free iphone': {rejected}")
    conn.execute("DELETE FROM retention_ops.retention_offers WHERE offer_id = %s", (oid,))
    print(f"CHECK synced rows by tier: {counts}")
    print(f"CHECK write offer {oid} in {write_ms:.0f} ms; read back with JOIN in {read_ms:.0f} ms: {row}")
    print(f"CHECK agent-queue query (top 25 High) x20: median {sorted(lat)[10]:.0f} ms (laptop -> Azure, incl. network)")
    print(f"CHECK test offer {oid} deleted")
