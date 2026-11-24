# -*- coding: utf-8 -*-
"""系统提示词注入端到端：真路由进程 + 假上游，验证嘱咐真的拼进发出去的 system。

验证：
  1. 预设开关开 + 没有组配置 → 上游收到的 system 末尾多一行嘱咐
  2. 组开关关 → 上游收到的请求里一个字都不多
  3. 组框有字 → 顶替预设（上游收到组框的话，不是预设）
  4. 客户端没带 system → 新建一条插最前
  5. 测速请求不注入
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

SRC = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
UP_PORT, RT_PORT = 18897, 18896
fails = []

# 上游收到的所有请求体，按顺序存在这里
SEEN = []


def check(label, cond, extra=""):
    print(("ok   " if cond else "FAIL ") + label + (("  " + extra) if extra else ""))
    if not cond:
        fails.append(label)


def sse(o):
    return ("data: " + json.dumps(o, ensure_ascii=False) + "\n\n").encode()


class Up(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n)
        try:
            SEEN.append(json.loads(raw.decode("utf-8")))
        except Exception:
            SEEN.append({})
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Connection", "close")
        self.end_headers()
        frames = [{"content": "回答"}, {"finish_reason": "stop"}]
        for f in frames:
            self.wfile.write(sse({"id": "x", "object": "chat.completion.chunk", "model": "m1",
                                  "choices": [{"index": 0, "delta": f,
                                               "finish_reason": f.get("finish_reason")}],
                                  "usage": {"completion_tokens": 10}
                                  if f.get("finish_reason") else None}))
            self.wfile.flush()
        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()


def chat(messages, model="t1"):
    body = {"model": model, "stream": True, "max_tokens": 50, "messages": messages}
    req = urllib.request.Request("http://127.0.0.1:%d/v1/chat/completions" % RT_PORT,
                                 data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json",
                                          "Authorization": "Bearer t0k"})
    with urllib.request.urlopen(req, timeout=30) as r:
        r.read()


def post_config(cfg):
    """直接改配置：读现有 config.json、合并、写回，再等热重载。"""
    p = os.path.join(tmp, "config.json")
    with open(p, encoding="utf-8") as f:
        cur = json.load(f)
    cur.update(cfg)
    with open(p, "w", encoding="utf-8") as f:
        json.dump(cur, f, ensure_ascii=False, indent=1)
    time.sleep(1.2)      # 等热重载轮询扫到


tmp = os.path.join(tempfile.gettempdir(), "crt_inject_e2e")
shutil.rmtree(tmp, ignore_errors=True)
os.makedirs(tmp)
shutil.copytree(os.path.join(SRC, "router"), os.path.join(tmp, "router"),
                ignore=shutil.ignore_patterns("__pycache__"))
shutil.copy(os.path.join(SRC, "chain_router.py"), tmp)
json.dump({"listen_port": RT_PORT, "listen_key": "t0k", "silent_timeout": 10,
           "providers": {"fake": {"pid": "p_aaaabbbb", "base": "http://127.0.0.1:%d/v1" % UP_PORT,
                                  "key": "x", "label": "fake"}},
           "chains": {"t1": ["p_aaaabbbb/m1"]}, "aliases": {}, "default_chain": "t1",
           "thinking_as_content": False, "max_concurrency": 4, "fail_threshold": 99},
          open(os.path.join(tmp, "config.json"), "w", encoding="utf-8"),
          ensure_ascii=False, indent=1)

up = ThreadingHTTPServer(("127.0.0.1", UP_PORT), Up)
threading.Thread(target=up.serve_forever, daemon=True).start()
env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1")
proc = subprocess.Popen([sys.executable, "-X", "utf8", "chain_router.py", "--no-browser"], cwd=tmp,
                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env)
try:
    time.sleep(2.5)

    # ---- 1. 预设开：system 末尾多一行 ----
    SEEN.clear()
    post_config({"system_inject": {"on": True, "text": "思考保持简短。"},
                 "system_inject_by_chain": {}})
    chat([{"role": "system", "content": "你是助手"},
          {"role": "user", "content": "你好"}])
    time.sleep(0.3)
    sys0 = (SEEN[-1].get("messages") or [{}])[0]
    check("预设开 → system 末尾追加嘱咐", sys0.get("content", "").endswith("思考保持简短。"),
          repr(sys0.get("content")))
    check("预设开 → 原有 system 内容还在", "你是助手" in sys0.get("content", ""))

    # ---- 2. 组开关关：一个字都不多 ----
    SEEN.clear()
    post_config({"system_inject": {"on": True, "text": "思考保持简短。"},
                 "system_inject_by_chain": {"t1": {"on": False, "text": ""}}})
    chat([{"role": "system", "content": "你是助手"},
          {"role": "user", "content": "你好"}])
    time.sleep(0.3)
    sys0 = (SEEN[-1].get("messages") or [{}])[0]
    check("组开关关 → 不注入", sys0.get("content") == "你是助手", repr(sys0.get("content")))

    # ---- 3. 组框有字：顶替预设 ----
    SEEN.clear()
    post_config({"system_inject": {"on": True, "text": "预设的话"},
                 "system_inject_by_chain": {"t1": {"on": True, "text": "组自己的话"}}})
    chat([{"role": "system", "content": "你是助手"},
          {"role": "user", "content": "你好"}])
    time.sleep(0.3)
    sys0 = (SEEN[-1].get("messages") or [{}])[0]
    c = sys0.get("content", "")
    check("组框有字 → 用组框的话", c.endswith("组自己的话"), repr(c))
    check("组框有字 → 预设没拼接", "预设的话" not in c, repr(c))

    # ---- 4. 没带 system：新建插最前 ----
    SEEN.clear()
    post_config({"system_inject": {"on": True, "text": "嘱咐"},
                 "system_inject_by_chain": {}})
    chat([{"role": "user", "content": "你好"}])
    time.sleep(0.3)
    m0 = (SEEN[-1].get("messages") or [{}])[0]
    check("没带 system → 新建插最前",
          m0.get("role") == "system" and m0.get("content") == "嘱咐", repr(m0))

    # ---- 5. 测速不注入 ----
    SEEN.clear()
    try:
        req = urllib.request.Request("http://127.0.0.1:%d/_speed?member=%s" % (RT_PORT, "p_aaaabbbb/m1"),
                                     headers={"Authorization": "Bearer t0k",
                                              "Origin": "http://127.0.0.1:%d" % RT_PORT})
        with urllib.request.urlopen(req, timeout=40) as r:
            r.read()
    except Exception as e:
        print("（测速接口没打通，跳过这条：%s）" % e)
    time.sleep(0.3)
    if SEEN:
        ms = SEEN[-1].get("messages") or []
        joined = " ".join(str(m.get("content") or "") for m in ms)
        check("测速不注入嘱咐", "嘱咐" not in joined, joined[:200])
    else:
        print("（测速没打上游，跳过）")
finally:
    try:
        proc.terminate()
        proc.wait(timeout=5)
    except Exception:
        pass
    up.shutdown()
    time.sleep(0.3)
    shutil.rmtree(tmp, ignore_errors=True)

print("\n=== 结果 ===")
print("FAIL: %d" % len(fails))
if fails:
    for f in fails:
        print("  -", f)
    sys.exit(1)