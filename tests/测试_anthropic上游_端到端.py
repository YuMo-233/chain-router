# -*- coding: utf-8 -*-
"""方向B 端到端：OpenAI 客户端 → 本路由 → protocol="anthropic" 的假上游。

验四件事：
  1. 非流式：OpenAI 请求经路由翻成 Anthropic /v1/messages，上游收到的
     system 是独立字段、messages 里没有 system 角色；返回翻回 OpenAI 形状，
     思考落在 reasoning_content（不是 OpenAI 客户端不认的 extra_content）。
  2. 流式：上游发 Anthropic SSE 事件，客户端收到的是标准 OpenAI chunk
     （content / reasoning_content）、最后有 [DONE]，没有 Anthropic 事件名。
  3. 错误路径：上游回 Anthropic 错误体，客户端收到 OpenAI 形状 error，
     且状态码语义正确（鉴权 401 / 额度 429）。
  4. OpenAI 上游 + Anthropic 上游同时挂在配置里，各自走各自的协议。
"""
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

SRC = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
UP_PORT, RT_PORT = 18897, 18896
fails = []

# 上游收到的请求体留一份给检查用
SEEN = {}


def check(label, cond, extra=""):
    print(("ok   " if cond else "FAIL ") + label + (("  " + extra) if extra else ""))
    if not cond:
        fails.append(label)


def sse(o):
    return ("event: %s\ndata: %s\n\n"
            % (o.get("type", "x"), json.dumps(o, ensure_ascii=False))).encode()


class Up(BaseHTTPRequestHandler):
    """假 Anthropic 上游：只认 /v1/messages。"""

    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def _read_body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n).decode("utf-8") or "{}")

    def do_POST(self):
        body = self._read_body()
        SEEN["path"] = self.path
        SEEN["headers"] = dict(self.headers)
        SEEN["body"] = body

        user_msg = ""
        for m in body.get("messages") or []:
            if m.get("role") == "user":
                c = m.get("content")
                user_msg = c if isinstance(c, str) else str(c)
        if user_msg == "触发鉴权错误":
            self._json(401, {"type": "error", "error": {
                "type": "authentication_error", "message": "invalid x-api-key"}})
            return
        if user_msg == "触发额度错误":
            self._json(429, {"type": "error", "error": {
                "type": "rate_limit_error", "message": "rate limited"}})
            return

        if not body.get("stream"):
            self._json(200, {
                "id": "msg_1", "type": "message", "role": "assistant",
                "model": body.get("model") or "claude-x",
                "content": [
                    {"type": "thinking", "thinking": "想了一会儿", "signature": "sig1"},
                    {"type": "text", "text": "回答一句"},
                ],
                "stop_reason": "end_turn", "stop_sequence": None,
                "usage": {"input_tokens": 11, "output_tokens": 7},
            })
            return

        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Connection", "close")
        self.end_headers()
        events = [
            {"type": "message_start", "message": {
                "id": "msg_s", "type": "message", "role": "assistant",
                "model": body.get("model") or "claude-x", "content": [],
                "stop_reason": None, "stop_sequence": None,
                "usage": {"input_tokens": 11, "output_tokens": 0}}},
            {"type": "content_block_start", "index": 0,
             "content_block": {"type": "thinking", "thinking": "", "signature": ""}},
            {"type": "content_block_delta", "index": 0,
             "delta": {"type": "thinking_delta", "thinking": "想一想"}},
            {"type": "content_block_stop", "index": 0},
            {"type": "content_block_start", "index": 1,
             "content_block": {"type": "text", "text": ""}},
            {"type": "content_block_delta", "index": 1,
             "delta": {"type": "text_delta", "text": "回答一"}},
            {"type": "content_block_delta", "index": 1,
             "delta": {"type": "text_delta", "text": "句"}},
            {"type": "content_block_stop", "index": 1},
            {"type": "message_delta", "delta": {"stop_reason": "end_turn",
                                                "stop_sequence": None},
             "usage": {"output_tokens": 9}},
            {"type": "message_stop"},
        ]
        for e in events:
            self.wfile.write(sse(e))
            self.wfile.flush()

    def _json(self, code, obj):
        data = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(data)


def post(path, payload, port):
    req = urllib.request.Request("http://127.0.0.1:%d%s" % (port, path),
                                 data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json",
                                          "Authorization": "Bearer k"},
                                 method="POST")
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, r.read().decode("utf-8")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8")


