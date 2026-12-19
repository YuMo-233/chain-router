"""回归（Item 458）：额度墙 429 连续失败，冷却必须按四倍递增，不许恒停 base 秒。"

背景（2026-12-18 郁酱观测）：七牛云 / 牛来（同属 qnaigc 免费池）交替回两种 429：
  A「Too many requests for this free model」→ classify_exc 归 transient（太挤），
    带限流字样，settle 里走「忙 vs 坏」的避让分支（health.py busy_error=True）；
  B「Today's free quota is exhausted」(type=insufficient_quota) → 归 quota（额度用尽）。

老 bug：避让分支每次都把 st["fails"] 清零，还会把正在进行的硬冷却掐成 4 秒避让。
于是 quota 失败永远攒不过 fail_threshold=2，cooldown_wait 里 n 恒为 0，
冷却恒为 base=20 秒，四倍退避（20→80→320→…）永远走不到第三档。

本测试用假上游按 A/B 交替回 429，走真实的 acquire→classify_exc→settle 管线，
断言冷却序列 20→80→320→1280→5120→10800（封顶），并钉住两点：
  1. 避让不清零 fails（清回去，测试在旧代码上必红）；
  2. 硬冷却进行中撞上「忙」，冷却不被掐短、计数不被清。

跑法：python -I -X utf8 tests/测试_额度墙四倍退避.py
"""
import io
import json
import os
import sys
import threading
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

fails = []


def check(label, cond, extra=""):
    print(("ok   " if cond else "FAIL ") + label + (("  " + str(extra)) if extra else ""),
          flush=True)
    if not cond:
        fails.append(label)


from router import state                                  # noqa: E402
from router.core import classify_exc, explain             # noqa: E402
from router.health import HEALTH                          # noqa: E402

# 现网 config.json 的口径：quota base=20、mult=4、max=10800，连续 2 次才冷却。
CFG = {
    "chains": {"g": ["fake/qiniu-free", "fake/guard"]},
    "providers": {},
    "fail_threshold": 2,
    "heal_on_success": "reset",
    "demote_seconds": 60,
    "cooldown": {"quota": {"base": 20, "max": 10800, "mult": 4.0}},
}
state.CONFIG.clear()
state.CONFIG.update(CFG)

MEMBER = "fake/qiniu-free"


class Up(BaseHTTPRequestHandler):
    """假上游：按预排队列回 429（A=太挤 / B=额度用尽），和 qnaigc 现网两种文案一致。"""

    protocol_version = "HTTP/1.1"
    lock = threading.Lock()
    queue = []
    BODIES = {
        "A": {"error": {"message": "Too many requests for this free model "
                        "(request_id: chatcmpl-fake)",
                        "type": "rate_limit_exceeded_error",
                        "code": "free_campaign_global_limit"}},
        "B": {"error": {"message": "Today's free quota is exhausted. It resets at 00:00 "
                        "(Asia/Shanghai). This model does not support paid usage "
                        "or resource packs. (request_id: chatcmpl-fake)",
                        "type": "insufficient_quota",
                        "code": "free_quota_exhausted"}},
    }

    def log_message(self, *a):
        pass

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length:
            self.rfile.read(length)
        with Up.lock:
            what = Up.queue.pop(0) if Up.queue else "A"
        raw = json.dumps(self.BODIES[what], ensure_ascii=False).encode()
        self.send_response(429)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


server = ThreadingHTTPServer(("127.0.0.1", 0), Up)
BASE = "http://127.0.0.1:%d" % server.server_address[1]
threading.Thread(target=server.serve_forever, daemon=True).start()


def fire(member, variant):
    """一发请求走完整管线：acquire → 打假上游 → classify_exc → settle → release。

    顺序和 server.py 主循环一致（先 acquire 再取 inflight，含自己这一票）。"""
    Up.queue.append(variant)
    tok = HEALTH.acquire(member)
    if tok is None:
        tok = HEALTH.acquire(member, force=True)      # 避让/冷却窗口里手动路也常走这条
    inf = HEALTH.inflight_of(member)
    try:
        req = urllib.request.Request(
            BASE + "/chat/completions",
            data=json.dumps({"model": "fake", "messages": []}).encode(),
            headers={"Content-Type": "application/json", "Authorization": "Bearer t0k"})
        try:
            urllib.request.urlopen(req, timeout=10)
            HEALTH.settle(member, True, tok=tok, cfg=CFG, inflight=inf)
        except urllib.error.HTTPError as e:
            kind, _ = classify_exc(e)
            reason = explain(e)
            HEALTH.settle(member, False, kind, reason, tok, cfg=CFG, inflight=inf)
            e.close()
    finally:
        HEALTH.release(member, tok)
    return HEALTH.snapshot()[member]


def expire(member):
    """模拟冷却到期（不真等）：把 until 归零。house 惯例，见 测试_并发上限.py。"""
    with HEALTH.lock:
        HEALTH._get(member)["until"] = 0.0


