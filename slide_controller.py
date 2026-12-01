"""
slide_controller.py — 第八組：用手勢翻簡報（在「播放簡報的筆電」上執行）

收到 group8/cmd/slide：
    NEXT → 按鍵盤 →（下一頁）
    PREV → 按鍵盤 ←（上一頁）
PowerPoint、Google 簡報、PDF 閱讀器在全螢幕播放時都吃這兩個鍵。

安裝（筆電，只要一次）：
    pip install paho-mqtt pynput
執行：
    python slide_controller.py --host <樹莓派IP>        例如 --host 172.20.10.2
然後點一下簡報視窗、開始全螢幕播放（按鍵會送到目前在最前面的視窗）。

樹莓派上的 Mosquitto 要允許其他電腦連線（見 GESTURE_README.md「簡報模式」）。
"""

import argparse
import json
import time

import paho.mqtt.client as mqtt
from pynput.keyboard import Controller, Key

TOPIC_CMD_SLIDE = "group8/cmd/slide"
TOPIC_MODE = "group8/mode"

keyboard = Controller()
KEYS = {"NEXT": Key.right, "PREV": Key.left}


def on_connect(client, userdata, flags, reason_code, properties):
    if reason_code == 0:
        print(f"[MQTT] 已連線 {userdata}，等待翻頁指令…（Ctrl+C 結束）")
        client.subscribe([(TOPIC_CMD_SLIDE, 1), (TOPIC_MODE, 1)])
    else:
        print(f"[MQTT] 連線失敗：{reason_code}")


def on_message(client, userdata, msg):
    payload = msg.payload.decode(errors="ignore").strip()
    if msg.topic == TOPIC_MODE:
        try:
            mode = json.loads(payload).get("mode")
        except ValueError:
            mode = payload
        print(f"[模式] {'簡報模式：ONE＝下一頁、TWO＝上一頁' if mode == 'SLIDE' else '控制硬體模式（不翻頁）'}")
        return
    key = KEYS.get(payload.upper())
    if key is None:
        print(f"[slide] 未知指令：{payload}")
        return
    keyboard.press(key)
    keyboard.release(key)
    print(f"[slide] {time.strftime('%H:%M:%S')}  {'下一頁 →' if payload.upper() == 'NEXT' else '← 上一頁'}")


def main():
    parser = argparse.ArgumentParser(description="第八組 手勢翻頁（筆電端）")
    parser.add_argument("--host", required=True, help="樹莓派的 IP（MQTT broker）")
    parser.add_argument("--port", type=int, default=1883)
    args = parser.parse_args()

    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="group8-slide", userdata=f"{args.host}:{args.port}")
    client.on_connect = on_connect
    client.on_message = on_message
    client.reconnect_delay_set(1, 10)
    print(f"[MQTT] 連線到 {args.host}:{args.port} …")
    client.connect(args.host, args.port, keepalive=30)
    try:
        client.loop_forever()
    except KeyboardInterrupt:
        pass
    finally:
        client.disconnect()


if __name__ == "__main__":
    main()
