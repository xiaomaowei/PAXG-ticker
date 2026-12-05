"""Phone control for the ESP32-S3 through the Windows computer's USB connection."""
import argparse
import json
import secrets
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Lock

import hid

COMMANDS = {"status": 0, "arm": 1, "start": 2, "stop": 3, "reset-bag-full": 4}
STATES = ("待命", "拋竿", "等待咬鉤", "咬鉤", "收竿", "冷卻", "逾時", "暫停", "錯誤")
USB_LOCK = Lock()
PAGE = """<!doctype html>
<html lang="zh-Hant"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>USB 釣魚控制</title>
<style>
body{font:1rem system-ui;max-width:28rem;margin:2rem auto;padding:0 1rem}
button{font:inherit;padding:.7rem}
nav{display:grid;grid-template-columns:1fr 1fr;gap:.6rem}
#reset-bag-full{grid-column:1/-1}
#stop{background:#a32828;color:white;border:1px solid #a32828}
</style>
<h1>USB 釣魚控制</h1>
<nav>
<button id="status">查詢狀態</button><button id="arm">準備釣魚</button>
<button id="start">開始釣魚</button><button id="stop">停止釣魚</button>
<button id="reset-bag-full">清除背包已滿</button>
</nav>
<p id="result" role="status"></p>
<script>
const buttons = [...document.querySelectorAll('button')];
const result = document.getElementById('result');
for (const button of buttons) button.onclick = async () => {
  buttons.forEach(b => b.disabled = true);
  result.textContent = '等待 ESP32 回覆…';
  try {
    const response = await fetch('/api/' + button.id, {method: 'POST'});
    const data = await response.json();
    if (!response.ok) throw Error(data.message);
    const message = button.id === 'reset-bag-full' && data.accepted && !data.bag_full
      ? '已清除背包已滿' : data.message;
    result.textContent = message + '｜' + (data.armed ? '已就緒' : '未就緒')
      + '｜' + data.state + (data.bag_full ? '｜背包已滿' : '')
      + (data.key_state ? '｜按鍵尚未釋放' : '');
  } catch (error) {
    result.textContent = error.message;
  } finally {
    buttons.forEach(b => b.disabled = false);
  }
};
</script>
"""


def send_usb(command):
    devices = [
        info for info in hid.enumerate(0x303A, 0x8002)
        if info["usage_page"] == 0xFF31 and info["usage"] == 1
    ]
    if len(devices) != 1:
        raise OSError("需要恰好一台具備 USB 控制功能的 ESP32")
    sequence = secrets.randbelow(0xFFFFFFFF) + 1
    prefix = b"\x01" + sequence.to_bytes(4, "little")
    device = hid.device()
    device.open_path(devices[0]["path"])
    try:
        packet = prefix + bytes([command]) + bytes(10)
        if device.send_feature_report(packet) != len(packet):
            raise OSError("USB 命令未完整送出，請先查詢狀態")
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            reply = device.get_feature_report(1, 16)
            if len(reply) == 16 and bytes(reply[:5]) == prefix:
                outcome, armed, state, reason, bag_full, key_state = reply[5:11]
                messages = {1: "ESP32 已確認", 2: "ESP32 拒絕命令", 3: "命令結果未知，請先查詢狀態"}
                return dict(message=messages[outcome], armed=bool(armed), state=STATES[state],
                            stop_reason=reason, bag_full=bool(bag_full), key_state=key_state,
                            accepted=outcome == 1)
            time.sleep(0.05)
        raise OSError("ESP32 未確認命令，請先查詢狀態")
    finally:
        device.close()


class Handler(BaseHTTPRequestHandler):
    def respond(self, status, content_type, body):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/":
            self.respond(200, "text/html; charset=utf-8", PAGE.encode())
        else:
            self.send_error(404)

    def json(self, status, data):
        self.respond(status, "application/json; charset=utf-8", json.dumps(data).encode())

    def do_POST(self):
        command = COMMANDS.get(self.path.removeprefix("/api/")) if self.path.startswith("/api/") else None
        if command is None:
            self.json(404, {"message": "找不到命令"})
            return
        try:
            with USB_LOCK:
                result = send_usb(command)
            self.json(200, result)
        except OSError as error:
            self.json(503, {"message": str(error)})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bind", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    with ThreadingHTTPServer((args.bind, args.port), Handler) as server:
        print(f"http://{args.bind}:{args.port}/", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
