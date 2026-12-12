// Teste isolado: dois LEDs brancos, cada um com resistor de 330 ohms.
const uint8_t PINO_LUZ = 13;

void setup() {
  pinMode(PINO_LUZ, OUTPUT);
  digitalWrite(PINO_LUZ, LOW);
}

void loop() {
  digitalWrite(PINO_LUZ, HIGH);
  delay(2000);
  digitalWrite(PINO_LUZ, LOW);
  delay(2000);
}
