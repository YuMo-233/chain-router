# -*- coding: utf-8 -*-
"""中间错误不穿透回归（问题 B）。

重试/换人是网关内部的行为，错误应由网关内部消化：换人成功后客户端只拿正常
结果，拿不到「已自动换人重试」这类中间提示；全部尝试都失败、兜不住时，客户端
只拿一次最终结论，逐条中间原因只进网关日志，不写进错误正文。

验证：
  1. 文案层：客户端可见文案不描述网关内部动作
  2. 端到端：瞬时故障 → 换人成功，客户端拿到正常结果、零错误帧、无内部动作字样
  3. 端到端：全组失败 → 客户端只拿到一条终局结论，逐条原因只在网关日志
"""
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import router.core as C

PASS, FAIL = [], []

TRANSIENT_MSG = "上游暂时不可用，请稍后重试"


def check(label, cond, extra=None):
    (PASS if cond else FAIL).append(label)
    print(("ok   " if cond else "FAIL ") + label
          + ("" if cond or extra is None else "  " + str(extra)))


print("=== 1. 文案层：不描述网关内部动作 ===")
check("transient 文案是客户端可观测状态", C.client_error_message("transient") == TRANSIENT_MSG, C.client_error_message("transient"))
check("transient 文案不含「换人」", "换人" not in TRANSIENT_MSG)
check("死循环文案不含「换人」", "换人" not in C.REASONING_LOOP_TEXT, C.REASONING_LOOP_TEXT)
LOOP = "p_x/loomy/m1（模型思考陷入病态重复）"
check("明细文案不含「换人」", "换人" not in C.clean_tried([LOOP])[0], C.clean_tried([LOOP])[0])


def sse(o):
    return ("data: " + json.dumps(o, ensure_ascii=False) + "\n\n").encode()


def chunk(content=None, fr=None):
    dlt = {}
    if content is not None:
        dlt["content"] = content
    return {"id": "x", "object": "chat.completion.chunk", "model": "m",
            "choices": [{"index": 0, "delta": dlt, "finish_reason": fr}]}


ERR_TRANSIENT = {"error": {"message": "HTTP 429 service unavailable", "type": "server_error", "code": "rate_limit"}}
ERR_QUOTA = {"error": {"message": "insufficient_quota 余额不足，请充值", "type": "insufficient_quota", "code": "quota_exceeded"}}


