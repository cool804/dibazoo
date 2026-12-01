"""
display.py — 第八組手勢控制器：顯示模組（成員 B 負責）

- LCD1602（I2C，PCF8574 背板，位址 0x27）：顯示目前手勢與信心度
    Gesture: ONE        信心度 >= 門檻
    Conf: 0.93
    ---------------
    Uncertain           信心度 < 門檻
    ---------------
    Waiting...          NONE / 無手勢
- OLED 0.96 吋 SSD1306（I2C，位址 0x3C）：顯示溫濕度與 LED／繼電器狀態；
  比「張開」時切到大字溫濕度畫面幾秒。

可單獨測試：
    python3 display.py            # 在樹莓派上輪播測試畫面
    python3 display.py --mock     # 沒有硬體時，用終端機文字代替
"""

import threading
import time

try:
    import config  # 由成員 C 維護
except ImportError:  # config.py 還沒拿到時用預設值
    config = None


def cfg(name, default):
    return getattr(config, name, default) if config else default


LCD_ADDR = cfg("LCD_ADDR", 0x27)
OLED_ADDR = cfg("OLED_ADDR", 0x3C)
I2C_PORT = cfg("I2C_PORT", 1)
CONF_THRESHOLD = cfg("CONF_THRESHOLD", 0.8)
OPEN_VIEW_SECONDS = cfg("OPEN_VIEW_SECONDS", 5)

LCD_COLS = 16


def _fit(text):
    """LCD1602 一行 16 字，補空白蓋掉舊字。"""
    return str(text)[:LCD_COLS].ljust(LCD_COLS)


