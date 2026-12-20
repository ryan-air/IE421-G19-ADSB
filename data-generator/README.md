# Fall 2025 mock aircraft generator

This archived Node.js service writes simulated tracks to PostgreSQL.
For Group 09’s signal experiments, use the [IQ Workbench](../bench/iq-gui/USER_GUIDE.md)
or the [C++ generator](../core/README.md#synthetic-iq-workstream-a-readme_updatesmd-224).
The current dashboard receives tracks through the gateway.

## Run the archived generator

Use a disposable database with the legacy `aircraft`, `aircraft_history` and
`aircraft_sessions` tables. The [receiver schema](../ads-b-receiver/schema.sql)
creates a separate set of tables for real traffic. The generator deletes old
history and removes generated aircraft when they leave range or the service
shuts down.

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
