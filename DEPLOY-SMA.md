# Countly Community Edition tester-env deployment (SMA)

Reproducible source-built environment for Countly Community Edition (`Countly/countly-server`),
used by the RL training corpus for deterministic UI testing scenarios.

## Baseline and Provenance

| Field | Value |
| --- | --- |
| Upstream repo | `https://github.com/Countly/countly-server` |
| Upstream release tag | `25.03.61` |
| Upstream commit SHA | `19c84a262b3fe061e5c2dd9af00921e5054b4bba` |
| Canonical fork | `https://github.com/sma-rl-dev/countly-community-edition` |
| Fork branch | `tester-env-baseline` |

Tester-env tooling lives at the fork root:
- `tester-env` (CLI entrypoint)
- `Dockerfile.tester-env` (3-stage `node:26-trixie-slim` build from editable source: `deps` -> `builder` running `./bin/docker/modify.sh`, `countly update sdk-web`, and `npx grunt dist-all` -> `runtime` as `1001:0` with `tini`)
- `docker-compose.tester-env.yml` (`mongodb` `mongo:8.0` + `countly-api` + `countly-frontend` + `nginx:alpine`)
- `tester-env.nginx.conf` (proxies `/i`, `/i/`, `/o`, `/o/` to `countly-api:3001` and `/` to `countly-frontend:6001`)
- `tester-env-seed.py` (deterministic Northstar workspace seed script)
- `tester-env-verify.py` (end-to-end login, dashboard, analytics, and plugin API verification script)
- `DEPLOY-SMA.md` (this file)

## Quick Start

```bash
./tester-env deploy   # Build image from source, start Compose stack, run /setup for admin
./tester-env seed     # Populate Northstar Web/Mobile apps, traffic, dashboard, alerts, remote-config, and analyst user
./tester-env verify   # Assert login -> /dashboard and all seeded metrics/views/events/plugins
./tester-env reset    # Stop and remove containers + volumes (keeps image)
./tester-env stop     # Stop containers (preserves volumes)
./tester-env status   # Show container status and /ping HTTP health
./tester-env logs     # Tail container logs (supports extra compose logs flags/services)
./tester-env help     # Show usage and environment options
```

Options and environment variables:
- `--run-id ID` / `RUN_ID`: isolates Compose project (`tester-env-countly-ce[-<safe-run-id>]`), containers, and `mongodb_data` volume; never baked into `IMAGE_TAG` (default: `default`)
- `--port PORT` / `PORT`: host port bound by `nginx:alpine` (default `8135`)
- `IMAGE_TAG`: content-addressed image tag exported by `scripts/rl-env` (default `tester-env-countly-community-edition:dev`)
- `TESTER_ENV_BROWSER_ORIGIN` / `BASE_URL`: browser-visible origin (default `http://localhost:${PORT}`); sets `COUNTLY_CONFIG_PROTOCOL` and `COUNTLY_CONFIG_HOSTNAME` on `countly-api` and `countly-frontend`
- `COUNTLY_ADMIN_NAME`, `COUNTLY_ADMIN_EMAIL`, `COUNTLY_ADMIN_USERNAME`, `COUNTLY_ADMIN_PASSWORD`: global admin credentials (defaults: `Tester Admin`, `tester@example.com`, `TesterPass123!`)
- `COUNTLY_PLUGINS`: comma-separated Community Edition plugin list (defaults to 31 CE plugins)

## URLs and Deterministic Credentials

- Host URL: `http://localhost:8135/`
- Browser container URL: `http://host.docker.internal:8135/`
- Global Admin account: `tester@example.com` / `TesterPass123!`
- Non-admin Analyst account (seeded by `./tester-env seed`): `analyst@northstar.example` / `AnalystPass123!` (`Maya Lin`, user of `Northstar Web`, admin of `Northstar Mobile`)

## Source-Build Topology & Offline Scope

- **Compose stack (`docker-compose.tester-env.yml`)**:
  - `mongodb`: `mongo:8.0` with persistent `mongodb_data` volume and `mongosh` healthcheck.
  - `countly-api`: `COUNTLY_CONTAINER=api`, `COUNTLY_CONFIG__FILESTORAGE='"gridfs"'`, `COUNTLY_CONFIG_API_API_WORKERS=1`, healthcheck `GET http://localhost:3001/o/ping`.
  - `countly-frontend`: `COUNTLY_CONTAINER=frontend`, healthcheck `GET http://localhost:6001/ping`.
  - `nginx`: `nginx:alpine` serving on host `${PORT:-8135}:80` with `tester-env.nginx.conf`, healthcheck `GET http://127.0.0.1/ping`.
