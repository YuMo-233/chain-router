# -*- coding: utf-8 -*-
"""「暴露给下游」开关（每组一个，默认开）。

  1. 默认暴露：没写过 expose 的组，/v1/models 里照常列
  2. 关掉后 /v1/models 不列它
  3. 关掉后仍可按名字调用（模型名照样认）
  4. 子组的暴露是它自己的属性：父组关掉不影响子组自己列不列
  5. 开关存在 system_inject_by_chain（和组嘱咐同一处），保存/下发都不丢

  跑法：python -I -X utf8 tests/测试_暴露开关.py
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

from router import state                                     # noqa: E402
from router.core import group_exposed                       # noqa: E402
from router.config import config_from_ui, normalize         # noqa: E402

fails = []


def check(label, cond, extra=""):
    print(("ok " if cond else "FAIL ") + label + ((" " + str(extra)) if extra else ""), flush=True)
    if not cond:
        fails.append(label)


# ============================================================
# 一、读取口径（确定性）
# ============================================================
def inj(d):
    return dict(chains={"g": ["pa/1"]}, system_inject_by_chain=d)


check("没写 expose 的组 → 默认暴露", group_exposed(inj({"g": {"on": True, "text": "x"}}), "g") is True)
check("整份配置里没有这个组 → 默认暴露（不因为缺记录就藏起来）",
      group_exposed(inj({}), "g") is True)
check("expose: true → 暴露", group_exposed(inj({"g": {"expose": True}}), "g") is True)
check("expose: false → 不暴露", group_exposed(inj({"g": {"expose": False}}), "g") is False)
check("expose 写了假值（空串/0）→ 按不暴露算，只认 true",
      group_exposed(inj({"g": {"expose": ""}}), "g") is False
      and group_exposed(inj({"g": {"expose": 0}}), "g") is False)
check("组记录不是对象（旧数据写坏了）→ 默认暴露，不崩",
      group_exposed(inj({"g": "乱写"}), "g") is True)
check("没有 chains 的配置也不崩", group_exposed({}, "g") is True)

# ============================================================
# 二、保存 / 下发都不丢开关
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


c1, e1, _ = config_from_ui(ui({"g": {"on": True, "text": "T", "expose": False}}), {})
check("保存：关掉的开关跟着写进配置",
      c1 is not None and not e1
      and c1["system_inject_by_chain"]["g"].get("expose") is False,
      e1 or (c1 or {}).get("system_inject_by_chain"))

c2, e2, _ = config_from_ui(ui({"g": {"on": True, "text": "T"}}), {})
check("保存：没给 expose 时不写这个键（读取按默认暴露对待）",
      c2 is not None and not e2
      and "expose" not in c2["system_inject_by_chain"]["g"]
      and group_exposed(c2, "g") is True,
      e2 or (c2 or {}).get("system_inject_by_chain"))

n1, bad1 = normalize(dict(MINI, system_inject_by_chain={"g": {"on": True, "text": "T", "expose": False}}))
check("加载：expose 存成 false 原样保留",
      n1["system_inject_by_chain"]["g"].get("expose") is False,
      n1.get("system_inject_by_chain"))

n2, bad2 = normalize(dict(MINI, system_inject_by_chain={"g": {"on": True, "text": "T"}}))
check("加载：没写 expose 的旧配置按默认暴露对待",
      group_exposed(n2, "g") is True,
      n2.get("system_inject_by_chain"))

state.CONFIG.clear()
state.CONFIG.update(n1)
from router import config as _cfgmod                            # noqa: E402
_cfgmod.CONFIG = state.CONFIG
pub = _cfgmod.public_config()
check("下发：public_config 把 expose 带给页面",
      (pub.get("system_inject_by_chain") or {}).get("g", {}).get("expose") is False,
      pub.get("system_inject_by_chain"))

# ============================================================
# 三、真进程：/v1/models 列不列 / 关了还能不能按名调用
# ============================================================
PA_PORT = 19111
RT_PORT = 19112
KEY = "t0k"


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
        try:
            urllib.request.urlopen("http://127.0.0.1:%d/_state" % port, timeout=2).read()
            return True
        except Exception:
            time.sleep(0.15)
    return False


def make_up(port, name):
    class Up(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *a):
            pass

        def do_POST(self):
            n = int(self.headers.get("Content-Length") or 0)
            self.rfile.read(n)
            body = json.dumps({"id": name, "object": "chat.completion",
                               "choices": [{"index": 0,
                                             "message": {"role": "assistant", "content": name},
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
    return Up


if not all(free_port(p) for p in (PA_PORT, RT_PORT)):
    print("端口被占，先停掉占用者")
    sys.exit(2)

up = ThreadingHTTPServer(("127.0.0.1", PA_PORT), make_up(PA_PORT, "pa/a"))
threading.Thread(target=up.serve_forever, daemon=True).start()

tmp = os.path.join(tempfile.gettempdir(), "crt_expose")
shutil.rmtree(tmp, ignore_errors=True)
os.makedirs(tmp)
shutil.copy(os.path.join(ROOT, "chain_router.py"), os.path.join(tmp, "chain_router.py"))
shutil.copytree(os.path.join(ROOT, "router"), os.path.join(tmp, "router"),
                ignore=shutil.ignore_patterns("__pycache__"))

cfg = {
    "listen_port": RT_PORT, "listen_key": KEY, "max_concurrency": 4,
    "silent_timeout": 20, "plain_first_timeout": 20,
    "request_timeout": 40, "chain_timeout": 0, "session_affinity": False,
    "system_inject_by_chain": {
        "shown": {"on": True, "text": "", "expose": True},
        "hidden": {"on": True, "text": "", "expose": False},
        # 子组：自己的暴露独立；父组 hiddenparent 关掉了自己
        "sub": {"on": True, "text": "", "expose": True},
        "hiddenparent": {"on": True, "text": "", "expose": False},
        # 这条完全没写 expose：默认应该暴露
        "defaultish": {"on": True, "text": ""},
    },
    "providers": {"pa": {"base": "http://127.0.0.1:%d/v1" % PA_PORT, "key": "k"}},
    "chains": {
        "shown": ["pa/a"],
        "hidden": ["pa/a"],
        "sub": ["pa/a"],
        "hiddenparent": ["@sub"],
        "defaultish": ["pa/a"],
    },
    "default_chain": "shown",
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
                                 headers={"Origin": "http://127.0.0.1:%d" % RT_PORT,
                                          "Authorization": "Bearer " + KEY})
    return json.loads(urllib.request.urlopen(req, timeout=15).read().decode())


def ask(chain, text, out):
    req = urllib.request.Request(
        "http://127.0.0.1:%d/v1/chat/completions" % RT_PORT,
        data=json.dumps({"model": chain, "stream": False,
                         "messages": [{"role": "user", "content": text}]}).encode(),
        headers={"Content-Type": "application/json",
                 "Authorization": "Bearer " + KEY})
    try:
        r = urllib.request.urlopen(req, timeout=60)
        out[text] = r.read().decode("utf-8", "replace")
    except Exception as e:
        out[text] = "ERR:" + str(e)


try:
    check("路由起来了", wait_port(RT_PORT))
    models = [m.get("id") for m in (get("/v1/models").get("data") or [])]
    check("默认暴露的组在 /v1/models 里", "shown" in models, models)
    check("没写 expose 的组也默认在 /v1/models 里", "defaultish" in models, models)
    check("关掉的组不在 /v1/models 里", "hidden" not in models, models)
    check("子组自己没关，就照常列出来", "sub" in models, models)
    check("父组关掉是自己的事：子组照常列", "hiddenparent" not in models and "sub" in models, models)

    o1 = {}
    ask("hidden", "h1", o1)
    check("关掉暴露后仍能按名字调用（不报模型不存在）",
          o1.get("h1", "").startswith("{"), o1.get("h1", "")[:90])
    o2 = {}
    ask("sub", "s1", o2)
    check("子组仍能直接按名字调用", o2.get("s1", "").startswith("{"), o2.get("s1", "")[:90])
    o3 = {}
    ask("hiddenparent", "hp1", o3)
    check("关掉的父组仍能按名字调用（还能穿过子组）",
          o3.get("hp1", "").startswith("{"), o3.get("hp1", "")[:90])

    # 从页面走一圈：改开关 → 保存 → /v1/models 跟着变（不是只有启动读盘才生效）
    pcfg = get("/_config")
    raw = dict(pcfg.get("config") or {})
    raw["_version"] = pcfg.get("version") or ""
    raw["system_inject_by_chain"] = dict(
        (raw.get("system_inject_by_chain") or {}),
        hidden={"on": True, "text": "", "expose": True},
        shown={"on": True, "text": "", "expose": False},
    )
    req = urllib.request.Request(
        "http://127.0.0.1:%d/_config" % RT_PORT,
        data=json.dumps(raw).encode(),
        headers={"Content-Type": "application/json",
                 "Origin": "http://127.0.0.1:%d" % RT_PORT,
                 "Authorization": "Bearer " + KEY})
    try:
        resp = urllib.request.urlopen(req, timeout=20).read().decode("utf-8", "replace")
        print("save resp:", resp[:300])
    except Exception as e:
        print("save err:", e, getattr(e, "read", lambda: b"")()[:300])
    models2 = [m.get("id") for m in (get("/v1/models").get("data") or [])]
    check("页面上打开开关 → 重载后立刻列出来", "hidden" in models2, models2)
    check("页面上关掉开关 → 重载后立刻不再列", "shown" not in models2, models2)
finally:
    try:
        proc.terminate()
        proc.wait(timeout=5)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass
    try:
        up.shutdown()
    except Exception:
        pass
    shutil.rmtree(tmp, ignore_errors=True)

print("---- 结果 ----")
print("FAILED: %d" % len(fails) if fails else "ALL PASS")
sys.exit(1 if fails else 0)
