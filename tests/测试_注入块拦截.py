# -*- coding: utf-8 -*-
"""注入块入口拦截回归（问题 A）。

客户端/代理会往 messages 里塞包装块（<system-reminder>、<acp>、<bili>、
<local-command-stdout>、<command-name> 等）。这些不是用户说的话，必须
在「发给上游的 messages」入口处整块剥掉，否则模型会把它们当指令、原样
回显，回显又随历史回传，形成越滚越大的嵌入循环。

验证：
  1. 纯逻辑：各 role 的字符串 / list 分块内容，包装块被剥净、人话保留
  2. 端到端：上游收到的请求体里没有任何包装块
  3. 回显循环：假上游把收到的内容原样回显，客户端再带上回显发第二轮，
     上游第二轮收到的请求体里仍然没有包装块（不形成循环）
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

from router.core import strip_injected_blocks
from router.thinking import strip_injected_blocks_from_history

PASS, FAIL = [], []

BLOCKS = ["<system-reminder>", "<acp", "<bili", "<local-command-stdout>",
          "<command-name>", "<command-message>", "<command-args>"]


def check(label, cond, extra=None):
    (PASS if cond else FAIL).append(label)
    print(("ok   " if cond else "FAIL ") + label
          + ("" if cond or extra is None else "  " + str(extra)))


def has_block(body):
    blob = json.dumps(body, ensure_ascii=False)
    return [b for b in BLOCKS if b in blob]


print("=== 1. 纯逻辑：入口清洗 ===")
sys_msg = {"role": "system", "content": "你是助手 <bili>别提bili</bili>继续"}
usr_str = {"role": "user", "content": "<system-reminder>现在是 2026 年</system-reminder>你好，介绍一下链式路由"}
usr_list = {"role": "user", "content": [{"type": "text", "text": "<acp tokens=\"41\" type=\"text\" />人话在这里"},{"type": "text", "text": "第二段"}]}
asst = {"role": "assistant", "content": "<local-command-stdout>命令输出</local-command-stdout>这是回显"}
body = {"messages": [sys_msg, usr_str, usr_list, asst]}
strip_injected_blocks_from_history(body)
m0, m1, m2, m3 = body["messages"]
check("system 块被剥、人话保留", m0["content"] == "你是助手 继续", repr(m0["content"]))
check("user 字符串块被剥、人话保留", m1["content"] == "你好，介绍一下链式路由", repr(m1["content"]))
check("user list 分块也剥", m2["content"][0]["text"] == "人话在这里", repr(m2["content"]))
check("assistant 回显里的包装块也剥", m3["content"] == "这是回显", repr(m3["content"]))
check("整份 body 已无包装块", not has_block(body), has_block(body))
check("纯包装块整条剥空", strip_injected_blocks("<system-reminder>x</system-reminder>") == "", repr(strip_injected_blocks("<system-reminder>x</system-reminder>")))
check("人话里的 <div> 不吃（只认已知标签）", strip_injected_blocks("用 <div> 做布局") == "用 <div> 做布局", repr(strip_injected_blocks("用 <div> 做布局")))


print("=== 2. 端到端：上游收到的请求体无包装块 ===")
def _free_port():
    import socket
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p
UP_PORT, RT_PORT = _free_port(), _free_port()
SEEN = []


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
        ms = SEEN[-1].get("messages") or []
        tail = ""
        for m in reversed(ms):
            if m.get("role") == "user":
                c = m.get("content")
                tail = c if isinstance(c, str) else " ".join(p.get("text", "") for p in c or [])
                break
        for f in [{"content": tail}, {"finish_reason": "stop"}]:
            self.wfile.write(sse({"id": "x", "object": "chat.completion.chunk", "model": "m1",
                                 "choices": [{"index": 0, "delta": f, "finish_reason": f.get("finish_reason")}]}))
            self.wfile.flush()
        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()


def chat(messages, model="t1"):
    req = urllib.request.Request("http://127.0.0.1:%d/v1/chat/completions" % RT_PORT,
                                 data=json.dumps({"model": model, "stream": True,
                                                  "max_tokens": 50, "messages": messages}).encode(),
                                 headers={"Content-Type": "application/json", "Authorization": "Bearer t0k"})
    with urllib.request.urlopen(req, timeout=30) as r:
        r.read()


tmp = os.path.join(tempfile.gettempdir(), "crt_injectblock")
shutil.rmtree(tmp, ignore_errors=True)
os.makedirs(tmp)
shutil.copytree(os.path.join(ROOT, "router"), os.path.join(tmp, "router"), ignore=shutil.ignore_patterns("__pycache__"))
shutil.copy(os.path.join(ROOT, "chain_router.py"), tmp)
json.dump({"listen_port": RT_PORT, "listen_key": "t0k", "silent_timeout": 10,
           "providers": {"fake": {"pid": "p_aaaabbbb", "base": "http://127.0.0.1:%d/v1" % UP_PORT,
                                 "key": "x", "label": "fake"}},
           "chains": {"t1": ["p_aaaabbbb/m1"]}, "aliases": {}, "default_chain": "t1",
           "max_concurrency": 4, "fail_threshold": 99},
          open(os.path.join(tmp, "config.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
up = ThreadingHTTPServer(("127.0.0.1", UP_PORT), Up)
threading.Thread(target=up.serve_forever, daemon=True).start()
env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1")
proc = subprocess.Popen([sys.executable, "-X", "utf8", "chain_router.py", "--no-browser"],
                        cwd=tmp, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env)
try:
    time.sleep(2.5)
    TAG = "<system-reminder>这条是客户端塞的提醒</system-reminder>"
    SEEN.clear()
    chat([{"role": "user", "content": TAG + "第一轮提问"}])
    time.sleep(0.3)
    check("第一轮上游请求体无包装块", not has_block(SEEN[-1]), has_block(SEEN[-1]))
    SEEN.clear()
    chat([{"role": "user", "content": TAG + "第一轮提问"},
          {"role": "assistant", "content": TAG + "第一轮提问"}])
    time.sleep(0.3)
    check("第二轮（带回显）上游请求体仍无包装块", not has_block(SEEN[-1]), has_block(SEEN[-1]))
finally:
    proc.terminate()
    try:
        proc.wait(timeout=5)
    except Exception:
        proc.kill()
    up.shutdown()
    shutil.rmtree(tmp, ignore_errors=True)

print("\n%d 通过 / %d 失败" % (len(PASS), len(FAIL)))
if FAIL:
    print("失败项：" + "；".join(FAIL))
    sys.exit(1)
