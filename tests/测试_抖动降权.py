"""冒烟：抖动降权 + 全挂后回头重扫。

这两件事合起来回答一个问题：**一次抖动该不该毁掉这个请求？**
不该。所以：抖一下只降权（不记故障、不冷却），全挂之后如果只差几秒就解冻，
就等一等再扫一轮——客户端全程无感。

跑法：python -I 测试_抖动降权.py
"""
import io
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

UP_PORT = 18893
RT_PORT = 18892
KEY = "t0k"
fails = []


def check(label, cond, extra=""):
    print(("ok   " if cond else "FAIL ") + label + (("  " + str(extra)) if extra else ""),
          flush=True)
    if not cond:
        fails.append(label)


from router import state                                  # noqa: E402
from router.health import (Health, HEALTH, RETRY_ROUNDS_MAX, RETRY_WAIT_MAX,  # noqa: E402
                           order_by_demote, retry_plan, retry_policy)

MEMBERS = ["fake/m%d" % i for i in range(1, 9)]
state.CONFIG.clear()
state.CONFIG.update({"chains": {"g": MEMBERS}, "providers": {}})


def settle_once(member, ok, kind="", reason="", cfg=None):
    """走一遍 acquire→settle→release，和真实请求同序。"""
    tok = HEALTH.acquire(member)
    if tok is None:
        tok = HEALTH.acquire(member, force=True)      # 手动测试那条路：绕过冷却
    # fail_threshold=1：这份测试盯的是"降权/避让"这条线，不是"抖几次才冷却"，
    # 显式压成 1 次就冷却，免得跟出厂默认（2 次）搅在一起
    HEALTH.settle(member, ok, kind, reason, tok,
                  cfg=cfg or {"demote_seconds": 60, "fail_threshold": 1},
                  inflight=1)
    HEALTH.release(member, tok)


print("---- 抖一下：不记故障，只降权 ----")
settle_once("fake/m1", False, "transient", "HTTP 429 频率限制")
s = HEALTH.snapshot()["fake/m1"]
check("抖动不记失败（fails=0）", s["fails"] == 0, s["fails"])
check("抖动不进冷却（cooling=False）", s["cooling"] is False, s["cooling"])
check("只是短暂避让（页面亮黄灯）", s["avoid"] is True, (s["avoid"], s["left"]))
check("挂了降权标记", s["demote"] > 0, s["demote"])

print("---- 真故障：照旧记一笔并冷却 ----")
settle_once("fake/m2", False, "quota", "HTTP 402 余额不足")
s = HEALTH.snapshot()["fake/m2"]
check("真没钱照旧记故障", s["fails"] == 1, s["fails"])
check("真没钱照旧冷却（红灯）", s["cooling"] is True and s["left"] > 0, (s["cooling"], s["left"]))
check("真没钱不降权", s["demote"] == 0, s["demote"])

print("---- 跑通一次就洗掉降权 ----")
HEALTH.settle("fake/m1", True, tok=None, cfg={"demote_seconds": 60})
check("成功后降权清零", HEALTH.demote_left("fake/m1") == 0)

print("---- 避让窗口不能吞掉真故障 ----")
# 场景：成员刚因一次抖动进入避让（until 被推到 +几秒、cooling=False），
# 紧接着另一个并发请求带回 402 余额不足。以前「until>now 就 return」会把这次
# 硬故障整个吞掉：fails 不加、不冷却，坏成员被反复重试。现在只在该窗口确实
# 是「冷却」时才去重，硬故障必须照常记账。
settle_once("fake/m7", False, "transient", "HTTP 429 频率限制")     # 先进避让
s = HEALTH.snapshot()["fake/m7"]
check("先落在避让里（cooling=False）", s["avoid"] is True and s["fails"] == 0, (s["avoid"], s["fails"]))
settle_once("fake/m7", False, "quota", "HTTP 402 余额不足")         # 紧跟着真没钱
s = HEALTH.snapshot()["fake/m7"]
check("避让没吞掉硬故障：fails 记上了", s["fails"] >= 1, s["fails"])
check("避让没吞掉硬故障：转成真冷却", s["cooling"] is True and s["left"] > 0, (s["cooling"], s["left"]))

print("---- 降权排序：排到队尾，但还在队里 ----")
settle_once("fake/m3", False, "transient", "超时")
order = order_by_demote(["fake/m3", "fake/m4", "fake/m5"])
check("抖过的排到最后", order == ["fake/m4", "fake/m5", "fake/m3"], order)
check("没抖过的保持原顺序", order_by_demote(["fake/m4", "fake/m5"]) == ["fake/m4", "fake/m5"])

