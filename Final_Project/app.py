import os
import time
import atexit
import threading
import requests
from flask import Flask, render_template, request, redirect, url_for, session, jsonify
from dotenv import load_dotenv
from google import genai
from google.genai import types

import board
import adafruit_dht
import RPi.GPIO as GPIO

load_dotenv()

app = Flask(__name__)
app.secret_key = os.getenv("SECRET_KEY", "dev-secret-key")

# 硬體初始化（BCM）
BUZZER_PIN = 18  # 實體 Pin 12
GPIO.setwarnings(False)
GPIO.setmode(GPIO.BCM)
GPIO.setup(BUZZER_PIN, GPIO.OUT)

dht_device = adafruit_dht.DHT11(board.D4)  # 實體 Pin 7
hw_lock = threading.Lock()

# 紀錄最新一次的環境數據與工具呼叫紀錄
latest_env = {"temperature": None, "humidity": None, "updated_at": "尚未讀取"}
current_tool_logs = []

def cleanup():
    try:
        dht_device.exit()
    except Exception:
        pass
    GPIO.cleanup()

atexit.register(cleanup)

# Gemini 可呼叫的工具

def _read_dht11():
    """讀取 DHT11，失敗時重試。"""
    with hw_lock:
        for _ in range(5):
            try:
                temp = dht_device.temperature
                hum = dht_device.humidity
                if temp is not None and hum is not None:
                    latest_env["temperature"] = round(float(temp), 1)
                    latest_env["humidity"] = round(float(hum), 1)
                    latest_env["updated_at"] = time.strftime("%H:%M:%S")
                    return latest_env["temperature"], latest_env["humidity"]
            except RuntimeError:
                time.sleep(0.5)
    return None, None

def get_indoor_env() -> dict:
    """讀取樹莓派 DHT11 感測器的目前室內溫度（攝氏）與相對濕度（%）。"""
    temp, hum = _read_dht11()
    if temp is not None:
        res = {"temperature_c": temp, "humidity_percent": hum}
        current_tool_logs.append(f"get_indoor_env() -> 室內 {temp}°C, 濕度 {hum}%")
        return res
    current_tool_logs.append("get_indoor_env() -> 讀取失敗")
    return {"error": "DHT11 感測器暫時無法讀取，請稍後再試"}

def beep(times: int) -> dict:
    """讓樹莓派上的蜂鳴器發出嗶聲提醒。times 是要響幾聲（限制 1～10 聲）。"""
    times = max(1, min(int(times), 10))
    with hw_lock:
        pwm = GPIO.PWM(BUZZER_PIN, 1000)
        for _ in range(times):
            pwm.start(50)
            time.sleep(0.15)
            pwm.stop()
            time.sleep(0.15)
    current_tool_logs.append(f"beep(times={times}) -> 已響 {times} 聲")
    return {"beeped": times}

def play_alarm() -> dict:
    """讓蜂鳴器發出高音警報聲（高低音交替 3 次），適合溫度過高或異常警告時使用。"""
    with hw_lock:
        pwm = GPIO.PWM(BUZZER_PIN, 1200)
        pwm.start(50)
        for _ in range(3):
            pwm.ChangeFrequency(1500)
            time.sleep(0.2)
            pwm.ChangeFrequency(800)
            time.sleep(0.2)
        pwm.stop()
    current_tool_logs.append("play_alarm() -> 已觸發警報音")
    return {"alarm": "triggered"}

def get_pi_status() -> dict:
    """查詢樹莓派目前的 CPU 溫度（攝氏）與系統負載。"""
    try:
        with open("/sys/class/thermal/thermal_zone0/temp", "r") as f:
            cpu_temp = round(int(f.read().strip()) / 1000.0, 1)
        load1, _, _ = os.getloadavg()
        res = {"cpu_temp_c": cpu_temp, "load_1m": round(load1, 2)}
        current_tool_logs.append(f"get_pi_status() -> CPU {cpu_temp}°C, 負載 {res['load_1m']}")
        return res
    except Exception as e:
        return {"error": str(e)}

TAIWAN_CITIES = {
    "台北": (25.0330, 121.5654), "臺北": (25.0330, 121.5654), "Taipei": (25.0330, 121.5654),
    "台中": (24.1477, 120.6736), "臺中": (24.1477, 120.6736), "Taichung": (24.1477, 120.6736),
    "台南": (22.9999, 120.2269), "臺南": (22.9999, 120.2269), "Tainan": (22.9999, 120.2269),
    "高雄": (22.6273, 120.3014), "Kaohsiung": (22.6273, 120.3014),
    "新竹": (24.8138, 120.9675), "Hsinchu": (24.8138, 120.9675),
}

