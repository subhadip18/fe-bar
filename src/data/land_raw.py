"""Step 2 of data generation: land raw files (CSV + JSON) in /Volumes/<catalog>/raw/landing.

Reads the simulation staging tables, injects ~1% data-quality defects (duplicates, nulls,
negative amounts, empty text), writes the raw feeds plus hidden ticket labels for GenAI
evaluation, prints the churn summary as run evidence, then drops the staging tables.
"""
import os, sys
from pyspark.sql import SparkSession, functions as F

try:
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
except NameError:
    pass
from common import START, INC_REGION, TEMPLATES, args, pick, lmap, bad

a, ROOT, RAW = args()
spark = SparkSession.builder.getOrCreate()
sub = spark.table(f"{RAW}._sim_subscribers")
pn = spark.table(f"{RAW}._sim_panel")

# 3. Raw files
churn = pn.groupBy("subscriber_id").agg(F.max("churn_idx").alias("churn_idx"))
s_out = (sub.join(churn, "subscriber_id").select(
    "subscriber_id", "p.first_name", "p.last_name", "p.email", "p.phone",
    F.when(bad(0.005, 40), None).otherwise(F.col("region")).alias("region"),
    "plan", "contract_type", "device_tier", "autopay", "activation_date", "contract_end_date",
    F.when(F.col("churn_idx").isNotNull(), "disconnected").otherwise("active").alias("status"),
    F.expr(f"date_add(add_months(date'{START}', cast(churn_idx as int)), cast(floor(rand(41) * 27) as int))").alias("disconnect_date")))
s_out = s_out.unionByName(s_out.sample(0.005, 42).withColumn("email", F.upper("email")))  # CRM duplicates
s_out.coalesce(4).write.mode("overwrite").option("header", True).csv(f"{ROOT}/subscribers")

u_out = pn.select("subscriber_id", F.date_format("month", "yyyy-MM").alias("usage_month"),
                  F.when(bad(0.003, 43), -F.col("data_gb")).otherwise(F.col("data_gb")).alias("data_gb"),
                  "voice_minutes", "sms_count", "dropped_calls", "roaming_days")
u_out.unionByName(u_out.sample(0.002, 44)).write.mode("overwrite").json(f"{ROOT}/usage")

FEE = {"Basic": 35.0, "Plus": 55.0, "Unlimited": 80.0, "Family": 120.0}
DEV = {"Premium": 30.0, "Mid": 15.0, "Budget": 0.0}
amt = F.round(lmap(FEE)[F.col("plan")] + F.col("overage_charge") + lmap(DEV)[F.col("device_tier")], 2)
(pn.select(F.concat(F.lit("INV-"), F.substring("subscriber_id", 4, 6), F.date_format("month", "yyyyMM")).alias("invoice_id"),
           F.when(bad(0.002, 45), None).otherwise(F.col("subscriber_id")).alias("subscriber_id"),
           F.date_format("month", "yyyy-MM").alias("bill_month"), lmap(FEE)[F.col("plan")].alias("plan_fee"),
           "overage_charge", lmap(DEV)[F.col("device_tier")].alias("device_installment"),
           F.when(bad(0.003, 46), -amt).otherwise(amt).alias("amount_due"),
           F.date_add(F.add_months("month", 1), 14).alias("due_date"),
           F.date_add(F.date_add(F.add_months("month", 1), 14), F.col("days_late")).alias("paid_date"), "days_late")
 .coalesce(4).write.mode("overwrite").option("header", True).csv(f"{ROOT}/billing"))

key = F.concat(F.col("t.category"), F.lit("|"), F.when(F.col("t.negative"), "neg").otherwise("neu"))
opts = F.create_map(*[x for k, v in TEMPLATES.items() for x in (F.lit(k), F.array(*map(F.lit, v)))])
tx = (pn.select("*", F.explode("tickets").alias("t")).withColumn("opts", opts[key])
      .withColumn("txt", F.element_at("opts", (F.floor(F.rand(50) * F.size("opts")) + 1).cast("int")))
      .withColumn("txt", F.regexp_replace("txt", r"\{plan\}", F.col("plan")))
      .withColumn("txt", F.regexp_replace("txt", r"\{region\}", F.col("region")))
      .withColumn("txt", F.regexp_replace("txt", r"\{amount\}", F.format_number(F.col("overage_charge") + 12.5, 2)))
      .withColumn("ticket_id", F.concat(F.lit("TK-"), F.substring(F.sha2(F.concat_ws("|", "subscriber_id", "month", "t.category"), 256), 1, 10))))
(tx.withColumn("c", F.rand(53)).select(
    "ticket_id", "subscriber_id",
    F.timestamp_seconds(F.unix_timestamp("month") + F.floor(F.rand(51) * 27 * 86400)).alias("created_at"),
    pick("c", [("app", .40), ("call", .35), ("store", .15), ("chat", .10)]).alias("channel"),
    F.when(bad(0.003, 52), "").otherwise(F.col("txt")).alias("description"))
 .write.mode("overwrite").json(f"{ROOT}/tickets"))
tx.select("ticket_id", F.col("t.category").alias("true_category"),
          F.when(F.col("t.negative"), "negative").otherwise("neutral").alias("true_sentiment")
          ).write.mode("overwrite").json(f"{ROOT}/_eval/ticket_labels")

inc = [("INC-0601", "Coastal", "2026-06-03 02:00:00", "2026-07-28 18:00:00", "major", "Backhaul fiber degradation, 41 cell sites at reduced capacity"),
       ("INC-0215", "Metro North", "2026-02-15 01:00:00", "2026-02-15 05:30:00", "minor", "Planned core router maintenance"),
       ("INC-0409", "Inland", "2026-04-09 13:10:00", "2026-04-09 16:40:00", "minor", "Power outage at 3 sites"),
       ("INC-0822", "Rural East", "2026-08-22 08:00:00", "2026-08-23 20:00:00", "moderate", "Storm damage to microwave link"),
       ("INC-1003", "Metro South", "2026-10-03 22:00:00", "2026-10-04 02:00:00", "minor", "Software upgrade rollback")]
(spark.createDataFrame(inc, "incident_id string, region string, start_ts string, end_ts string, severity string, description string")
 .coalesce(1).write.mode("overwrite").json(f"{ROOT}/network_incidents"))

# 4. Run summary (job output = evidence)
pn.groupBy("month").agg(F.count("*").alias("active"), F.sum(F.col("churn_event").cast("int")).alias("churned"),
                        F.round(F.avg(F.col("churn_event").cast("int")) * 100, 2).alias("churn_pct"),
                        F.round(F.avg(F.when(F.col("region") == INC_REGION, F.col("churn_event").cast("int"))) * 100, 2).alias("coastal_pct")
                        ).orderBy("month").show(12, False)
spark.sql(f"DROP TABLE IF EXISTS {RAW}._sim_panel")
spark.sql(f"DROP TABLE IF EXISTS {RAW}._sim_subscribers")
print("DONE", ROOT)
