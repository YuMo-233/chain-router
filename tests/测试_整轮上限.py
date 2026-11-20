"""冒烟：流式「细水长流」必须被整轮上限掐断。

现场：某个上游每隔 40 秒才挤一帧。因为帧间隔低于静默超时（45 秒），
它永远不算「超时」，于是请求可以无限读下去——线程、并发名额、上游连接
一直占着，客户端看到的是「请求永不结束」。request_timeout（页面上叫
「一个成员最长读多久」）本来就是整轮总时长上限，必须真的生效。

这套配置刻意：silent=2（小）、request_timeout=6（整轮的硬上限）、
chain_timeout=0 且保险丝也设得很长（60），确保掐断请求的只能是整轮上限，
不是静默、也不是保险丝，避免测错东西。

跑法：python 测试_整轮上限.py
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
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

UP_PORT = 18895
RT_PORT = 18894
KEY = "t0k"
fails = []


def check(label, cond, extra=""):
    print(("ok   " if cond else "FAIL ") + label + (("  " + str(extra)) if extra else ""),
          flush=True)
    if not cond:
        fails.append(label)


class Up(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    hits = {}

    def log_message(self, *a):
        pass

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        try:
            model = str(json.loads(self.rfile.read(n)).get("model") or "")
        except Exception:
            model = ""
        Up.hits[model] = Up.hits.get(model, 0) + 1
        if model != "dribble":
            # 正常成员：很快吐两帧正文 + finish + [DONE]（请求都是流式）
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            for frame in (
                {"id": "x", "object": "chat.completion.chunk",
                 "choices": [{"index": 0, "delta": {"content": "好"}, "finish_reason": None}]},
                {"id": "x", "object": "chat.completion.chunk",
                 "choices": [{"index": 0, "delta": {"content": "了"}, "finish_reason": None}]},
                {"id": "x", "object": "chat.completion.chunk",
                 "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]},
            ):
                self.wfile.write(b"data: " + json.dumps(frame, ensure_ascii=False).encode()
                                 + b"\n\n")
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()
            return
        # 细水长流：每隔 1 秒挤一帧，帧间隔 < silent，永远不触发静默超时
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        i = 0
        while i <= 60:
            frame = {"id": "chatcmpl-x", "object": "chat.completion.chunk",
                     "choices": [{"index": 0, "delta": {"content": "x"},
                                  "finish_reason": None}]}
            try:
                self.wfile.write(b"data: " + json.dumps(frame, ensure_ascii=False).encode()
                                 + b"\n\n")
                self.wfile.flush()
            except Exception:
                return            # 对端关了就走
            i += 1
            time.sleep(1)
        try:
            self.wfile.write(b"data: [DONE]\n\n")
        except Exception:
            pass


def free_port(p):
    s = socket.socket()
    try:
        s.bind(("127.0.0.1", p))
        return True
    except OSError:
        return False
    finally:
        s.close()


tmp = os.path.join(tempfile.gettempdir(), "crt_cap")
shutil.rmtree(tmp, ignore_errors=True)
os.makedirs(tmp)
shutil.copy(os.path.join(ROOT, "chain_router.py"), os.path.join(tmp, "chain_router.py"))
shutil.copytree(os.path.join(ROOT, "router"), os.path.join(tmp, "router"),
                ignore=shutil.ignore_patterns("__pycache__"))

cfg = {
    "listen_port": RT_PORT, "listen_key": KEY, "max_concurrency": 8,
    "fail_threshold": 1,
    # silent 很小、request_timeout 是整轮硬上限；保险丝故意设很长，
    # 保证掐断的是「整轮上限」而不是保险丝
    "silent_timeout": 2, "plain_first_timeout": 5, "request_timeout": 6,
    "chain_timeout": 0, "chain_fuse": 60,
    "retry_rounds": 0, "demote_seconds": 60, "session_affinity": False,
    "providers": {"fake": {"base": "http://127.0.0.1:%d/v1" % UP_PORT, "key": "k"}},
    "chains": {"drib": ["fake/dribble"], "fastg": ["fake/fast"]},
    "default_chain": "drib",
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


def ask_stream(model, timeout=40):
    body = {"model": model, "stream": True,
            "messages": [{"role": "user", "content": "你好"}]}
    req = urllib.request.Request(
        "http://127.0.0.1:%d/v1/chat/completions" % RT_PORT,
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json", "Authorization": "Bearer " + KEY})
    t0 = time.time()
    try:
        r = urllib.request.urlopen(req, timeout=timeout)
        data = r.read().decode("utf-8", "replace")
        return r.getcode(), data, time.time() - t0
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace"), time.time() - t0


proc = start_router()
try:
    check("路由起来了", wait_port(RT_PORT))

    print("---- 细水长流：整轮上限到点必须收手 ----")
    code, raw, secs = ask_stream("drib")
    # 出过字 → 走流式收尾，带截断/整轮说明 + [DONE]；不会无限读下去
    check("请求在整轮上限附近结束（不会一直读下去）", secs < 15, round(secs, 1))
    check("确实读过一段（不是首字前就掐）", secs >= 4, round(secs, 1))
    check("收尾有明确说明（整轮超时/内容可能不完整）",
          "整轮" in raw or "不完整" in raw, raw[-160:])
    check("发了 [DONE] 收尾", raw.rstrip().endswith("[DONE]"), raw[-40:])

    print("---- 好模型照常：6 秒上限不影响正常请求 ----")
    code2, raw2, secs2 = ask_stream("fastg")
    check("正常成员不被整轮上限误伤",
          code2 == 200 and '"好"' in raw2 and '"了"' in raw2 and raw2.rstrip().endswith("[DONE]"),
          (code2, raw2[-60:]))
finally:
    try:
        proc.terminate()
        proc.wait(timeout=10)
    except Exception:
        pass
    up.shutdown()
    OUT.close()
    ERR.close()
    try:
        shutil.rmtree(tmp)
    except Exception:
        pass

print("\n失败 %d 项" % len(fails))
sys.exit(1 if fails else 0)