print("---- 关掉降权：退回老行为 ----")
settle_once("fake/m6", False, "transient", "超时", cfg={"demote_seconds": 0, "fail_threshold": 1})
s = HEALTH.snapshot()["fake/m6"]
check("demote_seconds=0 时照旧记故障", s["fails"] == 1 and s["cooling"] is True,
      (s["fails"], s["cooling"]))

print("---- 回头策略 ----")
check("retry_policy 默认值", retry_policy({}) == (10, 90.0, "short"), retry_policy({}))
check("retry_policy 收非法值（超上限就夹到上限、负数夹到 0）",
      retry_policy({"retry_rounds": 99, "retry_wait": -5})
      == (RETRY_ROUNDS_MAX, 0.0, "short"), retry_policy({"retry_rounds": 99, "retry_wait": -5}))
check("单轮等待的上限就是 RETRY_WAIT_MAX",
      retry_policy({"retry_wait": 9999})[1] == float(RETRY_WAIT_MAX),
      retry_policy({"retry_wait": 9999})[1])
st = HEALTH._get("fake/m7")
st["until"] = time.time() + 3
st["cooling"] = True
w, why = retry_plan(["fake/m7"], {"retry_rounds": 1, "retry_wait": 6}, None, ["transient"])
check("软故障且几秒解冻 → 值得等", w > 0 and "解冻" in why, (w, why))
check("全组都是硬故障 → 不等（等也白等）",
      retry_plan(["fake/m7"], {"retry_rounds": 1, "retry_wait": 6}, None, ["quota"])[0] == 0)
check("解冻太远（short 模式）→ 不等",
      retry_plan(["fake/m7"], {"retry_rounds": 1, "retry_wait": 1}, None, ["transient"])[0] == 0)
check("soonest 模式下等到最近解冻（仍受上限）",
      retry_plan(["fake/m7"], {"retry_rounds": 1, "retry_wait": 10,
                               "retry_wait_mode": "soonest"}, None, ["transient"])[0] > 0)
check("剩余时间不够跑完一轮 → 不等",
      retry_plan(["fake/m7"], {"retry_rounds": 1, "retry_wait": 6},
                 time.time() + 2, ["transient"])[0] == 0)


