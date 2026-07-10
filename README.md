# 🌊 SaveNadi — AI-Powered Industrial Pollution Monitoring for Maharashtra

**सेव नदी — महाराष्ट्राच्या नद्या वाचवा**

An end-to-end reference system implementing the SaveNadi proposal to the
Government of Maharashtra (Ministry of Environment & Climate Change). It turns
the four-pillar vision — **Sense → Analyse → Respond → Enforce** — into working,
runnable software that monitors rivers, lakes and coastal waters, catches
covert industrial discharge in real time, attributes it to specific polluters,
and produces immutable, court-ready evidence.

> This repository is a software prototype. Physical actuators (IoT probes,
> solenoid valves, drones) are **simulated**, but every decision, calculation,
> timing, routing rule and integrity guarantee is real and inspectable.

---

## The four pillars

| Pillar | Proposal promise | Implemented as |
|--------|------------------|----------------|
| 📡 **Sense** | 47+ IoT sensors, 12 parameters, every 30 s | Device registry + provisioning ([`devices.py`](savenadi/devices.py)), authenticated batched telemetry over **MQTT** ([`iot/mqtt_bridge.py`](iot/mqtt_bridge.py)) or HTTPS, reference **ESP32 firmware** ([`iot/firmware/`](iot/firmware/)), fleet agent ([`iot/device_agent.py`](iot/device_agent.py)) |
| 🩺 **Analyse** | LSTM anomaly detection, chemical fingerprinting, 6–24 h risk | [`detection.py`](savenadi/detection.py) (threshold + robust z-score + EWMA), [`fingerprint.py`](savenadi/fingerprint.py) (cosine attribution), [`risk.py`](savenadi/risk.py) (trend forecast) |
| ⚡ **Respond** | Valve isolation in 90 s, drone dispatch, MPCB/CPCB alert in 5 min | [`response.py`](savenadi/response.py) graduated automated-response planner with routing |
| 📋 **Enforce** | Court-ready evidence, polluter attribution, immutable logs | [`evidence.py`](savenadi/evidence.py) (CPCB-format PDF) + [`audit.py`](savenadi/audit.py) (SHA-256 hash chain) + auto-generated **MPCB Monthly Progress Report** ([`reports.py`](savenadi/reports.py)) |

## OCEMS cross-verification, consent limits & §65B legal certificates

These three capabilities (added per the process study) are what make SaveNadi a
*complement and verifier* of the existing regime rather than a duplicate:

- **OCEMS cross-verification** ([savenadi/ocems.py](savenadi/ocems.py)) — ingests each
  industry's self-reported OCEMS stream (`POST /api/v1/ocems`; simulated by
  [iot/ocems_feed.py](iot/ocems_feed.py)) and cross-checks it against SaveNadi's
  *independent* sensors. Every attributed violation gets a verdict:
  **`corroborated`** (OCEMS agrees), **`divergent`** (OCEMS self-reports clean while we
  detect a violation → suspected under-reporting), **`data_gap`** (OCEMS silent during the
  event → disconnection), or **`not_applicable`**. This *catches OCEMS being switched off* —
  the documented failure the current regime cannot police itself. Status at `GET /api/ocems/status`.
- **Consent-limit mapping** — violations are judged against each unit's **Consent to
  Operate (CTO)** limits, not just generic CPCB norms; exceedances appear in the evidence package.
- **§65B / BSA 2023 §63 certificate** ([savenadi/legal.py](savenadi/legal.py)) — generates the
  court-admissibility certificate for an evidence package in the name of the issuing officer
  (`POST /api/evidence/{ref}/certificate`, MPCB/CPCB/admin only). The hash chain proves
  integrity; this certificate provides the required human attestation.

## Where this fits in Maharashtra's actual process

Before scaling, read [docs/Maharashtra_Process_Study.md](docs/Maharashtra_Process_Study.md) —
a deep study of the **current** regulatory process (MPCB Consent → OCEMS → inspection →
§33A → Environmental Compensation → NGT/SC oversight), how SaveNadi maps onto each step,
and a candid **go / no-go recommendation**. Key point: Maharashtra *already* mandates
continuous monitoring (OCEMS) — so SaveNadi is positioned as an **independent,
regulator-owned verification + attribution + court-ready-evidence layer that closes
OCEMS's documented blind spots**, not as "the first continuous monitoring."

## IoT device integration

The platform models the full physical-to-cloud path described in the deck
(ESP32 nodes · LoRaWAN/4G/NB-IoT/Satellite uplinks · MQTT data bus · Azure-style cloud):

```
 ESP32 / buoy node              MQTT broker            SaveNadi platform
 ┌────────────────┐  publish   ┌──────────┐  bridge   ┌────────────────────┐
 │ firmware reads │ ─────────► │ savenadi/│ ────────► │ /api/v1/telemetry   │
 │ pH DO COD …    │  topic     │ <id>/... │  forward  │  (X-Device-Key auth)│
 │ + heartbeat    │            └──────────┘           │  → full pipeline    │
 └────────────────┘   (or direct HTTPS fallback) ───► └────────────────────┘
```

