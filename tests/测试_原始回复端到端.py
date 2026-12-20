# -*- coding: utf-8 -*-
"""原始回复查看的端到端验证：真路由进程 + 假上游。

钉三件事：
1. 非流式：上游整包响应原样落盘（runtime/raw/<id>.json），/id 与调用记录对得上；
2. 流式：SSE 注释行这种客户端根本收不到的东西，原始回复里有——证明抓的是
   处理/转发之前的上游原样，不是处理后的产物；
3. /_raw?id= 端点：正常取回；没存过的 id 回 404 并说清原因；缺 id 回 400。
"""
import io, json, os, shutil, subprocess, sys, tempfile, threading, time, urllib.request, urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

SRC = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
UP_PORT, RT_PORT = 18899, 18898
fails = []
def check(label, cond, extra=""):
    print(("ok   " if cond else "FAIL ") + label + (("  " + extra) if extra else ""))
    if not cond: fails.append(label)

# 非流式整包：故意带前导空格和末尾换行——原始回复要一个字节都不差
PLAIN_BODY = ('  {"id":"x","object":"chat.completion","choices":[{"message":'
              '{"role":"assistant","content":"甲乙"},"finish_reason":"stop"}],'
              '"usage":{"completion_tokens":1200}}\n').encode("utf-8")

class Up(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    def log_message(self, *a): pass
    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(n).decode("utf-8") or "{}")
        self.send_response(200)
        if body.get("stream"):
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Connection", "close")
            self.end_headers()
            # 注释行 + 空行：客户端转发链路上看不见它们，原始回复里必须有
            self.wfile.write(b": keep-alive ping\n\n")
            frames = [{"content": "\u4e00\u4e8c\u4e09"}, {"finish_reason": "stop"}]
            for f in frames:
                self.wfile.write(("data: " + json.dumps({"id": "x", "object": "chat.completion.chunk",
                    "model": "m1", "choices": [{"index": 0, "delta": f,
                    "finish_reason": f.get("finish_reason")}]})).encode("utf-8") + b"\n\n")
                self.wfile.flush()
            self.wfile.write(b"data: [DONE]\n\n"); self.wfile.flush()
        else:
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(PLAIN_BODY)))
            self.end_headers()
            self.wfile.write(PLAIN_BODY)

def get(path, expect=200):
    req = urllib.request.Request("http://127.0.0.1:%d%s" % (RT_PORT, path),
                                 headers={"Authorization": "Bearer t0k",
                                          "Origin": "http://127.0.0.1:%d" % RT_PORT})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode())

def chat(stream):
    body = {"model": "t1", "stream": stream, "max_tokens": 50,
            "messages": [{"role": "user", "content": "hi"}]}
    req = urllib.request.Request("http://127.0.0.1:%d/v1/chat/completions" % RT_PORT,
                                 data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json",
                                          "Authorization": "Bearer t0k"})
    with urllib.request.urlopen(req, timeout=30) as r:
        r.read()

tmp = os.path.join(tempfile.gettempdir(), "crt_raw_e2e")
shutil.rmtree(tmp, ignore_errors=True)
os.makedirs(tmp)
shutil.copytree(os.path.join(SRC, "router"), os.path.join(tmp, "router"),
                ignore=shutil.ignore_patterns("__pycache__"))
shutil.copy(os.path.join(SRC, "chain_router.py"), tmp)
json.dump({"listen_port": RT_PORT, "listen_key": "t0k", "silent_timeout": 10,
           "providers": {"fake": {"base": "http://127.0.0.1:%d/v1" % UP_PORT,
                                  "key": "x", "label": "fake"}},
           "chains": {"t1": ["fake/m1"]}, "aliases": {}, "default_chain": "t1",
           "max_concurrency": 4, "fail_threshold": 99},
          open(os.path.join(tmp, "config.json"), "w", encoding="utf-8"),
          ensure_ascii=False, indent=1)

up = ThreadingHTTPServer(("127.0.0.1", UP_PORT), Up)
threading.Thread(target=up.serve_forever, daemon=True).start()
env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1")
proc = subprocess.Popen([sys.executable, "-X", "utf8", "chain_router.py", "--no-browser"], cwd=tmp,
                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env)
try:
    time.sleep(2.5)
    chat(False)
    chat(True)
    # 等落账（remember 在响应收尾时同步写，这里给文件系统一点余量）
    time.sleep(0.5)
    cp = os.path.join(tmp, "runtime", "calls.jsonl")
    rows = [json.loads(l) for l in open(cp, encoding="utf-8") if l.strip()]
    check("两条调用都落了账", len(rows) == 2, str(len(rows)))
    ids = [r.get("id") for r in rows]
    check("记录都带 id（原始回复靠它找）", all(ids), str(ids))
    rawdir = os.path.join(tmp, "runtime", "raw")
    check("raw 目录建出来了", os.path.isdir(rawdir))
    for i, r in enumerate(rows):
        p = os.path.join(rawdir, (r.get("id") or "") + ".json")
        check("第 %d 条的原始回复文件在" % i, os.path.exists(p), p)
        if os.path.exists(p):
            doc = json.load(open(p, encoding="utf-8"))
            check("第 %d 条带 segments" % i, isinstance(doc.get("segments"), list) and doc["segments"])
    # 非流式那条：整包原样（含前导空格和末尾换行）
    plain_row = rows[0]
    pdoc = json.load(open(os.path.join(rawdir, plain_row["id"] + ".json"), encoding="utf-8"))
    check("非流式段是 plain", pdoc["segments"][0]["kind"] == "plain")
    check("非流式整包与上游字节一致（含首尾空白）",
          pdoc["segments"][0]["text"] == PLAIN_BODY.decode("utf-8"),
          repr(pdoc["segments"][0]["text"][:40]))
    check("非流式没截断", pdoc["truncated"] is False)
    # 流式那条：注释行在原始回复里
    srow = rows[1]
    sdoc = json.load(open(os.path.join(rawdir, srow["id"] + ".json"), encoding="utf-8"))
    check("流式段是 stream", sdoc["segments"][0]["kind"] == "stream")
    stext = sdoc["segments"][0]["text"]
    check("SSE 注释行被存进原始回复（客户端收不到它）", ": keep-alive ping" in stext, repr(stext[:60]))
    check("帧内容也在", "data: " in stext)
    check("流式没截断", sdoc["truncated"] is False)

    print("---- /_raw 端点 ----")
    code, doc = get("/_raw?id=" + plain_row["id"])
    check("正常 id 回 200", code == 200, str(code))
    check("200 的文档 ok 且段一致", doc.get("ok") is True and
          doc["segments"][0]["text"] == PLAIN_BODY.decode("utf-8"))
    code, doc = get("/_raw?id=no-such-id")
    check("没存过的 id 回 404", code == 404, str(code))
    check("404 说清原因", bool(doc.get("errors")) and "\u6ca1\u6709\u5b58" in str(doc["errors"]), str(doc))
    code, doc = get("/_raw")
    check("缺 id 回 400", code == 400, str(code))
finally:
    proc.terminate()
    try: proc.communicate(timeout=5)[0].decode("utf-8", "replace")
    except Exception: pass
    up.shutdown()

print("\n失败 %d 项" % len(fails))
sys.exit(1 if fails else 0)
