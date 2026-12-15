# Fall 2025 tracker archive

Group 19's Leaflet and Cesium pages, Node server, service definitions and
Raspberry Pi deployment instructions are retained here for historical
comparisons. They are retired from the current launch and deployment paths.
The archived deployment script assumes the original checkout layout.

Use the [Spring 2025 Group 05 dashboard](../../bench/group05/README.md#launch)
for tracking or the [IQ Workbench](../../bench/iq-gui/USER_GUIDE.md) for
signal experiments. The gateway serves data and its browser client separately.

The aircraft type lookup now lives in `data/aircraft-types-by-hex.json` at
the repository root. The active browser client lives in
`gateway/public/live-feed.js`. Gateway regression tests compare prediction
math against the original Kalman and probability cone modules in this archive.
The [legacy benchmark](../../bench/legacy/README.md) still extracts its own
pinned snapshot. See [NOTICE](../../NOTICE) for attribution and reuse.
