#include <Arduino.h>
#include <esp_arduino_version.h>
#include <DHT.h>
#include <cJSON.h>
#include "config.h"

DHT dht(DHT_PIN, DHT22);
char line[MAX_LINE + 1], tx[MAX_LINE + 2];
struct Cached { char id[65]; char data[256]; };
Cached cache[8]{};
unsigned nextCache = 0, lineLen = 0, txLen = 0, txPos = 0;
bool discard = false, negotiated = false, pwmReady = false;
unsigned long lastHost = 0, nextDht = 0, lastPing = 0, triggerAt = 0;
uint8_t brightness = 0;
float temperature = NAN, humidity = NAN, distanceCm = NAN;
bool triggerHigh = false;
portMUX_TYPE echoMux = portMUX_INITIALIZER_UNLOCKED;
volatile uint32_t echoBegin = 0, echoDuration = 0;

void IRAM_ATTR edge() {
  const uint32_t now = micros();
  const bool high = digitalRead(ECHO);
  portENTER_CRITICAL_ISR(&echoMux);
  if (high) echoBegin = now;
  else if (echoBegin) { echoDuration = now - echoBegin; echoBegin = 0; }
  portEXIT_CRITICAL_ISR(&echoMux);
}

bool pwm(uint8_t value) {
  if (!pwmReady) return false;
#if ESP_ARDUINO_VERSION_MAJOR >= 3
  if (!ledcWrite(EYES, value)) return false;
#else
  ledcWrite(0, value);
#endif
  brightness = value;
  return true;
}

void queueResponse(cJSON* answer, const char* remember = nullptr) {
  if (!cJSON_PrintPreallocated(answer, tx, MAX_LINE, 0)) return;
  txLen = strlen(tx);
  if (remember && txLen < sizeof(cache[0].data)) {
    Cached& entry = cache[nextCache++ % 8];
    snprintf(entry.id, sizeof(entry.id), "%s", remember);
    memcpy(entry.data, tx, txLen + 1);
  }
  tx[txLen++] = '\n';
  txPos = 0;
}

void addCaps(cJSON* devices, const char* id, bool writable = false) {
  cJSON* array = cJSON_AddArrayToObject(devices, id);
  cJSON_AddItemToArray(array, cJSON_CreateString("read"));
  if (writable) cJSON_AddItemToArray(array, cJSON_CreateString("set_brightness"));
}

const char* field(cJSON* obj, const char* name) {
  return cJSON_GetStringValue(cJSON_GetObjectItemCaseSensitive(obj, name));
}

void process() {
  cJSON* request = cJSON_ParseWithOpts(line, nullptr, 1);
  if (!cJSON_IsObject(request)) { cJSON_Delete(request); return; }
  const char* id = field(request, "id");
  const char* kind = field(request, "type");
  cJSON* version = cJSON_GetObjectItemCaseSensitive(request, "version");
  if (!id || !kind || !*id || strlen(id) > 64) { cJSON_Delete(request); return; }

  cJSON* answer = cJSON_CreateObject();
  cJSON_AddNumberToObject(answer, "version", 1);
  cJSON_AddStringToObject(answer, "id", id);
  cJSON* payload = cJSON_GetObjectItemCaseSensitive(request, "payload");
  bool remember = false;

  if (!cJSON_IsNumber(version) || version->valuedouble != 1) {
    cJSON_AddStringToObject(answer, "type", "error");
    cJSON_AddStringToObject(answer, "code", "unsupported_version");
  } else if (!strcmp(kind, "handshake")) {
    cJSON* requested = cJSON_GetObjectItemCaseSensitive(payload, "versions");
    cJSON* item = nullptr;
    bool supported = false;
    if (cJSON_IsArray(requested)) {
      cJSON_ArrayForEach(item, requested) {
        if (cJSON_IsNumber(item) && item->valuedouble == 1) supported = true;
      }
    }
    negotiated = supported;
    if (!supported) pwm(0);
    lastHost = millis();
    cJSON_AddStringToObject(answer, "type", "handshake");
    cJSON* data = cJSON_AddObjectToObject(answer, "payload");
    cJSON_AddNumberToObject(data, "selected", supported ? 1 : 0);
    cJSON* devices = cJSON_AddObjectToObject(data, "devices");
    addCaps(devices, "esp32");
    if (pwmReady) addCaps(devices, "helmet_eyes", true);
    if (ENABLE_DHT) addCaps(devices, "dht22");
    if (ENABLE_DISTANCE) addCaps(devices, "hc_sr04");
  } else if (negotiated && !strcmp(kind, "heartbeat")) {
    lastHost = millis();
    cJSON_AddStringToObject(answer, "type", "heartbeat");
  } else if (negotiated && !strcmp(kind, "request")) {
    lastHost = millis();
    for (const Cached& entry : cache) {
      if (!strcmp(entry.id, id)) {
        txLen = snprintf(tx, sizeof(tx), "%s\n", entry.data);
        txPos = 0;
        cJSON_Delete(answer);
        cJSON_Delete(request);
        return;
      }
    }
    const char* dev = field(request, "device");
    const char* action = field(request, "action");
    cJSON_AddStringToObject(answer, "type", "response");
    cJSON* data = cJSON_AddObjectToObject(answer, "payload");
    bool ok = false;
    if (dev && action && !strcmp(action, "read") &&
        (!payload || (cJSON_IsObject(payload) && !payload->child))) {
      if (!strcmp(dev, "helmet_eyes") && pwmReady) {
        cJSON_AddNumberToObject(data, "brightness", brightness); ok = true;
      } else if (!strcmp(dev, "esp32")) {
        cJSON_AddBoolToObject(data, "conectado", true); ok = true;
      } else if (!strcmp(dev, "dht22") && ENABLE_DHT && isfinite(temperature) && isfinite(humidity)) {
        cJSON_AddNumberToObject(data, "temperatura", temperature);
        cJSON_AddNumberToObject(data, "umidade", humidity); ok = true;
      } else if (!strcmp(dev, "hc_sr04") && ENABLE_DISTANCE && isfinite(distanceCm)) {
        cJSON_AddNumberToObject(data, "distancia", distanceCm);
        cJSON_AddBoolToObject(data, "presenca", distanceCm <= 75); ok = true;
      }
    } else if (dev && action && !strcmp(dev, "helmet_eyes") && !strcmp(action, "set_brightness")) {
      remember = true;
      cJSON* value = cJSON_GetObjectItemCaseSensitive(payload, "brightness");
      if (cJSON_IsObject(payload) && value && !payload->child->next &&
          cJSON_IsNumber(value) && value->valuedouble == value->valueint &&
          value->valueint >= 0 && value->valueint <= 255) {
        ok = pwm(value->valueint);
        if (ok) cJSON_AddNumberToObject(data, "brightness", brightness);
      }
    }
    cJSON_AddBoolToObject(answer, "success", ok);
    if (!ok) cJSON_AddStringToObject(answer, "code", "unavailable_or_invalid");
  } else {
    cJSON_AddStringToObject(answer, "type", "error");
    cJSON_AddStringToObject(answer, "code", "handshake_required_or_unknown_type");
  }
  queueResponse(answer, remember ? id : nullptr);
  cJSON_Delete(answer);
  cJSON_Delete(request);
}

