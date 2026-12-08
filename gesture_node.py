"""第八組 手勢控制器：辨識端（成員 A）— LiteRT 版
Pi 相機 → 綠框裁切 → 手部關鍵點模型（LiteRT）→ 數手指判斷手勢 → 防誤觸 → MQTT
網頁預覽：http://<樹莓派IP>:5000
用法：python gesture_node.py [--no-mqtt]
"""
import argparse
import json
import threading
import time
from pathlib import Path

import cv2
import numpy as np
from flask import Flask, Response

try:
    import config as _cfg
except ImportError:
    _cfg = None


def cfg(name, default):
    return getattr(_cfg, name, default) if _cfg else default


BROKER_HOST = cfg("BROKER_HOST", "localhost")
BROKER_PORT = cfg("BROKER_PORT", 1883)
TOPIC_GESTURE = cfg("TOPIC_GESTURE", "group8/gesture")
TOPIC_CMD_LED = cfg("TOPIC_CMD_LED", "group8/cmd/led")
TOPIC_CMD_RELAY = cfg("TOPIC_CMD_RELAY", "group8/cmd/relay")
TOPIC_CMD_BUZZER = cfg("TOPIC_CMD_BUZZER", "group8/cmd/buzzer")
HOLD_SEC = cfg("HOLD_SEC", 1.0)
COOLDOWN_SEC = cfg("COOLDOWN_SEC", 2.0)
MIN_CONF = cfg("MIN_CONF", 0.6)
WEB_PORT = cfg("WEB_PORT", 5000)
TOPIC_GESTURE_LIVE = cfg("TOPIC_GESTURE_LIVE", "group8/gesture/live")
LIVE_INTERVAL_SEC = cfg("LIVE_INTERVAL_SEC", 0.3)
TOPIC_CMD_SLIDE = cfg("TOPIC_CMD_SLIDE", "group8/cmd/slide")   # 筆電的 slide_controller.py 訂閱
TOPIC_MODE = cfg("TOPIC_MODE", "group8/mode")                  # {"mode":"DEVICE"|"SLIDE"}，retain
MODE_HOLD_SEC = cfg("MODE_HOLD_SEC", 3.0)                       # 握拳維持幾秒切換模式
POINTER_MIRROR = cfg("POINTER_MIRROR", False)    # 雷射筆左右相反時改成 True
TOPIC_POINTER = cfg("TOPIC_POINTER", "group8/pointer")  # 雷射筆：{"x":0~1,"y":0~1} 或 {"hide":true}
POINTER_INTERVAL_SEC = cfg("POINTER_INTERVAL_SEC", 0.05)  # 每一格都送（約每秒 18 次）
POINTER_X_RANGE = cfg("POINTER_X_RANGE", (0.12, 0.88))  # 指尖在綠框左右的這段範圍 → 螢幕最左到最右
POINTER_Y_RANGE = cfg("POINTER_Y_RANGE", (0.10, 0.40))  # 只用綠框上半部、範圍小＝上下靈敏 → 螢幕最上到最下（手往下伸會跑出綠框、偵測不到）

MODEL_PATH = Path(__file__).resolve().parent / "models" / "hand_landmarks_detector.tflite"
FRAME_W, FRAME_H = 640, 480
ROI = 360                                  # 綠框邊長（像素），手要放在框內
ROI_X, ROI_Y = (FRAME_W - ROI) // 2, (FRAME_H - ROI) // 2
INPUT = 224                                # 模型輸入大小

# 手勢 → 要發出的指令 [(主題, 內容), ...]；C 的 config.py 有 GESTURE_ACTIONS 時以它為準
ACTIONS = cfg("GESTURE_ACTIONS", {
    "ONE": [(TOPIC_CMD_LED, "TOGGLE"), (TOPIC_CMD_BUZZER, "BEEP")],
    "TWO": [(TOPIC_CMD_RELAY, "TOGGLE"), (TOPIC_CMD_BUZZER, "BEEP")],
    "OPEN": [(TOPIC_CMD_BUZZER, "BEEP")],
    "FIST": [(TOPIC_CMD_LED, "OFF"), (TOPIC_CMD_RELAY, "OFF"), (TOPIC_CMD_BUZZER, "BEEP2")],
})

