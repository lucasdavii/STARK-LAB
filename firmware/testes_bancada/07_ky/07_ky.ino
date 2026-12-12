// Teste do pino AO de um modulo KY confirmado como compativel com 3,3 V.
const uint8_t PINO_KY = 35;

void setup() {
  Serial.begin(115200);
  analogReadResolution(12);
  pinMode(PINO_KY, INPUT);
}

void loop() {
  int minimo = 4095, maximo = 0;
  for (int i = 0; i < 128; ++i) {
    int valor = analogRead(PINO_KY);
    if (valor < minimo) minimo = valor;
    if (valor > maximo) maximo = valor;
    delayMicroseconds(180);
  }
  Serial.printf("KY min=%d max=%d amplitude=%d (valor relativo, nao dB)\n",
                minimo, maximo, maximo - minimo);
  delay(250);
}
