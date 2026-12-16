"""Step 1 of data generation: simulate NorthWave Mobile subscribers and a subscriber x month panel.

Story: backhaul degradation in Coastal (Jun-Jul 2026) drives dropped calls and network
complaints; churn spikes 1-2 months later. Other churn drivers: contract end, overage,
late payment, negative tickets. The monthly churn hazard uses LAST month's signals, so the model
has real lead time. Output: staging tables raw._sim_subscribers and raw._sim_panel.
"""
import os, sys
from pyspark.sql import SparkSession, functions as F, Window
import pandas as pd

try:
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
except NameError:
    pass
from common import START, MONTHS, INC_REGION, INC_MONTHS, args, pick, lmap, lognorm

a, ROOT, RAW = args()
spark = SparkSession.builder.getOrCreate()


@F.pandas_udf("struct<first_name:string,last_name:string,email:string,phone:string>")
def fake_people(ids: pd.Series) -> pd.DataFrame:
    from faker import Faker
    f = Faker("en_US")
    Faker.seed(int(ids.iloc[0]) if len(ids) else 0)
    rows = []
    for i in ids:
        fn, ln = f.first_name(), f.last_name()
        rows.append((fn, ln, f"{fn}.{ln}{i % 97}@example.com".lower(), f.numerify("+1-555-###-####")))
    return pd.DataFrame(rows, columns=["first_name", "last_name", "email", "phone"])


# 1. Subscribers (master)
u = [F.rand(s).alias(f"u{s}") for s in range(1, 7)]
sub = (spark.range(a.subscribers, numPartitions=16).select("id", *u).select(
    F.format_string("NW-%06d", F.col("id") + 1).alias("subscriber_id"),
    fake_people("id").alias("p"),
    pick("u1", [("Metro North", .30), ("Metro South", .25), ("Coastal", .20), ("Inland", .15), ("Rural East", .10)]).alias("region"),
    pick("u2", [("Basic", .35), ("Plus", .40), ("Unlimited", .20), ("Family", .05)]).alias("plan"),
    pick("u3", [("month-to-month", .45), ("12-month", .25), ("24-month", .30)]).alias("contract_type"),
    (F.col("u4") < 0.62).alias("autopay"),
    F.least(F.lit(96), F.greatest(F.lit(1), F.floor(-F.log("u5") * 22))).cast("int").alias("tenure_m"),
    pick("u6", [("Premium", .35), ("Mid", .45), ("Budget", .20)]).alias("device_tier"))
    .withColumn("activation_date", F.expr(f"add_months(date'{START}', -tenure_m)"))
    .withColumn("term", F.when(F.col("contract_type") == "12-month", 12).when(F.col("contract_type") == "24-month", 24))
    .withColumn("contract_end_date", F.expr("add_months(activation_date, cast(term * (floor(tenure_m / term) + 1) as int))")))
sub.write.mode("overwrite").saveAsTable(f"{RAW}._sim_subscribers")
sub = spark.table(f"{RAW}._sim_subscribers")

# 2. Subscriber x month panel: usage, billing signals, tickets, churn hazard
w = Window.partitionBy("subscriber_id").orderBy("month_idx")
lag = lambda c: F.coalesce(F.lag(c).over(w), F.lit(0)).cast("double")
GB = {"Basic": 4.0, "Plus": 12.0, "Unlimited": 35.0, "Family": 50.0}
CAP = {"Basic": 5.0, "Plus": 15.0, "Unlimited": 9999.0, "Family": 60.0}
neg = lambda p, s: F.rand(s) < p
tk = lambda cat, on, negp, s: F.struct(F.lit(cat).alias("category"), on.alias("on"), neg(negp, s).alias("negative"))