print("---- 分类前提：两种 429 文案各归各的类 ----")
Up.queue.extend(["A", "B"])
errs = []
for i in range(2):
    req = urllib.request.Request(
        BASE + "/chat/completions", data=b"{}",
        headers={"Content-Type": "application/json"})
    try:
        urllib.request.urlopen(req, timeout=10)
    except urllib.error.HTTPError as e:
        errs.append(e)
check("A 文案（Too many requests）归 transient", classify_exc(errs[0])[0] == "transient",
      classify_exc(errs[0]))
check("B 文案（free quota is exhausted）归 quota", classify_exc(errs[1])[0] == "quota",
      classify_exc(errs[1]))
for e in errs:
    e.close()

print()
print("---- 主线：连续撞额度墙，冷却按 4 倍递增 ----")
HEALTH.state.clear()

# 第 0 轮：先撞一次「太挤」。避让不算故障，但也不许把已有的失败计数抹掉。
s = fire(MEMBER, "A")
check("第 0 轮：太挤 429 只避让不冷却", s["cooling"] is False and s["fails"] == 0,
      (s["cooling"], s["fails"], s["last"]))

expect = [20, 80, 320, 1280, 5120, 10800, 10800]
got = []
# 第 1、2 轮：连续两次 quota 失败到阈值，第一次冷却用 base（倍数从第二档起翻）。
s = fire(MEMBER, "B")
check("第 1 轮：fails=1 未到阈值，不硬冷却", s["fails"] == 1 and s["cooling"] is False,
      (s["fails"], s["cooling"], s["left"]))
s = fire(MEMBER, "B")
check("第 2 轮：到阈值，冷却 20s（base）", s["fails"] == 2 and s["cooling"] and s["left"] == 20,
      (s["fails"], s["cooling"], s["left"]))
got.append(s["left"])

# 第 3 轮：冷却到期，先撞一次「太挤」——老代码在这里把 fails 清零，四倍就此打断。
expire(MEMBER)
s = fire(MEMBER, "A")
check("第 3 轮：避让不清零失败计数（回归点）", s["fails"] == 2,
      (s["fails"], s["last"]))

# 第 4 轮起：每次 quota 失败都应翻四倍，直到封顶。
s = fire(MEMBER, "B")
check("第 4 轮：第 3 次连续失败，冷却 80s（=20x4）",
      s["fails"] == 3 and s["cooling"] and s["left"] == 80,
      (s["fails"], s["cooling"], s["left"]))
got.append(s["left"])

for round_no, want in zip(range(5, 8), expect[2:]):
    expire(MEMBER)
    s = fire(MEMBER, "B")
    check("第 %d 轮：冷却 %ds（再翻四倍）" % (round_no, want),
          s["cooling"] and s["left"] == want, (s["fails"], s["cooling"], s["left"]))
    got.append(s["left"])

# 封顶：20x4^5=20480 超过 max=10800，之后一直停在 10800。
expire(MEMBER)
s = fire(MEMBER, "B")
check("封顶：冷却停在 max=10800s", s["cooling"] and s["left"] == 10800,
      (s["fails"], s["left"]))
got.append(s["left"])
expire(MEMBER)
s = fire(MEMBER, "B")
check("封顶保持：再失败仍是 10800s", s["cooling"] and s["left"] == 10800,
      (s["fails"], s["left"]))
got.append(s["left"])

print("每轮实测冷却序列：", got)
check("完整序列 = 20,80,320,1280,5120,10800,10800", got == expect,
      (got, expect))

print()
print("---- 硬冷却进行中撞「忙」：不许把冷却掐短、不许清计数 ----")
HEALTH.state.clear()
tok = HEALTH.acquire("fake/guard")
HEALTH.settle("fake/guard", False, "quota", "HTTP 402 余额不足", tok, cfg=CFG,
              inflight=HEALTH.inflight_of("fake/guard"))
HEALTH.release("fake/guard", tok)
tok = HEALTH.acquire("fake/guard")
HEALTH.settle("fake/guard", False, "quota", "HTTP 402 余额不足", tok, cfg=CFG,
              inflight=HEALTH.inflight_of("fake/guard"))
HEALTH.release("fake/guard", tok)
s = HEALTH.snapshot()["fake/guard"]
check("前提：硬冷却 20s 已建立", s["cooling"] and s["left"] == 20, (s["cooling"], s["left"]))

# 一个在飞的旧请求此刻带回「太挤」429（带限流字样，busy_error=True，inflight=1）。
HEALTH.settle("fake/guard", False, "transient",
              "HTTP 429 频率限制 Too many requests for this free model", None,
              cfg=CFG, inflight=1)
s = HEALTH.snapshot()["fake/guard"]
check("硬冷却没被避让掐短", s["cooling"] is True and s["left"] >= 15,
      (s["cooling"], s["left"]))
check("硬冷却的失败计数没被清", s["fails"] == 2, (s["fails"], s["last"]))

server.shutdown()
server.server_close()

print()
if fails:
    print("FAILED: %d 项不通过" % len(fails))
    for f in fails:
        print("  -", f)
    sys.exit(1)
print("全部通过")