- **Provisioning & auth** — each device gets a one-time key (PBKDF2-hashed); telemetry
  and heartbeats authenticate with `X-Device-Key`. Provision via `POST /api/devices/provision`.
- **Batched telemetry** — devices send multiple readings per uplink to conserve power
  (`POST /api/v1/telemetry`), each running the full Sense→Analyse→Respond→Enforce pipeline.
- **Fleet health** — RSSI, battery, firmware, uplink type and liveness per device
  (`GET /api/fleet`, **Fleet** tab). Devices go *offline* after 3 min of silence.
- **Store-and-forward** — the field agent buffers readings locally when the link drops
  and flushes them on reconnect (critical for remote LoRaWAN nodes).
- **Reference firmware** — [`iot/firmware/esp32_savenadi.py`](iot/firmware/esp32_savenadi.py)
  (MicroPython) and [`iot/firmware/savenadi_node.ino`](iot/firmware/savenadi_node.ino) (Arduino).

---

## Quick start

```bash
# 1. Install dependencies (Python 3.11+)
pip install -r requirements.txt

# 2. Start the server (seeds the DB + provisions the device fleet on first run)
python run.py
#   -> dashboard at http://127.0.0.1:8000/

# 3. In a second terminal, run the IoT field-device fleet (HTTP transport)
python -m iot.device_agent --interval 2 --event-prob 0.12 --nighttime

# 4. (optional) In a third terminal, run the industry OCEMS self-report feed
#    so the platform can cross-verify it (catches under-reporting / disconnection)
python -m iot.ocems_feed --interval 4 --gap-prob 0.2
```

Open <http://127.0.0.1:8000/> and sign in.

> ⚠️ **Use port 8000, not VS Code Live Server (:5500).** Live Server only serves the
> static files — it has no API, so login and live data won't work there.

### Optional: run over the MQTT data bus

```bash
# Start any MQTT broker, e.g.:
docker run -p 1883:1883 eclipse-mosquitto
# Bridge MQTT -> platform:
python -m iot.mqtt_bridge
# Devices publish over MQTT instead of HTTP:
python -m iot.device_agent --transport mqtt --interval 2
```

### Demo logins

| Username | Password | Role | Can do |
|----------|----------|------|--------|
| `admin` | `savenadi123` | Administrator | Everything, incl. audit verify |
| `mpcb` | `mpcb123` | MPCB officer | View + acknowledge/resolve alerts, verify audit |
| `cpcb` | `cpcb123` | CPCB cell | View + acknowledge/resolve, verify audit |
| `municipal` | `muni123` | Municipal | View + acknowledge/resolve |
| `viewer` | `viewer123` | NGT/NGO observer | Read-only |

---

## What you'll see

1. **Live map** of Maharashtra deployment zones (MMR / Ulhas-Mithi-Thane Creek,
   Nashik-Godavari, Pune-Bhima, Konkan-Raigad), markers coloured by live status.
2. **KPI strip** — sites, readings/24 h, anomalies, severe events, open alerts,
   evidence packages sealed.
3. **Live event feed** (WebSocket) streaming readings and alerts in real time.
4. **Alerts** with automated-response logs, **AI polluter attribution**
   (e.g. *Kalyan Dyestuff & Textiles — 95 % confidence*), and predictive risk.
5. **Evidence** tab — sealed packages, each downloadable as a **CPCB/NGT-format
   PDF** with a chain-of-custody sensor log and SHA-256 attestation.
6. **Audit** tab — one-click verification of the tamper-evident hash chain.

### Try the demo flow

```bash
# Force one nighttime illegal-discharge event and watch it flow end-to-end:
python -m simulator.simulator --once --inject --nighttime
```
You'll get an anomaly → attribution → automated response → sealed evidence
`SNE-2026-NNNNNN` with a downloadable PDF, all visible live in the dashboard.

---

## Architecture

```
 IoT sensors (simulated)                 FastAPI server (savenadi/main.py)
 ┌─────────────────────┐   POST /api/ingest   ┌──────────────────────────────┐
 │ simulator/simulator │ ───────────────────► │ pipeline.process_reading()    │
 │  pH DO COD BOD ...  │                       │  1 store reading (SQLite)     │
 │  heavy metals ...   │                       │  2 detection.analyse()        │
 └─────────────────────┘                       │  3 fingerprint.attribute()    │
                                               │  4 risk.forecast()            │
   Web dashboard (web/)  ◄── WebSocket /ws ──  │  5 response.plan_response()   │
   Leaflet + Chart.js                          │  6 evidence.build_package()   │
        ▲                                       │  7 audit.record() (hash chain)│
        └──────── REST /api/* (JWT) ──────────  └──────────────────────────────┘
```

### Module map (`savenadi/`)

