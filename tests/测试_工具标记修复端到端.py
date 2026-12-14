# -*- coding: utf-8 -*-
"""工具标记修复的端到端测试：假上游 + 真路由（临时目录、临时端口）。

场景：
  1. 非流式：正文里整块漏出工具调用标记 → 路由修成真 tool_calls、正文清干净、
     finish_reason 变 tool_calls。
  2. 流式：标记被切在两帧中间，而收尾那一帧同时带着上游自己的 tool_calls
     → 两条调用都要在、索引不能撞、参数都得是合法 JSON。
  3. 流式：[DONE] 前没有 finish 且标记没收尾 → 原样吐回来，不许吞字节。
  4. 请求没声明 tools → 一个字节都不许动（原样透传）。
"""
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

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
UP_PORT = 18892
RT_PORT = 18893
NL = chr(10)

MARKUP = NL.join([
    "<iquest_tool_call>",
    "<arg_key>name</arg_key>",
    "<arg_value>get_weather</arg_value>",
    "<arg_key>arguments</arg_key>",
    '<arg_value>{"city":"Beijing"}</arg_value>',
    "</iquest_tool_call>",
])

TOOLS = [{"type": "function", "function": {"name": "get_weather", "parameters": {"type": "object"}}},
         {"type": "function", "function": {"name": "Read", "parameters": {"type": "object"}}}]

SEQ = {"mode": "nonstream"}
seen = []


def sse(obj):
    return ("data: " + json.dumps(obj, ensure_ascii=False) + "\n\n").encode("utf-8")


def chunk(content=None, tool=None, fr=None):
    d = {}
    if content is not None:
        d["content"] = content
    if tool is not None:
        d["tool_calls"] = tool
    return {"id": "x", "object": "chat.completion.chunk", "model": "m1",
            "choices": [{"index": 0, "delta": d, "finish_reason": fr}]}


