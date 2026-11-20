# -*- coding: utf-8 -*-
"""DSML 清理 + 唤醒的端到端测试：假上游 + 真路由（临时目录、临时端口）。

场景：
  第 1 次请求 → 上游只吐 DSML 收尾残片（正文里），没有任何工具调用、没有正文
              → 路由应该把残片删掉、然后自动再要一次
  第 2 次请求（带唤醒提示）→ 上游正常吐正文
  期望客户端：正文干净、不出现 DSML 字样。
另测：有正文+工具调用的正常轮，残片删掉但**不**唤醒（只发 1 次上游请求）。
"""
import json, os, shutil, sys, tempfile, threading, time, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

UP_PORT = 18898
JUNK = "\n</｜｜DSML｜｜ invoke>\n</｜｜DSML｜｜ calls>"
calls = []          # 每次上游被请求时记一笔：(第几次, 最后一条 user 是否是唤醒提示)
SEQ = {"mode": "junk_then_ok"}


def sse(obj):
    return ("data: " + json.dumps(obj, ensure_ascii=False) + "\n\n").encode("utf-8")


def chunk(content=None, tool=None, fr=None, reasoning=None):
    d = {}
    if content is not None:
        d["content"] = content
    if reasoning is not None:
        d["reasoning_content"] = reasoning
    if tool is not None:
        d["tool_calls"] = tool
    return {"id": "x", "object": "chat.completion.chunk", "model": "m1",
            "choices": [{"index": 0, "delta": d, "finish_reason": fr}]}


class Up(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(n) or b"{}")
        msgs = body.get("messages") or []
        last = (msgs[-1] or {}).get("content") or ""
        woke = "系统提示" in str(last) and "可见内容" in str(last)
        calls.append((len(calls) + 1, woke))
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Connection", "close")
        self.end_headers()
        mode = SEQ["mode"]
        frames = []
        if woke:
            # 唤醒后的第二轮：正常说话
            frames = [chunk("好的，我"), chunk("接着说正文。"), chunk(fr="stop")]
        elif mode == "junk_then_ok":
            # 第一轮：只有残片，什么正事都没干
            frames = [chunk(""), chunk(JUNK), chunk(fr="stop")]
        elif mode == "junk_with_tool":
            # 正常工具轮：有正文、有工具调用，尾巴带残片
            frames = [chunk("我先看一下。"), chunk(JUNK),
                      chunk(tool=[{"index": 0, "id": "c1", "type": "function",
                                   "function": {"name": "Read", "arguments": "{}"}}]),
                      chunk(fr="tool_calls")]
        elif mode == "junk_split":
            # 残片被切在两帧中间（最刁的情况）
            frames = [chunk("\n</｜｜DSML｜｜ inv"), chunk("oke>\n</｜｜DSML｜｜ calls>"),
                      chunk(fr="stop")]
        for f in frames:
            self.wfile.write(sse(f))
            self.wfile.flush()
        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()


def run_router(tmp):
    import subprocess
    # 把当前代码拷进临时目录再起：以前靠 /tmp/crt 里的残留副本跑，测的是旧代码
    os.makedirs(tmp, exist_ok=True)
    shutil.copy(os.path.join(ROOT, "chain_router.py"), os.path.join(tmp, "chain_router.py"))
    shutil.copytree(os.path.join(ROOT, "router"), os.path.join(tmp, "router"),
                    ignore=shutil.ignore_patterns("__pycache__"), dirs_exist_ok=True)
    # 测试场景故意让第一轮"没产出"，别让它触发冷却挡住后面的场景
    # 完整落一份 config：搬进 tests/ 后临时目录是空的，以前靠 /tmp/crt 的残留配置
    cp = os.path.join(tmp, "config.json")
    c = json.load(open(cp, encoding="utf-8")) if os.path.exists(cp) else {}
    c.update({
        "listen_port": 18899, "listen_key": "t0k",
        "silent_timeout": 10, "fail_threshold": 99, "max_concurrency": 4,
        "providers": {"fake": {"base": "http://127.0.0.1:%d/v1" % UP_PORT,
                               "key": "x", "label": "fake"}},
        "chains": {"t1": ["fake/m1"]},
        "default_chain": "t1", "thinking_as_content": False, "dsml_wakeup": True,
    })
    json.dump(c, open(cp, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1")
    p = subprocess.Popen([sys.executable, "-X", "utf8", "chain_router.py", "--no-browser"],
                         cwd=tmp, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env)
    time.sleep(2.5)
    return p


def call_router(prompt):
    body = {"model": "t1", "stream": True, "max_tokens": 100,
            "messages": [{"role": "user", "content": prompt}]}
    req = urllib.request.Request("http://127.0.0.1:18899/v1/chat/completions",
                                 data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json",
                                          "Authorization": "Bearer t0k"})
    content, tool = [], 0
    with urllib.request.urlopen(req, timeout=40) as r:
        for raw in r:
            s = raw.strip()
            if not s.startswith(b"data:"):
                continue
            p = s[5:].strip()
            if p == b"[DONE]":
                break
            try:
                o = json.loads(p)
            except Exception:
                continue
            d = ((o.get("choices") or [{}])[0] or {}).get("delta") or {}
            if d.get("content"):
                content.append(d["content"])
            if d.get("tool_calls"):
                tool += 1
    return "".join(content), tool


def main():
    tmp = os.path.join(tempfile.gettempdir(), "crt_wakeup")
    up = ThreadingHTTPServer(("127.0.0.1", UP_PORT), Up)
    threading.Thread(target=up.serve_forever, daemon=True).start()
    proc = run_router(tmp)
    ok = True
    try:
        for mode, prompt, want_wake, want_txt in (
                ("junk_then_ok", "第一次：只有残片", True, "接着说正文"),
                ("junk_with_tool", "第二次：正常工具轮", False, "我先看一下"),
                ("junk_split", "第三次：残片被切半", True, "接着说正文")):
            SEQ["mode"] = mode
            calls.clear()
            txt, tool = call_router(prompt)
            woke = [c for c in calls if c[1]]
            bad = "DSML" in txt
            cond = (not bad) and (len(woke) == (1 if want_wake else 0)) and (want_txt in txt)
            ok = ok and cond
            print("[%s] %-16s 上游被叫 %d 次（其中唤醒 %d 次）正文=%r 工具帧=%d %s"
                  % ("通过" if cond else "失败", mode, len(calls), len(woke), txt[:40], tool,
                     "（正文里还残留 DSML！）" if bad else ""))
    finally:
        proc.terminate()
        try:
            out = proc.communicate(timeout=5)[0].decode("utf-8", "replace")
        except Exception:
            out = ""
        up.shutdown()
    lines = [l for l in out.splitlines() if "DSML" in l or "唤醒" in l or "残片" in l]
    print("\n路由日志里的相关行：")
    for l in lines[-12:]:
        print("  " + l)
    print("\n结论：", "全部通过" if ok else "有失败项，见上")


if __name__ == "__main__":
    main()