# 簡報模式下的手勢 → 指令（握拳維持 MODE_HOLD_SEC 秒在兩種模式間切換）
SLIDE_ACTIONS = cfg("SLIDE_ACTIONS", {
    "TWO": [(TOPIC_CMD_SLIDE, "NEXT")],
    "OPEN": [(TOPIC_CMD_SLIDE, "PREV")],
})   # ONE 在簡報模式是雷射筆；FIST 握 3 秒切回控制硬體模式

WRIST = 0
FINGERS = {"index": (8, 6), "middle": (12, 10), "ring": (16, 14), "pinky": (20, 18)}


# ---------------- 手勢判斷 ----------------
def extended_fingers(points):
    wx, wy = points[WRIST]
    up = set()
    for name, (tip, pip) in FINGERS.items():
        d_tip = np.hypot(points[tip][0] - wx, points[tip][1] - wy)
        d_pip = np.hypot(points[pip][0] - wx, points[pip][1] - wy)
        if d_tip > d_pip * 1.15:
            up.add(name)
    return up


def classify(points):
    if points is None:
        return "NONE"
    up = extended_fingers(points)
    if up == set():
        return "FIST"
    if up == {"index"}:
        return "ONE"
    if up == {"index", "middle"}:
        return "TWO"
    if up == {"index", "middle", "ring", "pinky"}:
        return "OPEN"
    return "NONE"


class Debouncer:
    """維持 hold 秒才觸發；觸發後冷卻 cooldown 秒；同一手勢要先換成別的才會再觸發。"""

    def __init__(self, hold=HOLD_SEC, cooldown=COOLDOWN_SEC):
        self.hold, self.cooldown = hold, cooldown
        self.current, self.since, self.last_fire, self.armed = "NONE", 0.0, -1e9, True

    def update(self, gesture, now):
        if gesture != self.current:
            self.current, self.since, self.armed = gesture, now, True
            return None
        if gesture == "NONE" or not self.armed:
            return None
        if now - self.since >= self.hold and now - self.last_fire >= self.cooldown:
            self.last_fire, self.armed = now, False
            return gesture
        return None

    def progress(self, now):
        if self.current == "NONE" or not self.armed:
            return 0.0
        return min(1.0, (now - self.since) / self.hold)


class ModeSwitch:
    """握拳維持 hold 秒：控制硬體模式（DEVICE）⇄ 簡報模式（SLIDE）。
    握拳中偶爾一兩格沒辨識到（< grace 秒）不會重新計時；同一次握拳只切換一次。"""

    def __init__(self, hold=MODE_HOLD_SEC, grace=0.3):
        self.hold, self.grace = hold, grace
        self.mode, self.since, self.last_fist, self.done = "DEVICE", None, -1e9, False

    def update(self, gesture, now):
        if gesture == "FIST":
            if self.since is None:
                self.since = now
            self.last_fist = now
            if not self.done and now - self.since >= self.hold:
                self.done = True
                self.mode = "SLIDE" if self.mode == "DEVICE" else "DEVICE"
                return self.mode
        elif now - self.last_fist > self.grace:
            self.since, self.done = None, False
        return None

    def progress(self, now):
        if self.since is None or self.done:
            return 0.0
        return min(1.0, (now - self.since) / self.hold)


