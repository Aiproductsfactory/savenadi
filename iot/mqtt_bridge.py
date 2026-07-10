"""MQTT → SaveNadi bridge (the proposal's 'MQTT data bus').

Subscribes to an MQTT broker and forwards device messages to the platform's
authenticated HTTP API. This is the integration point for real field hardware:
ESP32/gateway nodes publish JSON to

    savenadi/<device_id>/telemetry      # batched sensor readings
    savenadi/<device_id>/heartbeat      # liveness + RSSI/battery

and the bridge relays them to ``/api/v1/telemetry`` and ``/api/v1/heartbeat``,
passing each device's key through as ``X-Device-Key`` so device authentication
is preserved end-to-end. In production the broker (e.g. Azure IoT Hub / Mosquitto)
would authenticate devices itself; here the key travels in the payload.

Run a broker first, e.g.:   docker run -p 1883:1883 eclipse-mosquitto
Then:                       python -m iot.mqtt_bridge

Env: SAVENADI_MQTT_HOST (default 127.0.0.1), SAVENADI_MQTT_PORT (1883),
     SAVENADI_API (default http://127.0.0.1:8000)
"""
from __future__ import annotations

import json
import os
import sys

import requests

try:
    import paho.mqtt.client as mqtt
except ImportError:  # pragma: no cover
    sys.exit("paho-mqtt not installed. Run: pip install paho-mqtt")

MQTT_HOST = os.environ.get("SAVENADI_MQTT_HOST", "127.0.0.1")
MQTT_PORT = int(os.environ.get("SAVENADI_MQTT_PORT", "1883"))
API = os.environ.get("SAVENADI_API", "http://127.0.0.1:8000")
TOPIC_TELEMETRY = "savenadi/+/telemetry"
TOPIC_HEARTBEAT = "savenadi/+/heartbeat"

session = requests.Session()


def _forward(path: str, payload: dict) -> None:
    key = payload.pop("auth", None) or payload.pop("key", None)
    headers = {"X-Device-Key": key} if key else {}
    try:
        r = session.post(f"{API}{path}", json=payload, headers=headers, timeout=10)
        tag = payload.get("device_id", "?")
        if r.status_code == 200:
            body = r.json()
            extra = ""
            if path.endswith("telemetry"):
                extra = f" accepted={body.get('accepted')} alerts={body.get('alerts')}"
            print(f"[bridge] {tag} {path}{extra}")
        else:
            print(f"[bridge] {tag} {path} -> HTTP {r.status_code}: {r.text[:100]}")
    except requests.RequestException as exc:
        print(f"[bridge] forward error: {exc}")


def on_connect(client, userdata, flags, reason_code, properties=None):
    print(f"[bridge] connected to MQTT {MQTT_HOST}:{MQTT_PORT} (rc={reason_code})")
    client.subscribe([(TOPIC_TELEMETRY, 0), (TOPIC_HEARTBEAT, 0)])
    print(f"[bridge] subscribed: {TOPIC_TELEMETRY}, {TOPIC_HEARTBEAT}")
    print(f"[bridge] forwarding to {API}")


def on_message(client, userdata, msg):
    try:
        payload = json.loads(msg.payload.decode())
    except (ValueError, UnicodeDecodeError):
        print(f"[bridge] bad payload on {msg.topic}")
        return
    if msg.topic.endswith("/telemetry"):
        _forward("/api/v1/telemetry", payload)
    elif msg.topic.endswith("/heartbeat"):
        _forward("/api/v1/heartbeat", payload)


def main() -> None:
    try:
        client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
    except (AttributeError, TypeError):  # older paho
        client = mqtt.Client()
    client.on_connect = on_connect
    client.on_message = on_message
    try:
        client.connect(MQTT_HOST, MQTT_PORT, keepalive=60)
    except OSError as exc:
        sys.exit(f"[bridge] cannot reach MQTT broker at {MQTT_HOST}:{MQTT_PORT} — {exc}\n"
                 f"Start one with: docker run -p 1883:1883 eclipse-mosquitto")
    client.loop_forever()


if __name__ == "__main__":
    main()
