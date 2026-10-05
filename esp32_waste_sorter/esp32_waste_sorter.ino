/*
  ESP32 waste-bin diverter controller.

  Hardware assumptions:
  - IR sensor goes HIGH when an object enters the box.
  - Ubuntu runs esp32_dual_camera_capture.py and is connected over USB serial.
  - Bin carousel uses a STEP/DIR driver and rotates in degrees.
  - Bottom platform uses a second STEP/DIR driver and opens by 90 degrees.

  Libraries: ArduinoJson 7, AccelStepper.
  Test motor direction and limits with the platform empty before installing.
*/
#include <Arduino.h>
#include <ArduinoJson.h>
#include <AccelStepper.h>
#include <HardwareSerial.h>

// ---------- Pins: edit for the actual ESP32 board/wiring ----------
constexpr int IR_SENSOR_PIN = 34;  // Sharp 2Y0A21 analog output -> ADC1 pin.
constexpr int BIN_STEP_PIN = 26;
constexpr int BIN_DIR_PIN = 25;
constexpr int PLATFORM_STEP_PIN = 33;
constexpr int PLATFORM_DIR_PIN = 32;
constexpr int BIN_HOME_PIN = 14;       // Optional home switch; set -1 to disable.
constexpr int PLATFORM_HOME_PIN = 12;  // Optional home switch; set -1 to disable.
constexpr int JETSON_UART_RX_PIN = 16;
constexpr int JETSON_UART_TX_PIN = 17;
constexpr uint32_t JETSON_UART_BAUD = 115200;

// ---------- Motion settings ----------
constexpr float BIN_STEPS_PER_REV = 3200.0f;       // driver microsteps included
constexpr float PLATFORM_STEPS_PER_REV = 3200.0f;
constexpr float PLATFORM_OPEN_DEGREES = 90.0f;
constexpr float BIN_MAX_SPEED = 1200.0f;
constexpr float BIN_ACCELERATION = 800.0f;
constexpr float PLATFORM_MAX_SPEED = 1000.0f;
constexpr float PLATFORM_ACCELERATION = 700.0f;
constexpr long HOME_TRAVEL_STEPS = 200000L;
constexpr unsigned long SENSOR_DEBOUNCE_MS = 800;
constexpr unsigned long UBUNTU_READY_TIMEOUT_MS = 5000;
constexpr unsigned long IR_SAMPLE_INTERVAL_MS = 50;
constexpr unsigned long RECOGNITION_TIMEOUT_MS = 180000;
constexpr unsigned long DROP_SETTLE_MS = 1200;
constexpr unsigned long MOTOR_SETTLE_MS = 300;
constexpr unsigned long MOTOR_MOVE_TIMEOUT_MS = 30000;
constexpr unsigned long HOME_MOVE_TIMEOUT_MS = 30000;
constexpr int IR_SAMPLE_COUNT = 30;
constexpr float IR_VOLTAGE_MIN = 0.35f;
constexpr float IR_DISTANCE_MIN_CM = 10.0f;
constexpr float IR_DISTANCE_MAX_CM = 80.0f;
constexpr float IR_TRIGGER_DISTANCE_CM = 25.0f;
constexpr float IR_RELEASE_DISTANCE_CM = 32.0f;
constexpr float IR_LOG_THRESHOLD_CM = 1.0f;
constexpr bool HOME_ACTIVE_LOW = true;
constexpr bool PLATFORM_OPEN_POSITIVE = true;
constexpr bool BIN_CLOCKWISE_POSITIVE = true;

// ---------- Class-to-bin angles: change to match physical layout ----------
// Class IDs: 0 Metal, 1 Other, 2 Paper, 3 Plastic.
constexpr float METAL_BIN_DEGREES = 0.0f;
constexpr float OTHER_BIN_DEGREES = 90.0f;
constexpr float PAPER_BIN_DEGREES = 180.0f;
constexpr float PLASTIC_BIN_DEGREES = 270.0f;

AccelStepper binMotor(AccelStepper::DRIVER, BIN_STEP_PIN, BIN_DIR_PIN);
AccelStepper platformMotor(AccelStepper::DRIVER, PLATFORM_STEP_PIN, PLATFORM_DIR_PIN);
HardwareSerial JetsonSerial(2);
// false: Jetson /dev/ttyTHS1 wired to GPIO16/17. true: USB Serial.
constexpr bool JETSON_USE_USB_SERIAL = false;
Stream &jetsonLink() { return JETSON_USE_USB_SERIAL ? static_cast<Stream &>(Serial) : static_cast<Stream &>(JetsonSerial); }
void flushJetsonLink() { if (JETSON_USE_USB_SERIAL) Serial.flush(); else JetsonSerial.flush(); }


