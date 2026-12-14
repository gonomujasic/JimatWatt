# JimatWatt 2.1

Smart energy. Better timing. Your choice.

An educational IoT prototype: ENERTALK historical replay, existing Random Forest demand forecasts and budget guidance, ThingSpeak notifications, M5StickS3 display/speaker, Grove Vision AI V2 occupancy and persistent MySQL storage.

**Status:** integration build based on the supplied Cloud v0.3 archive and subsequent v0.6 `app.py` / `test_home_meter.py`. Original RF models, data, evaluation results and Python engine are included unchanged. `home_meter.py`, `home_sync.py`, and `test_home_sync.py` were absent and have been reconstructed from the supplied interface and test expectations. All 25 supplied legacy/household tests plus 2 reconstructed sync tests and 2 new API tests passed locally. Exact untested v0.6 behavior is not guaranteed. Original MQTT firmware and custom WAV asset are still missing; this build uses HTTPS polling and tone alerts. No new model was trained. Camera remains disabled until hardware verification.

## Architecture

```mermaid
flowchart LR
    A[ENERTALK H00/H01/H12 replay] --> B[Existing Python RF engine]
    B --> C[Streamlit dashboard and decision logic]
    C -->|Existing fields 1-8| D[ThingSpeak]
    D -->|HTTPS GET| E[M5StickS3 screen and speaker]
    F[OV5647 camera] --> G[Grove Vision AI V2 person detector]
    G -->|I2C person metadata| E
    E -->|HTTP POST on trusted LAN or HTTPS| H[FastAPI]
    C -->|Snapshot POST| H
    H --> I[(MySQL)]
    H -->|Latest room state| C
```

The device sends counts and camera success/failure only, not images. Physical household identity is fixed independently of the display mode. Server reception time is UTC; ENERTALK historical replay time is separate. One device per household is assumed. Real-time occupancy is contextual information, **not** an RF input, a whole-house presence guarantee, or a reason to automatically suppress alerts.

## 1. Start MySQL and API (Mac / Docker Desktop)

```sh
cp .env.example .env
# Edit .env: replace both DB passwords, DATABASE_URL password, and API keys.
# Use e.g. openssl rand -hex 32 to generate each key independently.
docker compose up -d --build
curl http://localhost:8000/health
```

Swagger API: http://localhost:8000/docs. MySQL is internal to Docker, not exposed to the LAN. The API is exposed on port 8000 for your Stick. Use only a trusted private LAN for HTTP testing; do not port-forward. For remote deployment use an HTTPS reverse proxy, certificates, access control and per-device credentials. MySQL creates four tables automatically on startup. To stop without deleting stored records: `docker compose down` (do not add `-v`).

## 2. Test without hardware

```sh
# From repository root: load only a trusted local .env file you edited yourself.
set -a; source .env; set +a
curl -X POST http://localhost:8000/v1/occupancy \
  -H "X-API-Key: $DEVICE_API_KEY" -H 'Content-Type: application/json' \
  -d '{"device_id":"sticks3-01","household":"H01","camera_ok":true,"person_count":1}'
curl http://localhost:8000/v1/occupancy/H01 -H "X-API-Key: $DASHBOARD_API_KEY"
```

Expected `OCCUPIED`. Zero people at first boot does not mean AWAY: repeated successful no-person observations are required for 600 seconds. A failed inference or stale reporting (>90 s) gives UNKNOWN. Any detection resets the clear period. A sensor gap interrupts the no-person period. Within 10 minutes of a detection the room can remain OCCUPIED while detections are absent; a short conservative UNKNOWN period is possible before the full clear interval is reached. Counts are camera field-of-view observations, not unique people.

To test storage, use a synthetic snapshot (not research data):

```sh
curl -X POST http://localhost:8000/v1/snapshots \
  -H "X-API-Key: $DASHBOARD_API_KEY" -H 'Content-Type: application/json' \
  -d '{"channel":"Community","historical_time":"2017-01-01T00:15:00+09:00","fields":{"field4":1.2,"field6":0,"field8":0},"predictions":{"forecast_30min_kw":1.4},"status":"synthetic smoke test"}'
docker compose exec db mysql -u jimatwatt -p jimatwatt
```

```sql
SHOW TABLES;
SELECT household, person_count, state, received_at FROM occupancy_readings ORDER BY id DESC LIMIT 10;
SELECT channel, historical_time, fields FROM energy_readings ORDER BY id DESC LIMIT 5;
```

