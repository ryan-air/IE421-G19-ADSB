# Aircraft Tracker UI

This checkout includes a Leaflet map and a Cesium globe derived from the Fall 2025 Group 19 tracker. The [gateway](../gateway/README.md) serves these views from the live or replayed track feed. Reproducing the older Postgres-backed deployment uses the [Fall 2025 deployment guide](../DEPLOYMENT.md).

## Spring 2025 demo baseline

The professor asked Group 09 to use the **previous group's Spring 2025 UI** for the demo. The original Spring 2025 source and revision have yet to be located. The UI in this checkout has a documented Fall 2025 lineage and is available for testing track replay. The `fall2025-final` tag identifies the Fall 2025 benchmark baseline.

Once the Spring source is identified, pin its repository and revision and preserve its visual layout and controls. Connect the replay feed and layer in verified aircraft associations, ADS-B fields, and RF measurements such as carrier offset and arrival direction when available. Display association confidence and the timing reference used for the skyline segment. See the [camera research tracker](../PROFESSOR_FEEDBACK.md#5-skyline-footage-and-the-spring-2025-ui).

## Run the map in this checkout

Follow the [gateway quick start](../gateway/README.md#quick-start) from the repository root. It generates a small track recording, starts the Node 22 gateway, and replays the recording. The 2D map is at [localhost:8080](http://127.0.0.1:8080/) and the 3D view at [localhost:8080/3d.html](http://127.0.0.1:8080/3d.html). This path uses the gateway's in-memory track state and needs no Postgres connection.

| Files | Role |
|---|---|
| `index.html`, `app.js`, `styles.css` | 2D track map and aircraft details |
| `3d.html`, `cesium-app.js` | 3D globe |
| `live-feed.js` | Shared WebSocket feed adapter |
| `server.js`, `adsb-web.service`, `nginx-adsb.conf` | Fall 2025 database-driven web server and deployment |

See the [Fall 2025 README](../FALL2025_README.md), [archived report](../PROJECT_REPORT.md), and [NOTICE](../NOTICE) for original contributions and reuse information.
