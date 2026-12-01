"""
device_node.py — 第八組手勢控制器：控制端（成員 B 負責）

訂閱：
    group8/cmd/led      TOGGLE / OFF（也接受 ON）
    group8/cmd/relay    TOGGLE / OFF（也接受 ON）
    group8/cmd/buzzer   BEEP / BEEP2
    group8/gesture/live {"gesture":"ONE","conf":0.92}，每 0.3 秒  → 只更新 LCD（即時手勢／Uncertain／Waiting...）
    group8/gesture      {"gesture":"ONE","conf":0.93}，觸發時   → OPEN 時 OLED 顯示溫濕度
發佈：
    group8/env          {"temp":25.3,"hum":61.2}，每 10 秒
    group8/status       {"led":"ON","relay":"OFF"}，狀態改變時發佈（retain）

執行：
    python3 device_node.py           # 樹莓派實機
    python3 device_node.py --mock    # 沒有硬體（例如在筆電上）時用模擬腳位與假溫濕度
測試：搭配成員 C 的 mock_gesture.py，或
    mosquitto_pub -t group8/cmd/led -m TOGGLE
"""

import argparse
import json
import random
import signal
import threading
import time

import paho.mqtt.client as mqtt

from display import CONF_THRESHOLD, Display

try:
    import config  # 由成員 C 維護
except ImportError:
    config = None


def cfg(name, default):
    return getattr(config, name, default) if config else default


# ---------- 參數（以 config.py 為準，這裡只是預設值） ----------
BROKER_HOST = cfg("BROKER_HOST", "localhost")
BROKER_PORT = cfg("BROKER_PORT", 1883)

TOPIC_GESTURE = cfg("TOPIC_GESTURE", "group8/gesture")
TOPIC_GESTURE_LIVE = cfg("TOPIC_GESTURE_LIVE", "group8/gesture/live")
TOPIC_CMD_LED = cfg("TOPIC_CMD_LED", "group8/cmd/led")
TOPIC_CMD_RELAY = cfg("TOPIC_CMD_RELAY", "group8/cmd/relay")
TOPIC_CMD_BUZZER = cfg("TOPIC_CMD_BUZZER", "group8/cmd/buzzer")
TOPIC_ENV = cfg("TOPIC_ENV", "group8/env")
TOPIC_STATUS = cfg("TOPIC_STATUS", "group8/status")

PIN_DHT = cfg("PIN_DHT22", 4)
PIN_LED = cfg("PIN_LED", 17)
PIN_BUZZER = cfg("PIN_BUZZER", 27)
PIN_RELAY = cfg("PIN_RELAY", 22)

# 繼電器觸發方式以 config.py 的 RELAY_ACTIVE_HIGH 為準：
#   True  = GPIO 高電位時吸合（高電位觸發）
#   False = GPIO 低電位時吸合（低電位觸發，SRD-05VDC 模組常見）
# 實測（2026-12-01）：本組模組為低電位觸發 → False
RELAY_ACTIVE_HIGH = cfg("RELAY_ACTIVE_HIGH", False)

ENV_INTERVAL = cfg("ENV_INTERVAL_SEC", 10)  # 秒
DHT_RETRIES = 5
# 超過這麼久沒收到 live 訊息（例如辨識端沒在跑），LCD 改回 Waiting...
LIVE_TIMEOUT = max(3.0, cfg("LIVE_INTERVAL_SEC", 0.3) * 10)


# ---------- 溫濕度感測器 ----------
class DHT22Sensor:
    def __init__(self, pin, mock=False):
        self.mock = mock
        self.dev = None
        if mock:
            return
        try:
            import adafruit_dht
            import board

            self.dev = adafruit_dht.DHT22(getattr(board, f"D{pin}"), use_pulseio=False)
        except Exception as e:
            print(f"[dht22] 初始化失敗，溫濕度將無法讀取：{e}")

    def read(self):
        """回傳 (temp, hum)；讀不到回傳 (None, None)。DHT22 偶爾讀失敗是正常的，會重試幾次。"""
        if self.mock:
            return round(random.uniform(24, 27), 1), round(random.uniform(55, 65), 1)
        if self.dev is None:
            return None, None
        for _ in range(DHT_RETRIES):
            try:
                t, h = self.dev.temperature, self.dev.humidity
                if t is not None and h is not None:
                    return round(t, 1), round(h, 1)
            except RuntimeError:
                pass  # checksum 錯誤等，稍等再試
            except Exception as e:
                print(f"[dht22] 讀取錯誤：{e}")
                break
            time.sleep(2.0)  # DHT22 兩次讀取至少間隔 2 秒
        return None, None

    def close(self):
        if self.dev is not None:
            try:
                self.dev.exit()
            except Exception:
                pass


