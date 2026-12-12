// Comece com BUZZER_ATIVO = true somente se o componente for ativo e de baixa corrente.
// Para piezo passivo, altere para false; o teste usa tone().
const uint8_t PINO_BUZZER = 33;
const bool BUZZER_ATIVO = true;

void setup() {
  pinMode(PINO_BUZZER, OUTPUT);
  digitalWrite(PINO_BUZZER, LOW);
}

void loop() {
  if (BUZZER_ATIVO) {
    digitalWrite(PINO_BUZZER, HIGH);
    delay(250);
    digitalWrite(PINO_BUZZER, LOW);
  } else {
    tone(PINO_BUZZER, 1200, 250);
    delay(250);
    noTone(PINO_BUZZER);
  }
  delay(1750);
}
