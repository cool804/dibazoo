"""第八組 手勢控制器：共用設定（只有成員 C 能改，改完重新傳到群組）"""

# ---------- MQTT Broker ----------
BROKER_HOST = "localhost"   # 開發與 Demo 一律連本機 Mosquitto
BROKER_PORT = 1883

# ---------- MQTT 主題 ----------
TOPIC_GESTURE = "group8/gesture"      # 辨識端 → 控制端  {"gesture":"ONE","conf":0.93}
TOPIC_CMD_LED = "group8/cmd/led"      # TOGGLE / OFF
TOPIC_CMD_RELAY = "group8/cmd/relay"  # TOGGLE / OFF
TOPIC_CMD_BUZZER = "group8/cmd/buzzer"  # BEEP / BEEP2
TOPIC_CMD_ALL = "group8/cmd/#"
TOPIC_ENV = "group8/env"              # 控制端 → 外部  {"temp":25.3,"hum":61.2}，每 10 秒
TOPIC_STATUS = "group8/status"        # 控制端 → 外部  {"led":"ON","relay":"OFF"}，retain
TOPIC_GESTURE_LIVE = "group8/gesture/live"   # 辨識端 → 顯示，每 0.3 秒，不觸發動作
# ---------- 手勢名稱（三人統一） ----------
GESTURES = ["ONE", "TWO", "OPEN", "FIST", "NONE"]

# 手勢 → 要發佈的指令（主題, 內容）
GESTURE_ACTIONS = {
    "ONE":  [(TOPIC_CMD_LED, "TOGGLE"), (TOPIC_CMD_BUZZER, "BEEP")],
    "TWO":  [(TOPIC_CMD_RELAY, "TOGGLE"), (TOPIC_CMD_BUZZER, "BEEP")],
    "OPEN": [(TOPIC_CMD_BUZZER, "BEEP")],   # OLED 顯示溫濕度，由 display 依 gesture 處理
    "FIST": [(TOPIC_CMD_LED, "OFF"), (TOPIC_CMD_RELAY, "OFF"), (TOPIC_CMD_BUZZER, "BEEP2")],
    "NONE": [],
}

# ---------- 辨識參數 ----------
CONF_THRESHOLD = 0.80   # 低於此值 LCD 顯示 Uncertain
HOLD_SEC = 1.0          # 同一手勢維持多久才觸發
COOLDOWN_SEC = 2.0      # 觸發後冷卻時間
ENV_INTERVAL_SEC = 10   # 溫濕度發佈間隔
LIVE_INTERVAL_SEC = 0.3   # live 主題發送間隔
# ---------- GPIO 腳位（BCM 編號） ----------
PIN_DHT22 = 4
PIN_LED = 17
PIN_BUZZER = 27
PIN_RELAY = 22
RELAY_ACTIVE_HIGH = False  # 2026-12-01 實測：低電位觸發（送高電位時綠燈仍亮）

# ---------- I2C ----------
I2C_BUS = 1
LCD_ADDR = 0x27
OLED_ADDR = 0x3C


def make_client(client_id=""):
    """建立 paho-mqtt Client，同時相容 1.x 與 2.x 版本。"""
    import paho.mqtt.client as mqtt
    try:
        return mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=client_id)
    except AttributeError:  # paho-mqtt 1.x
        return mqtt.Client(client_id=client_id)
