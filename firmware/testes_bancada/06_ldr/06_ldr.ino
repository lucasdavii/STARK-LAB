// Ligacao: 3V3 -> resistor 10 k -> no GPIO34 -> LDR -> GND.
const uint8_t PINO_LDR = 34;

void setup() {
  Serial.begin(115200);
  analogReadResolution(12);
  pinMode(PINO_LDR, INPUT);
}

void loop() {
  long soma = 0;
  for (int i = 0; i < 16; ++i) soma += analogRead(PINO_LDR);
  int leitura = soma / 16;
  Serial.printf("LDR: %d / 4095 (deve aumentar no escuro)\n", leitura);
  delay(500);
}