## 3. Run the dashboard

The ZIP includes the original ENERTALK processed data, evaluation files and the three trained models in `dashboard/data/` and `dashboard/models/`. Use these trusted supplied model artifacts only (joblib files can execute code during loading). The original `engine.py`, `dashboard_core.py`, `train_models.py`, and `demo.py` remain in place. Do not retrain to reproduce the demo.

```sh
cd dashboard
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
cp cloud_config.example.json cloud_config.json
# Fill channel IDs and write/read keys locally; optional for offline mode.
cd ..
set -a; source .env; set +a  # optional if running without database
cd dashboard
python -m streamlit run app.py
```

If `python3.12` is not available, use a compatible Python 3.11–3.13 environment. Start with Community and H01. The supplied v0.6 dashboard retains 15-minute virtual appliance replay, conditional budget risk, and readback-verified ThingSpeak publishing. The new server is optional: cloud publishing does not depend on database availability. Snapshots are stored on render with payload deduplication. Household snapshot historical time is the completed-interval timestamp rather than the original selected completed date alone. Occupancy is live camera context, not historical occupancy, a new RF feature, or automatic appliance control. API failures are displayed; there is no offline retry queue. Model/data folders are ignored in Git; a Git clone must restore them from this ZIP or the original v0.3 archive before local dashboard execution.

## 4. Firmware (PlatformIO / VS Code)

```sh
cp firmware/include/secrets.example.h firmware/include/secrets.h
```

Set Wi-Fi credentials or the Wi-FiManager setup password, private ThingSpeak channel IDs/read keys and the verified CA certificate from the existing project. Set `JW_API_URL` to your Mac's LAN IP address (not localhost), `JW_API_KEY` to the device key in .env, and enable `JW_ALLOW_LAN_HTTP` **only for the private LAN prototype**. The firmware refuses an insecure HTTPS connection. The example contains no valid credentials.

In `firmware/include/config.h`, choose the fixed household, check camera wiring, flash a compatible person object-detection model using SenseCraft AI and verify its person label ID and confidence units before setting `JW_CAMERA_ENABLED true`. Do not enable before testing the voltage and pin mapping. The firmware uses the SSCMA I2C detection boxes; a classifier-only model will not work with this code.

Open the `firmware` directory in VS Code with PlatformIO, or:

```sh
cd firmware
pio run
pio run -t upload
pio device monitor
```

The recovered HTTPS `main.cpp` preserves buttons and cloud screens. Reconstructed `alert_logic.h` supports household alert codes 3 (HIGH USAGE) and 5 (BUDGET RISK); entry tracking is per channel, with a tone on entry into a household warning (codes 1, 2, 5). First poll does not sound an alarm. The original MQTT implementation, original WAV and exact prior alert helper were not supplied. Restore those source files for equivalent physical behavior; this build is HTTPS-only. Hardware timing, speaker, model compatibility and PlatformIO compilation must be verified on the Stick. The dependency versions of Git libraries should be pinned to known working commits after a successful build.

## 5. GitHub

```sh
git init -b main
git add .
git status --short
git diff --cached --stat
# Inspect all staged files for credentials, datasets and model licensing before commit.
git commit -m "Initial JimatWatt v2 architecture"
git remote add origin https://github.com/YOUR_USERNAME/JimatWatt.git
git push -u origin main
```

Create an empty GitHub repository first (private recommended for course code). `.gitignore` excludes `.env`, `secrets.h`, `cloud_config.json`, model/data folders, binary models, local DB files, PlatformIO build artifacts and Python caches. Do not commit credentials under other filenames. If a secret was ever committed, rotate it; gitignore does not remove history. The original research datasets/models should only be shared if their licences allow it. No license for the prior project is assumed.

## Tests

```sh
cd dashboard
PYTHONPATH=.:tests python -m unittest discover -s tests -v
cd ../server
python -m pip install -r requirements.txt pytest httpx
PYTHONPATH=. pytest -q
```

Local result: 27 dashboard tests and 2 API tests passed. The dashboard suite covers original inference and replay, supplied household numeric regression tests, and mock ThingSpeak sync. API tests cover authentication, occupancy states, invalid input and atomic deduplicated persistence on SQLite. Streamlit syntax was checked, but no live Streamlit browser session, MySQL instance, real ThingSpeak connection, MQTT or physical hardware build was verified. GitHub Actions always runs API tests and dashboard syntax checks; it runs model-dependent dashboard tests only when data/model assets are present.
