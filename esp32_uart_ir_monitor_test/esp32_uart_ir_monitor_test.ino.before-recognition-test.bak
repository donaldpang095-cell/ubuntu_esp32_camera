/*
 * ESP32 + Sharp 2Y0A21 IR Distance Sensor
 * 接線說明：
 * - 2Y0A21 VCC (紅線) -> ESP32 VIN / 5V (USB 供電腳)
 * - 2Y0A21 GND (黑線) -> ESP32 GND
 * - 2Y0A21 Vo  (黃/白) -> ESP32 GPIO 34 (ADC1 輸入腳)
 */

// 定義類比輸入腳位（建議使用 ADC1 引腳：GPIO 32 ~ 39）
const int IR_PIN = 34;

// 儲存前一次發送的距離數值，避免頻繁刷屏
float lastReportedDistance = -1.0;

// 定義常數
const int SAMPLE_COUNT = 30;         // 每輪採樣次數（平滑化濾波）
const float LOG_THRESHOLD_CM = 1.0;  // 距離變化超過 1.0 cm 才發送 Log

void setup() {
  // 1. 初始化序列埠
  Serial.begin(115200);
  delay(1000);

  // 2. 配置 ESP32 ADC
  // 設定 ADC 解析度為 12-bit (數值範圍 0 ~ 4095)
  analogReadResolution(12);

  // 設定 GPIO 34 衰減度為 11dB (可量測範圍約 0 ~ 3.1V，剛好容納 2Y0A21 最高約 2.5V 輸出)
  analogSetPinAttenuation(IR_PIN, ADC_11db);

  Serial.println("==================================================");
  Serial.println("  ESP32 + Sharp 2Y0A21 IR Distance Sensor Ready   ");
  Serial.println("==================================================");
}

// 函式：多次採樣取平均值，濾除 Sharp 感測器的瞬間脈衝雜訊
float readAverageADC(int pin, int samples) {
  uint32_t adcSum = 0;
  for (int i = 0; i < samples; i++) {
    adcSum += analogRead(pin);
    delayMicroseconds(400); // 採樣間隔
  }
  return (float)adcSum / samples;
}

// 函式：將量測電壓轉換為公分 (cm)
float voltageToDistance(float voltage) {
  // 2Y0A21 在 80cm 時輸出約 0.4V；若電壓太低表示超出量程
  if (voltage < 0.35) {
    return 80.0;
  }

  // Sharp 2Y0A21 特性曲線擬合反比公式
  // 距離 (cm) ≈ 27.2 / 电压
  float dist = 27.2 / voltage;

  // 限制在感測器有效規格區間 (10 ~ 80 cm)
  if (dist > 80.0) dist = 80.0;
  if (dist < 10.0) dist = 10.0;

  return dist;
}

void loop() {
  // 1. 取得濾波後的 ADC 讀數
  float rawADC = readAverageADC(IR_PIN, SAMPLE_COUNT);

  // 2. 將 12-bit ADC 轉換為電壓 (ESP32 參考電壓以 3.3V 為基準)
  float voltage = (rawADC / 4095.0) * 3.3;

  // 3. 轉換為實體距離 (cm)
  float currentDistance = voltageToDistance(voltage);

  // 4. 判斷變化幅度：超過門檻時才向 Jetson Nano 發送資料
  if (abs(currentDistance - lastReportedDistance) >= LOG_THRESHOLD_CM) {
    Serial.print("[LOG] ");
    Serial.print(millis());
    Serial.print(" ms - Distance: ");
    Serial.print(currentDistance, 1);
    Serial.print(" cm (Voltage: ");
    Serial.print(voltage, 2);
    Serial.println(" V)");

    lastReportedDistance = currentDistance;
  }

  // Sharp 2Y0A21 更新週期約 38ms，設定 50ms 延遲可維持最佳採樣率
  delay(50);
}
