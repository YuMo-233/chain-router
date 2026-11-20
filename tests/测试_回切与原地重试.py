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

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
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

print("---- config_from_ui：页面上填的数怎么收（链路别漂） ----")
from router.config import config_from_ui                       # noqa: E402
# config_from_ui 会先校验供应商/路由组，缺了直接返回 None；给一份最小可用底座
_base = {"providers": {"p": {"base": "http://x", "key": "k"}},
         "chains": {"g": ["p/m"]}, "default_chain": "g"}
raw = dict(DEFAULTS, **_base)
raw.update({"inline_retry": 99, "inline_retry_wait": 99})
c3, errs3, _w3 = config_from_ui(raw, {})
check("超上限被拦下（两条报错）", c3 is not None and len(errs3) == 2, errs3)
check("次数报错写的是 0 ~ %d" % INLINE_RETRY_MAX,
      any("0 ~ %d" % INLINE_RETRY_MAX in e for e in errs3), errs3)
check("间隔报错写的是 0 ~ %d" % INLINE_RETRY_WAIT,
      any("0 ~ %d" % INLINE_RETRY_WAIT in e for e in errs3), errs3)
check("超限时回退到默认值（0 / 2）",
      (c3 or {}).get("inline_retry") == 0 and (c3 or {}).get("inline_retry_wait") == 2,
      (c3 or {}).get("inline_retry"), )
cfg_edge, errs_edge, _ = config_from_ui(
    dict(DEFAULTS, **_base, inline_retry=INLINE_RETRY_MAX,
         inline_retry_wait=INLINE_RETRY_WAIT), {})
check("贴边的上限能存下去", cfg_edge is not None and not errs_edge, errs_edge)
check("存下去的就是填的那个数",
      cfg_edge and cfg_edge.get("inline_retry") == INLINE_RETRY_MAX
      and cfg_edge.get("inline_retry_wait") == INLINE_RETRY_WAIT)
raw_missing = dict(DEFAULTS, **_base)
raw_missing.pop("inline_retry", None)
raw_missing.pop("inline_retry_wait", None)
cfg_old, errs_old, _ = config_from_ui(raw_missing, {})
check("旧配置缺这两个键时取默认（0 / 2），不报错",
      cfg_old is not None and not errs_old
      and cfg_old.get("inline_retry") == 0 and cfg_old.get("inline_retry_wait") == 2,
      (errs_old, cfg_old and (cfg_old.get("inline_retry"),
                              cfg_old.get("inline_retry_wait"))))

print("---- 页面 JS 校验数字必须与 health 那份常量一致（四处定义别漂） ----")
import re                                                       # noqa: E402
psrc = open(os.path.join(ROOT, "router", "page.py"), encoding="utf-8").read()
m_ir = re.search(r"ir>=0&&ir<=(\d+)", psrc)
m_irw = re.search(r"irw>=0&&irw<=(\d+)", psrc)
check("页面找得到原地重试次数校验", bool(m_ir))
check("页面找得到原地重试间隔校验", bool(m_irw))
check("次数上限一致（页面 %s / 后端 %s）" % (m_ir and m_ir.group(1), INLINE_RETRY_MAX),
      bool(m_ir) and int(m_ir.group(1)) == INLINE_RETRY_MAX)
check("间隔上限一致（页面 %s / 后端 %s）" % (m_irw and m_irw.group(1), INLINE_RETRY_WAIT),
      bool(m_irw) and int(m_irw.group(1)) == INLINE_RETRY_WAIT)
