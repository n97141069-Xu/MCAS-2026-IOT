import time
import board
import adafruit_dht
import RPi.GPIO as GPIO

# 1. 設定蜂鳴器 (BCM 編號 GPIO 18 = 實體 Pin 12)
BUZZER_PIN = 18
GPIO.setmode(GPIO.BCM)
GPIO.setup(BUZZER_PIN, GPIO.OUT)

def beep(times=2):
    pwm = GPIO.PWM(BUZZER_PIN, 1000) # 1000Hz 嗶聲
    for _ in range(times):
        pwm.start(50)
        time.sleep(0.15)
        pwm.stop()
        time.sleep(0.15)

# 2. 設定 DHT11 (GPIO 4 = 實體 Pin 7)
dht_device = adafruit_dht.DHT11(board.D4)

print("=== 開始硬體測試 ===")
try:
    print("測試蜂鳴器：應該會嗶兩聲...")
    beep(2)
    
    print("測試 DHT11：讀取 3 次溫濕度...")
    for i in range(3):
        try:
            temp = dht_device.temperature
            hum = dht_device.humidity
            print(f"[{i+1}] 溫度: {temp}°C, 濕度: {hum}%")
        except RuntimeError as err:
            # DHT11 偶爾會讀取失敗，這是正常的
            print(f"[{i+1}] 讀取重試中: {err.args[0]}")
        time.sleep(2.0)

finally:
    dht_device.exit()
    GPIO.cleanup()
    print("=== 測試結束，GPIO 已清理 ===")