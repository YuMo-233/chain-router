"""端到端：并发上限真的能在回退循环里挡住撞车。

场景：两路真实请求几乎同时打同一个「一次只能跑一个」的成员。
期望：
- 两路最终都成功（一个走后一个用另一个成员）
- 被抢的那个成员没被记失败、没进冷却（撞车不是它的错）
- 走「跳过」的那一路，调用记录里能看到「并发已满」的明细

跑法：python -I 测试_并发上限端到端.py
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
PA_PORT = 18895     # 成员 A 的上游（慢：1.2 秒）
PB_PORT = 18894     # 成员 B 的上游（快）
RT_PORT = 18893
KEY = "t0k"

fails = []


def check(label, cond, extra=""):
    print(("ok   " if cond else "FAIL ") + label + (("  " + str(extra)) if extra else ""),
          flush=True)
    if not cond:
        fails.append(label)


def free_port(p):
    s = socket.socket()
    try:
        s.bind(("127.0.0.1", p))
        return True
    except OSError:
        return False
    finally:
        s.close()


def make_up(delay, name):
    hits = []

    class Up(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *a):
            pass

        def do_POST(self):
            n = int(self.headers.get("Content-Length") or 0)
            self.rfile.read(n)
            hits.append(time.time())
            if delay:
                time.sleep(delay)
            msg = json.dumps({"id": name, "object": "chat.completion",
                              "choices": [{"index": 0,
                                           "message": {"role": "assistant", "content": name},
                                           "finish_reason": "stop"}],
                              "usage": {"completion_tokens": 2}}).encode()
            try:
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(msg)))
                self.end_headers()
                self.wfile.write(msg)
            except Exception:
                pass

    return Up, hits


UpA, hitsA = make_up(1.2, "A")
UpB, hitsB = make_up(0, "B")

tmp = os.path.join(tempfile.gettempdir(), "crt_concur_e2e")
shutil.rmtree(tmp, ignore_errors=True)
os.makedirs(tmp)
shutil.copy(os.path.join(ROOT, "chain_router.py"), os.path.join(tmp, "chain_router.py"))
shutil.copytree(os.path.join(ROOT, "router"), os.path.join(tmp, "router"),
                ignore=shutil.ignore_patterns("__pycache__"))

cfg = {
    "listen_port": RT_PORT, "listen_key": KEY, "max_concurrency": 8,
    "fail_threshold": 99,           # 只让并发挡，不让失败次数挡
    "silent_timeout": 20, "plain_first_timeout": 20,
    "request_timeout": 40, "chain_timeout": 60, "session_affinity": False,
    "providers": {
        "pa": {"base": "http://127.0.0.1:%d/v1" % PA_PORT, "key": "k"},
        "pb": {"base": "http://127.0.0.1:%d/v1" % PB_PORT, "key": "k"},
    },
    "chains": {"t": ["pa/m1", "pb/m2"]},
    "concurrency_by_member": {"pa/m1": 1},   # 成员 A 一次只许一个
    "default_chain": "t",
}
with open(os.path.join(tmp, "config.json"), "w", encoding="utf-8") as f:
    json.dump(cfg, f, ensure_ascii=False, indent=2)

if not all(free_port(p) for p in (PA_PORT, PB_PORT, RT_PORT)):
    print("端口被占，先停掉占用者")
    sys.exit(2)

upA = ThreadingHTTPServer(("127.0.0.1", PA_PORT), UpA)
upB = ThreadingHTTPServer(("127.0.0.1", PB_PORT), UpB)
threading.Thread(target=upA.serve_forever, daemon=True).start()
threading.Thread(target=upB.serve_forever, daemon=True).start()

OUT = open(os.path.join(tmp, "out.log"), "ab")
ERR = open(os.path.join(tmp, "err.log"), "ab")


def start_router():
    return subprocess.Popen([sys.executable, "-X", "utf8", "chain_router.py", "--no-browser"],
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


def ask(tag, out):
    req = urllib.request.Request(
        "http://127.0.0.1:%d/v1/chat/completions" % RT_PORT,
        data=json.dumps({"model": "t", "stream": False,
                         "messages": [{"role": "user", "content": tag}]}).encode(),
        headers={"Content-Type": "application/json", "Authorization": "Bearer " + KEY})
    try:
        r = urllib.request.urlopen(req, timeout=60)
        out[tag] = r.read().decode("utf-8", "replace")
    except Exception as e:
        out[tag] = "ERR:" + str(e)


def get(path):
    req = urllib.request.Request("http://127.0.0.1:%d%s" % (RT_PORT, path),
                                 headers={"Origin": "http://127.0.0.1:%d" % RT_PORT})
    return json.loads(urllib.request.urlopen(req, timeout=15).read().decode())


proc = start_router()
try:
    check("路由起来了", wait_port(RT_PORT))

    out = {}
    t1 = threading.Thread(target=ask, args=("r1", out))
    t2 = threading.Thread(target=ask, args=("r2", out))
    t1.start()
    time.sleep(0.15)      # 让 r1 先抢到 A
    t2.start()
    t1.join()
    t2.join()

    check("两路都成功了", out.get("r1", "").startswith("{") and out.get("r2", "").startswith("{"),
          {k: v[:40] for k, v in out.items()})
    check("成员 A 只被打了 1 次（第二个被并发挡住换人了）", len(hitsA) == 1, len(hitsA))
    check("成员 B 至少被打了 1 次", len(hitsB) >= 1, len(hitsB))

    st = get("/_state")
    logs = st.get("logs") or []
    # 找出 r2 那条：它的明细里应该有「并发已满」的跳过
    busy_skip = False
    for row in logs:
        for a in (row.get("attempts") or []):
            if a.get("skip") and "并发已满" in (a.get("why") or ""):
                busy_skip = True
    check("记录里能看到「并发已满」的跳过明细", busy_skip,
          [(r.get("attempts") or []) for r in logs][:2])

    # pid 解耦后成员行 id 是 pid 串，display 才是显示名
    hmap = {}
    for g in st.get("groups") or []:
        for m in g.get("members") or []:
            hmap[m["display"] or m["id"]] = m
    a = hmap.get("pa/m1") or {}
    check("撞车后成员 A 没进冷却", int(a.get("left") or 0) == 0, a)
    check("撞车后成员 A 没记失败", int(a.get("fails") or 0) == 0, a)
    check("成员 A 的并发读数标出 1 个上限", (a.get("concur") or {}).get("cap") == 1,
          a.get("concur"))
finally:
    try:
        proc.terminate()
        proc.wait(timeout=10)
    except Exception:
        pass
    upA.shutdown()
    upB.shutdown()
    OUT.close()
    ERR.close()

print("\n失败 %d 项" % len(fails))
sys.exit(1 if fails else 0)
