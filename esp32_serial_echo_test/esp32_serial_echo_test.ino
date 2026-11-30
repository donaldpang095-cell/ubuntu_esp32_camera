/*
  UART0 receive diagnostic for classic ESP32 (RX0=GPIO3, TX0=GPIO1).
  Disconnect all external wiring with power OFF; test using USB only.
  No motor, servo, LED or sensor outputs are initialized by this sketch.
  Stop the camera worker and open Serial Monitor at 115200, Newline.
  Send PING: expect [RX] PING followed by PONG.
  A periodic [STATUS] with rx_bytes=0 means no bytes reached Serial.read().
  This is a diagnostic, not the waste-sorter firmware.
*/
#include <Arduino.h>

#if !defined(CONFIG_IDF_TARGET_ESP32)
#error "Select a classic ESP32 board: this diagnostic uses UART0 GPIO3/GPIO1."
#endif

char line[128];
size_t lineLength = 0;
bool discardLine = false;
unsigned long receivedBytes = 0;
unsigned long lastStatusMs = 0;

void setup() {
  Serial.setRxBufferSize(1024);
  Serial.begin(115200, SERIAL_8N1, 3, 1);
  delay(500);
  Serial.println("[TEST] UART0 echo ready: RX=3 TX=1 baud=115200; send PING + newline");
}

void loop() {
  while (Serial.available() > 0) {
    const int value = Serial.read();
    if (value < 0) break;
    ++receivedBytes;
    const char c = static_cast<char>(value);
    if (c == '\r') continue;
    if (c == '\n') {
      if (!discardLine) {
        line[lineLength] = '\0';
        Serial.print("[RX] ");
        Serial.println(line);
        if (strcmp(line, "PING") == 0) Serial.println("PONG");
      }
      lineLength = 0;
      discardLine = false;
    } else if (!discardLine) {
      if (lineLength < sizeof(line) - 1) {
        line[lineLength++] = c;
      } else {
        discardLine = true;
        Serial.println("[TEST] Line too long; discarding until newline");
      }
    }
  }
  const unsigned long now = millis();
  if (now - lastStatusMs >= 2000) {
    lastStatusMs = now;
    Serial.printf("[STATUS] uptime_ms=%lu rx_bytes=%lu\n", now, receivedBytes);
  }
  delay(2);
}
