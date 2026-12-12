"""冒烟：断流续写（上游话说到一半就断，换组里下一个成员接着写完）。

三个现场：
1. 续写成功（cut → cont）：第一个成员发完半句就把连接掐了，第二个成员按
   「已发内容的结尾」接着写、并且把开头复述了一遍。客户端应当收到完整一句、
   复述的那截被裁掉，全程只有一个 [DONE]，行尾记成「成功（断流续写）」。
2. 续写没人接（cut → broken）：第二个成员直接 500。响应头早发出去了，收尾
   只能在流里补错误帧——而且必须是「内容可能不完整」那句原话，不能是
   「组里所有模型都失败了」。同一个响应里绝不能出现第二个 HTTP 状态行。
3. 续写有上限（cut → cut2）：两个成员都断在半截。续写不是无底洞：到
   CONT_MAX_HOPS 跳就收手，把欠的断流收尾补上（一个错误帧、一个 [DONE]）。

跑法：python -I tests/测试_断流续写.py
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

UP_PORT = 18897
RT_PORT = 18896
KEY = "t0k"
fails = []


def check(label, cond, extra=""):
    print(("ok   " if cond else "FAIL ") + label + (("  " + str(extra)) if extra else ""),
          flush=True)
    if not cond:
        fails.append(label)


def frames_of(raw):
    """把 SSE 里的 JSON 帧摊平，跳掉 [DONE] 和注释行。"""
    out = []
    for line in raw.split("\n"):
        line = line.strip()
        if not line.startswith("data:"):
            continue
        payload = line[5:].strip()
        if not payload or payload == "[DONE]":
            continue
        try:
            out.append(json.loads(payload))
        except Exception:
            pass
    return out


def text_of(raw):
    """客户端真正拼出来的正文（按 delta.content 累加）。"""
    buf = []
    for d in frames_of(raw):
        for ch in d.get("choices") or []:
            piece = (ch.get("delta") or {}).get("content")
            if piece:
                buf.append(piece)
    return "".join(buf)


def ask_payload(raw):
    """请求里送给上游的最后一条 user 之前的 assistant 前缀（续写靠它衔接）。"""
    for d in frames_of(raw):
        for ch in d.get("choices") or []:
            piece = (ch.get("delta") or {}).get("content")
            if piece:
                return piece
    return ""


class Up(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def _sse_open(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Connection", "close")
        self.end_headers()

    def _frame(self, text=None, finish=None):
        delta = {} if text is None else {"content": text}
        d = {"id": "chatcmpl-x", "object": "chat.completion.chunk",
             "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}
        self.wfile.write(b"data: " + json.dumps(d, ensure_ascii=False).encode("utf-8") + b"\n\n")
        self.wfile.flush()

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(n) or b"{}")
        model = body.get("model") or ""
        name = model.split("/", 1)[-1]

        # 半句话后直接掐连接：不发 finish、不发 [DONE]
        if name == "cut":
            self._sse_open()
            self._frame("今天天气不错，适合出门走走，我们一起去公园吧")
            try:
                self.wfile.write(b": bye\n\n")
                self.wfile.flush()
            except Exception:
                pass
            self.close_connection = True
            try:
                self.connection.close()
            except Exception:
                pass
            return

        # 接着写，并且把开头复述了一遍（真实上游最常见的毛病）
        if name == "cont":
            self._sse_open()
            for piece in ("今天天气不错，适合出门走走，我们一起去公园吧",
                          "新开的那家店也值得看看。"):
                self._frame(piece)
            self._frame(finish="stop")
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()
            return

        # 第二回也断在半截
        if name == "cut2":
            self._sse_open()
            self._frame("，风也不大，路上没什么人，正好清静")
            self.close_connection = True
            try:
                self.connection.close()
            except Exception:
                pass
            return

        # 续写那趟硬失败：直接 500
        if name == "broken":
            raw = json.dumps({"error": {"message": "这个成员就是坏的",
                                        "type": "server_error"}}).encode("utf-8")
            self.send_response(500)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(raw)
            self.wfile.flush()
            return

        # 正常收尾（对照组：不该被续写逻辑碰到）
        if name == "normal":
            self._sse_open()
            self._frame("好")
            self._frame("的")
            self._frame(finish="stop")
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()
            return

        raw = b'{"error":{"message":"unknown model"}}'
        self.send_response(404)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)
        self.wfile.flush()


def free_port(p):
    s = socket.socket()
    try:
        s.bind(("127.0.0.1", p))
        return True
    except OSError:
        return False
    finally:
        s.close()


tmp = os.path.join(tempfile.gettempdir(), "crt_cont")
shutil.rmtree(tmp, ignore_errors=True)
os.makedirs(tmp)
shutil.copy(os.path.join(ROOT, "chain_router.py"), os.path.join(tmp, "chain_router.py"))
shutil.copytree(os.path.join(ROOT, "router"), os.path.join(tmp, "router"),
                ignore=shutil.ignore_patterns("__pycache__"))

cfg = {
    "listen_port": RT_PORT, "listen_key": KEY, "max_concurrency": 8,
    "fail_threshold": 3,
    "silent_timeout": 5, "plain_first_timeout": 5, "request_timeout": 20,
    # 续写不限次之后，保险丝不再管「排队等成员」——得用整组时限（chain_timeout）
    # 才能让「续写没人接」那两个用例在几秒内收场。
    "chain_timeout": 8, "chain_fuse": 30,
    "retry_rounds": 0, "demote_seconds": 60, "session_affinity": False,
    # 这里刻意测续写，别的兜底（原地重试/裁剪重试）都关掉，免得混淆
    "inline_retry": 0, "continue_on_truncate": True,
    "providers": {"fake": {"base": "http://127.0.0.1:%d/v1" % UP_PORT, "key": "k"}},
    "chains": {
        "c1": ["fake/cut", "fake/cont"],
        "c2": ["fake/cut", "fake/broken"],
        "c3": ["fake/cut", "fake/cut2"],
        "c4": ["fake/normal"],
    },
    "default_chain": "c1",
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
    return subprocess.Popen([sys.executable, "-X", "utf8", "chain_router.py", "--no-browser"],
                            cwd=tmp, stdout=OUT, stderr=ERR,
                            creationflags=0x00000008 | 0x00000200)


def wait_port(port, secs=20):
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


def ask_stream(model, timeout=45):
    body = {"model": model, "stream": True,
            "messages": [{"role": "user", "content": "你好"}]}
    req = urllib.request.Request(
        "http://127.0.0.1:%d/v1/chat/completions" % RT_PORT,
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json", "Authorization": "Bearer " + KEY})
    t0 = time.time()
    try:
        r = urllib.request.urlopen(req, timeout=timeout)
        data = r.read().decode("utf-8", "replace")
        return r.getcode(), data, time.time() - t0
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace"), time.time() - t0


def rows():
    p = os.path.join(tmp, "runtime", "calls.jsonl")
    if not os.path.exists(p):
        return []
    out = []
    with open(p, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                try:
                    out.append(json.loads(line))
                except Exception:
                    pass
    return out


def last_row(model):
    hit = [r for r in rows() if r.get("group") == model]
    return hit[-1] if hit else {}


proc = start_router()
try:
    check("路由起来了", wait_port(RT_PORT))

    # ---- 1. 续写成功：复述被裁掉、只有一个 [DONE] ----
    print("---- 断在半句 → 换人接着写 ----")
    code, raw, secs = ask_stream("c1")
    text = text_of(raw)
    check("HTTP 正常", code == 200, code)
    check("客户端拿到完整一句", text == "今天天气不错，适合出门走走，我们一起去公园吧新开的那家店也值得看看。", repr(text))
    check("复述的开头被裁掉了（只留一份）", text.count("今天天气不错") == 1, text.count("今天天气不错"))
    check("全程只有一个 [DONE]", raw.count("[DONE]") == 1, raw.count("[DONE]"))
    check("没有把断流错误帧发给客户端（续写成功了）",
          "不完整" not in raw and "upstream_truncated" not in raw, raw[-200:])
    check("看起来是正常收尾", any(
        (ch.get("finish_reason") or "") == "stop"
        for d in frames_of(raw) for ch in (d.get("choices") or [])), raw[-160:])
    row = last_row("c1")
    check("行尾记成「成功（断流续写）」", row.get("result") == "成功（断流续写）", row.get("result"))

    # ---- 2. 续写没人接：只能补 SSE 错误帧，不许发第二个状态行 ----
    print("---- 续写那趟硬失败 → 流里补收尾 ----")
    code2, raw2, secs2 = ask_stream("c2")
    check("不是 HTTP 错误状态（头早发出去了）", code2 == 200, code2)
    check("同一个响应里没有第二个状态行",
          "HTTP/1.1 200" not in raw2 and "HTTP/1.1 500" not in raw2, raw2[:120])
    check("说了「内容可能不完整」这句原话", "不完整" in raw2, raw2[-240:])
    check("没有退化成「组里所有模型都失败了」", "所有模型都失败" not in raw2, raw2[-240:])
    check("补上了 [DONE]", raw2.rstrip().endswith("[DONE]"), raw2[-60:])
    check("错误帧只有一个", len([d for d in frames_of(raw2) if d.get("error")]) == 1,
          [d for d in frames_of(raw2) if d.get("error")])
    check("已发出的半句还在", "今天天气" in text_of(raw2), repr(text_of(raw2)))

    # ---- 3. 续写有上限：每回断都接着写，到上限就收场 ----
    print("---- 两个成员都断 → 续到上限后只补一次收尾 ----")
    code3, raw3, secs3 = ask_stream("c3")
    check("HTTP 正常", code3 == 200, code3)
    check("第二段正文也收到了", "正好清静" in text_of(raw3), repr(text_of(raw3)))
    check("说明内容不完整", "不完整" in raw3, raw3[-240:])
    check("补上了 [DONE]", raw3.rstrip().endswith("[DONE]"), raw3[-60:])
    check("收尾只补了一次（没有来回刷错误帧）", len([d for d in frames_of(raw3) if d.get("error")]) == 1,
          raw3[-160:])

    # ---- 4. 正常请求不受影响 ----
    print("---- 正常请求不被续写逻辑碰到 ----")
    code4, raw4, secs4 = ask_stream("c4")
    check("正常请求照常收尾", code4 == 200 and text_of(raw4) == "好的"
          and raw4.rstrip().endswith("[DONE]"), (code4, repr(text_of(raw4))))
    check("正常请求没有多余错误帧",
          not [d for d in frames_of(raw4) if d.get("error")], raw4[-160:])
finally:
    proc.terminate()
    try:
        proc.wait(timeout=5)
    except Exception:
        proc.kill()
    up.shutdown()

print()
if fails:
    print("失败 %d 项" % len(fails))
    for f in fails:
        print("  - " + f)
    sys.exit(1)
print("PASS: 全部通过  FAIL: 0")