| File | Responsibility |
|------|----------------|
| `standards.py` | Water-quality parameters + CPCB/MPCB regulatory limits |
| `devices.py` | IoT device registry: provisioning, key auth, heartbeats, fleet |
| `ocems.py` | OCEMS cross-verification (corroborated/divergent/data-gap) |
| `legal.py` | Section 65B / BSA 2023 §63 admissibility certificate + PDF |
| `reports.py` | Auto-generated MPCB Monthly Progress Report (MPR) + PDF |
| `models.py` / `database.py` | SQLAlchemy ORM + engine (SQLite) |
| `auth.py` | PBKDF2 password hashing + HMAC bearer tokens + role guards (stdlib only) |
| `detection.py` | Anomaly engine: threshold + robust z-score + EWMA, nighttime flag |
| `fingerprint.py` | Chemical-signature polluter attribution (cosine + proximity) |
| `risk.py` | 6/12/24 h predictive risk forecast |
| `response.py` | Automated graduated response + regulator routing |
| `audit.py` | Tamper-evident SHA-256 hash chain + verifier |
| `evidence.py` | Court-ready evidence assembly + CPCB-format PDF (ReportLab) |
| `pipeline.py` | Orchestrates the full Sense→Analyse→Respond→Enforce flow |
| `analytics.py` | Dashboard aggregates, time-series, trends |
| `ws.py` | WebSocket live-event hub |
| `main.py` | FastAPI app: routes, auth, static dashboard, WebSocket |
| `seed.py` | Maharashtra zones, sensors, industries (fingerprints), users |

---

## Why this answers the legal mandate

- **Continuous monitoring** (not post-facto lab tests) — every reading scored on arrival.
- **Polluter attribution** — chemical fingerprinting names the specific unit, as NGT requires.
- **Court-admissible evidence** — immutable hash-chained logs + chain of custody.
  Tampering with any historical record is detected and pinpointed (try editing a
  row and hitting *Verify integrity* in the Audit tab).
- **Inter-agency coordination** — single dashboard connecting MPCB, CPCB and
  municipal bodies with role-based access.

---

## API reference (selected)

| Method | Path | Auth | Purpose |
|--------|------|------|---------|
| `POST` | `/api/auth/login` | – | Obtain bearer token |
| `POST` | `/api/v1/telemetry` | device key | Batched device telemetry (full pipeline) |
| `POST` | `/api/v1/heartbeat` | device key | Device liveness + RSSI/battery |
| `POST` | `/api/devices/provision` | admin | Provision a device, returns key once |
| `GET` | `/api/fleet` | any | IoT fleet health & connectivity |
| `POST` | `/api/v1/ocems` | – | Industry self-reported OCEMS reading |
| `GET` | `/api/ocems/status` | any | OCEMS connectivity per unit |
| `POST` | `/api/evidence/{ref}/certificate` | mpcb/cpcb/admin | Issue §65B/§63 certificate (PDF) |
| `GET` | `/api/reports/mpr?month=YYYY-MM` | any | Monthly Progress Report (JSON) |
| `GET` | `/api/reports/mpr/pdf` | admin/mpcb/cpcb | MPR as PDF |
| `POST` | `/api/ingest` | – | Simple single reading (local simulator) |
| `GET` | `/api/overview` | any | KPI summary |
| `GET` | `/api/sites` | any | Live site status (map) |
| `GET` | `/api/sites/{id}/timeseries?param=cod&hours=6` | any | Parameter history |
| `GET` | `/api/alerts?status=open` | any | Alerts with response + attribution |
| `POST` | `/api/alerts/{id}/ack` | mpcb/cpcb/municipal | Acknowledge / resolve |
| `GET` | `/api/evidence` / `/api/evidence/{ref}` | any | Evidence list / detail |
| `GET` | `/api/evidence/{ref}/pdf` | any | Download court-ready PDF |
| `GET` | `/api/audit/verify` | admin/mpcb/cpcb | Verify hash chain integrity |

Interactive API docs: <http://127.0.0.1:8000/docs>

---

## Configuration

Copy `.env.example` to `.env` to override defaults (secret key, DB path,
evidence directory, token TTL, host/port). All settings have safe development
defaults, so the system runs with zero configuration.

## Notes & next steps for production

- Swap SQLite → PostgreSQL/TimescaleDB or InfluxDB (proposal mentions Azure IoT
  Hub + InfluxDB); ingestion is already write-through and DB-agnostic via SQLAlchemy.
- Replace the simulator with real LoRaWAN / NB-IoT device telemetry over MQTT.
- Promote the audit chain anchor to a notarised/append-only store for stronger
  legal non-repudiation.
- Train the LSTM/XGBoost models on historical MPCB data (the proposal's "Share
  MPCB Data" ask) and slot them behind the same `detection`/`risk` interfaces.

---

*Prototype built for the SaveNadi proposal · Aegis School of Data Science & AI ·
Bharat AI Innovation Expo 2026.*
