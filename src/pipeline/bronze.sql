-- BRONZE: raw feeds as landed, ingested incrementally with Auto Loader (STREAM read_files).
-- Schema-on-read. No cleaning here, so every defect stays visible and auditable. Each row keeps
-- its source file and ingest time for lineage.

CREATE OR REFRESH STREAMING TABLE bronze.subscribers
COMMENT 'CRM subscriber extract (CSV), raw. Contains PII and duplicates.'
AS SELECT *, _metadata.file_path AS _source_file, current_timestamp() AS _ingested_at
FROM STREAM read_files('${landing_path}/subscribers', format => 'csv', header => true);

CREATE OR REFRESH STREAMING TABLE bronze.usage
COMMENT 'Monthly network usage per subscriber (JSON), raw'
AS SELECT *, _metadata.file_path AS _source_file, current_timestamp() AS _ingested_at
FROM STREAM read_files('${landing_path}/usage', format => 'json');

CREATE OR REFRESH STREAMING TABLE bronze.billing
COMMENT 'Monthly invoices (CSV), raw'
AS SELECT *, _metadata.file_path AS _source_file, current_timestamp() AS _ingested_at
FROM STREAM read_files('${landing_path}/billing', format => 'csv', header => true);

CREATE OR REFRESH STREAMING TABLE bronze.tickets
COMMENT 'Support tickets (JSON), raw free text with no category or sentiment'
AS SELECT *, _metadata.file_path AS _source_file, current_timestamp() AS _ingested_at
FROM STREAM read_files('${landing_path}/tickets', format => 'json');

CREATE OR REFRESH STREAMING TABLE bronze.network_incidents
COMMENT 'Network operations incident log (JSON), raw'
AS SELECT *, _metadata.file_path AS _source_file, current_timestamp() AS _ingested_at
FROM STREAM read_files('${landing_path}/network_incidents', format => 'json');
