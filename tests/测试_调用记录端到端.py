# -*- coding: utf-8 -*-
"""调用记录 + 分页 + 自动测速 的端到端验证：真路由进程 + 假上游。"""
import io, json, os, shutil, subprocess, sys, tempfile, threading, time, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

SRC = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
UP_PORT, RT_PORT = 18897, 18896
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
        # 第一段内容前故意停 0.25 秒：让首字等待时间（ttft）是个明确的整数毫秒，
        # 断言「calls.jsonl 里有正的 ttft」才有意义
        time.sleep(0.25)
        frames = [{"content": "一二三四五六七八九十"}, {"content": "甲乙丙丁戊己庚辛"},
                  {"finish_reason": "stop"}]
        for f in frames:
            self.wfile.write(sse({"id": "x", "object": "chat.completion.chunk", "model": "m1",
                                  "choices": [{"index": 0, "delta": f,
                                               "finish_reason": f.get("finish_reason")}],
                                  # 1200：低于 speed.AUTO_MIN_TOK(32) 的样本会被自动测速
                                  # 当"极短输出"滤掉，这里要够长才测得出读数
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

tmp = os.path.join(tempfile.gettempdir(), "crt_e2e")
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
    for i in range(4):
        chat(i)
    st = get("/_state")
    logs = st["logs"]
    check("/_state 下发全部记录而不是截断 40 条", len(logs) == 4, "实际 %d 条" % len(logs))
    check("logs_total 等于条数", st.get("logs_total") == 4, str(st.get("logs_total")))
    check("记录带 ts", all(x.get("ts") for x in logs))
    check("记录带 tok", all(x.get("tok") == 1200 for x in logs), str([x.get("tok") for x in logs]))
    check("新的在前", logs[0]["ask"].startswith("第 3"))

    cp = os.path.join(tmp, "runtime", "calls.jsonl")
    check("calls.jsonl 落盘", os.path.exists(cp))
    rows = [json.loads(l) for l in open(cp, encoding="utf-8") if l.strip()]
    check("文件里 4 行", len(rows) == 4, str(len(rows)))
    check("文件里按时间正序（先发的在前）", rows[0]["ask"].startswith("第 0"))
    check("calls.jsonl 里也写了 ttft", all(r.get("ttft", 0) > 0 for r in rows),
          str([r.get("ttft") for r in rows]))

    sp = get("/_state")
    m = sp.get("speed", {}).get("fake/m1") or {}
    a = m.get("auto") or {}
    check("自动测速出读数（4 次 ≥ 门槛 3）", isinstance(a.get("tps"), (int, float)) and a["tps"] > 0,
          str(a.get("tps")))
    check("自动读数 n=4", a.get("n") == 4, str(a.get("n")))
    check("自动读数带平均首字 ttft", isinstance(a.get("ttft"), int) and a["ttft"] >= 200, str(a.get("ttft")))
    check("自动读数带 raw_tps（老口径）", isinstance(a.get("raw_tps"), (int, float)) and a["raw_tps"] > 0,
          str(a.get("raw_tps")))
finally:
    proc.terminate()
    try: out = proc.communicate(timeout=5)[0].decode("utf-8", "replace")
    except Exception: out = ""
    up.shutdown()

# 重启后记录还在
proc2 = subprocess.Popen([sys.executable, "-X", "utf8", "chain_router.py", "--no-browser"], cwd=tmp,
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env)
up2 = ThreadingHTTPServer(("127.0.0.1", UP_PORT), Up)
threading.Thread(target=up2.serve_forever, daemon=True).start()
try:
    time.sleep(2.5)
    st = get("/_state")
    check("重启后记录还在", len(st["logs"]) == 4, "实际 %d 条" % len(st["logs"]))
    sp = get("/_state")
    a = (sp.get("speed", {}).get("fake/m1") or {}).get("auto") or {}
    check("重启后自动读数还在", isinstance(a.get("tps"), (int, float)) and a["n"] == 4, str(a))
finally:
    proc2.terminate()
    try: proc2.communicate(timeout=5)
    except Exception: pass
    up2.shutdown()

print("\n失败 %d 项" % len(fails))
sys.exit(1 if fails else 0)
