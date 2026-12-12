// Teste conjunto sem PWM e sem bibliotecas.
const int OLHOS = 2;
const int ARC = 23;
const int LUZ = 13;

void setup() {
  pinMode(OLHOS, OUTPUT);
  pinMode(ARC, OUTPUT);
  pinMode(LUZ, OUTPUT);
  digitalWrite(OLHOS, LOW);
  digitalWrite(ARC, LOW);
  digitalWrite(LUZ, LOW);
}

void loop() {
  digitalWrite(OLHOS, HIGH); delay(1500); digitalWrite(OLHOS, LOW);
  digitalWrite(ARC, HIGH); delay(1500); digitalWrite(ARC, LOW);
  digitalWrite(LUZ, HIGH); delay(1500); digitalWrite(LUZ, LOW);
  digitalWrite(OLHOS, HIGH);
  digitalWrite(ARC, HIGH);
  digitalWrite(LUZ, HIGH);
  delay(1500);
  digitalWrite(OLHOS, LOW);
  digitalWrite(ARC, LOW);
  digitalWrite(LUZ, LOW);
  delay(1000);
}