# ---------- 繼電器 ----------
class LowTriggerRelay:
    """低電位觸發的繼電器模組（5V 供電）。

    樹莓派的高電位只有 3.3V，關不掉 5V 供電的低電位觸發模組（實測：送高電位時綠燈仍然亮）。
    所以「開」= 腳位輸出低電位，「關」= 腳位切成輸入（放開），讓模組自己拉高。
    介面和 gpiozero.OutputDevice 相同：on() / off() / toggle() / is_active / close()。
    """

    def __init__(self, pin):
        from gpiozero import Device

        self._pin = Device.pin_factory.pin(pin)
        self._active = False
        self.off()

    def on(self):
        self._pin.function = "output"
        self._pin.state = 0
        self._active = True

    def off(self):
        self._pin.function = "input"
        self._pin.pull = "floating"
        self._active = False

    def toggle(self):
        self.off() if self._active else self.on()

    @property
    def is_active(self):
        return self._active

    def close(self):
        self.off()
        self._pin.close()


def make_relay(pin, active_high):
    if active_high:
        from gpiozero import OutputDevice

        return OutputDevice(pin, active_high=True, initial_value=False)
    return LowTriggerRelay(pin)


# ---------- 控制端主體 ----------
class DeviceNode:
    def __init__(self, mock=False):
        if mock:
            from gpiozero import Device
            from gpiozero.pins.mock import MockFactory

            Device.pin_factory = MockFactory()

        from gpiozero import LED, Buzzer

        self.led = LED(PIN_LED)
        self.buzzer = Buzzer(PIN_BUZZER)
        self.relay = make_relay(PIN_RELAY, RELAY_ACTIVE_HIGH)  # LED 先建立，pin_factory 才會就緒
        self.dht = DHT22Sensor(PIN_DHT, mock=mock)
        self.display = Display(mock=mock)

        self._state_lock = threading.Lock()
        self._dht_lock = threading.Lock()
        self._stop = threading.Event()
        self._last_status = None
        self._last_live = 0.0  # 最後一次收到 live 訊息
        self._last_lcd = 0.0   # 最後一次用手勢更新 LCD（live 或觸發）

        self.client = self._make_client()
        self.client.on_connect = self._on_connect
        self.client.on_disconnect = self._on_disconnect
        self.client.on_message = self._on_message
        self.client.message_callback_add(TOPIC_CMD_LED, self._on_led)
        self.client.message_callback_add(TOPIC_CMD_RELAY, self._on_relay)
        self.client.message_callback_add(TOPIC_CMD_BUZZER, self._on_buzzer)
        self.client.message_callback_add(TOPIC_GESTURE, self._on_gesture)
        self.client.message_callback_add(TOPIC_GESTURE_LIVE, self._on_gesture_live)
        self.client.reconnect_delay_set(min_delay=1, max_delay=10)

    @staticmethod
    def _make_client():
        cid = f"group8-device-{random.randint(0, 9999)}"
        try:  # paho-mqtt 2.x
            return mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=cid)
        except AttributeError:  # paho-mqtt 1.x
            return mqtt.Client(client_id=cid)

    # ----- MQTT 連線 -----
    def _on_connect(self, client, userdata, flags, rc, properties=None):
        if rc != 0:
            print(f"[mqtt] 連線失敗 rc={rc}")
            return
        print(f"[mqtt] 已連上 {BROKER_HOST}:{BROKER_PORT}")
        # 每次（重新）連線都要重新訂閱
        for t in (TOPIC_CMD_LED, TOPIC_CMD_RELAY, TOPIC_CMD_BUZZER, TOPIC_GESTURE):
            client.subscribe(t, qos=1)
        client.subscribe(TOPIC_GESTURE_LIVE, qos=0)  # 每 0.3 秒一筆，掉一筆沒關係
        self._last_status = None
        self.publish_status()

    def _on_disconnect(self, client, userdata, *args):
        print("[mqtt] 連線中斷，自動重連中…")

    def _on_message(self, client, userdata, msg):
        print(f"[mqtt] 未處理的主題 {msg.topic}: {msg.payload!r}")

    # ----- 指令處理 -----
    @staticmethod
    def _cmd(msg):
        return msg.payload.decode("utf-8", "ignore").strip().upper()

    def _apply_switch(self, dev, name, cmd):
        with self._state_lock:
            if cmd == "TOGGLE":
                dev.toggle()
            elif cmd == "OFF":
                dev.off()
            elif cmd == "ON":
                dev.on()
            else:
                print(f"[{name}] 未知指令：{cmd}")
                return
        print(f"[{name}] {cmd} -> {'ON' if dev.is_active else 'OFF'}")
        self.publish_status()

    def _on_led(self, client, userdata, msg):
        self._apply_switch(self.led, "led", self._cmd(msg))

    def _on_relay(self, client, userdata, msg):
        self._apply_switch(self.relay, "relay", self._cmd(msg))

    def _on_buzzer(self, client, userdata, msg):
        cmd = self._cmd(msg)
        n = {"BEEP": 1, "BEEP2": 2}.get(cmd)
        if n is None:
            print(f"[buzzer] 未知指令：{cmd}")
            return
        print(f"[buzzer] {cmd}")
        # background=True：不卡住 MQTT 執行緒
        self.buzzer.beep(on_time=0.12, off_time=0.12, n=n, background=True)

    @staticmethod
    def _parse_gesture(msg):
        """解析 {"gesture":"ONE","conf":0.93}；格式錯誤回傳 None。"""
        try:
            data = json.loads(msg.payload.decode("utf-8"))
            gesture = str(data.get("gesture", "NONE")).upper()
            conf = data.get("conf")
            conf = float(conf) if conf is not None else None
            return gesture, conf
        except (ValueError, TypeError, AttributeError) as e:
            print(f"[gesture] 格式錯誤 {msg.topic} {msg.payload!r}：{e}")
            return None

    def _on_gesture_live(self, client, userdata, msg):
        """即時辨識結果：只更新 LCD，不觸發任何動作。"""
        parsed = self._parse_gesture(msg)
        if parsed is None:
            return
        self._last_live = self._last_lcd = time.monotonic()
        self.display.show_gesture(*parsed)

    def _on_gesture(self, client, userdata, msg):
        """手勢觸發（維持 1 秒後才送）。"""
        parsed = self._parse_gesture(msg)
        if parsed is None:
            return
        gesture, conf = parsed
        if not self._live_active():
            # 辨識端還沒送 live 時，至少用觸發結果更新 LCD
            self._last_lcd = time.monotonic()
            self.display.show_gesture(gesture, conf)
        if gesture == "OPEN" and (conf is None or conf >= CONF_THRESHOLD):
            # 張開：在 OLED 顯示目前溫濕度（另開執行緒讀，不卡 MQTT）
            self.display.show_env_big()
            threading.Thread(target=self.read_and_publish_env, daemon=True).start()

    def _live_active(self):
        return time.monotonic() - self._last_live < LIVE_TIMEOUT

    # ----- 發佈 -----
    def publish_status(self):
        status = {
            "led": "ON" if self.led.is_active else "OFF",
            "relay": "ON" if self.relay.is_active else "OFF",
        }
        self.display.update_status(status["led"], status["relay"])
        if status == self._last_status:
            return
        self._last_status = status
        self.client.publish(TOPIC_STATUS, json.dumps(status), qos=1, retain=True)
        print(f"[status] {status}")

    def read_and_publish_env(self):
        if not self._dht_lock.acquire(blocking=False):
            return  # 已經有人在讀
        try:
            temp, hum = self.dht.read()
        finally:
            self._dht_lock.release()
        if temp is None:
            print("[env] DHT22 讀取失敗，這次略過")
            return
        self.display.update_env(temp, hum)
        self.client.publish(TOPIC_ENV, json.dumps({"temp": temp, "hum": hum}), qos=0)
        print(f"[env] temp={temp} hum={hum}")

    def _env_loop(self):
        while not self._stop.is_set():
            start = time.monotonic()
            self.read_and_publish_env()
            # 每秒檢查一次，讓 OLED 大字畫面過期後回到一般畫面
            while not self._stop.is_set() and time.monotonic() - start < ENV_INTERVAL:
                self._stop.wait(1)
                self.display.refresh_oled()

    # ----- 主流程 -----
    def run(self):
        self.display.show_gesture("NONE")
        self.display.refresh_oled()
        self.client.connect_async(BROKER_HOST, BROKER_PORT, keepalive=30)
        self.client.loop_start()
        env_thread = threading.Thread(target=self._env_loop, daemon=True)
        env_thread.start()
        print("[device] 控制端啟動，Ctrl+C 結束")
        try:
            while not self._stop.is_set():
                self._stop.wait(1)
                if time.monotonic() - self._last_lcd > LIVE_TIMEOUT:
                    self.display.show_gesture("NONE")  # 收不到即時結果就顯示 Waiting...
        finally:
            self.shutdown()

    def stop(self, *_):
        self._stop.set()

    def shutdown(self):
        print("[device] 關閉中：關掉所有輸出")
        self._stop.set()
        self.led.off()
        self.relay.off()
        self.buzzer.off()
        try:
            self.publish_status()
            time.sleep(0.3)  # 讓最後的狀態送出去
        except Exception:
            pass
        self.client.loop_stop()
        self.client.disconnect()
        self.dht.close()
        self.display.close()
        for d in (self.led, self.relay, self.buzzer):
            d.close()


def main():
    parser = argparse.ArgumentParser(description="第八組手勢控制器 控制端")
    parser.add_argument("--mock", action="store_true", help="沒有硬體時使用模擬腳位與假溫濕度")
    args = parser.parse_args()

    node = DeviceNode(mock=args.mock)
    signal.signal(signal.SIGINT, node.stop)
    signal.signal(signal.SIGTERM, node.stop)  # systemd 停止服務時也能正常關閉
    node.run()


if __name__ == "__main__":
    main()
