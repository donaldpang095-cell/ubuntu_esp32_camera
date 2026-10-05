# Ubuntu ESP32 Camera Worker 檢查報告

## 檢查日期
2026-10-03

## 整體可行性評估

✅ **架構可行**，但存在明顯的行為差異與優化空間。

---

## 核心差異：Ubuntu worker vs 網頁 app.py

### 1. **TTA（測試時增強）**
| 項目 | Ubuntu worker | 網頁 app.py |
|---|---|---|
| TTA 支援 | ❌ **無** | ✅ 完整支援 16 種變體 |
| 圖像變換 | 無 | negative/grayscale/背景移除/CLAHE/去色彩通道等 |
| 多版本融合 | 無 | `fuse_detections()` 加權融合 |
| 共識懲罰 | 無 | 支援比例與覆蓋率懲罰 |

**影響**：
- Ubuntu worker 只對原圖做單次推論，可能在光照、背景、顏色干擾環境下漏檢或誤判。
- 網頁模式每張圖會經過 TTA 變體融合，可信度更高。

### 2. **多相機投票**
| 項目 | Ubuntu worker | 網頁 app.py |
|---|---|---|
| 跨相機投票 | ❌ **無** | ✅ `aggregate_multi_image_results()` |
| 加權規則 | 無 | `vote_weight = confidence × (0.5 + 0.5 × support_ratio)` |
| 投票策略 | 各自獨立 | 跨相機類別加權投票 |

**目前狀態**：
- Ubuntu worker 的 `capture_trigger()` 只取第一個有效結果的類別作為 `final_class`：
  ```python
  final_detection = next((item.final_detection for item in results if item.final_detection), None)
  ```
- 這不是投票，是「誰先有結果誰就贏」。

**影響**：
- Camera 1 識別為 Metal，Camera 2 識別為 Other 時，Ubuntu worker 只取 Camera 1 結果。
- 網頁模式會加權投票，選出證據較強的類別。

### 3. **最小物件追蹤**
| 項目 | Ubuntu worker | 網頁 app.py |
|---|---|---|
| 多物件處理 | ✅ 選最小框 | ✅ 選最小框 |
| 反覆放大 | ✅ 最多 4 輪 | ❌ 網頁前端做（最多 8 輪） |
| 位置穩定判定 | ✅ IoU + 中心距離 | ❌ 無（前端只判斷有無多物件） |

**一致性**：這部分 Ubuntu worker **更完整**，前端只做簡單裁切與重試。

### 4. **資料庫保存**
| 項目 | Ubuntu worker | 網頁 app.py |
|---|---|---|
| MySQL 寫入 | ✅ 支援 | ✅ 支援 |
| 批次寫入 | ❌ 無 batch | ✅ 多執行緒 batch |
| 交易重試 | ❌ 無 | ✅ 死鎖重試 3 次 |

**影響**：
- Ubuntu worker 每次辨識會觸發多次單獨的 MySQL 寫入，效能較低。
- 無死鎖重試機制。

---

## 問題與風險

### ⚠️ 嚴重問題

1. **無 TTA 融合**
   - 在複雜光線、遮擋、背景干擾環境下，單次原圖推論容易誤判。
   - 網頁模式信賴 TTA 確保可信度，Ubuntu 模式可能出現不一致的結果。

2. **多相機結果不投票**
   - 目前只取第一個有效結果，不符合「兩台相機互相驗證」的設計初衷。
   - Camera 1 可能誤判，Camera 2 正確，但最終採用 Camera 1 結果。

3. **ESP32 無法處理 `final_class: null`**
   - 當兩台相機都無有效辨識時，`final_class_id` 為 `None`，ESP32 會進入 `ERROR no valid final class` 並執行 `failSafeReset()`。
   - 但 ESP32 目前沒有「拒絕物體」的垃圾桶，物體會留在平台上。

### ⚠️ 次要問題