class Bad(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Connection", "close")
        self.end_headers()
        for f in [chunk("部分正文"), ERR_TRANSIENT]:
            self.wfile.write(sse(f))
            self.wfile.flush()
            time.sleep(0.02)
        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()


class Good(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Connection", "close")
        self.end_headers()
        for f in [chunk("完整回答"), chunk(fr="stop")]:
            self.wfile.write(sse(f))
            self.wfile.flush()
            time.sleep(0.02)
        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()


class Quota(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(sse(ERR_QUOTA))
        self.wfile.flush()
        time.sleep(0.02)
        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()


def _free_port():
    import socket
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p
BAD_PORT, GOOD_PORT, Q1_PORT, Q2_PORT, RT_PORT = (_free_port() for _ in range(5))


def chat(model):
    req = urllib.request.Request("http://127.0.0.1:%d/v1/chat/completions" % RT_PORT,
                                 data=json.dumps({"model": model, "stream": True, "max_tokens": 50,
                                                  "messages": [{"role": "user", "content": "你好"}]}).encode(),
                                 headers={"Content-Type": "application/json", "Authorization": "Bearer t0k"})
    try:
        with urllib.request.urlopen(req, timeout=40) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        # 终局失败按 HTTP 状态码回包（429/503 等），不是 SSE；body 才是错误正文
        return e.code, e.read().decode("utf-8", "replace")


def frames(raw):
    out = []
    for part in raw.split("data: ")[1:]:
        part = part.strip()
        if part == "[DONE]":
            continue
        try:
            out.append(json.loads(part))
        except Exception:
            pass
    return out


tmp = os.path.join(tempfile.gettempdir(), "crt_miderror")
shutil.rmtree(tmp, ignore_errors=True)
os.makedirs(tmp)
shutil.copytree(os.path.join(ROOT, "router"), os.path.join(tmp, "router"), ignore=shutil.ignore_patterns("__pycache__"))
shutil.copy(os.path.join(ROOT, "chain_router.py"), tmp)
json.dump({"listen_port": RT_PORT, "listen_key": "t0k", "silent_timeout": 10,
           "providers": {"bad": {"pid": "p_00000001", "base": "http://127.0.0.1:%d/v1" % BAD_PORT, "key": "x", "label": "bad"},
                         "good": {"pid": "p_00000002", "base": "http://127.0.0.1:%d/v1" % GOOD_PORT, "key": "x", "label": "good"},
                         "q1": {"pid": "p_00000003", "base": "http://127.0.0.1:%d/v1" % Q1_PORT, "key": "x", "label": "q1"},
                         "q2": {"pid": "p_00000004", "base": "http://127.0.0.1:%d/v1" % Q2_PORT, "key": "x", "label": "q2"}},
           "chains": {"t1": ["p_00000001/m1", "p_00000002/m1"], "t2": ["p_00000003/m1", "p_00000004/m1"]},
           "aliases": {}, "default_chain": "t1", "max_concurrency": 4, "fail_threshold": 99},
          open(os.path.join(tmp, "config.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
logf = open(os.path.join(tmp, "out.log"), "wb")
servers = [ThreadingHTTPServer(("127.0.0.1", p), h) for p, h in
           [(BAD_PORT, Bad), (GOOD_PORT, Good), (Q1_PORT, Quota), (Q2_PORT, Quota)]]
for s in servers:
    threading.Thread(target=s.serve_forever, daemon=True).start()
env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1")
proc = subprocess.Popen([sys.executable, "-X", "utf8", "chain_router.py", "--no-browser"],
                        cwd=tmp, stdout=logf, stderr=subprocess.STDOUT, env=env)
try:
    time.sleep(2.5)

    print("=== 2. 端到端：瞬时故障 → 换人成功 ===")
    status1, raw1 = chat("t1")
    fs1 = frames(raw1)
    text1 = "".join(f.get("choices", [{}])[0].get("delta", {}).get("content", "") for f in fs1 if f.get("choices"))
    errs1 = [f for f in fs1 if "error" in f]
    check("客户端拿到正常结果（两段正文都在）", "部分正文" in text1 and "完整回答" in text1, text1[:120])
    check("客户端零错误帧", not errs1, errs1)
    check("客户端不收到中间错误文案", "已自动换人重试" not in raw1 and "换人重试" not in raw1, raw1[:160])

    print("=== 3. 端到端：全组失败 → 单条终局结论 ===")
    status2, raw2 = chat("t2")
    # 终局失败可能走 HTTP 错误响应（JSON），也可能走 SSE 错误帧，两种都认
    try:
        j2 = json.loads(raw2)
    except Exception:
        j2 = None
    if isinstance(j2, dict) and "error" in j2:
        errs2 = [j2]
    else:
        errs2 = [f for f in frames(raw2) if "error" in f]
    check("客户端只拿到一条终局错误", len(errs2) == 1, len(errs2))
    check("终局失败有明确状态码", status2 >= 400, status2)
    if errs2:
        msg2 = errs2[0]["error"].get("message", "")
        check("终局错误不含内部动作字样", "换人" not in msg2 and "重试" not in msg2, msg2)
        check("终局错误不含逐条中间原因", "试过" not in msg2, msg2)
        check("终局错误保留可执行信息", bool(errs2[0]["error"].get("type")), errs2[0]["error"])
    logf.flush()
    lg = open(os.path.join(tmp, "out.log"), "r", encoding="utf-8", errors="replace").read()
    check("逐条中间原因只进网关日志", "逐成员原因" in lg, lg[-200:])
finally:
    proc.terminate()
    try:
        proc.wait(timeout=5)
    except Exception:
        proc.kill()
    logf.close()
    for s in servers:
        s.shutdown()
    shutil.rmtree(tmp, ignore_errors=True)

print("\n%d 通过 / %d 失败" % (len(PASS), len(FAIL)))
if FAIL:
    print("失败项：" + "；".join(FAIL))
    sys.exit(1)
