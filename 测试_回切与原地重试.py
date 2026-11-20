"""冒烟：回切高优先级 + 抖动时原地重试。

背景（用户原话的意图）：
  上方模型 = 额度多、每日刷新、但抖动频繁；下方 = 稳定但要花累计额度/自付费。
  要求：上方因偶发错误临时冷却、本会话漂到下方后，不能因为「已经切过去」就
  一直耗下方的累计额度。上方一恢复（不再冷却/不再降权）就该回切，优先吃每日
  刷新额度；抖的那一下先给上方重试几次，别急着换下方（既省下方钱，也少炸缓存）。

本文件盯两件事：
  1) affinity_yield —— 亲和在「上方还有可用成员」时必须让位（这是长期不回切的根因修复）。
  2) inline_retry_policy + 端到端 —— 抖动时先在同一个成员上原地重试，撑过去就用它。

跑法：python -I 测试_回切与原地重试.py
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

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)

UP_PORT = 18895
RT_PORT = 18894
KEY = "t0k"
fails = []


def check(label, cond, extra=""):
    print(("ok   " if cond else "FAIL ") + label + (("  " + str(extra)) if extra else ""),
          flush=True)
    if not cond:
        fails.append(label)


from router import state                                          # noqa: E402
from router.config import DEFAULTS, normalize                     # noqa: E402
from router.health import (HEALTH, INLINE_RETRY_MAX,              # noqa: E402
                           INLINE_RETRY_WAIT, affinity_yield,
                           inline_retry_policy)

MEMBERS = ["up/m1", "up/m2", "down/m3"]
state.CONFIG.clear()
state.CONFIG.update({"chains": {"g": MEMBERS}, "providers": {}})

print("---- affinity_yield：上方可用时亲和不许抢位 ----")
# 全健康：warm 在下方（down/m3），上方两个都可用 → 让位
check("上方都健康 → 亲和让位", affinity_yield(MEMBERS, "down/m3") is True)
# warm 本来就在最前 → 没什么可让的
check("warm 已在队首 → 不涉及让位", affinity_yield(MEMBERS, "up/m1") is False)
# 上方第一个在冷却（left>0），第二个可用 → 仍应让位（还有可用上方）
now = time.time()
HEALTH._get("up/m1")["until"] = now + 60
HEALTH._get("up/m1")["cooling"] = True
check("上方第一个冷却、第二个可用 → 仍让位", affinity_yield(MEMBERS, "down/m3") is True)
# 上方第一个可用，第二个在降权 → 还有可用上方 → 让位
HEALTH.settle("up/m1", True)  # 清掉 m1 冷却
HEALTH._get("up/m2")["demote"] = now + 60
check("上方第二个降权、第一个可用 → 让位", affinity_yield(MEMBERS, "down/m3") is True)
# 上方全都不可用（一个冷却、一个降权）→ 亲和生效（把下方提前）
HEALTH._get("up/m1")["until"] = now + 60
HEALTH._get("up/m1")["cooling"] = True
check("上方全不可用 → 亲和生效（不回钉让位）", affinity_yield(MEMBERS, "down/m3") is False)
# warm 不在名单里 → 不涉及
check("warm 不在名单 → 不涉及让位", affinity_yield(MEMBERS, "ghost/x") is False)

print("---- 回切：上方恢复后，亲和不再把下方钉死 ----")
# 模拟用户场景：上方冷却 → 本会话漂到下方跑通 → 亲和记下下方
# 之后上方冷却到期（until 回到过去），下一轮新请求必须能回切上方
from router.health import order_by_demote                        # noqa: E402
from router.core import take_affinity, record_affinity            # noqa: E402
state.AFFINITY.clear()
sess = "sess-recover"
HEALTH._get("up/m2")["demote"] = 0.0     # 清掉上一段留下的降权
HEALTH._get("up/m2")["until"] = 0.0
HEALTH._get("up/m1")["until"] = now + 60
HEALTH._get("up/m1")["cooling"] = True
record_affinity(sess, "down/m3")   # 会话已漂到下方
warm = take_affinity(sess, MEMBERS, HEALTH)
check("亲和命中下方", warm == "down/m3", warm)
# 上方还冷却时：亲和不抢上方（m1 冷却但 m2 可用 → 让位）
check("上方仍有一个可用 → 让位、按配置顺序先试 m2",
      affinity_yield(MEMBERS, "down/m3") is True)
# 上方冷却到期：m1 也恢复了
HEALTH._get("up/m1")["until"] = 0.0
HEALTH._get("up/m1")["cooling"] = False
snap = HEALTH.snapshot()
check("上方全部恢复 → 亲和让位（会先试 m1，回切成功）",
      affinity_yield(MEMBERS, "down/m3", snap) is True)

print("---- inline_retry_policy：抖动原地重试旋钮 ----")
check("默认关闭（0 次，老行为不变）", inline_retry_policy({}) == (0, 2.0))
check("读配置", inline_retry_policy({"inline_retry": 2, "inline_retry_wait": 3})
      == (2, 3.0))
check("超上限夹到 INLINE_RETRY_MAX",
      inline_retry_policy({"inline_retry": 99})[0] == INLINE_RETRY_MAX)
check("间隔超上限夹到 INLINE_RETRY_WAIT",
      inline_retry_policy({"inline_retry_wait": 99})[1] == float(INLINE_RETRY_WAIT))
check("负数夹到 0", inline_retry_policy({"inline_retry": -5, "inline_retry_wait": -5})
      == (0, 0.0))

print("---- normalize：手改 config.json 写歪了也不拦启动 ----")
c = dict(DEFAULTS)
c["inline_retry"] = 99
c["inline_retry_wait"] = -1
normalize(c)
check("normalize 夹 inline_retry", c["inline_retry"] == INLINE_RETRY_MAX, c["inline_retry"])
check("normalize 夹 inline_retry_wait", c["inline_retry_wait"] == 0, c["inline_retry_wait"])
c2 = dict(DEFAULTS)
normalize(c2)
check("默认值过 normalize 不变", (c2["inline_retry"], c2["inline_retry_wait"]) == (0, 2),
      (c2["inline_retry"], c2["inline_retry_wait"]))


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
            # 抖一下就好：验证「原地重试撑过去就不换下方」
            if nth == 1:
                return self._send(503, {"error": {"message": "temporarily unavailable",
                                                  "type": "service_unavailable"}})
        elif model == "always":
            # 一直抖：验证原地重试会用尽、然后乖乖换人（不会无限重试）
            return self._send(503, {"error": {"message": "temporarily unavailable",
                                              "type": "service_unavailable"}})
        elif model == "dead":
            return self._send(503, {"error": {"message": "temporarily unavailable",
                                              "type": "service_unavailable"}})
        # good 落到下面的 200 分支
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


tmp = os.path.join(tempfile.gettempdir(), "crt_switchback")
shutil.rmtree(tmp, ignore_errors=True)
os.makedirs(tmp)
shutil.copy(os.path.join(ROOT, "chain_router.py"), os.path.join(tmp, "chain_router.py"))
shutil.copytree(os.path.join(ROOT, "router"), os.path.join(tmp, "router"),
                ignore=shutil.ignore_patterns("__pycache__"))

cfg = {
    "listen_port": RT_PORT, "listen_key": KEY, "max_concurrency": 8,
    "fail_threshold": 1, "demote_seconds": 60,
    "retry_rounds": 0, "retry_wait": 0,
    # 关键：打开原地重试，抖一下先在该成员上重试再换人
    "inline_retry": 2, "inline_retry_wait": 1,
    "silent_timeout": 10, "plain_first_timeout": 10,
    "request_timeout": 20, "chain_timeout": 60, "session_affinity": False,
    "providers": {"fake": {"base": "http://127.0.0.1:%d/v1" % UP_PORT, "key": "k"}},
    # 上方是一抖就好的 flap，下方是一直挂的 dead——验证原地重试能救回上方
    "chains": {"g": ["fake/flap", "fake/dead"],
               # 上方一直抖、下方正常：验证重试会用尽而换人，不会无限赖在上方
               "g2": ["fake/always", "fake/good"]},
    "default_chain": "g",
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
proc = subprocess.Popen([sys.executable, "-X", "utf8", "chain_router.py", "--no-browser"],
                        cwd=tmp, stdout=OUT, stderr=ERR,
                        creationflags=0x00000008 | 0x00000200)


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


def ask(model, prompt="你好"):
    req = urllib.request.Request(
        "http://127.0.0.1:%d/v1/chat/completions" % RT_PORT,
        data=json.dumps({"model": model,
                         "messages": [{"role": "user", "content": prompt}]}).encode(),
        headers={"Content-Type": "application/json", "Authorization": "Bearer " + KEY})
    t0 = time.time()
    try:
        r = urllib.request.urlopen(req, timeout=40)
        return r.getcode(), r.read().decode("utf-8", "replace"), time.time() - t0
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace"), time.time() - t0


try:
    check("路由起来了", wait_port(RT_PORT))

    print("---- 端到端：上方抖一下就好，原地重试应把它救回来、不换下方 ----")
    code, raw, secs = ask("g")
    check("客户端拿到成功", code == 200 and "好了" in raw, (code, raw[:60]))
    check("上方 flap 被原地打了两次（重试成功，没换到 dead）",
          Up.hits.get("flap") == 2, Up.hits.get("flap"))
    check("下方的 dead 一次都没被敲（省下了下方额度）",
          Up.hits.get("dead", 0) == 0, Up.hits.get("dead"))
    check("确实为原地重试等了一下（≥1 秒）", secs >= 1.0, round(secs, 1))

    st = json.loads(urllib.request.urlopen(
        "http://127.0.0.1:%d/_state" % RT_PORT, timeout=10).read().decode())
    row = (st.get("logs") or [{}])[0]
    att = row.get("attempts") or []
    flap_tries = [a for a in att if a.get("member") == "fake/flap" and not a.get("skip")]
    check("明细里有两笔 flap 尝试（先抖后成）", len(flap_tries) == 2,
          [(a.get("member"), a.get("ok")) for a in att])
    check("最终这一行是成功", row.get("ok") is True, row.get("result"))

    print("---- 端到端：上方一直抖，重试用尽后应换到下方 ----")
    code2, raw2, secs2 = ask("g2")
    check("客户端仍拿到成功（换人兜住了）", code2 == 200 and "好了" in raw2,
          (code2, raw2[:50]))
    # inline_retry=2 → 上方至少被原地打 1+2=3 次，之后才换人
    check("上方被打了 1+重试 次（用尽才换）", Up.hits.get("always") == 3,
          Up.hits.get("always"))
    check("重试用尽后换到了下方 good", Up.hits.get("good") == 1, Up.hits.get("good"))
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
