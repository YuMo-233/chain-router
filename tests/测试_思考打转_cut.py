# -*- coding: utf-8 -*-
"""端到端：思考打转的切断、重试、手动兜底与口径（Item 518）。

假上游按模型名分行为：mloop 打转（发一段循环思考后挂住连接）、mslow 连上不发
任何字节（喂手动切断）、mhead 打转但思考分多帧下发（复现真实事故：首帧思考
已写进 SSE、headers_sent=True 才被切断）、good 干净作答。网关侧验六件事：
  1. 自动切断：打转成员被切断后同成员透明重试一次，重试成功客户端无感；
  2. 全员打转：客户端拿正常人类可读的失败口径，「思考陷入死循环」绝不出网；
  3. 手动切断：设置页「切断」按钮走的 /_live_cut 端点真能把挂住的调用切断；
  4. 历史剔脏：上一轮被打回的循环思考不再随历史发回上游；
  5. 开关与阈值：设置页关掉开关后打转照单全收；阈值改动能存能读、越界报错；
  6. 已发头打转：同一条 SSE 内先剔毒重试同成员，仍打转才给正常错误帧收场，
     切断的思考不进重试请求体。
"""
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
TMP = os.path.join(HERE, "_tmp_cut")
APP = os.path.join(HERE, "..")
sys.path.insert(0, APP)
import router.core as C
import router.loopguard as G

LOOP_PORT = 28901          # 假上游
RT_PORT = 28903            # 网关
URL = "http://127.0.0.1:%d/v1/chat/completions" % RT_PORT
ORIGIN = "http://127.0.0.1:%d" % RT_PORT
KEY = "t0k"
# 一段够长（≥MIN_UNIT）且能自我重复的思考文本：×3 过最小连续段，×4 过检查粒度。
BLOCK = "我们一步一步来：先确认输入的边界条件，再推导结论，然后核对每一个分支的可能性。"

MODE = {"mloop": "clean", "mslow": "silent", "mhead": "clean"}
HITS = {}
RECV = []
THINKS = []      # call() 收到的 reasoning 帧原文（验「已发头」形状用）
LOCK = threading.Lock()


