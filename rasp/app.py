import io
import os
import pty
import random
import re
import select
import subprocess
import threading
import time
import zipfile
from datetime import datetime

from flask import Flask, abort, redirect, render_template, send_file

BT_MAC = os.environ.get("BT_MAC", "65:11:69:33:08:79").upper()
BT_VALUE_HANDLE = "0x0010"  
BT_CCCD_HANDLE = "0x0011"   
BT_SILENCE_TIMEOUT = 15  
LOG_DIR = os.environ.get("LOG_DIR", "logs")
HOST = os.environ.get("HOST", "0.0.0.0")
PORT = int(os.environ.get("PORT", "5000"))
SIMULATE = os.environ.get("SIMULATE", "0") == "1"
LOG_LINES = 30

SENSORS = [
    ("LM75A temperature", "LM75A", "C"),
    ("DHT22 temperature", "DHT22", "C"),
    ("BMP280 temperature", "BMP280", "C"),
    ("DHT22 humidity", "DHT22", "%"),
    ("BMP280 pressure", "BMP280", "hPa"),
]

app = Flask(__name__)
lock = threading.Lock()
latest = {"time": None, "values": None}


def parse_line(line):
    parts = line.strip().split(";")
    if len(parts) != len(SENSORS):
        return None
    try:
        return [float(p) for p in parts]
    except ValueError:
        return None


def log_files():
    if not os.path.isdir(LOG_DIR):
        return []
    return sorted(f for f in os.listdir(LOG_DIR) if f.endswith(".txt"))


def save_record(values):
    now = datetime.now()
    text = ", ".join(f"{v} ({s[1]}, {s[2]})" for v, s in zip(values, SENSORS))
    line = f"{now:%Y-%m-%d %H:%M:%S} - {text}\n"
    with lock:
        latest["time"] = f"{now:%Y-%m-%d %H:%M:%S}"
        latest["values"] = values
        os.makedirs(LOG_DIR, exist_ok=True)
        with open(os.path.join(LOG_DIR, f"{now:%Y-%m-%d_%H}.txt"), "a") as f:
            f.write(line)


def last_lines():
    result = []
    with lock:
        for name in reversed(log_files()):
            with open(os.path.join(LOG_DIR, name)) as f:
                result += reversed(f.read().splitlines())
            if len(result) >= LOG_LINES:
                break
    return result[:LOG_LINES]


def bluetooth_session():
    master, slave = pty.openpty()
    process = subprocess.Popen(
        ["gatttool", "-b", BT_MAC, "-I"],
        stdin=slave, stdout=slave, stderr=slave, close_fds=True,
    )
    os.close(slave)
    text = ""
    data = bytearray()
    pending = [] 

    def send(command):
        os.write(master, (command + "\n").encode())

    def read_lines(timeout):
        nonlocal text
        if not select.select([master], [], [], timeout)[0]:
            return []
        chunk = os.read(master, 4096).decode("utf-8", errors="ignore")
        text += re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", chunk)  
        *lines, text = re.split(r"[\r\n]+", text)
        return lines

    def wait_for(expected, timeout):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if not pending:
                pending.extend(read_lines(0.5))
            while pending:
                line = pending.pop(0)
                if expected in line:
                    return
                if "Error" in line or "Failed" in line:
                    raise RuntimeError(line.strip())
        raise RuntimeError("нет ответа: " + expected)

    try:
        send("sec-level medium")  
        send("connect")
        wait_for("Connection successful", 30)
        send(f"char-write-req {BT_CCCD_HANDLE} 0100")
        wait_for("written successfully", 10)
        print("bluetooth: подключено к", BT_MAC)

        last_data = last_send = time.monotonic()
        while process.poll() is None:
            lines = pending + read_lines(0.2)
            pending.clear()
            for line in lines:
                if "Disconnected" in line or "Invalid file descriptor" in line:
                    raise RuntimeError("соединение разорвано")
                match = re.search(
                    rf"Notification handle = {BT_VALUE_HANDLE} value: ([0-9a-f ]+)", line
                )
                if not match:
                    continue
                last_data = time.monotonic()
                data.extend(bytes.fromhex(match.group(1)))
                while b"\n" in data:
                    raw, _, rest = data.partition(b"\n")
                    data[:] = rest
                    values = parse_line(raw.decode("utf-8", errors="ignore"))
                    if values:
                        try:
                            save_record(values)
                        except OSError as e:
                            print("log error:", e)

            now = time.monotonic()
            if now - last_data > BT_SILENCE_TIMEOUT:
                raise RuntimeError("нет данных")
            if now - last_send >= 1:
                last_send = now
                payload = datetime.now().strftime("%H:%M:%S\n").encode().hex()
                send(f"char-write-req {BT_VALUE_HANDLE} {payload}")
    finally:
        process.kill()
        process.wait()
        os.close(master)


def bluetooth_reader():
    while True:
        try:
            bluetooth_session()
        except Exception as e:
            print("bluetooth error:", type(e).__name__, e)
        time.sleep(5)


def simulator():
    while True:
        save_record([
            round(random.uniform(20, 24), 1),
            round(random.uniform(20, 24), 1),
            round(random.uniform(20, 24), 1),
            round(random.uniform(30, 60), 1),
            round(random.uniform(1000, 1025), 1),
        ])
        time.sleep(5)


@app.route("/")
def index():
    values = latest["values"] or [None] * len(SENSORS)
    current = [
        f"{s[0]} : --" if v is None else f"{s[0]} : {v} {s[2]}"
        for s, v in zip(SENSORS, values)
    ]
    return render_template("index.html", current=current, lines=last_lines())


@app.route("/download/all")
def download_all():
    buffer = io.BytesIO()
    with lock, zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as z:
        for name in log_files():
            z.write(os.path.join(LOG_DIR, name), name)
    buffer.seek(0)
    return send_file(buffer, as_attachment=True, download_name="logs.zip")


@app.route("/download/last")
def download_last():
    with lock:
        files = log_files()
        if not files:
            abort(404)
        path = os.path.abspath(os.path.join(LOG_DIR, files[-1]))
        with open(path, "rb") as f:
            data = io.BytesIO(f.read())
    return send_file(data, as_attachment=True, download_name=files[-1])


@app.route("/delete", methods=["POST"])
def delete_all():
    with lock:
        for name in log_files():
            os.remove(os.path.join(LOG_DIR, name))
    return redirect("/")


if __name__ == "__main__":
    threading.Thread(target=simulator if SIMULATE else bluetooth_reader, daemon=True).start()
    app.run(host=HOST, port=PORT, debug=False)
