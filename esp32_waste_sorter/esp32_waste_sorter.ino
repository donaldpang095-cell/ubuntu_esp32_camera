/*
  ESP32 waste-bin diverter controller.

  Hardware assumptions:
  - Sharp analog IR distance sensor detects object entry.
  - Ubuntu runs esp32_dual_camera_capture.py and is connected over USB serial.
  - Bin carousel uses a STEP/DIR driver and rotates in degrees.
  - MG996R servo on GPIO18 opens the bottom platform by 90 degrees.
  - Carousel homes to the active-low sensor on GPIO33; TB6600 stays enabled.

  Libraries: ArduinoJson 7, AccelStepper.
  Test motor direction and limits with the platform empty before installing.
*/
#include <Arduino.h>
#include <ArduinoJson.h>
#include <AccelStepper.h>
#include <esp_arduino_version.h>

// ---------- Pins: edit for the actual ESP32 board/wiring ----------
constexpr int IR_SENSOR_PIN = 34;  // Sharp 2Y0A21 analog output -> ADC1 pin.
constexpr int INSPECTION_LED_PIN = 5;  // GPIO5 -> N-MOSFET -> LED, active high.
constexpr int BIN_STEP_PIN = 25;  // TB6600 PUL+; PUL- -> GND (compatible interface).
constexpr int BIN_DIR_PIN = 17;   // TB6600 DIR+ -> GPIO17; DIR- -> GND (compatible interface).
constexpr bool BIN_DIR_INVERTED = true;  // Preserve the direction used in the working motor test.
constexpr int PLATFORM_SERVO_PIN = 18;
constexpr int BIN_HOME_PIN = 33;  // Active-low switch/sensor, 3.3V-safe signal.
// RX/TX below refer to SENSOR direction, as supplied by the user.
// Assumes pulse-mode HC-SR04: sensor RX=TRIG input; sensor TX=ECHO output.
// TRIG is driven directly at 3.3V; ECHO returns through a 5V->3.3V interface.
constexpr int BIN_ECHO_PINS[4] = {14, 19, 22, 16};
constexpr int BIN_TRIG_PINS[4] = {13, 27, 21, 23};
constexpr uint32_t CAPACITY_INTERVAL_MS = 2000;
constexpr uint32_t ULTRASONIC_GAP_MS = 65;  // One transducer at a time, avoid crosstalk.
constexpr uint32_t ULTRASONIC_TIMEOUT_US = 25000;
constexpr int ULTRASONIC_SAMPLES = 3;
constexpr float ULTRASONIC_MIN_CM = 2.0f;
constexpr float ULTRASONIC_MAX_CM = 400.0f;

// ---------- Operating mode ----------
constexpr bool FIXED_CLASS_TEST_MODE = false;  // Production: use actual Ubuntu recognition.
constexpr int TEST_CLASS_ID = 2;             // Paper -> 180 degrees.
static_assert(TEST_CLASS_ID >= 0 && TEST_CLASS_ID <= 3, "Test class must be 0..3");
constexpr int DEFAULT_CLASS_ID = 1;           // Fallback bin (Other) when recognition fails.

// ---------- Motion settings ----------
constexpr float BIN_STEPS_PER_REV = 1600.0f;  // Output-shaft calibration: 2400 pulses observed as 540 degrees; verify unloaded.
constexpr int PLATFORM_CLOSED_DEGREES = 0;
constexpr int PLATFORM_OPEN_DEGREES = 180;
constexpr uint32_t SERVO_FREQUENCY_HZ = 50;
constexpr uint8_t SERVO_RESOLUTION_BITS = 16;
constexpr uint8_t SERVO_PWM_CHANNEL = 0;  // Arduino ESP32 core 2.x only.
constexpr int SERVO_MIN_PULSE_US = 500;
constexpr int SERVO_MAX_PULSE_US = 2500;
constexpr unsigned long SERVO_MOVE_MS = 1500;
// Lower values make the carousel rotate more slowly and start/stop more gently.
constexpr float BIN_MAX_SPEED = 300.0f;
constexpr float BIN_ACCELERATION = 150.0f;
constexpr float BIN_HOME_SPEED = 200.0f;
constexpr unsigned long HOME_DEBOUNCE_MS = 20;
constexpr unsigned long SENSOR_DEBOUNCE_MS = 800;
constexpr unsigned long UBUNTU_READY_TIMEOUT_MS = 5000;
constexpr unsigned long UBUNTU_PING_INTERVAL_MS = 500;
constexpr unsigned long IR_SAMPLE_INTERVAL_MS = 50;
constexpr unsigned long RECOGNITION_TIMEOUT_MS = 300000;
constexpr unsigned long DROP_SETTLE_MS = 2000;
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
constexpr bool BIN_CLOCKWISE_POSITIVE = true;