4. **Serial 協議單向**
   - ESP32 可以知道 Jetson 忙碌或完成，但 Jetson 不知道 ESP32 是否成功旋轉垃圾桶。
   - 馬達卡死、物體未掉落時，Jetson 不會收到反饋。

5. **無相機健康檢查**
   - 如果 Logitech 相機斷線、USB 供電不足或鏡頭被遮擋，worker 會持續送出 `no_detection`。
   - 沒有自動重新初始化或錯誤計數機制。

6. **Jetson Nano 效能**
   - YOLOv11 + 1024 輸入尺寸在 Jetson Nano 可能推論慢（每次 2-5 秒）。
   - 加上 4 輪迭代 × 2 相機，單次觸發可能需要 30-60 秒。
   - 建議降低 `IMAGE_SIZE` 到 640 或 416，並減少 `MAX_ITERATIONS`。

---

## 建議優化

### 🔥 高優先級

1. **加入 TTA 融合**
   - 將 `app.py` 的 `build_variants()` 與 `fuse_detections()` 移植到 Ubuntu worker。
   - 至少支援 `original/negative/grayscale/clahe/bright/dark`。
   - 在 `config.py` 加入 TTA 開關與變體列表。

2. **實作跨相機投票**
   - 將 `aggregate_multi_image_results()` 邏輯移植到 `capture_trigger()`。
   - 用加權投票選出 `final_class`，不是只取第一個結果。

3. **處理 `final_class: null`**
   - ESP32 收到 `null` 時，應該：
     - 選項 A：轉到「未分類/拒絕」垃圾桶（需增加第五個桶）。
     - 選項 B：保持原位並發出警報，等待人工處理。
     - 選項 C：重新觸發辨識一次（最多重試 1 次）。

### 🟡 中優先級

4. **降低 Jetson 推論負載**
   - `IMAGE_SIZE = 640`（目前 1024）
   - `MAX_ITERATIONS = 2`（目前 4）
   - `CAMERA_WIDTH = 1280`（目前 1920）

5. **加入相機健康檢查**
   - 連續 3 次 `no_detection` 後，重新初始化相機。
   - 每次啟動時測試相機是否可讀。

6. **MySQL batch 與重試**
   - 將 `app.py` 的 `record_executor` 與死鎖重試邏輯移植到 `mysql_recorder.py`。

### 🟢 低優先級

7. **ESP32 雙向確認**
   - ESP32 在馬達到位後送 `BIN_READY` 與 `PLATFORM_OPENED`。
   - Jetson 可記錄完整執行時間與成功率。

8. **Jetson 看門狗**
   - 如果相機/YOLO/MySQL 持續失敗，自動重啟 worker。

---

## 程式碼統計

| 檔案 | 行數 | TTA | 投票 | 資料庫 |
|---|---:|:---:|:---:|:---:|
| `app.py` | 726 | ✅ 61 處 | ✅ | ✅ |
| `ubuntu worker` | 491 | ❌ 0 處 | ❌ | ✅ |

---

## 結論

### ✅ 可行性
架構完全可行，ESP32 與 Jetson Serial 協議正確，硬體控制邏輯合理。

### ⚠️ 行為差異
Ubuntu worker **不等同於**網頁實時辨識，主要缺少：
- TTA 多變體融合
- 跨相機加權投票
- 高效的批次資料庫寫入

### 🔧 優化建議
如果要讓 Ubuntu worker 達到與網頁模式相同的可靠性，**必須**：
1. 移植 TTA 融合邏輯。
2. 實作跨相機投票。
3. 處理 `final_class: null` 的硬體動作。

如果只做原型驗證或低干擾環境，目前程式可以使用，但生產環境建議先完成上述優化。





F:\python_code\yolo_test\ubuntu_esp32_camera\esp32_waste_sorter\esp32_waste_sorter.ino 烧录进ESP32, 之后回传给
F:\python_code\yolo_test\ubuntu_esp32_camera\esp32_dual_camera_capture.py
RXTX 交互出现 error

