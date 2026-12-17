# -*- coding: utf-8 -*-
"""思考碎片归并回归：把「思考 → 正文 → 又回到思考」里夹的那截正文并回思考通道。

背景（实测）：网关 47 个请求的流式通道序列里有 2 个是
    [['thinking',2718],['text',3],['thinking',1],['text',70]]
上游发什么通道就原样发什么通道，所以不是 split_embedded_think 切歪了，
是上游模型把没想完的思考漏进了 content 通道。按内容剥离不可能
（29 条消息最长公共子串 38 字符，>=100 字符的公共片段 0 条），只能用通道顺序判。

判据（钉死，不用任何文字内容）：思考段之后漏出来的那一帧正文先扣住，
下一帧到达时定性——是 thinking 就并回思考通道，是 text / tool_call / 流结束
就照常当正文发出。只扣一帧（1 帧前瞻），不设字符数上限。

第一段：纯逻辑（直接 import 状态机，快）
第二段：端到端（假上游 + 真路由，仿 tests/测试_思考标签.py）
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
print("=== 1. 状态机（1 帧前瞻） ===")

Merger = getattr(T, "ThinkingFragmentMerger", None)
check("状态机存在（router.thinking.ThinkingFragmentMerger）", Merger is not None)

if Merger is not None:
    m = Merger()
    check("初始没扣任何东西", m.pending == "" and m.seen_thinking is False,
          (m.pending, m.seen_thinking))
    chunks, held = m.content("正文A")
    check("没见过思考 → 正文直通零缓冲",
          chunks == ["正文A"] and held is False, (chunks, held))

    m.see_thinking()
    chunks, held = m.content("想完漏出来的")
    check("见过思考 → 第一帧扣住不发", chunks == [] and held is True,
          (chunks, held))
    chunks, held = m.content("真正文")
    check("下一帧是正文 → 扣住的先发、顺序不变、不再扣",
          chunks == ["想完漏出来的", "真正文"] and held is False,
          (chunks, held))
    check("确认正文后 seen_thinking 归零", m.seen_thinking is False,
          m.seen_thinking)

    m2 = Merger()
    m2.see_thinking()
    m2.content("漏出来的")
    check("扣住的一帧在思考到来时并回思考", m2.thinking() == "漏出来的",
          m2.thinking())
    check("并回后 pending 清空", m2.pending == "", m2.pending)

    m3 = Merger()
    m3.see_thinking()
    m3.content("漏出来的")
    check("扣住的一帧在流结束时当正文交出", m3.take_body() == "漏出来的",
          m3.take_body())
    check("交出后 pending 清空", m3.pending == "", m3.pending)

    m4 = Merger()
    m4.see_thinking()
    m4.content("第一段")
    m4.reset()
    check("reset 清掉扣住的帧",
          m4.pending == "" and m4.seen_thinking is False,
          (m4.pending, m4.seen_thinking))
    chunks, held = m4.content("新响应的正文")
    check("reset 后正文直通", chunks == ["新响应的正文"] and held is False,
          (chunks, held))
# ---------------------------------------------------------------- 端到端
UP_PORT, RT_PORT = 18911, 18912
SEQ = {"frames": []}
seen_calls = []


def sse(obj):
    return ("data: " + json.dumps(obj, ensure_ascii=False) + "\n\n").encode("utf-8")


def frame(think=None, content=None, fr=None):
    """一帧上游 SSE：think=思考通道（reasoning_content），content=正文通道。"""
    dlt = {}
    if think is not None:
        dlt["reasoning_content"] = think
    if content is not None:
        dlt["content"] = content
    return {"id": "x", "object": "chat.completion.chunk", "model": "m1",
            "choices": [{"index": 0, "delta": dlt, "finish_reason": fr}]}


class Up(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        self.rfile.read(n)
        seen_calls.append(1)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Connection", "close")
        self.end_headers()
        for f in SEQ["frames"]:
            if f == "done":
                self.wfile.write(b"data: [DONE]\n\n")
            else:
                self.wfile.write(sse(f))
            self.wfile.flush()


def run_router(tmp):
    os.makedirs(tmp, exist_ok=True)
    shutil.copy(os.path.join(ROOT, "chain_router.py"),
                os.path.join(tmp, "chain_router.py"))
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
        "merge_reasoning_content": False,
        "reasoning_field": "reasoning_content",
    })
    json.dump(c, open(cp, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1")
    p = subprocess.Popen([sys.executable, "-X", "utf8", "chain_router.py", "--no-browser"], cwd=tmp,
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env)
    time.sleep(2.5)
    return p


def call_router():
    """跑一轮流式，返回下游逐帧的 (通道, 文本)，通道只有 T/B 两种。"""
    body = {"model": "t1", "stream": True, "max_tokens": 100,
            "messages": [{"role": "user", "content": "hi"}]}
    url = "http://127.0.0.1:%d/v1/chat/completions" % RT_PORT
    req = urllib.request.Request(url, data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json",
                                          "Authorization": "Bearer t0k"})
    frames = []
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
            if o.get("error"):
                frames.append(("E", str(o["error"])))
                continue
            dlt = ((o.get("choices") or [{}])[0] or {}).get("delta") or {}
            if dlt.get("reasoning_content"):
                frames.append(("T", dlt["reasoning_content"]))
            if dlt.get("content"):
                frames.append(("B", dlt["content"]))
    return frames


def chans(frames):
    """下游通道序列：相邻同通道合并，只留 (通道, 字数)。"""
    out = []
    for k, t in frames:
        if out and out[-1][0] == k:
            out[-1][1] += len(t)
        else:
            out.append([k, len(t)])
    return [(k, n) for k, n in out]


def texts(frames, ch):
    return [t for k, t in frames if k == ch]
print("=== 2. 端到端（假上游 + 真路由） ===")

tmp = os.path.join(tempfile.gettempdir(), "crt_thinkfrag")
up = ThreadingHTTPServer(("127.0.0.1", UP_PORT), Up)
threading.Thread(target=up.serve_forever, daemon=True).start()
proc = run_router(tmp)
try:
    # --- 第 1 条：工单现场复现 T(2718) -> B(3) -> T(1) -> B(70) ---
    bigT = "思" * 2718
    SEQ["frames"] = [frame(think=bigT), frame(content="漏了啊"),
                     frame(think="续"), frame(content="答" * 70),
                     frame(fr="stop"), "done"]
    f = call_router()
    got = chans(f)
    check("1) T2718 / B3 / T1 / B70 → 下游 T(2722) -> B(70)",
          got == [("T", 2722), ("B", 70)], got)
    check("1) 中间没有正文泄漏",
          texts(f, 'B') == ['答' * 70], texts(f, 'B'))

    # --- 第 2 条：T(100) -> B(1 帧 3 字) -> B(1 帧 200 字) ---
    SEQ["frames"] = [frame(think="想" * 100), frame(content="漏了"),
                     frame(content="答" * 200), frame(fr="stop"), "done"]
    f = call_router()
    got = chans(f)
    print("   第 2 条下游通道：", got)
    check("2) 两帧都当正文发出、顺序不变（3 字那帧没排到 200 字之后）",
          texts(f, 'B') == ['漏了', '答' * 200], texts(f, 'B'))
    check("2) 思考完整没被动过",
          "".join(texts(f, "T")) == "想" * 100, chans(f))

    # --- 第 3 条：T -> B(2000 字多帧) -> finish ---
    body_frames = ["片段%02d|" % i + "正" * 88 for i in range(20)]
    SEQ["frames"] = ([frame(think="先想" * 50)]
                     + [frame(content=c) for c in body_frames]
                     + [frame(fr="stop"), "done"])
    f = call_router()
    check("3) 正文一字不少",
          "".join(texts(f, "B")) == "".join(body_frames),
          (len("".join(texts(f, "B"))), len("".join(body_frames))))
    check("3) 思考一字不少", "".join(texts(f, "T")) == "先想" * 50,
          len("".join(texts(f, "T"))))
    check("3) 逐帧顺序与改前一致", texts(f, "B") == body_frames,
          texts(f, "B")[:2])

    # --- 第 4 条：从没见过 thinking 的纯 content 流：逐帧直通、零缓冲 ---
    pure = ["一", "二二", "三" * 300, "四四四四", "五" * 7]
    SEQ["frames"] = ([frame(content=c) for c in pure]
                     + [frame(fr="stop"), "done"])
    f = call_router()
    check("4) 纯正文逐帧透传（帧数与内容都一样）",
          texts(f, "B") == pure, texts(f, "B"))
    check("4) 没有产生任何思考帧", texts(f, "T") == [], texts(f, "T"))

    # --- 第 5 条：连续两次响应，扣住状态必须重置 ---
    SEQ["frames"] = [frame(think="想" * 10), frame(content="漏了啊"),
                     frame(think="续"), frame(content="答" * 30),
                     frame(fr="stop"), "done"]
    f1 = call_router()
    g1 = chans(f1)
    check("5) 第一次响应 T(14) -> B(30)（上游那截漏出来并回思考）",
          g1 == [("T", 14), ("B", 30)], g1)
    SEQ["frames"] = [frame(content="甲" * 20), frame(think="想" * 5),
                     frame(content="乙" * 30), frame(fr="stop"), "done"]
    f2 = call_router()
    g2 = chans(f2)
    print("   第 5 条第二次响应下游通道：", g2)
    check("5) 第二次响应不继承上一次的「见过思考」：开头正文没被当碎片扣住",
          g2 == [("B", 20), ("T", 5), ("B", 30)], g2)

    # --- 第 6 条：扣住一帧时流直接结束（没有后续帧） ---
    SEQ["frames"] = [frame(think="想" * 10), frame(content="漏了"), "done"]
    f6 = call_router()
    g6 = chans(f6)
    check("6) 流结束时扣住的那帧照样当正文发出，不丢失",
          g6 == [("T", 10), ("B", 2)] and texts(f6, "B") == ["漏了"],
          (g6, f6))

    # --- 附加：结束帧不带正文时，扣住的那帧也不丢（规则 4 的另一半） ---
    SEQ["frames"] = [frame(think="想" * 10), frame(content="漏了"),
                     frame(fr="stop"), "done"]
    f7 = call_router()
    check("7) 结束帧本身不带正文时扣住的那帧也不丢",
          "".join(texts(f7, "B")) == "漏了", (chans(f7), f7))
finally:
    proc.terminate()
    try:
        proc.communicate(timeout=5)
    except Exception:
        pass
    up.shutdown()

print("")
print("%d 通过 / %d 失败" % (len(PASS), len(FAIL)))
if FAIL:
    print("失败项：" + "；".join(FAIL))
sys.exit(1 if FAIL else 0)
