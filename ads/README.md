# Aircraft Tracker UI

This checkout includes a Leaflet map and a Cesium globe derived from the Fall 2025 Group 19 tracker. The [gateway](../gateway/README.md) serves these views from the live or replayed track feed. Reproducing the older Postgres-backed deployment uses the [Fall 2025 deployment guide](../DEPLOYMENT.md).

## Spring 2025 demo baseline

The [Group 05 integration](../bench/group05/README.md) stages the professor's
Spring 2025 Cesium tracker from the pinned Box source and connects it to the
Group 09 live or replayed track feed. This checkout's `ads/` directory
continues to provide the Fall 2025 baseline identified by `fall2025-final`.
Camera associations and RF angular measurements are still open for the
Spring demo. See the [camera research tracker](../PROFESSOR_FEEDBACK.md#5-skyline-footage-and-the-spring-2025-ui).

For the optional **IQ Workbench** button, follow the
[Group 05 dashboard walkthrough](../bench/iq-gui/USER_GUIDE.md#open-the-workbench-in-group-05).
The button appears in the staged Spring 2025 tracker on port 8001. The maps
served by the gateway on port 8080 continue to show the track feed.

## Run the map in this checkout

Follow the [gateway quick start](../gateway/README.md#quick-start) from the repository root. It generates a small track recording, starts the Node 22 gateway, and replays the recording. The 2D map is at [localhost:8080](http://127.0.0.1:8080/) and the 3D view at [localhost:8080/3d.html](http://127.0.0.1:8080/3d.html). This path uses the gateway's in-memory track state and needs no Postgres connection.

| Files | Role |
|---|---|
| `index.html`, `app.js`, `styles.css` | 2D track map and aircraft details |
| `3d.html`, `cesium-app.js` | 3D globe |
| `live-feed.js` | Shared WebSocket feed adapter |
| `server.js`, `adsb-web.service`, `nginx-adsb.conf` | Fall 2025 database-driven web server and deployment |

See the [Fall 2025 README](../FALL2025_README.md), [archived report](../PROJECT_REPORT.md), and [NOTICE](../NOTICE) for original contributions and reuse information.
