// Teste isolado: LED azul do reator ARC com resistor de 330 ohms.
const uint8_t PINO_ARC = 23;

void setup() {
  pinMode(PINO_ARC, OUTPUT);
  digitalWrite(PINO_ARC, LOW);
}

void loop() {
  digitalWrite(PINO_ARC, HIGH);
  delay(2000);
  digitalWrite(PINO_ARC, LOW);
  delay(2000);
}
