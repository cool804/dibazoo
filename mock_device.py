"""mock_device.py：假裝是控制端，給成員 A 測試辨識端（不需要接硬體）

訂閱所有指令並印出，維護假的 LED / 繼電器狀態，
狀態改變時發佈 group8/status（retain），每 10 秒發佈假溫濕度到 group8/env。
用法：python3 mock_device.py   （Ctrl+C 結束）
"""
import json
import random
import time

import config

state = {"led": "OFF", "relay": "OFF"}


def publish_status(client):
    client.publish(config.TOPIC_STATUS, json.dumps(state), retain=True)
    print(f"  <- status {state}")


def apply_cmd(device, cmd):
    if cmd == "TOGGLE":
        state[device] = "OFF" if state[device] == "ON" else "ON"
    elif cmd == "OFF":
        state[device] = "OFF"
    else:
        print(f"  !! 未知指令 {cmd}")
        return False
    return True


def on_connect(client, userdata, flags, rc, properties=None):
    print(f"已連線 {config.BROKER_HOST}:{config.BROKER_PORT}（rc={rc}）")
    client.subscribe(config.TOPIC_GESTURE)
    client.subscribe(config.TOPIC_CMD_ALL)
    publish_status(client)


def on_message(client, userdata, msg):
    payload = msg.payload.decode(errors="replace")
    t = time.strftime("%H:%M:%S")
    print(f"[{t}] {msg.topic}  {payload}")

    if msg.topic == config.TOPIC_CMD_LED:
        if apply_cmd("led", payload):
            publish_status(client)
    elif msg.topic == config.TOPIC_CMD_RELAY:
        if apply_cmd("relay", payload):
            publish_status(client)
    elif msg.topic == config.TOPIC_CMD_BUZZER:
        print("  (假裝) 嗶" if payload == "BEEP" else "  (假裝) 嗶嗶")
    elif msg.topic == config.TOPIC_GESTURE:
        try:
            data = json.loads(payload)
            if data.get("gesture") not in config.GESTURES:
                print("  !! 手勢名稱不在約定清單內")
        except json.JSONDecodeError:
            print("  !! gesture 不是合法 JSON")


def main():
    client = config.make_client("mock_device")
    client.on_connect = on_connect
    client.on_message = on_message
    client.connect(config.BROKER_HOST, config.BROKER_PORT, 60)
    client.loop_start()

    try:
        while True:
            env = {"temp": round(random.uniform(22, 28), 1),
                   "hum": round(random.uniform(50, 70), 1)}
            client.publish(config.TOPIC_ENV, json.dumps(env))
            print(f"  <- env {env}")
            time.sleep(config.ENV_INTERVAL_SEC)
    except KeyboardInterrupt:
        pass
    finally:
        client.loop_stop()
        client.disconnect()
        print("結束")


if __name__ == "__main__":
    main()
