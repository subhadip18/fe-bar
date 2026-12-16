-- SEMANTIC LAYER: governed KPI definitions (UC metric views) for Genie, the app and dashboards.
-- One fact source per metric view, one KPI group each. Deployed by bundle job `northwave-04-semantic-layer`.
-- Business conventions: MRR = monthly plan fee (excludes overage and device instalments); "high-risk" = risk_tier 'High'
-- (top 10% by score, the agents' monthly capacity); "this month" = the latest month in the data.

CREATE OR REPLACE VIEW northwave_telco.gold.churn_metrics
WITH METRICS LANGUAGE YAML
COMMENT 'Monthly churn, MRR and network-experience KPIs by region, plan, contract and device tier'
AS $$
version: 1.1
source: northwave_telco.gold.subscriber_monthly_features
comment: "One row per active subscriber per month. Churned = disconnected during that month."
dimensions:
  - name: Month
    expr: month
    synonyms: ["data month", "period", "reporting month"]
  - name: Region
    expr: region
    synonyms: ["area", "market"]
  - name: Plan
    expr: plan
    synonyms: ["tariff", "price plan"]
  - name: Contract Type
    expr: contract_type
    synonyms: ["contract", "commitment"]
  - name: Device Tier
    expr: device_tier
  - name: Payment Method
    expr: "CASE WHEN autopay THEN 'Autopay' ELSE 'Manual payment' END"
measures:
  - name: Active Subscribers
    expr: COUNT(1)
    synonyms: ["subscribers", "customer base", "base"]
  - name: Churned Subscribers
    expr: COUNT(1) FILTER (WHERE disconnect_date >= month AND disconnect_date < add_months(month, 1))
    synonyms: ["churners", "disconnects", "lost customers"]
  - name: Churn Rate
    expr: "MEASURE(`Churned Subscribers`) / MEASURE(`Active Subscribers`)"
    comment: "Share of the month's active subscribers who disconnected during the month"
    synonyms: ["churn", "churn percentage", "attrition rate"]
    format: {type: percentage, decimal_places: {type: exact, places: 2}}
  - name: MRR
    expr: SUM(plan_fee)
    comment: "Monthly recurring revenue = plan fees (excludes overage and device instalments)"
    synonyms: ["monthly recurring revenue", "revenue"]
    format: {type: currency, currency_code: USD, decimal_places: {type: exact, places: 0}}
  - name: MRR Lost
    expr: SUM(plan_fee) FILTER (WHERE disconnect_date >= month AND disconnect_date < add_months(month, 1))
    comment: "Plan fees of subscribers who churned in the month"
    synonyms: ["lost revenue", "churned MRR", "revenue lost to churn"]
    format: {type: currency, currency_code: USD, decimal_places: {type: exact, places: 0}}
  - name: Subscribers With Network Complaint
    expr: COUNT(1) FILTER (WHERE network_tickets > 0)
  - name: Network Complaint Share
    expr: "MEASURE(`Subscribers With Network Complaint`) / MEASURE(`Active Subscribers`)"
    format: {type: percentage, decimal_places: {type: exact, places: 1}}
  - name: Avg Dropped Calls
    expr: AVG(dropped_calls)
    synonyms: ["dropped calls", "call drops"]
$$;

CREATE OR REPLACE VIEW northwave_telco.gold.risk_metrics
WITH METRICS LANGUAGE YAML
COMMENT 'Current churn-risk KPIs from the latest model scores (one row per active subscriber)'
AS $$
version: 1.1
source: northwave_telco.gold.churn_scores
comment: "Latest batch scores of the champion model. High = top 10% by churn probability."
dimensions:
  - name: Risk Tier
    expr: risk_tier
    synonyms: ["risk level", "risk band", "risk segment"]
    comment: "High = top 10% of active subscribers by score, Medium = next 20%, Low = rest"
  - name: Region
    expr: region
  - name: Plan
    expr: plan
  - name: Contract Type
    expr: contract_type
  - name: Contract Ending In Next 60 Days
    expr: "CASE WHEN months_to_contract_end >= 1 AND months_to_contract_end < 3 THEN 'Yes' ELSE 'No' END"
    comment: "Fixed-term contract ending within ~60 days after the scored month (month-to-month = No)"
    synonyms: ["contract ending soon", "up for renewal"]
  - name: Primary Churn Reason
    expr: "trim(split(top_reasons, ';')[0])"
    synonyms: ["main reason", "top reason", "risk driver"]
  - name: Score Month
    expr: month
measures:
  - name: Scored Subscribers
    expr: COUNT(1)
    synonyms: ["subscribers", "customers"]
  - name: Avg Churn Probability
    expr: AVG(churn_probability)
    synonyms: ["average risk", "churn risk", "risk score"]
    format: {type: percentage, decimal_places: {type: exact, places: 1}}
  - name: MRR
    expr: SUM(plan_fee)
    synonyms: ["monthly recurring revenue", "revenue at risk"]
    format: {type: currency, currency_code: USD, decimal_places: {type: exact, places: 0}}
  - name: Expected MRR Loss
    expr: SUM(plan_fee * churn_probability)
    comment: "Probability-weighted plan fees likely to be lost next month"
    synonyms: ["expected revenue loss", "expected churn revenue"]
    format: {type: currency, currency_code: USD, decimal_places: {type: exact, places: 0}}
  - name: Subscribers With Recent Network Complaint
    expr: COUNT(1) FILTER (WHERE network_tickets_3m > 0)
    comment: "Raised at least one network ticket in the last 3 months (~90 days)"
  - name: Recent Network Complaint Share
    expr: "MEASURE(`Subscribers With Recent Network Complaint`) / MEASURE(`Scored Subscribers`)"
    format: {type: percentage, decimal_places: {type: exact, places: 1}}
$$;

-- Retention offers made by agents in the app (Lakebase) -> Lakehouse Sync CDC history -> current state here.
-- A view, not an MV: new offers are visible to Genie as soon as Lakehouse Sync lands them, with no pipeline run needed.
-- Free-text `notes` is excluded on purpose (agents could type contact details); the raw history stays ungranted.
CREATE OR REPLACE VIEW northwave_telco.gold.retention_offers
COMMENT 'Current state of every retention offer (latest CDC image per offer_id, deletes removed). No free-text notes.'
AS SELECT offer_id, subscriber_id, agent_email, offer_type, outcome, churn_probability_at_offer, risk_tier_at_offer,
  model_version, created_at, updated_at, CAST(date_trunc('MONTH', created_at) AS DATE) AS offer_month
FROM (
  SELECT *, row_number() OVER (PARTITION BY offer_id ORDER BY _sort_by DESC) AS rn
  FROM northwave_telco.silver.lb_retention_offers_history
  WHERE _pg_change_type <> 'update_preimage'
)
WHERE rn = 1 AND _pg_change_type <> 'delete';

CREATE OR REPLACE VIEW northwave_telco.gold.offer_metrics
WITH METRICS LANGUAGE YAML
COMMENT 'Retention offer outcomes (from the app via Lakebase + Lakehouse Sync) with acceptance rates'
AS $$
version: 1.1
source: northwave_telco.gold.retention_offers
joins:
  - name: dim_scores
    source: northwave_telco.gold.churn_scores
    'on': source.subscriber_id = dim_scores.subscriber_id
dimensions:
  - name: Offer Type
    expr: source.offer_type
    synonyms: ["offer", "retention offer", "incentive"]
  - name: Outcome
    expr: source.outcome
  - name: Offer Month
    expr: source.offer_month
  - name: Risk Tier At Offer
    expr: source.risk_tier_at_offer
    synonyms: ["risk tier", "risk level"]
  - name: Agent
    expr: source.agent_email
  - name: Region
    expr: dim_scores.region
  - name: Primary Churn Reason
    expr: "trim(split(dim_scores.top_reasons, ';')[0])"
  - name: Matched To Primary Reason
    comment: "Yes if the offer is the playbook offer for the subscriber's primary churn reason"
    expr: |
      CASE WHEN source.offer_type = CASE
          WHEN split(dim_scores.top_reasons, ';')[0] RLIKE 'Network|Dropped calls|network issues' THEN 'network_credit'
          WHEN split(dim_scores.top_reasons, ';')[0] RLIKE 'Contract ends|Month-to-month' THEN 'contract_renewal_bonus'
          WHEN lower(split(dim_scores.top_reasons, ';')[0]) LIKE '%overage%' THEN 'plan_upgrade'
          WHEN lower(split(dim_scores.top_reasons, ';')[0]) RLIKE 'late|autopay|support' THEN 'loyalty_discount'
        END THEN 'Yes' ELSE 'No' END
measures:
  - name: Offers
    expr: COUNT(1)
    synonyms: ["offers made", "retention attempts"]
  - name: Accepted Offers
    expr: COUNT(1) FILTER (WHERE source.outcome = 'accepted')
    synonyms: ["saves", "accepted"]
  - name: Resolved Offers
    expr: COUNT(1) FILTER (WHERE source.outcome IN ('accepted', 'declined'))
  - name: Acceptance Rate
    expr: "MEASURE(`Accepted Offers`) / MEASURE(`Resolved Offers`)"
    comment: "Accepted / (accepted + declined). Pending and no-answer offers are excluded."
    synonyms: ["take rate", "save rate", "success rate", "conversion"]
    format: {type: percentage, decimal_places: {type: exact, places: 1}}
$$;

-- Network incident log for "why" questions (no PII). A plain view: definer rights, so analysts need no silver grant.
CREATE OR REPLACE VIEW northwave_telco.gold.network_incidents
COMMENT 'Network operations incidents by region (start/end, severity, description)'
AS SELECT incident_id, region, start_ts, end_ts, severity, description FROM northwave_telco.silver.network_incidents;
