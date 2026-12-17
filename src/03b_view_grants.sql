-- Re-apply SELECT on the objects 03_semantic_layer.sql recreates. Runs right after it in job `northwave-04-semantic-layer`.
-- Why: CREATE OR REPLACE on a METRIC VIEW (and a drop + create on a view) makes a new object with no grants. On 2026-12-16 a
-- re-run silently removed the app's and both groups' access, and the manager view failed with INSUFFICIENT_PERMISSIONS.
-- Plain views replaced in place (gold.network_incidents) kept their grants. GRANT is idempotent, so this is safe on every run.

GRANT SELECT ON TABLE northwave_telco.gold.churn_metrics TO `retention_agents`;
GRANT SELECT ON TABLE northwave_telco.gold.churn_metrics TO `retention_analysts`;
GRANT SELECT ON TABLE northwave_telco.gold.risk_metrics TO `retention_agents`;
GRANT SELECT ON TABLE northwave_telco.gold.risk_metrics TO `retention_analysts`;
GRANT SELECT ON TABLE northwave_telco.gold.offer_metrics TO `retention_agents`;
GRANT SELECT ON TABLE northwave_telco.gold.offer_metrics TO `retention_analysts`;
GRANT SELECT ON TABLE northwave_telco.gold.retention_offers TO `retention_agents`;
GRANT SELECT ON TABLE northwave_telco.gold.retention_offers TO `retention_analysts`;

-- The app's service principal (application id from `databricks apps get northwave-retention`): the same SELECT the bundle
-- declares as `uc_securable` app resources, which are not re-applied when the views are recreated outside an app deploy.
GRANT SELECT ON TABLE northwave_telco.gold.churn_metrics TO `12d5e350-6cc5-49a8-8789-03713beecefa`;
GRANT SELECT ON TABLE northwave_telco.gold.risk_metrics TO `12d5e350-6cc5-49a8-8789-03713beecefa`;
GRANT SELECT ON TABLE northwave_telco.gold.offer_metrics TO `12d5e350-6cc5-49a8-8789-03713beecefa`;
