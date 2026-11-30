/* Minimal numeric link test; no camera, JSON, motor or servo control.
 * ESP32 -> Nano: ASCII '1' + newline on stable IR entry.
 * Nano -> ESP32: ASCII '2' only (0x32), no newline required.
 * Run serial_numeric_test.py instead of esp32_dual_camera_capture.py.
 * IR=GPIO34; optional MOSFET inspection LED=GPIO5; UART0 RX=3 TX=1.
 */
#include <Arduino.h>
#include <math.h>
#if !defined(CONFIG_IDF_TARGET_ESP32)
#error "Use a classic ESP32 board (UART0 GPIO3/GPIO1)."
#endif
constexpr int IR_PIN = 34;
constexpr int LED_PIN = 5;
bool waiting = false;
bool latched = false;
bool entryCandidate = false;
bool clearCandidate = false;
unsigned long entryAt = 0, clearAt = 0, sentAt = 0;
unsigned long lastSample = 0, lastStatus = 0;
unsigned long rxBytes = 0, twos = 0, cycles = 0;

float distanceCm() {
  uint32_t sum = 0;
  for (int i = 0; i < 30; ++i) {
    sum += analogRead(IR_PIN);
    delayMicroseconds(400);
  }
  const float volts = (sum / 30.0f / 4095.0f) * 3.3f;
  return volts < 0.35f ? 80.0f : fminf(80.0f, fmaxf(10.0f, 27.2f / volts));
}
void endWait() {
  waiting = false;
  digitalWrite(LED_PIN, LOW);
  clearCandidate = false;
  Serial.println("[TEST] Remove object >=32 cm for 500 ms to rearm");
}
void setup() {
  Serial.setRxBufferSize(1024);
  Serial.begin(115200, SERIAL_8N1, 3, 1);
  pinMode(LED_PIN, OUTPUT);
  digitalWrite(LED_PIN, LOW);
  analogReadResolution(12);
  analogSetPinAttenuation(IR_PIN, ADC_11db);
  delay(500);
  Serial.println("[TEST] Firmware: ir-numeric-link-v3");
  Serial.println("[TEST] UART0 115200 8N1 RX=3 TX=1; run serial_numeric_test.py");
  Serial.println("[TEST] IR entry sends ASCII 1 + LF; expects ASCII 2 (0x32)");
  Serial.println("[TEST] No camera/JSON/motor/servo/ultrasonic control");
}
void loop() {
  // Parse each byte directly; receiving '2' needs neither newline nor String.
  size_t budget = 128;
  while (Serial.available() > 0 && budget-- > 0) {
    const int value = Serial.read();
    if (value < 0) break;
    ++rxBytes;
    if (value == '2') {
      ++twos;
      Serial.printf("[RX_OK] Received ASCII 2 (0x32), count=%lu\n", twos);
      if (waiting) {
        Serial.printf("[PASS] Numeric round trip cycle=%lu elapsed_ms=%lu\n", cycles, millis() - sentAt);
        endWait();
      } else {
        Serial.println("[PASS] Nano -> ESP32 receive path works (idle probe)");
      }
    } else if (value != '\r' && value != '\n') {
      Serial.printf("[RX_OTHER] byte=0x%02X (expected 0x32)\n", value);
    }
  }
  const unsigned long now = millis();
  if (waiting && now - sentAt >= 10000) {
    Serial.println("[FAIL] No ASCII 2 received within 10 seconds");
    endWait();
  }
  if (now - lastStatus >= 5000) {
    lastStatus = now;
    Serial.printf("[STATUS] rx_bytes=%lu received_2=%lu waiting=%s\n", rxBytes, twos, waiting ? "yes" : "no");
  }
  if (now - lastSample < 50) { delay(1); return; }
  lastSample = now;
  const float cm = distanceCm();
  if (waiting) return;
  if (latched) {
    if (cm >= 32.0f) {
      if (!clearCandidate) { clearCandidate = true; clearAt = now; }
      else if (now - clearAt >= 500) {
        latched = false;
        clearCandidate = false;
        entryCandidate = false;
        Serial.println("[TEST] Rearmed");
      }
    } else clearCandidate = false;
    return;
  }
  if (cm <= 25.0f) {
    if (!entryCandidate) { entryCandidate = true; entryAt = now; }
    else if (now - entryAt >= 150) {
      latched = true;
      waiting = true;
      entryCandidate = false;
      sentAt = millis();
      ++cycles;
      digitalWrite(LED_PIN, HIGH);
      Serial.println("1");
      Serial.printf("[TX] ASCII 1 sent; cycle=%lu; waiting for ASCII 2\n", cycles);
    }
  } else entryCandidate = false;
}
