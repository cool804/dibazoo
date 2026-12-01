"""mock_gesture.py：用鍵盤假裝手勢，給成員 B 測試控制端（不需要相機）

用法：python3 mock_gesture.py
  1 = ONE、2 = TWO、o = OPEN、f = FIST、n = NONE、q = 離開
"""
import json
import random

import config

KEYMAP = {"1": "ONE", "2": "TWO", "o": "OPEN", "f": "FIST", "n": "NONE"}


def main():
    client = config.make_client("mock_gesture")
    client.connect(config.BROKER_HOST, config.BROKER_PORT, 60)
    client.loop_start()
    print(f"已連線 {config.BROKER_HOST}:{config.BROKER_PORT}")
    print("按 1 / 2 / o / f / n 再按 Enter 發送手勢，q 離開")

    try:
        while True:
            key = input("> ").strip().lower()
            if key == "q":
                break
            gesture = KEYMAP.get(key)
            if gesture is None:
                print("無效按鍵")
                continue

            conf = round(random.uniform(0.85, 0.99), 2)
            payload = json.dumps({"gesture": gesture, "conf": conf})
            client.publish(config.TOPIC_GESTURE, payload)
            print(f"  -> {config.TOPIC_GESTURE}  {payload}")

            for topic, cmd in config.GESTURE_ACTIONS[gesture]:
                client.publish(topic, cmd)
                print(f"  -> {topic}  {cmd}")
    except (KeyboardInterrupt, EOFError):
        pass
    finally:
        client.loop_stop()
        client.disconnect()
        print("結束")


if __name__ == "__main__":
    main()