bool busy = false;
bool lastIrState = false;
bool objectLatched = false;
unsigned long lastTriggerMs = 0;
unsigned long lastIrSampleMs = 0;
float lastReportedDistanceCm = -1.0f;
long binPosition = 0;
long platformPosition = 0;
bool hardwareReady = false;

void logInfo(const String &message) {
  Serial.print("[INFO] ");
  Serial.println(message);
}

void logError(const String &message) {
  Serial.print("[ERROR] ");
  Serial.println(message);
}

bool homeActive(int pin) {
  if (pin < 0) return false;
  const bool value = digitalRead(pin);
  return HOME_ACTIVE_LOW ? !value : value;
}

void stopMotors() {
  binMotor.stop();
  platformMotor.stop();
  while (binMotor.isRunning() || platformMotor.isRunning()) {
    binMotor.run();
    platformMotor.run();
  }
}

bool moveMotor(AccelStepper &motor, long &position, long target) {
  motor.moveTo(target);
  const unsigned long started = millis();
  while (motor.distanceToGo() != 0) {
    if (millis() - started > MOTOR_MOVE_TIMEOUT_MS) {
      motor.stop();
      return false;
    }
    motor.run();
    delay(1);
  }
  position = target;
  delay(MOTOR_SETTLE_MS);
  return true;
}

bool homeMotor(AccelStepper &motor, long &position, int homePin, bool positiveDirection) {
  if (homePin < 0) {
    position = 0;
    motor.setCurrentPosition(0);
    return true;
  }
  if (homeActive(homePin)) {
    motor.setCurrentPosition(0);
    position = 0;
    return true;
  }
  const long target = positiveDirection ? HOME_TRAVEL_STEPS : -HOME_TRAVEL_STEPS;
  motor.moveTo(target);
  const unsigned long started = millis();
  while (!homeActive(homePin) && motor.distanceToGo() != 0) {
    if (millis() - started > HOME_MOVE_TIMEOUT_MS) {
      motor.stop();
      return false;
    }
    motor.run();
    delay(1);
  }
  if (!homeActive(homePin)) return false;
  motor.stop();
  motor.setCurrentPosition(0);
  position = 0;
  delay(MOTOR_SETTLE_MS);
  return true;
}

float readAverageADC(int pin, int samples) {
  uint32_t adcSum = 0;
  for (int i = 0; i < samples; i++) {
    adcSum += analogRead(pin);
    delayMicroseconds(400);
  }
  return static_cast<float>(adcSum) / samples;
}

float voltageToDistance(float voltage) {
  if (voltage < IR_VOLTAGE_MIN) {
    return IR_DISTANCE_MAX_CM;
  }

  float distance = 27.2f / voltage;
  if (distance > IR_DISTANCE_MAX_CM) distance = IR_DISTANCE_MAX_CM;
  if (distance < IR_DISTANCE_MIN_CM) distance = IR_DISTANCE_MIN_CM;
  return distance;
}

float readIrDistanceCm() {
  float rawAdc = readAverageADC(IR_SENSOR_PIN, IR_SAMPLE_COUNT);
  float voltage = (rawAdc / 4095.0f) * 3.3f;
  return voltageToDistance(voltage);
}

bool waitForUbuntuReady() {
  logInfo("Waiting for Ubuntu worker READY over UART");
  const unsigned long started = millis();
  String line;
  jetsonLink().println("PING");
  flushJetsonLink();
  while (millis() - started < UBUNTU_READY_TIMEOUT_MS) {
    while (jetsonLink().available()) {
      char c = static_cast<char>(jetsonLink().read());
      if (c == '\r') continue;
      if (c == '\n') {
        line.trim();
        if (line.length() > 0) {
          Serial.print("[UART_RX] ");
          Serial.println(line);
          if ((line == "READY" || line == "PONG")) {
            logInfo("Ubuntu worker is READY");
            return true;
          }
        }
        line = "";
      } else {
        line += c;
      }
    }
    delay(5);
  }
  if (line.length() > 0) {
    line.trim();
    Serial.print("[UART_RX_PARTIAL] ");
    Serial.println(line);
    if ((line == "READY" || line == "PONG")) {
      logInfo("Ubuntu worker is READY");
      return true;
    }
  }
  logError("Timed out waiting for Ubuntu worker READY");
  return false;
}