class Pointer:
    """簡報模式比 ONE：把食指指尖（第 8 點）換算成螢幕上 0~1 的位置，每 interval 秒送一次；
    手放下或換手勢超過 grace 秒就送 hide。"""

    TIP = 8

    def __init__(self, interval=POINTER_INTERVAL_SEC, x_range=POINTER_X_RANGE, y_range=POINTER_Y_RANGE,
                 mirror=POINTER_MIRROR, grace=0.3):
        self.interval, self.x_range, self.y_range, self.mirror, self.grace = interval, x_range, y_range, mirror, grace
        self.active, self.tip, self.last_one, self.last_send = False, None, -1e9, -1e9

    def to_screen(self, tip):
        def norm(v, start, rng):
            v = ((v - start) / ROI - rng[0]) / (rng[1] - rng[0])
            return min(1.0, max(0.0, v))
        x, y = norm(tip[0], ROI_X, self.x_range), norm(tip[1], ROI_Y, self.y_range)
        if not self.mirror:          # 相機沒鏡像：使用者往自己的左邊指，畫面上是往右
            x = 1.0 - x
        return round(float(x), 4), round(float(y), 4)   # 模型輸出是 numpy float32，要轉成一般小數才能轉 JSON

    def update(self, points, gesture, now):
        if gesture == "ONE" and points:
            self.last_one, self.tip = now, points[self.TIP]
            if now - self.last_send >= self.interval:
                self.last_send, self.active = now, True
                x, y = self.to_screen(self.tip)
                return {"x": x, "y": y}
            return None
        if self.active and now - self.last_one > self.grace:
            return self.hide()
        return None

    def hide(self):
        was = self.active
        self.active, self.tip = False, None
        return {"hide": True} if was else None


# ---------------- 關鍵點模型（LiteRT） ----------------
def to_prob(v):
    """模型輸出若是原始分數就轉成 0~1，已經是機率就不變。"""
    v = float(v)
    return v if 0.0 <= v <= 1.0 else 1.0 / (1.0 + np.exp(-v))


class HandModel:
    def __init__(self, path):
        from ai_edge_litert.interpreter import Interpreter

        if not path.exists():
            raise SystemExit(f"找不到模型 {path}，請先把 hand_landmarker.task 解壓縮到 models/")
        self.it = Interpreter(model_path=str(path), num_threads=4)
        self.it.allocate_tensors()
        self.inp = self.it.get_input_details()[0]["index"]
        out = {d["name"]: d["index"] for d in self.it.get_output_details()}
        self.out_landmarks = out["Identity"]
        self.out_presence = out["Identity_1"]

    def predict(self, roi_bgr):
        """回傳 (21 個在 ROI 像素座標的 (x, y), 有手的機率)。"""
        img = cv2.resize(roi_bgr, (INPUT, INPUT))
        img = cv2.cvtColor(img, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0
        self.it.set_tensor(self.inp, img[None, ...])
        self.it.invoke()
        lm = self.it.get_tensor(self.out_landmarks).reshape(21, 3)
        presence = to_prob(self.it.get_tensor(self.out_presence).ravel()[0])
        scale = roi_bgr.shape[0] / INPUT
        return [(x * scale, y * scale) for x, y, _ in lm], presence


# ---------------- MQTT ----------------
class Publisher:
    def __init__(self, enabled):
        self.client = None
        if not enabled:
            print("[MQTT] 已停用（--no-mqtt）")
            return
        import paho.mqtt.client as mqtt

        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="group8-gesture")
        self.client.on_connect = lambda c, u, f, rc, p: print(f"[MQTT] 已連線 {BROKER_HOST}:{BROKER_PORT}（{rc}）")
        self.client.reconnect_delay_set(1, 10)
        try:
            self.client.connect(BROKER_HOST, BROKER_PORT, keepalive=30)
        except OSError as e:
            print(f"[MQTT] 連不上 {BROKER_HOST}:{BROKER_PORT}：{e}（會自動重試）")
            self.client.connect_async(BROKER_HOST, BROKER_PORT, keepalive=30)
        self.client.loop_start()

    def send(self, topic, payload, quiet=False, qos=1, retain=False):
        if not quiet:
            print(f"[MQTT] {topic} <- {payload}")
        if self.client:
            self.client.publish(topic, payload, qos=qos, retain=retain)

    def close(self):
        if self.client:
            self.client.loop_stop()
            self.client.disconnect()


