# -*- coding: utf-8 -*-
"""思考死循环兜底回归：上游发「病态重复」中断时必须当软故障换人，
且那段两万字判据不能原样甩给客户端。

背景：本机 OFM 的渠道包装了「思考循环守卫」，模型在思考里打转时掐断本轮并回
一大段带「去重率 / 连续循环体量」判据的中文说明。这段文本末尾带「额度 128000
token」，老分类表会把它误判成 quota（硬故障 → 长冷却 + 报「余额不足」），
而且整段会原样出现在 agent 终端里。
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

LOOP_MSG = (
    "模型思考陷入病态重复，已中止本轮（**不是**输出 token 上限）。"
    "判据：尾部 67 行里只有 13 行不重复（去重率 0.194，阈值 <0.35），"
    "连续循环体量 2007 字符。本次思考仅产出约 19175 字符（约 5479 token），"
    "额度 128000 token 中**还剩约 125521**（估算值）——额度没有占满，可以直接继续任务。"
)


def check(label, cond, extra=None):
    (PASS if cond else FAIL).append(label)
    print(("ok   " if cond else "FAIL ") + label
          + ("" if cond or extra is None else "  " + str(extra)))


print("=== 1. 分类（纯逻辑） ===")
check("认得出来", C.is_reasoning_loop_text(LOOP_MSG))
check("归类 transient 而不是 quota", C.classify_text(LOOP_MSG) == "transient",
      C.classify_text(LOOP_MSG))
check("结构化 code 也认",
      C.kind_from_error_obj({"code": "REASONING_LOOP"}) == "transient",
      C.kind_from_error_obj({"code": "REASONING_LOOP"}))
check("给客户端的文案是类别人话（死循环口径不出客户端）",
      C.clean_reason(LOOP_MSG) != C.REASONING_LOOP_TEXT
      and "死循环" not in C.clean_reason(LOOP_MSG)
      and C.clean_reason(LOOP_MSG) == C.client_error_message("transient"),
      C.clean_reason(LOOP_MSG))
check("明细清洗保留成员名",
      C.clean_tried(["p_x/loomy/m1（" + LOOP_MSG + "）"]) ==
      ["p_x/loomy/m1（思考死循环，本轮没有完成）"],
      C.clean_tried(["p_x/loomy/m1（" + LOOP_MSG + "）"]))
check("真·额度报错没被误伤", C.classify_text("insufficient_quota 余额不足，请充值") == "quota",
      C.classify_text("insufficient_quota 余额不足，请充值"))
check("普通抖动没被误伤", C.classify_text("HTTP 503 service unavailable") == "transient")

# ---------------------------------------------------------------- 端到端
BAD_PORT, GOOD_PORT, RT_PORT = 18891, 18892, 18893
MODE = {"bad": "loop_after_content"}


def sse(obj):
    return ("data: " + json.dumps(obj, ensure_ascii=False) + "\n\n").encode("utf-8")


def chunk(content=None, fr=None, thinking=None):
    dlt = {}
    if content is not None:
        dlt["content"] = content
    if thinking is not None:
        dlt["reasoning_content"] = thinking
    return {"id": "x", "object": "chat.completion.chunk", "model": "m",
            "choices": [{"index": 0, "delta": dlt, "finish_reason": fr}]}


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
        frames = []
        if MODE["bad"] == "loop_after_content":
            frames.append(chunk("先说一句正文"))
        elif MODE["bad"] == "loop_after_thinking":
            frames.append(chunk(thinking="反复推演同一个分支"))
        frames.append({"error": {"message": LOOP_MSG, "type": "server_error",
                                 "code": "REASONING_LOOP"}})
        for f in frames:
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
        for f in (chunk("OK-"), chunk("ANSWER"), chunk(fr="stop")):
            self.wfile.write(sse(f))
            self.wfile.flush()
        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()


def run_router(tmp):
    os.makedirs(tmp, exist_ok=True)
    shutil.copy(os.path.join(ROOT, "chain_router.py"), os.path.join(tmp, "chain_router.py"))
    shutil.copytree(os.path.join(ROOT, "router"), os.path.join(tmp, "router"),
                    ignore=shutil.ignore_patterns("__pycache__"), dirs_exist_ok=True)
    cfg = {
        "listen_port": RT_PORT, "listen_key": "t0k", "open_browser": False,
        "silent_timeout": 10, "plain_first_timeout": 15, "request_timeout": 30,
        "fail_threshold": 99, "max_concurrency": 4, "chain_fuse": 20,
        "session_affinity": False,
        "providers": {
            "bad": {"base": "http://127.0.0.1:%d/v1" % BAD_PORT, "key": "x", "label": "bad"},
            "bad_think": {"base": "http://127.0.0.1:%d/v1" % BAD_PORT, "key": "x", "label": "bad_think"},
            "good": {"base": "http://127.0.0.1:%d/v1" % GOOD_PORT, "key": "x", "label": "good"},
        },
        # 三个组：单成员（错误帧文案）／坏+好（换人）／纯思考后死循环（换人）
        "chains": {"solo": ["bad/m1"], "pair": ["bad/m1", "good/m2"],
                   "pair_think": ["bad_think/m1", "good/m2"]},
        "default_chain": "solo",
    }
    json.dump(cfg, open(os.path.join(tmp, "config.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=1)
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1")
    p = subprocess.Popen([sys.executable, "-X", "utf8", "chain_router.py", "--no-browser"],
                         cwd=tmp, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env)
    time.sleep(2.5)
    return p


def call(group):
    body = json.dumps({"model": group, "stream": True, "max_tokens": 200,
                       "messages": [{"role": "user", "content": "hi"}]}).encode()
    req = urllib.request.Request("http://127.0.0.1:%d/v1/chat/completions" % RT_PORT,
                                 data=body,
                                 headers={"Content-Type": "application/json",
                                          "Authorization": "Bearer t0k"})
    content, errs = [], []
    with urllib.request.urlopen(req, timeout=40) as r:
        for raw in r:
            s = raw.decode("utf-8", "ignore").strip()
            if not s.startswith("data:"):
                continue
            p = s[5:].strip()
            if p == "[DONE]":
                break
            try:
                o = json.loads(p)
            except Exception:
                continue
            if o.get("error"):
                errs.append(o["error"])
                continue
            d = ((o.get("choices") or [{}])[0] or {}).get("delta") or {}
            if isinstance(d.get("content"), str):
                content.append(d["content"])
    return "".join(content), errs


tmp = os.path.join(tempfile.gettempdir(), "crt_loopguard")
bad = ThreadingHTTPServer(("127.0.0.1", BAD_PORT), Bad)
good = ThreadingHTTPServer(("127.0.0.1", GOOD_PORT), Good)
threading.Thread(target=bad.serve_forever, daemon=True).start()
threading.Thread(target=good.serve_forever, daemon=True).start()
proc = run_router(tmp)
try:
    print("=== 2. 端到端：流里报死循环（正文已发过，只能收尾） ===")
    MODE["bad"] = "loop_after_content"
    txt, errs = call("solo")
    check("错误帧不是原文", all("去重率" not in (e.get("message") or "") for e in errs), errs)
    check("错误帧是一句人话（类别归一化固定文案）",
          bool(errs) and all((e.get("message") or "")
                            == C.client_error_message("transient")
                            for e in errs), errs)
    check("错误帧 code=reasoning_loop",
          any(e.get("code") == "reasoning_loop" for e in errs), errs)
    check("前面已发的正文照常保留", "先说一句正文" in txt, txt)

    print("=== 3. 端到端：换人（一个坏成员 + 一个好成员） ===")
    MODE["bad"] = "loop_before_content"
    txt2, errs2 = call("pair")
    check("自动换到好成员", "OK-ANSWER" in txt2, txt2)
    check("全程没有把错误抛给客户端", not errs2, errs2)

    print("=== 4. 端到端：只发过思考，还没正文，也必须内部换人 ===")
    MODE["bad"] = "loop_after_thinking"
    txt3, errs3 = call("pair_think")
    check("纯思考死循环自动换到好成员", "OK-ANSWER" in txt3, txt3)
    check("纯思考死循环不向客户端抛错误", not errs3, errs3)
finally:
    proc.terminate()
    try:
        proc.wait(timeout=5)
    except Exception:
        proc.kill()
    bad.shutdown()
    good.shutdown()

print("\n%d 通过 / %d 失败" % (len(PASS), len(FAIL)))
if FAIL:
    print("失败项：" + "；".join(FAIL))
sys.exit(1 if FAIL else 0)