check("说明里写清了 0 = 立刻连打",
      "0 = 不等待" in psrc or "0 = 立刻" in psrc, "说明要讲清 0 的后果")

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
        elif model == "nokey":
            # 硬故障：额度/鉴权类错误。原地重试没意义（等多久都不会变好），
            # 必须一次就换人，不能因为开了 inline_retry 而多打几次
            return self._send(402, {"error": {"message": "余额不足",
                                              "type": "insufficient_quota"}})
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
               "g2": ["fake/always", "fake/good"],
               # 上方硬故障（没钱）、下方正常：验证 402 不触发原地重试，一次就换
               "g3": ["fake/nokey", "fake/good"],
               # 时间闸门：上方死、下方 good。间隔设得很大（8 秒）而整组预算很小
               # （4 秒）——一次重试就会挤掉下方开口的时间，必须跳过重试直接换人
               "g4": ["fake/dead", "fake/good"]},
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

    print("---- 端到端：硬故障（402 余额不足）绝不原地重试，一次就换人 ----")
    Up.hits.pop("nokey", None)
    Up.hits.pop("good", None)
    code3, raw3, secs3 = ask("g3")
    check("客户端仍拿到成功（换到下方兜住）", code3 == 200 and "好了" in raw3,
          (code3, raw3[:50]))
    check("402 的上方只被打 1 次（没有原地重试）", Up.hits.get("nokey") == 1,
          Up.hits.get("nokey"))
    check("立刻换到下方 good（没在硬故障上空等）", Up.hits.get("good") == 1,
          Up.hits.get("good"))
    check("硬故障不等待（远小于一次重试间隔 1 秒）", secs3 < 0.9, round(secs3, 2))

    print("---- 端到端：时间闸门——重试会挤掉下方开口时间时，不重试直接换人 ----")
    # 见文件末尾的独立小路由（预算 5 秒 / 间隔 8 秒），这里的老路由预算 60 秒
    # 不会触发闸门，所以真正的闸门验证放在后面单独起实例。

    print("---- 端到端：x-router-tries 报的是成员数，不是打出去的次数 ----")
    # g 组的 flap 被原地打了 2 次，但仍只碰过 flap / dead 之外的一个成员
    r = urllib.request.urlopen(urllib.request.Request(
        "http://127.0.0.1:%d/v1/chat/completions" % RT_PORT,
        data=json.dumps({"model": "g",
                         "messages": [{"role": "user", "content": "你好"}]}).encode(),
        headers={"Content-Type": "application/json",
                 "Authorization": "Bearer " + KEY}), timeout=40)
    tries_hdr = r.headers.get("x-router-tries")
    r.read()
    check("原地重试 2 次后，头里仍报只试了 1 个成员", tries_hdr == "1", tries_hdr)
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

# ------------------------------------------------ 时间闸门（纯函数 + 独立小路由）
print("---- retry_fits：重试会不会挤掉下一个成员开口的时间 ----")
from router.health import retry_fits                             # noqa: E402
now0 = 1000.0
# 余 10 秒，要等 8 秒，下一个要 5 秒才开口 → 10-8=2 < 5，不够 → 不许重试
check("余 10s / 等 8s / 下方要 5s → 不许重试", retry_fits(now0 + 10, 8, 5, now0) is False)
# 余 30 秒，等 8 秒，下面要 5 秒 → 22 >= 5，够 → 允许
check("余 30s / 等 8s / 下方要 5s → 允许重试", retry_fits(now0 + 30, 8, 5, now0) is True)
# 没有整组时限：不禁
check("无 deadline（不限时）→ 允许", retry_fits(0, 8, 5, now0) is True)
# 后面没人了（next_need=0）：让它用完整预算
check("后面没有可试成员 → 允许", retry_fits(now0 + 1, 8, 0, now0) is True)
# 贴边：正好相等算够
check("余 13s / 等 8s / 下方要 5s（相等）→ 允许",
      retry_fits(now0 + 13, 8, 5, now0) is True)

