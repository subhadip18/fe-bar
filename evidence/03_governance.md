# Evidence 03: Unity Catalog governance

- **Source:** `src/01_governance.sql` (mask functions + grants) and `src/pipeline/silver.sql` (MASK clauses on the pipeline-owned MV).
- **Runs:** masks 2026-12-14; grants re-applied after the review gate and read back 2026-12-16, profile `fevm`.
  Personas are account groups `retention_agents` and `retention_analysts`.

## Access model
| Object | retention_agents | retention_analysts | Why |
|---|---|---|---|
| catalog `northwave_telco` | USE CATALOG | USE CATALOG | entry point only |
| gold tables (features, KPIs, scores, metric views) | SELECT per table | SELECT per table | no PII in gold; per-table so the endpoint inference log stays private |
| `silver.subscribers` | SELECT, PII **unmasked** | SELECT, PII **masked** | agents phone customers; analysts need aggregates |
| `silver.tickets_enriched` | SELECT | none | raw complaint text can contain contact details |
| schemas `bronze`, `raw` (Volume) | none | none | raw and duplicated data; only the pipeline owner reads it |

Silver uses table-level grants on purpose: a pipeline MV keeps an internal `__materialization_*` table, and the one behind
`silver.subscribers` holds the raw PII columns. A schema-wide SELECT on silver would expose it.

## Effective grants, read back with SHOW GRANTS (2026-12-16)
```
CATALOG northwave_telco                          {'retention_analysts': ['USE CATALOG'], 'retention_agents': ['USE CATALOG']}
SCHEMA  northwave_telco.gold                     {'retention_analysts': ['USE SCHEMA'], 'retention_agents': ['USE SCHEMA']}
SCHEMA  northwave_telco.silver                   {'retention_analysts': ['USE SCHEMA'], 'retention_agents': ['USE SCHEMA']}
SCHEMA  northwave_telco.bronze                   no retention-group grants
TABLE   northwave_telco.silver.subscribers       {'retention_analysts': ['SELECT'], 'retention_agents': ['SELECT']}
TABLE   northwave_telco.silver.tickets_enriched  {'retention_agents': ['SELECT']}
TABLE   northwave_telco.gold.churn_scores        {'retention_analysts': ['SELECT'], 'retention_agents': ['SELECT']}
TABLE   northwave_telco.gold.retention_offers    {'retention_analysts': ['SELECT'], 'retention_agents': ['SELECT']}
TABLE   northwave_telco.gold.churn_endpoint_payload  no retention-group grants
gold objects with a retention-group grant: 16 (all per table)
```

## Column masks attached (information_schema.column_masks)
```
first_name -> northwave_telco.silver.mask_name     last_name -> northwave_telco.silver.mask_name
email      -> northwave_telco.silver.mask_email    phone     -> northwave_telco.silver.mask_phone
```

## Same user, same query, before and after leaving retention_agents
Query: `SELECT subscriber_id, first_name, last_name, email, phone, region, plan FROM northwave_telco.silver.subscribers ORDER BY subscriber_id LIMIT 3`

**Member of retention_agents:**
```
NW-000001 | Megan  | Chang  | megan.chang0@example.com   | +1-555-604-8764 | Metro North | Plus
NW-000002 | Tammy  | Howard | tammy.howard1@example.com  | +1-555-382-4219 | Inland      | Plus
NW-000003 | Lauren | Archer | lauren.archer2@example.com | +1-555-892-4115 | Metro North | Basic
```
**Not a member:**
```
NW-000001 | M*** | C*** | ***@example.com | ***-***-8764 | Metro North | Plus
NW-000002 | T*** | H*** | ***@example.com | ***-***-4219 | Inland      | Plus
NW-000003 | L*** | A*** | ***@example.com | ***-***-4115 | Metro North | Basic
```
The partial reveal (initial, domain, last 4 digits) supports a "confirm identity" call script without exposing full contact details.

## PII footprint
Only `silver.subscribers` has PII columns (4 of 14). Gold, the Lakebase synced table, the model, Genie and the LLM prompts carry none.
**Limit (phase 1):** the app reads contact details through UC as its own service principal, which is not in `retention_agents`,
so agents also see the masked form in the app. Phase 2 switches the app to on-behalf-of-user auth so the masks decide per agent.
