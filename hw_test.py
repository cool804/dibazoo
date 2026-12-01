"""
hw_test.py — 成員 B 的單一裝置測試（一次接一個裝置、測過再接下一個）

    python3 hw_test.py led       # LED 閃爍 5 次（GPIO17）
    python3 hw_test.py buzzer    # 蜂鳴器嗶一聲、再嗶兩聲（GPIO27）
    python3 hw_test.py relay     # 繼電器切換 3 次，用來判斷高／低電位觸發（GPIO22）
    python3 hw_test.py dht       # DHT22 讀 5 次溫濕度（GPIO4）
    python3 hw_test.py lcd       # LCD1602 顯示測試字（0x27）
    python3 hw_test.py oled      # OLED 顯示測試字（0x3C）
    python3 hw_test.py all       # 依序全部測

I2C 裝置測試前先執行  i2cdetect -y 1  確認看得到 0x27 與 0x3C。
"""

import sys
import time

from device_node import (PIN_BUZZER, PIN_DHT, PIN_LED, PIN_RELAY, RELAY_ACTIVE_HIGH,
                         DHT22Sensor)


def test_led():
    from gpiozero import LED

    led = LED(PIN_LED)
    print(f"LED（GPIO{PIN_LED}）閃爍 5 次…")
    for _ in range(5):
        led.on()
        time.sleep(0.4)
        led.off()
        time.sleep(0.4)
    led.close()


def test_buzzer():
    from gpiozero import Buzzer

    bz = Buzzer(PIN_BUZZER)
    print(f"蜂鳴器（GPIO{PIN_BUZZER}）嗶一聲")
    bz.beep(on_time=0.12, off_time=0.12, n=1, background=False)
    time.sleep(1)
    print("嗶兩聲")
    bz.beep(on_time=0.12, off_time=0.12, n=2, background=False)
    bz.close()


def test_relay():
    from gpiozero import DigitalOutputDevice

    # 直接控制腳位電位，方便判斷模組是高電位還是低電位觸發
    pin = DigitalOutputDevice(PIN_RELAY, active_high=True, initial_value=False)
    print(f"繼電器（GPIO{PIN_RELAY}），目前 config 設定 RELAY_ACTIVE_HIGH={RELAY_ACTIVE_HIGH}")
    for _ in range(3):
        pin.on()
        print("  GPIO = HIGH，聽有沒有「喀」、看模組燈是否亮")
        time.sleep(2)
        pin.off()
        print("  GPIO = LOW， 聽有沒有「喀」、看模組燈是否亮")
        time.sleep(2)
    pin.close()
    print("→ HIGH 時吸合 = 高電位觸發（RELAY_ACTIVE_HIGH=True）")
    print("→ LOW  時吸合 = 低電位觸發（RELAY_ACTIVE_HIGH=False）")
    print("  若都不動作或關不掉：3.3V 觸發不穩，見規格書「風險」一節。結果請回報小組／C 更新 config.py")


def test_dht():
    dht = DHT22Sensor(PIN_DHT)
    print(f"DHT22（GPIO{PIN_DHT}）讀 5 次：")
    for i in range(5):
        t, h = dht.read()
        print(f"  #{i + 1}: " + (f"{t} °C  {h} %" if t is not None else "讀取失敗"))
        time.sleep(2.5)
    dht.close()


def test_lcd():
    from display import Display

    d = Display()
    d._write_lcd("Hello Group8!", "LCD1602 OK")
    time.sleep(3)
    d.show_gesture("ONE", 0.93)
    time.sleep(3)
    d.close()


def test_oled():
    from display import Display

    d = Display()
    d.update_env(25.3, 61.2)
    d.update_status("ON", "OFF")
    time.sleep(3)
    d.show_env_big(3)
    time.sleep(3)
    d.close()


TESTS = {
    "led": test_led,
    "buzzer": test_buzzer,
    "relay": test_relay,
    "dht": test_dht,
    "lcd": test_lcd,
    "oled": test_oled,
}

if __name__ == "__main__":
    name = sys.argv[1] if len(sys.argv) > 1 else ""
    if name == "all":
        for n, fn in TESTS.items():
            print(f"\n===== {n} =====")
            fn()
    elif name in TESTS:
        TESTS[name]()
    else:
        print(__doc__)
        sys.exit(1)
