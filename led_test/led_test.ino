/*
  ESP32 GPIO17 LED / N-MOSFET test.

  Wiring:
    ESP32 GPIO5  -> MOSFET module input
    ESP32 GND    -> MOSFET module GND

  This module is active-low:
    HIGH = LED ON
    LOW  = LED OFF

  USB serial commands at 115200 baud:
    ON      turn LED on
    OFF     turn LED off
    TOGGLE  invert the current state
    BLINK   blink five times, then turn LED off
  Any other non-empty line is reported as an unknown command.
*/

#include <Arduino.h>

constexpr int LED_PIN = 5;
constexpr unsigned long SERIAL_BAUD = 115200;
constexpr unsigned long BLINK_INTERVAL_MS = 500;
constexpr int BLINK_COUNT = 5;

bool ledOn = false;

void setLed(bool enabled) {
  ledOn = enabled;
  // This MOSFET module is active-high.
  digitalWrite(LED_PIN, enabled ? HIGH : LOW);
  Serial.print("LED ");
  Serial.println(enabled ? "ON" : "OFF");
}

void blinkLed() {
  for (int index = 0; index < BLINK_COUNT; ++index) {
    setLed(true);
    delay(BLINK_INTERVAL_MS);
    setLed(false);
    delay(BLINK_INTERVAL_MS);
  }
}

void handleCommand(String command) {
  command.trim();
  command.toUpperCase();
  if (command == "ON") {
    setLed(true);
  } else if (command == "OFF") {
    setLed(false);
  } else if (command == "TOGGLE") {
    setLed(!ledOn);
  } else if (command == "BLINK") {
    blinkLed();
  } else if (command.length() > 0) {
    Serial.print("Unknown command: ");
    Serial.println(command);
  }
}

void setup() {
  Serial.begin(SERIAL_BAUD);
  pinMode(LED_PIN, OUTPUT);
  setLed(false);
  Serial.println("LED test ready; GPIO5 active-high");
  Serial.println("Commands: ON, OFF, TOGGLE, BLINK");
}

void loop() {
  if (Serial.available() > 0) {
    handleCommand(Serial.readStringUntil('\n'));
  }
}
