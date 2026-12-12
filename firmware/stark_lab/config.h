#pragma once

constexpr int EYES = 2, TRIG = 18, ECHO = 19, DHT_PIN = 15;
constexpr int PWM_HZ = 5000, PWM_BITS = 8;
constexpr unsigned BAUD = 115200, MAX_LINE = 2048;
constexpr unsigned DHT_INTERVAL_MS = 2500, PING_INTERVAL_MS = 100;
constexpr unsigned WATCHDOG_MS = 4000;
// Ative apenas os sensores presentes e verificados na montagem.
constexpr bool ENABLE_DHT = false, ENABLE_DISTANCE = false;
