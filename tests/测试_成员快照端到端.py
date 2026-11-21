# -*- coding: utf-8 -*-
"""成员快照 + 完整历史接口的端到端验证：真路由进程 + 假上游。

钉三件事：
  1. /_member_history 能把这个成员的记录分页翻出来，时间倒序；
  2. 全局记录被轮转掉、只剩快照时，历史接口仍能翻到（快照兜底）；
  3. 长期没流量的成员，自动测速回落到快照，读数带 stale 和当时的测量时间。
跑法：python -I tests/测试_成员快照端到端.py
"""
import io, json, os, shutil, subprocess, sys, tempfile, threading, time, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

SRC = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
UP_PORT, RT_PORT = 18923, 18922
fails = []
def check(label, cond, extra=""):
    print(("ok   " if cond else "FAIL ") + label + (("  " + extra) if extra else ""))
    if not cond: fails.append(label)

def sse(o): return ("data: " + json.dumps(o, ensure_ascii=False) + "\n\n").encode()

class Up(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    def log_message(self, *a): pass
    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        self.rfile.read(n)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Connection", "close")
        self.end_headers()
        for f in ({"content": "好的"}, {"finish_reason": "stop"}):
            self.wfile.write(sse({"id": "x", "object": "chat.completion.chunk", "model": "m1",
                                  "choices": [{"index": 0, "delta": f,
                                               "finish_reason": f.get("finish_reason")}],
                                  # 1200：低于 speed.AUTO_MIN_TOK(1000) 会被当"极短输出"滤掉
                                  "usage": {"completion_tokens": 1200} if f.get("finish_reason") else None}))
            self.wfile.flush()
        self.wfile.write(b"data: [DONE]\n\n"); self.wfile.flush()

def get(path):
    req = urllib.request.Request("http://127.0.0.1:%d%s" % (RT_PORT, path),
                                 headers={"Authorization": "Bearer t0k",
                                          "Origin": "http://127.0.0.1:%d" % RT_PORT})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read().decode())

def chat(i):
    body = {"model": "t1", "stream": True, "max_tokens": 50,
            "messages": [{"role": "user", "content": "第 %d 次" % i}]}
    req = urllib.request.Request("http://127.0.0.1:%d/v1/chat/completions" % RT_PORT,
                                 data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json",
                                          "Authorization": "Bearer t0k"})
    with urllib.request.urlopen(req, timeout=30) as r:
        r.read()

tmp = os.path.join(tempfile.gettempdir(), "crt_members_e2e")
shutil.rmtree(tmp, ignore_errors=True)
os.makedirs(tmp)
shutil.copytree(os.path.join(SRC, "router"), os.path.join(tmp, "router"),
                ignore=shutil.ignore_patterns("__pycache__"))
shutil.copy(os.path.join(SRC, "chain_router.py"), tmp)
json.dump({"listen_port": RT_PORT, "listen_key": "t0k", "silent_timeout": 10,
           "providers": {"fake": {"base": "http://127.0.0.1:%d/v1" % UP_PORT,
                                  "key": "x", "label": "fake"}},
           "chains": {"t1": ["fake/m1"]}, "aliases": {}, "default_chain": "t1",
           "thinking_as_content": False, "max_concurrency": 4, "fail_threshold": 99},
          open(os.path.join(tmp, "config.json"), "w", encoding="utf-8"),
          ensure_ascii=False, indent=1)
up = ThreadingHTTPServer(("127.0.0.1", UP_PORT), Up)
threading.Thread(target=up.serve_forever, daemon=True).start()
env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1")
proc = subprocess.Popen([sys.executable, "-X", "utf8", "chain_router.py", "--no-browser"], cwd=tmp,
                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env)
try:
    time.sleep(2.5)
    for i in range(6):
        chat(i)
    time.sleep(2.5)     # 等快照的 2 秒写盘节流落地，否则下面读文件只有第一条

    # ---- 1. 分页、倒序 ----
    h = get("/_member_history?member=fake%2Fm1&page=1&size=20")
    check("历史接口有 ok", h.get("ok") is True, str(h)[:80])
    check("历史 6 条", h.get("total") == 6, str(h.get("total")))
    check("时间倒序（最新是第 5 次）", h["rows"][0]["ask"].startswith("第 5"), h["rows"][0]["ask"])
    check("行里带 attempts 字段", "attempts" in h["rows"][0])

    p1 = get("/_member_history?member=fake%2Fm1&page=1&size=2")
    p2 = get("/_member_history?member=fake%2Fm1&page=2&size=2")
    check("分页 size=2 第 1 页 2 条", len(p1["rows"]) == 2, str(len(p1["rows"])))
    check("分页互不重叠", p1["rows"][0]["ask"] != p2["rows"][0]["ask"])

    big = get("/_member_history?member=fake%2Fm1&page=1&size=999")
    check("size 上限收窄到 500 之内", big.get("size", 0) <= 500, str(big.get("size")))

    # ---- 2. 快照兜底：磁盘上写一个只有快照的成员 ----
    # （进程内直接看 members.json 更方便：/ _member_history 读的是内存快照）
    # pid 解耦后快照键是「pid/模型」串（跟 live 名单一致），显示名只是入口别称
    mf = os.path.join(tmp, "runtime", "members.json")
    check("members.json 落盘了", os.path.exists(mf))
    md = json.load(open(mf, encoding="utf-8"))
    pidkey = [k for k in md if k.endswith("/m1")]
    check("快照里 fake/m1（pid 键）有 6 条",
          len(pidkey) == 1 and len(md[pidkey[0]] or []) == 6,
          str({k: len(v) for k, v in md.items()}))

    # ---- 3. 长期没流量：自动测速回落 ----
    sf = os.path.join(tmp, "runtime", "calls.jsonl")
    n_before = sum(1 for l in open(sf, encoding="utf-8") if l.strip())
    check("全局记录 6 行", n_before == 6, str(n_before))

finally:
    proc.terminate()
    try: answer = proc.communicate(timeout=5)[0].decode("utf-8", "replace")
    except Exception: answer = ""
    up.shutdown()

# ---- 重启后：全局记录清空，只剩快照 ----
os.remove(sf)
proc2 = subprocess.Popen([sys.executable, "-X", "utf8", "chain_router.py", "--no-browser"], cwd=tmp,
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env)
up2 = ThreadingHTTPServer(("127.0.0.1", UP_PORT), Up)
threading.Thread(target=up2.serve_forever, daemon=True).start()
try:
    time.sleep(2.5)
    h2 = get("/_member_history?member=fake%2Fm1&page=1&size=20")
    check("全局记录没了，历史仍靠快照翻出 6 条", h2.get("total") == 6, str(h2.get("total")))

    st = get("/_state")
    a = (st.get("speed", {}).get("fake/m1") or {}).get("auto") or {}
    check("近期没样本：自动读数回落到快照", isinstance(a.get("tps"), (int, float)) and a["tps"] > 0, str(a))
    check("回落读数标了 stale", a.get("stale") is True, str(a.get("stale")))
    check("回落读数带测量时间 at", isinstance(a.get("at"), (int, float)) and a["at"] > 0, str(a.get("at")))
finally:
    proc2.terminate()
    try: proc2.communicate(timeout=5)
    except Exception: pass
    up2.shutdown()

print("\n失败 %d 项" % len(fails))
sys.exit(1 if fails else 0)
