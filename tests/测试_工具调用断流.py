"""冒烟：工具调用断流兜底（先扣住 tool_calls，校验完整再放行）。

要证的几件事：
  1. 纯工具轮：上游把 tool_calls 发到一半就断——半截 JSON 一个字都不下发，
     向同一成员唤醒重拨一次；重拨也不成才换下一个成员重来，客户端最后
     拿到一份完整工具调用，无感。
  2. 纯工具轮全断：客户端不掐断，网关就一直排队换人，绝不自己先收场。
  3. 混合轮（正文已发 + 工具调用被断）：向同一成员唤醒重拨（正文递过去、
     思考不递）；重拨失败继续交给下一位，客户端只收到一份完整调用。
  4. 正常工具轮：不扣错、不多发，照常收尾。
  5. 上游只发 [DONE]（不带 finish_reason）：也算「说完了」，但要先校验
     参数是完整 JSON 才放行。
  6. 扣超过 8 秒：发 SSE 注释心跳，别让客户端读超时。
  7. Anthropic /v1/messages：工具调用翻成 tool_use，心跳同样生效。
  8. hold_tool_calls=false：退回老行为，半截 tool_calls 直接下发并报「被掰断」。
  9. 上游发了 finish/[DONE] 但参数是半截 JSON：校验不放行，丢掉唤醒一次；
     重拨也不行——纯工具轮和混合轮都换人接手。
 10. 一次请求只唤一次：闸门用掉后，换到的第二个成员不再唤醒。

跑法：python -I tests/测试_工具调用断流.py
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

UP_PORT = 18877
RT_PORT = 18876
KEY = "t0k"
fails = []
skips = []

# 上游收到的请求体，按模型名记最近一次（验证续写提示用）
seen = {}
seen_lock = threading.Lock()


# 每个模型被打了几次（验证唤醒次数、「一次请求只唤一次」）
hits = {}
hits_lock = threading.Lock()


def hit(name):
    return hits.get(name, 0)


def check(label, cond, extra=""):
    print(("ok   " if cond else "FAIL ") + label + (("  " + str(extra)) if extra else ""),
          flush=True)
    if not cond:
        fails.append(label)


def skip(label, why=""):
    print("skip " + label + (("  " + why) if why else ""), flush=True)
    skips.append(label)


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
    buf = []
    for d in frames_of(raw):
        for ch in d.get("choices") or []:
            piece = (ch.get("delta") or {}).get("content")
            if piece:
                buf.append(piece)
    return "".join(buf)


def tool_calls_of(raw):
    """把 OpenAI delta 里的 tool_calls 按 index 拼起来，返回 [(name, args)]。"""
    acc = {}
    for d in frames_of(raw):
        for ch in d.get("choices") or []:
            for tc in ((ch.get("delta") or {}).get("tool_calls") or []):
                i = tc.get("index", 0)
                slot = acc.setdefault(i, {"name": "", "args": ""})
                fn = tc.get("function") or {}
                if fn.get("name"):
                    slot["name"] += fn["name"]
                if fn.get("arguments"):
                    slot["args"] += fn["arguments"]
    return [(acc[i]["name"], acc[i]["args"]) for i in sorted(acc)]


def has_error_frame(raw):
    return bool([d for d in frames_of(raw) if d.get("error")])


class Up(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def _sse_open(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Connection", "close")
        self.end_headers()

    def _emit(self, delta, finish=None):
        d = {"id": "chatcmpl-x", "object": "chat.completion.chunk",
             "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}
        self.wfile.write(b"data: " + json.dumps(d, ensure_ascii=False).encode("utf-8") + b"\n\n")
        self.wfile.flush()

    def _tool_open(self, call_id="call_1", name="get_weather"):
        return {"tool_calls": [{"index": 0, "id": call_id, "type": "function",
                                "function": {"name": name, "arguments": ""}}]}

    def _tool_args(self, args):
        return {"tool_calls": [{"index": 0, "function": {"arguments": args}}]}

    def _hangup(self):
        self.close_connection = True
        try:
            self.connection.close()
        except Exception:
            pass

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(n) or b"{}")
        model = body.get("model") or ""
        name = model.split("/", 1)[-1]
        with seen_lock:
            seen[name] = body
            hits[name] = hits.get(name, 0) + 1

        # 发到一半直接掐断：工具名已出，参数只发了一半
        if name == "pt_cut":
            self._sse_open()
            self._emit(self._tool_open())
            self._emit(self._tool_args('{"city": "北'))
            self._hangup()
            return

        # 完整的工具调用
        if name == "pt_full":
            self._sse_open()
            self._emit(self._tool_open())
            self._emit(self._tool_args('{"city": "北京"}'))
            self._emit({}, "tool_calls")
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()
            return

        # 先出正文，再出工具调用并断在半截（混合轮）；唤醒重拨后照样断
        # （验证「重拨也不行就换人接手」）
        if name == "mix_cut":
            self._sse_open()
            if hit("mix_cut") == 1:
                self._emit({"content": "我来帮你查一下天气"})
            self._emit(self._tool_open())
            self._emit(self._tool_args('{"city"'))
            self._hangup()
            return


        # 只发 [DONE]，不发 finish_reason（很多上游这样）
        if name == "done_only":
            self._sse_open()
            self._emit(self._tool_open())
            self._emit(self._tool_args('{"city": "上海"}'))
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()
            return

        # 上游发了 finish/[DONE] 但参数是半截 JSON（纯工具轮）：校验必须不放行
        if name == "bad_args":
            self._sse_open()
            self._emit(self._tool_open())
            self._emit(self._tool_args('{"city": "北'))
            self._emit({}, "tool_calls")
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()
            return

        # 参数半截但正文已发（混合轮）：唤醒重拨后参数还是不全
        if name == "mix_bad":
            self._sse_open()
            if hit("mix_bad") == 1:
                self._emit({"content": "我来帮你查一下天气"})
            self._emit(self._tool_open())
            self._emit(self._tool_args('{"city": "北'))
            self._emit({}, "tool_calls")
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()
            return

        # 纯工具轮：第一回断，唤醒重拨给完整的（验证唤醒成功）
        if name == "pt_wake":
            self._sse_open()
            if hit("pt_wake") == 1:
                self._emit(self._tool_open())
                self._emit(self._tool_args('{"city": "北'))
                self._hangup()
            else:
                self._emit(self._tool_open())
                self._emit(self._tool_args('{"city": "杭州"}'))
                self._emit({}, "tool_calls")
                self.wfile.write(b"data: [DONE]\n\n")
                self.wfile.flush()
            return

        # 混合轮：第一回正文+工具被断，唤醒重拨只给完整工具调用（不复述正文）
        if name == "mix_wake":
            self._sse_open()
            if hit("mix_wake") == 1:
                self._emit({"content": "我来帮你查一下天气"})
                self._emit(self._tool_open())
                self._emit(self._tool_args('{"city"'))
                self._hangup()
            else:
                self._emit(self._tool_open())
                self._emit(self._tool_args('{"city": "杭州"}'))
                self._emit({}, "tool_calls")
                self.wfile.write(b"data: [DONE]\n\n")
                self.wfile.flush()
            return


        # 工具调用拖过 8 秒：每秒来一帧，逼出心跳
        if name == "slow_tool":
            self._sse_open()
            self._emit(self._tool_open())
            for piece in ['{', '"c', 'it', 'y"', ': ', '"', '杭', '州', '"', '}']:
                time.sleep(1.0)
                self._emit(self._tool_args(piece))
            self._emit({}, "tool_calls")
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()
            return

        # 工具名发完就没声了：参数一个字节不来。心跳必须按「时钟」发，
        # 而不是按「帧」发——帧驱动的实现在这里一声不响，客户端先超时。
        if name == "mute_tool":
            self._sse_open()
            self._emit(self._tool_open())
            time.sleep(20.0)
            self._emit(self._tool_args('{"city": "杭州"}'))
            self._emit({}, "tool_calls")
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()
            return



        # 一直断在工具调用上（用于验证「不自己停」）
        if name == "pt_cut2":
            self._sse_open()
            self._emit(self._tool_open())
            self._emit(self._tool_args('{"city"'))
            self._hangup()
            return

        # 一直断在工具调用上（t14 专用：别的节不碰它，进测试时不会带着冷却）
        if name == "pt_alone":
            self._sse_open()
            self._emit(self._tool_open())
            self._emit(self._tool_args('{"city"'))
            self._hangup()
            return

        # 一直断在工具调用上（t2 专用：t1 会把 pt_cut 打进 15s 冷却，t2 不碰它）
        if name == "q_cut":
            self._sse_open()
            self._emit(self._tool_open())
            self._emit(self._tool_args('{"city"'))
            self._hangup()
            return

        # 正常混合轮：正文拆成多块 + 完整工具调用——回归「放行时重发正文」。
        # 重复 bug 只在正文有多块时触发：首块跟响应头发走，后续块攒在 buf 里、
        # release 时被 begin_stream 再冲一遍。这里同时盯「正文完整不切断」。
        if name == "mix_full":
            self._sse_open()
            self._emit({"content": "我来"})
            self._emit({"content": "帮你查一下"})
            self._emit({"content": "北京天气"})
            self._emit(self._tool_open())
            self._emit(self._tool_args('{"city": "北京"}'))
            self._emit({}, "tool_calls")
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


tmp = os.path.join(tempfile.gettempdir(), "crt_toolcut")
shutil.rmtree(tmp, ignore_errors=True)
os.makedirs(tmp)
shutil.copy(os.path.join(ROOT, "chain_router.py"), os.path.join(tmp, "chain_router.py"))
shutil.copytree(os.path.join(ROOT, "router"), os.path.join(tmp, "router"),
                ignore=shutil.ignore_patterns("__pycache__"))

cfg = {
    "listen_port": RT_PORT, "listen_key": KEY, "max_concurrency": 8,
    "fail_threshold": 1, "demote_seconds": 2,
    "silent_timeout": 30, "plain_first_timeout": 30, "request_timeout": 40,
    "chain_timeout": 0, "chain_fuse": 1800,
    "retry_rounds": 0, "session_affinity": False,
    "inline_retry": 0, "continue_on_truncate": True, "hold_tool_calls": True,
    "providers": {"fake": {"base": "http://127.0.0.1:%d/v1" % UP_PORT, "key": "k"}},
    "chains": {
        "t1": ["fake/pt_cut", "fake/pt_full"],
        "t2": ["fake/q_cut", "fake/pt_cut2"],
        "t3": ["fake/mix_cut", "fake/pt_full"],
        "t4": ["fake/pt_full"],
        "t5": ["fake/done_only"],
        "t6": ["fake/slow_tool"],
        "t7": ["fake/pt_full"],
        "t8": ["fake/pt_cut"],
        "t9": ["fake/mute_tool"],

        "t10": ["fake/pt_wake"],
        "t11": ["fake/mix_wake"],
        "t12": ["fake/mix_bad", "fake/pt_full"],
        "t13": ["fake/bad_args", "fake/pt_full"],
        "t14": ["fake/pt_alone"],
        "t15": ["fake/mix_full"],
    },
    "default_chain": "t1",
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


def ask_stream(model, timeout=45):
    body = {"model": model, "stream": True,
            "messages": [{"role": "user", "content": "北京天气怎么样"}]}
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


def ask_anthropic(timeout=45):
    body = {"model": "t7", "max_tokens": 256, "stream": True,
            "messages": [{"role": "user", "content": "北京天气怎么样"}]}
    req = urllib.request.Request(
        "http://127.0.0.1:%d/v1/messages" % RT_PORT,
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json", "Authorization": "Bearer " + KEY,
                 "anthropic-version": "2023-06-01", "x-api-key": KEY})
    t0 = time.time()
    try:
        r = urllib.request.urlopen(req, timeout=timeout)
        data = r.read().decode("utf-8", "replace")
        return r.getcode(), data, time.time() - t0
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace"), time.time() - t0


def ask_stream_raw_timeout(model, timeout):
    """发请求但只读 timeout 秒，用来验证「网关不会自己收场」。
    返回 True 表示到点还没收完（说明它还在排队等着）。"""
    body = {"model": model, "stream": True,
            "messages": [{"role": "user", "content": "北京天气怎么样"}]}
    req = urllib.request.Request(
        "http://127.0.0.1:%d/v1/chat/completions" % RT_PORT,
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json", "Authorization": "Bearer " + KEY})
    try:
        urllib.request.urlopen(req, timeout=timeout).read()
        return False       # 居然读完了 → 自己收场了
    except socket.timeout:
        return True        # 到点还在等 → 没自己停
    except Exception:
        return True
def sniff_bytes(model, secs):
    """发一个流式请求，只收 secs 秒的网络字节，原样返回。

    用来分辨「网关发了东西」和「网关一声不响」：排队等成员时头都还没发，
    这时必须有话素不发，否则真正的 429/503 就再也发不出去了。"""
    body = {"model": model, "stream": True,
            "messages": [{"role": "user", "content": "北京天气怎么样"}]}
    raw = json.dumps(body).encode()
    s = socket.socket()
    s.settimeout(secs)
    try:
        s.connect(("127.0.0.1", RT_PORT))
        s.sendall(b"POST /v1/chat/completions HTTP/1.1\r\n"
                  b"Host: 127.0.0.1\r\n"
                  b"Content-Type: application/json\r\n"
                  b"Authorization: Bearer " + KEY.encode() + b"\r\n"
                  b"Content-Length: " + str(len(raw)).encode() + b"\r\n\r\n" + raw)
        got = b""
        end = time.time() + secs
        while time.time() < end:
            try:
                chunk = s.recv(4096)
            except socket.timeout:
                break
            except OSError:
                break
            if not chunk:
                break
            got += chunk
        return got
    finally:
        try:
            s.close()
        except OSError:
            pass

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


def last_row(group):
    hit = [r for r in rows() if r.get("group") == group]
    return hit[-1] if hit else {}


proc = start_router()
try:
    check("路由起来了", wait_port(RT_PORT))

    # ---- 1. 纯工具轮断流 → 换人重试，客户端无感 ----
    print("---- 纯工具轮：半截 tool_calls → 换人重试 ----")
    code, raw, secs = ask_stream("t1", timeout=20)
    tcs = tool_calls_of(raw)
    check("HTTP 正常", code == 200, code)
    check("拿到了一个完整工具调用", len(tcs) == 1 and tcs[0][0] == "get_weather", tcs)
    ok_json = True
    try:
        args = json.loads(tcs[0][1]) if tcs else None
    except Exception:
        ok_json = False
        args = None
    check("参数是能解析的完整 JSON（不是半截）", ok_json and args == {"city": "北京"}, tcs[0][1] if tcs else "")
    check("没把断流错误帧发给客户端", not has_error_frame(raw), raw[-200:])
    check("全程只有一个 [DONE]", raw.count("[DONE]") == 1, raw.count("[DONE]"))
    check("正常收尾（有 tool_calls 的 finish_reason）", any(
        (ch.get("finish_reason") or "") == "tool_calls"
        for d in frames_of(raw) for ch in (d.get("choices") or [])), raw[-160:])
    check("半截参数「北」没有漏给客户端", '"北"' not in raw or '"北京"' in raw, raw[:200])
    row = last_row("t1")
    check("行尾记成「成功（断流重试）」", row.get("result") == "成功（断流重试）", row.get("result"))

    check("第一个成员被唤醒重拨过一次（上游被打了两回）", hit("pt_cut") == 2, hit("pt_cut"))
    _msgs1 = (seen.get("pt_cut") or {}).get("messages") or []
    check("唤醒请求带了唤醒提示", any("工具调用没有完整发出" in str(m.get("content"))
          for m in _msgs1 if m.get("role") == "user"), _msgs1[-1:])
    check("纯工具轮唤醒没递正文（没有 assistant 消息）",
          not any(m.get("role") == "assistant" for m in _msgs1), [m.get("role") for m in _msgs1])

    # ---- 2. 全断：客户端不掐，网关自己不停 ----
    print("---- 纯工具轮全断：客户端不断 → 网关一直排队 ----")

    still_waiting = ask_stream_raw_timeout("t2", timeout=6)
    check("6 秒没收到完整响应（说明在排队等成员恢复，没自己判死）", still_waiting)
    time.sleep(0.5)   # 让客户端断开被主循环看到

    check("唤醒发生过（第一个成员上游至少被打两回）", hit("q_cut") >= 2, hit("q_cut"))
    _msgs2 = (seen.get("pt_cut2") or {}).get("messages") or []
    check("闸门用掉了：第二个成员不再唤醒",
          not any("工具调用没有完整发出" in str(m.get("content"))
                  for m in _msgs2 if m.get("role") == "user"), _msgs2)

    # ---- 3. 混合轮：正文已发 + 工具调用被断 → 唤醒重拨；重拨也不行 → 换人接手 ----
    print("---- 混合轮：正文后工具调用被断 → 唤醒重拨 → 重拨也不行就换人接手 ----")
    code3, raw3, secs3 = ask_stream("t3", timeout=25)
    check("HTTP 正常（响应头跟着正文早发出去了）", code3 == 200, code3)
    check("已发的正文还在", "我来帮你查一下天气" in text_of(raw3), repr(text_of(raw3)))
    tcs3 = tool_calls_of(raw3)
    check("只放行接手成员的完整调用", len(tcs3) == 1 and tcs3[0][0] == 'get_weather'
          and json.loads(tcs3[0][1]) == {"city": "北京"}, tcs3)
    check("接手成功不透传错误", not has_error_frame(raw3), raw3[-240:])
    check("全程只有一个 [DONE]", raw3.count("[DONE]") == 1, raw3.count("[DONE]"))
    _msgs3 = (seen.get("mix_cut") or {}).get("messages") or []
    check("唤醒请求带了唤醒提示", any("工具调用没有完整发出" in str(m.get("content"))
          for m in _msgs3 if m.get("role") == "user"), _msgs3[-1:])
    check("唤醒请求把已发正文递了过去（assistant 前缀）",
          any(m.get("role") == "assistant" and m.get("content") == "我来帮你查一下天气"
              for m in _msgs3), [m.get("role") for m in _msgs3])
    check("唤醒请求没递思考（没有 reasoning_content）",
          not any("reasoning_content" in m for m in _msgs3), _msgs3)
    check("混合轮重拨失败由下一位接手", (last_row("t3") or {}).get("result") == "成功（断流重试）",
          (last_row("t3") or {}).get("result"))

    # ---- 4. 正常工具轮：不扣错 ----
    print("---- 正常工具轮：不受影响 ----")
    code4, raw4, _ = ask_stream("t4", timeout=20)
    tcs4 = tool_calls_of(raw4)
    check("正常工具轮照常收尾", code4 == 200 and len(tcs4) == 1
          and raw4.rstrip().endswith("[DONE]"), (code4, tcs4))
    check("正常工具轮没有错误帧", not has_error_frame(raw4), raw4[-160:])
    row4 = last_row("t4")
    check("正常工具轮行尾就是「成功」", row4.get("result") == "成功", row4.get("result"))

    # ---- 14. 正常混合轮：正文多块 + 完整工具调用 → 正文恰好一次、不被切断 ----
    print("---- 正常混合轮：正文多块 + 完整工具调用 ----")
    code15, raw15, _ = ask_stream("t15", timeout=20)
    tcs15 = tool_calls_of(raw15)
    txt15 = text_of(raw15)
    check("混合轮 HTTP 正常", code15 == 200, code15)
    check("正文完整、没被切断", txt15 == "我来帮你查一下北京天气", repr(txt15))
    check("正文恰好一次（放行不重发）",
          txt15.count("帮你查一下") == 1 and txt15.count("北京天气") == 1, repr(txt15))
    check("拿到完整工具调用", len(tcs15) == 1 and tcs15[0][0] == "get_weather", tcs15)
    ok_json15 = True
    try:
        args15 = json.loads(tcs15[0][1]) if tcs15 else None
    except Exception:
        ok_json15 = False
        args15 = None
    check("工具参数完整可解析", ok_json15 and args15 == {"city": "北京"}, args15)
    check("没有错误帧", not has_error_frame(raw15), raw15[-160:])
    check("全程只有一个 [DONE]", raw15.count("[DONE]") == 1, raw15.count("[DONE]"))
    row15 = last_row("t15")
    check("正常混合轮行尾「成功」", row15.get("result") == "成功", row15.get("result"))

    # ---- 9. 纯工具轮唤醒成功：第一回断，重拨完整 ----
    print("---- 纯工具轮唤醒成功：第一回断 → 重拨完整 ----")
    code10, raw10, _ = ask_stream("t10", timeout=20)
    tcs10 = tool_calls_of(raw10)
    check("唤醒成功：客户端拿到完整工具调用", code10 == 200 and len(tcs10) == 1
          and tcs10[0][0] == "get_weather", (code10, tcs10))
    try:
        args10 = json.loads(tcs10[0][1]) if tcs10 else None
    except Exception:
        args10 = None
    check("重拨的参数完整可解析", args10 == {"city": "杭州"}, tcs10[0][1] if tcs10 else "")
    check("唤醒成功没有错误帧", not has_error_frame(raw10), raw10[-160:])
    check("全程只有一个 [DONE]", raw10.count("[DONE]") == 1, raw10.count("[DONE]"))
    check("只唤了一次（上游被打两回）", hit("pt_wake") == 2, hit("pt_wake"))
    _msgs10 = (seen.get("pt_wake") or {}).get("messages") or []
    check("唤醒请求带提示（纯工具轮没正文可递）",
          any("工具调用没有完整发出" in str(m.get("content"))
              for m in _msgs10 if m.get("role") == "user"), _msgs10[-1:])
    check("纯工具轮唤醒不递正文", not any(m.get("role") == "assistant" for m in _msgs10),
          [m.get("role") for m in _msgs10])
    row10 = last_row("t10")
    check("行尾记成「成功（工具唤醒）」", row10.get("result") == "成功（工具唤醒）", row10.get("result"))

    # ---- 10. 混合轮唤醒成功：正文只出现一次 ----
    print("---- 混合轮唤醒成功：正文只出现一次 ----")
    code11, raw11, _ = ask_stream("t11", timeout=20)
    tcs11 = tool_calls_of(raw11)
    check("混合轮唤醒成功：完整工具调用", len(tcs11) == 1 and tcs11[0][0] == "get_weather", tcs11)
    check("正文只出现一次（重拨不复述）",
          text_of(raw11).count("我来帮你查一下天气") == 1, repr(text_of(raw11)))
    check("全程没有错误帧", not has_error_frame(raw11), raw11[-160:])
    check("全程只有一个 [DONE]", raw11.count("[DONE]") == 1, raw11.count("[DONE]"))
    check("只唤了一次（上游被打两回）", hit("mix_wake") == 2, hit("mix_wake"))
    _msgs11 = (seen.get("mix_wake") or {}).get("messages") or []
    check("唤醒请求把已发正文递了过去",
          any(m.get("role") == "assistant" and m.get("content") == "我来帮你查一下天气"
              for m in _msgs11), [m.get("role") for m in _msgs11])
    row11 = last_row("t11")
    check("混合轮唤醒成功行尾「成功（工具唤醒）」", row11.get("result") == "成功（工具唤醒）",
          row11.get("result"))

    # ---- 11. 参数半截但上游说「说完了」：纯工具轮 → 唤醒也不行 → 换人 ----
    print("---- 参数半截上游却说完了：纯工具轮唤醒失败换人 ----")
    code13, raw13, _ = ask_stream("t13", timeout=25)
    tcs13 = tool_calls_of(raw13)
    check("换人重试拿到完整工具调用", len(tcs13) == 1 and tcs13[0][0] == "get_weather", tcs13)
    try:
        args13 = json.loads(tcs13[0][1]) if tcs13 else None
    except Exception:
        args13 = None
    check("换人拿到完整参数", args13 == {"city": "北京"}, tcs13[0][1] if tcs13 else "")
    check("半截参数没到客户端", '"北"' not in raw13 or '"北京"' in raw13, raw13[:200])
    check("全程没有错误帧", not has_error_frame(raw13), raw13[-160:])
    check("全程只有一个 [DONE]", raw13.count("[DONE]") == 1, raw13.count("[DONE]"))
    check("bad_args 被打两回（原请求 + 唤醒重拨）", hit("bad_args") == 2, hit("bad_args"))
    _msgs_pf = (seen.get("pt_full") or {}).get("messages") or []
    check("换到的人拿到的是原始请求（没有续写提示）",
          [m.get("role") for m in _msgs_pf] == ["user"], [m.get("role") for m in _msgs_pf])
    row13 = last_row("t13")
    check("行尾记成「成功（断流重试）」", row13.get("result") == "成功（断流重试）", row13.get("result"))

    # ---- 12. 参数半截但正文已发：混合轮 → 唤醒也不行 → 换人接手 ----
    print("---- 参数半截且正文已发：混合轮换人接手 ----")
    code12, raw12, _ = ask_stream("t12", timeout=25)
    check("HTTP 正常（响应头跟着正文早发出去了）", code12 == 200, code12)
    check("正文只出现一次", text_of(raw12).count("我来帮你查一下天气") == 1, repr(text_of(raw12)))
    tcs12 = tool_calls_of(raw12)
    check("只放行接手成员的完整调用", len(tcs12) == 1 and tcs12[0][0] == 'get_weather'
          and json.loads(tcs12[0][1]) == {"city": "北京"}, tcs12)
    check("接手成功不透传错误", not has_error_frame(raw12), raw12[-240:])
    check("全程只有一个 [DONE]", raw12.count("[DONE]") == 1, raw12.count("[DONE]"))
    check("只唤了一次（上游被打两回）", hit("mix_bad") == 2, hit("mix_bad"))
    row12 = last_row("t12")
    check("混合轮参数不完整由下一位接手", row12.get("result") == "成功（断流重试）", row12.get("result"))

    # ---- 13. 纯工具轮全断（单成员）：唤醒一次后老实排队，不套娃 ----
    print("---- 纯工具轮全断（单成员）：唤醒一次后排队 ----")
    _h14 = hit("pt_alone")
    still14 = ask_stream_raw_timeout("t14", timeout=1.5)
    check("1.5 秒后客户端还在等（网关没自己收场）", still14)
    check("只唤一次：上游命中恰好 +2（原请求 + 重拨）", hit("pt_alone") - _h14 == 2,
          hit("pt_alone") - _h14)
    time.sleep(0.5)   # 让客户端断开被主循环看到

    # ---- 5. 只发 [DONE]：也算说完了，扣住的帧要放出去 ----
    print("---- 只有 [DONE] 没有 finish_reason：扣住的帧照放 ----")
    code5, raw5, _ = ask_stream("t5", timeout=20)
    tcs5 = tool_calls_of(raw5)
    check("只发 [DONE] 也把工具调用完整放出来", code5 == 200 and len(tcs5) == 1
          and tcs5[0][0] == "get_weather", (code5, tcs5))
    try:
        args5 = json.loads(tcs5[0][1]) if tcs5 else None
    except Exception:
        args5 = None
    check("[DONE] 收尾的工具参数完整", args5 == {"city": "上海"}, tcs5[0][1] if tcs5 else "")
    check("[DONE] 收尾没有错误帧", not has_error_frame(raw5), raw5[-160:])

    # ---- 6. 心跳：扣超过 8 秒要发注释行 ----
    print("---- 扣超过 8 秒：发 SSE 注释心跳 ----")
    code6, raw6, secs6 = ask_stream("t6", timeout=30)
    tcs6 = tool_calls_of(raw6)
    check("慢工具调用最终也完整拿到", code6 == 200 and len(tcs6) == 1, (code6, tcs6))
    check("出现过 SSE 注释心跳", ": keep-alive" in raw6, "keep-alive count=%d" % raw6.count(": keep-alive"))
    check("耗时确实超过 8 秒", secs6 >= 8.0, round(secs6, 1))
    check("心跳期间没漏出半截参数", not has_error_frame(raw6), raw6[-160:])

    # ---- 6b. 心跳按「时钟」发：上游发完工具名就不出声 ----
    print("---- 扣住之后上游一声不响：心跳按时钟发 ----")
    code9, raw9, secs9 = ask_stream("t9", timeout=40)
    tcs9 = tool_calls_of(raw9)
    check("静默中也不漏半截参数", code9 == 200 and len(tcs9) == 1, (code9, tcs9))
    check("静默 20 秒里心跳不止一次（帧驱动实现会是 0）",
          raw9.count(": keep-alive") >= 2, "keep-alive count=%d" % raw9.count(": keep-alive"))
    check("静默中拿到的参数是完整的",
          tcs9 and json.loads(tcs9[0][1]) == {"city": "杭州"}, tcs9)

    # ---- 6d. 排队等成员时头还没发 → 一个字节也不许鸟（否则真 429/503 发不出去）----
    print("---- 成员全断后在排队：头未发时不许刷心跳 ----")
    got = sniff_bytes("t2", 12.0)
    check("12 秒排队期间没收到任何字节", got == b"", got[:120])


    # ---- 8. hold_tool_calls=false：退回老行为 ----
    print("---- hold_tool_calls=false：半截 tool_calls 直接下发并报被掐断 ----")
    cfg["hold_tool_calls"] = False
    with open(os.path.join(tmp, "config.json"), "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    proc.terminate()
    try:
        proc.wait(timeout=5)
    except Exception:
        proc.kill()
    proc = start_router()
    check("路由（关扣留）重新起来了", wait_port(RT_PORT))
    code8, raw8, _ = ask_stream("t8", timeout=20)
    check("关掉扣留：HTTP 仍是 200（头早发了）", code8 == 200, code8)
    check("关掉扣留：发了「工具调用被掐断」的错误帧",
          "掐断" in raw8 or "切断" in raw8 or "不完整" in raw8, raw8[-240:])
    check("关掉扣留：没有换人重试（只试了 pt_cut 一个成员）",
          (last_row("t8") or {}).get("result") != "成功（断流重试）", last_row("t8"))

    # ---- 7. Anthropic /v1/messages：工具调用翻成 tool_use ----
    print("---- Anthropic 入口：工具调用翻成 tool_use ----")
    code7, raw7, _ = ask_anthropic(timeout=25)
    if code7 == 501:
        skip("Anthropic 入口", "any-llm 未装")
    else:
        check("Anthropic HTTP 正常", code7 == 200, code7)
        ev_types = [d.get("type") for d in frames_of(raw7)]
        check("出现了 content_block_start（tool_use）",
              "content_block_start" in ev_types, ev_types[:8])
        tool_start = [d for d in frames_of(raw7)
                      if d.get("type") == "content_block_start"
                      and (d.get("content_block") or {}).get("type") == "tool_use"]
        check("content_block 是 tool_use", bool(tool_start),
              [d.get("content_block", {}).get("type") for d in frames_of(raw7)
               if d.get("type") == "content_block_start"])
        check("Anthropic 流正常收尾（有 message_stop）", "message_stop" in ev_types, ev_types[-4:])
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
print("PASS: 全部通过  FAIL: 0" + (("  SKIP: %d" % len(skips)) if skips else ""))