# ---------------- 主流程 ----------------
class GestureNode:
    def __init__(self, use_mqtt):
        self.pub = Publisher(use_mqtt)
        self.debouncer = Debouncer()
        self.mode = ModeSwitch()
        self.pointer = Pointer()
        self.lock = threading.Lock()
        self.jpeg = None
        self.running = True

    def start(self):
        threading.Thread(target=self.loop, daemon=True).start()

    def loop(self):
        from picamera2 import Picamera2

        model = HandModel(MODEL_PATH)
        camera = Picamera2()
        camera.configure(camera.create_preview_configuration(main={"size": (FRAME_W, FRAME_H), "format": "RGB888"}, queue=False, buffer_count=2))
        camera.start()
        time.sleep(1)
        print(f"[相機] 已啟動，開啟 http://<樹莓派IP>:{WEB_PORT}，把手放進綠框")
        fps = 0.0
        last_live = 0.0
        try:
            while self.running:
                started = time.monotonic()
                frame = camera.capture_array()
                t_cam = time.monotonic()
                roi = frame[ROI_Y:ROI_Y + ROI, ROI_X:ROI_X + ROI]
                pts, presence = model.predict(roi)
                t_model = time.monotonic()
                points = [(x + ROI_X, y + ROI_Y) for x, y in pts] if presence >= MIN_CONF else None

                gesture = classify(points)
                now = time.monotonic()
                switched = self.mode.update(gesture, now)
                if switched:
                    self.on_mode(switched)
                if self.mode.mode == "SLIDE":
                    ptr = self.pointer.update(points, gesture, now)
                else:
                    ptr = self.pointer.hide()
                if ptr:
                    self.pub.send(TOPIC_POINTER, json.dumps(ptr), quiet=True, qos=0)
                fired = self.debouncer.update(gesture, now)
                if fired:
                    self.fire(fired, presence)
                if now - last_live >= LIVE_INTERVAL_SEC:  # 給 LCD 的即時狀態，只顯示不觸發
                    last_live = now
                    live_conf = round(presence, 3) if gesture != "NONE" else 0
                    self.pub.send(TOPIC_GESTURE_LIVE,
                                  json.dumps({"gesture": gesture, "conf": live_conf, "mode": self.mode.mode}),
                                  quiet=True, qos=0)

                dt = now - started
                fps = 0.9 * fps + 0.1 * (1.0 / dt if dt > 0 else 0)
                times = ((t_cam - started) * 1000, (t_model - t_cam) * 1000)
                self.draw(frame, points, gesture, presence, fps, self.debouncer.progress(now), fired, times,
                          self.mode.mode, self.mode.progress(now))
        finally:
            camera.stop()
            camera.close()

    def fire(self, gesture, conf):
        mode = self.mode.mode
        self.pub.send(TOPIC_GESTURE, json.dumps({"gesture": gesture, "conf": round(conf, 3), "mode": mode,
                                                 "ts": round(time.time(), 3)}))
        for topic, cmd in (SLIDE_ACTIONS if mode == "SLIDE" else ACTIONS).get(gesture, []):
            self.pub.send(topic, cmd)

    def on_mode(self, mode):
        print(f"[模式] 切換為 {'簡報模式 SLIDE（TWO=下一頁、OPEN=上一頁、ONE=雷射筆）' if mode == 'SLIDE' else '控制硬體 DEVICE'}")
        self.pub.send(TOPIC_MODE, json.dumps({"mode": mode}), retain=True)
        self.pub.send(TOPIC_CMD_BUZZER, "BEEP" if mode == "SLIDE" else "BEEP2")

    def draw(self, frame, points, gesture, conf, fps, progress, fired, times, mode="DEVICE", mode_progress=0.0):
        cv2.rectangle(frame, (ROI_X, ROI_Y), (ROI_X + ROI, ROI_Y + ROI), (0, 255, 0), 2)
        if points:
            for x, y in points:
                cv2.circle(frame, (int(x), int(y)), 4, (0, 0, 255), -1)
        color = (0, 200, 255) if gesture == "NONE" else (0, 255, 0)
        cv2.putText(frame, f"{gesture}  hand {conf:.2f}", (15, 35), cv2.FONT_HERSHEY_SIMPLEX, 0.9, color, 2)
        cv2.putText(frame, f"{fps:.1f} FPS  cam {times[0]:.0f}ms  model {times[1]:.0f}ms", (15, 470), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 2)
        cv2.rectangle(frame, (420, 20), (620, 35), (255, 255, 255), 1)
        cv2.rectangle(frame, (420, 20), (420 + int(200 * progress), 35), (0, 255, 0), -1)
        mode_color = (255, 120, 0) if mode == "SLIDE" else (200, 200, 200)
        cv2.putText(frame, f"MODE: {mode}", (15, 70), cv2.FONT_HERSHEY_SIMPLEX, 0.7, mode_color, 2)
        if mode == "SLIDE" and self.pointer.active and self.pointer.tip:
            tx, ty = int(self.pointer.tip[0]), int(self.pointer.tip[1])
            cv2.circle(frame, (tx, ty), 14, (0, 0, 255), -1)
            cv2.circle(frame, (tx, ty), 22, (0, 0, 255), 2)
            (x0, x1), (y0, y1) = POINTER_X_RANGE, POINTER_Y_RANGE   # 紅框＝指尖的有效範圍（對應整個螢幕）
            cv2.rectangle(frame, (ROI_X + int(ROI * x0), ROI_Y + int(ROI * y0)),
                          (ROI_X + int(ROI * x1), ROI_Y + int(ROI * y1)), (0, 0, 255), 1)
        if mode_progress > 0:
            cv2.rectangle(frame, (420, 45), (620, 55), (255, 120, 0), 1)
            cv2.rectangle(frame, (420, 45), (420 + int(200 * mode_progress), 55), (255, 120, 0), -1)
        if fired:
            cv2.putText(frame, f"SENT: {fired}", (420, 470), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 0, 255), 2)
        ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 70])
        if ok:
            with self.lock:
                self.jpeg = buf.tobytes()

    def frames(self):
        last = None
        while True:
            with self.lock:
                jpeg = self.jpeg
            if jpeg and jpeg is not last:
                last = jpeg
                yield b"--frame\r\nContent-Type: image/jpeg\r\n\r\n" + jpeg + b"\r\n"
            time.sleep(0.1)


