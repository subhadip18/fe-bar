# Evidence 06: Lakebase (operational serving)

- **Project:** `northwave-retention` (Lakebase Autoscaling), branch `production`, endpoint `primary`, database `databricks_postgres`.
- **Setup + check:** `python src/02_lakebase.py --profile fevm --check` (idempotent; auth is a short-lived OAuth DB credential).

| Postgres object | Kind | Source / writer | Purpose |
|---|---|---|---|
| `gold.lb_retention_scores` | Synced table (SNAPSHOT) | UC `gold.churn_scores` | Scores, tier, top-3 reasons and model features for all 39,245 active subscribers. **No PII.** |
| `retention_ops.retention_offers` | Native table (OLTP) | the app | Offers made, outcome, and the score the agent saw at the time |
| CDF config `retention_ops_to_uc` | Lakehouse Sync | `retention_ops` → UC `silver` | Offers land in `silver.lb_retention_offers_history`, so Genie and KPIs see them |

Decisions:
- **All active subscribers synced, not just High.** The app re-scores any subscriber live from this row.
- **SNAPSHOT mode.** At 39k rows a full copy is quick and matches the batch overwrite; CDF + MERGE pays off at millions of rows.
  Snapshots do not refresh themselves, so `score.py` starts the synced-table pipeline after every scoring run.
- **No PII in Lakebase**, because a synced copy sits outside UC column masks.
- **Synced table registered in the existing catalog.** A dedicated Lakebase catalog failed: the metastore is at its
  1,000-catalog limit (`estimated count: 1000, limit: 1000`).

## Check output, abridged (2026-12-15; the "lakehouse sync exists" line is from the setup rerun on 2026-12-16)
```
synced table exists: SyncedTableState.SYNCED_TABLE_ONLINE_NO_PENDING_UPDATE
retention_ops.retention_offers ready
lakehouse sync exists: retention_ops -> northwave_telco.silver
CHECK synced rows by tier: [('High', 3924), ('Low', 27472), ('Medium', 7849)]
CHECK write offer 1 in 264 ms; read back with JOIN in 258 ms: (1, 'NW-046702', 'network_credit', 'pending', 'High', 0.2516,
      'Dropped calls this month; Network complaint this month; Unhappy support contact this month')
CHECK invalid offer_type 'free iphone': rejected by CHECK constraint
CHECK test offer 1 deleted
```
Tier counts match `gold.churn_scores` exactly. The write and the JOIN with the synced score both run inside Postgres, the pattern
the app uses. Latency here is laptop → Azure (about 260-330 ms of network); in-region numbers are in evidence 08.

## Lakehouse Sync history (UC, 2026-12-16)
```
SELECT _pg_change_type, count(*) FROM silver.lb_retention_offers_history GROUP BY 1
insert 6030 | delete 3            (deletes = the --check test rows; gold.retention_offers drops them -> 6,027 offers)
```

## App access survives a snapshot re-sync (checked during code review, 2026-12-15)
Full-refresh update `a2d9d203-…` of the synced-table pipeline → COMPLETED, then read back from `information_schema.role_table_grants`:
```
grants after re-sync: [('gold', 'lb_retention_scores', 'SELECT'), ('retention_ops', 'retention_offers', 'INSERT,SELECT')]
temp role with SELECT+INSERT only: INSERT OK, DELETE denied
```
Least privilege holds after every scoring run: the app cannot update or delete offer history.