# ---------------------------------------------------------------- 端到端
class Up(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    lock = threading.Lock()
    hits = {}

    def log_message(self, *a):
        pass

    def _send(self, code, obj):
        raw = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        try:
            model = str(json.loads(self.rfile.read(n)).get("model") or "")
        except Exception:
            model = ""
        with Up.lock:
            Up.hits[model] = Up.hits.get(model, 0) + 1
            nth = Up.hits[model]
        if model == "flap":
            # 第一次抖一下，第二次就好——真实世界的限流就是这样
            if nth == 1:
                return self._send(503, {"error": {"message": "temporarily unavailable",
                                                  "type": "service_unavailable"}})
        elif model == "down":
            return self._send(503, {"error": {"message": "temporarily unavailable",
                                              "type": "service_unavailable"}})
        elif model in ("broke", "broke2", "broke3"):
            return self._send(402, {"error": {"message": "This request requires more credits"}})
        elif model == "mixflap":
            # 抖一下就好，用来验证「和真没钱混在一组时，回头只重试能救的那个」
            if nth == 1:
                return self._send(503, {"error": {"message": "temporarily unavailable",
                                                  "type": "service_unavailable"}})
        self._send(200, {"id": "x", "object": "chat.completion",
                         "choices": [{"index": 0, "message": {"role": "assistant",
                                                              "content": "好了"},
                                      "finish_reason": "stop"}],
                         "usage": {"completion_tokens": 2}})


def free_port(p):
    s = socket.socket()
    try:
        s.bind(("127.0.0.1", p))
        return True
    except OSError:
        return False
    finally:
        s.close()


tmp = os.path.join(tempfile.gettempdir(), "crt_demote")
shutil.rmtree(tmp, ignore_errors=True)
os.makedirs(tmp)
shutil.copy(os.path.join(ROOT, "chain_router.py"), os.path.join(tmp, "chain_router.py"))
shutil.copytree(os.path.join(ROOT, "router"), os.path.join(tmp, "router"),
                ignore=shutil.ignore_patterns("__pycache__"))

cfg = {
    "listen_port": RT_PORT, "listen_key": KEY, "max_concurrency": 8,
    "fail_threshold": 1, "demote_seconds": 60,
    "retry_rounds": 1, "retry_wait": 6,
    "silent_timeout": 10, "plain_first_timeout": 10,
    "request_timeout": 20, "chain_timeout": 60, "session_affinity": False,
    "providers": {"fake": {"base": "http://127.0.0.1:%d/v1" % UP_PORT, "key": "k"}},
    "chains": {"flapg": ["fake/flap", "fake/down"],
               "brokeg": ["fake/broke", "fake/broke2"],
               "mixedg": ["fake/mixflap", "fake/broke3"]},
    "default_chain": "flapg",
}
with open(os.path.join(tmp, "config.json"), "w", encoding="utf-8") as f:
    json.dump(cfg, f, ensure_ascii=False, indent=2)

if not free_port(UP_PORT) or not free_port(RT_PORT):
    print("端口被占，先停掉占用者")
    sys.exit(2)

up = ThreadingHTTPServer(("127.0.0.1", UP_PORT), Up)
threading.Thread(target=up.serve_forever, daemon=True).start()
OUT = open(os.path.join(tmp, "out.log"), "ab")
ERR = open(os.path.join(tmp, "err.log"), "ab")
proc = subprocess.Popen([sys.executable, "-X", "utf8", "chain_router.py", "--no-browser"], cwd=tmp,
                        stdout=OUT, stderr=ERR, creationflags=0x00000008 | 0x00000200)


def wait_port(port, secs=15):
    end = time.time() + secs
    while time.time() < end:
        s = socket.socket()
        s.settimeout(0.3)
        try:
            s.connect(("127.0.0.1", port))
            return True
        except OSError:
            time.sleep(0.2)
        finally:
            s.close()
    return False


def ask(model):
    req = urllib.request.Request(
        "http://127.0.0.1:%d/v1/chat/completions" % RT_PORT,
        data=json.dumps({"model": model,
                         "messages": [{"role": "user", "content": "你好"}]}).encode(),
        headers={"Content-Type": "application/json", "Authorization": "Bearer " + KEY})
    t0 = time.time()
    try:
        r = urllib.request.urlopen(req, timeout=40)
        return r.getcode(), r.read().decode("utf-8", "replace"), time.time() - t0
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace"), time.time() - t0


try:
    check("路由起来了", wait_port(RT_PORT))

    print("---- 端到端：一家抖一下，另一家一直挂 ----")
    code, raw, secs = ask("flapg")
    check("客户端最终拿到成功（不再被一次抖动打断）", code == 200 and "好了" in raw,
          (code, raw[:60]))
    check("确实等了一会儿才回头（≥3 秒）", secs >= 3, round(secs, 1))
    check("回头只花一两轮，没有无限拖", secs < 20, round(secs, 1))
    check("抖过的那家被打了两次", Up.hits.get("flap") == 2, Up.hits.get("flap"))

    st8 = json.loads(urllib.request.urlopen(
        "http://127.0.0.1:%d/_state" % RT_PORT, timeout=10).read().decode())
    row = (st8.get("logs") or [{}])[0]
    check("这一行记成成功", row.get("ok") is True, row.get("result"))
    att = row.get("attempts") or []
    check("明细里能看到「抖 → 换人 → 回头成功」三次", len(att) == 3,
          [(a.get("member"), a.get("ok")) for a in att])
    # pid 解耦后成员行 id 是 pid 串（p_xxxx/flap），display 才是显示名
    check("抖过的那家没被记成故障", any(
        str(r.get("display") or "") == "fake/flap" and (r.get("fails") or 0) == 0
        for g in st8.get("groups") or [] for r in g.get("members") or []))

    print("---- 端到端：一抖一没钱 ----")
    code3, raw3, secs3 = ask("mixedg")
    check("抖的那家被救回来，请求成功", code3 == 200 and "好了" in raw3, (code3, raw3[:50]))
    check("没钱的那家没有被重扫（只敲了一次）", Up.hits.get("broke3") == 1,
          Up.hits.get("broke3"))
    st9 = json.loads(urllib.request.urlopen(
        "http://127.0.0.1:%d/_state" % RT_PORT, timeout=10).read().decode())
    row9 = next((x for x in st9.get("logs") or [] if x.get("group") == "mixedg"), {})
    att9 = row9.get("attempts") or []
    skips = [a for a in att9 if a.get("skip")]
    check("明细里写明「已确认不可用，不再重试」",
          len(skips) == 1 and "不再重试" in (skips[0].get("why") or ""),
          [(a.get("member"), a.get("skip"), a.get("why")) for a in att9])
    check("没钱那家的 skip 也带着类别（页面能看到原因）",
          len(skips) == 1 and skips[0].get("kind") == "quota",
          skips[0].get("kind") if skips else "")

    print("---- 端到端：全组真没钱，别白等 ----")
    code2, raw2, secs2 = ask("brokeg")
    check("照实回 429", code2 == 429, code2)
    check("没有为「等一等」白熬几秒", secs2 < 2.5, round(secs2, 1))
finally:
    try:
        proc.terminate()
        proc.wait(timeout=10)
    except Exception:
        pass
    up.shutdown()
    OUT.close()
    ERR.close()
    try:
        shutil.rmtree(tmp)
    except Exception:
        pass

print("\n失败 %d 项" % len(fails))
sys.exit(1 if fails else 0)
