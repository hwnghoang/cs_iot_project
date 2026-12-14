// Cabinet node: DHT20 -> features -> on-device neural network -> fan control.
// Talks MQTT to the local gateway, serves a local web page, updates over OTA.
#include <Arduino.h>
#include <ArduinoJson.h>
#include <HTTPClient.h>
#include <PubSubClient.h>
#include <SHA2Builder.h>
#include <Update.h>
#include <WebServer.h>
#include <WiFi.h>
#include <Wire.h>

#include "config.h"
#include "nn.h"
#include "page.h"

static const uint32_t SAMPLE_MS = 2000;
static const uint32_t OTA_CHECK_MS = 60000;
static const char* TOPIC_TELE = "cabinet/" NODE_NAME "/telemetry";
static const char* TOPIC_CMD = "cabinet/" NODE_NAME "/cmd";
static const char* TOPIC_ACK = "cabinet/" NODE_NAME "/ack";
static const char* TOPIC_STATUS = "cabinet/" NODE_NAME "/status";

WiFiClient net;
PubSubClient mqtt(net);
WebServer web(80);

float tBuf[WINDOW], hBuf[WINDOW];
int filled = 0;
float temperature = 0, humidity = 0;
bool sensorOk = false, fan = false, autoMode = true;
float tempHigh = 35.0f, humHigh = 80.0f;  // can be changed from CoreIOT
const char* aiLabel = "warming_up";
float aiConf = 0;
uint32_t inferUs = 0, seq = 0;

// ---------- DHT20 ----------
static uint8_t crc8(const uint8_t* d, int n) {
  uint8_t c = 0xFF;
  while (n--) {
    c ^= *d++;
    for (int i = 0; i < 8; i++) c = (c & 0x80) ? (c << 1) ^ 0x31 : c << 1;
  }
  return c;
}

static bool readDHT20(float& t, float& h) {
  Wire.beginTransmission(0x38);
  Wire.write(0xAC); Wire.write(0x33); Wire.write((uint8_t)0x00);
  if (Wire.endTransmission() != 0) return false;
  delay(85);  // conversion time from the datasheet
  if (Wire.requestFrom(0x38, 7) != 7) return false;
  uint8_t d[7];
  for (auto& b : d) b = Wire.read();
  if ((d[0] & 0x80) || crc8(d, 6) != d[6]) return false;
  uint32_t rh = ((uint32_t)d[1] << 12) | ((uint32_t)d[2] << 4) | (d[3] >> 4);
  uint32_t rt = (((uint32_t)d[3] & 0x0F) << 16) | ((uint32_t)d[4] << 8) | d[5];
  h = rh * 100.0f / 1048576.0f;
  t = rt * 200.0f / 1048576.0f - 50.0f;
  return true;
}

// ---------- control ----------
static void setFan(bool on) {
  fan = on;
  digitalWrite(PIN_FAN, on == (bool)FAN_ACTIVE_HIGH ? HIGH : LOW);
}

static void autoControl() {
  if (!autoMode || !sensorOk) return;
  bool aiAlarm = aiConf >= 0.8f && (!strcmp(aiLabel, "heating") || !strcmp(aiLabel, "humid"));
  if (aiAlarm || temperature >= tempHigh || humidity >= humHigh) setFan(true);
  else if (temperature < tempHigh - 1 && humidity < humHigh - 3) setFan(false);  // hysteresis
}

static void fillState(JsonDocument& d) {
  d["node"] = NODE_NAME;
  d["seq"] = seq;
  d["uptime_ms"] = millis();
  d["sensor_ok"] = sensorOk;
  if (sensorOk) { d["temperature"] = temperature; d["humidity"] = humidity; }
  d["ai_label"] = aiLabel;
  d["ai_conf"] = aiConf;
  d["infer_us"] = inferUs;
  d["fan"] = fan;
  d["mode"] = autoMode ? "auto" : "manual";
  d["temp_high"] = tempHigh;
  d["hum_high"] = humHigh;
  d["rssi"] = WiFi.RSSI();
  d["fw_version"] = FW_VERSION;
}