class FakeUp(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def _sse_headers(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Connection", "close")
        self.end_headers()

    def _w(self, b):
        try:
            self.wfile.write(b)
            self.wfile.flush()
        except Exception:
            pass

    def do_POST(self):
        try:
            raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            try:
                body = json.loads(raw.decode("utf-8") or "{}")
            except Exception:
                body = {}
            model = str(body.get("model") or "")
            RECV.append({"model": model, "body": body})
            with LOCK:
                HITS[model] = HITS.get(model, 0) + 1
                n = HITS[model]
            mode = MODE.get(model, "clean")
            if model == "mslow":
                self._sse_headers()
                time.sleep(30)
                return
            self._sse_headers()
            if model == "mhead":
                # 打转但思考分四帧下发：首帧一写完客户端 headers 就发了，
                # 探测器到第四帧才命中——复现真实事故「已发头被切断」的形状。
                if mode == "always" or (mode == "once" and n == 1):
                    for _ in range(4):
                        self._w(sse(chunk(thinking=BLOCK)))
                        time.sleep(0.05)
                    time.sleep(20)
                    return
            if model.startswith("mloop"):
                if mode == "always" or (mode == "once" and n == 1):
                    self._w(sse(chunk(thinking=BLOCK * 4)))
                    time.sleep(20)
                    return
                if mode == "finish":
                    self._w(sse(chunk(thinking=BLOCK * 4)))
                    time.sleep(0.2)
            for f in (chunk("OK-"), chunk("ANSWER"), chunk(fr="stop")):
                self._w(sse(f))
            self._w(b"data: [DONE]\n\n")
        except Exception:
            pass


def sse(obj):
    return ("data: " + json.dumps(obj, ensure_ascii=False) + "\n\n").encode("utf-8")


def chunk(content=None, fr=None, thinking=None):
    delta = {}
    if thinking is not None:
        delta["reasoning_content"] = thinking
    if content is not None:
        delta["content"] = content
    return {"id": "x", "object": "chat.completion.chunk", "model": "m",
            "choices": [{"index": 0, "delta": delta, "finish_reason": fr}]}


def run_router():
    shutil.rmtree(TMP, ignore_errors=True)
    os.makedirs(TMP)
    for f in ("chain_router.py",):
        shutil.copy(os.path.join(APP, f), os.path.join(TMP, f))
    shutil.copytree(os.path.join(APP, "router"), os.path.join(TMP, "router"))
    cfg = {
        "listen_port": RT_PORT, "listen_key": KEY, "open_browser": False,
        "providers": {
            "p1": {"base": "http://127.0.0.1:%d/v1" % LOOP_PORT, "key": "x", "label": "p1"},
            "g2": {"base": "http://127.0.0.1:%d/v1" % LOOP_PORT, "key": "x", "label": "g2"},
        },
        "chains": {"pair": ["p1/mloop", "g2/good"],
                   "twobad": ["p1/mloop", "g2/mloop"],
                   "slow": ["p1/mslow"],
                   "guardoff": ["p1/mloop2"],
                   "headloop": ["p1/mhead"],
                   "headbad": ["p1/mhead"]},
        "chain_fuse": 30, "request_timeout": 60, "silent_timeout": 20,
        "plain_first_timeout": 15, "fail_threshold": 99, "max_concurrency": 4,
        "session_affinity": False,
    }
    with open(os.path.join(TMP, "config.json"), "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False)
    log = open(os.path.join(TMP, "server.log"), "w", encoding="utf-8")
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1")
    p = subprocess.Popen([sys.executable, "-X", "utf8",
                          os.path.join(TMP, "chain_router.py"), "--no-browser"],
                         cwd=TMP, stdout=log, stderr=subprocess.STDOUT, env=env)
    for _ in range(80):
        try:
            urllib.request.urlopen(URL, timeout=1)
            break
        except urllib.error.HTTPError:
            break
        except Exception:
            time.sleep(0.25)
    time.sleep(1.0)
    return p


def call(group, extra=None):
    """发一条流式请求。返回 (状态码, 正文, 流内错误, 错误口径)。"""
    body = {"model": group, "stream": True, "max_tokens": 200,
            "messages": [{"role": "user", "content": "hi"}]}
    if extra:
        body.update(extra)
    req = urllib.request.Request(URL, data=json.dumps(body).encode("utf-8"),
                                 headers={"Content-Type": "application/json",
                                          "Authorization": "Bearer " + KEY})
    try:
        with urllib.request.urlopen(req, timeout=90) as r:
            content, errs = [], []
            for raw in r:
                s = raw.decode("utf-8", "ignore").strip()
                if not s.startswith("data:"):
                    continue
                p = s[5:].strip()
                if p == "[DONE]":
                    break
                try:
                    o = json.loads(p)
                except Exception:
                    continue
                if o.get("error"):
                    errs.append(o["error"])
                    continue
                d = ((o.get("choices") or [{}])[0] or {}).get("delta") or {}
                if isinstance(d.get("content"), str):
                    content.append(d["content"])
                for k in ("reasoning_content", "reasoning"):
                    t = d.get(k)
                    if isinstance(t, str):
                        THINKS.append(t)
            return 200, "".join(content), errs, ""
    except urllib.error.HTTPError as e:
        try:
            d = json.loads(e.read().decode("utf-8", "ignore") or "{}")
        except Exception:
            d = {}
        return e.code, "", [], str((d.get("error") or {}).get("message") or "")


def admin_get(path):
    req = urllib.request.Request("http://127.0.0.1:%d%s" % (RT_PORT, path),
                                 headers={"Origin": ORIGIN})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return json.loads(r.read().decode("utf-8") or "{}")
    except Exception:
        return None


def save_cfg(extra):
    """设置页同款保存链路：先 GET 全量配置，改几个字段再 POST 回去。"""
    d = admin_get("/_config") or {}
    cfg = dict(d.get("config") or {})
    cfg.update(extra)
    cfg["_version"] = d.get("version") or ""
    return admin_post("/_config", cfg)


def admin_post(path, obj):
    req = urllib.request.Request(
        "http://127.0.0.1:%d%s" % (RT_PORT, path),
        data=json.dumps(obj).encode("utf-8"),
        headers={"Content-Type": "application/json", "Origin": ORIGIN},
        method="POST")
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return json.loads(r.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as e:
        try:
            return json.loads(e.read().decode("utf-8") or "{}")
        except Exception:
            return {"ok": False, "errors": ["HTTP %d" % e.code]}
    except Exception as e:
        return {"ok": False, "errors": [str(e)]}


CHECKS = [0, 0]


def check(name, ok, extra=""):
    CHECKS[0 if ok else 1] += 1
    print(("  ok  " if ok else "  FAIL ") + name + ("" if ok else "   -> %s" % (extra,)))


def main():
    G.state.RUNTIME_DIR = os.path.join(TMP, "runtime")
    G._DIRTY.clear()
    G._DIRTY_LOADED = False
    up = ThreadingHTTPServer(("127.0.0.1", LOOP_PORT), FakeUp)
    threading.Thread(target=up.serve_forever, daemon=True).start()
    rt = run_router()
    try:
        # ---------- 1. 自动切断：同成员透明重试一次 ----------
        MODE["mloop"] = "once"
        HITS.clear()
        RECV.clear()
        st, content, errs, msg = call("pair")
        check("打转被切断后同成员重试成功，客户端拿到正常答案",
              st == 200 and content == "OK-ANSWER", (st, content, msg))
        check("流内没有错误帧", not errs, errs)
        check("打转成员上游被打两次（一次切断一次重试）",
              HITS.get("mloop") == 2, HITS)
        check("干净成员一次都没用上", "good" not in HITS, HITS)
        check("循环思考记入脏档", os.path.exists(
              os.path.join(TMP, "runtime", "loop_dirty.json")))
        check("脏档里是指纹而不是原文",
              G.is_dirty_text(BLOCK * 4) and BLOCK not in open(
                  os.path.join(TMP, "runtime", "loop_dirty.json"),
                  encoding="utf-8").read())
        # ---------- 2. 全员打转：给明确口径 ----------
        MODE["mloop"] = "always"
        HITS.clear()
        st, content, errs, msg = call("twobad")
        check("全员打转：客户端拿到 503", st == 503, (st, msg))
        check("全员打转：口径是正常失败人话，「思考死循环」绝不出网",
              msg != C.REASONING_LOOP_TEXT and "死循环" not in msg
              and "没能给出可用回答" in msg, msg)
        check("每个成员都在同成员重试过一次（共 4 次上游调用）",
              HITS.get("mloop") == 4, HITS)
        # ---------- 3. 手动切断：/_live_cut 端点 ----------
        HITS.clear()
        result = []
        th = threading.Thread(
            target=lambda: result.append(call("slow")), daemon=True)
        th.start()
        rid = None
        deadline = time.time() + 10
        while time.time() < deadline and not rid:
            d = admin_get("/_live")
            for row in (d or {}).get("live") or []:
                if row.get("id"):
                    rid = row["id"]
                    break
            if not rid:
                time.sleep(0.2)
        check("挂住的调用出现在「进行中的调用」里", bool(rid), rid)
        bad = admin_post("/_live_cut", {"id": "不存在的id"})
        check("切不存在的 id 返回失败而不是报错",
              bool(bad) and bad.get("ok") is False, bad)
        if rid:
            r = admin_post("/_live_cut", {"id": rid})
            check("/_live_cut 返回成功", bool(r and r.get("ok")), r)
        th.join(timeout=30)
        st, content, errs, msg = result[-1] if result else (0, "", [], "")
        check("手动切断后客户端拿到 503", st == 503, (st, msg))
        check("手动切断口径是「被手动切断」",
              msg == G.MANUAL_CUT_TEXT, msg)
        # ---------- 4. 历史剔脏：循环思考不再发回上游 ----------
        MODE["mloop"] = "clean"
        HITS.clear()
        RECV.clear()
        st, content, errs, msg = call("pair", {
            "tools": [{"type": "function",
                       "function": {"name": "f", "parameters": {}}}],
            "messages": [{"role": "user", "content": "hi"},
                         {"role": "assistant", "content": "OK",
                          "reasoning_content": BLOCK * 4},
                         {"role": "user", "content": "go"}]})
        check("带脏历史的请求正常成功", st == 200 and content == "OK-ANSWER",
              (st, content, msg))
        rec = RECV[-1]["body"] if RECV else {}
        am = [m for m in rec.get("messages", [])
              if m.get("role") == "assistant"]
        check("上游收到的历史里脏思考已被剔掉",
              bool(am) and "reasoning_content" not in am[0], am)
        check("脏消息本身还在（只剔思考不删轮次）",
              bool(am) and am[0].get("content") == "OK", am)
        # ---------- 5. 开关关掉：打转照单全收 ----------
        r = save_cfg({"loop_guard": False})
        check("/_config 能关掉打转防范开关", bool(r and r.get("ok")), r)
        # 用独立成员：前面的打转切断把 mloop 记进了冷却，别干扰本用例
        MODE["mloop2"] = "finish"
        HITS.clear()
        st, content, errs, msg = call("guardoff")
        check("开关关掉后：循环思考不被切断，请求正常完成",
              st == 200 and content == "OK-ANSWER", (st, content, msg))
        check("开关关掉后：上游只被打一次",
              HITS.get("mloop2") == 1, HITS)
        # ---------- 6. 阈值保存链路 ----------
        r = save_cfg({"loop_repeat_threshold": 5})
        check("阈值 5 能保存", bool(r and r.get("ok")), r)
        d = admin_get("/_config") or {}
        check("/_config 能读回阈值 5",
              (d.get("config") or {}).get("loop_repeat_threshold") == 5,
              (d.get("config") or {}).get("loop_repeat_threshold"))
        r = save_cfg({"loop_repeat_threshold": 99})
        errs = (r or {}).get("errors") or []
        check("阈值越界被拒（中文报错）",
              bool(r) and not r.get("ok") and any("阈值" in e for e in errs), r)
        # ---------- 7. 已发头（思考帧已下发）打转：同 SSE 继续，绝不泄漏 ----------
        # 测试 5/6 把开关关了、阈值改成 5：先恢复默认（开 + 阈值 3，
        # BLOCK×4 = 重复 4 次刚过阈值），否则探测器不工作。
        save_cfg({"loop_guard": True, "loop_repeat_threshold": 3})
        MODE["mhead"] = "once"
        HITS.clear()
        RECV.clear()
        THINKS.clear()
        st, content, errs, msg = call("headloop")
        check("已发头打转：同成员剔毒重试后客户端拿到正常答案",
              st == 200 and content == "OK-ANSWER" and not errs,
              (st, content, errs))
        check("已发头打转：打转思考确实先发过了（headers_sent 形状成立）",
              any(BLOCK in t for t in THINKS), THINKS[:3])
        check("已发头打转：打转成员被切断后同成员重试（上游打两次）",
              HITS.get("mhead") == 2, HITS)
        check("重试请求体里没有拼回被切断的循环思考",
              RECV and all(BLOCK not in json.dumps(e.get("body") or {},
                                                  ensure_ascii=False) for e in RECV),
              len(RECV))
        MODE["mhead"] = "always"
        HITS.clear()
        RECV.clear()
        THINKS.clear()
        st, content, errs, msg = call("headbad")
        check("已发头全员打转：同一条流内给正常错误帧收场，不抛 503",
              st == 200 and bool(errs), (st, errs))
        emsg = ((errs[0].get("message") if errs else "") or "")
        check("已发头全员打转：错误帧口径是人话，无死循环文案",
              emsg != C.REASONING_LOOP_TEXT and "死循环" not in emsg
              and "没能给出可用回答" in emsg, emsg)
        check("已发头全员打转：每成员同成员重试过一次（共 2 次上游调用）",
              HITS.get("mhead") == 2, HITS)
    finally:
        rt.terminate()
        try:
            rt.wait(timeout=5)
        except Exception:
            rt.kill()
        up.shutdown()
    print("通过 %d 项，失败 %d 项" % tuple(CHECKS))
    return 0 if CHECKS[1] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
