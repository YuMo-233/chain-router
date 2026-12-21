"""宁可等健康成员几秒，也别见缝就钻。

真实事故：组里只剩免费池一个名额，而 4 秒后有个干净成员就要解冻。老的策略是
「谁先空出来用谁」，于是立刻把请求交给了那个 64 秒必死的免费池，整单白跑。

这里验证两件事：
1. healthy_thaw 的判据：只认「记录干净（fails 为 0）+ 真的马上解冻（<=HEALTHY_WAIT）」
2. 真请求里：弱成员（从没成功过）没有被立刻派出去，调用记录里能看到「先不占」，
   而且这一单最后还是成功的

跑法：python -I 测试_等健康成员解冻.py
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
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from router import state                                        # noqa: E402
from router.health import Health, HEALTHY_WAIT, HOPELESS_KINDS   # noqa: E402

fails = []

# settle 会先问「这个成员还在配置里吗」，不在就整条丢掉。所以先把假成员挂进配置。
UNITS = ["pa/clean", "pb/dirty", "pc/hopeless", "pa/slow", "pb/soon", "pa/nobody"]
state.CONFIG.clear()
state.CONFIG.update({"chains": {"g": UNITS}, "providers": {}})


def check(label, cond, extra=""):
    print(("ok   " if cond else "FAIL ") + label + (("  " + str(extra)) if extra else ""),
          flush=True)
    if not cond:
        fails.append(label)


# ============================================================ 一、判据（确定性）
CFG = {"cooldown": {"transient": {"base": 4, "max": 4, "mult": 1},
                    "quota": {"base": 2, "max": 2, "mult": 1},
                    "auth": {"base": 2, "max": 2, "mult": 1}},
       "demote_seconds": 60, "fail_threshold": 2}
HARD = dict(CFG, fail_threshold=1)      # 一次失败就真冷却，用来造「有失败记录」的样本


def soft_cool(h, member):
    """刚成功过、随后抖了一下：until=now+DEMOTE_AVOID，cooling=False，fails 仍是 0。

    这就是「干净成员正在避让」——值得为它等的那种状态。
    """
    tok = h.acquire(member)
    h.settle(member, True, tok=tok, cfg=CFG)
    tok = h.acquire(member)
    h.settle(member, False, "transient", "抖一下", tok, cfg=CFG)


def hard_cool(h, member, kind="quota", cfg=HARD):
    """真失败进冷却：fails 会加 1，这就是「不干净」的样本。"""
    tok = h.acquire(member)
    h.settle(member, False, kind, "真失败", tok, cfg=cfg)


h = Health()
soft_cool(h, "pa/clean")
left, who = h.healthy_thaw(["pa/clean"])
check("干净 + 几秒解冻 → 认它", who == "pa/clean" and 0 < left <= HEALTHY_WAIT, (left, who))

check("排除名单里的不算", h.healthy_thaw(["pa/clean"], exclude={"pa/clean": "本轮已死"})
      == (None, ""), h.healthy_thaw(["pa/clean"], exclude={"pa/clean": "本轮已死"}))

h2 = Health()
soft_cool(h2, "pa/clean")
h2.state["pa/clean"]["until"] += HEALTHY_WAIT + 5      # 30 秒后才解冻：等不起
check("解冻太久的（> %s 秒）不算" % int(HEALTHY_WAIT),
      h2.healthy_thaw(["pa/clean"]) == (None, ""), h2.healthy_thaw(["pa/clean"]))

h3 = Health()
hard_cool(h3, "pb/dirty")                               # fails=1，冷却 2 秒
check("有失败记录的（fails>0）不算",
      h3.state["pb/dirty"]["fails"] == 1
      and h3.state["pb/dirty"]["until"] > time.time()
      and h3.healthy_thaw(["pb/dirty"]) == (None, ""),
      h3.healthy_thaw(["pb/dirty"]))

h4 = Health()
soft_cool(h4, "pc/hopeless")
h4.state["pc/hopeless"].update({"kind": "auth", "fails": 0})   # 死局：等一万年也一样
check("死局类别不算", ("auth" in HOPELESS_KINDS)
      and h4.healthy_thaw(["pc/hopeless"]) == (None, ""), h4.healthy_thaw(["pc/hopeless"]))

h5 = Health()
soft_cool(h5, "pa/slow")
soft_cool(h5, "pb/soon")
h5.state["pb/soon"]["until"] = h5.state["pa/slow"]["until"] - 2   # pb 更早解冻
left5, who5 = h5.healthy_thaw(["pa/slow", "pb/soon"])
check("几个都合格时挑最早解冻的那个", who5 == "pb/soon", (left5, who5))

check("一个候选都没有 → (None, '')", Health().healthy_thaw(["pa/nobody"]) == (None, ""))


# ============================================================ 二、真请求里的让位
PA_PORT = 18889      # 弱成员（从没成功过）
PB_PORT = 18888      # 健康成员（先成功一次，再抖动）
RT_PORT = 18887
KEY = "t0k"

FLAG = {"a": {"fail": False}, "b": {"fail": False}}


def make_up(port, name, ctl):
    hits = []

    class Up(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *a):
            pass

        def do_POST(self):
            n = int(self.headers.get("Content-Length") or 0)
            self.rfile.read(n)
            hits.append(time.time())
            if ctl["fail"]:
                body = json.dumps({"error": {"message": "上游挂了（测试）"}}).encode()
                self.send_response(503)
            else:
                body = json.dumps({"id": name, "object": "chat.completion",
                                   "choices": [{"index": 0,
                                                "message": {"role": "assistant",
                                                            "content": name},
                                                "finish_reason": "stop"}],
                                   "usage": {"completion_tokens": 2}}).encode()
                self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            try:
                self.wfile.write(body)
            except Exception:
                pass

    return Up, hits


def free_port(p):
    s = socket.socket()
    try:
        s.bind(("127.0.0.1", p))
        return True
    except OSError:
        return False
    finally:
        s.close()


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


def ask(text, out, timeout=60):
    req = urllib.request.Request(
        "http://127.0.0.1:%d/v1/chat/completions" % RT_PORT,
        data=json.dumps({"model": "t", "stream": False,
                         "messages": [{"role": "user", "content": text}]}).encode(),
        headers={"Content-Type": "application/json", "Authorization": "Bearer " + KEY})
    try:
        r = urllib.request.urlopen(req, timeout=timeout)
        out[text] = r.read().decode("utf-8", "replace")
    except Exception as e:
        out[text] = "ERR:" + str(e)


def ask_chain(chain, text, out):
    req = urllib.request.Request(
        "http://127.0.0.1:%d/v1/chat/completions" % RT_PORT,
        data=json.dumps({"model": chain, "stream": False,
                         "messages": [{"role": "user", "content": text}]}).encode(),
        headers={"Content-Type": "application/json", "Authorization": "Bearer " + KEY})
    try:
        r = urllib.request.urlopen(req, timeout=60)
        out[text] = r.read().decode("utf-8", "replace")
    except Exception as e:
        out[text] = "ERR:" + str(e)


if not all(free_port(p) for p in (PA_PORT, PB_PORT, RT_PORT)):
    print("端口被占，先停掉占用者")
    sys.exit(2)

UpA, hitsA = make_up(PA_PORT, "weak", FLAG["a"])
UpB, hitsB = make_up(PB_PORT, "good", FLAG["b"])
upA = ThreadingHTTPServer(("127.0.0.1", PA_PORT), UpA)
upB = ThreadingHTTPServer(("127.0.0.1", PB_PORT), UpB)
threading.Thread(target=upA.serve_forever, daemon=True).start()
threading.Thread(target=upB.serve_forever, daemon=True).start()

tmp = os.path.join(tempfile.gettempdir(), "crt_wait_healthy")
shutil.rmtree(tmp, ignore_errors=True)
os.makedirs(tmp)
shutil.copy(os.path.join(ROOT, "chain_router.py"), os.path.join(tmp, "chain_router.py"))
shutil.copytree(os.path.join(ROOT, "router"), os.path.join(tmp, "router"),
                ignore=shutil.ignore_patterns("__pycache__"))

cfg = {
    "listen_port": RT_PORT, "listen_key": KEY, "max_concurrency": 8,
    "fail_threshold": 2,
    # plain_first_timeout 是成员的「开口耐心」：派出前路由会先看整组剩余时间够不够
    # 它开口，不够这轮就不试。它若跟 chain_timeout 一样大，一次失败加一轮等待后
    # 剩余时间必然小于它，重试永远被「整组只剩 X 秒，不够它开口」拦下——想观察的
    # 避让/让位根本没机会发生。压到 5 秒，transient 503 + 重试才塞得进整组预算。
    "silent_timeout": 20, "plain_first_timeout": 5,
    "request_timeout": 40, "chain_timeout": 20, "session_affinity": False,
    "providers": {
        "pa": {"base": "http://127.0.0.1:%d/v1" % PA_PORT, "key": "k"},
        "pb": {"base": "http://127.0.0.1:%d/v1" % PB_PORT, "key": "k"},
    },
    # 弱成员排在最前面：老策略会立刻用它
    "chains": {"warm": ["pb/good"], "t": ["pa/weak", "pb/good"]},
    "default_chain": "t",
}
with open(os.path.join(tmp, "config.json"), "w", encoding="utf-8") as f:
    json.dump(cfg, f, ensure_ascii=False, indent=2)

OUT = open(os.path.join(tmp, "out.log"), "ab")
ERR = open(os.path.join(tmp, "err.log"), "ab")
proc = subprocess.Popen([sys.executable, "-X", "utf8", "chain_router.py", "--no-browser"],
                        cwd=tmp, stdout=OUT, stderr=ERR,
                        creationflags=0x00000008 | 0x00000200)


def get(path):
    req = urllib.request.Request("http://127.0.0.1:%d%s" % (RT_PORT, path),
                                 headers={"Origin": "http://127.0.0.1:%d" % RT_PORT})
    return json.loads(urllib.request.urlopen(req, timeout=15).read().decode())


try:
    check("路由起来了", wait_port(RT_PORT))

    # 1) 先让健康成员有个干净的成功记录（别的进程刚起时 ok_at=0，会算成"从没跑通"）
    warm = {}
    ask_chain("warm", "warm-up", warm)
    check("健康成员预热成功", warm.get("warm-up", "").startswith("{"), warm.get("warm-up", "")[:40])
    
    # 预热请求的响应比路由归还并发名额先一步到手：不等名额归零就放 503 进来，路由
    # 会同时看到两个在飞请求，把这次 503 归因成「挤」而学出并发上限 1，成员停在
    # 正常态，避让根本不出现（偶发挂就是这个）。等 concur.inflight 归零再抖它。
    inflight_end = time.time() + 5.0
    while time.time() < inflight_end:
        st0 = get("/_state")
        inflight = None
        for g in st0.get("groups") or []:
            for m in g.get("members") or []:
                if (m.get("display") or "") == "pb/good":
                    inflight = int((m.get("concur") or {}).get("inflight") or 0)
        if inflight == 0:
            break
        time.sleep(0.1)

    # 2) 让它抖一下：干净成员进入「避让几秒」，fails 仍是 0
    FLAG["b"]["fail"] = True
    bg = {}
    threading.Thread(target=ask_chain, args=("warm", "bg-fail", bg), daemon=True).start()
    # 后台 503 从发出到落到成员状态，快慢看机器速度：固定 sleep 在慢的 CI 机上
    # 常常在避让还没出现时就去查状态，改成轮询 /_state 等避让出现（最多 6 秒）。
    good = None
    deadline = time.time() + 6.0
    while time.time() < deadline:
        st = get("/_state")
        good = None
        for g in st.get("groups") or []:
            for m in g.get("members") or []:
                if (m.get("display") or "") == "pb/good":
                    good = m
        if good is not None and float(good.get("left") or 0) > 0:
            break
        time.sleep(0.2)
    check("健康成员已进入避让（但没记故障）",
          good is not None and float(good.get("left") or 0) > 0
          and int(good.get("fails") or 0) == 0, good)

    # 3) 真正的验证：弱成员排在最前，但它不该被立刻派出去
    before_a = len(hitsA)
    t0 = time.time()
    out = {}
    ask_chain("t", "probe", out)          # 阻塞，直到这单成功
    elapsed = time.time() - t0

    check("这一单最后还是成功了", out.get("probe", "").startswith("{"), out.get("probe", "")[:60])
    check("弱成员没有被立刻派出去（让位了）", elapsed >= 1.5, "%.2fs" % elapsed)
    check("弱成员确实在下游被用上了", len(hitsA) > before_a, (before_a, len(hitsA)))

    rows = get("/_state").get("logs") or []
    defer = None
    for row in rows:
        for a in (row.get("attempts") or []):
            if a.get("skip") and "先不占" in (a.get("why") or ""):
                defer = a
    check("记录里能看到「先不占」的让位明细", defer is not None, defer)
finally:
    try:
        proc.terminate()
        proc.wait(timeout=5)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass
    upA.shutdown()
    upB.shutdown()
    OUT.close()
    ERR.close()

print()
if fails:
    print("失败 %d 项：%s" % (len(fails), "、".join(fails)))
    sys.exit(1)
print("全部通过")
