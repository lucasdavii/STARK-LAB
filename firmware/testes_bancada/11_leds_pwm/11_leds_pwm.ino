#include <Arduino.h>
#include <esp_arduino_version.h>

const uint8_t PINOS[] = {2, 23, 13};
const uint8_t CANAIS[] = {0, 2, 4};

void anexar(uint8_t pin, uint8_t canal) {
#if ESP_ARDUINO_VERSION_MAJOR >= 3
  ledcAttachChannel(pin, 1000, 8, canal);
#else
  ledcSetup(canal, 1000, 8);
  ledcAttachPin(pin, canal);
#endif
}

void escrever(uint8_t pin, uint8_t canal, uint8_t valor) {
#if ESP_ARDUINO_VERSION_MAJOR >= 3
  ledcWrite(pin, valor);
#else
  ledcWrite(canal, valor);
#endif
}

void setup() {
  for (int i = 0; i < 3; ++i) {
    pinMode(PINOS[i], OUTPUT);
    digitalWrite(PINOS[i], LOW);
    anexar(PINOS[i], CANAIS[i]);
    escrever(PINOS[i], CANAIS[i], 0);
  }
}

void loop() {
  for (int valor = 0; valor <= 255; valor += 5) {
    for (int i = 0; i < 3; ++i) escrever(PINOS[i], CANAIS[i], valor);
    delay(25);
  }
  for (int valor = 255; valor >= 0; valor -= 5) {
    for (int i = 0; i < 3; ++i) escrever(PINOS[i], CANAIS[i], valor);
    delay(25);
  }
}
