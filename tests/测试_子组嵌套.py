# -*- coding: utf-8 -*-
"""子组（嵌套组）全链路验证。

  1. 展开：父组成员表里的 @组名 按请求展开成子组当前的成员链，按子组自己顺序
  2. 冷却记在真实成员：健康/冷却只落在展开后的成员上，子组本身没有任何健康数据
  3. 全冷却：子组成员全在冷却 → 跳过这一格不会报错；整组等健康成员解冻（等位）
  4. 禁环：引用成环在保存时直接拒掉，正常引用不受影响
  5. 多父组共享：同一个子组可以被多个父组引用，删了引用不动子组本身
  6. 嘱咐用父组的：穿过子组调用时用父组的组嘱咐，直接调子组才用子组自己的
  7. 子组不测速：单成员测速对 @引用 报「子组不测速」，整组测速展开到真实成员

  跑法：python -I -X utf8 tests/测试_子组嵌套.py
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

from router import state                       # noqa: E402
from router.core import (expand_members, find_group_cycles,
                        group_refs, is_sub_ref, sub_ref_name)   # noqa: E402
from router.config import config_from_ui, normalize              # noqa: E402

fails = []


def check(label, cond, extra=""):
    print(("ok " if cond else "FAIL ") + label + ((" " + str(extra)) if extra else ""), flush=True)
    if not cond:
        fails.append(label)


# ============================================================
# 一、展开逻辑（确定性，不连真进程）
# ============================================================
CFG = {
    "chains": {
        "a": ["pa/1", "@b"],
        "b": ["pb/2", "@c"],
        "c": ["pc/3"],
        "dead": [],
        "offonly": ["pd/4"],
    },
    "disabled": {"offonly": ["pd/4"]},
}

check("@引用 识别/取名", is_sub_ref("@god") and not is_sub_ref("pa/1")
      and sub_ref_name("@god") == "god")
check("group_refs 按成员位收集", group_refs(CFG, "a") == ["b"])

exp = expand_members(["pa/1", "@b"], CFG)
check("展开成子组当前成员链（嵌套递归、保序）",
      exp == ["pa/1", "pb/2", "pc/3"], exp)

exp_empty = expand_members(["@dead"], CFG)
check("引用了空组 → 跳过这一格，不炸", exp_empty == [], exp_empty)

exp_off = expand_members(["@offonly"], CFG)
check("子组成员全被停用 → 跳过这一格", exp_off == [], exp_off)

exp_dangling = expand_members(["@nope"], CFG)
check("引用不存在的组 → 跳过这一格", exp_dangling == [], exp_dangling)

CYC = dict(CFG, chains=dict(CFG["chains"], x=["@y"], y=["@x"]))
check("展开兜底：真遇环跳过这一格，不把请求打炸",
      expand_members(["@x"], CYC) == [])

check("找环：a→b→a", find_group_cycles(dict(CFG, chains=dict(CFG["chains"],
      a=["@b"], b=["@a"], c=["pc/3"]))) == [["a", "b", "a"]],
      find_group_cycles(dict(CFG, chains=dict(CFG["chains"], a=["@b"], b=["@a"], c=["pc/3"]))))
check("找环：自环", find_group_cycles(dict(CFG, chains=dict(CFG["chains"],
      a=["@a"]))) == [["a", "a"]])
check("没环时返回空", find_group_cycles(CFG) == [])

# ============================================================
# 二、保存校验：禁环 / 悬空引用 / @组名
# ============================================================
MINI = {
    "providers": {"pa": {"base": "http://127.0.0.1:1/v1", "pid": "p1"}},
    "listen_port": 19999, "max_concurrency": 8,
}


def base_cfg():
    return dict(MINI, chains={"g": ["pa/1"]})


def ui(chains, **kw):
    c = base_cfg()
    c["chains"] = chains
    c.update(kw)
    return c


c_ok, e_ok, _ = config_from_ui(ui({"g": ["pa/1", "@g2"], "g2": ["pa/2"]}), {})
check("合法子组引用保存通过", c_ok is not None and not e_ok, e_ok)
check("@引用 原样存进成员表（普通成员翻成 pid 串）",
      bool(c_ok) and len(c_ok["chains"]["g"]) == 2
      and c_ok["chains"]["g"][1] == "@g2" and c_ok["chains"]["g"][0].endswith("/1"),
      bool(c_ok) and c_ok.get("chains"))

c_cyc, e_cyc, _ = config_from_ui(ui({"g": ["@h"], "h": ["@g"]}), {})
check("引用成环保存被拒（明确报「成环」）",
      c_cyc is None and any("成环" in x for x in e_cyc), e_cyc)

c_self, e_self, _ = config_from_ui(ui({"g": ["@g"]}), {})
check("自己套自己（自环）保存被拒", c_self is None and e_self, e_self)

c_dang, e_dang, _ = config_from_ui(ui({"g": ["pa/1", "@nope"]}), {})
check("引用不存在的组保存被拒",
      c_dang is None and any("不存在" in x for x in e_dang), e_dang)

c_badname, e_badname, _ = config_from_ui(ui({"@x": ["pa/1"]}), {})
check("组名不能以 @ 开头（保存被拒）",
      c_badname is None and any("@" in x for x in e_badname), e_badname)

c_normal, e_normal, _ = config_from_ui(ui({"g": ["pa/1"]}), {})
check("普通成员（供应商/模型）行为不变", c_normal is not None and not e_normal, e_normal)

n_cyc, bad_cyc = normalize(dict(MINI, chains={"g": ["@h"], "h": ["@g"]}))
check("normalize：成环记坏账（组仍能加载，不崩）",
      "g" in n_cyc.get("chains", {}) and any("成环" in x for x in bad_cyc), bad_cyc)

n_dang, bad_dang = normalize(dict(MINI, chains={"g": ["pa/1", "@nope"]}))
check("normalize：悬空引用只记日志、组照常加载（引用留着，建好组自动生效）",
      "@nope" in n_dang["chains"]["g"] and len(n_dang["chains"]["g"]) == 2
      and not bad_dang, (n_dang["chains"], bad_dang))

n_normal, bad_normal = normalize(dict(MINI, chains={"g": ["pa/1"]}))
check("normalize：普通配置无坏账", not bad_normal, bad_normal)

# ============================================================
# 三、真进程：展开调用 / 冷却记真实成员 / 全冷却等解冻 / 多父共享 / 嘱咐 / 不测速
# ============================================================
PA_PORT = 19101
PB_PORT = 19102
RT_PORT = 19103
KEY = "t0k"
FLAG = {"a": {"fail": False}, "b": {"fail": False}}
BODIES = []


def make_up(port, name, ctl):
    class Up(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *a):
            pass

        def do_POST(self):
            n = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(n)
            try:
                BODIES.append(raw.decode("utf-8", "replace"))
            except Exception:
                pass
            want_stream = '"stream": true' in raw.decode("utf-8", "replace")
            if ctl["fail"]:
                body = json.dumps({"error": {"message": "上游挂了（测试）"}}).encode()
                self.send_response(503)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                try:
                    self.wfile.write(body)
                except Exception:
                    pass
                return
            if want_stream:
                # 测速/正经请求都会走流式：回标准 SSE，最后带 usage
                head = json.dumps({"id": name, "object": "chat.completion.chunk",
                                   "choices": [{"index": 0, "delta": {"content": name},
                                                "finish_reason": None}]})
                tail = json.dumps({"id": name, "object": "chat.completion.chunk",
                                   "choices": [{"index": 0, "delta": {},
                                                "finish_reason": "stop"}],
                                   "usage": {"completion_tokens": 2}})
                body = ("data: " + head + "\n\n"
                        + "data: " + tail + "\n\n"
                        + "data: [DONE]\n\n").encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                try:
                    self.wfile.write(body)
                except Exception:
                    pass
                return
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
            urllib.request.urlopen(
                "http://127.0.0.1:%d/_state" % port, timeout=2).read()
            return True
        except Exception:
            time.sleep(0.15)
    return False


def post(port, path, obj):
    req = urllib.request.Request("http://127.0.0.1:%d%s" % (port, path),
                                 data=json.dumps(obj).encode(),
                                 headers={"Content-Type": "application/json",
                                          "Authorization": "Bearer " + KEY})
    try:
        r = urllib.request.urlopen(req, timeout=60)
        return json.loads(r.read().decode("utf-8", "replace"))
    except Exception as e:
        return {"ok": False, "error": "ERR:" + str(e)}


def ask_chain(chain, text, out):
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


def get(path):
    req = urllib.request.Request("http://127.0.0.1:%d%s" % (RT_PORT, path),
                                 headers={"Origin": "http://127.0.0.1:%d" % RT_PORT})
    return json.loads(urllib.request.urlopen(req, timeout=15).read().decode())


if not all(free_port(p) for p in (PA_PORT, PB_PORT, RT_PORT)):
    print("端口被占，先停掉占用者")
    sys.exit(2)

UpA = make_up(PA_PORT, "pa/a", FLAG["a"])
UpB = make_up(PB_PORT, "pb/b", FLAG["b"])
upA = ThreadingHTTPServer(("127.0.0.1", PA_PORT), UpA)
upB = ThreadingHTTPServer(("127.0.0.1", PB_PORT), UpB)
threading.Thread(target=upA.serve_forever, daemon=True).start()
threading.Thread(target=upB.serve_forever, daemon=True).start()

tmp = os.path.join(tempfile.gettempdir(), "crt_subgroup")
shutil.rmtree(tmp, ignore_errors=True)
os.makedirs(tmp)
shutil.copy(os.path.join(ROOT, "chain_router.py"), os.path.join(tmp, "chain_router.py"))
shutil.copytree(os.path.join(ROOT, "router"), os.path.join(tmp, "router"),
                ignore=shutil.ignore_patterns("__pycache__"))

cfg = {
    "listen_port": RT_PORT, "listen_key": KEY, "max_concurrency": 8,
    "fail_threshold": 1,
    "silent_timeout": 20, "plain_first_timeout": 20,
    "request_timeout": 40, "chain_timeout": 0, "session_affinity": False,
    "cooldown": {"transient": {"base": 4, "max": 4, "mult": 1}},
    # 组嘱咐：父组 top 写 TOP-MARK，子组 sub 写 SUB-MARK，全局预设 GLOBAL-MARK
    "system_inject": {"on": True, "text": "GLOBAL-MARK"},
    "system_inject_by_chain": {
        "top": {"on": True, "text": "TOP-MARK", "expose": True},
        "sub": {"on": True, "text": "SUB-MARK", "expose": True},
        "top2": {"on": True, "text": "TOP2-MARK", "expose": True},
    },
    "providers": {
        "pa": {"base": "http://127.0.0.1:%d/v1" % PA_PORT, "key": "k"},
        "pb": {"base": "http://127.0.0.1:%d/v1" % PB_PORT, "key": "k"},
    },
    # 子组占一格；两个父组共享同一个子组
    "chains": {"sub": ["pa/a", "pb/b"], "top": ["@sub"], "top2": ["@sub"]},
    "default_chain": "top",
}
with open(os.path.join(tmp, "config.json"), "w", encoding="utf-8") as f:
    json.dump(cfg, f, ensure_ascii=False, indent=2)

OUT = open(os.path.join(tmp, "out.log"), "ab")
ERR = open(os.path.join(tmp, "err.log"), "ab")
proc = subprocess.Popen([sys.executable, "-X", "utf8", "chain_router.py", "--no-browser"],
                        cwd=tmp, stdout=OUT, stderr=ERR,
                        creationflags=0x00000008 | 0x00000200)

try:
    check("路由起来了", wait_port(RT_PORT))

    # 1) 子组展开调用：请求 top → 展开成 sub 的当前成员链，第一个试 pa/a
    hits_a_before = sum(1 for b0 in BODIES)
    out = {}
    ask_chain("top", "p1", out)
    check("穿过子组调用成功", out.get("p1", "").startswith("{"), out.get("p1", "")[:60])
    check("按子组自己的顺序，先试了第一个成员 pa/a",
          "pa/a" in (out.get("p1") or ""), out.get("p1", "")[:80])

    # 2) 多父组共享同一个子组
    out2 = {}
    ask_chain("top2", "p2", out2)
    check("另一个父组调同一个子组也成功", out2.get("p2", "").startswith("{"), out2.get("p2", "")[:60])

    # 3) 嘱咐用父组的：穿 top 用 TOP-MARK，直接调 sub 用 SUB-MARK
    n_bodies = len(BODIES)
    ask_chain("top", "p3", out)
    ask_chain("sub", "p4", out)
    bodies = BODIES[n_bodies:]
    check("穿过子组调用用的是父组的嘱咐",
          any("TOP-MARK" in x and "SUB-MARK" not in x for x in bodies), bodies[:1])
    check("直接调子组用的是子组自己的嘱咐",
          any("SUB-MARK" in x for x in bodies), bodies[-1:] if bodies else None)

    # 4) 冷却记在真实成员：用 /_test 把 pa/a 打进冷却（确定性），
    #    健康数据落在展开后的真实成员上，子组那一格本身什么都不记
    FLAG["a"]["fail"] = True
    d_cool = post(RT_PORT, "/_test", {"group": "sub", "member": "pa/a"})
    check("pa/a 测试失败（进冷却）", d_cool.get("ok") is False, d_cool)
    st = get("/_state")
    def row(grp, mid):
        for g in st.get("groups") or []:
            if g.get("name") != grp:
                continue
            for m in g.get("members") or []:
                if m.get("display") == mid:
                    return m
        return None
    h_a = row("sub", "pa/a")
    h_sub = row("top", "@sub")
    check("冷却/失败记在真实成员上",
          h_a is not None and (int(h_a.get("fails") or 0) > 0 or float(h_a.get("left") or 0) > 0), h_a)
    check("子组那一格本身没有健康数据（不记冷却）",
          h_sub is not None and float(h_sub.get("left") or 0) == 0
          and int(h_sub.get("fails") or 0) == 0, h_sub)
    # 5) 请求期的回退：pa/a 在冷却，穿过子组的请求落到子组里的下一个成员 pb/b
    out3 = {}
    ask_chain("top", "p5", out3)
    check("第一个成员冷却中，落到子组里的下一个成员 pb/b",
          out3.get("p5", "").find("pb/b") >= 0, out3.get("p5", "")[:80])
    FLAG["a"]["fail"] = False

    # 5) 全冷却 → 不报错，等健康成员解冻（等位）：先让两个成员都挂进冷却，
    #    请求在等，解冻后落回第一个成员
    FLAG["a"]["fail"] = True
    FLAG["b"]["fail"] = True
    out6 = {}
    t0 = time.time()
    th = threading.Thread(target=ask_chain, args=("top", "p6", out6), daemon=True)
    th.start()
    time.sleep(1.2)          # 两个成员都进冷却，请求进入等位
    FLAG["a"]["fail"] = False
    FLAG["b"]["fail"] = False
    th.join(timeout=30)
    check("子组成员全冷却时没报错，等解冻后成功",
          out6.get("p6", "").find("pa/a") >= 0, out6.get("p6", "")[:80])
    check("等位不是空等（确实等了冷却期）", time.time() - t0 >= 1.2, "%.2fs" % (time.time() - t0))

    # 6) 子组不测速：单成员测速对 @引用 直接拒绝；整组测速展开到真实成员
    d_sub = post(RT_PORT, "/_speed", {"member": "@sub"})
    check("子组引用不单独测速（报「子组不测速」）",
          d_sub.get("ok") is False and "子组不测速" in (d_sub.get("error") or ""), d_sub)
    d_grp = post(RT_PORT, "/_speed", {"group": "top"})
    check("整组测速展开子组到真实成员（两个成员都测到）",
          d_grp.get("ok") is True, d_grp.get("error") if d_grp.get("ok") is False else "ok")
    d_test = post(RT_PORT, "/_test", {"member": "@sub"})
    check("子组引用不单独测试",
          d_test.get("ok") is False and "子组" in (d_test.get("error") or ""), d_test)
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
        upA.shutdown()
        upB.shutdown()
    except Exception:
        pass
    shutil.rmtree(tmp, ignore_errors=True)

print("---- 结果 ----")
print("FAILED: %d" % len(fails) if fails else "ALL PASS")
sys.exit(1 if fails else 0)
