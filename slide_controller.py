"""
slide_controller.py — 第八組：用手勢翻簡報＋雷射筆（在「播放簡報的筆電」上執行）

收到 group8/cmd/slide：
    NEXT → 按鍵盤 →（下一頁）
    PREV → 按鍵盤 ←（上一頁）
收到 group8/pointer（簡報模式比 ONE）：
    {"x":0~1,"y":0~1} → 螢幕最上層顯示紅點，跟著食指移動
    {"hide":true}     → 紅點消失
紅點是本程式自己畫的透明視窗，PowerPoint、Google 簡報、PDF 都能用。

安裝（筆電，只要一次）：
    python -m pip install paho-mqtt pynput
執行：
    python slide_controller.py --host <樹莓派IP>        例如 --host 172.20.10.2
    python slide_controller.py --host 172.20.10.2 --no-pointer   （不要紅點，只翻頁）
然後點一下簡報視窗、開始全螢幕播放（按鍵會送到目前在最前面的視窗）。
投影時建議用「同步顯示（複製）」，紅點才會出現在投影畫面上。

樹莓派上的 Mosquitto 要允許其他電腦連線（見 GESTURE_README.md「簡報模式」）。
"""

import argparse
import json
import sys
import threading
import time

import paho.mqtt.client as mqtt
from pynput.keyboard import Controller, Key

TOPIC_CMD_SLIDE = "group8/cmd/slide"
TOPIC_MODE = "group8/mode"
TOPIC_POINTER = "group8/pointer"

keyboard = Controller()
KEYS = {"NEXT": Key.right, "PREV": Key.left}


class PointerState:
    """MQTT 執行緒寫入目標位置，畫面執行緒讀出平滑後的位置。"""

    def __init__(self, smooth=0.35, timeout=0.6):
        self.smooth, self.timeout = smooth, timeout
        self.lock = threading.Lock()
        self.target = None          # (x, y) 0~1
        self.pos = None             # 平滑後的位置
        self.last = 0.0

    def set(self, payload):
        with self.lock:
            if payload.get("hide"):
                self.target = None
            else:
                self.target = (float(payload["x"]), float(payload["y"]))
                self.last = time.monotonic()

    def step(self):
        """每次重畫呼叫一次；回傳要畫的位置（0~1）或 None。"""
        with self.lock:
            target = self.target
            if target and time.monotonic() - self.last > self.timeout:   # 太久沒收到（斷線）就隱藏
                self.target = target = None
        if target is None:
            self.pos = None
            return None
        if self.pos is None:
            self.pos = target
        else:
            a = self.smooth
            self.pos = (self.pos[0] + (target[0] - self.pos[0]) * a,
                        self.pos[1] + (target[1] - self.pos[1]) * a)
        return self.pos


class LaserOverlay:
    """全螢幕、透明、最上層、滑鼠點得穿、不搶焦點的視窗，上面只畫一個紅點。"""

    KEY = "#ff00fe"   # 當作透明色的顏色

    def __init__(self, state, radius=14):
        import tkinter as tk

        self.state, self.radius = state, radius
        self.root = tk.Tk()
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.w, self.h = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        self.root.geometry(f"{self.w}x{self.h}+0+0")
        if sys.platform == "win32":
            self.root.configure(bg=self.KEY)
            self.root.attributes("-transparentcolor", self.KEY)
            bg = self.KEY
        else:   # macOS
            self.root.attributes("-transparent", True)
            self.root.configure(bg="systemTransparent")
            bg = "systemTransparent"
        self.canvas = tk.Canvas(self.root, width=self.w, height=self.h, bg=bg, highlightthickness=0)
        self.canvas.pack()
        r = radius
        self.glow = self.canvas.create_oval(0, 0, 0, 0, fill="#ff6060", outline="", state="hidden")
        self.dot = self.canvas.create_oval(0, 0, 0, 0, fill="#ff0000", outline="#ffffff", width=2, state="hidden")
        self.root.update_idletasks()
        self._click_through()
        self.root.after(16, self.tick)

    def _click_through(self):
        if sys.platform != "win32":
            return
        import ctypes

        GWL_EXSTYLE = -20
        WS_EX_LAYERED, WS_EX_TRANSPARENT = 0x00080000, 0x00000020
        WS_EX_TOOLWINDOW, WS_EX_NOACTIVATE = 0x00000080, 0x08000000
        user32 = ctypes.windll.user32
        hwnd = user32.GetParent(self.root.winfo_id())
        style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        user32.SetWindowLongW(hwnd, GWL_EXSTYLE,
                              style | WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE)

    def tick(self):
        pos = self.state.step()
        if pos is None:
            self.canvas.itemconfigure(self.dot, state="hidden")
            self.canvas.itemconfigure(self.glow, state="hidden")
        else:
            x, y, r = pos[0] * self.w, pos[1] * self.h, self.radius
            self.canvas.coords(self.glow, x - r * 1.8, y - r * 1.8, x + r * 1.8, y + r * 1.8)
            self.canvas.coords(self.dot, x - r, y - r, x + r, y + r)
            self.canvas.itemconfigure(self.dot, state="normal")
            self.canvas.itemconfigure(self.glow, state="normal")
        self.root.after(16, self.tick)   # 約 60 Hz 重畫，平滑移動

    def run(self):
        self.root.mainloop()


