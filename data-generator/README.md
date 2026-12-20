# Fall 2025 mock aircraft generator

This archived Node.js service writes simulated tracks to PostgreSQL.
For Group 09’s signal experiments, use the [IQ Workbench](../bench/iq-gui/USER_GUIDE.md)
or the [C++ generator](../core/README.md#synthetic-iq-workstream-a-readme_updatesmd-224).
The [current dashboard](../bench/group05/README.md#launch) receives tracks
through the gateway or its [optional PostgreSQL source](../bench/group05/POSTGRES.md).
Neither path reads this generator's tables.

## Run the archived generator

**Use a disposable database.** Every five minutes the generator deletes
**all** rows older than two hours from `aircraft_history`, including rows
from other writers. It also deletes aircraft, history and session rows by
hex address when aircraft leave range and on graceful shutdown.

The service expects a PostgreSQL server with TLS and three pre-existing
tables. The [write queries](index.js#L200-L246) require a unique `hex` key
on both `aircraft` and `aircraft_sessions`, plus an `aircraft_history` table
that accepts repeated addresses. The [receiver schema](../ads-b-receiver/schema.sql)
creates a separate set of `*_real` tables. It does not provision this service.

Set `DATABASE_URL` in your shell or in `data-generator/.env`. From the
repository root, run

```bash
cd data-generator
npm ci
npm start
```

[The generator](index.js) starts with three to eight aircraft around
Champaign, Illinois, and updates their positions every two seconds.
`MAX_RANGE_NM` controls the sensor radius in nautical miles and defaults to 200.
Use **Ctrl+C** to stop the service. See [NOTICE](../NOTICE) for attribution and reuse.
