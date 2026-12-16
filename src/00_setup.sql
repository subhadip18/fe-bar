-- NorthWave Mobile churn retention: Unity Catalog foundation (idempotent).
-- Medallion layout: bronze = raw as landed, silver = cleaned + enriched, gold = features, KPIs, scores.
-- Prerequisite: catalog `northwave_telco` exists, created in Catalog Explorer with Default Storage.
-- This metastore has no storage root, so CREATE CATALOG from SQL fails (even IF NOT EXISTS) and is
-- not scripted here.

CREATE SCHEMA IF NOT EXISTS northwave_telco.raw    COMMENT 'Landing zone: raw synthetic files in a Volume';
CREATE SCHEMA IF NOT EXISTS northwave_telco.bronze COMMENT 'Raw records ingested by Lakeflow, schema-on-read';
CREATE SCHEMA IF NOT EXISTS northwave_telco.silver COMMENT 'Cleaned, typed, deduplicated, GenAI-enriched';
CREATE SCHEMA IF NOT EXISTS northwave_telco.gold   COMMENT 'Model features, business KPIs, churn scores';

CREATE VOLUME IF NOT EXISTS northwave_telco.raw.landing
  COMMENT 'Synthetic CSV/JSON drops: subscribers, usage, billing, tickets';
