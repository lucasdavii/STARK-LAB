// Teste isolado: dois LEDs vermelhos, cada um com resistor de 330 ohms.
// Ambos compartilham GPIO2 / IO2. Nao use o pino D2 da memoria flash.
const uint8_t PINO_OLHOS = 2;

void setup() {
  pinMode(PINO_OLHOS, OUTPUT);
  digitalWrite(PINO_OLHOS, LOW);
}

void loop() {
  digitalWrite(PINO_OLHOS, HIGH);
  delay(2000);
  digitalWrite(PINO_OLHOS, LOW);
  delay(2000);
}