// ---------- Class-to-bin angles: change to match physical layout ----------
// Class IDs: 0 Metal, 1 Plastic, 2 Paper, 3 Other.
constexpr float METAL_BIN_DEGREES = 0.0f;
constexpr float PLASTIC_BIN_DEGREES = 90.0f;
constexpr float PAPER_BIN_DEGREES = 180.0f;
constexpr float OTHER_BIN_DEGREES = 270.0f;

AccelStepper binMotor(AccelStepper::DRIVER, BIN_STEP_PIN, BIN_DIR_PIN);
// GPIO16 is now HC-SR04 ECHO4. The host protocol uses USB Serial only.
Stream &jetsonLink() { return Serial; }
void flushJetsonLink() { Serial.flush(); }

bool busy = false;
bool lastIrState = false;
bool objectLatched = false;
unsigned long lastTriggerMs = 0;
unsigned long lastIrSampleMs = 0;
float lastReportedDistanceCm = -1.0f;
long binPosition = 0;
bool hardwareReady = false;
bool initialHomePending = true;

bool capacityScanActive = false;
bool capacityScanRequested = true;
unsigned long lastCapacityReportMs = 0;
unsigned long lastUltrasonicMs = 0;
int capacityBinIndex = 0;
int capacitySampleIndex = 0;
int capacityValidCount = 0;
bool capacityHadOutOfRange = false;
float capacitySamples[ULTRASONIC_SAMPLES];
float capacityDistanceCm[4] = {NAN, NAN, NAN, NAN};
const char *capacityStatus[4] = {"timeout", "timeout", "timeout", "timeout"};

void requestCapacityScan() {
  // A post-drop scan must not mix old and new readings.
  capacityScanActive = false;
  capacityScanRequested = true;
}

void reportCapacity() {
  const char *classNames[4] = {"Metal", "Other", "Paper", "Plastic"};
  Serial.println("[ULTRASONIC] ----- Four-bin distance readings -----");
  for (int i = 0; i < 4; ++i) {
    Serial.printf("[ULTRASONIC] Sensor %d %s ECHO=%d TRIG=%d ",
                  i + 1, classNames[i], BIN_ECHO_PINS[i], BIN_TRIG_PINS[i]);
    if (isnan(capacityDistanceCm[i])) {
      Serial.printf("distance=INVALID status=%s\n", capacityStatus[i]);
    } else {
      Serial.printf("distance=%.1f cm status=%s\n", capacityDistanceCm[i], capacityStatus[i]);
    }
  }
  // One machine-readable frame per complete scan; the Ubuntu worker stores it
  // in MySQL for the Bin Capacity Monitor. Failed readings carry null distance.
  Serial.printf("BINS {\"uptime_ms\":%lu,\"bins\":[", millis());
  for (int i = 0; i < 4; ++i) {
    if (i) Serial.print(",");
    if (isnan(capacityDistanceCm[i])) {
      Serial.printf("{\"class_id\":%d,\"distance_cm\":null,\"status\":\"%s\"}", i, capacityStatus[i]);
    } else {
      Serial.printf("{\"class_id\":%d,\"distance_cm\":%.1f,\"status\":\"%s\"}", i, capacityDistanceCm[i], capacityStatus[i]);
    }
  }
  Serial.println("]}");
  lastCapacityReportMs = millis();
}