bool triggerRecognition(String &jsonLine) {
  // Do not discard buffered protocol bytes before triggering.
  logInfo("Sending TRIGGER to Ubuntu worker over UART");
  jetsonLink().println("TRIGGER");
  flushJetsonLink();
  const unsigned long started = millis();
  String line;
  while (millis() - started < RECOGNITION_TIMEOUT_MS) {
    while (jetsonLink().available()) {
      char c = static_cast<char>(jetsonLink().read());
      if (c == '\r') continue;
      if (c == '\n') {
        line.trim();
        if (line.length() > 0) {
          Serial.print("[UART_RX] ");
          Serial.println(line);
          if (line.startsWith("DONE ")) {
            jsonLine = line.substring(5);
            logInfo("Recognition response received");
            return true;
          }
          if (line == "BUSY" || line == "READY") {
            line = "";
            continue;
          }
        }
        line = "";
      } else {
        line += c;
      }
    }
    delay(10);
  }
  if (line.length() > 0) {
    line.trim();
    Serial.print("[UART_RX_PARTIAL] ");
    Serial.println(line);
    if (line.startsWith("DONE ")) {
      jsonLine = line.substring(5);
      logInfo("Recognition response received");
      return true;
    }
  }
  logError("Timed out waiting for recognition result");
  return false;
}

float binAngleForClass(int classId) {
  switch (classId) {
    case 0: return METAL_BIN_DEGREES;
    case 1: return OTHER_BIN_DEGREES;
    case 2: return PAPER_BIN_DEGREES;
    case 3: return PLASTIC_BIN_DEGREES;
    default: return NAN;
  }
}

bool moveBinForClass(int classId) {
  const float angle = binAngleForClass(classId);
  if (isnan(angle)) return false;
  const float signedAngle = BIN_CLOCKWISE_POSITIVE ? angle : -angle;
  const long target = lround(signedAngle * BIN_STEPS_PER_REV / 360.0f);
  return moveMotor(binMotor, binPosition, target);
}

bool openPlatform() {
  const float direction = PLATFORM_OPEN_POSITIVE ? 1.0f : -1.0f;
  const long openTarget = lround(direction * PLATFORM_OPEN_DEGREES * PLATFORM_STEPS_PER_REV / 360.0f);
  return moveMotor(platformMotor, platformPosition, openTarget);
}

bool resetPlatform() {
  if (PLATFORM_HOME_PIN >= 0) {
    return homeMotor(platformMotor, platformPosition, PLATFORM_HOME_PIN, !PLATFORM_OPEN_POSITIVE);
  }
  return moveMotor(platformMotor, platformPosition, 0);
}

bool resetBin() {
  if (BIN_HOME_PIN >= 0) {
    return homeMotor(binMotor, binPosition, BIN_HOME_PIN, !BIN_CLOCKWISE_POSITIVE);
  }
  return moveMotor(binMotor, binPosition, 0);
}

bool parseClass(const String &jsonLine, int &classId, String &className, float &confidence) {
  Serial.print("[INFO] Parsing JSON: ");
  Serial.println(jsonLine);
  JsonDocument document;
  const DeserializationError error = deserializeJson(document, jsonLine);
  if (error) {
    Serial.print("ERROR JSON ");
    Serial.println(error.c_str());
    return false;
  }
  classId = document["final_class_id"] | -1;
  className = document["final_class"] | "";
  confidence = document["final_confidence"] | 0.0f;
  return classId >= 0 && !isnan(binAngleForClass(classId));
}

void failSafeReset() {
  logInfo("Running fail-safe reset");
  stopMotors();
  resetPlatform();
  resetBin();
}

void runCycle() {
  logInfo("runCycle started");

  String response;

  if (!waitForUbuntuReady()) {
    Serial.println("ERROR Ubuntu worker not READY");
    busy = false;
    return;
  }
  if (!triggerRecognition(response)) {
    Serial.println("ERROR recognition timeout");
    busy = false;
    return;
  }

  int classId = -1;
  String className;
  float confidence = 0.0f;
  if (!parseClass(response, classId, className, confidence)) {
    Serial.println("ERROR no valid final class");
    busy = false;
    return;
  }

  Serial.print("CLASS ");
  Serial.print(className);
  Serial.print(" CONFIDENCE ");
  Serial.println(confidence, 3);

  Serial.print("[INFO] final_class_id=");
  Serial.println(classId);
  Serial.println("[INFO] Hardware actions skipped for now");
  Serial.println("CYCLE_DONE");
  logInfo("runCycle finished successfully");
  busy = false;
}

