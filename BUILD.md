# BUILD: how the NorthWave journey is built and run

One bundle (`databricks.yml`) deploys 3 jobs, the Lakeflow pipeline, the serving endpoint, the app and its permissions.
Each step below quotes the code that does the work. The run output is in `evidence/01..08_*.md`.

## 1. Lakeflow: raw files to governed tables (`src/pipeline/*.sql`)
Auto Loader streaming tables in bronze, so each file is read once (`bronze.sql`):
```sql
CREATE OR REFRESH STREAMING TABLE bronze.subscribers
AS SELECT *, _metadata.file_path AS _source_file, current_timestamp() AS _ingested_at
FROM STREAM read_files('${landing_path}/subscribers', format => 'csv', header => true);
```
Expectations in silver, with the action chosen per rule (`silver.sql`). A bad meter reading is nulled, not dropped, because
DROP hid 108 customers from scoring in run 1. A null month fails the update, after a parse bug silently nulled billing features:
```sql
CONSTRAINT valid_meter_reading EXPECT (data_gb IS NOT NULL),
CONSTRAINT valid_month EXPECT (month IS NOT NULL) ON VIOLATION FAIL UPDATE
```
GenAI inside the pipeline (`silver_tickets_ai.sql`): one `ai_query` per ticket with a JSON schema, in a streaming table,
so each ticket is labelled once and re-runs cost nothing:
```sql
ai_query('${ticket_llm}', concat('You label telco customer support tickets. Return JSON only. ...', description),
  responseFormat => '{"type":"json_schema", ... "enum":["network","billing","device","plan","cancellation","general"] ...}',
  failOnError => false)
```
Gold (`gold.sql`) builds one feature row per subscriber-month. Features use only months up to m (3-month windows end at the
current row); the label looks one month ahead, and a row is labelled only once month m+1 has been observed:
```sql
CAST(coalesce(disconnect_date >= add_months(month, 1) AND disconnect_date < add_months(month, 2), false) AS INT) AS churn_next_month,
(month < (SELECT max(month) FROM silver.usage)
  AND (disconnect_date IS NULL OR disconnect_date >= add_months(month, 1))) AS is_labeled
WINDOW w3 AS (PARTITION BY subscriber_id ORDER BY month ROWS BETWEEN 2 PRECEDING AND CURRENT ROW)
```

## 2. Unity Catalog: masks and least privilege (`src/01_governance.sql`, `src/pipeline/silver.sql`)
The masks are attached in the pipeline's table schema, so they hold on every refresh:
```sql
CREATE OR REPLACE FUNCTION northwave_telco.silver.mask_phone(v STRING) RETURNS STRING
RETURN CASE WHEN is_account_group_member('retention_agents') THEN v
            WHEN v IS NULL THEN NULL ELSE concat('***-***-', right(v, 4)) END;
-- silver.sql:  phone STRING MASK northwave_telco.silver.mask_phone, email STRING MASK ..., first_name ..., last_name ...
```
Grants are per table: there is no schema-wide SELECT on silver, because a pipeline MV's internal table holds the raw PII.
Gold is granted per table, so the endpoint's inference log stays private. Analysts get no ticket text.

