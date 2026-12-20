# Fall 2025 tracker archive

This archive preserves the Leaflet and Cesium pages, Node server and Raspberry Pi
deployment notes from the [Fall 2025 project](../../PROJECT_REPORT.md) by
Saksham Gupta and Apoorv Sagar Pitta. The archived deployment script assumes
the original checkout layout, available at the Git tag `fall2025-final`.
For this checkout, follow the [updated installation notes](../../FALL2025_README.md#installation)
and the [streamer guide](../../ads-b-receiver/README.md).

Use [Group 09’s dashboard](../../bench/group05/README.md#launch)
for tracking or the [IQ Workbench](../../bench/iq-gui/USER_GUIDE.md) for
signal experiments. The gateway serves data and its browser client separately.

The gateway uses the [aircraft type lookup](../../data/aircraft-types-by-hex.json)
and [browser client](../../gateway/public/live-feed.js) outside this archive.
[Gateway regression tests](../../gateway/test/prediction.test.mjs) compare prediction
math against the original Kalman and probability cone modules in this archive.
The [legacy benchmark](../../bench/legacy/README.md) still extracts its own
pinned snapshot. See [NOTICE](../../NOTICE) for attribution and reuse.