donald@donald:/var/python_project/yolo_test/ubuntu_esp32_camera$ python esp32_dual_camera_capture.py 
2026-10-04 20:33:08,231 INFO ubuntu-esp32-camera: Skipping non-capture node /dev/video1 (capabilities=:)
2026-10-04 20:33:08,232 INFO ubuntu-esp32-camera: Detected Logitech cameras: /dev/video0
2026-10-04 20:33:08,232 INFO ubuntu-esp32-camera: Using 1 Logitech camera(s)
2026-10-04 20:33:08,788 INFO ubuntu-esp32-camera: ESP32 serial ready: /dev/ttyTHS1
2026-10-04 20:33:08,797 INFO ubuntu-esp32-camera: Sent READY to ESP32
2026-10-04 20:33:09,809 INFO ubuntu-esp32-camera: Sent READY to ESP32
2026-10-04 20:33:10,524 INFO ubuntu-esp32-camera: ESP32 -> [INFO] IR distance=15.3 cm
2026-10-04 20:33:10,538 INFO ubuntu-esp32-camera: Sent READY to ESP32
2026-10-04 20:33:10,539 INFO ubuntu-esp32-camera: ESP32 -> [INFO] IR object detected
2026-10-04 20:33:10,541 INFO ubuntu-esp32-camera: ESP32 -> [INFO] Trigger gate state: busy=false objectLatched=false millisSinceLastTrigger=17489 debounceReady=true
2026-10-04 20:33:10,542 INFO ubuntu-esp32-camera: ESP32 -> [INFO] IR sensor triggered, starting cycle for new object
2026-10-04 20:33:10,543 INFO ubuntu-esp32-camera: ESP32 -> [INFO] runCycle started
2026-10-04 20:33:10,544 INFO ubuntu-esp32-camera: ESP32 -> [INFO] Waiting for Ubuntu worker READY over UART
2026-10-04 20:33:11,553 INFO ubuntu-esp32-camera: Sent READY to ESP32
2026-10-04 20:33:12,565 INFO ubuntu-esp32-camera: Sent READY to ESP32
2026-10-04 20:33:13,577 INFO ubuntu-esp32-camera: Sent READY to ESP32
2026-10-04 20:33:14,593 INFO ubuntu-esp32-camera: Sent READY to ESP32
2026-10-04 20:33:15,529 INFO ubuntu-esp32-camera: ESP32 -> [UART_RX_PARTIAL]
2026-10-04 20:33:15,542 INFO ubuntu-esp32-camera: Sent READY to ESP32
2026-10-04 20:33:15,543 INFO ubuntu-esp32-camera: ESP32 -> [ERROR] Timed out waiting for Ubuntu worker READY
2026-10-04 20:33:15,543 INFO ubuntu-esp32-camera: ESP32 -> ERROR Ubuntu worker not READY
2026-10-04 20:33:15,543 INFO ubuntu-esp32-camera: ESP32 -> [INFO] IR distance=14.0 cm
2026-10-04 20:33:16,557 INFO ubuntu-esp32-camera: Sent READY to ESP32
2026-10-04 20:33:17,569 INFO ubuntu-esp32-camera: Sent READY to ESP32
2026-10-04 20:33:18,581 INFO ubuntu-esp32-camera: Sent READY to ESP32
2026-10-04 20:33:19,593 INFO ubuntu-esp32-camera: Sent READY to ESP32
2026-10-04 20:33:20,605 INFO ubuntu-esp32-camera: Sent READY to ESP32
2026-10-04 20:33:21,622 INFO ubuntu-esp32-camera: Sent READY to ESP32

请帮我检查， 是不是 因为 esp32_waste_sorter 中 IR distance sensor 回传的距离 不是纯数字， 导致python 无法识别,  IR distance sensor 使用可以參考F:\python_code\yolo_test\ubuntu_esp32_camera\esp32_uart_ir_monitor_test\esp32_uart_ir_monitor_test.ino, 你可以聯網搜索 Sharp 2Y0A21 IR Distance Sensor 的相關資料