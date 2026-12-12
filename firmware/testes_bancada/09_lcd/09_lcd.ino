#include <LiquidCrystal.h>

// RS, E, D4, D5, D6, D7
LiquidCrystal lcd(21, 22, 25, 26, 27, 32);

void setup() {
  lcd.begin(16, 2);
  lcd.setCursor(0, 0);
  lcd.print("STARK LAB");
  lcd.setCursor(0, 1);
  lcd.print("JARVIS ONLINE");
}

void loop() {}
