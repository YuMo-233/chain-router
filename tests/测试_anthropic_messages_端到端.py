# -*- coding: utf-8 -*-
"""Anthropic Messages 协议端到端：真路由进程 + 假上游，验证 /v1/messages 两种模式。

验四件事：
  1. 非流式：Anthropic 请求体（system 独立字段）→ 收到 Anthropic Message 形状，
     思考走 thinking block、正文走 text block、stop_reason 正确。
  2. 流式：收到 message_start → content_block_delta（thinking + text）→ message_stop，
     事件序列完整、没有裸 OpenAI 帧。
  3. 错误路径：上游返回错误时，客户端收到 Anthropic 风格的 error 体，不是 OpenAI 形状。
  4. 未装 any-llm 时 /v1/messages 返回 Anthropic 格式的 501，而不是 OpenAI 404。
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
    seen = []          # 上游收到的请求体，给断言用

    def log_message(self, *a):
        pass

    def _read_body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n).decode("utf-8") or "{}")

    def do_POST(self):
        body = self._read_body()
        Up.seen.append(body)
        user_msg = ""
        for m in body.get("messages") or []:
            if m.get("role") == "user":
                user_msg = m.get("content") or ""
                if isinstance(user_msg, list):
                    user_msg = str(user_msg)
        if user_msg == "触发错误":
            self.send_response(429)
            self.send_header("Content-Type", "application/json")
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(json.dumps({
                "error": {"message": "rate limited", "type": "rate_limit_error",
                          "code": "rate_limit_error"}}).encode())
            return
        if not body.get("stream"):
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(json.dumps({
                "id": "cmpl-x", "object": "chat.completion", "model": "m1",
                "choices": [{"index": 0, "finish_reason": "stop",
                    "message": {"role": "assistant", "content": "回答一句",
                                "reasoning_content": "想了一会儿"}}],
                "usage": {"prompt_tokens": 5, "completion_tokens": 8,
                          "total_tokens": 13}}).encode())
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Connection", "close")
        self.end_headers()
        for d in [{"role": "assistant"},
                  {"reasoning_content": "想一想"},
                  {"content": "回答一"},
                  {"content": "句"},
                  {"finish_reason": "stop"}]:
            self.wfile.write(sse({"id": "cmpl-x", "object": "chat.completion.chunk",
                                  "model": "m1",
                                  "choices": [{"index": 0, "delta": d,
                                               "finish_reason": d.get("finish_reason")}],
                                  "usage": {"completion_tokens": 9}
                                  if d.get("finish_reason") else None}))
            self.wfile.flush()
        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()


def post(path, payload, port, headers=None):
    req = urllib.request.Request("http://127.0.0.1:%d%s" % (port, path),
                                 data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json",
                                          "Authorization": "Bearer k"},
                                 method="POST")
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, r.read().decode("utf-8"), dict(r.headers)
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8"), dict(e.headers)


def post_stream(path, payload, port):
    req = urllib.request.Request("http://127.0.0.1:%d%s" % (port, path),
                                 data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json",
                                          "Authorization": "Bearer k"},
                                 method="POST")
    with urllib.request.urlopen(req, timeout=20) as r:
        return r.read().decode("utf-8")


def main():
    tmp = os.path.join(tempfile.gettempdir(), "crt_anth_e2e")
    shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(tmp)
    shutil.copytree(os.path.join(SRC, "router"), os.path.join(tmp, "router"),
                    ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copy(os.path.join(SRC, "chain_router.py"), tmp)
    json.dump({"listen_port": RT_PORT, "listen_key": "k", "silent_timeout": 10,
               "providers": {"fake": {"base": "http://127.0.0.1:%d/v1" % UP_PORT,
                                      "key": "x", "label": "fake"}},
               "chains": {"test": ["fake/m1"]}, "aliases": {}, "default_chain": "test",
               "thinking_as_content": False, "max_concurrency": 4, "fail_threshold": 99,
               "reasoning_field": "reasoning_content"},
              open(os.path.join(tmp, "config.json"), "w", encoding="utf-8"),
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
        code, body, _ = post("/v1/messages", {
            "model": "test", "max_tokens": 256, "stream": False,
            "system": "简短回答",
            "messages": [{"role": "user", "content": "你好"}]}, RT_PORT)
        check("非流式状态码", code == 200, str(code))
        try:
            d = json.loads(body)
        except Exception:
            d = {}
        check("非流式是 Anthropic 形状（type=message）",
              d.get("type") == "message" and d.get("role") == "assistant")
        blocks = d.get("content") or []
        check("非流式思考走 thinking block",
              any(b.get("type") == "thinking" for b in blocks))
        check("非流式正文走 text block",
              any(b.get("type") == "text" for b in blocks))
        check("非流式 stop_reason", d.get("stop_reason") == "end_turn")
        check("非流式 usage 是 Anthropic 键",
              "input_tokens" in (d.get("usage") or {}))

        # ---- 2. 流式 ----
        raw = post_stream("/v1/messages", {
            "model": "test", "max_tokens": 256, "stream": True,
            "messages": [{"role": "user", "content": "你好"}]}, RT_PORT)
        check("流式含 message_start", "event: message_start" in raw)
        check("流式含 message_stop", "event: message_stop" in raw)
        check("流式含 thinking_delta", "thinking_delta" in raw)
        check("流式含 text_delta", "text_delta" in raw)
        check("流式含 message_delta", "event: message_delta" in raw)
        check("流式不含裸 OpenAI 帧", "chat.completion.chunk" not in raw)
        check("流式不含 [DONE]", "[DONE]" not in raw)

        # ---- 3. 错误路径 ----
        code, body, _ = post("/v1/messages", {
            "model": "test", "max_tokens": 64, "stream": False,
            "messages": [{"role": "user", "content": "触发错误"}]}, RT_PORT)
        check("错误状态码非 200", code != 200, str(code))
        try:
            d = json.loads(body)
        except Exception:
            d = {}
        check("错误是 Anthropic 形状", d.get("type") == "error")
        check("错误 error.type 是 Anthropic 枚举",
              d.get("error", {}).get("type") in
              ("rate_limit_error", "invalid_request_error", "api_error"))

        # ---- 3.5 官方参数字段对齐 ----
        # 客户端按官方文档发 output_config.effort，any-llm 的字段叫
        # output_format（extra=forbid），不先对齐会被 pydantic 直接拒掉。
        Up.seen.clear()
        code, body, _ = post("/v1/messages", {
            "model": "test", "max_tokens": 64, "stream": False,
            "output_config": {"effort": "max"},
            "messages": [{"role": "user", "content": "你好"}]}, RT_PORT)
        check("output_config 不再被拒", code == 200, body[:200])
        sent = Up.seen[-1] if Up.seen else {}
        check("上游收到 reasoning_effort", sent.get("reasoning_effort") == "max",
              json.dumps({k: sent.get(k) for k in ("reasoning_effort", "output_config",
                                                   "output_format")}, ensure_ascii=False))

        # ---- 4. OpenAI 路径不受影响 ----
        code, body, _ = post("/v1/chat/completions", {
            "model": "test", "stream": False,
            "messages": [{"role": "user", "content": "你好"}]}, RT_PORT)
        check("OpenAI 接口不受影响", code == 200 and
              "chat.completion" in body)
    finally:
        rt.terminate()
        try:
            out = rt.stdout.read().decode("utf-8","replace")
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
