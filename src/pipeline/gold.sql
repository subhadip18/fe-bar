-- GOLD: business-ready tables. No PII: subscriber_id is the only identifier (PII stays masked in silver).

-- ML training set: features describe month m, the label is churn during month m+1, so the model gets
-- a month of lead time to act on.
CREATE OR REFRESH MATERIALIZED VIEW gold.subscriber_monthly_features
COMMENT 'One row per subscriber per month: usage, billing, AI-labelled ticket signals, 3-month trends, next-month churn label'
AS WITH tk AS (
  SELECT subscriber_id, CAST(date_trunc('MONTH', created_at) AS DATE) AS month,
    count(*) AS tickets,
    count_if(ai_category = 'network') AS network_tickets,
    count_if(ai_category = 'billing') AS billing_tickets,
    count_if(ai_sentiment = 'negative') AS negative_tickets,
    CAST(max(coalesce(ai_cancel_intent, false)) AS INT) AS cancel_intent
  FROM silver.tickets_enriched GROUP BY ALL
), base AS (
  SELECT u.subscriber_id, u.month, coalesce(s.region, 'Unknown') AS region, s.plan, s.contract_type, s.device_tier,
    s.autopay, s.activation_date, s.contract_end_date, s.disconnect_date,
    u.data_gb, u.voice_minutes, u.dropped_calls, u.roaming_days,
    b.plan_fee, b.overage_charge, b.amount_due, b.days_late,
    coalesce(t.tickets, 0) AS tickets, coalesce(t.network_tickets, 0) AS network_tickets,
    coalesce(t.billing_tickets, 0) AS billing_tickets, coalesce(t.negative_tickets, 0) AS negative_tickets,
    coalesce(t.cancel_intent, 0) AS cancel_intent
  FROM silver.usage u
  JOIN silver.subscribers s USING (subscriber_id)
  LEFT JOIN silver.billing b ON b.subscriber_id = u.subscriber_id AND b.month = u.month
  LEFT JOIN tk t ON t.subscriber_id = u.subscriber_id AND t.month = u.month
)
SELECT *,
  CAST(months_between(month, activation_date) AS INT) AS tenure_months,
  CAST(months_between(contract_end_date, month) AS DOUBLE) AS months_to_contract_end,
  round(avg(dropped_calls) OVER w3, 2) AS dropped_calls_3m,
  sum(network_tickets) OVER w3 AS network_tickets_3m,
  sum(negative_tickets) OVER w3 AS negative_tickets_3m,
  count_if(days_late > 0) OVER w3 AS late_payments_3m,
  count_if(overage_charge > 0) OVER w3 AS overage_months_3m,
  CAST(coalesce(disconnect_date >= add_months(month, 1) AND disconnect_date < add_months(month, 2), false) AS INT)
    AS churn_next_month,
  -- Labelled only if month m+1 has been observed and the subscriber was still active at the end of month m.
  (month < (SELECT max(month) FROM silver.usage)
    AND (disconnect_date IS NULL OR disconnect_date >= add_months(month, 1))) AS is_labeled
FROM base
WINDOW w3 AS (PARTITION BY subscriber_id ORDER BY month ROWS BETWEEN 2 PRECEDING AND CURRENT ROW);

-- Current state of every active subscriber (latest month): the scoring input for batch and real-time.
CREATE OR REFRESH MATERIALIZED VIEW gold.subscriber_current
COMMENT 'Latest-month feature row for each currently active subscriber (scoring input)'
AS SELECT * EXCEPT (churn_next_month, is_labeled)
FROM gold.subscriber_monthly_features
WHERE disconnect_date IS NULL AND month = (SELECT max(month) FROM gold.subscriber_monthly_features);

-- Business KPIs for managers and Genie: keeps the region / plan / contract dimensions for slicing.
CREATE OR REFRESH MATERIALIZED VIEW gold.churn_kpis_monthly
COMMENT 'Monthly churn, MRR and network-complaint KPIs by region, plan and contract type'
AS SELECT month, region, plan, contract_type,
  count(*) AS active_subscribers,
  count_if(disconnect_date >= month AND disconnect_date < add_months(month, 1)) AS churned_subscribers,
  round(100 * count_if(disconnect_date >= month AND disconnect_date < add_months(month, 1)) / count(*), 2) AS churn_rate_pct,
  round(sum(plan_fee), 2) AS mrr,
  round(sum(CASE WHEN disconnect_date >= month AND disconnect_date < add_months(month, 1) THEN plan_fee ELSE 0 END), 2) AS mrr_lost,
  sum(network_tickets) AS network_tickets, sum(negative_tickets) AS negative_tickets,
  round(avg(dropped_calls), 2) AS avg_dropped_calls
FROM gold.subscriber_monthly_features
GROUP BY ALL;

-- gold.retention_offers (offers from the app via Lakehouse Sync) is created by src/03_semantic_layer.sql, not here:
-- its source only exists once Lakebase + Lakehouse Sync are set up, so keeping it here broke a fresh install.
