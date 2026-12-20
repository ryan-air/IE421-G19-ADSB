# Fall 2025 tracker archive

This archive preserves the Leaflet and Cesium pages, Node server and Raspberry Pi
deployment notes from the [Fall 2025 project](../../PROJECT_REPORT.md) by
Saksham Gupta and Apoorv Sagar Pitta. The archived deployment script assumes
the original checkout layout, available at the Git tag `fall2025-final`.

Use [Group 09’s dashboard](../../bench/group05/README.md#launch)
for tracking or the [IQ Workbench](../../bench/iq-gui/USER_GUIDE.md) for
signal experiments. The gateway serves data and its browser client separately.

The aircraft type lookup now lives in `data/aircraft-types-by-hex.json` at
the repository root. The active browser client lives in
`gateway/public/live-feed.js`. Gateway regression tests compare prediction
math against the original Kalman and probability cone modules in this archive.
The [legacy benchmark](../../bench/legacy/README.md) still extracts its own
pinned snapshot. See [NOTICE](../../NOTICE) for attribution and reuse.
