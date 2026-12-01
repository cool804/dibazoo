# 辨識端 gesture_node.py（成員 A）

用 Pi 相機辨識四種手勢，透過 MQTT 發出指令給控制端 `device_node.py`。

## 運作方式

1. Picamera2 擷取 640×480 畫面，裁切中央 360×360 的**綠框**
2. 用 LiteRT 執行 MediaPipe 的手部關鍵點模型（`hand_landmarks_detector.tflite`），得到 21 個關鍵點
3. 數伸直的手指（不看拇指）判斷手勢：
   | 手勢 | 判斷 | 送出的指令 |
   | --- | --- | --- |
   | `ONE` | 只有食指伸直 | `cmd/led TOGGLE`、`cmd/buzzer BEEP` |
   | `TWO` | 食指＋中指 | `cmd/relay TOGGLE`、`cmd/buzzer BEEP` |
   | `OPEN` | 四指都伸直 | `cmd/buzzer BEEP`（OLED 顯示溫濕度由控制端處理） |
   | `FIST` | 四指都彎曲 | `cmd/led OFF`、`cmd/relay OFF`、`cmd/buzzer BEEP2` |
   | `NONE` | 沒有手或其他手勢 | 不送 |
4. 防誤觸：同一手勢維持 `HOLD_SEC`（1 秒）才觸發，觸發後冷卻 `COOLDOWN_SEC`（2 秒），要換手勢或放下手才會再觸發
5. 每次觸發都會先發 `group8/gesture`（`{"gesture":"ONE","conf":0.99,"ts":...}`），再發對應的 `group8/cmd/*`
6. 給 LCD 的即時狀態：不管有沒有觸發，每 `LIVE_INTERVAL_SEC`（0.3 秒）發一次 `group8/gesture/live`（`{"gesture":"ONE","conf":0.92}`，沒手時 `{"gesture":"NONE","conf":0}`）。只負責顯示，控制端不要訂閱它來做動作

為什麼不用 `mediapipe` 套件：PyPI 上的 aarch64 版本用到 Pi 4 CPU 沒有的 AES 指令，執行時會 `Illegal instruction`。
NCS2 加速棒也不需要：OpenVINO 2022.3 讀不了 TFLite，而且 CPU 已經有約 18 FPS。

## 安裝與執行

```bash
bash setup_gesture.sh                         # 第一次：裝套件、下載模型
.venv-a/bin/python gesture_node.py --no-mqtt  # 只看辨識，不送 MQTT
.venv-a/bin/python gesture_node.py            # 正常模式，連 localhost:1883
```

網頁預覽：`http://<樹莓派IP>:5000`。手放進畫面中央綠框、掌心朝鏡頭、手掌約佔框的一半到三分之二。
畫面左下角顯示 FPS 與相機、模型各花幾毫秒；右上進度條滿了才會送出指令。

監看 MQTT：`mosquitto_sub -t 'group8/#' -v`

## 設定

優先讀取 `config.py`（成員 C 維護），沒有的欄位用程式內預設值：
`BROKER_HOST`、`BROKER_PORT`、`TOPIC_GESTURE`、`TOPIC_CMD_LED`、`TOPIC_CMD_RELAY`、`TOPIC_CMD_BUZZER`、
`TOPIC_GESTURE_LIVE`、`LIVE_INTERVAL_SEC`、`TOPIC_CMD_SLIDE`、`TOPIC_MODE`、`MODE_HOLD_SEC`、`SLIDE_ACTIONS`、
`HOLD_SEC`、`COOLDOWN_SEC`、`MIN_CONF`、`WEB_PORT`、`GESTURE_ACTIONS`（手勢 → `[(主題, 內容), ...]`）

註：`conf` 是模型判斷「畫面裡有手」的機率。低於 `MIN_CONF`（0.6）就當作沒手、送 `NONE`，所以 LCD 只有在 0.6～0.8 之間才會顯示 Uncertain。

## 簡報模式（用手勢翻頁）

握拳維持 `MODE_HOLD_SEC`（3 秒）在兩種模式間切換，網頁預覽左上角顯示 `MODE: DEVICE` / `MODE: SLIDE`：

| 模式 | ONE | TWO | OPEN | FIST |
| --- | --- | --- | --- | --- |
| DEVICE（開機預設） | LED | 繼電器 | 嗶一聲 | 全關；維持 3 秒 → SLIDE |
| SLIDE | `group8/cmd/slide NEXT` | `group8/cmd/slide PREV` | 不動作 | 維持 3 秒 → DEVICE |

- 切到 SLIDE 嗶一聲、切回 DEVICE 嗶兩聲；目前模式發佈在 `group8/mode`（retain）
- 從 DEVICE 握拳時，第 1 秒會先觸發原本的「全關」，第 3 秒才切換

**筆電（播放簡報的那台）**：
```bash
pip install paho-mqtt pynput
python slide_controller.py --host <樹莓派IP>
```
收到 NEXT／PREV 就按鍵盤 → ／ ←。簡報要在**播放（全螢幕）模式**且視窗在最前面；Mac 第一次要在「隱私權與安全性 → 輔助使用」允許終端機。

**樹莓派**：Mosquitto 預設只接受本機連線，要讓筆電連進來（筆電與 Pi 要在同一個網路）：
```bash
echo -e "listener 1883 0.0.0.0\nallow_anonymous true" | sudo tee /etc/mosquitto/conf.d/lan.conf
sudo systemctl restart mosquitto
```

## 測試紀錄（成員 A 的樹莓派，2026-12-01）

- 速度：約 17.8 FPS（相機 13 ms、模型 43 ms）
- MQTT：四種手勢的 `group8/gesture` 與 `group8/cmd/*` 都在 `mosquitto_sub` 正確收到
- 準確率：ONE 26/26；TWO、OPEN、FIST 已測試通過（次數待補）

`models/` 與 `.venv-a/` 由 `setup_gesture.sh` 產生，不需要上傳到 GitHub。
