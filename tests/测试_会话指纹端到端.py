# -*- coding: utf-8 -*-
"""会话指纹端到端：真路由进程 + 假上游，验证「同一个会话的连续请求认出同一个短号」。

验四件事：
  1. 同一轮对话往后追加，短号不变；换一轮新对话，短号就换。
  2. /_session_history 能翻出这个会话的全部记录，时间倒序、分页可调。
  3. 登记表落盘，重启后同一个会话还认得出原来的短号。
  4. 页面（主表）里「会话」列拿到的是真短号，不是空。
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
UP_PORT, RT_PORT = 18899, 18898
fails = []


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
        self.rfile.read(n)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Connection", "close")
        self.end_headers()
        frames = [{"content": "回答一句话"}, {"finish_reason": "stop"}]
        for f in frames:
            self.wfile.write(sse({"id": "x", "object": "chat.completion.chunk", "model": "m1",
                                  "choices": [{"index": 0, "delta": f,
                                               "finish_reason": f.get("finish_reason")}],
                                  "usage": {"completion_tokens": 1200}
                                  if f.get("finish_reason") else None}))
            self.wfile.flush()
        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()


def get(path):
    req = urllib.request.Request("http://127.0.0.1:%d%s" % (RT_PORT, path),
                                 headers={"Authorization": "Bearer t0k",
                                          "Origin": "http://127.0.0.1:%d" % RT_PORT})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read().decode())


def chat(messages):
    body = {"model": "t1", "stream": True, "max_tokens": 50, "messages": messages}
    req = urllib.request.Request("http://127.0.0.1:%d/v1/chat/completions" % RT_PORT,
                                 data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json",
                                          "Authorization": "Bearer t0k"})
    with urllib.request.urlopen(req, timeout=30) as r:
        r.read()


def conv_a(n):
    """A 会话的第 n 轮：把前面的问答一层层堆上去。
    内容故意短到 6 个字以内——页面「问的什么」默认只显示前 6 个字，
    太长的话每一轮截出来都一样，断言就没法分清了。"""
    ms = [{"role": "system", "content": "你是一个助手"}]
    for i in range(n):
        ms.append({"role": "user", "content": "问%dA" % i})
        ms.append({"role": "assistant", "content": "答%dA" % i})
    ms.append({"role": "user", "content": "问%dA" % n})
    return ms


def conv_b():
    return [{"role": "system", "content": "你是一个助手"},
            {"role": "user", "content": "问题B"}]


tmp = os.path.join(tempfile.gettempdir(), "crt_sess_e2e")
shutil.rmtree(tmp, ignore_errors=True)
os.makedirs(tmp)
shutil.copytree(os.path.join(SRC, "router"), os.path.join(tmp, "router"),
                ignore=shutil.ignore_patterns("__pycache__"))
shutil.copy(os.path.join(SRC, "chain_router.py"), tmp)
json.dump({"listen_port": RT_PORT, "listen_key": "t0k", "silent_timeout": 10,
           "providers": {"fake": {"base": "http://127.0.0.1:%d/v1" % UP_PORT,
                                  "key": "x", "label": "fake"}},
           "chains": {"t1": ["fake/m1"]}, "aliases": {}, "default_chain": "t1",
           "thinking_as_content": False, "max_concurrency": 4, "fail_threshold": 99},
          open(os.path.join(tmp, "config.json"), "w", encoding="utf-8"),
          ensure_ascii=False, indent=1)

up = ThreadingHTTPServer(("127.0.0.1", UP_PORT), Up)
threading.Thread(target=up.serve_forever, daemon=True).start()
env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1")
proc = subprocess.Popen([sys.executable, "-X", "utf8", "chain_router.py", "--no-browser"], cwd=tmp,
                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env)
sess_a = ""
try:
    time.sleep(2.5)
    chat(conv_a(0))          # A 第 1 轮
    chat(conv_a(1))          # A 第 2 轮
    chat(conv_b())           # B 第 1 轮
    time.sleep(0.4)

    logs = get("/_state")["logs"]
    check("3 条记录都带会话短号", len(logs) == 3 and all(x.get("sess") for x in logs),
          str([x.get("sess") for x in logs]))
    sa1, sa2, sb = logs[2]["sess"], logs[1]["sess"], logs[0]["sess"]
    sess_a = sa2
    check("A 的两轮认出同一个会话", sa1 == sa2, "%s vs %s" % (sa1, sa2))
    check("B 是新会话", sb != sa1, "%s vs %s" % (sb, sa1))
    check("A 的记录带 emoji", all(x.get("semoji") for x in logs[1:]),
          str([x.get("semoji") for x in logs]))
    check("A 两轮 emoji 相同", logs[1]["semoji"] == logs[2]["semoji"],
          str((logs[1]["semoji"], logs[2]["semoji"])))
    check("A 与 B emoji 不同", logs[0]["semoji"] != logs[1]["semoji"],
          str((logs[0]["semoji"], logs[1]["semoji"])))
    check("短号是 6 位十六进制", all(len(x) == 6 and all(c in "0123456789abcdef" for c in x)
                                for x in (sa1, sb)), str((sa1, sb)))

    h = get("/_session_history?sess=" + sess_a)
    check("会话历史翻出 A 的 2 条", h["ok"] and h["total"] == 2, str(h.get("total")))
    check("会话历史时间倒序（第 2 轮在前）", h["rows"][0]["ask"] == "问1A",
          h["rows"][0].get("ask"))
    check("会话历史行也带会话号", all(x.get("sess") == sess_a for x in h["rows"]))
    check("会话历史行带用量", all("tok" in x and "tin" in x for x in h["rows"]))

    p2 = get("/_session_history?sess=%s&page=2&size=1" % sess_a)
    check("分页生效：每页 1 条第 2 页", p2["page"] == 2 and p2["size"] == 1 and len(p2["rows"]) == 1,
          "%s/%s/%d" % (p2.get("page"), p2.get("size"), len(p2.get("rows") or [])))
    check("第 2 页是更早的那条", p2["rows"][0]["ask"] == "问0A",
          p2["rows"][0].get("ask"))

    miss = get("/_session_history?sess=nosuchsess")
    check("不存在的会话给空列表", miss["ok"] and miss["total"] == 0 and miss["rows"] == [])

    sp = os.path.join(tmp, "runtime", "sessions.json")
    time.sleep(2.5)          # 登记表有 2 秒节流
    check("sessions.json 落盘", os.path.exists(sp))
    if os.path.exists(sp):
        data = json.load(open(sp, encoding="utf-8"))
        check("落盘里能查到 A 的短号", sess_a in data, str(list(data)[:4]))
finally:
    proc.terminate()
    try:
        out = proc.communicate(timeout=5)[0].decode("utf-8", "replace")
    except Exception:
        out = ""
    up.shutdown()
    up.server_close()   # 只 shutdown 不停监听：端口还占着，重启时第二个服务抢不到

# 重启：同一个会话还认得出原来的短号（这正是「长期不调用也不忘」的那条）
up2 = ThreadingHTTPServer(("127.0.0.1", UP_PORT), Up)
threading.Thread(target=up2.serve_forever, daemon=True).start()
proc2 = subprocess.Popen([sys.executable, "-X", "utf8", "chain_router.py", "--no-browser"], cwd=tmp,
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env)
try:
    time.sleep(2.5)
    chat(conv_a(2))          # A 第 3 轮（重启之后）
    time.sleep(0.4)
    logs = get("/_state")["logs"]
    check("重启后 A 的第 3 轮仍认出原短号", logs[0]["sess"] == sess_a,
          "%s vs %s" % (logs[0].get("sess"), sess_a))
    h = get("/_session_history?sess=" + sess_a)
    check("重启后会话历史跨重启累计 3 条", h["total"] == 3, str(h.get("total")))
finally:
    proc2.terminate()
    try:
        proc2.communicate(timeout=5)
    except Exception:
        pass
    up2.shutdown()
    up2.server_close()

print("\n失败 %d 项" % len(fails))
sys.exit(1 if fails else 0)