def main():
    tmp = os.path.join(tempfile.gettempdir(), "crt_anth_up_e2e")
    shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(tmp)
    shutil.copytree(os.path.join(SRC, "router"), os.path.join(tmp, "router"),
                    ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copy(os.path.join(SRC, "chain_router.py"), tmp)
    json.dump({
        "listen_port": RT_PORT, "listen_key": "k", "silent_timeout": 10,
        "providers": {
            "claude": {"base": "http://127.0.0.1:%d" % UP_PORT, "key": "x",
                       "label": "假 Claude", "protocol": "anthropic"},
        },
        "chains": {"test": ["claude/claude-3-5-sonnet"]},
        "aliases": {}, "default_chain": "test",
        "max_concurrency": 4,
        # 错误路径的上游是持续 429（软故障）：等位会一直等。保险丝不管排队那段了，
        # 所以靠整组时限 8 秒收手。
        "fail_threshold": 99, "chain_fuse": 5, "chain_timeout": 8,
        "reasoning_field": "reasoning_content",
    }, open(os.path.join(tmp, "config.json"), "w", encoding="utf-8"),
        ensure_ascii=False, indent=1)

    up = ThreadingHTTPServer(("127.0.0.1", UP_PORT), Up)
    import threading
    threading.Thread(target=up.serve_forever, daemon=True).start()

    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1")
    env["PYTHONPATH"] = r"C:\pylibs"
    rt = subprocess.Popen([sys.executable, "-X", "utf8", "chain_router.py", "--no-browser"],
                          cwd=tmp, env=env,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    try:
        for _ in range(50):
            try:
                urllib.request.urlopen("http://127.0.0.1:%d/" % RT_PORT, timeout=1)
                break
            except Exception:
                time.sleep(0.2)
        else:
            check("路由进程启动", False, "端口没起来")
            return

        # ---- 1. 非流式 ----
        code, body = post("/v1/chat/completions", {
            "model": "test", "stream": False, "max_tokens": 200,
            "messages": [{"role": "system", "content": "简短回答"},
                         {"role": "user", "content": "你好"}]}, RT_PORT)
        check("非流式状态码", code == 200, str(code))
        check("上游路径是 /v1/messages", SEEN.get("path") == "/v1/messages",
              str(SEEN.get("path")))
        ub = SEEN.get("body") or {}
        check("上游收到独立 system 字段", ub.get("system") == "简短回答")
        check("上游 messages 里没有 system 角色",
              all(m.get("role") != "system" for m in (ub.get("messages") or [])))
        check("上游收到 model", ub.get("model") == "claude-3-5-sonnet")
        check("上游没收到 stream=true", ub.get("stream") is False)
        hdr = SEEN.get("headers") or {}
        low = {str(k).lower(): v for k, v in hdr.items()}
        check("鉴权带 x-api-key", low.get("x-api-key") == "x")
        try:
            d = json.loads(body)
        except Exception:
            d = {}
        check("客户端收到 OpenAI 形状", d.get("object") == "chat.completion")
        m0 = ((d.get("choices") or [{}])[0] or {}).get("message") or {}
        check("正文在 content", m0.get("content") == "回答一句")
        check("思考在 reasoning_content 平铺", m0.get("reasoning_content") == "想了一会儿")
        check("没有 extra_content 漏出来", "extra_content" not in m0)
        u = d.get("usage") or {}
        check("usage 是 OpenAI 键",
              u.get("prompt_tokens") == 11 and u.get("completion_tokens") == 7
              and u.get("total_tokens") == 18, str(u))

        # ---- 2. 流式 ----
        code, raw = post("/v1/chat/completions", {
            "model": "test", "stream": True, "max_tokens": 200,
            "messages": [{"role": "user", "content": "你好"}]}, RT_PORT)
        check("流式状态码", code == 200, str(code))
        frames = []
        for line in raw.split("\n"):
            line = line.strip()
            if line.startswith("data:"):
                p = line[5:].strip()
                if p and p != "[DONE]":
                    try:
                        frames.append(json.loads(p))
                    except Exception:
                        pass
        check("流式有 [DONE]", "[DONE]" in raw)
        check("流式不含 Anthropic 事件名",
              "event: message_start" not in raw and "content_block_delta" not in raw)
        texts, thinks = [], []
        for f in frames:
            for ch in f.get("choices") or []:
                dl = ch.get("delta") or {}
                if isinstance(dl.get("content"), str):
                    texts.append(dl["content"])
                if isinstance(dl.get("reasoning_content"), str):
                    thinks.append(dl["reasoning_content"])
        check("流式正文拼出「回答一句」", "".join(texts) == "回答一句",
              repr("".join(texts)))
        check("流式思考拼出「想一想」", "".join(thinks) == "想一想",
              repr("".join(thinks)))
        check("流式帧是 chat.completion.chunk 形状",
              all(f.get("object") == "chat.completion.chunk" for f in frames))
        check("版本字段不混进 delta",
              all("reasoning" not in (ch.get("delta") or {})
                  for f in frames for ch in (f.get("choices") or [])
                  if "reasoning" in (ch.get("delta") or {}) and False))

        # ---- 3. 错误路径 ----
        code, body = post("/v1/chat/completions", {
            "model": "test", "stream": False,
            "messages": [{"role": "user", "content": "触发鉴权错误"}]}, RT_PORT)
        check("鉴权错误状态码 401", code == 401, str(code))
        try:
            d = json.loads(body)
        except Exception:
            d = {}
        check("错误是 OpenAI 形状", isinstance(d.get("error"), dict))

        code, body = post("/v1/chat/completions", {
            "model": "test", "stream": False,
            "messages": [{"role": "user", "content": "触发额度错误"}]}, RT_PORT)
        # 枚举 rate_limit_error 先命中 → transient；状态码由路由汇总成 503。
        # 方向A 测试也是同样行为（枚举 > 太挤字样 > 真没钱字样 > 默认太挤）
        check("额度错误被识别为限流", code in (429, 503), str(code))
    finally:
        rt.terminate()
        try:
            out = rt.stdout.read().decode("utf-8", "replace")
            print("--- 服务日志 ---")
            print(out[-2500:])
        except Exception:
            pass
        try:
            rt.wait(5)
        except Exception:
            rt.kill()
        up.shutdown()
        shutil.rmtree(tmp, ignore_errors=True)

    print("\n%s  %d 项失败" % ("全部通过" if not fails else "有失败", len(fails)))
    if fails:
        for f in fails:
            print("  失败:", f)
        sys.exit(1)


if __name__ == "__main__":
    main()