void serviceCapacitySensors() {
  if (busy) return;  // pulseIn must never interrupt timed motor stepping.
  const unsigned long now = millis();
  if (!capacityScanActive) {
    if (!capacityScanRequested && now - lastCapacityReportMs < CAPACITY_INTERVAL_MS) return;
    capacityScanRequested = false;
    capacityScanActive = true;
    capacityBinIndex = 0;
    capacitySampleIndex = 0;
    capacityValidCount = 0;
    capacityHadOutOfRange = false;
  }
  if (now - lastUltrasonicMs < ULTRASONIC_GAP_MS) return;
  lastUltrasonicMs = now;
  const int trig = BIN_TRIG_PINS[capacityBinIndex];
  digitalWrite(trig, LOW);
  delayMicroseconds(2);
  digitalWrite(trig, HIGH);
  delayMicroseconds(10);
  digitalWrite(trig, LOW);
  const unsigned long duration = pulseIn(BIN_ECHO_PINS[capacityBinIndex], HIGH, ULTRASONIC_TIMEOUT_US);
  if (duration != 0) {
    const float distance = duration * 0.0343f / 2.0f;
    if (distance >= ULTRASONIC_MIN_CM && distance <= ULTRASONIC_MAX_CM) {
      capacitySamples[capacityValidCount++] = distance;
    } else {
      capacityHadOutOfRange = true;
    }
  }
  if (++capacitySampleIndex < ULTRASONIC_SAMPLES) return;
  // Require at least two valid echoes. Median of 3 rejects a single outlier.
  if (capacityValidCount >= 2) {
    for (int i = 0; i < capacityValidCount - 1; ++i) {
      for (int j = i + 1; j < capacityValidCount; ++j) {
        if (capacitySamples[j] < capacitySamples[i]) {
          const float value = capacitySamples[i];
          capacitySamples[i] = capacitySamples[j];
          capacitySamples[j] = value;
        }
      }
    }
    capacityDistanceCm[capacityBinIndex] = capacityValidCount == 3
        ? capacitySamples[1] : (capacitySamples[0] + capacitySamples[1]) / 2.0f;
    capacityStatus[capacityBinIndex] = "ok";
  } else {
    capacityDistanceCm[capacityBinIndex] = NAN;
    capacityStatus[capacityBinIndex] = capacityHadOutOfRange ? "out_of_range" : "timeout";
  }
  capacitySampleIndex = 0;
  capacityValidCount = 0;
  capacityHadOutOfRange = false;
  if (++capacityBinIndex == 4) {
    capacityScanActive = false;
    reportCapacity();
  }
}


void setInspectionLed(bool enabled) {
  // This MOSFET module is active-high: HIGH turns the LED on.
  digitalWrite(INSPECTION_LED_PIN, enabled ? HIGH : LOW);
  Serial.print("[INFO] Inspection LED ");
  Serial.println(enabled ? "ON" : "OFF");
}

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

// Immediate pulse stop. Do not disable the TB6600: holding torque keeps the bin aligned.
void stopMotors() {
  const long actual = binMotor.currentPosition();
  // Clear both the runSpeed() command and any pending move target.
  binMotor.setSpeed(0);
  binMotor.moveTo(actual);
  binMotor.setCurrentPosition(actual);
  binPosition = actual;
}

bool initPlatformServo() {
#if ESP_ARDUINO_VERSION_MAJOR >= 3
  return ledcAttach(PLATFORM_SERVO_PIN, SERVO_FREQUENCY_HZ, SERVO_RESOLUTION_BITS);
#else
  if (ledcSetup(SERVO_PWM_CHANNEL, SERVO_FREQUENCY_HZ, SERVO_RESOLUTION_BITS) == 0) return false;
  ledcAttachPin(PLATFORM_SERVO_PIN, SERVO_PWM_CHANNEL);
  return true;
#endif
}