pn = (sub.crossJoin(spark.range(MONTHS).withColumnRenamed("id", "month_idx"))
      .withColumn("month", F.expr(f"add_months(date'{START}', cast(month_idx as int))"))
      .withColumn("incident", (F.col("region") == INC_REGION) & F.col("month_idx").isin(*INC_MONTHS))
      .withColumn("data_gb", F.round(lognorm(lmap(GB)[F.col("plan")], 0.5, 11), 2))
      .withColumn("overage_charge", F.round(F.greatest(F.lit(0.0), F.col("data_gb") - lmap(CAP)[F.col("plan")]) * 10, 2))
      .withColumn("voice_minutes", F.round(lognorm(F.lit(250.0), 0.6, 12)).cast("int"))
      .withColumn("sms_count", F.floor(lognorm(F.lit(30.0), 0.8, 13)).cast("int"))
      .withColumn("dropped_calls", F.floor(-F.log(F.rand(14) + 1e-9) * F.when(F.col("incident"), 6.0)
                  .when(F.col("region") == "Rural East", 2.5).otherwise(1.2)).cast("int"))
      .withColumn("roaming_days", F.when(F.rand(15) < 0.06, F.floor(F.rand(16) * 10) + 1).otherwise(0).cast("int"))
      .withColumn("late", F.rand(17) < F.when(F.col("autopay"), 0.02).otherwise(0.10)
                  + F.when(F.col("overage_charge") > 0, 0.05).otherwise(0.0))
      .withColumn("days_late", F.when(F.col("late"), F.floor(F.rand(18) * 35) + 5).otherwise(0).cast("int"))
      .withColumn("tickets", F.filter(F.array(
          tk("network", F.rand(19) < F.least(F.lit(0.5), 0.02 + 0.03 * F.col("dropped_calls")),
             F.when(F.col("incident"), 0.7).otherwise(0.4), 25),
          tk("billing", F.rand(20) < 0.03 + F.when(F.col("overage_charge") > 0, 0.15).otherwise(0.0)
             + F.when(F.col("late"), 0.2).otherwise(0.0),
             F.when((F.col("overage_charge") > 0) | F.col("late"), 0.65).otherwise(0.35), 26),
          tk("device", F.rand(21) < 0.025, F.lit(0.2), 27),
          tk("plan", F.rand(22) < 0.02, F.lit(0.2), 28),
          tk("general", F.rand(23) < 0.02, F.lit(0.2), 29)), lambda t: t["on"])))

ending = F.col("contract_end_date").isNotNull() & F.months_between("contract_end_date", "month").between(0, 2)
logit = (F.lit(a.b0)
         + 0.9 * (F.col("contract_type") == "month-to-month").cast("int")
         - 0.5 * (F.col("contract_type") == "24-month").cast("int")
         + 1.3 * ending.cast("int") + 0.35 * (~F.col("autopay")).cast("int")
         + 0.5 * lag((F.col("overage_charge") > 0).cast("int")) + 0.6 * lag(F.col("late").cast("int"))
         + 0.3 * F.least(F.lit(4.0), F.greatest(F.lit(0.0), lag(F.col("dropped_calls")) - 2))
         + 0.7 * lag(F.exists("tickets", lambda t: t["category"] == "network").cast("int"))
         + 0.5 * lag(F.exists("tickets", lambda t: t["negative"]).cast("int"))
         + 0.3 * ((F.col("tenure_m") + F.col("month_idx")) < 6).cast("int")
         - 0.4 * (F.col("plan") == "Family").cast("int"))
# churn_p = TRUE monthly churn probability. It stays in the staging table only (never landed), and the
# best-possible AUC is measured on it: the ceiling for any model trained on this data.
pn = (pn.withColumn("churn_p", 1 / (1 + F.exp(-logit)))
      .withColumn("churn_event", F.rand(30) < F.col("churn_p"))
      .withColumn("churn_idx", F.min(F.when(F.col("churn_event"), F.col("month_idx"))).over(Window.partitionBy("subscriber_id")))
      .where(F.col("churn_idx").isNull() | (F.col("month_idx") <= F.col("churn_idx")))
      .withColumn("tickets", F.when((F.col("month_idx") == F.col("churn_idx")) & (F.rand(31) < 0.35), F.concat(
          "tickets", F.array(F.struct(F.lit("cancellation").alias("category"), F.lit(True).alias("on"),
                                      (F.rand(32) < 0.8).alias("negative"))))).otherwise(F.col("tickets"))))
pn.write.mode("overwrite").saveAsTable(f"{RAW}._sim_panel")

print("SIMULATED", spark.table(f"{RAW}._sim_panel").count(), "subscriber-months")