def make_handlers(pointer_state):
    def on_connect(client, userdata, flags, reason_code, properties):
        if reason_code == 0:
            print(f"[MQTT] 已連線 {userdata}，等待翻頁指令…（Ctrl+C 結束）")
            client.subscribe([(TOPIC_CMD_SLIDE, 1), (TOPIC_MODE, 1), (TOPIC_POINTER, 0)])
        else:
            print(f"[MQTT] 連線失敗：{reason_code}")

    def on_message(client, userdata, msg):
        payload = msg.payload.decode(errors="ignore").strip()
        if msg.topic == TOPIC_POINTER:
            if pointer_state is not None:
                try:
                    pointer_state.set(json.loads(payload))
                except (ValueError, KeyError, TypeError):
                    pass
            return
        if msg.topic == TOPIC_MODE:
            try:
                mode = json.loads(payload).get("mode")
            except ValueError:
                mode = payload
            print(f"[模式] {'簡報模式：TWO＝下一頁、OPEN＝上一頁、ONE＝雷射筆' if mode == 'SLIDE' else '控制硬體模式（不翻頁）'}")
            if mode != "SLIDE" and pointer_state is not None:
                pointer_state.set({"hide": True})
            return
        key = KEYS.get(payload.upper())
        if key is None:
            print(f"[slide] 未知指令：{payload}")
            return
        keyboard.press(key)
        keyboard.release(key)
        print(f"[slide] {time.strftime('%H:%M:%S')}  {'下一頁 →' if payload.upper() == 'NEXT' else '← 上一頁'}")

    return on_connect, on_message


def main():
    parser = argparse.ArgumentParser(description="第八組 手勢翻頁＋雷射筆（筆電端）")
    parser.add_argument("--host", required=True, help="樹莓派的 IP（MQTT broker）")
    parser.add_argument("--port", type=int, default=1883)
    parser.add_argument("--no-pointer", action="store_true", help="不顯示雷射筆紅點，只翻頁")
    args = parser.parse_args()

    pointer_state = None if args.no_pointer else PointerState()
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="group8-slide", userdata=f"{args.host}:{args.port}")
    client.on_connect, client.on_message = make_handlers(pointer_state)
    client.reconnect_delay_set(1, 10)
    print(f"[MQTT] 連線到 {args.host}:{args.port} …")
    client.connect(args.host, args.port, keepalive=30)

    if pointer_state is None:
        try:
            client.loop_forever()
        except KeyboardInterrupt:
            pass
        finally:
            client.disconnect()
        return

    client.loop_start()
    try:
        overlay = LaserOverlay(pointer_state)
    except Exception as e:   # 沒有 tkinter 或畫面環境時，退回只翻頁
        print(f"[雷射筆] 無法建立紅點視窗（{e}），只提供翻頁功能")
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            pass
    else:
        print("[雷射筆] 已啟用：簡報模式比 ONE，螢幕上會出現紅點（關閉：在這個視窗按 Ctrl+C）")
        try:
            overlay.run()
        except KeyboardInterrupt:
            pass
    finally:
        client.loop_stop()
        client.disconnect()


if __name__ == "__main__":
    main()