void setPlatformAngle(int angle) {
  const uint32_t pulseUs = map(constrain(angle, 0, 180), 0, 180,
                               SERVO_MIN_PULSE_US, SERVO_MAX_PULSE_US);
  const uint32_t duty = static_cast<uint32_t>(
      static_cast<uint64_t>(pulseUs) * ((1UL << SERVO_RESOLUTION_BITS) - 1) / 20000UL);
#if ESP_ARDUINO_VERSION_MAJOR >= 3
  ledcWrite(PLATFORM_SERVO_PIN, duty);
#else
  ledcWrite(SERVO_PWM_CHANNEL, duty);
#endif
  delay(SERVO_MOVE_MS);  // PWM continues holding the commanded angle afterwards.
}

bool moveMotor(AccelStepper &motor, long &position, long target) {
  const long startPosition = motor.currentPosition();
  Serial.printf("[MOTOR] START step_pin=%d dir_pin=%d from=%ld target=%ld pulses=%ld home_level=%d\n",
                BIN_STEP_PIN, BIN_DIR_PIN, startPosition, target,
                labs(target - startPosition), digitalRead(BIN_HOME_PIN));
  motor.moveTo(target);
  const unsigned long started = millis();
  while (motor.distanceToGo() != 0) {
    if (millis() - started > MOTOR_MOVE_TIMEOUT_MS) {
      stopMotors();
      logError("Bin movement timed out");
      return false;
    }
    motor.run();
    delayMicroseconds(50);
    yield();
  }
  motor.setSpeed(0);
  position = target;
  Serial.printf("[MOTOR] COMMAND_COMPLETE software_position=%ld elapsed_ms=%lu home_level=%d (no motion feedback)\n",
                motor.currentPosition(), millis() - started, digitalRead(BIN_HOME_PIN));
  if (target != 0 && homeActive(BIN_HOME_PIN)) {
    logError("Home input is still active away from zero: check actual rotation, sensor wiring and polarity");
  }
  delay(MOTOR_SETTLE_MS);
  return true;
}

