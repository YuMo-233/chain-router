"""冒烟：流式整轮上限的「续期」与「保底」。

两个现场：
1. 出字流畅的长输出模型（每 1 秒挤一帧、一直在干活）不该被总时长腰斩——
   出字流畅自动续期，总时长最多 4 倍封顶（longrun 用例：10 帧跑完不被掐）。
2. 细水长流的上游就算帧间隔没超静默超时，也逃不过绝对封顶——续期不是
   无限续，6 秒总时长 × 4 = 24 秒封顶处照样收手（dribble 用例）。

这套配置刻意：silent=2（小，flow_gate = min(2,10) = 2）、request_timeout=6
（整轮窗口）、chain_timeout=0 且保险丝也设得很长（60），确保掐断请求的
只能是封顶，不是静默、也不是保险丝，避免测错东西。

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
        if model == "longrun":
            # 出字流畅的慢活：每 1 秒挤一帧，共 10 帧后正常收尾（约 11 秒）。
            # 旧行为会在 6 秒被总时长腰斩；续期生效后必须完整跑完。
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            try:
                for i in range(10):
                    frame = {"id": "chatcmpl-x", "object": "chat.completion.chunk",
                             "choices": [{"index": 0, "delta": {"content": "长"},
                                          "finish_reason": None}]}
                    self.wfile.write(b"data: " + json.dumps(frame, ensure_ascii=False).encode()
                                     + b"\n\n")
                    self.wfile.flush()
                    time.sleep(1)
                self.wfile.write(b"data: [DONE]\n\n")
                self.wfile.flush()
            except Exception:
                pass
            return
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
        # 细水长流：每隔 1 秒挤一帧，帧间隔 < flow_gate（min(2,10)=2），续期一直
        # 生效 → 在 6×4=24 秒的绝对封顶处被掐，而不是 6 秒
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
    "chains": {"drib": ["fake/dribble"], "fastg": ["fake/fast"],
               "longg": ["fake/longrun"]},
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

    print("---- 出字流畅：续期生效，11 秒的慢活完整跑完 ----")
    code3, raw3, secs3 = ask_stream("longg")
    check("长活不被 6 秒窗口腰斩（续期生效）", 9 <= secs3 < 20, round(secs3, 1))
    check("完整收尾，没有截断说明",
          "整轮" not in raw3 and "不完整" not in raw3, raw3[-160:])
    check("发了 [DONE] 收尾", raw3.rstrip().endswith("[DONE]"), raw3[-40:])

    print("---- 细水长流：续期到 4 倍封顶必须收手 ----")
    code, raw, secs = ask_stream("drib")
    # 帧间隔 1s ≤ flow_gate → 续期一直生效，在 6×4=24 秒封顶处收手
    check("请求在封顶附近结束（不会一直读下去）", 18 <= secs < 32, round(secs, 1))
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