- **Community Edition plugin scope**:
  - Enables the 31 open-source CE plugins: `mobile,web,desktop,plugins,density,locale,browser,sources,views,logger,systemlogs,populator,reports,crashes,push,star-rating,slipping-away-users,compare,server-stats,dbviewer,times-of-day,compliance-hub,alerts,onboarding,consolidate,remote-config,hooks,dashboards,sdk,data-manager,guides`.
  - Enterprise Edition plugins (such as `drill` and `cohorts`) are not present in Community Edition and are not enabled.
- **Offline GeoIP / GeoNames**:
  - `Dockerfile.tester-env` builds offline without a MaxMind license download, using the bundled `geoip-lite` database; on `countly-api` startup, `bin/docker/postinstall.sh` runs `/opt/countly/bin/offline-geocoder/scripts/import_geonames_mongodb.js --if-changed` against MongoDB.

## Seeded Workspace (`Northstar Analytics`)

`./tester-env seed` idempotently provisions:
- **Applications (2)**:
  - `Northstar Web` (`type=web`, key `northstarweb0000000000000000000000000001`): `17` sessions / `12` unique users (`30days`), `13` sessions / `11` users (`7days`), `4` sessions / `4` users (`today`, 2 new / 2 returning); `4` countries (`US`, `GB`, `DE`, `CA`), `4` browsers (`Chrome`, `Firefox`, `Safari`, `Edge`), `4` OSes (`macOS`, `Windows`, `Linux`, `Android`), `4` sources (`google.com`, `github.com/northstar`, `news.ycombinator.com`, `docs.northstar.example`), `4` views (`/home`, `/pricing`, `/checkout`, `/docs/getting-started`), and `4` segmented events (`page_cta_click`, `signup_completed`, `checkout_completed`, `report_exported`).
  - `Northstar Mobile` (`type=mobile`, key `northstarmobile0000000000000000000000002`): `8` sessions / `6` users (`30days`), `6` sessions / `6` users (`7days`), `2` sessions / `2` users (`today`); `3` views (`HomeScreen`, `FeedScreen`, `SettingsScreen`) and `2` events (`onboarding_step`, `item_bookmarked`).
- **Custom Dashboard**: `Northstar Executive Overview` (shared with `all-users`) with 3 widgets (`Web Sessions (30d)`, `Active Users Trend`, `Northstar Q4 KPIs`).
- **Alerts (2)**: enabled `Northstar Web Traffic Drop` (sessions decreased >=25%, daily) and disabled `Checkout Volume Spike` (`checkout_completed` count increased >=40%, daily).
- **Remote Config (3)**: `checkout_banner_text` and `enable_csv_export` (`Running` on `Northstar Web`), `min_supported_version` (`Running` on `Northstar Mobile`).
- **Members & Onboarding state**: `Maya Lin` (`analyst@northstar.example`) plus `subscribe_newsletter=false`, `active_app_id=Northstar Web`, and `session_count=10` so `/login` lands directly on `/dashboard` without setup/consent/quickstart overlays.

## Reset and Idempotence

- `./tester-env reset` executes `docker compose down -v --remove-orphans`, removing containers, networks, and `mongodb_data` while preserving `IMAGE_TAG`.
- `./tester-env seed` cleans up any `Smoke App` leftover, checks existing state/keys/names before creating records, and waits for Countly `WriteBatcher` flush in MongoDB.

## Browser Verification Evidence

Verified in Chromium against `http://host.docker.internal:8135/`:
- **Browser smoke**: wrong-password login showed `Login Failed`; deterministic login (`tester@example.com` / `TesterPass123!`) succeeded; created `Smoke App`, verified persistence across page reload, and inspected it under `Management -> Applications`.
- **Populated workspace check**: verified `Northstar Web` (`17`/`13`/`4` sessions for 30d/7d/today) and `Northstar Mobile` (`8`/`6`/`2` sessions), `Maya Lin` analyst member (`analyst@northstar.example`), `Northstar Executive Overview` custom dashboard with 3 widgets, 2 alerts, and 3 remote-config keys across two deterministic `reset -> deploy -> seed -> verify` cycles.
