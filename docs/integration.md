# Integration notes

## New endpoints

| Method and path | Auth | Purpose |
|---|---|---|
| GET /health | none | Process health |
| POST /v1/occupancy | device key | Store successful person count or failed inference, return state |
| GET /v1/occupancy/{household} | dashboard key | Latest room state with stale check |
| POST /v1/snapshots | dashboard key | Persist energy snapshot, prediction and alert in one transaction |

## Database

- `occupancy_readings`: device, fixed household, camera status, count (nullable), state, received_at, last_seen, clear_since.
- `energy_readings`: channel, historical time, received_at, original ThingSpeak field payload (JSON), status, unique payload hash.
- `predictions`: one linked prediction payload per snapshot (JSON).
- `alerts`: one linked alert record per snapshot, including code 0 (normal), and buzzer request flag for Community.

These are prototype snapshot tables, not a production time-series schema. An actual alert event history would separately track transitions and delivery receipts. Use Alembic for schema migration if the DB evolves; create_all only creates missing tables. Configure one API process and one sensor per household for this prototype, avoiding concurrent writes from the same device. Retention and deletion policies should be established before collecting real home data.

## Hardware verification

StickS3 official port: black GND, red 5V, yellow G9, white G10. The code assumes G9 SDA and G10 SCL. Check the camera module's exact supply and signal-level specifications against the installed revision before wiring. Use a shared GND and the appropriate level shifting if the signal voltages differ. Never assume 5V supply means 5V-safe GPIO. Configure the SSCMA detector label, and use a separate regulated supply if the port cannot provide sufficient current. Test sensor independently before enabling it in the energy firmware.

- M5Stack: https://docs.m5stack.com/en/core/StickS3
- Seeed Arduino I2C example: https://wiki.seeedstudio.com/grove_vision_ai_v2_at/
- Seeed module: https://wiki.seeedstudio.com/grove_vision_ai_v2/

## What was restored versus new

Original v0.3: `engine.py`, `dashboard_core.py`, RF joblib files (SHA-256 unchanged), processed input data, evaluation CSVs, original tests and the original ThingSpeak client (extended only with two Home codes). Later supplied: v0.6 `app.py` (adapted for persistence), `tests/test_home_meter.py` (unchanged). Reconstructed: `home_meter.py`, `home_sync.py`, `test_home_sync.py` (including mock API). New: persistence API, SQLAlchemy tables, Compose, adapter, camera module, secret templates, Git rules and tests. Firmware source is recovered HTTPS-only code; alert helper is reconstructed, MQTT and WAV are missing.

### Reconstructed household policy

The expected 96-slot profile uses November–December training-set median power by slot, scaled to the original RF next-day energy forecast. Completed actual energy replaces elapsed expected energy; missing readings use explicit estimates. The high-usage threshold is a reconstructed rule (three median absolute deviations with a 0.3 kW floor), not a recovered original parameter. Active excess is detected from combined meter readings, not from switch state. The daily-repeat scenario adds detected excess over the remaining subsequent days; it does not predict operating hours. Allowance and active next-day display estimates are reconstructed approximations. The supplied demo numbers reproduce 421.34875 kWh conditional forecast and 407.07380 kWh adjusted forecast after switch-off. All supplied test assertions pass; broader behavior is not proven identical to the missing implementation. Do not report this as a new model performance experiment.

## Validation order

1. Existing RF/dashboard runs with local files and original models; verify existing published metrics without retraining.
2. MySQL/API health and synthetic snapshots; compare MySQL records with API results.
3. Verify camera outputs for person/no person, occlusion, low light and disconnected camera.
4. Verify state transitions and stale readings; confirm no image data transmitted.
5. Verify ThingSpeak Community and Home displays, physical mode buttons and audio alerts; compare with original behaviour.
6. Verify a historical replay record and live occupancy remain labelled as distinct sources.

The prototype gives room-level context only. Occupancy does not silently alter the existing trained model or alert thresholds. A follow-on user-approved policy can use context for voluntary guidance after tests.