print("---- 端到端：时间闸门真能保住下方（独立小路由：预算 12s / 开口 10s / 间隔 8s） ----")
# 这条路由专为闸门而生：整组预算 12 秒、单元格开口上限 10 秒、原地重试间隔 8 秒。
# 上方 dead 会立刻 503，此时剩 ~12 秒：若重试就要先等 8 秒，等完只剩 ~4 秒，
# 已不够下方 good 开口（需 10 秒）→ 下方被跳过 → 整组失败。闸门应识破这点，
# 跳过重试直接换到 good（剩 12 秒够它开口）。
RT2_PORT = RT_PORT + 3
tmp2 = os.path.join(tempfile.gettempdir(), "crt_gate")
shutil.rmtree(tmp2, ignore_errors=True)
os.makedirs(tmp2)
shutil.copy(os.path.join(ROOT, "chain_router.py"), os.path.join(tmp2, "chain_router.py"))
shutil.copytree(os.path.join(ROOT, "router"), os.path.join(tmp2, "router"),
                ignore=shutil.ignore_patterns("__pycache__"))
# 主路由的上游在上面的 finally 里已经 shutdown 了（socket 还占着端口，只是没人
# accept，连过去会 hang），所以这里换个独立端口重起上游，供 proc2 用。
UP2_PORT = UP_PORT + 1
up2 = ThreadingHTTPServer(("127.0.0.1", UP2_PORT), Up)
threading.Thread(target=up2.serve_forever, daemon=True).start()
cfg2 = dict(cfg)
cfg2["providers"] = {"fake": {"base": "http://127.0.0.1:%d/v1" % UP2_PORT, "key": "k"}}
cfg2.update({"listen_port": RT2_PORT, "chain_timeout": 12, "inline_retry_wait": 8,
             "silent_timeout": 10, "plain_first_timeout": 10,
             "chains": {"g4": ["fake/dead", "fake/good"]}, "default_chain": "g4"})
with open(os.path.join(tmp2, "config.json"), "w", encoding="utf-8") as f:
    json.dump(cfg2, f, ensure_ascii=False, indent=2)
OUT2 = open(os.path.join(tmp2, "out.log"), "ab")
ERR2 = open(os.path.join(tmp2, "err.log"), "ab")
proc2 = None
try:
    if not free_port(RT2_PORT):
        check("闸门用的端口可用", False, RT2_PORT)
    else:
        proc2 = subprocess.Popen([sys.executable, "-X", "utf8", "chain_router.py", "--no-browser"],
                                 cwd=tmp2, stdout=OUT2, stderr=ERR2,
                                 creationflags=0x00000008 | 0x00000200)
        check("闸门路由起来了", wait_port(RT2_PORT))
        Up.hits.pop("dead", None)
        Up.hits.pop("good", None)
        req4 = urllib.request.Request(
            "http://127.0.0.1:%d/v1/chat/completions" % RT2_PORT,
            data=json.dumps({"model": "g4",
                             "messages": [{"role": "user", "content": "你好"}]}).encode(),
            headers={"Content-Type": "application/json", "Authorization": "Bearer " + KEY})
        t4 = time.time()
        try:
            r4 = urllib.request.urlopen(req4, timeout=30)
            code4, raw4 = r4.getcode(), r4.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            code4, raw4 = e.code, e.read().decode("utf-8", "replace")
        secs4 = time.time() - t4
        check("整组成功（下方被保住了）", code4 == 200 and "好了" in raw4,
              (code4, raw4[:400]))
        check("上方 dead 只被打 1 次（闸门拦下了重试）", Up.hits.get("dead") == 1,
              Up.hits.get("dead"))
        check("下方 good 拿到了请求（没被时间饿死）", Up.hits.get("good") == 1,
              Up.hits.get("good"))
        check("总耗时短于一次重试间隔 8 秒（确实没等重试）", secs4 < 7.0, round(secs4, 2))
finally:
    if proc2 is not None:
        try:
            proc2.terminate()
            proc2.wait(timeout=10)
        except Exception:
            pass
    up2.shutdown()
    OUT2.close()
    ERR2.close()
    try:
        shutil.rmtree(tmp2)
    except Exception:
        pass

print("\n失败 %d 项" % len(fails))
sys.exit(1 if fails else 0)