def main():
    parser = argparse.ArgumentParser(description="第八組 手勢辨識端")
    parser.add_argument("--no-mqtt", action="store_true", help="不連 MQTT，只看辨識結果")
    args = parser.parse_args()

    node = GestureNode(use_mqtt=not args.no_mqtt)
    node.start()
    app = Flask(__name__)

    @app.route("/")
    def index():
        return ("<html><head><meta charset='utf-8'><title>Group 8 Gesture</title></head>"
                "<body style='background:#111;color:#eee;text-align:center;font-family:sans-serif'>"
                "<h2>第八組 手勢辨識</h2><img src='/video' style='width:640px;max-width:100%'>"
                "<p>手放進綠框、掌心朝鏡頭；右上進度條滿了才會送出指令</p>"
                "<p>握拳維持 3 秒切換「控制硬體／簡報」模式；簡報模式下 TWO＝下一頁、OPEN＝上一頁、ONE＝雷射筆（紅點跟著食指）</p></body></html>")

    @app.route("/video")
    def video():
        return Response(node.frames(), mimetype="multipart/x-mixed-replace; boundary=frame")

    try:
        app.run(host="0.0.0.0", port=WEB_PORT, threaded=True, use_reloader=False)
    finally:
        node.running = False
        node.pub.close()


if __name__ == "__main__":
    main()