def get_weather(city: str) -> dict:
    """查詢台灣主要城市（台北、新竹、台中、台南、高雄）目前的室外氣溫與濕度。"""
    coords = None
    matched_city = city
    for name, c in TAIWAN_CITIES.items():
        if name.lower() in city.lower():
            coords = c
            matched_city = name
            break
    if not coords:
        current_tool_logs.append(f"get_weather(city='{city}') -> 不支援此城市")
        return {"error": f"找不到 {city}，目前僅支援台灣主要城市（台北、新竹、台中、台南、高雄）"}
    try:
        url = f"https://api.open-meteo.com/v1/forecast?latitude={coords[0]}&longitude={coords[1]}&current=temperature_2m,relative_humidity_2m"
        data = requests.get(url, timeout=5).json()["current"]
        res = {"city": matched_city, "temperature_c": data["temperature_2m"], "humidity_percent": data["relative_humidity_2m"]}
        current_tool_logs.append(f"get_weather(city='{matched_city}') -> {res['temperature_c']}°C, 濕度 {res['humidity_percent']}%")
        return res
    except Exception as e:
        return {"error": f"天氣查詢失敗: {e}"}

# Gemini 設定
client = genai.Client(api_key=os.getenv("GEMINI_API_KEY"))
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
TOOLS = [get_indoor_env, beep, play_alarm, get_pi_status, get_weather]

SYSTEM_INSTRUCTION = """
你是一個部署在樹莓派上的「智慧環境 AI 管家」。
你可以透過工具讀取室內 DHT11 溫濕度、查詢台灣城市室外天氣、查詢樹莓派 CPU 狀態，以及控制蜂鳴器發出提醒或警報。
規則：
1. 請用親切、簡潔的繁體中文回覆。
2. 若使用者要求「先查詢再根據條件決定要不要動作」，請確實先呼叫查詢工具，再嚴格依據數值判斷。
3. 如果沒有適合的工具可以取得使用者要的資料，請直接說明做不到，絕對不要拿其他工具的數值代替（例如不能拿 CPU 溫度當作室溫或室外氣溫）。
4. 絕對不要使用 LaTeX 數學語法（如 $...$ 或 \\circ），溫度與單位請一律直接輸出純文字（例如：23°C、49%）。
"""


# Flask
@app.route("/login", methods=["GET", "POST"])
def login():
    error = None
    if request.method == "POST":
        if request.form.get("username") == "admin" and request.form.get("password") == "1234":
            session["user"] = "admin"
            return redirect(url_for("index"))
        error = "帳號或密碼錯誤（預設：admin / 1234）"
    return render_template("login.html", error=error)

@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))

@app.route("/")
def index():
    if "user" not in session:
        return redirect(url_for("login"))
    return render_template("index.html", user=session["user"])

@app.route("/api/env")
def api_env():
    if "user" not in session:
        return jsonify({"error": "未登入"}), 401
    _read_dht11()
    return jsonify(latest_env)

@app.route("/api/chat", methods=["POST"])
def api_chat():
    if "user" not in session:
        return jsonify({"error": "未登入"}), 401
    user_msg = request.json.get("message", "").strip()
    if not user_msg:
        return jsonify({"error": "請輸入訊息"}), 400

    current_tool_logs.clear()
    try:
        response = client.models.generate_content(
            model=GEMINI_MODEL,
            contents=user_msg,
            config=types.GenerateContentConfig(
                system_instruction=SYSTEM_INSTRUCTION,
                tools=TOOLS,
                temperature=0.2,
            ),
        )
        return jsonify({
            "reply": response.text or "（已完成操作）",
            "tool_logs": list(current_tool_logs),
            "env": latest_env,
        })
    except Exception as e:
        return jsonify({"reply": f"發生錯誤：{e}", "tool_logs": list(current_tool_logs)}), 500

if __name__ == "__main__":
    print("=== 智慧環境 AI Agent 控制台啟動 ===")
    print("請開啟瀏覽器：http://<樹莓派IP>:3000")
    app.run(host="0.0.0.0", port=3000, debug=False)