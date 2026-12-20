# -*- coding: utf-8 -*-
"""均衡负载（Item 510）：组级开关，默认关。

  1. 默认关＝选成员与改动前逐一致（回归护栏，最重要）
  2. 开＝没满、能接活的成员里挑负载率最低（在跑÷并发上限）；并列按配置顺序
  3. 开＝被降权成员不进均衡候选（除非全组只剩它们）
  4. 开＝置顶成员仍最先试
  5. 开＝同会话亲和成员可用时仍优先（会话内粘住）
  6. 并发满/冷却成员不会被均衡挑中去打（acquire 硬挡仍生效）
  7. cap=0（无限并发）成员按在跑数计负载率，不特殊优待
  配置：balance 默认 false、老配置缺键补 false、保存只给才写

跑法：python -I -X utf8 tests/测试_均衡负载.py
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

from router import state                                     # noqa: E402
from router.core import group_balance                        # noqa: E402
from router.config import config_from_ui, normalize          # noqa: E402
from router.health import HEALTH, order_by_balance           # noqa: E402

fails = []


def check(label, cond, extra=""):
    print(("ok   " if cond else "FAIL ") + label + (("  " + str(extra)) if extra else ""), flush=True)
    if not cond:
        fails.append(label)


# ============================================================
# 一、读取口径（确定性）
# ============================================================
def inj(d):
    return dict(chains={"g": ["pa/1"]}, system_inject_by_chain=d)

check("没写 balance 的组 → 默认关", group_balance(inj({"g": {"on": True, "text": "x"}}), "g") is False)
check("整份配置里没有这个组 → 默认关", group_balance(inj({}), "g") is False)
check("balance: true → 开", group_balance(inj({"g": {"balance": True}}), "g") is True)
check("balance: false → 关", group_balance(inj({"g": {"balance": False}}), "g") is False)
check("组记录不是对象（旧数据写坏了）→ 默认关，不崩", group_balance(inj({"g": "乱写"}), "g") is False)
check("没有 system_inject_by_chain 的配置也不崩", group_balance({}, "g") is False)

# ============================================================
# 二、保存 / 下发都不丢开关（照 expose 的模板）
# ============================================================
MINI = {
    "providers": {"pa": {"base": "http://127.0.0.1:1/v1", "pid": "p1"}},
    "listen_port": 19999, "max_concurrency": 8,
    "chains": {"g": ["pa/1"], "h": ["pa/1"]},
}


def ui(inj_map):
    c = dict(MINI)
    c["system_inject_by_chain"] = inj_map
    return c

c1, e1, _ = config_from_ui(ui({"g": {"on": True, "text": "T", "balance": True}}), {})
check("保存：打开的开关跟着写进配置",
      c1 is not None and not e1
      and c1["system_inject_by_chain"]["g"].get("balance") is True,
      e1 or (c1 or {}).get("system_inject_by_chain"))

c2, e2, _ = config_from_ui(ui({"g": {"on": True, "text": "T"}}), {})
check("保存：没给 balance 时不写这个键（读取按默认关对待）",
      c2 is not None and not e2
      and "balance" not in c2["system_inject_by_chain"]["g"]
      and group_balance(c2, "g") is False,
      e2 or (c2 or {}).get("system_inject_by_chain"))

c3, e3, _ = config_from_ui(ui({"g": {"on": True, "text": "T", "balance": False}}), {})
check("保存：明确关掉的开关写成 false",
      c3 is not None and not e3
      and c3["system_inject_by_chain"]["g"].get("balance") is False,
      e3 or (c3 or {}).get("system_inject_by_chain"))

n1, bad1 = normalize(dict(MINI, system_inject_by_chain={"g": {"on": True, "text": "T", "balance": True}}))
check("加载：balance 存成 true 原样保留", group_balance(n1, "g") is True,
      bad1 or n1.get("system_inject_by_chain"))

n2, bad2 = normalize(dict(MINI, system_inject_by_chain={"g": {"on": True, "text": "T"}}))
check("加载：没写 balance 的旧配置按默认关对待", group_balance(n2, "g") is False,
      bad2 or n2.get("system_inject_by_chain"))

state.CONFIG.clear()
state.CONFIG.update(n1)
from router import config as _cfgmod                            # noqa: E402
_cfgmod.CONFIG = state.CONFIG
pub = _cfgmod.public_config()
check("下发：public_config 把 balance=true 带给页面",
      (pub.get("system_inject_by_chain") or {}).get("g", {}).get("balance") is True,
      pub.get("system_inject_by_chain"))

state.CONFIG.clear()
state.CONFIG.update(n2)
pub2 = _cfgmod.public_config()
check("下发：老配置缺 balance 键按默认 false 补上",
      (pub2.get("system_inject_by_chain") or {}).get("g", {}).get("balance") is False,
      pub2.get("system_inject_by_chain"))

# ============================================================
# 三、均衡重排 order_by_balance（单元，直接操纵 HEALTH 状态）
# ============================================================
def hold(m, n=1):
    """把 n 个并发名额占住不放开（acquire 后不 release）。"""
    for _ in range(n):
        tok = HEALTH.acquire(m)
        if tok is None:
            tok = HEALTH.acquire(m, force=True)
    return True


def demote(m):
    """走一遍 失败→降权→放开，制造一个「排队尾」成员。"""
    tok = HEALTH.acquire(m)
    if tok is None:
        tok = HEALTH.acquire(m, force=True)
    HEALTH.settle(m, False, "transient", "超时", tok,
                  cfg={"demote_seconds": 60, "fail_threshold": 1}, inflight=1)
    HEALTH.release(m, tok)


def cap_cfg(cap_map):
    return {"concurrency_by_member": cap_map}


# HEALTH 只认「在当前配置里」的成员（_known）：先把测试成员注册进一个组，
# 不然 acquire 一律返回 None，占名额/降权都造不出来
state.CONFIG.clear()
state.CONFIG.update({"chains": {"g": [
    "bal/m1", "bal/m2", "bal/m3", "bal/m4", "bal/m5",
    "bal/c1", "bal/c2", "bal/c3", "bal/c4",
    "bal/p1", "bal/p2", "bal/p3",
    "bal/w1", "bal/w2", "bal/w3",
    "bal/x1", "bal/x2", "bal/x3", "bal/x4",
    "bal/y1", "bal/y2",
]}, "providers": {}})


print("---- b) 负载率升序；并列按配置顺序 ----")
# m1: 在跑1÷上限2=0.5   m2: 在跑2÷上限2=1.0（满）
# m3: 在跑0÷上限4=0.0   m4: 无上限、在跑0=0.0（与 m3 并列，m3 靠前）
# m5: 在跑1÷上限1=1.0（满，与 m2 并列，m2 靠前）
hold("bal/m1"), hold("bal/m2", 2), hold("bal/m5")
order = order_by_balance(["bal/m1", "bal/m2", "bal/m3", "bal/m4", "bal/m5"],
                          cap_cfg({"bal/m1": 2, "bal/m2": 2, "bal/m3": 4, "bal/m5": 1}))
check("没满的里负载率最低的先试；并列按配置顺序",
      order == ["bal/m3", "bal/m4", "bal/m1", "bal/m2", "bal/m5"], order)

print("---- c) 被降权的排最后，不进均衡候选 ----")
hold("bal/c1")
demote("bal/c2")
order = order_by_balance(["bal/c1", "bal/c2", "bal/c3"], cap_cfg({}))
check("负载率再低，降权的也排最后", order == ["bal/c3", "bal/c1", "bal/c2"], order)
demote("bal/c4")
demote("bal/c1")     # 两个都降权：全组只剩降权的，按配置顺序
order = order_by_balance(["bal/c4", "bal/c1"], cap_cfg({}))
check("全组只剩降权的时照旧按配置顺序（它们仍可能被试）",
      order == ["bal/c4", "bal/c1"], order)

print("---- d) 置顶压过均衡 ----")
hold("bal/p1", 2)          # p1 负载率 2.0，但 p3 被置顶
with state.PINS_LOCK:
    state.PINS["balg"] = {"member": "bal/p3", "until": time.time() + 60}
order = order_by_balance(["bal/p1", "bal/p2", "bal/p3"], cap_cfg({}), "balg")
check("置顶成员最前，哪怕别人更闲", order[0] == "bal/p3", order)
with state.PINS_LOCK:
    state.PINS["balg"]["until"] = time.time() - 1   # 置顶过期
order = order_by_balance(["bal/p1", "bal/p2", "bal/p3"], cap_cfg({}), "balg")
check("置顶过期后不再压阵（p2 在跑0 最先）", order[0] == "bal/p2", order)

print("---- e) 会话亲和成员可用时仍优先 ----")
hold("bal/w1", 2)          # w1 负载率最高，但 w3 是本会话亲和钉着的
order = order_by_balance(["bal/w1", "bal/w2", "bal/w3"], cap_cfg({}), None,
                         warm="bal/w3")
check("亲和成员排到非降权成员最前（会话内粘住）", order[0] == "bal/w3", order)
demote("bal/w3")
order = order_by_balance(["bal/w1", "bal/w2", "bal/w3"], cap_cfg({}), None,
                         warm="bal/w3")
check("亲和成员被降权时按降权走（降权排最后）", order == ["bal/w2", "bal/w1", "bal/w3"], order)

print("---- g) cap=0 无限并发按在跑数计，不特殊优待 ----")
# x1: 无上限、在跑2 → 2.0   x2: 在跑1÷上限4=0.25
# x3: 在跑1÷上限2=0.5      x4: 无上限、在跑1 → 1.0
hold("bal/x1", 2), hold("bal/x2"), hold("bal/x3"), hold("bal/x4")
order = order_by_balance(["bal/x1", "bal/x2", "bal/x3", "bal/x4"],
                          cap_cfg({"bal/x2": 4, "bal/x3": 2}))
check("cap=0 按在跑数算，照样排得靠后",
      order == ["bal/x2", "bal/x3", "bal/x4", "bal/x1"], order)

print("---- f) acquire 硬挡仍生效（均衡只决定先试谁） ----")
state.CONFIG["concurrency_by_member"] = {"bal/y1": 1}   # 直接 acquire 走全局配置里的上限
hold("bal/y1")
check("并发满的成员 acquire 敲不开", HEALTH.acquire("bal/y1") is None)
demote("bal/y2")
check("降权冷却中的成员 acquire 敲不开", HEALTH.acquire("bal/y2") is None,
      HEALTH.snapshot().get("bal/y2", {}).get("left"))
order = order_by_balance(["bal/y1", "bal/y2"], cap_cfg({}))
check("均衡不把满/降权成员从名单里摘掉（敲不敲由 acquire 说了算）",
      sorted(order) == ["bal/y1", "bal/y2"], order)


# ============================================================
# 四、端到端：真进程，假上游占着并发名额看先敲谁
# ============================================================
UP_PORT = 18917
RT_PORT = 18918
KEY = "t0k"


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
        if model in ("slow", "slow2"):
            time.sleep(2.5)   # 占住名额 2.5 秒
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


tmp = os.path.join(tempfile.gettempdir(), "crt_balance")
shutil.rmtree(tmp, ignore_errors=True)
os.makedirs(tmp)
shutil.copy(os.path.join(ROOT, "chain_router.py"), os.path.join(tmp, "chain_router.py"))
shutil.copytree(os.path.join(ROOT, "router"), os.path.join(tmp, "router"),
                ignore=shutil.ignore_patterns("__pycache__"))

cfg = {
    "listen_port": RT_PORT, "listen_key": KEY, "max_concurrency": 8,
    "fail_threshold": 1, "chain_timeout": 60, "session_affinity": False,
    "concurrency_by_member": {"fake/slow": 1, "fake/slow2": 1},
    "providers": {"fake": {"base": "http://127.0.0.1:%d/v1" % UP_PORT, "key": "k"}},
    "chains": {"holdg": ["fake/slow"], "holdg2": ["fake/slow2"],
               "goff": ["fake/slow", "fake/slow2"],
               "gon": ["fake/slow", "fake/slow2"]},
    "system_inject_by_chain": {"gon": {"balance": True}},
    "default_chain": "goff",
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


def ask(model, tag="q"):
    req = urllib.request.Request(
        "http://127.0.0.1:%d/v1/chat/completions" % RT_PORT,
        data=json.dumps({"model": model,
                         "messages": [{"role": "user", "content": tag}]}).encode(),
        headers={"Content-Type": "application/json", "Authorization": "Bearer " + KEY})
    try:
        r = urllib.request.urlopen(req, timeout=50)
        return r.getcode(), r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")


def state_logs():
    return json.loads(urllib.request.urlopen(
        "http://127.0.0.1:%d/_state" % RT_PORT, timeout=10).read().decode())


def hold_async(group):
    t = threading.Thread(target=ask, args=(group, "hold-" + group + str(time.time())),
                         daemon=True)
    t.start()
    return t


try:
    check("路由起来了", wait_port(RT_PORT))

    print("---- a) 默认关：照旧压队首（上方满着也先敲它、记一条跳过再换人） ----")
    hold_async("holdg")
    time.sleep(0.8)
    base_a = dict(Up.hits)   # 占名额的那发已经打过 slow 一次，从这里起算增量
    code_a, raw_a = ask("goff", "a1")
    check("默认关的请求照样成功（从第二个成员走）", code_a == 200 and "好了" in raw_a,
          (code_a, raw_a[:60]))
    check("slow 没被真打出去（acquire 硬挡）",
          Up.hits.get("slow", 0) == base_a.get("slow", 0),
          (base_a.get("slow"), Up.hits.get("slow")))
    row_a = next((x for x in state_logs().get("logs") or [] if x.get("group") == "goff"), {})
    att_a = row_a.get("attempts") or []
    check("先试的是排最前的 slow，且记了「并发已满」跳过",
          len(att_a) >= 2 and att_a[0].get("member") == "fake/slow" and att_a[0].get("skip")
          and "并发已满" in (att_a[0].get("why") or ""),
          [(a.get("member"), a.get("skip"), a.get("why")) for a in att_a])
    check("第二个成员接住",
          att_a[-1].get("member") == "fake/slow2" and att_a[-1].get("ok") is True,
          [(a.get("member"), a.get("ok")) for a in att_a])

    print("---- b) 开：先挑最闲的，满着的那个根本轮不到 ----")
    hold_async("holdg")
    time.sleep(0.8)
    code_b, raw_b = ask("gon", "b1")
    check("均衡组照样成功", code_b == 200 and "好了" in raw_b, (code_b, raw_b[:60]))
    row_b = next((x for x in state_logs().get("logs") or [] if x.get("group") == "gon"), {})
    att_b = row_b.get("attempts") or []
    check("成功前只打了最闲的 slow2 一个成员",
          len(att_b) == 1 and att_b[0].get("member") == "fake/slow2" and att_b[0].get("ok") is True,
          [(a.get("member"), a.get("ok"), a.get("why")) for a in att_b])

    print("---- f) 开：并发全满时均衡也敲不开任何成员，等解冻后才走 ----")
    hold_async("holdg")
    hold_async("holdg2")
    time.sleep(0.8)
    base_hits = dict(Up.hits)   # 两发占名额的都打过了，从这里起算增量
    box = {}

    def ask_gon():
        box["r"] = ask("gon", "c1")

    t_c = threading.Thread(target=ask_gon, daemon=True)
    t_c.start()
    time.sleep(1.0)
    during = {m: Up.hits.get(m, 0) - base_hits.get(m, 0) for m in ("slow", "slow2")}
    check("等待窗口里两个满员都没被真打出去",
          during["slow"] == 0 and during["slow2"] == 0 and t_c.is_alive(),
          (during, t_c.is_alive()))
    t_c.join(timeout=30)
    check("等到位子空出来后请求成功（不是判死）",
          box.get("r", (0, ""))[0] == 200,
          (box.get("r") or ("", ""))[1][:60])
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
