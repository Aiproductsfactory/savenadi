"""SaveNadi field-device fleet agent (realistic IoT node emulator).

Emulates the physical 'Sense' layer described in the proposal: a fleet of ESP32 /
buoy nodes that authenticate with their device key and publish **batched**
multi-parameter telemetry plus periodic heartbeats (with uplink RSSI and battery)
— over MQTT (the data bus) or HTTPS, with **store-and-forward** buffering so
readings survive transient connectivity loss on remote LoRaWAN / NB-IoT links.

Reads device credentials from ``data/device_keys.json`` (written by the seeder).

Examples (server must be running; for MQTT also run a broker + iot.mqtt_bridge):
    python -m iot.device_agent --once --inject            # one batch, force an event
    python -m iot.device_agent --interval 2 --nighttime    # continuous over HTTP
    python -m iot.device_agent --transport mqtt --interval 2
"""
from __future__ import annotations

import argparse
import json
import random
import sys
import time
from collections import defaultdict, deque
from datetime import datetime, timezone
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from savenadi.config import settings  # noqa: E402
from savenadi.database import SessionLocal  # noqa: E402
from savenadi.models import Industry, Site  # noqa: E402
from simulator.simulator import (  # noqa: E402
    apply_discharge, clean_reading, night_timestamp, _haversine,
)

API = f"http://{settings.host}:{settings.port}"
KEYS_PATH = settings.db_path.parent / "device_keys.json"

# Per-device store-and-forward buffer (survives transient send failures).
_buffers: dict[str, deque] = defaultdict(lambda: deque(maxlen=500))
# Per-device battery state (%).
_battery: dict[str, float] = {}

RSSI_RANGE = {  # dBm, by uplink technology
    "LoRaWAN": (-130, -105), "Satellite": (-120, -95),
    "NB-IoT": (-110, -85), "4G": (-95, -55),
}


def load_fleet() -> dict:
    if not KEYS_PATH.exists():
        sys.exit(f"No device registry at {KEYS_PATH}. Seed first: python -m savenadi.seed --reset")
    return json.loads(KEYS_PATH.read_text(encoding="utf-8"))


def suspect_for_sites() -> dict[str, Industry]:
    """Map each site name to its nearest same-water-body industry (for event injection)."""
    db = SessionLocal()
    try:
        industries = db.scalars(__import__("sqlalchemy").select(Industry)).all()
        sites = db.scalars(__import__("sqlalchemy").select(Site)).all()
        mapping = {}
        for s in sites:
            cands = [i for i in industries if i.water_body == s.water_body]
            if cands:
                mapping[s.name] = min(
                    cands, key=lambda i: _haversine((s.lat, s.lon), (i.lat, i.lon)))
        return mapping
    finally:
        db.close()


def _battery_for(device_id: str, drain: float) -> float:
    b = _battery.get(device_id, random.uniform(82, 100))
    b -= drain * random.uniform(0.5, 1.5)
    if random.random() < 0.05:           # solar/charging bump
        b = min(100.0, b + random.uniform(1, 4))
    b = max(5.0, b)
    _battery[device_id] = b
    return round(b, 1)


def _rssi_for(uplink: str) -> int:
    lo, hi = RSSI_RANGE.get(uplink, (-95, -55))
    return random.randint(lo, hi)


def _send(session: requests.Session, transport, path: str, payload: dict, key: str):
    """Send one message; on failure raise so caller can buffer."""
    if transport == "mqtt":
        topic = f"savenadi/{payload['device_id']}/{path.rsplit('/', 1)[-1]}"
        session.publish(topic, json.dumps({**payload, "auth": key}))
        return {"queued_mqtt": True}
    r = requests.post(f"{API}{path}", json=payload, headers={"X-Device-Key": key}, timeout=10)
    if r.status_code != 200:
        raise requests.RequestException(f"HTTP {r.status_code}: {r.text[:120]}")
    return r.json()


def _flush_buffer(session, transport, device_id, key) -> int:
    sent = 0
    buf = _buffers[device_id]
    while buf:
        payload = buf[0]
        try:
            _send(session, transport, "/api/v1/telemetry", payload, key)
            buf.popleft()
            sent += 1
        except requests.RequestException:
            break  # still offline; keep buffered
    return sent


