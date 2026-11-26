"""冒烟：慢模型的耐心值 + 整组不设上限 + 时间不够不派上场。

要证明的三件事：
  1. 同一个慢模型，给了耐心值就通，没给就被判死（这就是"测试能通、真用就挂"的根因）
  2. 整组不设上限（chain_timeout=0）时靠保险丝兜底，熔断不算任何成员的错
  3. 剩余时间不够它开口，就不派它上场——绝不自找超时再记到它头上

跑法：python -I 测试_慢成员耐心.py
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


from router.core import member_timeout  # noqa: E402

print("---- 耐心值怎么解析 ----")
g = {"silent_timeout": 45, "plain_first_timeout": 90, "request_timeout": 180}
check("没配 → 跟随全局",
      member_timeout("a/b", g) == {"silent": 45.0, "plain_first": 90.0, "request": 180.0},
      member_timeout("a/b", g))
check("只写一个数 → 当首字耐心（流式和非流式都按它）",
      member_timeout("a/b", dict(g, timeout_by_member={"a/b": 120}))
      == {"silent": 120.0, "plain_first": 120.0, "request": 180.0})
check("写成字典 → 细到分阶段",
      member_timeout("a/b", dict(g, timeout_by_member={"a/b": {"silent": 90, "request": 300}}))
      == {"silent": 90.0, "plain_first": 90.0, "request": 300.0})
check("超上限会被夹住（900 秒）",
      member_timeout("a/b", dict(g, timeout_by_member={"a/b": 99999}))["silent"] == 900.0)
check("0 / 负数当没配",
      member_timeout("a/b", dict(g, timeout_by_member={"a/b": {"silent": 0}}))["silent"] == 45.0)

print("---- 保险丝默认值要真落地（整组不限时也不能没有兜底） ----")
from router.config import normalize  # noqa: E402
_n, _ = normalize({"chains": {}, "providers": {}, "chain_timeout": 0})
check("整组不限时且没写 chain_fuse → 补上 1800", _n.get("chain_fuse") == 1800, _n.get("chain_fuse"))
_n, _ = normalize({"chains": {}, "providers": {}, "chain_fuse": 900})
check("显式写的 900 不被覆盖", _n.get("chain_fuse") == 900, _n.get("chain_fuse"))
_n, _ = normalize({"chains": {}, "providers": {}, "chain_fuse": 999999})
check("越界按上限 86400 夹住", _n.get("chain_fuse") == 86400, _n.get("chain_fuse"))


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
        if model == "slow":
            time.sleep(5)          # 能用但慢：5 秒才开口
        elif model == "slow2":
            time.sleep(5)          # 同一个慢法，但没配耐心值
        elif model == "slow3":
            time.sleep(2.5)        # 半慢，用来触发保险丝/预算
            return self._send(503, {"error": {"message": "temporarily unavailable"}})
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


tmp = os.path.join(tempfile.gettempdir(), "crt_slow")
shutil.rmtree(tmp, ignore_errors=True)
os.makedirs(tmp)
shutil.copy(os.path.join(ROOT, "chain_router.py"), os.path.join(tmp, "chain_router.py"))
shutil.copytree(os.path.join(ROOT, "router"), os.path.join(tmp, "router"),
                ignore=shutil.ignore_patterns("__pycache__"))

cfg = {
    "listen_port": RT_PORT, "listen_key": KEY, "max_concurrency": 8,
    "fail_threshold": 1,
    "silent_timeout": 4, "plain_first_timeout": 4, "request_timeout": 10,
    # 整组不设硬上限，只留一根很短的保险丝（2 秒）方便验证熔断
    "chain_timeout": 0, "chain_fuse": 2,
    # 这套只验耐心/预算，回头重扫归 测试_抖动降权.py 管
    "retry_rounds": 0, "demote_seconds": 60,
    "session_affinity": False,
    "timeout_by_member": {"fake/slow": {"silent": 8, "plain_first": 8}},
    "providers": {"fake": {"base": "http://127.0.0.1:%d/v1" % UP_PORT, "key": "k"}},
    "chains": {"slowg": ["fake/slow"],
               "nopat": ["fake/slow2"],
               "fuseg": ["fake/slow3", "fake/fast"]},
    "default_chain": "slowg",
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


def start_router():
    return subprocess.Popen([sys.executable, "-X", "utf8", "chain_router.py", "--no-browser"], cwd=tmp,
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


def ask(model, stream=False):
    body = {"model": model, "stream": stream,
            "messages": [{"role": "user", "content": "你好"}]}
    req = urllib.request.Request(
        "http://127.0.0.1:%d/v1/chat/completions" % RT_PORT,
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json", "Authorization": "Bearer " + KEY})
    t0 = time.time()
    try:
        r = urllib.request.urlopen(req, timeout=60)
        return r.getcode(), r.read().decode("utf-8", "replace"), time.time() - t0
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace"), time.time() - t0


def state():
    return json.loads(urllib.request.urlopen(
        "http://127.0.0.1:%d/_state" % RT_PORT, timeout=10).read().decode())


def member_row(m):
    for g in state().get("groups") or []:
        for r in g.get("members") or []:
            if r.get("id") == m:
                return r
    return {}


proc = start_router()
try:
    check("路由起来了", wait_port(RT_PORT))

    print("---- 同一个慢模型：给了耐心就通 ----")
    code, raw, secs = ask("slowg")
    check("给了耐心值 → 成功（等了 5 秒也没被掐）", code == 200 and "好了" in raw,
          (code, round(secs, 1), raw[:60]))
    check("确实等够了 5 秒", secs >= 4.5, round(secs, 1))

    print("---- 同一个慢法：没给耐心就被判死 ----")
    code2, raw2, secs2 = ask("nopat")
    check("没给耐心值 → 按全局 4 秒掐断、请求失败", code2 == 503,
          (code2, round(secs2, 1), raw2[:80]))
    check("结论是「暂时不可用」，不是余额不足", "余额" not in raw2 and "insufficient" not in raw2,
          raw2[:60])
    r2 = member_row("fake/slow2")
    check("按抖动处理：不记故障（fails=0）", (r2.get("fails") or 0) == 0, r2.get("fails"))

    print("---- 保险丝：到点就收手，不记任何成员失败 ----")
    code3, raw3, secs3 = ask("fuseg")
    check("请求失败（保险丝熔断）", code3 >= 500, code3)
    check("整份说明里写明是保险丝到点", "保险丝" in raw3, raw3[:90])
    check("后面那个成员压根没被敲", "fast" not in Up.hits, Up.hits)
    r3 = member_row("fake/fast")
    check("没被敲的成员不该背失败", (r3.get("fails") or 0) == 0 and not r3.get("left"),
          (r3.get("fails"), r3.get("left")))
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