void setup() {
  if (BIN_HOME_PIN >= 0) pinMode(BIN_HOME_PIN, INPUT_PULLUP);
  if (PLATFORM_HOME_PIN >= 0) pinMode(PLATFORM_HOME_PIN, INPUT_PULLUP);
  Serial.begin(115200);
  if (!JETSON_USE_USB_SERIAL) {
    JetsonSerial.setRxBufferSize(8192);
    JetsonSerial.begin(JETSON_UART_BAUD, SERIAL_8N1, JETSON_UART_RX_PIN, JETSON_UART_TX_PIN);
  }
  analogReadResolution(12);
  analogSetPinAttenuation(IR_SENSOR_PIN, ADC_11db);
  delay(500);
  logInfo("ESP32 booting");
  logInfo(JETSON_USE_USB_SERIAL ? "Protocol channel: USB Serial" : "Protocol channel: UART2 RX16 TX17");
  Serial.print("[INFO] Jetson UART RX=");
  Serial.println(JETSON_UART_RX_PIN);
  Serial.print("[INFO] Jetson UART TX=");
  Serial.println(JETSON_UART_TX_PIN);
  Serial.print("[INFO] IR_SENSOR_PIN=");
  Serial.println(IR_SENSOR_PIN);
  Serial.print("[INFO] BIN_HOME_PIN=");
  Serial.println(BIN_HOME_PIN);
  Serial.print("[INFO] PLATFORM_HOME_PIN=");
  Serial.println(PLATFORM_HOME_PIN);
  binMotor.setMaxSpeed(BIN_MAX_SPEED);
  binMotor.setAcceleration(BIN_ACCELERATION);
  platformMotor.setMaxSpeed(PLATFORM_MAX_SPEED);
  platformMotor.setAcceleration(PLATFORM_ACCELERATION);
  logInfo("Skipping homing/hardware readiness check for recognition-only test mode");
  hardwareReady = true;
  Serial.println("ESP32_READY");
}

void loop() {
  if (millis() - lastIrSampleMs < IR_SAMPLE_INTERVAL_MS) {
    delay(2);
    return;
  }
  lastIrSampleMs = millis();

  const float distanceCm = readIrDistanceCm();
  const bool irState = distanceCm <= IR_TRIGGER_DISTANCE_CM;
  const bool releaseState = distanceCm >= IR_RELEASE_DISTANCE_CM;
  const bool risingEdge = irState && !lastIrState;
  const bool fallingEdge = releaseState && lastIrState;

  if (lastReportedDistanceCm < 0.0f || fabs(distanceCm - lastReportedDistanceCm) >= IR_LOG_THRESHOLD_CM) {
    Serial.print("[INFO] IR distance=");
    Serial.print(distanceCm, 1);
    Serial.println(" cm");
    lastReportedDistanceCm = distanceCm;
  }

  if (risingEdge) {
    Serial.println("[INFO] IR object detected");
  }
  if (fallingEdge) {
    Serial.println("[INFO] IR object cleared");
  }

  if (fallingEdge && objectLatched) {
    Serial.println("[INFO] Object cleared, system ready for next item");
    objectLatched = false;
    lastIrState = false;
  } else if (irState) {
    lastIrState = true;
  }

  const bool debounceReady = lastTriggerMs == 0 || millis() - lastTriggerMs >= SENSOR_DEBOUNCE_MS;

  if (risingEdge) {
    Serial.print("[INFO] Trigger gate state: busy=");
    Serial.print(busy ? "true" : "false");
    Serial.print(" objectLatched=");
    Serial.print(objectLatched ? "true" : "false");
    Serial.print(" millisSinceLastTrigger=");
    Serial.print(millis() - lastTriggerMs);
    Serial.print(" debounceReady=");
    Serial.println(debounceReady ? "true" : "false");
  }

  if (!busy && !objectLatched && risingEdge && debounceReady) {
    Serial.println("[INFO] IR sensor triggered, starting cycle for new object");
    busy = true;
    objectLatched = true;
    lastTriggerMs = millis();
    runCycle();
  }

  if (!irState && !objectLatched) {
    lastIrState = false;
  }

  delay(2);
}