static void publishState() {
  JsonDocument d;
  fillState(d);
  char buf[512];
  size_t n = serializeJson(d, buf, sizeof buf);
  mqtt.publish(TOPIC_TELE, (const uint8_t*)buf, n, false);
  Serial.println(buf);
}

// {"id":1,"method":"setFan","params":true}
static void onCommand(char*, byte* payload, unsigned int len) {
  JsonDocument d;
  if (deserializeJson(d, payload, len)) return;
  const char* m = d["method"] | "";
  JsonVariant p = d["params"];
  bool ok = true;
  if (!strcmp(m, "setFan") && p.is<bool>()) { autoMode = false; setFan(p.as<bool>()); }
  else if (!strcmp(m, "setMode") && p.is<const char*>()) autoMode = !strcmp(p.as<const char*>(), "auto");
  else if (!strcmp(m, "setConfig") && p.is<JsonObject>()) {
    tempHigh = p["temp_high"] | tempHigh;
    humHigh = p["hum_high"] | humHigh;
  } else ok = false;
  autoControl();

  JsonDocument r;
  r["id"] = d["id"];
  r["ok"] = ok;
  r["fan"] = fan;
  r["mode"] = autoMode ? "auto" : "manual";
  char buf[160];
  size_t n = serializeJson(r, buf, sizeof buf);
  mqtt.publish(TOPIC_ACK, (const uint8_t*)buf, n, false);
  publishState();
}

static void connectMqtt() {
  static uint32_t last = 0;
  if (mqtt.connected() || WiFi.status() != WL_CONNECTED) return;
  if (last && millis() - last < 5000) return;
  last = millis();
  if (mqtt.connect(NODE_NAME, TOPIC_STATUS, 1, true, "offline")) {
    mqtt.publish(TOPIC_STATUS, "online", true);
    mqtt.subscribe(TOPIC_CMD, 1);
    Serial.println("[mqtt] connected");
  } else Serial.printf("[mqtt] failed, state %d\n", mqtt.state());
}

// ---------- OTA from CoreIOT over HTTP ----------
static String apiUrl(const String& path) {
  return String(COREIOT_URL "/api/v1/" COREIOT_TOKEN) + path;
}

static void otaReport(const char* state, const char* err = nullptr) {
  Serial.printf("[ota] %s %s\n", state, err ? err : "");
  JsonDocument d;
  d["current_fw_title"] = FW_TITLE;
  d["current_fw_version"] = FW_VERSION;
  d["fw_state"] = state;
  if (err) d["fw_error"] = err;
  String body;
  serializeJson(d, body);
  HTTPClient http;
  http.begin(apiUrl("/telemetry"));
  http.addHeader("Content-Type", "application/json");
  http.POST(body);
  http.end();
}

static bool otaInstall(const char* title, const char* version, int size, const char* sha) {
  HTTPClient http;
  http.setTimeout(15000);
  http.begin(apiUrl(String("/firmware?title=") + title + "&version=" + version));
  if (http.GET() != 200) { http.end(); otaReport("FAILED", "download failed"); return false; }
  if (!Update.begin(size)) { http.end(); otaReport("FAILED", "not enough space"); return false; }

  SHA256Builder hash;
  hash.begin();
  WiFiClient* s = http.getStreamPtr();
  static uint8_t buf[2048];
  int got = 0;
  uint32_t lastData = millis();
  while (got < size && millis() - lastData < 15000) {
    int want = min((int)sizeof buf, size - got);
    int avail = s->available();
    if (avail <= 0) { delay(2); continue; }
    int n = s->read(buf, min(want, avail));
    if (n <= 0) continue;
    if (Update.write(buf, n) != (size_t)n) break;
    hash.add(buf, n);
    got += n;
    lastData = millis();
  }
  http.end();
  hash.calculate();

  if (got != size || !hash.toString().equalsIgnoreCase(sha)) {
    Update.abort();
    otaReport("FAILED", got != size ? "incomplete download" : "checksum mismatch");
    return false;
  }
  otaReport("DOWNLOADED");
  otaReport("VERIFIED");
  otaReport("UPDATING");
  if (!Update.end(true)) { otaReport("FAILED", Update.errorString()); return false; }
  return true;
}