class Display:
    """LCD1602 + OLED 顯示。任一塊螢幕初始化失敗時會自動退回終端機輸出，不會讓程式當掉。"""

    def __init__(self, mock=False):
        self._lock = threading.Lock()  # LCD 與 OLED 共用 I2C，避免多執行緒同時寫
        self.lcd = None
        self.oled = None
        self._fonts = None

        # OLED 畫面狀態
        self.temp = None
        self.hum = None
        self.led = "OFF"
        self.relay = "OFF"
        self._open_until = 0.0
        self._last_lcd = None
        self._last_oled = None

        if not mock:
            self._init_lcd()
            self._init_oled()

    # ---------- 初始化 ----------
    def _init_lcd(self):
        try:
            from RPLCD.i2c import CharLCD

            self.lcd = CharLCD("PCF8574", LCD_ADDR, port=I2C_PORT, cols=16, rows=2,
                               auto_linebreaks=False)
            self.lcd.clear()
            print(f"[display] LCD1602 OK (0x{LCD_ADDR:02X})")
        except Exception as e:
            print(f"[display] LCD1602 初始化失敗，改用終端機輸出：{e}")
            self.lcd = None

    def _init_oled(self):
        try:
            from luma.core.interface.serial import i2c
            from luma.oled.device import ssd1306

            self.oled = ssd1306(i2c(port=I2C_PORT, address=OLED_ADDR), width=128, height=64)
            self._fonts = self._load_fonts()
            print(f"[display] OLED OK (0x{OLED_ADDR:02X})")
        except Exception as e:
            print(f"[display] OLED 初始化失敗，改用終端機輸出：{e}")
            self.oled = None

    @staticmethod
    def _load_fonts():
        from PIL import ImageFont

        try:  # Pillow >= 10.1 可以指定預設字型大小
            return ImageFont.load_default(size=11), ImageFont.load_default(size=20)
        except TypeError:
            f = ImageFont.load_default()
            return f, f

    # ---------- LCD ----------
    def show_gesture(self, gesture, conf=None):
        """依手勢與信心度更新 LCD。"""
        gesture = (gesture or "NONE").upper()
        if gesture == "NONE":
            lines = ("Waiting...", "")
        elif conf is not None and conf < CONF_THRESHOLD:
            lines = ("Uncertain", f"Conf: {conf:.2f}")
        else:
            lines = (f"Gesture: {gesture}", f"Conf: {conf:.2f}" if conf is not None else "")
        self._write_lcd(*lines)

    def _write_lcd(self, line1, line2=""):
        if (line1, line2) == self._last_lcd:  # 內容沒變就不重寫，減少閃爍
            return
        self._last_lcd = (line1, line2)
        with self._lock:
            if self.lcd:
                try:
                    self.lcd.cursor_pos = (0, 0)
                    self.lcd.write_string(_fit(line1))
                    self.lcd.cursor_pos = (1, 0)
                    self.lcd.write_string(_fit(line2))
                    return
                except Exception as e:
                    print(f"[display] LCD 寫入失敗：{e}")
            print(f"[LCD ] {_fit(line1)} | {_fit(line2)}")

    # ---------- OLED ----------
    def update_env(self, temp, hum):
        self.temp, self.hum = temp, hum
        self.refresh_oled()

    def update_status(self, led, relay):
        self.led, self.relay = led, relay
        self.refresh_oled()

    def show_env_big(self, seconds=OPEN_VIEW_SECONDS):
        """「張開」手勢：OLED 切換成大字溫濕度畫面 seconds 秒。"""
        self._open_until = time.monotonic() + seconds
        self.refresh_oled()

    def _fmt_env(self):
        t = f"{self.temp:.1f} C" if self.temp is not None else "--.- C"
        h = f"{self.hum:.1f} %" if self.hum is not None else "--.- %"
        return t, h

    def refresh_oled(self):
        """重畫 OLED。大字畫面過期後會自動回到一般畫面（由 device_node 定期呼叫）。"""
        big = time.monotonic() < self._open_until
        t, h = self._fmt_env()
        if big:
            lines = ["Temp / Humidity", f"T {t}", f"H {h}"]
        else:
            lines = [
                "Group8 Gesture",
                f"Temp : {t}",
                f"Hum  : {h}",
                f"LED  : {self.led}",
                f"Relay: {self.relay}",
            ]
        if lines == self._last_oled:  # 內容沒變就不重畫，節省 I2C 頻寬
            return
        self._last_oled = lines

        with self._lock:
            if self.oled:
                try:
                    self._draw_oled(lines, big)
                    return
                except Exception as e:
                    print(f"[display] OLED 寫入失敗：{e}")
            print("[OLED] " + " | ".join(lines))

    def _draw_oled(self, lines, big):
        from luma.core.render import canvas

        small, large = self._fonts
        with canvas(self.oled) as draw:
            if big:
                draw.text((0, 0), lines[0], font=small, fill="white")
                draw.text((0, 18), lines[1], font=large, fill="white")
                draw.text((0, 42), lines[2], font=large, fill="white")
            else:
                draw.text((0, 0), lines[0], font=small, fill="white")
                draw.line((0, 13, 127, 13), fill="white")
                for i, line in enumerate(lines[1:]):
                    draw.text((0, 16 + i * 12), line, font=small, fill="white")

    # ---------- 結束 ----------
    def close(self):
        with self._lock:
            try:
                if self.lcd:
                    self.lcd.clear()
                    self.lcd.close(clear=True)
            except Exception:
                pass
            try:
                if self.oled:
                    self.oled.cleanup()
            except Exception:
                pass


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="LCD1602 / OLED 顯示測試")
    parser.add_argument("--mock", action="store_true", help="不接硬體，用終端機輸出")
    args = parser.parse_args()

    d = Display(mock=args.mock)
    try:
        d.show_gesture("NONE")
        d.update_env(25.3, 61.2)
        time.sleep(2)
        for g, c in [("ONE", 0.93), ("TWO", 0.88), ("OPEN", 0.95), ("FIST", 0.91), ("ONE", 0.42)]:
            d.show_gesture(g, c)
            if c < CONF_THRESHOLD:
                pass
            elif g == "ONE":
                d.update_status("ON", d.relay)
            elif g == "TWO":
                d.update_status(d.led, "ON")
            elif g == "OPEN":
                d.show_env_big(3)
            elif g == "FIST":
                d.update_status("OFF", "OFF")
            time.sleep(2)
        time.sleep(1.5)
        d.refresh_oled()  # 大字畫面過期，回到一般畫面
        d.show_gesture("NONE")
        print("顯示測試完成")
        time.sleep(2)
    finally:
        d.close()