void sensors() {
  const unsigned long now = millis();
  if (ENABLE_DISTANCE) {
    if (triggerHigh && micros() - triggerAt >= 10) {
      digitalWrite(TRIG, LOW);
      triggerHigh = false;
    }
    if (now - lastPing >= PING_INTERVAL_MS) {
      lastPing = now;
      portENTER_CRITICAL(&echoMux);
      uint32_t duration = echoDuration;
      echoDuration = echoBegin = 0;
      portEXIT_CRITICAL(&echoMux);
      distanceCm = duration >= 100 && duration <= 23300 ? duration * 0.01715f : NAN;
      digitalWrite(TRIG, HIGH);
      triggerAt = micros();
      triggerHigh = true;
    }
  }
  if (ENABLE_DHT && !triggerHigh && now - nextDht >= DHT_INTERVAL_MS) {
    nextDht = now;
    humidity = dht.readHumidity();
    temperature = dht.readTemperature();
  }
}

void setup() {
  pinMode(EYES, OUTPUT);
  digitalWrite(EYES, LOW);
  Serial.begin(BAUD);
#if ESP_ARDUINO_VERSION_MAJOR >= 3
  pwmReady = ledcAttach(EYES, PWM_HZ, PWM_BITS);
#else
  pwmReady = ledcSetup(0, PWM_HZ, PWM_BITS) > 0;
  if (pwmReady) ledcAttachPin(EYES, 0);
#endif
  pwm(0);
  if (ENABLE_DHT) dht.begin();
  if (ENABLE_DISTANCE) {
    pinMode(TRIG, OUTPUT);
    digitalWrite(TRIG, LOW);
    pinMode(ECHO, INPUT);
    attachInterrupt(digitalPinToInterrupt(ECHO), edge, CHANGE);
  }
}

void loop() {
  sensors();
  if (negotiated && millis() - lastHost > WATCHDOG_MS) {
    negotiated = false;
    pwm(0);
  }
  if (txPos < txLen) {
    const int space = Serial.availableForWrite();
    if (space > 0) txPos += Serial.write(reinterpret_cast<uint8_t*>(tx + txPos),
                                       min(static_cast<unsigned>(space), txLen - txPos));
    return;
  }
  for (int i = 0; i < 64 && Serial.available(); ++i) {
    const int b = Serial.read();
    if (b == '\n') {
      if (!discard && lineLen) { line[lineLen] = 0; process(); }
      lineLen = 0;
      discard = false;
      if (txPos < txLen) break;
    } else if (!discard) {
      if (lineLen < MAX_LINE) line[lineLen++] = b;
      else discard = true;
    }
  }
}