def run(args):
    fleet = load_fleet()
    suspects = suspect_for_sites()
    outfall_devices = [(d, m) for d, m in fleet.items() if any("OUT" in s for s in m["sensors"])]

    if args.transport == "mqtt":
        try:
            import paho.mqtt.client as mqtt
            try:
                cli = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
            except (AttributeError, TypeError):
                cli = mqtt.Client()
            host = __import__("os").environ.get("SAVENADI_MQTT_HOST", "127.0.0.1")
            port = int(__import__("os").environ.get("SAVENADI_MQTT_PORT", "1883"))
            cli.connect(host, port, 60)
            cli.loop_start()
            session = cli
        except Exception as exc:
            sys.exit(f"MQTT connect failed: {exc}. Start a broker + iot.mqtt_bridge first.")
    else:
        session = requests.Session()

    print(f"Device agent: {len(fleet)} devices via {args.transport.upper()} -> "
          f"{API if args.transport=='http' else 'MQTT broker'}")
    cycle = 0
    while True:
        cycle += 1
        inject = args.inject if cycle == 1 else (random.random() < args.event_prob)
        event_dev = random.choice(outfall_devices)[0] if (inject and outfall_devices) else None
        online = 0
        alerts = 0

        for device_id, meta in fleet.items():
            # Build a batched telemetry payload for this device's sensors.
            readings = []
            for sc in meta["sensors"]:
                vals = clean_reading()
                ts = None
                if device_id == event_dev and "OUT" in sc:
                    susp = suspects.get(meta["site"])
                    if susp:
                        vals = apply_discharge(vals, susp,
                                               random.uniform(args.min_intensity, args.max_intensity))
                        if args.nighttime:
                            ts = night_timestamp()
                readings.append({"sensor_code": sc, "values": vals,
                                 **({"ts": ts} if ts else {})})
            payload = {"device_id": device_id, "fw": "1.0.0",
                       "rssi": _rssi_for(meta["uplink"]),
                       "battery": _battery_for(device_id, args.battery_drain),
                       "readings": readings}

            # Flush any buffered messages first, then send the fresh one.
            _flush_buffer(session, args.transport, device_id, meta["key"])
            try:
                res = _send(session, args.transport, "/api/v1/telemetry", payload, meta["key"])
                online += 1
                if isinstance(res, dict) and res.get("alerts"):
                    alerts += len(res["alerts"])
                    if event_dev == device_id:
                        print(f"  [ALERT] {meta['site']} -> alerts={res['alerts']} evidence={res.get('evidence')}")
            except requests.RequestException:
                _buffers[device_id].append(payload)  # store-and-forward

            # Occasional heartbeat (devices beat between telemetry batches).
            if cycle % args.heartbeat_every == 0:
                try:
                    _send(session, args.transport, "/api/v1/heartbeat",
                          {"device_id": device_id, "fw": "1.0.0",
                           "rssi": _rssi_for(meta["uplink"]),
                           "battery": _battery.get(device_id, 90)}, meta["key"])
                except requests.RequestException:
                    pass

        buffered = sum(len(b) for b in _buffers.values())
        if event_dev or cycle % 10 == 0:
            print(f"  cycle {cycle}: {online}/{len(fleet)} devices reported"
                  + (f", {alerts} alert(s)" if alerts else "")
                  + (f", {buffered} buffered (offline)" if buffered else "")
                  + (f"  [injected @ {fleet[event_dev]['site']}]" if event_dev else ""))

        if args.once or (args.rounds and cycle >= args.rounds):
            break
        time.sleep(args.interval)

    if args.transport == "mqtt":
        time.sleep(1); session.loop_stop()
    print("Device agent finished.")


def main():
    ap = argparse.ArgumentParser(description="SaveNadi IoT field-device fleet agent")
    ap.add_argument("--transport", choices=["http", "mqtt"], default="http")
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--rounds", type=int, default=0)
    ap.add_argument("--interval", type=float, default=2.0)
    ap.add_argument("--inject", action="store_true")
    ap.add_argument("--event-prob", type=float, default=0.08)
    ap.add_argument("--nighttime", action="store_true")
    ap.add_argument("--heartbeat-every", type=int, default=5)
    ap.add_argument("--battery-drain", type=float, default=0.05)
    ap.add_argument("--min-intensity", type=float, default=0.6)
    ap.add_argument("--max-intensity", type=float, default=1.4)
    run(ap.parse_args())


if __name__ == "__main__":
    main()
