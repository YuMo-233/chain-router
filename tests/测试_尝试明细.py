"""端到端：验证「一次请求 = 一行记录 + 内部尝试明细」。

做法：起一个会故意失败的假上游（前两个成员各失败一次），再起一份路由副本，
发一次请求，然后从 /_state 里把那条记录挖出来看 attempts 对不对。
另外验证重启后明细还在（说明它跟着 calls.jsonl 一起存了）。

跑法：python -I 测试_尝试明细.py
"""
import io
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
UP_PORT = 18897
RT_PORT = 18896
KEY = "t0k"

fails = []


def check(label, cond, extra=""):
    print(("ok   " if cond else "FAIL ") + label + (("  " + str(extra)) if extra else ""),
          flush=True)
    if not cond:
        fails.append(label)


def free_port(p):
    s = socket.socket()
    try:
        s.bind(("127.0.0.1", p))
        return True
    except OSError:
        return False
    finally:
        s.close()


# ---------------- 假上游 ----------------
class Up(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    # 第一次、第二次被叫就报错，第三次起正常
    calls = [0]
    lock = threading.Lock()

    def log_message(self, *a):
        pass

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n)
        try:
            body = json.loads(raw)
        except Exception:
            body = {}
        with Up.lock:
            Up.calls[0] += 1
            seq = Up.calls[0]
        if seq == 1:
            # 429「额度用尽」，属于 quota 类
            msg = json.dumps({"error": {"message": "余额不足", "type": "insufficient_quota"}})
            msg = msg.encode()
            self.send_response(429)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(msg)))
            self.end_headers()
            self.wfile.write(msg)
            return
        if seq == 2:
            # 504，属于 transient
            msg = b"<html><head><title>504 Gateway Time-out</title></head></html>"
            self.send_response(504)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(msg)))
            self.end_headers()
            self.wfile.write(msg)
            return
        if body.get("stream"):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()

            def send(obj):
                data = ("data: " + json.dumps(obj, ensure_ascii=False) + "\n\n").encode()
                self.wfile.write(("%x\r\n" % len(data)).encode() + data + b"\r\n")

            send({"choices": [{"delta": {"content": "好了"}}]})
            send({"choices": [{"delta": {}, "finish_reason": "stop"}],
                  "usage": {"completion_tokens": 2}})
            self.wfile.write(b"0\r\n\r\n")
        else:
            msg = json.dumps({"id": "x", "object": "chat.completion",
                              "choices": [{"index": 0, "message": {"role": "assistant",
                                                                   "content": "好了"},
                                           "finish_reason": "stop"}],
                              "usage": {"completion_tokens": 2}}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(msg)))
            self.end_headers()
            self.wfile.write(msg)


# ---------------- 起路由副本 ----------------
tmp = os.path.join(tempfile.gettempdir(), "crt_att")
shutil.rmtree(tmp, ignore_errors=True)
os.makedirs(tmp)
for f in ("chain_router.py",):
    shutil.copy(os.path.join(ROOT, f), os.path.join(tmp, f))
shutil.copytree(os.path.join(ROOT, "router"), os.path.join(tmp, "router"),
                ignore=shutil.ignore_patterns("__pycache__"))

cfg = {
    "listen_port": RT_PORT, "listen_key": KEY, "max_concurrency": 8,
    "fail_threshold": 99,          # 别让冷却把第二个成员挡住
    "silent_timeout": 10, "plain_first_timeout": 10,
    "request_timeout": 20, "chain_timeout": 30, "session_affinity": False,
    "providers": {"fake": {"base": "http://127.0.0.1:%d/v1" % UP_PORT, "key": "k"}},
    "chains": {"t": ["fake/m1", "fake/m2", "fake/m3"]},
    "default_chain": "t",
}
with open(os.path.join(tmp, "config.json"), "w", encoding="utf-8") as f:
    json.dump(cfg, f, ensure_ascii=False, indent=2)

if not free_port(UP_PORT) or not free_port(RT_PORT):
    print("端口被占，先停掉占用者")
    sys.exit(2)

up = ThreadingHTTPServer(("127.0.0.1", UP_PORT), Up)
threading.Thread(target=up.serve_forever, daemon=True).start()

OUT = open(os.path.join(tmp, "out.log"), "ab")
ERR = open(os.path.join(tmp, "err.log"), "ab")


def start_router():
    return subprocess.Popen([sys.executable, "-X", "utf8", "chain_router.py", "--no-browser"],
                            cwd=tmp, stdout=OUT, stderr=ERR,
                            creationflags=0x00000008 | 0x00000200)


def wait_port(port, secs=15):
    end = time.time() + secs
    while time.time() < end:
        s = socket.socket()
        s.settimeout(0.3)
        try:
            s.connect(("127.0.0.1", port))
            return True
        except OSError:
            time.sleep(0.2)
        finally:
            s.close()
    return False


def get(path):
    req = urllib.request.Request("http://127.0.0.1:%d%s" % (RT_PORT, path),
                                 headers={"Origin": "http://127.0.0.1:%d" % RT_PORT})
    return json.loads(urllib.request.urlopen(req, timeout=15).read().decode())


proc = start_router()
try:
    check("路由起来了", wait_port(RT_PORT))

    req = urllib.request.Request(
        "http://127.0.0.1:%d/v1/chat/completions" % RT_PORT,
        data=json.dumps({"model": "t", "stream": True,
                         "messages": [{"role": "user", "content": "你好"}]}).encode(),
        headers={"Content-Type": "application/json", "Authorization": "Bearer " + KEY})
    raw = urllib.request.urlopen(req, timeout=30).read().decode("utf-8", "replace")
    check("请求最终成功", "好了" in raw, raw[:80])
    check("上游被叫了 3 次", Up.calls[0] == 3, Up.calls[0])

    st = get("/_state")
    logs = st.get("logs") or []
    check("记录只有一行（不是每次尝试一行）", len(logs) == 1, len(logs))
    row = logs[0] if logs else {}
    att = row.get("attempts") or []
    check("这行带内部明细", len(att) == 3, len(att))
    check("最终成员是第三个", row.get("member") == "fake/m3", row.get("member"))
    if len(att) == 3:
        check("第 1 次记成失败 quota", att[0].get("ok") is False and att[0].get("kind") == "quota",
              att[0])
        check("第 2 次记成失败 transient",
              att[1].get("ok") is False and att[1].get("kind") == "transient", att[1])
        check("第 3 次记成成功", att[2].get("ok") is True, att[2])
        check("失败原因不是空的", bool(att[0].get("why")) and bool(att[1].get("why")),
              (att[0].get("why"), att[1].get("why")))
        check("浏览器拿到的是转过的次数 2",
              len([a for a in att if not a.get("ok") and not a.get("skip")]) == 2)
    check("成功行的 ok 标记是 true", row.get("ok") is True, row.get("ok"))

    # 重启后明细还在（说明跟着 calls.jsonl 存了）
    proc.terminate()
    proc.wait(timeout=10)
    time.sleep(1)
    proc = start_router()
    check("重启后路由又起来了", wait_port(RT_PORT))
    st2 = get("/_state")
    row2 = (st2.get("logs") or [{}])[0]
    check("重启后明细还在", len(row2.get("attempts") or []) == 3,
          len(row2.get("attempts") or []))
    check("重启后成功行的 ok 还是 true", row2.get("ok") is True, row2.get("ok"))
finally:
    try:
        proc.terminate()
        proc.wait(timeout=10)
    except Exception:
        pass
    up.shutdown()
    OUT.close()
    ERR.close()

print("\n失败 %d 项" % len(fails))
sys.exit(1 if fails else 0)
