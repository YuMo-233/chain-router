# -*- coding: utf-8 -*-
"""端到端冒烟：「取消冷却」按钮这条路从页面到后端真跑一遍。

流程：
  1. 复制一份仓库到临时目录，起一个真网关（--no-browser）+ 一个假上游；
  2. 预置 runtime_state.json 让成员处于冷却中；
  3. 直接打 POST /_clear_cooldown：应 200、{ok:true, was_cooling:true}；
  4. 校验成员真的解冻了（冷却没了、能拿到它）、日志里有「手动取消冷却」；
  5. 空参分别应 400「缺少 group」/ 400「缺少 member」。

跑法：python -I tests/测试_取消冷却端到端.py
"""
import io
import json
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
UP_PORT = 18871
RT_PORT = 18870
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


class Up(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        self.rfile.read(n)
        msg = json.dumps({"id": "m", "object": "chat.completion",
                          "choices": [{"index": 0,
                                       "message": {"role": "assistant", "content": "ok"},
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


def post_clear(payload):
    """打 /_clear_cooldown，返回 (status, obj)。"""
    req = urllib.request.Request(
        "http://127.0.0.1:%d/_clear_cooldown" % RT_PORT,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json",
                 "Origin": "http://127.0.0.1:%d" % RT_PORT,
                 "Referer": "http://127.0.0.1:%d/" % RT_PORT})
    try:
        r = urllib.request.urlopen(req, timeout=15)
        return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode("utf-8"))
        except Exception:
            return e.code, {}


tmp = os.path.join(ROOT, ".tmp-clear-e2e")
shutil.rmtree(tmp, ignore_errors=True)
os.makedirs(tmp)
shutil.copy(os.path.join(ROOT, "chain_router.py"), os.path.join(tmp, "chain_router.py"))
shutil.copytree(os.path.join(ROOT, "router"), os.path.join(tmp, "router"),
                ignore=shutil.ignore_patterns("__pycache__"))
os.makedirs(os.path.join(tmp, "runtime"), exist_ok=True)

cfg = {
    "listen_port": RT_PORT, "listen_key": KEY, "max_concurrency": 8,
    "fail_threshold": 2, "silent_timeout": 20, "plain_first_timeout": 20,
    "request_timeout": 40, "chain_timeout": 60, "session_affinity": False,
    "providers": {
        "pu": {"base": "http://127.0.0.1:%d/v1" % UP_PORT, "key": "k"},
    },
    "chains": {"t": ["pu/m1", "pu/m2"]},
    "default_chain": "t",
}
with open(os.path.join(tmp, "config.json"), "w", encoding="utf-8") as f:
    json.dump(cfg, f, ensure_ascii=False, indent=2)

# 预置冷却：写 runtime_state.json，网关启动时会读回来
now = time.time()
with open(os.path.join(tmp, "runtime", "runtime_state.json"), "w", encoding="utf-8") as f:
    json.dump({"version": 1,
               "health": {
                   "pu/m1": {"until": now + 600, "cooling": True, "fails": 4,
                             "kind": "transient", "demote": now + 60},
                   # m2 也处于冷却——专门测「用显示名调」这条入口
                   "pu/m2": {"until": now + 600, "cooling": True, "fails": 2,
                             "kind": "transient"}},
               "pins": {}, "affinity": {}}, f, ensure_ascii=False)

if not all(free_port(p) for p in (UP_PORT, RT_PORT)):
    print("端口被占，先停掉占用者")
    sys.exit(2)

up = ThreadingHTTPServer(("127.0.0.1", UP_PORT), Up)
import threading
threading.Thread(target=up.serve_forever, daemon=True).start()

OUT = open(os.path.join(tmp, "out.log"), "ab")
ERR = open(os.path.join(tmp, "err.log"), "ab")
proc = subprocess.Popen([sys.executable, "-X", "utf8", "chain_router.py", "--no-browser"],
                        cwd=tmp, stdout=OUT, stderr=ERR,
                        creationflags=0x00000008 | 0x00000200)


def wait_port(port, secs=25):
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


def get_state():
    req = urllib.request.Request("http://127.0.0.1:%d/_state" % RT_PORT,
                                 headers={"Origin": "http://127.0.0.1:%d" % RT_PORT})
    return json.loads(urllib.request.urlopen(req, timeout=15).read().decode("utf-8"))


try:
    check("网关起来了", wait_port(RT_PORT))
    if fails:
        raise SystemExit(1)

    def find_member(st, who):
        """按 display 找成员——state 的 id 是内部 pid 串，display 才是配置里的名字。"""
        for gg in st.get("groups", []):
            for mm in gg.get("members", []):
                if mm.get("display") == who:
                    return mm
        return None


    # 页面真发得出这个请求：模板里得有按钮和它的处理函数
    html = urllib.request.urlopen("http://127.0.0.1:%d/" % RT_PORT,
                                  timeout=15).read().decode("utf-8", "replace")
    check("页面模板里有取消冷却按钮", 'data-act="clear-cooldown"' in html)
    check("按钮带组名与成员两个参数", "data-group=" in html and "data-member=" in html)
    check("按钮样式在", ".cool-clear" in html)
    check("页面会打 /_clear_cooldown", '"/_clear_cooldown"' in html)

    st = get_state()
    mem = find_member(st, "pu/m1")
    check("页面能拿到这个成员", mem is not None)
    if mem is None:
        raise SystemExit(1)
    check("它在冷却中", (mem.get("left") or 0) > 0, mem.get("left"))

    # 前端按钮发的就是 m.id（内部 pid 串），先按真前端这么打一发
    pid = mem.get("id")
    check("成员有内部 pid 串", bool(pid) and pid.endswith("/m1"), pid)
    code, obj = post_clear({"group": "t", "member": pid})
    check("取消冷却返回 200", code == 200, code)
    check("回包 ok=true", obj.get("ok") is True, obj)
    check("回包 was_cooling=true", obj.get("was_cooling") is True, obj)

    time.sleep(0.5)
    st2 = get_state()
    mem2 = find_member(st2, "pu/m1")
    check("冷却真的解了", mem2 is not None and (mem2.get("left") or 0) == 0, mem2)

    # 用显示名（配置里的名字）也能解冻：手写脚本/旧请求走这条
    st3 = get_state()
    code, obj = post_clear({"group": "t", "member": "pu/m1"})
    check("换成显示名照样 200", code == 200, code)
    check("本来没冷却时如实报 false", obj.get("was_cooling") is False, obj)

    # m2 还在冷却里，用它的显示名调一次——确认显示名这条入口真能解到自己那个成员
    code, obj = post_clear({"group": "t", "member": "pu/m2"})
    check("显示名那单确实解掉的是 m2", code == 200 and obj.get("was_cooling") is True, obj)
    time.sleep(0.3)
    st4 = get_state()
    mem4 = find_member(st4, "pu/m2")
    check("m2 被用显示名解掉了", mem4 is not None and (mem4.get("left") or 0) == 0, mem4)
    mem_m1 = find_member(st4, "pu/m1")
    check("m1 没被误伤", mem_m1 is not None and (mem_m1.get("left") or 0) == 0, mem_m1)

    # 空参
    code, obj = post_clear({"member": "pu/m1"})
    check("缺 group → 400", code == 400, code)
    check("缺 group 的原因说得清", "group" in (obj.get("errors") or [""])[0], obj)

    code, obj = post_clear({"group": "t"})
    check("缺 member → 400", code == 400, code)
    check("缺 member 的原因说得清", "member" in (obj.get("errors") or [""])[0], obj)

    code, obj = post_clear({"group": "没有这个组", "member": "pu/m1"})
    check("组不存在 → 404", code == 404, code)

    log = open(os.path.join(tmp, "out.log"), "rb").read().decode("utf-8", "replace")
    check("日志里有「手动取消冷却」", "手动取消冷却" in log)
finally:
    try:
        proc.kill()
        proc.wait(timeout=10)
    except Exception:
        pass
    try:
        up.shutdown()
    except Exception:
        pass
    OUT.close()
    ERR.close()
    shutil.rmtree(tmp, ignore_errors=True)

print("\n%d 项失败" % len(fails))
for f in fails:
    print("  FAIL", f)
sys.exit(1 if fails else 0)
