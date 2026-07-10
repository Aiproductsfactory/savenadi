# SaveNadi ESP32 water-quality node — MicroPython reference firmware
# ---------------------------------------------------------------------------
# Target: ESP32 (sub-$80 node, as cited in the proposal). Reads a multi-parameter
# sensor stack, then publishes batched telemetry + heartbeats to the SaveNadi
# platform over MQTT (preferred, low power) with an HTTPS fallback. Designed for
# duty-cycled operation on solar + LiPo with deep sleep between samples.
#
# Flash with: mpremote / ampy / Thonny. Requires umqtt.simple, urequests.
# Wire the analog front-ends to the ADC pins in PINS below and calibrate SLOPES.
#
# Topics:  savenadi/<DEVICE_ID>/telemetry   savenadi/<DEVICE_ID>/heartbeat
# ---------------------------------------------------------------------------

import json
import time

import machine
import network

try:
    from umqtt.simple import MQTTClient
    HAVE_MQTT = True
except ImportError:
    HAVE_MQTT = False
import urequests

# ----------------------------- CONFIG (edit) -------------------------------
WIFI_SSID = "MIDC-Field-AP"
WIFI_PASS = "change-me"

DEVICE_ID = "SND-ULH-DOM-OUT"            # must match platform registry
DEVICE_KEY = "sk_xxxxxxxxxxxxxxxxxxxxx"  # provisioning key (shown once)

MQTT_BROKER = "10.0.0.10"                # Mosquitto / Azure IoT Hub edge
MQTT_PORT = 1883
API_BASE = "https://savenadi.maharashtra.gov.in"  # HTTPS fallback

SAMPLE_PERIOD_S = 30                     # proposal: every 30 seconds
BATCH = 4                                # readings per uplink (saves power)
HEARTBEAT_EVERY = 10                     # batches between heartbeats

# ADC pins for each parameter front-end (example mapping).
PINS = {"ph": 34, "do": 35, "cod": 32, "turbidity": 33, "conductivity": 36,
        "temperature": 39}
# Linear calibration: value = adc_volts * slope + offset (calibrate per probe).
CAL = {"ph": (3.5, 0.0), "do": (4.0, 0.0), "cod": (250.0, 0.0),
       "turbidity": (40.0, 0.0), "conductivity": (1500.0, 0.0),
       "temperature": (30.0, 0.0)}
# ---------------------------------------------------------------------------

adcs = {k: machine.ADC(machine.Pin(p)) for k, p in PINS.items()}
for a in adcs.values():
    a.atten(machine.ADC.ATTN_11DB)       # full 0-3.3V range


def connect_wifi(timeout=20):
    wlan = network.WLAN(network.STA_IF)
    wlan.active(True)
    if not wlan.isconnected():
        wlan.connect(WIFI_SSID, WIFI_PASS)
        t0 = time.time()
        while not wlan.isconnected():
            if time.time() - t0 > timeout:
                raise OSError("WiFi timeout")
            time.sleep(0.5)
    return wlan


def read_sensors():
    vals = {}
    for key, adc in adcs.items():
        volts = adc.read_uv() / 1_000_000  # microvolts -> volts
        slope, offset = CAL[key]
        vals[key] = round(volts / 3.3 * slope + offset, 4)
    # Heavy-metal ISE channels would be added here (chromium/arsenic/mercury/lead).
    return vals


def battery_pct():
    # Example: voltage divider on ADC1 -> percentage. Stubbed here.
    return 87.0


def rssi(wlan):
    try:
        return wlan.status("rssi")
    except Exception:
        return -70


def publish_mqtt(client, topic, payload):
    client.publish(topic, json.dumps(payload))


def publish_http(path, payload):
    r = urequests.post(API_BASE + path, json=payload,
                       headers={"X-Device-Key": DEVICE_KEY,
                                "Content-Type": "application/json"})
    r.close()


def main():
    wlan = connect_wifi()
    client = None
    if HAVE_MQTT:
        try:
            client = MQTTClient(DEVICE_ID, MQTT_BROKER, port=MQTT_PORT, keepalive=60)
            client.connect()
        except Exception:
            client = None

    batch_count = 0
    while True:
        readings = []
        for _ in range(BATCH):
            readings.append({"sensor_code": DEVICE_ID.replace("SND-", "") + "-P1",
                             "values": read_sensors()})
            time.sleep(SAMPLE_PERIOD_S)

        payload = {"device_id": DEVICE_ID, "fw": "1.0.0",
                   "rssi": rssi(wlan), "battery": battery_pct(),
                   "readings": readings, "auth": DEVICE_KEY}
        try:
            if client:
                publish_mqtt(client, "savenadi/%s/telemetry" % DEVICE_ID, payload)
            else:
                payload.pop("auth", None)
                publish_http("/api/v1/telemetry", payload)
        except Exception as exc:
            print("uplink failed, will retry:", exc)
            # On persistent failure, write to flash for store-and-forward.

        batch_count += 1
        if batch_count % HEARTBEAT_EVERY == 0:
            hb = {"device_id": DEVICE_ID, "fw": "1.0.0",
                  "rssi": rssi(wlan), "battery": battery_pct(), "auth": DEVICE_KEY}
            try:
                if client:
                    publish_mqtt(client, "savenadi/%s/heartbeat" % DEVICE_ID, hb)
                else:
                    hb.pop("auth", None)
                    publish_http("/api/v1/heartbeat", hb)
            except Exception:
                pass

        # For battery operation, deep-sleep instead of the inner sleep loop:
        # machine.deepsleep(SAMPLE_PERIOD_S * BATCH * 1000)


if __name__ == "__main__":
    main()
