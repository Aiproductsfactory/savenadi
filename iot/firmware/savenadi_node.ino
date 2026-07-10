/* SaveNadi water-quality node — Arduino/ESP32 reference firmware
 * ---------------------------------------------------------------------------
 * Publishes batched multi-parameter telemetry + heartbeats to the SaveNadi
 * platform over MQTT (PubSubClient) with WiFi. Mirrors the MicroPython node.
 *
 * Libraries (Library Manager): PubSubClient, ArduinoJson, WiFi (ESP32 core).
 * Topics:  savenadi/<DEVICE_ID>/telemetry   savenadi/<DEVICE_ID>/heartbeat
 * ---------------------------------------------------------------------------
 */
#include <WiFi.h>
#include <PubSubClient.h>
#include <ArduinoJson.h>

// ----------------------------- CONFIG (edit) ------------------------------
const char* WIFI_SSID  = "MIDC-Field-AP";
const char* WIFI_PASS  = "change-me";

const char* DEVICE_ID  = "SND-ULH-DOM-OUT";          // matches platform registry
const char* DEVICE_KEY = "sk_xxxxxxxxxxxxxxxxxxxxx";  // provisioning key

const char* MQTT_BROKER = "10.0.0.10";
const uint16_t MQTT_PORT = 1883;

const uint32_t SAMPLE_PERIOD_MS = 30000;   // every 30 s (proposal spec)
const uint8_t  BATCH = 4;                   // readings per uplink
const uint8_t  HEARTBEAT_EVERY = 10;        // batches between heartbeats

// ADC pins per parameter front-end (example mapping).
const int PIN_PH = 34, PIN_DO = 35, PIN_COD = 32, PIN_TURB = 33,
          PIN_COND = 36, PIN_TEMP = 39;
// --------------------------------------------------------------------------

WiFiClient net;
PubSubClient mqtt(net);
char topicTele[64], topicBeat[64];
uint32_t batchCount = 0;

float readParam(int pin, float slope, float offset) {
  float volts = analogReadMilliVolts(pin) / 1000.0f;  // ESP32 calibrated mV
  return volts / 3.3f * slope + offset;
}

void connectWiFi() {
  WiFi.mode(WIFI_STA);
  WiFi.begin(WIFI_SSID, WIFI_PASS);
  while (WiFi.status() != WL_CONNECTED) { delay(400); }
}

void connectMQTT() {
  mqtt.setServer(MQTT_BROKER, MQTT_PORT);
  mqtt.setBufferSize(2048);
  while (!mqtt.connected()) {
    if (!mqtt.connect(DEVICE_ID)) { delay(1000); }
  }
}

void addReading(JsonArray& arr) {
  JsonObject r = arr.createNestedObject();
  r["sensor_code"] = String(DEVICE_ID).substring(4) + "-P1";
  JsonObject v = r.createNestedObject("values");
  v["ph"]           = readParam(PIN_PH,   3.5, 0.0);
  v["do"]           = readParam(PIN_DO,   4.0, 0.0);
  v["cod"]          = readParam(PIN_COD,  250.0, 0.0);
  v["turbidity"]    = readParam(PIN_TURB, 40.0, 0.0);
  v["conductivity"] = readParam(PIN_COND, 1500.0, 0.0);
  v["temperature"]  = readParam(PIN_TEMP, 30.0, 0.0);
  // Heavy-metal ISE channels (chromium/arsenic/mercury/lead) added here.
}

void publishTelemetry() {
  StaticJsonDocument<2048> doc;
  doc["device_id"] = DEVICE_ID;
  doc["fw"] = "1.0.0";
  doc["rssi"] = WiFi.RSSI();
  doc["battery"] = 87.0;       // replace with battery divider read
  doc["auth"] = DEVICE_KEY;    // broker strips/validates in production
  JsonArray arr = doc.createNestedArray("readings");
  for (uint8_t i = 0; i < BATCH; i++) {
    addReading(arr);
    delay(SAMPLE_PERIOD_MS);
  }
  char buf[2048];
  size_t n = serializeJson(doc, buf);
  mqtt.publish(topicTele, (const uint8_t*)buf, n, false);
}

void publishHeartbeat() {
  StaticJsonDocument<256> doc;
  doc["device_id"] = DEVICE_ID;
  doc["fw"] = "1.0.0";
  doc["rssi"] = WiFi.RSSI();
  doc["battery"] = 87.0;
  doc["auth"] = DEVICE_KEY;
  char buf[256];
  size_t n = serializeJson(doc, buf);
  mqtt.publish(topicBeat, (const uint8_t*)buf, n, false);
}

void setup() {
  analogReadResolution(12);
  snprintf(topicTele, sizeof(topicTele), "savenadi/%s/telemetry", DEVICE_ID);
  snprintf(topicBeat, sizeof(topicBeat), "savenadi/%s/heartbeat", DEVICE_ID);
  connectWiFi();
  connectMQTT();
}

void loop() {
  if (!mqtt.connected()) connectMQTT();
  mqtt.loop();
  publishTelemetry();
  if (++batchCount % HEARTBEAT_EVERY == 0) publishHeartbeat();
}
