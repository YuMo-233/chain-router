# -*- coding: utf-8 -*-
"""思考标签分离回归：`<analysis>` 与既有 think 家族同等待遇。

背景：2026-11-28「双人海上小游戏」会话里，模型把 7907 字英文推理包在
`<analysis>…</analysis>` 里写进正文，网关不认识这个标签就原样透传，泄漏成
可见正文。修复：把 analysis 加进 THINK_TAGS（router/thinking.py）。

第一段：纯逻辑（直接 import，快）
第二段：端到端（假上游 + 真路由，仿 tests/测试_残片唤醒.py）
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

import router.thinking as T

PASS, FAIL = [], []


def check(label, cond, extra=None):
    (PASS if cond else FAIL).append(label)
    print(("ok   " if cond else "FAIL ") + label
          + ("" if cond or extra is None else "  " + str(extra)))


def resp(content):
    return {"choices": [{"message": {"role": "assistant", "content": content}}]}


def msg_of(d):
    return (d.get("choices") or [{}])[0].get("message") or {}


# ---------------------------------------------------------------- 纯逻辑
T.CONFIG.update({
    "split_embedded_think": True,
    "drop_thinking": False,
    "merge_reasoning_content": False,
    "reasoning_field": "reasoning_content",
    "keep_reasoning_in_history": False,
})

print("=== 1. 非流式分离 ===")

d = resp("<analysis>想了一会儿</analysis>正文答案")
T.split_embedded_think(d)
m = msg_of(d)
check("闭合 analysis → 正文干净", m.get("content") == "正文答案", m.get("content"))
check("闭合 analysis → 思考进 reasoning_content",
      m.get("reasoning_content") == "想了一会儿", m.get("reasoning_content"))

# 复现原始事故：analysis + compress 摘要
d = resp("<analysis>英文推理草稿</analysis><compress>压缩摘要</compress>")
T.split_embedded_think(d)
m = msg_of(d)
check("analysis+compress → 正文只剩压缩块",
      m.get("content") == "<compress>压缩摘要</compress>", m.get("content"))
check("analysis+compress → 不泄漏 analysis",
      "<analysis>" not in (m.get("content") or ""), m.get("content"))

d = resp("<analysis>没闭合的思考")
T.split_embedded_think(d)
m = msg_of(d)
check("未闭合 analysis → 整段进思考", m.get("reasoning_content") == "没闭合的思考",
      m.get("reasoning_content"))
check("未闭合 analysis → 正文空", not (m.get("content") or "").strip(), m.get("content"))

d = resp("丢开标签的思考</analysis>后面的正文")
T.split_embedded_think(d)
m = msg_of(d)
check("只有闭合标签 → 一刀切", m.get("reasoning_content") == "丢开标签的思考"
      and m.get("content") == "后面的正文", m)

d = resp("<ANALYSIS>大写也要认</ANALYSIS>正文")
T.split_embedded_think(d)
m = msg_of(d)
check("大小写不敏感", m.get("content") == "正文"
      and m.get("reasoning_content") == "大写也要认", m)

print("=== 2. 历史清洗 ===")

body = {"messages": [
    {"role": "assistant", "content": "<analysis>旧推理</analysis>接着聊"},
    {"role": "user", "content": "中间<analysis>字面量</analysis>不动"},
]}
T.strip_reasoning_from_history(body)
check("历史开头 analysis 块被剥", body["messages"][0]["content"] == "接着聊",
      body["messages"][0]["content"])
check("历史中间的字面量不动",
      body["messages"][1]["content"] == "中间<analysis>字面量</analysis>不动",
      body["messages"][1]["content"])
print("=== 2b. 历史清洗：tools 豁免（DeepSeek thinking 模式硬要求） ===")

T.CONFIG.update({"keep_reasoning_in_history": False})

# 1) 带 tools：始终豁免——思考字段收敛保留，其余私货照剥
body = {"messages": [
    {"role": "assistant", "content": "干完了",
     "reasoning_content": "reasoning_content 想的"},
    {"role": "assistant", "content": "<analysis>旧思考</analysis>接着聊",
     "reasoning": "reasoning 字段想的", "thinking": "私货", "zzz": 1},
], "tools": [{"type": "function", "function": {"name": "f"}}]}
T.strip_reasoning_from_history(body)
check("tools 豁免 → reasoning_content 保留",
      body["messages"][0].get("reasoning_content") == "reasoning_content 想的",
      body["messages"][0])
check("tools 豁免 → reasoning 收敛成 reasoning_content",
      body["messages"][1].get("reasoning_content") == "reasoning 字段想的"
      and "reasoning" not in body["messages"][1], body["messages"][1])
check("tools 豁免 → 其余私货照剥",
      "thinking" not in body["messages"][1] and "zzz" not in body["messages"][1],
      body["messages"][1])
check("tools 豁免 → content 里混的思考块照样剥",
      body["messages"][1]["content"] == "接着聊", body["messages"][1]["content"])

# 2) 无 tools 且开关关：照旧剥（治「旧会话挂」）
body = {"messages": [
    {"role": "assistant", "content": "你好", "reasoning_content": "不带回去"},
]}
T.strip_reasoning_from_history(body)
check("无 tools 开关关 → 思考剥掉",
      "reasoning_content" not in body["messages"][0], body["messages"][0])

# 3) 无 tools 但开关开：保留（keep_reasoning_in_history 直连 DeepSeek 用）
T.CONFIG.update({"keep_reasoning_in_history": True})
body = {"messages": [
    {"role": "assistant", "content": "你好", "reasoning_content": "要回传的"},
]}
T.strip_reasoning_from_history(body)
check("无 tools 开关开 → 思考保留",
      body["messages"][0].get("reasoning_content") == "要回传的",
      body["messages"][0])
T.CONFIG.update({"keep_reasoning_in_history": False})

print("=== 3. 流式前缀扣留 ===")

check("尾部 '<a' 扣 2 字", T._tag_prefix_len_any("abc<a") == 2,
      T._tag_prefix_len_any("abc<a"))
check("尾部 '<analysi' 扣 8 字", T._tag_prefix_len_any("<analysi") == 8,
      T._tag_prefix_len_any("<analysi"))
check("尾部 '</ana' 扣 5 字", T._tag_prefix_len_any("x</ana", closing=True) == 5,
      T._tag_prefix_len_any("x</ana", closing=True))
check("整段标签不算前缀", T._tag_prefix_len_any("<analysis>") == 0,
      T._tag_prefix_len_any("<analysis>"))

print("=== 4. 纯思考不补正文 ===")

d = resp("<analysis>只有思考</analysis>")
T.split_embedded_think(d)
m = msg_of(d)
check("纯思考 → 正文仍空", not (m.get("content") or "").strip(), m.get("content"))
check("纯思考 → 思考保留", m.get("reasoning_content") == "只有思考",
      m.get("reasoning_content"))

# ---------------------------------------------------------------- 端到端
UP_PORT, RT_PORT = 18896, 18897
SEQ = {"mode": "closed"}
seen = []


def sse(obj):
    return ("data: " + json.dumps(obj, ensure_ascii=False) + "\n\n").encode("utf-8")


def chunk(content=None, fr=None):
    dlt = {"content": content} if content is not None else {}
    return {"id": "x", "object": "chat.completion.chunk", "model": "m1",
            "choices": [{"index": 0, "delta": dlt, "finish_reason": fr}]}


class Up(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        self.rfile.read(n)
        seen.append(1)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Connection", "close")
        self.end_headers()
        if SEQ["mode"] == "closed":
            # 标签被切在三帧中间（最刁的情况）
            frames = [chunk("<ana"), chunk("lysis>想"), chunk("</analysis>正"),
                      chunk("文"), chunk(fr="stop")]
        else:
            frames = [chunk("<analysis>没闭合的思考"), chunk(fr="stop")]
        for f in frames:
            self.wfile.write(sse(f))
            self.wfile.flush()
        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()


def run_router(tmp):
    os.makedirs(tmp, exist_ok=True)
    shutil.copy(os.path.join(ROOT, "chain_router.py"), os.path.join(tmp, "chain_router.py"))
    shutil.copytree(os.path.join(ROOT, "router"), os.path.join(tmp, "router"),
                    ignore=shutil.ignore_patterns("__pycache__"), dirs_exist_ok=True)
    cp = os.path.join(tmp, "config.json")
    c = json.load(open(cp, encoding="utf-8")) if os.path.exists(cp) else {}
    c.update({
        "listen_port": RT_PORT, "listen_key": "t0k",
        "silent_timeout": 10, "fail_threshold": 99, "max_concurrency": 4,
        "providers": {"fake": {"base": "http://127.0.0.1:%d/v1" % UP_PORT,
                               "key": "x", "label": "fake"}},
        "chains": {"t1": ["fake/m1"]},
        "split_embedded_think": True, "drop_thinking": False,
    })
    json.dump(c, open(cp, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1")
    p = subprocess.Popen([sys.executable, "-X", "utf8", "chain_router.py", "--no-browser"],
                         cwd=tmp, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env)
    time.sleep(2.5)
    return p


def call_router():
    body = {"model": "t1", "stream": True, "max_tokens": 100,
            "messages": [{"role": "user", "content": "hi"}]}
    req = urllib.request.Request("http://127.0.0.1:%d/v1/chat/completions" % RT_PORT,
                                 data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json",
                                          "Authorization": "Bearer t0k"})
    content, think = [], []
    with urllib.request.urlopen(req, timeout=40) as r:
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
            dlt = ((o.get("choices") or [{}])[0] or {}).get("delta") or {}
            if dlt.get("content"):
                content.append(dlt["content"])
            if dlt.get("reasoning_content"):
                think.append(dlt["reasoning_content"])
    return "".join(content), "".join(think)


print("=== 5. 端到端（流式跨帧） ===")

tmp = os.path.join(tempfile.gettempdir(), "crt_thinktag")
up = ThreadingHTTPServer(("127.0.0.1", UP_PORT), Up)
threading.Thread(target=up.serve_forever, daemon=True).start()
proc = run_router(tmp)
try:
    SEQ["mode"] = "closed"
    txt, think = call_router()
    check("流式闭合 → 正文='正文'", txt == "正文", txt)
    check("流式闭合 → 思考='想'", think == "想", think)
    check("流式闭合 → 正文无标签", "<analysis" not in txt, txt)

    SEQ["mode"] = "unclosed"
    txt, think = call_router()
    check("流式未闭合 → 正文无标签", "<analysis" not in txt, txt)
    check("流式未闭合 → 思考帧有内容", think == "没闭合的思考", think)
finally:
    proc.terminate()
    try:
        proc.communicate(timeout=5)
    except Exception:
        pass
    up.shutdown()

print("\n%d 通过 / %d 失败" % (len(PASS), len(FAIL)))
if FAIL:
    print("失败项：" + "；".join(FAIL))
sys.exit(1 if FAIL else 0)
