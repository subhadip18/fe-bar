-- SILVER: typed, deduplicated, quality-gated. Expectations make every defect class measurable:
-- DROP ROW for records that would corrupt features, WARN for fixable gaps (null region → 'Unknown' in gold).

CREATE OR REFRESH MATERIALIZED VIEW silver.subscribers (
  subscriber_id STRING, first_name STRING MASK northwave_telco.silver.mask_name,
  last_name STRING MASK northwave_telco.silver.mask_name, email STRING MASK northwave_telco.silver.mask_email,
  phone STRING MASK northwave_telco.silver.mask_phone, region STRING, plan STRING, contract_type STRING,
  device_tier STRING, autopay BOOLEAN, activation_date DATE, contract_end_date DATE, status STRING,
  disconnect_date DATE,
  CONSTRAINT valid_subscriber_id EXPECT (subscriber_id RLIKE '^NW-[0-9]{6}$') ON VIOLATION DROP ROW,
  CONSTRAINT region_present EXPECT (region IS NOT NULL),
  CONSTRAINT valid_contract EXPECT (contract_type IN ('month-to-month', '12-month', '24-month')) ON VIOLATION DROP ROW
)
COMMENT 'One row per subscriber (CRM duplicates removed). The ONLY table holding PII; column masks are applied in governance.'
AS SELECT
  b.subscriber_id, b.first_name, b.last_name, lower(b.email) AS email, b.phone, b.region, b.plan, b.contract_type, b.device_tier,
  CAST(b.autopay AS BOOLEAN) AS autopay,
  CAST(b.activation_date AS DATE) AS activation_date,
  CAST(b.contract_end_date AS DATE) AS contract_end_date,
  b.status,
  CAST(b.disconnect_date AS DATE) AS disconnect_date
FROM bronze.subscribers b
-- CRM duplicates differ only in email casing; keep the canonical (lower-case) record.
QUALIFY row_number() OVER (PARTITION BY subscriber_id ORDER BY (b.email = lower(b.email)) DESC, b._ingested_at) = 1;

CREATE OR REFRESH MATERIALIZED VIEW silver.usage (
  CONSTRAINT has_subscriber EXPECT (subscriber_id IS NOT NULL) ON VIOLATION DROP ROW,
  -- WARN, not DROP: dropping the row also dropped the subscriber from that month's scoring (108 customers
  -- invisible to agents in run 1). The bad reading is nulled instead; the rest of the record is still valid.
  CONSTRAINT valid_meter_reading EXPECT (data_gb IS NOT NULL),
  CONSTRAINT valid_month EXPECT (month IS NOT NULL) ON VIOLATION FAIL UPDATE
)
COMMENT 'Monthly usage per subscriber; duplicate records removed, invalid (negative) meter readings nulled'
AS SELECT DISTINCT
  subscriber_id, coalesce(try_to_date(CAST(usage_month AS STRING), 'yyyy-MM-dd'), try_to_date(CAST(usage_month AS STRING), 'yyyy-MM')) AS month,
  CASE WHEN CAST(data_gb AS DOUBLE) >= 0 THEN CAST(data_gb AS DOUBLE) END AS data_gb, CAST(voice_minutes AS INT) AS voice_minutes, CAST(sms_count AS INT) AS sms_count,
  CAST(dropped_calls AS INT) AS dropped_calls, CAST(roaming_days AS INT) AS roaming_days
FROM bronze.usage;

CREATE OR REFRESH MATERIALIZED VIEW silver.billing (
  CONSTRAINT has_subscriber EXPECT (subscriber_id IS NOT NULL) ON VIOLATION DROP ROW,
  CONSTRAINT non_negative_amount EXPECT (amount_due >= 0) ON VIOLATION DROP ROW,
  -- FAIL, not DROP: a null month means a parsing bug that would silently break every join (it did, in run 1).
  CONSTRAINT valid_month EXPECT (month IS NOT NULL) ON VIOLATION FAIL UPDATE
)
COMMENT 'Monthly invoices; orphan and negative-amount invoices dropped'
AS SELECT
  invoice_id, subscriber_id,
  -- Auto Loader may infer "2026-06" in CSV as DATE 2026-06-01, or keep it as a string: accept both.
  coalesce(try_to_date(CAST(bill_month AS STRING), 'yyyy-MM-dd'), try_to_date(CAST(bill_month AS STRING), 'yyyy-MM')) AS month,
  CAST(plan_fee AS DOUBLE) AS plan_fee, CAST(overage_charge AS DOUBLE) AS overage_charge,
  CAST(device_installment AS DOUBLE) AS device_installment, CAST(amount_due AS DOUBLE) AS amount_due,
  CAST(due_date AS DATE) AS due_date, CAST(paid_date AS DATE) AS paid_date, CAST(days_late AS INT) AS days_late
FROM bronze.billing;

CREATE OR REFRESH MATERIALIZED VIEW silver.network_incidents
COMMENT 'Network incidents with typed timestamps'
AS SELECT incident_id, region, CAST(start_ts AS TIMESTAMP) AS start_ts, CAST(end_ts AS TIMESTAMP) AS end_ts,
  severity, description
FROM bronze.network_incidents;