static void checkOta() {
  static uint32_t last = 0;
  static bool announced = false;
  static String failedVersion;  // do not retry a broken package forever
  if (WiFi.status() != WL_CONNECTED || (last && millis() - last < OTA_CHECK_MS)) return;
  last = millis();

  HTTPClient http;
  http.setTimeout(5000);
  http.begin(apiUrl("/attributes?sharedKeys=fw_title,fw_version,fw_size,fw_checksum,fw_checksum_algorithm"));
  int code = http.GET();
  String body = code == 200 ? http.getString() : "";
  http.end();
  if (code != 200) { Serial.printf("[ota] check failed, HTTP %d\n", code); return; }

  JsonDocument d;
  if (deserializeJson(d, body)) return;
  const char* title = d["shared"]["fw_title"] | "";
  const char* version = d["shared"]["fw_version"] | "";
  const char* sha = d["shared"]["fw_checksum"] | "";
  const char* alg = d["shared"]["fw_checksum_algorithm"] | "";
  int size = d["shared"]["fw_size"] | 0;
  if (!strcmp(version, FW_VERSION) || !*version || strcmp(title, FW_TITLE)) {
    if (!announced) { otaReport("UPDATED"); announced = true; }
    return;
  }
  if (failedVersion == version) return;
  if (strcmp(alg, "SHA256") || size <= 0) { otaReport("FAILED", "need SHA256 and size"); failedVersion = version; return; }
  otaReport("DOWNLOADING");
  if (otaInstall(title, version, size, sha)) { delay(300); ESP.restart(); }
  failedVersion = version;
}

// ---------- main ----------
static void sample() {
  float t, h;
  seq++;
  sensorOk = readDHT20(t, h);
  if (!sensorOk) { filled = 0; aiLabel = "sensor_error"; aiConf = 0; return; }
  temperature = t; humidity = h;
  if (filled == WINDOW) {
    memmove(tBuf, tBuf + 1, sizeof(float) * (WINDOW - 1));
    memmove(hBuf, hBuf + 1, sizeof(float) * (WINDOW - 1));
    filled--;
  }
  tBuf[filled] = t; hBuf[filled] = h; filled++;
  if (filled < WINDOW) { aiLabel = "warming_up"; aiConf = 0; return; }
#if MODEL_TRAINED
  float f[N_FEATURES];
  uint32_t t0 = micros();
  extractFeatures(tBuf, hBuf, f);
  int k = classify(f, &aiConf);
  inferUs = micros() - t0;
  aiLabel = LABELS[k];
#else
  aiLabel = "untrained";
#endif
}

void setup() {
  Serial.begin(115200);
  pinMode(PIN_FAN, OUTPUT);
  setFan(false);
  Wire.begin(PIN_SDA, PIN_SCL);
  WiFi.mode(WIFI_STA);
  WiFi.setAutoReconnect(true);
  WiFi.begin(WIFI_SSID, WIFI_PASS);
  mqtt.setServer(GATEWAY_HOST, GATEWAY_PORT);
  mqtt.setBufferSize(768);
  mqtt.setCallback(onCommand);

  web.on("/", [] { web.send_P(200, "text/html", PAGE); });
  web.on("/api/state", [] {
    JsonDocument d;
    fillState(d);
    String s;
    serializeJson(d, s);
    web.send(200, "application/json", s);
  });
  web.on("/api/control", HTTP_POST, [] {
    if (web.hasArg("fan")) { autoMode = false; setFan(web.arg("fan") == "1"); }
    if (web.hasArg("mode")) autoMode = web.arg("mode") == "auto";
    autoControl();
    web.send(204);
  });
  web.begin();
  Serial.println("[boot] " FW_TITLE " " FW_VERSION);
}

void loop() {
  static uint32_t last = 0;
  static bool shown = false;
  if (WiFi.status() == WL_CONNECTED && !shown) {
    Serial.printf("[wifi] http://%s\n", WiFi.localIP().toString().c_str());
    shown = true;
  }
  connectMqtt();
  mqtt.loop();
  web.handleClient();
  if (millis() - last >= SAMPLE_MS) {
    last = millis();
    sample();
    autoControl();
    publishState();
  }
  checkOta();
}
