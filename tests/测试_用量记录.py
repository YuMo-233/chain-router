"""冒烟：每次请求的用量（输入 / 输出 / 合计）有没有真的被记下来。

过去只留了输出 token（`tok`），输入那一半在读 usage 的时候就被丢掉了——
于是「这次请求到底花了多少」在页面上永远算不清。这里钉三件事：

  1. 非流式：usage 三件套原样落盘（tin/tout/ttot）
  2. 流式：流末那一帧的 usage 也要捞到（这条最容易漏，因为它在 [DONE] 前一刻）
  3. 没有用量时**不许编**：上游没报就一个字段都不写，页面显示「—」

跑法：python -I 测试_用量记录.py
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

from router.core import usage_fields                      # noqa: E402

UP_PORT = 18896
RT_PORT = 18895
KEY = "t0k"
fails = []


def check(label, cond, extra=""):
    print(("ok   " if cond else "FAIL ") + label + (("  " + str(extra)) if extra else ""),
          flush=True)
    if not cond:
        fails.append(label)


# ---------------------------------------------------------------- 纯函数
print("---- usage 拆三件套 ----")
u = usage_fields({"prompt_tokens": 1200, "completion_tokens": 40, "total_tokens": 1240})
check("标准三家字段", u == {"tin": 1200, "tout": 40, "ttot": 1240}, u)

u = usage_fields({"prompt_tokens": 7, "completion_tokens": 5})
check("没报合计就自己加", u.get("ttot") == 12, u)

u = usage_fields({"input_tokens": 30, "output_tokens": 9, "total_tokens": 39})
check("Anthropic 式命名也认", u == {"tin": 30, "tout": 9, "ttot": 39}, u)

u = usage_fields({"completion_tokens": 2})
check("只报输出就别编输入", u == {"tout": 2}, u)

u = usage_fields({"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0})
check("0 是有效值（不是缺失）", u == {"tin": 0, "tout": 0, "ttot": 0}, u)

check("None / 空 都不炸", usage_fields(None) == {} and usage_fields({}) == {})
check("布尔值不当数字", usage_fields({"completion_tokens": True}) == {},
      usage_fields({"completion_tokens": True}))
check("负数当没报", usage_fields({"completion_tokens": -1}) == {})
check("字符串数字不信任", usage_fields({"prompt_tokens": "1200"}) == {})

print("---- 缓存命中：四家四个名字 + 输入口径归一 ----")
u = usage_fields({"prompt_tokens": 1200, "completion_tokens": 200,
                  "prompt_tokens_details": {"cached_tokens": 1024}})
check("OpenAI 嵌套 cached_tokens", u.get("tcache") == 1024 and u.get("tin") == 1200, u)
check("OpenAI 的输入不含缓存（本来就算进去了）", u.get("ttot") == 1400, u)

u = usage_fields({"prompt_tokens": 5000, "completion_tokens": 300,
                  "prompt_cache_hit_tokens": 4800, "prompt_cache_miss_tokens": 200})
check("DeepSeek 平铺 prompt_cache_hit_tokens", u.get("tcache") == 4800, u)

u = usage_fields({"input_tokens": 200, "output_tokens": 50,
                  "cache_read_input_tokens": 1800, "cache_creation_input_tokens": 248})
check("Anthropic：输入归一成含缓存总量",
      u.get("tin") == 2248 and u.get("tcache") == 1800 and u.get("ttot") == 2298, u)

u = usage_fields({"prompt_tokens": 900, "completion_tokens": 100,
                  "cachedContentTokenCount": 700})
check("Gemini 驼峰 cachedContentTokenCount", u.get("tcache") == 700, u)

u = usage_fields({"prompt_tokens": 100, "completion_tokens": 10,
                  "prompt_tokens_details": {"cached_tokens": 0}})
check("命中 0 不出 tcache（省得满屏 0）", "tcache" not in u, u)

u = usage_fields({"prompt_tokens": 100, "completion_tokens": 10})
check("没报缓存就没有 tcache 字段", "tcache" not in u and u.get("tin") == 100, u)


# ---------------------------------------------------------------- 端到端
class Up(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def _send(self, code, obj):
        raw = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(n))
        except Exception:
            body = {}
        model = str(body.get("model") or "")
        if model == "boom":
            return self._send(503, {"error": {"message": "temporarily unavailable"}})
        if model == "streamer":
            return self._stream()
        usage = None
        if model == "full":
            usage = {"prompt_tokens": 1200, "completion_tokens": 40, "total_tokens": 1240}
        out = {"id": "x", "object": "chat.completion",
               "choices": [{"index": 0, "finish_reason": "stop",
                            "message": {"role": "assistant", "content": "好了"}}]}
        if usage:
            out["usage"] = usage
        self._send(200, out)

    def _stream(self):
        """真·SSE：正文完了再补一帧 usage，最后才 [DONE]。
        真实上游就是这样，而这一帧最容易被我们的循环漏掉。"""
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Transfer-Encoding", "chunked")
        self.end_headers()

        def w(obj):
            raw = b"data: " + json.dumps(obj, ensure_ascii=False).encode() + b"\n\n"
            self.wfile.write(b"%x\r\n" % len(raw) + raw + b"\r\n")
            self.wfile.flush()

        w({"id": "x", "object": "chat.completion.chunk", "model": "streamer",
           "choices": [{"index": 0, "delta": {"role": "assistant", "content": "好"}}]})
        w({"id": "x", "object": "chat.completion.chunk", "model": "streamer",
           "choices": [{"index": 0, "delta": {"content": "了"}, "finish_reason": "stop"}]})
        w({"id": "x", "object": "chat.completion.chunk", "model": "streamer",
           "choices": [],
           "usage": {"prompt_tokens": 900, "completion_tokens": 30, "total_tokens": 930}})
        raw = b"data: [DONE]\n\n"
        self.wfile.write(b"%x\r\n" % len(raw) + raw + b"\r\n")
        self.wfile.write(b"0\r\n\r\n")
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


tmp = os.path.join(tempfile.gettempdir(), "crt_usage")
shutil.rmtree(tmp, ignore_errors=True)
os.makedirs(tmp)
shutil.copy(os.path.join(ROOT, "chain_router.py"), os.path.join(tmp, "chain_router.py"))
shutil.copytree(os.path.join(ROOT, "router"), os.path.join(tmp, "router"),
                ignore=shutil.ignore_patterns("__pycache__"))
os.makedirs(os.path.join(tmp, "runtime"), exist_ok=True)

# 一条「老记录」：token 统计上线前写的，只有输出数（落盘位置在 runtime/ 下）
with open(os.path.join(tmp, "runtime", "calls.jsonl"), "w", encoding="utf-8") as f:
    f.write(json.dumps({"time": "09:00:00", "group": "oldg", "member": "fake/full",
                        "result": "成功", "ms": 100, "ask": "老记录", "tok": 77,
                        "ts": 1}, ensure_ascii=False) + "\n")

cfg = {
    "listen_port": RT_PORT, "listen_key": KEY, "max_concurrency": 8,
    "fail_threshold": 1, "demote_seconds": 0,
    "silent_timeout": 10, "plain_first_timeout": 10,
    # 失败请求会被「等位」一直等到时限；客户端超时也是 30 秒，压到 8 秒
    # 才能稳稳拿到那句 5xx（而不是客户端先断）
    "request_timeout": 20, "chain_timeout": 8, "session_affinity": False,
    "providers": {"fake": {"base": "http://127.0.0.1:%d/v1" % UP_PORT, "key": "k"}},
    "chains": {"fullg": ["fake/full"], "streamg": ["fake/streamer"],
               "bareg": ["fake/bare"], "boomg": ["fake/boom"]},
    "default_chain": "fullg",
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
proc = subprocess.Popen([sys.executable, "-X", "utf8", "chain_router.py", "--no-browser"], cwd=tmp,
                        stdout=OUT, stderr=ERR, creationflags=0x00000008 | 0x00000200)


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


def ask(model, stream=False):
    payload = {"model": model, "messages": [{"role": "user", "content": "你好"}]}
    if stream:
        payload["stream"] = True
    req = urllib.request.Request(
        "http://127.0.0.1:%d/v1/chat/completions" % RT_PORT,
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json", "Authorization": "Bearer " + KEY})
    try:
        r = urllib.request.urlopen(req, timeout=30)
        return r.getcode(), r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")


def logs():
    st = json.loads(urllib.request.urlopen(
        "http://127.0.0.1:%d/_state" % RT_PORT, timeout=10).read().decode())
    return st.get("logs") or []


def newest(group):
    for x in logs():
        if x.get("group") == group:
            return x
    return {}


try:
    check("路由起来了", wait_port(RT_PORT))

    print("---- 非流式：三件套原样落盘 ----")
    code, raw = ask("fullg")
    check("请求成功", code == 200 and "好了" in raw, (code, raw[:60]))
    row = newest("fullg")
    check("输入 1200", row.get("tin") == 1200, row.get("tin"))
    check("输出 40", row.get("tout") == 40, row.get("tout"))
    check("合计 1240", row.get("ttot") == 1240, row.get("ttot"))

    print("---- 流式：流末那帧 usage 也要捞到 ----")
    code, raw = ask("streamg", stream=True)
    # 正文分了两帧（"好" / "了"），所以不能搜连着的两个字——按帧数和 [DONE] 判
    check("流式请求成功", code == 200 and "[DONE]" in raw and raw.count("data:") >= 3,
          (code, raw[-60:]))
    row = newest("streamg")
    check("流式也记了输入 900", row.get("tin") == 900, row.get("tin"))
    check("流式也记了输出 30", row.get("tout") == 30, row.get("tout"))
    check("流式合计 930", row.get("ttot") == 930, row.get("ttot"))

    print("---- 上游没报用量：一个字都不许编 ----")
    code, raw = ask("bareg")
    check("请求成功", code == 200, (code, raw[:60]))
    row = newest("bareg")
    check("没有输入字段（不是 0）", row.get("tin") is None, row.get("tin"))
    check("没有合计字段", row.get("ttot") is None, row.get("ttot"))
    check("输出是估的，带 est 标记", row.get("est") is True, row.get("est"))

    print("---- 失败请求：没有用量 ----")
    code, raw = ask("boomg")
    check("失败照旧回 5xx", code >= 500, code)
    row = newest("boomg")
    check("失败行没有输入", row.get("tin") is None, row.get("tin"))
    check("失败行没有合计", row.get("ttot") is None, row.get("ttot"))

    print("---- 老记录：只有输出，输入/合计照实空着 ----")
    old = [x for x in logs() if x.get("ask") == "老记录"]
    check("老记录还在表里", len(old) == 1, len(old))
    check("老记录的输入是 None（不是 0）", old and old[0].get("tin") is None,
          old and old[0].get("tin"))
    check("老记录的输出还在（77）", old and old[0].get("tok") == 77,
          old and old[0].get("tok"))

    print("---- 落盘：calls.jsonl 里也要有 ----")
    lines = [json.loads(l) for l in
             open(os.path.join(tmp, "runtime", "calls.jsonl"), encoding="utf-8") if l.strip()]
    disk = [x for x in lines if x.get("group") == "fullg"]
    check("文件里记了输入/输出/合计",
          disk and disk[0].get("tin") == 1200 and disk[0].get("tout") == 40
          and disk[0].get("ttot") == 1240,
          disk and {k: disk[0].get(k) for k in ("tin", "tout", "ttot")})

    print("---- 页面能拿到这三个字段 ----")
    page = urllib.request.urlopen("http://127.0.0.1:%d/" % RT_PORT, timeout=10).read().decode()
    for word in ("输入", "输出", "合计", "advOpen", "advbox"):
        check("页面里有「%s」" % word, word in page)
finally:
    try:
        proc.terminate()
        proc.wait(timeout=10)
    except Exception:
        pass
    up.shutdown()

print("\n%d 项失败" % len(fails))
for f in fails:
    print("  FAIL", f)
sys.exit(1 if fails else 0)
