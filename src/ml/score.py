"""Batch-score every active subscriber with the REGISTERED champion model -> gold.churn_scores.

Loads models:/<catalog>.gold.churn_model@champion, so a successful run also proves the registered
artifact loads and accepts gold-shaped input. The table also carries the model's input features (as DOUBLE),
so it is the single source the Lakebase synced table and the app read from. Risk tiers are capacity-based: the retention team can work
~10% of the base per month (High), and Medium extends to 30%. Output carries no PII.
"""
import argparse, inspect, os, sys
import numpy as np, pandas as pd, mlflow
from pyspark.sql import SparkSession

HERE = os.path.dirname(os.path.abspath(globals().get("__file__") or inspect.currentframe().f_code.co_filename))
sys.path.insert(0, HERE)
from churn_model import FEATURES, feature_columns

ap = argparse.ArgumentParser()
ap.add_argument("--catalog", required=True)
a = ap.parse_args()
spark = SparkSession.builder.getOrCreate()
CAT, MODEL = a.catalog, f"{a.catalog}.gold.churn_model"
mlflow.set_registry_uri("databricks-uc")
version = mlflow.MlflowClient().get_model_version_by_alias(MODEL, "champion").version

cur = (spark.table(f"{CAT}.gold.subscriber_current")
       .select("subscriber_id", "month", *feature_columns()).toPandas())
champ = mlflow.pyfunc.load_model(f"models:/{MODEL}@champion")
# Scores + the exact model inputs: the app re-scores any subscriber live from this one row (synced to Lakebase).
out = pd.concat([cur[["subscriber_id", "month", *FEATURES]].reset_index(drop=True),
                 champ.predict(cur[FEATURES]).reset_index(drop=True)], axis=1)
out["risk_rank"] = out.churn_probability.rank(ascending=False, method="first").astype(int)
pct = out.risk_rank / len(out)
out["risk_tier"] = np.where(pct <= 0.10, "High", np.where(pct <= 0.30, "Medium", "Low"))
out["model_version"] = int(version)
(spark.createDataFrame(out).selectExpr("*", "current_timestamp() AS scored_at")
 .write.mode("overwrite").option("overwriteSchema", True).saveAsTable(f"{CAT}.gold.churn_scores"))
spark.sql(f"COMMENT ON TABLE {CAT}.gold.churn_scores IS 'Churn probability, capacity-based risk tier and top-3 "
          f"reasons per active subscriber (model {MODEL} v{version}). No PII.'")

# Snapshot-mode synced table does not refresh itself: re-sync Lakebase so agents never see stale scores.
from databricks.sdk import WorkspaceClient
from databricks.sdk.errors import NotFound
w = WorkspaceClient()
try:
    synced = w.postgres.get_synced_table(f"synced_tables/{CAT}.gold.lb_retention_scores")
    upd = w.pipelines.start_update(synced.status.pipeline_id, full_refresh=True)
    print(f"LAKEBASE re-sync started: pipeline {synced.status.pipeline_id} update {upd.update_id}")
except NotFound:  # first deployment: the synced table is created from these scores by src/02_lakebase.py
    print("LAKEBASE synced table not created yet: run src/02_lakebase.py, later scoring runs re-sync it")

print(f"SCORED {len(out):,} subscribers with {MODEL} v{version} (@champion) -> {CAT}.gold.churn_scores")
print(out.groupby("risk_tier").agg(subscribers=("subscriber_id", "size"), avg_p=("churn_probability", "mean"),
                                   mrr=("plan_fee", "sum")).round(3).to_string())
print("\nSAMPLE HIGH-RISK (no PII)\n" + out.sort_values("risk_rank").head(5)[
    ["subscriber_id", "region", "contract_type", "churn_probability", "top_reasons"]].to_string(index=False))
