// HC-SR04: ECHO deve passar pelo divisor 2,2 k / 3,3 k antes do GPIO19.
const uint8_t TRIG = 18;
const uint8_t ECHO = 19;

void setup() {
  Serial.begin(115200);
  pinMode(TRIG, OUTPUT);
  pinMode(ECHO, INPUT);
  digitalWrite(TRIG, LOW);
}

void loop() {
  digitalWrite(TRIG, LOW);
  delayMicroseconds(2);
  digitalWrite(TRIG, HIGH);
  delayMicroseconds(10);
  digitalWrite(TRIG, LOW);

  unsigned long tempo = pulseIn(ECHO, HIGH, 25000);
  if (!tempo) Serial.println("Sem eco");
  else {
    float cm = tempo * 0.0343f / 2.0f;
    Serial.printf("Distancia: %.1f cm\n", cm);
  }
  delay(500);
}
