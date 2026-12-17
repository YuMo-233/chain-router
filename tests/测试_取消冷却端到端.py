# -*- coding: utf-8 -*-
"""端到端冒烟：「取消冷却」这条路从页面到后端真跑一遍。

  1. 复制一份仓库到临时目录，起一个真网关（--no-browser）+ 一个假上游；
  2. 预置 runtime_state.json 让成员处于冷却中；
  3. 打 POST /_clear_cooldown：应 200、{ok:true, was_cooling:true}；
  4. 校验成员真解冻了、日志里有「手动取消冷却」；
  5. 失败回包一律是 {ok:false, errors:[...]}，不是 fail() 的 {error:{...}}。

跑法：python -I -X utf8 tests/测试_取消冷却端到端.py
"""
import io
import json
import os
import shutil
import socket
import subprocess
import sys
import threading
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


def post_clear(payload, raw=None):
    data = raw if raw is not None else json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        "http://127.0.0.1:%d/_clear_cooldown" % RT_PORT,
        data=data,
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


def fail_shape(obj):
    """失败回包必须是 {ok:false, errors:[非空字符串]}，且不能是 {error:{...}}。"""
    if not isinstance(obj, dict):
        return False, "不是对象：%r" % (obj,)
    if obj.get("ok") is not False:
        return False, "ok 不是 False：%r" % (obj,)
    errs = obj.get("errors")
    if not isinstance(errs, list) or not errs:
        return False, "errors 不是非空数组：%r" % (obj,)
    if not (isinstance(errs[0], str) and errs[0].strip()):
        return False, "errors[0] 不是非空字符串：%r" % (obj,)
    if "error" in obj:
        return False, "混进了 fail() 的 error 键：%r" % (obj,)
    return True, ""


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
        "pu": {"pid": "p_0000abcd", "base": "http://127.0.0.1:%d/v1" % UP_PORT,
               "key": "k",
               "models": {"m1": {"id": "m1"}, "m2": {"id": "m2"}}},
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
                   "p_0000abcd/m1": {"until": now + 600, "cooling": True, "fails": 4,
                             "kind": "transient", "demote": now + 60},
                   # m2 也处于冷却——专门测「用显示名调」这条入口
                   "p_0000abcd/m2": {"until": now + 600, "cooling": True, "fails": 2,
                             "kind": "transient"}},
               "pins": {}, "affinity": {}}, f, ensure_ascii=False)

if not all(free_port(p) for p in (UP_PORT, RT_PORT)):
    print("端口被占（%d/%d），先停掉占用者再跑" % (UP_PORT, RT_PORT))
    sys.exit(2)

up = ThreadingHTTPServer(("127.0.0.1", UP_PORT), Up)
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
        for gg in st.get("groups", []):
            for mm in gg.get("members", []):
                if mm.get("display") == who:
                    return mm
        return None

    html = urllib.request.urlopen("http://127.0.0.1:%d/" % RT_PORT,
                                  timeout=15).read().decode("utf-8", "replace")
    check("页面模板里有取消冷却按钮", 'data-act="clear-cooldown"' in html)
    check("按钮带组名与成员两个参数",
          "data-group=" in html and "data-member=" in html)
    check("按钮样式在", ".cool-clear" in html)
    check("页面会打 /_clear_cooldown", '"/_clear_cooldown"' in html)

    st = get_state()
    mem = find_member(st, "pu/m1")
    check("页面能拿到这个成员", mem is not None)
    if mem is None:
        raise SystemExit(1)
    check("它在冷却中", (mem.get("left") or 0) > 0, mem.get("left"))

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

    code, obj = post_clear({"group": "t", "member": pid})
    check("本来没冷却时如实报 false", code == 200 and obj.get("was_cooling") is False, obj)

    # m2 的 pid
    st4 = get_state()
    mem_p2 = find_member(st4, "pu/m2")
    assert mem_p2 is not None and mem_p2.get("id")
    pid2 = mem_p2.get("id")
    code, obj = post_clear({"group": "t", "member": pid2})
    check("m2 那单确实解掉的是 m2",
          code == 200 and obj.get("was_cooling") is True, obj)
    time.sleep(0.3)
    st5 = get_state()
    mem4 = find_member(st5, "pu/m2")
    check("m2 被解掉了", mem4 is not None and (mem4.get("left") or 0) == 0, mem4)
    mem_m1 = find_member(st5, "pu/m1")
    check("m1 没被误伤", mem_m1 is not None and (mem_m1.get("left") or 0) == 0, mem_m1)

    # ---- 失败形状：一律 {ok:false, errors:[...]} ----
    print("---- 失败回包形状 ----")
    code, obj = post_clear({"member": pid})
    check("缺 group → 4xx", code in (400, 404), code)
    ok, why = fail_shape(obj)
    check("缺 group 回 {ok:false, errors:[...]}", ok, why or obj)
    check("缺 group 的原因说得清", bool((obj.get("errors") or [""])[0].strip()), obj)

    code, obj = post_clear({"group": "t"})
    check("缺 member → 400", code == 400, code)
    ok, why = fail_shape(obj)
    check("缺 member 回 {ok:false, errors:[...]}", ok, why or obj)

    code, obj = post_clear({"group": "没有这个组", "member": pid})
    check("组不存在 → 404", code == 404, code)
    ok, why = fail_shape(obj)
    check("组不存在回 {ok:false, errors:[...]}", ok, why or obj)

    code, obj = post_clear(None, raw=b"{not json")
    check("坏 JSON → 400", code == 400, code)
    ok, why = fail_shape(obj)
    check("坏 JSON 回 {ok:false, errors:[...]}", ok, why or obj)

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