## 3. ML: model, gate, reasons (`src/ml/`)
The split is out-of-time (train to Jul-26, validate Aug, test Sep-Oct). LightGBM must beat a logistic-regression baseline. The gate
thresholds come from the measured ceiling (the simulator's true probabilities give AUC 0.724) (`train.py`):
```python
ok = m_gb["auc"] > m_lr["auc"] and m_gb["auc"] >= 0.70 and m_gb["top_decile_lift"] >= 2.8
MlflowClient().set_registered_model_alias(MODEL, "champion", version)
```
One pyfunc serves batch and real time. It returns the probability plus the top-3 reasons from LightGBM's own SHAP values
(`churn_model.py`):
```python
contrib = clf.booster_.predict(Xt, pred_contrib=True)[:, :-1]             # per-feature contributions
by_feat = pd.DataFrame(contrib, columns=src).T.groupby(level=0).sum().T  # one-hot columns summed per feature
```
The tests run as the first task of the `train_model` job (`tests/test_churn_model.py`: output contract, feature mapping,
train/serve cleaning). The endpoint is a bundle resource with an AI Gateway inference table, always on for the demo.

## 4. Lakebase: operational serving and the write-back (`src/02_lakebase.py`)
- A synced table (SNAPSHOT) `gold.churn_scores` → Postgres serves the agent queue in milliseconds. `score.py` re-syncs after each scoring run.
- A native OLTP table holds the agents' offers, with a fixed vocabulary enforced by the database:
```sql
offer_type      TEXT NOT NULL CHECK (offer_type IN ('loyalty_discount', 'plan_upgrade', 'device_upgrade', ...)),
ALTER TABLE retention_ops.retention_offers REPLICA IDENTITY FULL;   -- needed by Lakehouse Sync
```
- Lakehouse Sync (CDC) sends offers back to UC with no custom ETL:
```python
w.postgres.create_cdf_config(DB, CdfConfig(catalog="northwave_telco", schema="silver", postgres_schema="retention_ops"),
                             cdf_config_id="retention_ops_to_uc")
```
- App grants: SELECT on scores, SELECT + INSERT on offers (no UPDATE or DELETE), built with `psycopg.sql.Identifier`.

## 5. Semantic layer + Genie (`src/03_semantic_layer.sql`, `src/04_genie.py`, `src/genie_content.py`)
Three UC metric views hold the KPI definitions once, for Genie, the app and dashboards. The business rule "was the offer
matched to the churn reason" lives in the view:
```yaml
- name: Matched To Primary Reason
  expr: |
    CASE WHEN source.offer_type = CASE
        WHEN split(dim_scores.top_reasons, ';')[0] RLIKE 'Network|Dropped calls|network issues' THEN 'network_credit'
        WHEN split(dim_scores.top_reasons, ';')[0] RLIKE 'Contract ends|Month-to-month' THEN 'contract_renewal_bonus' ...
```
The Genie space is built from code (instructions, example SQL, 12 benchmarks) and is idempotent. Instructions were added only
for diagnosed failures, e.g.:
`"'This month' = the latest Month in the data (currently Nov 2026) ... Never use current_date()."`

## 6. App (`app/`): Dash on Databricks Apps
- `backend.py`: Lakebase queue and detail, live score from the endpoint, Haiku talking points (only behavioural facts, no PII,
  offer validated against an allow-list), and an offer write with a per-agent advisory lock against double saves.
- `analytics.py`: metric-view KPIs and the UC contact lookup (masked). `app.py` / `views.py`: the callbacks and layouts.
- All app access is declared in the bundle: resources (warehouse, endpoints, Genie, Lakebase, UC securables) and CAN_USE for the 2 groups.
- Tests: `tests/test_app_wiring.py` (7 offline tests); `src/ml/eval_talking_points.py` measures the AI talking points (17-20/20; holdout 20/20).

## Run it (profile `fevm`)
Fresh workspace, one time. The endpoint, the app and the Genie resource need a model version, a Genie space and a Lakebase
project, so expect the first deploy to report errors for those; the jobs and pipeline it needs for steps 1-3 are separate
resources. Deploy again after step 7. (This order was not re-tested on an empty workspace.)
```bash
# create catalog northwave_telco (UI, Default Storage); in the SQL editor run src/00_setup.sql (schemas + Volume)
# and PART 1 of src/01_governance.sql (mask functions; PART 2 grants need the tables, so they run after step 6)
databricks postgres create-project northwave-retention
databricks bundle deploy -t dev
```
Every run:
```bash
databricks bundle run generate_data -t dev          # 1  synthetic data -> Volume
databricks bundle run churn_pipeline -t dev         # 2  Lakeflow (first run labels 110k tickets, ~15 min)
databricks bundle run train_model -t dev            # 3  tests -> train/gate/register -> batch score
#   set champion_version to the new version; databricks bundle deploy -t dev   (endpoint now serves it)
python src/02_lakebase.py --profile fevm --check    # 4  synced table + offers table + Lakehouse Sync + read/write check
python src/data/seed_offers.py --profile fevm       # 5  offer history (once)
#   wait until silver.lb_retention_offers_history shows the seeded rows (about 1 min)
databricks bundle run semantic_layer -t dev         # 6  gold.retention_offers + metric views, then re-grants them
#   run src/01_governance.sql PART 2 (per-table grants)
python src/04_genie.py --profile fevm --eval        # 7  Genie space + 12-question benchmark (set genie_space_id once)
databricks bundle deploy -t dev                     #    now the endpoint, Genie resource and app can be created
python src/02_lakebase.py --profile fevm --grant-app <app SP client id>
databricks bundle run retention_app -t dev          # 8  app
python src/ml/eval_talking_points.py --profile fevm [--holdout]   # 9  AI talking-points eval
pytest tests/test_app_wiring.py                     # offline app tests (the model tests run inside train_model)
```