bool resetBin() {
  logInfo("Homing bin towards GPIO33 sensor");
  Serial.printf("[HOME] GPIO%d level=%d active_low=%d software_position=%ld\n",
                BIN_HOME_PIN, digitalRead(BIN_HOME_PIN), HOME_ACTIVE_LOW, binMotor.currentPosition());
  const unsigned long started = millis();
  const float homeSpeed = BIN_CLOCKWISE_POSITIVE ? -BIN_HOME_SPEED : BIN_HOME_SPEED;
  binMotor.setSpeed(homeSpeed);
  while (millis() - started < HOME_MOVE_TIMEOUT_MS) {
    if (homeActive(BIN_HOME_PIN)) {
      // Stop pulses immediately, then check that the input is stable.
      delay(HOME_DEBOUNCE_MS);
      if (homeActive(BIN_HOME_PIN)) {
        stopMotors();
        binMotor.setCurrentPosition(0);
        binPosition = 0;
        logInfo("Bin home sensor active; motor stopped at zero");
        delay(MOTOR_SETTLE_MS);
        return true;
      }
    }
    binMotor.runSpeed();
    delayMicroseconds(50);
    yield();
  }
  stopMotors();
  logError("Bin home sensor timeout; motion locked until restart");
  return false;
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
  logInfo("Waiting for Ubuntu worker READY over USB Serial");
  const unsigned long started = millis();
  String line;
  unsigned long lastPing = started;
  unsigned int pingCount = 1;
  unsigned int receivedBytes = 0;
  jetsonLink().println("PING");
  flushJetsonLink();
  Serial.println("[SERIAL_TX] PING #1 on protocol channel");
  while (millis() - started < UBUNTU_READY_TIMEOUT_MS) {
    if (millis() - lastPing >= UBUNTU_PING_INTERVAL_MS) {
      jetsonLink().println("PING");
      flushJetsonLink();
      lastPing = millis();
      Serial.print("[SERIAL_TX] PING #");
      Serial.println(++pingCount);
    }
    while (jetsonLink().available()) {
      char c = static_cast<char>(jetsonLink().read());
      ++receivedBytes;
      if (c == '\r') continue;
      if (c == '\n') {
        line.trim();
        if (line.length() > 0) {
          Serial.print("[SERIAL_RX] ");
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
    Serial.print("[SERIAL_RX_PARTIAL] ");
    Serial.println(line);
    if ((line == "READY" || line == "PONG")) {
      logInfo("Ubuntu worker is READY");
      return true;
    }
  }
  logError("Timed out waiting for Ubuntu worker READY");
  Serial.print("[SERIAL_DIAG] PINGs sent=");
  Serial.print(pingCount);
  Serial.print(" received bytes=");
  Serial.println(receivedBytes);
  if (receivedBytes == 0) {
    logError("No protocol RX bytes: check USB cable, host serial port and worker process");
  }
  return false;
}

bool triggerRecognition(String &jsonLine) {
  // Do not discard buffered protocol bytes before triggering.
  logInfo("Sending TRIGGER to Ubuntu worker over USB Serial");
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
          Serial.print("[SERIAL_RX] ");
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
    Serial.print("[SERIAL_RX_PARTIAL] ");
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

void motionFault(const String &message) {
  stopMotors();
  hardwareReady = false;
  busy = false;
  setInspectionLed(false);
  logError(message);
  Serial.println("ERROR MOTION_LOCKED restart required");
}

void runCycle() {
  logInfo("runCycle started");
  int classId = -1;
  String className;
  float confidence = 0.0f;

  if (FIXED_CLASS_TEST_MODE) {
    // IR remains the only cycle trigger. No PING/TRIGGER or LED-on in this mode.
    setInspectionLed(false);
    classId = TEST_CLASS_ID;
    const char *classNames[] = {"Metal", "Other", "Paper", "Plastic"};
    className = classNames[classId];
    logInfo("TEST MODE: using fixed class " + String(classId) + " (" + className + ")");
    if (initialHomePending) {
      logInfo("First IR trigger: closing platform and establishing bin home");
      setPlatformAngle(PLATFORM_CLOSED_DEGREES);
      if (!resetBin()) {
        motionFault("Initial test homing failed");
        return;
      }
      initialHomePending = false;
    }
  } else {
    setInspectionLed(true);
    String response;
    // Any recognition failure falls back to the generic "Other" bin so the
    // mechanical cycle still completes and the object never stays on the platform.
    bool recognized = false;
    if (!waitForUbuntuReady()) {
      Serial.println("ERROR Ubuntu worker not READY; defaulting to Other");
    } else if (!triggerRecognition(response)) {
      Serial.println("ERROR recognition timeout; defaulting to Other");
    } else if (!parseClass(response, classId, className, confidence)) {
      Serial.println("ERROR no valid final class; defaulting to Other");
    } else {
      recognized = true;
    }
    setInspectionLed(false);
    if (!recognized) {
      classId = DEFAULT_CLASS_ID;
      className = "Other";
      confidence = 0.0f;
    }
  }

  Serial.print("CLASS ");
  Serial.print(className);
  Serial.print(" CONFIDENCE ");
  Serial.println(confidence, 3);

  Serial.print("[INFO] final_class_id=");
  Serial.println(classId);
  logInfo("Moving bin to class angle");
  if (!moveBinForClass(classId)) {
    motionFault("Could not position bin; platform remains closed");
    return;
  }
  logInfo("Bin holding position; opening platform 90 degrees");
  setPlatformAngle(PLATFORM_OPEN_DEGREES);
  delay(DROP_SETTLE_MS);
  logInfo("Closing platform");
  setPlatformAngle(PLATFORM_CLOSED_DEGREES);
  if (!resetBin()) {
    motionFault("Could not home bin; platform is closed");
    return;
  }
  requestCapacityScan();
  Serial.println("CYCLE_DONE");
  logInfo("runCycle finished successfully");
  busy = false;
}

void setup() {
  if (BIN_HOME_PIN >= 0) pinMode(BIN_HOME_PIN, INPUT_PULLUP);
  // Match the UART0 configuration verified by esp32_serial_echo_test.
  // Classic ESP32 + onboard USB/UART bridge: RX0=GPIO3, TX0=GPIO1.
  Serial.setRxBufferSize(1024);
  Serial.begin(115200, SERIAL_8N1, 3, 1);
  pinMode(INSPECTION_LED_PIN, OUTPUT);
  setInspectionLed(false);
  for (int i = 0; i < 4; ++i) {
    pinMode(BIN_TRIG_PINS[i], OUTPUT);
    digitalWrite(BIN_TRIG_PINS[i], LOW);
    pinMode(BIN_ECHO_PINS[i], INPUT);
  }
  analogReadResolution(12);
  analogSetPinAttenuation(IR_SENSOR_PIN, ADC_11db);
  delay(500);
  logInfo("ESP32 booting");
  logInfo("Firmware: waste-sorter-production-v2-explicit-uart0");
  logInfo("Protocol channel: USB UART0 RX=3 TX=1 baud=115200 RX buffer=1024 (GPIO16 reserved for ultrasonic ECHO4)");
  logInfo(FIXED_CLASS_TEST_MODE ? "Operating mode: FIXED CLASS TEST" : "Operating mode: PRODUCTION (IR -> Ubuntu recognition -> sorting)");
  logInfo("Ultrasonic monitoring: local distance logs only; database integration deferred");
  for (int i = 0; i < 4; ++i) {
    Serial.printf("[INFO] Bin %d ultrasonic sensor_TX/ECHO=%d sensor_RX/TRIG=%d\n", i, BIN_ECHO_PINS[i], BIN_TRIG_PINS[i]);
  }
  Serial.print("[INFO] IR_SENSOR_PIN=");
  Serial.println(IR_SENSOR_PIN);
  Serial.print("[INFO] INSPECTION_LED_PIN=");
  Serial.println(INSPECTION_LED_PIN);
  Serial.print("[INFO] BIN_HOME_PIN=");
  Serial.println(BIN_HOME_PIN);
  Serial.print("[INFO] PLATFORM_SERVO_PIN=");
  Serial.println(PLATFORM_SERVO_PIN);
  binMotor.setMaxSpeed(BIN_MAX_SPEED);
  binMotor.setAcceleration(BIN_ACCELERATION);
  binMotor.setPinsInverted(BIN_DIR_INVERTED, false, false);
  binMotor.setMinPulseWidth(10);  // TB6600 optocoupler needs a sufficiently wide pulse.
  if (!initPlatformServo()) {
    motionFault("Could not initialize platform PWM");
    return;
  }
  if (FIXED_CLASS_TEST_MODE) {
    // No servo travel or homing at boot: all mechanical actions await IR entry.
    hardwareReady = true;
    logInfo("TEST MODE: fixed class=" + String(TEST_CLASS_ID) + "; LED/Ubuntu skipped");
    logInfo("Waiting for IR trigger; initial homing is deferred until then");
  } else {
    setPlatformAngle(PLATFORM_CLOSED_DEGREES);
    hardwareReady = resetBin();
    if (!hardwareReady) {
      motionFault("Startup homing failed");
      return;
    }
    initialHomePending = false;
    logInfo("Platform closed and bin homed; waiting for IR object entry");
  }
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

  if (hardwareReady && !busy && !objectLatched && risingEdge && debounceReady) {
    Serial.println("[INFO] IR sensor triggered, starting cycle for new object");
    busy = true;
    objectLatched = true;
    lastTriggerMs = millis();
    runCycle();
  }

  if (!irState && !objectLatched) {
    lastIrState = false;
  }

  serviceCapacitySensors();
  delay(2);
}
