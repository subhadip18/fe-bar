-- GOVERNANCE: least-privilege access for the two retention personas (account groups).
--   retention_agents   : call customers, so they see real contact details (PII unmasked).
--   retention_analysts : managers and analysts. They need aggregates, not identities (PII masked).
-- silver.subscribers is the ONLY *granted* surface holding PII (raw copies in bronze/landing/pipeline internals are
-- ungranted). Gold, Lakebase, Genie and the LLM never carry it.
-- Masks are attached in the pipeline's table definition (src/pipeline/silver.sql); a
-- pipeline-owned materialized view cannot be ALTERed to add masks.
-- Run order: PART 1 before the pipeline's first masked refresh; PART 2 after the tables exist.

-- PART 1: mask functions (deterministic, readable partial reveal for non-agents)
CREATE OR REPLACE FUNCTION northwave_telco.silver.mask_name(v STRING)
RETURNS STRING
COMMENT 'PII mask: full name for retention_agents, initial only for everyone else'
RETURN CASE WHEN is_account_group_member('retention_agents') THEN v
            WHEN v IS NULL THEN NULL ELSE concat(left(v, 1), '***') END;

CREATE OR REPLACE FUNCTION northwave_telco.silver.mask_email(v STRING)
RETURNS STRING
COMMENT 'PII mask: full email for retention_agents, domain only for everyone else'
RETURN CASE WHEN is_account_group_member('retention_agents') THEN v
            WHEN v IS NULL THEN NULL ELSE concat('***@', split_part(v, '@', 2)) END;

CREATE OR REPLACE FUNCTION northwave_telco.silver.mask_phone(v STRING)
RETURNS STRING
COMMENT 'PII mask: full phone for retention_agents, last 4 digits for everyone else'
RETURN CASE WHEN is_account_group_member('retention_agents') THEN v
            WHEN v IS NULL THEN NULL ELSE concat('***-***-', right(v, 4)) END;

-- PART 2: grants (catalog -> schema -> object). No one gets raw or bronze; only the pipeline owner writes.
GRANT USE CATALOG ON CATALOG northwave_telco TO `retention_agents`;
GRANT USE CATALOG ON CATALOG northwave_telco TO `retention_analysts`;

-- Gold: per-table SELECT (found in code review): a schema-wide grant also exposed the endpoint inference log (requester column)
-- and any future table. Revokes migrate an environment that ran the earlier schema-wide version.
REVOKE SELECT ON SCHEMA northwave_telco.gold FROM `retention_agents`;
REVOKE SELECT ON SCHEMA northwave_telco.gold FROM `retention_analysts`;
GRANT USE SCHEMA ON SCHEMA northwave_telco.gold TO `retention_agents`;
GRANT USE SCHEMA ON SCHEMA northwave_telco.gold TO `retention_analysts`;
GRANT SELECT ON TABLE northwave_telco.gold.churn_metrics TO `retention_agents`;
GRANT SELECT ON TABLE northwave_telco.gold.churn_metrics TO `retention_analysts`;
GRANT SELECT ON TABLE northwave_telco.gold.risk_metrics TO `retention_agents`;
GRANT SELECT ON TABLE northwave_telco.gold.risk_metrics TO `retention_analysts`;
GRANT SELECT ON TABLE northwave_telco.gold.offer_metrics TO `retention_agents`;
GRANT SELECT ON TABLE northwave_telco.gold.offer_metrics TO `retention_analysts`;
GRANT SELECT ON TABLE northwave_telco.gold.network_incidents TO `retention_agents`;
GRANT SELECT ON TABLE northwave_telco.gold.network_incidents TO `retention_analysts`;
GRANT SELECT ON TABLE northwave_telco.gold.churn_scores TO `retention_agents`;
GRANT SELECT ON TABLE northwave_telco.gold.churn_scores TO `retention_analysts`;
GRANT SELECT ON TABLE northwave_telco.gold.retention_offers TO `retention_agents`;
GRANT SELECT ON TABLE northwave_telco.gold.retention_offers TO `retention_analysts`;
GRANT SELECT ON TABLE northwave_telco.gold.churn_kpis_monthly TO `retention_agents`;
GRANT SELECT ON TABLE northwave_telco.gold.churn_kpis_monthly TO `retention_analysts`;
-- Source of churn_metrics (no PII): granted so analysts can query features directly. The metric view itself does not
-- need it: the app's service principal reads the metric views with no grant on their sources.
GRANT SELECT ON TABLE northwave_telco.gold.subscriber_monthly_features TO `retention_agents`;
GRANT SELECT ON TABLE northwave_telco.gold.subscriber_monthly_features TO `retention_analysts`;

GRANT USE SCHEMA ON SCHEMA northwave_telco.silver TO `retention_agents`;
GRANT USE SCHEMA ON SCHEMA northwave_telco.silver TO `retention_analysts`;
GRANT SELECT ON TABLE northwave_telco.silver.subscribers TO `retention_agents`;
GRANT SELECT ON TABLE northwave_telco.silver.subscribers TO `retention_analysts`;
GRANT SELECT ON TABLE northwave_telco.silver.tickets_enriched TO `retention_agents`;
-- Analysts: no raw ticket text (free text can carry PII in real data); agents keep complaint drill-down.
REVOKE SELECT ON TABLE northwave_telco.silver.tickets_enriched FROM `retention_analysts`;