class Up(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(n) or b"{}")
        seen.append(bool(body.get("tools")))
        mode = SEQ["mode"]
        if not body.get("stream"):
            msg = {"role": "assistant", "content": "好的。" + MARKUP + "完毕。"}
            out = {"id": "c1", "object": "chat.completion", "model": "m1",
                   "choices": [{"index": 0, "finish_reason": "stop", "message": msg}],
                   "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}}
            raw = json.dumps(out, ensure_ascii=False).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Connection", "close")
        self.end_headers()
        if mode == "stream_split":
            cut = 12
            frames = [
                chunk("我查一下。"),
                chunk(MARKUP[:cut]),
                chunk(MARKUP[cut:] + NL,
                      tool=[{"index": 0, "id": "c9", "type": "function",
                             "function": {"name": "Read", "arguments": "{}"}}]),
                chunk(fr="tool_calls"),
            ]
        elif mode == "stream_unclosed":
            frames = [chunk("我查一下。"), chunk(MARKUP[:40])]
        else:
            frames = [chunk("你好。"), chunk(fr="stop")]
        for f in frames:
            self.wfile.write(sse(f))
            self.wfile.flush()
        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()


def start_up():
    srv = ThreadingHTTPServer(("127.0.0.1", UP_PORT), Up)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def run_router(tmp):
    os.makedirs(tmp, exist_ok=True)
    shutil.copy(os.path.join(ROOT, "chain_router.py"), os.path.join(tmp, "chain_router.py"))
    shutil.copytree(os.path.join(ROOT, "router"), os.path.join(tmp, "router"),
                    ignore=shutil.ignore_patterns("__pycache__"), dirs_exist_ok=True)
    c = {
        "listen_port": RT_PORT, "listen_key": "t0k",
        "silent_timeout": 15, "fail_threshold": 99, "max_concurrency": 4,
        "providers": {"fake": {"base": "http://127.0.0.1:%d/v1" % UP_PORT,
                               "key": "x", "label": "fake"}},
        "chains": {"t1": ["fake/m1"]},
        "default_chain": "t1",
        "dsml_wakeup": False, "tool_markup_repair": True, "hold_tool_calls": True,
    }
    json.dump(c, open(os.path.join(tmp, "config.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=1)
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1")
    p = subprocess.Popen([sys.executable, "-X", "utf8", "chain_router.py", "--no-browser"],
                         cwd=tmp, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env)
    time.sleep(2.5)
    return p


def ask(stream, tools=True):
    body = {"model": "t1", "stream": stream, "max_tokens": 100,
            "messages": [{"role": "user", "content": "查一下北京天气"}]}
    if tools:
        body["tools"] = TOOLS
    req = urllib.request.Request("http://127.0.0.1:%d/v1/chat/completions" % RT_PORT,
                                 data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json",
                                          "Authorization": "Bearer t0k"})
    if not stream:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read())
    content, calls, err = [], {}, None
    with urllib.request.urlopen(req, timeout=60) as r:
        for raw in r:
            s = raw.strip()
            if not s.startswith(b"data:"):
                continue
            p = s[5:].strip()
            if p == b"[DONE]":
                break
            try:
                o = json.loads(p)
            except Exception:
                continue
            if o.get("error"):
                err = o["error"]
            ch = (o.get("choices") or [{}])[0] or {}
            d = ch.get("delta") or {}
            if d.get("content"):
                content.append(d["content"])
            for tc in (d.get("tool_calls") or []):
                k = tc.get("index")
                slot = calls.setdefault(k, {"name": "", "args": ""})
                fn = tc.get("function") or {}
                if fn.get("name"):
                    slot["name"] += fn["name"]
                if fn.get("arguments"):
                    slot["args"] += fn["arguments"]
    return {"content": "".join(content), "calls": calls, "error": err}


ok = 0
bad = []


def check(name, cond, detail=""):
    global ok
    if cond:
        ok += 1
    else:
        bad.append(name)
        print("FAIL %s %s" % (name, detail))


def main():
    start_up()
    tmp = tempfile.mkdtemp(prefix="crt-markup-")
    proc = run_router(tmp)
    try:
        # 1. 非流式
        SEQ["mode"] = "nonstream"
        o = ask(False)
        ch = o["choices"][0]
        msg = ch["message"]
        tcs = msg.get("tool_calls") or []
        check("1 修出调用", len(tcs) == 1 and tcs[0]["function"]["name"] == "get_weather", tcs)
        check("1 参数是 JSON", json.loads(tcs[0]["function"]["arguments"])["city"] == "Beijing")
        check("1 finish", ch.get("finish_reason") == "tool_calls", ch.get("finish_reason"))
        check("1 正文清干净", "iquest" not in (msg.get("content") or ""), msg.get("content"))
        check("1 正文留住", "好的。" in (msg.get("content") or "")
              and "完毕。" in (msg.get("content") or ""), msg.get("content"))

        # 2. 流式：跨帧标记 + 收尾同帧自带上游调用
        SEQ["mode"] = "stream_split"
        o2 = ask(True)
        names = [v["name"] for v in o2["calls"].values()]
        check("2 两条都在", sorted(names) == ["Read", "get_weather"], names)
        check("2 索引不撞", len(o2["calls"]) == 2, o2["calls"].keys())
        for k, v in o2["calls"].items():
            try:
                json.loads(v["args"])
                good = True
            except Exception:
                good = False
            check("2 参数可解析 idx=%s" % k, good, v["args"])
        check("2 正文不泄漏", "iquest" not in o2["content"], o2["content"])
        check("2 正文留住", "我查一下。" in o2["content"], o2["content"])
        check("2 没有错误帧", o2["error"] is None, o2["error"])

        # 3. [DONE] 前没 finish、标记也没收尾 → 原样吐回来
        SEQ["mode"] = "stream_unclosed"
        o3 = ask(True)
        check("3 字节不丢", "<iquest_tool_call>" in o3["content"], o3["content"])
        check("3 不许造调用", not o3["calls"], o3["calls"])

        # 4. 没声明 tools：一个字节都不许动
        SEQ["mode"] = "stream_split"
        o4 = ask(True, tools=False)
        check("4 原样透传", "<arg_key>name</arg_key>" in o4["content"], o4["content"][:120])
        check("4 不造调用", "get_weather" not in [v["name"] for v in o4["calls"].values()],
              o4["calls"])

        SEQ["mode"] = "nonstream"
        o5 = ask(False, tools=False)
        m5 = o5["choices"][0]["message"]
        check("4b 非流式原样", "<iquest_tool_call>" in (m5.get("content") or ""), m5.get("content"))
        check("4b 非流式不造", not (m5.get("tool_calls") or []), m5.get("tool_calls"))
    finally:
        try:
            proc.terminate()
            proc.wait(timeout=8)
        except Exception:
            pass
        try:
            shutil.rmtree(tmp, ignore_errors=True)
        except Exception:
            pass

    print("")
    if bad:
        print("失败 %d 项 / 通过 %d 项" % (len(bad), ok))
        return 1
    print("全部通过：%d 项" % ok)
    return 0


if __name__ == "__main__":
    sys.exit(main())
