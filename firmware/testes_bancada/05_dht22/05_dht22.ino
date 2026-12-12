#include <DHT.h>

const uint8_t PINO_DHT = 15;
DHT dht(PINO_DHT, DHT22);

void setup() {
  Serial.begin(115200);
  dht.begin();
  Serial.println("DHT22 Adafruit iniciado; aguarde 2,5 s.");
}

void loop() {
  delay(2500);
  float umidade = dht.readHumidity();
  float temperatura = dht.readTemperature();
  if (isnan(umidade) || isnan(temperatura)) {
    Serial.println("Falha DHT: confira VCC, GND, DATA e pull-up.");
    return;
  }
  Serial.printf("Temperatura: %.1f C | Umidade: %.1f %%\n", temperatura, umidade);
}
