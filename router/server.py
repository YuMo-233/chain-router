"""server：HTTP Handler（全部端点 + chat 链路）、Server、模型列举、
pin 管理、main 入口。"""
import gc
import hashlib
import http.client
import json
import math
import os
import re
import secrets
import shutil
import socket
import subprocess
import tempfile
import sys
import threading
import time
import uuid
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unicodedata import east_asian_width

from .state import *
from . import state
from .core import *
from .thinking import *
from . import thinking_shape
from . import loopguard
from .recovery import StreamRecovery, TextReplay, ToolBatch
from .stream_trace import StreamTrace, transport_failure
from .thinking import _tag_prefix_len, _tag_prefix_len_any, strip_injected_blocks_from_history
from .tool_markup import MARKUP_INDEX_BASE, MarkupFilter, as_tool_calls, repair_message
from . import anthropic_compat
from .memory_guard import memory_pressure
from .health import *
from . import health        # 存并发自学值那个函数是下划线开头的，import * 带不出来
from .speed import *
from .config import *
from .page import *
from . import members      # 成员快照：完整历史 = 全局记录 ∪ 快照，按 id 去重
from . import sessions     # 会话指纹：调用记录里「这条属于哪个会话」，内容自算不靠代理
from . import rawlog       # 原始回复：上游回复处理前的原样快照，按调用 id 单独存（Item 517）


def _declared_tool_names(body):
    """请求里声明过的工具名（标记修复的白名单）。

    没有声明的工具就一个都不认——“改装”必须严：宁可漏修一次，也不能凭空
    造一个客户端没定义过的工具调用出去。Anthropic 入口的 body 早就转成
    OpenAI 形状了，这里不用分协议。
    """
    out = []
    if not isinstance(body, dict):
        return out
    for t in (body.get("tools") or []):
        if not isinstance(t, dict):
            continue
        fn = t.get("function")
        nm = fn.get("name") if isinstance(fn, dict) else t.get("name")
        if isinstance(nm, str) and nm.strip():
            out.append(nm.strip())
    for f in (body.get("functions") or []):
        if isinstance(f, dict) and isinstance(f.get("name"), str) and f["name"].strip():
            out.append(f["name"].strip())
    return out


# 进程身份：每次启动生成一个一次性标识。/healthz 把它交出去，重启脚本靠「boot 变了、
# pid 也变了」确认新实例真的起来了——只看端口有人监听，分不清是新起的还是没死的旧实例。
BOOT = uuid.uuid4().hex[:12]
STARTED_AT = int(time.time())
_VERSION = None


def version_tag():
    """版本标识：优先 git rev-parse --short HEAD；取不到就用 router/__init__.py 的 mtime。

    算一次就缓存：/healthz 会被重启脚本按 0.25 秒一次地轮询，不能每次都起子进程。
    """
    global _VERSION
    if _VERSION is None:
        _VERSION = _read_version()
    return _VERSION


def _read_version():
    try:
        out = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=APP_ROOT,
                             capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        out = None                      # 没装 git / 不是仓库：走下面的 mtime 兜底口径
    if out is not None and out.returncode == 0 and out.stdout.strip():
        return out.stdout.strip()
    mtime = os.path.getmtime(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                          "__init__.py"))
    return "mtime:%d" % int(mtime)


def live_view(rec):
    """把内部进行中记录翻成页面展示行（字段口径对齐 state_json 的 logs 行）。"""
    return {
        "id": rec.get("id") or "",
        "started_ms": int((rec.get("start") or 0) * 1000),
        "group": rec.get("group") or "",
        "ask": ask_view(rec.get("ask")),
        "member": display_member(rec.get("member") or ""),
        "sess": rec.get("sess") or "",
        "semoji": sessions.emoji_of(rec.get("sess")),
        "stream": bool(rec.get("stream")),
        "phase": rec.get("phase") or "waiting",
        "tries": int(rec.get("tries") or 0),
        "est_tok": int(rec.get("est_tok") or 0),
        # attempts 是 chat 线程正在追加的同一个 list：拷一份再遍历，
        # 免得跨线程迭代时抛 "list changed size during iteration"
        "attempts": [{"member": display_member(a.get("member") or ""),
                      **{k: v for k, v in a.items() if k != "member"}}
                     for a in list(rec.get("attempts") or [])],
    }


def live_view_rows():
    return [live_view(r) for r in live_rows()]


def set_pin(group, member, minutes):
    """把某个成员临时提到最前。minutes<=0 表示取消。"""
    with PINS_LOCK:
        if not member or minutes <= 0:
            PINS.pop(group, None)
            until = 0.0
        else:
            until = time.time() + max(1, minutes) * 60
            PINS[group] = {"member": member, "until": until}
    RUNTIME_STATE_DIRTY.set()      # 置顶是运行状态，落盘线程会把它存下来
    return until


def pins_snapshot():
    """给页面看的置顶表。active 表示这条置顶现在是否真的起作用：
    成员被删、被停用之后，置顶还留在内存里但已经匹配不上，页面要能说清楚。"""
    now = time.time()
    with PINS_LOCK:
        for g in [g for g, p in PINS.items() if p["until"] <= now]:
            PINS.pop(g, None)
        snap = {g: {"member": p["member"], "left": left_seconds(p["until"] - now)}
                for g, p in PINS.items()}
    chains = CONFIG.get("chains") or {}
    # 成员串是 pid 前缀：出口翻成显示名（active 判断仍按 pid 串做）
    for g, p in snap.items():
        ms = chains.get(g) or []
        p["active"] = p["member"] in ms and p["member"] not in disabled_of(CONFIG, g)
        if not p["active"]:
            p["why"] = "这个成员已停用" if p["member"] in ms else "这个成员已不在组里"
        p["member"] = display_member(p["member"])
    return snap


def apply_pin(group, members):
    """置顶只改这一次请求的尝试顺序，不动配置文件，也不动别组。"""
    now = time.time()
    with PINS_LOCK:
        p = PINS.get(group)
        if not p:
            return members
        if p["until"] <= now:
            PINS.pop(group, None)
            return members
        m = p["member"]
    if m in members:
        return [m] + [x for x in members if x != m]
    return members


def migrate_member_keys(old_cfg, new_cfg):
    """
    供应商改名后，测速记录（SPEED）和健康记录（HEALTH）的键还挂在旧成员名上，
    save_speed 会按"在组里"过滤掉旧键——不搬的话读数清零、健康从零开始重算。
    按「模型名相同、只是前缀换了」来认：恰好一对一才迁移，认不出就留在原地。
    """
    old_m = {m for ms in (old_cfg.get("chains") or {}).values() for m in ms}
    new_m = {m for ms in (new_cfg.get("chains") or {}).values() for m in ms}
    mapping = {}
    used = set()
    for nm in new_m - old_m:
        prov, _, model = nm.partition("/")
        cands = [om for om in old_m - new_m
                 if om.partition("/")[2] == model
                 and om.partition("/")[0] != prov
                 and om not in used]
        if len(cands) == 1:
            mapping[cands[0]] = nm
            used.add(cands[0])
    if not mapping:
        return
    moved = False
    with SPEED_LOCK:
        for om, nm in mapping.items():
            if om in SPEED:
                SPEED[nm] = SPEED.pop(om)
                moved = True
    if moved:
        try:
            save_speed()
        except Exception:
            pass
    with HEALTH.lock:
        for om, nm in mapping.items():
            if om in HEALTH.state:
                HEALTH.state[nm] = HEALTH.state.pop(om)
    concur_moved = False
    with CONCUR_LOCK:
        for om, nm in mapping.items():
            if om in CONCUR:
                CONCUR[nm] = CONCUR.pop(om)
                concur_moved = True
    if concur_moved:
        try:
            health.save_concur()      # 下划线开头的不会被 import * 带出来
        except Exception:
            pass
    for om, nm in mapping.items():
        log("成员改名 %s → %s，测速/健康/并发记录已跟着搬" % (om, nm))


def group_concur(rows):
    """组的并发汇总（只给页面显示，不改请求循环、不做组级限流）。

    rows 是 state_json 已经算好的成员行，里面的 concur 直接拿来用，不重算一遍。
    停用、以及正在冷却/暂让（left>0，含红色「冷却」与黄色「暂让/避让」）的成员都不算——
    它们此刻一个请求都不接，算进上限只会让「总并发上限」虚高。
    只降权排队尾（demote>0 而 left==0）的成员照旧计入：排队尾也是队里，还能接请求。
    一个要算的成员都没有时就是空的 0/False/0。
    """
    cap = 0
    unlimited = False
    inflight = 0
    for r in rows or []:
        if r.get("disabled") or int(r.get("left") or 0) > 0:
            continue        # 停用/冷却/暂让的成员此刻不接请求，不计入组并发
        cc = r.get("concur") or {}
        inflight += int(cc.get("inflight") or 0)
        c = int(cc.get("cap") or 0)
        if c <= 0:
            unlimited = True      # 有不限成员，组的"上限"这个概念就不成立了
        else:
            cap += c
    return {"cap": cap, "unlimited": unlimited, "inflight": inflight}


# 写响应时代表「客户端已经走了」的一组异常。除了明显的 BrokenPipe/Reset，
# 还必须包含 socket.timeout：慢消费者把发送缓冲写满时，到点抛的是 socket.timeout，
# 这是「对面不读了」而不是「上游超时」，不能让它穿到上游错误分类里去冤枉好成员。
_WRITE_GONE = (BrokenPipeError, ConnectionResetError, ConnectionAbortedError,
               socket.timeout, TimeoutError, OSError)

TOOL_HEARTBEAT_DELAY = 8.0
HEARTBEAT_INTERVAL = 5.0


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "chain-router/1.2"

    def setup(self):
        super().setup()
        self._response_lock = threading.RLock()

        self._response_started = False

    def handle_one_request(self):
        # Handler 会随 keep-alive 跨请求复用，每条请求都重新判断是否已开口。
        self._response_started = False
        return super().handle_one_request()

    def flush_headers(self):
        # 真正要往 socket 刷响应头了才算“已开口”。send_response 只是先在内存
        # 里排状态行，如果这时 MemoryError，还没给客户端任何字节，重试是安全的。
        self._response_started = True
        return super().flush_headers()

    def handle(self):
        # 客户端休眠、强杀、拔网线，都会留下半开连接。一个连接一个线程，
        # 没有读超时的话这些线程会永远卡在 readline 上，跑几天就攒一堆。
        try:
            self.connection.settimeout(180)
        except Exception:
            pass
        try:
            super().handle()
        except (socket.timeout, TimeoutError):
            self.close_connection = True
        except (ConnectionError, OSError):
            self.close_connection = True
        except ClientGone:
            # 管理端点（状态页轮询等）写响应时客户端断开也会抛这个：
            # 不接住的话一路穿到 socketserver，每次断开刷一屏 traceback
            self.close_connection = True

        except MemoryError:
            # chat 的内部恢复已经兜过一轮；走到这里是最后的进程保命网。
            # 不把内存压力变成一种新客户端错误，也不再尝试分配响应对象。

            self.close_connection = True
            self.body_raw = b""
            self._stream_trace = None
            gc.collect()
    def log_message(self, fmt, *args):
        pass

    def write(self, data, *, comment=False):
        # Anthropic 客户端的流式响应：先把 OpenAI SSE 帧翻成 Anthropic 事件，
        # 再写出去。translater 收到 [DONE] 时会自己补 message_delta + message_stop。
        tr = getattr(self, "_anthropic_translator", None)
        trace = getattr(self, '_stream_trace', None) if not comment else None
        if tr is not None and data and not comment:
            if trace is not None:
                trace.output('before_client_translation', data)
            data = tr.feed(data)
        try:
            with self._response_lock:
                self.wfile.write(data)
                self.wfile.flush()
        except _WRITE_GONE as exc:
            if trace is not None:
                trace.event('downstream', 'write_error', cause=transport_failure(exc))
            self.close_connection = True
            raise ClientGone()
        if trace is not None:
            trace.output('downstream', data)

    def client_gone(self, trust_half_close=True):
        """
        等待间隙里客户端是不是已经走了。写响应能发现断线，但「等 5 秒再回头」
        这段没有任何 IO，agent 掐断后我们还在后台一轮轮敲上游、改健康状态——
        页面上就看到成员自己左右跳。这里用 MSG_PEEK 看一眼，不吞掉客户端数据：
        peek 到空字节 = 对面已经关闭；有数据 = 还连着（可能是流水线下一个请求）。

        trust_half_close=False 用于「还没给客户端发过任何东西」的时刻：客户端
        发完请求只关写端（shutdown(SHUT_WR)）但仍等响应，是合法写法，peek 到空
        不等于它走了。这种情况下别据此中止——真走了的话，第一次 write 会抛
        BrokenPipe，同样会收手，代价只有一个字节。
        """
        try:
            import select
            r, _, _ = select.select([self.connection], [], [], 0)
            if not r:
                return False
            if self.connection.recv(1, socket.MSG_PEEK) != b"":
                return False
            return trust_half_close
        except (BlockingIOError, socket.timeout):
            return False
        except (OSError, ConnectionError):
            return True

    def send_bytes(self, code, ctype, raw, close=False, headers=None):
        try:
            # /v1 是给网页客户端（LobeChat、Open WebUI）用的，必须让浏览器读得到响应。
            # 管理接口不走这里做 CORS —— 它们只允许同源，见 same_origin_ok。
            if self.path.startswith("/v1/"):
                headers = dict(headers or {})
                headers.setdefault("Access-Control-Allow-Origin", "*")
                headers.setdefault("Access-Control-Expose-Headers",
                                   "x-router-used, x-router-tries, x-router-chain, "
                                   "x-router-request-id, x-router-error-kind, Retry-After")
                trace = getattr(self, '_stream_trace', None)
                if trace is not None:
                    headers['x-router-request-id'] = trace.request_id
                    trace.event('downstream', 'http_status', status=code)
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(raw)))
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            if close:
                self.send_header("Connection", "close")
                self.close_connection = True
            self.end_headers()
            self.wfile.write(raw)
        except _WRITE_GONE:
            self.close_connection = True
            raise ClientGone()

    def send_json(self, code, obj, headers=None, etag=False):
        """etag=True 时自动算内容哈希，并在 If-None-Match 匹配时返回 304。
        etag 用 W/ 弱标签（RFC 7232 §2.3.2），内容哈希前 12 位足够区分。
        算哈希和发响应体共用同一份字节，不重复序列化。"""
        if etag and isinstance(obj, dict):
            content = json.dumps(obj, sort_keys=True, ensure_ascii=False).encode("utf-8")
            try:
                # FIPS 环境下 md5 默认被禁，显式声明这是非安全用途的摘要
                h = 'W/"' + hashlib.md5(content, usedforsecurity=False).hexdigest()[:12] + '"'
            except TypeError:      # Python <3.9 不认这个关键字
                h = 'W/"' + hashlib.md5(content).hexdigest()[:12] + '"'
            inm = self.headers.get("If-None-Match", "")
            if inm == h:
                self.send_response(304)
                self.send_header("ETag", h)
                # 304 也要带上 200 时会给的缓存头（RFC 7232 §4.1）
                self.send_header("Cache-Control", "no-cache")
                self.end_headers()
                return
            headers = dict(headers or {})
            headers["ETag"] = h
            headers.setdefault("Cache-Control", "no-cache")
            self.send_bytes(code, "application/json; charset=utf-8", content, headers=headers)
            return
        if getattr(self, "_anthropic_mode", False):
            try:
                obj = anthropic_compat.openai_to_anthropic_response(obj)
            except Exception:
                # 转换失败时退化处理：至少把错误结构改成 Anthropic 的样子，
                # 别让客户端解析炸掉
                if isinstance(obj, dict) and "error" in obj:
                    obj = anthropic_compat.error_to_anthropic(obj)
            self.send_bytes(code, "application/json; charset=utf-8",
                            json.dumps(obj, ensure_ascii=False).encode("utf-8"),
                            headers=headers)
            return
        self.send_bytes(code, "application/json; charset=utf-8",
                        json.dumps(obj, ensure_ascii=False).encode("utf-8"), headers=headers)

    def trace_headers(self, member):
        """
        告诉调用方"这次真正是谁答的、一共试了几个"。
        加在响应头里，不改 body，所以对任何 OpenAI 客户端都无副作用。
        抓包或者在客户端日志里能看到，排查时不用翻服务端控制台。
        """
        from urllib.parse import quote
        return {
            # 客户端看到的是显示名（供应商名字/模型），不漏内部 pid
            "x-router-used": quote(display_member(member), safe="/:@"),
            "x-router-tries": str(getattr(self, "tries_member", 0) or 1),
            "x-router-chain": quote(getattr(self, "group", ""), safe=""),
        }

    def budget(self):
        """留给"当前这一个成员"的秒数 = 整组总预算 - 已经花掉的。
        只认 hard_deadline：保险丝不是"预算"，它不该压缩成员自己的耐心值。"""
        cfg = self.cfg or CONFIG
        total = float(cfg.get("chain_timeout") or 0)
        if total <= 0:
            return None
        left = getattr(self, "hard_deadline", 0) - time.time()
        return max(3.0, left) if left > 0 else 3.0

    def fail(self, code, msg, tried=None, extra=None, kind=""):
        # msg 是调用方给的最终人话：上游原文已在入口归一化成固定文案，网关
        # 自组的句子（"组 X 全在冷却""只接受本机页面发起的请求"）本就是人话，
        # 不能在这里再按类别归一化一次，否则把"等多久/要改什么"全兜底成一句
        # "上游返回错误"，既有错误口径会被打掉。
        # 客户端只拿最终结论。逐条中间原因（每个成员怎么失败的）是网关内部的账，
        # 进日志与调用记录，不写进错误正文——否则客户端看到的是中间过程而不是
        # 最终结果，在其实还能重试时就提前停摆空转。
        if tried:
            log("终局失败 %s（逐成员原因：%s）" % (msg, "；".join(clean_tried(tried))))
        text = msg
        etype = KIND_TO_TYPE.get(kind or "", "upstream_error")
        # 关键：给客户端一个它认识的形状。
        # 客户端把错误染成红字、决定要不要退避，看的是状态码 + error.type 这个
        # 枚举，不是正文里写了什么。这里替上游把"一团乱麻的文本"翻译成标准枚举。
        if kind:
            code = KIND_TO_CODE.get(kind, code)
        body = {"error": {"message": text, "type": etype,
                          "code": etype if etype != "upstream_error" else None}}
        headers = {"x-router-error-kind": kind or "upstream"}
        # 归一化后的 message 拿不到上游原文，排查时单独放一个头，拿不到就不加，
        # 截断 200 字符避免把响应撑爆。
        up_reason = getattr(self, "last_upstream_reason", "") or ""
        if up_reason:
            headers["x-router-upstream-reason"] = up_reason[:200]
        # 失败时也告诉客户端"试了谁、试了几个"：以前只有成功响应带这些头，
        # 出问题时反而看不到，等于最需要的时候没有。
        if getattr(self, "tries", 0):
            headers.update(self.trace_headers(getattr(self, "last_member", "") or ""))
        if extra:
            body["error"].update(extra)
            # OpenAI 的 SDK 只认 Retry-After 响应头来决定退避，塞在 body 里它看不见，
            # 于是明明说了"60 秒后再来"，客户端还是立刻重试。
            if extra.get("retry_after"):
                headers["Retry-After"] = str(int(extra["retry_after"]))
        if getattr(self, "headers_sent", False):
            # 已经出过字的响应：有断流/截断这类终局说明就沿用它（客户端看到
            # 的应是「内容可能不完整」），没有才用本次结论；后续成员的中间失败
            # 仍只进日志与调用记录，不再写进响应。
            self.recovery.terminal = self.recovery.terminal or self.recovery.error or body
            self.finish_truncated()
            return
        self.send_json(code, body, headers=headers)

    def admin_bad(self, code, msg):
        """管理接口的失败回包，形状固定 {"ok": False, "errors": [一句话]}。

        前端只读 errors[0] 当原因（/_test /_speed /_pin /_clear_cooldown 都一样）。
        fail() 回的是 OpenAI 形状的 {"error": {"message": ...}}，走那条路前端读不到
        errors，服务端写的具体原因全被吞成一句「未知原因」。所以管理路由的失败
        一律走这里，别各自再抄一份 send_json。"""
        return self.send_json(code, {"ok": False, "errors": [msg]})

    def _anthropic_error(self, code, msg, kind="", headers=None):
        """Anthropic 客户端专用的错误响应。

        OpenAI 客户端认 {"error":{"message","type","code"}}，Anthropic 客户端认
        {"type":"error","error":{"type","message"}}。类型枚举也不一样，
        直接发 OpenAI 形状，Claude Code 之类的客户端只会报"未知错误"。
        """
        etype = anthropic_compat.openai_error_type(kind or "api_error")
        merged = {"x-router-error-kind": kind or "upstream"}
        merged.update(headers or {})
        self.send_bytes(code, "application/json; charset=utf-8",
                        json.dumps({"type": "error",
                                    "error": {"type": etype, "message": msg}},
                                   ensure_ascii=False).encode("utf-8"),
                        headers=merged)

    def authed(self):
        want = (CONFIG.get("listen_key") or "").strip()
        if not want:
            return True
        # 只剥一层 "Bearer "。以前 replace 全部出现，"Bearer Bearer sk-x" 也能过，
        # 客户端 SDK 拼错两层前缀时不报错，人就一直不知道自己拼错了。
        given = (self.headers.get("Authorization") or "").strip()
        if given[:7].lower() == "bearer ":
            given = given[7:].strip()
        import hmac as _hmac
        return (_hmac.compare_digest(given.encode(), want.encode())
                or _hmac.compare_digest((self.headers.get("x-api-key") or "").strip().encode(), want.encode()))

    # ---- GET ----
    def clean_path(self):
        """
        把 //v1/v1//chat/completions 这种写法归一。
        原因很朴素：填 base_url 的时候多写一层 /v1、或者结尾多一个斜杠，
        拼出来的路径就是 /v1/v1/... 或者 //v1/...，客户端只会看到 404，
        然后怀疑人生。这里替它擦掉。
        """
        path = self.path.split("?")[0]
        while "//" in path:
            path = path.replace("//", "/")
        while path.startswith("/v1/v1"):
            path = path[3:]
        # /v1/messages/v1/messages：客户端 base 已带 /v1/messages（Anthropic SDK
        # 自己会补这一层），上游拼完就成了双拼。剥掉重复尾巴，只认一层。
        while path.endswith("/v1/messages") and path.count("/v1/messages") > 1:
            path = path[:-len("/v1/messages")]
        return path.rstrip("/") or "/"

    def drain_body(self):
        """GET/HEAD 带 body 的情况把 body 读干净。以前只有 POST 读，
        残留字节会被当成 keep-alive 连接上的下一个请求行，
        连接池里的后续请求全部报 501（'helloGET' 这种请求行就是这么来的）。"""
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return
        if length <= 0:
            return
        try:
            self.connection.settimeout(5)
            if length <= self.MAX_BODY:
                self.rfile.read(length)
            else:
                self.rfile.read(self.MAX_BODY)
                self.close_connection = True   # 读不完就别复用这条连接
        except Exception:
            self.close_connection = True

    def do_OPTIONS(self):
        """浏览器的预检请求。不加这个，LobeChat / Open WebUI 这类网页端直接连不上。"""
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Max-Age", "86400")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_HEAD(self):
        self.drain_body()
        """有些客户端先发 HEAD 探活，回 501 会让它以为服务没起来。"""
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", "0")
        self.end_headers()

    LOCAL_HOSTS = ("127.0.0.1", "localhost", "::1", "")

    def same_origin_ok(self):
        """
        管理接口（保存配置 / 测试 / 置顶 / 导出）只给本服务自己的页面用。

        光看 Host 不够：浏览器发跨站请求时 Host 照样是目标地址。
        光看 Origin 的 hostname 也不够：本机随便一个 8888 端口的页面
        （webpack dev server、Jupyter、别的本地工具）都是 127.0.0.1，
        但它不是"我的页面"，照样能改配置、置顶、诱导下载明文配置。
        所以这里要求 Origin 的 scheme+host+端口与本服务完全一致。
        """
        from urllib.parse import urlparse

        def split_host(h):
            h = (h or "").strip()
            if h.startswith("["):                      # [::1]:18800
                host, _, rest = h[1:].partition("]")
                port = rest[1:] if rest.startswith(":") else ""
                return host.lower(), port
            if ":" in h:
                host, _, port = h.rpartition(":")
                return host.lower(), port
            return h.lower(), ""

        host, hport = split_host(self.headers.get("Host"))
        if host not in self.LOCAL_HOSTS:
            return False
        my_port = hport or str(state.ACTUAL_PORT)

        # 浏览器自己标的来源类型最省事：same-origin 才是"同一个页面"；
        # same-site 只是"同一个站点"（本机任意端口都算），不能放行。
        site = (self.headers.get("Sec-Fetch-Site") or "").strip().lower()
        if site and site not in ("same-origin", "none"):
            return False

        origin = (self.headers.get("Origin") or "").strip()
        if not origin:
            # 没有 Origin 的都是非浏览器调用（curl / 脚本 / 本机 SDK），
            # 这类请求拿不到浏览器里的 cookie，也没有"被别的网页借用"的问题。
            return True
        if origin == "null":                            # file:// 页面
            return False
        u = urlparse(origin)
        if u.scheme not in ("http", "https"):
            return False
        if (u.hostname or "").lower() not in ("127.0.0.1", "localhost", "::1"):
            return False
        oport = u.port or (443 if u.scheme == "https" else 80)
        return str(oport) == str(my_port)

    MAX_BODY = 8 * 1024 * 1024

    def read_body(self):
        """
        先把请求体读干净，再决定怎么响应。
        以前 401/404/501 这些早退分支直接返回，body 留在 keep-alive 连接里，
        下一个请求的请求行就会变成 "POST /v1/chat/completions HTTP/1.1{...}"。
        客户端复用连接池时，鉴权失败后的下一次请求必坏。
        返回 (raw, None) 或 (None, (提示, 状态码))。
        """
        te = (self.headers.get("Transfer-Encoding") or "").lower()
        if "chunked" in te:
            return None, ("不支持分块传输（Transfer-Encoding: chunked），请带上 Content-Length", 411)
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return None, ("Content-Length 不是数字", 400)
        if length < 0:
            return None, ("Content-Length 不能是负数（收到 %d）" % length, 400)
        if length > self.MAX_BODY:
            return None, ("请求体太大（上限 %d MB）" % (self.MAX_BODY // 1024 // 1024), 413)
        if length == 0:
            return b"", None
        old = None
        try:
            old = self.connection.gettimeout()
            # 只读 body 的时候用短超时：对端说"我有 1000 字节"却只发 22 字节时，
            # 不该把这个线程挂满 180 秒。
            self.connection.settimeout(15)
            raw = self.rfile.read(length)
        except socket.timeout:
            return None, ("请求体没发完（等了 15 秒）", 400)
        finally:
            if old is not None:
                try:
                    self.connection.settimeout(old)
                except Exception:
                    pass
        if len(raw) < length:
            return None, ("请求体不完整：声明 %d 字节，只收到 %d" % (length, len(raw)), 400)
        return raw, None

    def do_GET(self):
        self.drain_body()
        path = self.clean_path()
        reload_config()          # 先热重载：改完配置刷新页面就该看到新的，
        if path == "/":          # 而不是必须先发一次对话
            return self.page()
        if path == "/v1/models":
            # 和 /v1/chat/completions 一样要密钥：不然任意网页都能把你的组名
            # 和别名枚举出来（虽然信息量不大，但没理由白送）。
            if not self.authed():
                return self.fail(401, "密钥不对（config.json 里的 listen_key）",
                                 None, None, "auth")
            rows = []
            # 组名就是模型名，客户端里直接填这个。别名另外列一份，
            # 这样只认固定模型名（gpt-4o 之类）的客户端也能选到你的组。
            for n in chain_names():
                # 「暴露给下游」关掉的组不列出来；按正确模型名照样能调用，
                # 开关只管列不列，不管能不能调。
                if not group_exposed(CONFIG, n):
                    continue
                rows.append({"id": n, "object": "model", "owned_by": "chain-router",
                             "created": 0})
            for alias, target in (CONFIG.get("aliases") or {}).items():
                if target in (CONFIG.get("chains") or {}) and alias not in (CONFIG.get("chains") or {}):
                    rows.append({"id": alias, "object": "model", "owned_by": "chain-router",
                                 "created": 0})
            return self.send_json(200, {"object": "list", "data": rows})
        if path == "/_state":
            if not self.same_origin_ok():
                return self.fail(403, "只接受本机页面发起的请求")
            return self.state_json()
        if path == "/_thinking_shapes":
            if not self.same_origin_ok():
                return self.fail(403, "只接受本机页面发起的请求")
            return self.send_json(200, thinking_shape.state_view())
        if path == "/_live":
            # 进行中请求的轻量轮询：只回几十字节的进行中列表 + 服务端时刻，
            # 不拉 1200 条 LOG，页面空闲每 2 秒探一次发现新请求用。
            if not self.same_origin_ok():
                return self.fail(403, "只接受本机页面发起的请求")
            return self.live_out()
        if path == "/_config":
            if not self.same_origin_ok():
                return self.fail(403, "只接受本机页面发起的请求")
            return self.get_config()
        if path == "/_export":
            if not self.same_origin_ok():
                return self.fail(403, "只接受本机页面发起的请求")
            return self.export_config()
        if path == "/_models":
            if not self.same_origin_ok():
                return self.fail(403, "只接受本机页面发起的请求")
            from urllib.parse import parse_qs, urlparse
            q = parse_qs(urlparse(self.path).query)
            pname = (q.get("provider") or [""])[0]
            return self.listing(pname)
        if path == "/_secret":
            if not self.same_origin_ok():
                return self.fail(403, "只接受本机页面发起的请求")
            from urllib.parse import parse_qs, urlparse
            q = parse_qs(urlparse(self.path).query)
            pname = (q.get("name") or [""])[0]
            return self.get_secret(pname)
        if path == "/_member_history":
            if not self.same_origin_ok():
                return self.fail(403, "只接受本机页面发起的请求")
            from urllib.parse import parse_qs, urlparse
            q = parse_qs(urlparse(self.path).query)
            member = (q.get("member") or [""])[0]
            page = (q.get("page") or ["1"])[0]
            size = (q.get("size") or ["50"])[0]
            return self.member_history(member, page, size)
        if path == "/_session_history":
            # 「这个会话都跑过哪些请求」：短号是会话指纹算出来的，老记录没存就没得翻
            if not self.same_origin_ok():
                return self.fail(403, "只接受本机页面发起的请求")
            from urllib.parse import parse_qs, urlparse
            q = parse_qs(urlparse(self.path).query)
            sess = (q.get("sess") or [""])[0]
            page = (q.get("page") or ["1"])[0]
            size = (q.get("size") or ["50"])[0]
            return self.session_history(sess, page, size)
        if path == "/_raw":
            # 「原始回复」弹层：按调用 id 取这次上游回复处理前的原样（Item 517）
            if not self.same_origin_ok():
                return self.fail(403, "只接受本机页面发起的请求")
            from urllib.parse import parse_qs, urlparse
            q = parse_qs(urlparse(self.path).query)
            return self.raw_view((q.get("id") or [""])[0])
        if path == "/_logs":
            # 终端镜像的增量拉取：?since=上次拿到的最大序号，只回比它新的。
            # since 省略（首次打开页签）= 把手上还留着的全给它（最多 RAW_KEEP 行）。
            if not self.same_origin_ok():
                return self.fail(403, "只接受本机页面发起的请求")
            from urllib.parse import parse_qs, urlparse
            q = parse_qs(urlparse(self.path).query)
            try:
                since = int((q.get("since") or ["0"])[0])
            except ValueError:
                since = 0
            with RAW_LOCK:
                rows = [{"n": n, "t": t, "m": m, "k": k}
                        for (n, t, m, k) in RAWS if n > since]
                last = state.RAW_SEQ
                oldest = RAWS[0][0] if RAWS else 0
            out = {"ok": True, "rows": rows, "last": last, "oldest": oldest,
                   "keep": RAW_KEEP}
            # 服务重启后序号回到 1：页面拿旧序号来拉永远拉不到新东西，
            # 看到 last < since 就该清屏、把 since 归零
            if last < since:
                out["reset"] = True
            # 请求的起点比内存里最老的还早：中间有日志在页签没开时滚出去了
            elif oldest > since + 1 and oldest > 0:
                out["truncated"] = True
            # 不加 ETag：页面是用 since 增量拉的，从不发 If-None-Match，
            # 304 分支永远走不到，白算一次哈希
            return self.send_json(200, out)
        if path == "/_vendor/sortable.min.js":
            # 拖动排序库（SortableJS 1.15.6，MIT）。内置在仓库里而不是走 CDN：
            # 断网也得能拖。页面自己 same_origin 校验过了才到这，但库文件本身
            # 没有敏感内容，只再挡一道别的网页套壳引用。
            if not self.same_origin_ok():
                return self.fail(403, "只接受本机页面发起的请求")
            vpath = os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor", "sortable.min.js")
            with open(vpath, "rb") as f:
                raw = f.read()
            # 内容随版本变化，缓存一周足够；换文件时改文件名或清缓存即可
            return self.send_bytes(200, "application/javascript; charset=utf-8", raw,
                                   headers={"Cache-Control": "public, max-age=604800"})
        if path == "/favicon.ico":
            return self.send_bytes(204, "image/x-icon", b"")
        if path == "/healthz":
            # 身份四件套：重启脚本（router/restart.py）拿 boot+pid 判定「新实例起来了没」，
            # 缺了它 AI 只能靠猜，猜不准就再跑一遍重启、把网关越搞越死。
            return self.send_json(200, {"ok": True, "pid": os.getpid(), "boot": BOOT,
                                        "started_at": STARTED_AT,
                                        "version": version_tag()})
        return self.fail(404, "no route for GET " + self.path)

    def get_secret(self, pname):
        """页面点「显示」时取完整密钥。name=_listen 取接口口令。"""
        if pname == "_listen":
            return self.send_json(200, {"ok": True, "key": (CONFIG.get("listen_key") or "").strip()})
        c = (CONFIG.get("providers") or {}).get(pname)
        if not isinstance(c, dict):
            return self.fail(400, "config.json 里没有这个供应商：%s" % pname)
        return self.send_json(200, {"ok": True, "key": c.get("key") or ""})

    def listing(self, pname):
        """去问上游：这个供应商有哪些模型。结果缓存 5 分钟。"""
        providers = CONFIG.get("providers") or {}
        if pname not in providers:
            return self.fail(400, "config.json 里没有这个供应商：%s" % pname, None, None, "request")
        conf = providers[pname]
        # 缓存键里带上地址和密钥：改完 key 还显示旧清单，会让人以为改没生效
        key = (pname, str(conf.get("base") or ""), str(conf.get("key") or ""))
        now = time.time()
        with LIST_LOCK:
            cached = LIST_CACHE.get(key)
            if cached and now - cached[0] < 300:
                return self.send_json(200, {"ok": True, "ids": cached[1], "cached": True})
        ids, err = fetch_models(conf)
        if err:
            return self.send_json(200, {"ok": False, "error": err})
        with LIST_LOCK:
            LIST_CACHE[key] = (now, ids)
        log("%s 拉到 %d 个模型" % (pname, len(ids)))
        return self.send_json(200, {"ok": True, "ids": ids})

    def page(self):
        # 页面本身是静态的，数据全走 /_state。这样自动刷新不会把正在填的表单冲掉。
        # 加两个头挡住 iframe 嵌入：页面里的按钮能改配置、能置顶，
        # 被别的网站套一层壳做点击劫持就成了"帮你按一下"。
        self.send_bytes(200, "text/html; charset=utf-8", PAGE_TPL.encode("utf-8"),
                        headers={"X-Frame-Options": "DENY",
                                 "Content-Security-Policy": "frame-ancestors 'none'",
                                 "Referrer-Policy": "no-referrer",
                                 # 页面是 PAGE_TPL 现拼的，重启就换一版。不声明
                                 # no-cache 的话浏览器会拿旧 HTML 继续用：页面
                                 # 上还挂着已经删掉的输入框，一保存就报一堆校验错
                                 "Cache-Control": "no-cache"})

    def live_out(self):
        """/​_live：进行中请求轻量轮询。只回进行中列表 + 服务端时刻（前端算时钟差）。"""
        self.send_json(200, {"ok": True, "now_ms": int(time.time() * 1000),
                             "live": live_view_rows()},
                       headers={"Cache-Control": "no-store"})

    def state_json(self):
        """状态页轮询这一个接口：组、成员健康、最近调用、累计次数。"""
        chains = CONFIG.get("chains") or {}
        provs = CONFIG.get("providers") or {}
        health = HEALTH.snapshot()
        conc = concur_snapshot()
        pid_name = name_map(CONFIG)   # pid → 显示名，出口翻译只在这层做
        groups = []
        active = []          # 真正会参与请求的 (组, 成员)
        off_total = 0
        for name, members in chains.items():
            off = disabled_of(CONFIG, name)
            rows = []
            for m in members:
                h = health.get(m) or {}
                is_off = m in off
                if is_off:
                    off_total += 1
                elif not is_sub_ref(m):
                    # 子组引用不算参与请求的成员：它只是一格引用，真正参与
                    # 的是展开后的真实成员（那些已经在自己的组里计过了）
                    active.append(m)
                # concur_snapshot 出口键是显示名（pid→name_map 翻译后），
                # 内部按 pid 查；认不出 pid 的原样返回时两种键都兜一遍
                cc = conc.get(m) or conc.get(display_member(m)) or {}
                # id 给 pid 串（前端回传定位用它）；display 给人看的名字
                rows.append({"id": m, "display": display_member(m),
                             "left": int(h.get("left") or 0),
                             "fails": int(h.get("fails") or 0),
                             "kind": h.get("kind") or "",
                             "last": h.get("last") or "",
                             "ok_at": h.get("ok_at") or 0,
                             # avoid：只是短暂让开（不是故障）。页面靠它把黄灯和
                             # 红灯分开——少了这个字段，页面只能当"可用"或"冷却"
                             "avoid": bool(h.get("avoid")),
                             # demote：刚抖过、暂时排在队尾的剩余秒数（不是故障）
                             "demote": int(h.get("demote") or 0),
                             "disabled": is_off,
                             # 并发：cap=0 表示不限；src 说明这个数是人填的还是自己学的
                             "concur": {"cap": int(cc.get("cap") or 0),
                                        "src": cc.get("src") or "none",
                                        "inflight": int(cc.get("inflight") or 0),
                                        "why": cc.get("why") or ""}})
            groups.append({"name": name, "members": rows,
                           "concur": group_concur(rows)})
        with LOG_LOCK:
            total = len(LOG)
            logs = [{"time": x.get("time") or "", "id": x.get("id") or "",
                     "group": x.get("group") or "",
                     "ask": ask_view(x.get("ask")),
                     # member 可能还是 pid 前缀（旧记录/迁移前写的）：翻成显示名
                     "member": display_member(x.get("member") or ""),
                     "sess": x.get("sess") or "",
                     "semoji": sessions.emoji_of(x.get("sess")),
                     "result": x.get("result") or "", "ms": x.get("ms") or 0,
                     "tok": x.get("tok") or 0, "ts": x.get("ts") or 0,
                     # 这次请求的用量（输入/输出/合计/缓存命中）。老记录只有 tok，
                     # 这里照样原样给 null——页面据此显示「—」，不拿 0 冒充
                     "tin": x.get("tin"), "tout": x.get("tout"),
                     "tcache": x.get("tcache"),
                     "ttot": x.get("ttot"), "est": bool(x.get("est")),
                     "ok": x.get("ok"),
                     # 内部的每次尝试：点开这一行才看，不点就是一个数字。
                     # attempts 里的 member 是内部 pid 串，出口翻成显示名
                     "tries": len(x.get("attempts") or []),
                     "attempts": [{"member": display_member(a.get("member") or ""),
                                   **{k: v for k, v in a.items() if k != "member"}}
                                  for a in (x.get("attempts") or [])]}
                    for x in LOG]
        # 停用的成员不该算进"冷却中/还没测过"——它们本来就不参与，
        # 算进去会让人以为有活要干。active 是"各组里没被停用"的成员。
        # 「避让」也不算冷却：那只是让开几秒，算进去顶部的数字会虚高，
        # 人一看"3 个冷却中"就去翻页面，结果全是绿色黄灯
        cooling = len({m for m in active
                       if (health.get(m) or {}).get("left")
                       and not (health.get(m) or {}).get("avoid")})
        # 一次都没跑过的成员：不能说它"正常"，只能说"不知道"
        untested = len([m for m in active
                        if not (health.get(m) or {}).get("ok_at")
                        and not (health.get(m) or {}).get("fails")])
        self.send_json(200, {
            "ok": True,
            "port": state.ACTUAL_PORT,
            # 只给"从哪一刻开始"，不给"已经跑了多久"：后者每秒都变，会让 ETag
            # 永不命中（304 白算），也会让客户端在 304 时拿到冻结的秒数。
            # 现在由页面拿这个时间戳自己减，304 复用旧包也不会停走
            "started_at": int(STARTED),
            "stats": {"ok": STATS["ok"], "fail": STATS["fail"],
                      "chains": len(chains),
                      "members": sum(len([x for x in v if not is_sub_ref(x)])
                                     for v in chains.values()),
                      "disabled": off_total,
                      "cooling": cooling, "untested": untested},
            "groups": groups,
            "providers": [{"name": k, "base": (v or {}).get("base") or "",
                           "label": (v or {}).get("label") or "",
                           "key_set": bool((v or {}).get("key"))}
                          for k, v in provs.items()],
            "logs": logs,
            "logs_total": total,
            # 进行中请求：空列表（无进行中）时不参与 ETag 变化，空闲仍能 304
            "live": live_view_rows(),
            "pins": pins_snapshot(),
            # 并发上限总表：成员行上标「2/3（自动）」，设置页列自学值
            "concur": concur_snapshot(),
            # 测速读数：排序时看它，比"感觉这家快"靠谱
            "speed": speed_snapshot(),
        }, etag=True)

    def _backup_list(self):
        """列备份。保存线程可能正在轮转删除，所以每个文件都单独 try：
        列表里少一个备份没关系，整个请求 500 或者直接断连才是问题。"""
        if not os.path.isdir(BACKUP_DIR):
            return []
        found = []
        try:
            names = os.listdir(BACKUP_DIR)
        except OSError:
            return []
        for f in names:
            # 只认 rotate_backup 自己起的名字，子目录/0 字节/别的文件一律不列
            if not re.fullmatch(r"config-\d{8}-\d{6}(?:-\d+)?\.json", f):
                continue
            full = os.path.join(BACKUP_DIR, f)
            if not os.path.isfile(full):
                continue
            try:
                if os.path.getsize(full) == 0:
                    continue
                found.append((os.path.getmtime(full), f))
            except OSError:
                continue
        found.sort(reverse=True)
        return [f for _, f in found]

    def get_config(self):
        from .health import COOLDOWN_DEFAULT
        self.send_json(200, {
            "ok": True,
            "config": public_config(),
            "defaults": DEFAULTS,
            # 冷却矩阵的出厂值：页面「恢复默认」要拿它把 18 个格子填回去
            "cooldown_defaults": COOLDOWN_DEFAULT,
            "system_inject_default_text": INJECT_DEFAULT_TEXT,
            "path": CONFIG_PATH,
            "has_backup": os.path.exists(CONFIG_PATH + ".bak"),
            "backups": self._backup_list()[:10],
            "version": file_version(),
            "restart_keys": ["listen_port", "max_concurrency", "open_browser"],
        }, etag=True)

    def save_config(self):
        """设置页点保存。校验不过就一个字节都不写，把原因原样带回去。"""
        raw_bytes = getattr(self, "body_raw", b"") or b""
        if len(raw_bytes) > 512 * 1024:
            return self.send_json(413, {"ok": False, "errors": ["提交的内容太大了"]})
        try:
            raw = json.loads(raw_bytes.decode("utf-8") or "{}")
        except Exception as e:
            return self.send_json(400, {"ok": False, "errors": ["提交的不是合法 JSON：%s" % e]})
        if not isinstance(raw, dict):
            return self.send_json(400, {"ok": False, "errors": ["提交的内容不是对象"]})
        # 整段（读版本 → 校验 → 写盘 → 热加载）串行：两个窗口同时点保存时，
        # 后一个要么看到前一个的结果，要么被版本冲突挡住，不会交叉写。
        with SAVE_LOCK:
            return self._save_config_locked(raw)

    def _save_config_locked(self, raw):
        # 冲突检测：编辑期间文件被别处改过，就不能默默拿本页覆盖。宁可让人选一次。
        # 不带 _version 也按冲突处理：脚本绕过页面的保护直接覆盖，
        # 会把别人编辑到一半的改动无声吞掉。要覆盖就明确带 _force。
        base = raw.get("_version") or ""
        if not raw.get("_force") and base != file_version():
            return self.send_json(200, {
                "ok": False, "conflict": True, "version": file_version(),
                "errors": ["磁盘上的 config.json 在你编辑期间被改过了"
                           "（另一个窗口，或者你手动改了文件）。"]})
        old = dict(CONFIG)
        cfg, errs, warns = config_from_ui(raw, old)
        if errs:
            return self.send_json(200, {"ok": False, "errors": errs, "warnings": warns})
        cfg = {k: cfg[k] for k in UI_KEYS if k in cfg}
        try:
            write_config(cfg)
        except Exception as e:
            return self.send_json(500, {"ok": False,
                                        "errors": ["写 config.json 失败：%s" % e]})
        reload_config(force=True)
        # pid 解耦后改名不再换成员串（前缀是 pid，动不了），这两步只是兜底：
        # 手改 config.json 直接换前缀（模型名一对一认得出才搬），认不出留原地
        migrate_member_keys(old, CONFIG)
        members.migrate_member_snap_keys(old, CONFIG)
        restart = [k for k in ("listen_port", "max_concurrency", "open_browser")
                   if str(old.get(k)) != str(CONFIG.get(k))]
        log("设置页保存了配置：%d 个组、%d 个供应商"
            % (len(CONFIG.get("chains") or {}), len(CONFIG.get("providers") or {})))
        return self.send_json(200, {"ok": True, "restart": restart, "warnings": warns,
                                    "forced": bool(raw.get("_force"))})

    def restore_backup(self):
        """
        改坏了想回退。默认恢复 config.json.bak；带 {"name": "config-xxx.json"}
        可以恢复 backups/ 里的某一份快照（名字只认我们自己起的格式，
        别想用这个接口去读 /etc/passwd 之类的路径）。
        """
        try:
            body = json.loads((getattr(self, "body_raw", b"") or b"{}").decode("utf-8") or "{}")
        except Exception:
            body = {}
        name = str(body.get("name") or "") if isinstance(body, dict) else ""
        if not name:
            bak_name = "config.json.bak"
        else:
            # 白名单：backups/ 里 rotate_backup 起的名字就长这样
            if not re.fullmatch(r"config-\d{8}-\d{6}(?:-\d+)?\.json", name):
                return self.send_json(400, {"ok": False,
                                            "errors": ["备份名不认识：%s" % name[:80]]})
            bak_name = name
        bak = os.path.join(os.path.dirname(CONFIG_PATH),
                           "backups" if bak_name != "config.json.bak" else "", bak_name)
        if os.path.islink(bak):
            # 我们从不创建软链接；出现链接说明有人动了这个目录，
            # 而 /_restore 会把内容覆盖到正式配置上，不能信
            return self.send_json(500, {"ok": False,
                                        "errors": ["备份是个软链接（%s），不是程序自己写的，拒绝恢复" % bak_name]})
        if not os.path.exists(bak):
            return self.send_json(200, {"ok": False,
                                        "errors": ["没有叫 %s 的备份——保存过一次之后才会生成" % bak_name]})
        # 备份本身也可能坏（比如上次保存时正好断电）。先读进来验一遍，
        # 不合法就一个字节都不动 —— 否则"恢复"会把唯一的正式配置也毁掉。
        # 大小也要拦：软链到 /dev/zero 这类无限大的文件会把内存吸干。
        try:
            if os.path.getsize(bak) > 32 * 1024 * 1024:
                return self.send_json(500, {"ok": False,
                                            "errors": ["备份超过 32MB（%s），不像是程序自己写的备份，拒绝恢复" % bak_name]})
        except OSError as e:
            return self.send_json(500, {"ok": False, "errors": ["备份读不了：%s" % e]})
        try:
            with open(bak, "r", encoding="utf-8") as f:
                cand = json.load(f)
        except Exception as e:
            return self.send_json(500, {"ok": False,
                                        "errors": ["备份文件本身读不出来（%s），"
                                                   "没有覆盖当前配置" % e]})
        cand, bad = normalize(cand)
        if bad:
            return self.send_json(500, {"ok": False,
                                        "errors": ["备份内容有问题，没有覆盖：%s" % bad[0]]})
        if not (cand.get("chains") or {}):
            return self.send_json(500, {"ok": False,
                                        "errors": ["备份里一个路由组都没有，"
                                                   "恢复过去服务就废了，已放弃"]})
        with SAVE_LOCK:
            try:
                with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                    prev = f.read()
            except Exception:
                prev = ""
            try:
                # 先给"当前这份"也留个快照：万一这次恢复本身不对，还能退回来
                rotate_backup()
                write_config(cand)
            except Exception as e:
                return self.send_json(500, {"ok": False, "errors": ["恢复失败：%s" % e]})
            if not reload_config(force=True):
                # 写进去了但热加载不认（比如磁盘上被别的进程改过）——退回原样
                try:
                    if prev:
                        write_config(json.loads(prev))
                        reload_config(force=True)
                except Exception:
                    pass
                return self.send_json(500, {"ok": False,
                                            "errors": ["恢复后热加载失败，已退回原来的配置"]})
        log("已用上一份备份覆盖 config.json")
        return self.send_json(200, {"ok": True})

    def forget_concur_route(self):
        """「忘掉学到的并发上限」。传 member 就只忘那一个，不传就全忘。
        手填的值不在这张表里，忘不掉，也不用忘。"""
        try:
            body = json.loads((getattr(self, "body_raw", b"") or b"{}").decode("utf-8") or "{}")
        except Exception as e:
            return self.admin_bad(400, "请求体不是合法 JSON：%s" % e)
        if not isinstance(body, dict):
            return self.admin_bad(400, "请求体要是一个 JSON 对象")
        member = str(body.get("member") or "").strip()
        # 页面传过来的可能是显示名（快照出口翻过）：统一翻回 pid 再删
        member = to_pid_member(member, name_map(CONFIG)) or member
        n = forget_concur(member or None)
        return self.send_json(200, {
            "ok": True, "forgot": n,
            "msg": ("已忘掉 %d 个自学值，之后重新学" % n if n
                    else "没有可忘的自学值（手填的不算）")})

    def live_cut_route(self):
        """手动切断一条进行中的调用（Item 518）。

        事件由 _chat_with_memory_recovery 登记、chat() 主循环消费；abort 回调是
        try_stream/try_plain 拿到上游连接后挂进来的。切断不算成员故障，不记
        冷却——是人主动叫停的。"""
        try:
            body = json.loads((getattr(self, "body_raw", b"") or b"{}").decode("utf-8") or "{}")
        except Exception as e:
            return self.admin_bad(400, "请求体不是合法 JSON：%s" % e)
        if not isinstance(body, dict):
            return self.admin_bad(400, "请求体要是一个 JSON 对象")
        rid = str(body.get("id") or "").strip()
        if not rid:
            return self.admin_bad(400, "缺少 id（要切断哪一条）")
        found, abort = live_cut_request(rid)
        if not found:
            return self.send_json(200, {"ok": False, "errors": ["这条调用已经结束或不存在"]})
        if abort is not None:
            try:
                abort()
            except Exception:
                pass
        return self.send_json(200, {"ok": True, "id": rid})

    def pin_member(self):
        """
        页面上的「置顶 N 分钟」。只写内存里的一张表，不动 config.json：
        它是临时手段（"这家的额度快过期了，先把它用掉"），
        关掉服务就该忘掉，不然下次开机还压着顺序，人会莫名其妙。
        """
        try:
            body = json.loads((getattr(self, "body_raw", b"") or b"{}").decode("utf-8") or "{}")
        except Exception as e:
            return self.admin_bad(400, "请求体不是合法 JSON：%s" % e)
        if not isinstance(body, dict):
            return self.admin_bad(400, "请求体要是一个 JSON 对象")
        group = str(body.get("group") or "").strip()
        member = str(body.get("member") or "").strip()
        if not group:
            return self.admin_bad(400, "缺少 group（要置顶哪个组）")
        raw_min = body.get("minutes", 0)
        # 严格一点：True/False、"30"、30.9 全都当错误，别让人以为设了 30 分钟
        # 实际只置顶 1 分钟（True 会被 int() 变成 1）。
        if isinstance(raw_min, bool) or not isinstance(raw_min, (int, float)) \
                or (isinstance(raw_min, float) and not math.isfinite(raw_min)):
            return self.admin_bad(400, "minutes 要填整数分钟数（0 表示取消置顶）")
        if raw_min != int(raw_min):
            return self.admin_bad(400, "minutes 要填整数分钟数，不能带小数")
        minutes = int(raw_min)
        chains = CONFIG.get("chains") or {}
        if group not in chains:
            return self.admin_bad(404, "没有叫「%s」的组" % group)
        # 前端可能传 pid 串（正常路径）或显示名（旧缓存/手写请求）：统一翻成 pid
        member = to_pid_member(member, name_map(CONFIG)) or member
        if minutes > 0:
            if member not in chains[group]:
                return self.admin_bad(400, "「%s」不在组「%s」里" % (display_member(member), group))
            if member in disabled_of(CONFIG, group):
                return self.admin_bad(400, "「%s」在组「%s」里是停用状态，置顶也不会被试到；"
                                "先点「启用」再置顶" % (display_member(member), group))
            minutes = min(minutes, 1440)      # 最长一天，再长就该改配置而不是置顶了
        until = set_pin(group, member, minutes)
        if minutes > 0:
            log("组「%s」临时置顶 %s，%d 分钟后自动取消" % (group, member, minutes))
        else:
            log("组「%s」取消临时置顶" % group)
        return self.send_json(200, {"ok": True, "until": until, "pins": pins_snapshot()})

    def clear_cooldown_route(self):
        """手动取消一个成员的冷却：不等自动到期、也不用先测一发。

        只清冷却，降权/置顶/亲和都不动；如果上游其实还没好，下一次失败
        会按正常规则重新记冷却——所以这个操作不需要担心「骗了路由器」。
        """
        try:
            body = json.loads(self.body_raw.decode("utf-8") or "{}")
        except Exception:
            return self.admin_bad(400, "请求体不是合法 JSON")
        group = (body.get("group") or "").strip()
        member = (body.get("member") or "").strip()
        chains = CONFIG.get("chains") or {}
        if group not in chains:
            return self.admin_bad(404, "没有叫「%s」的组" % group)
        member = to_pid_member(member, name_map(CONFIG)) or member
        if member not in chains[group]:
            return self.admin_bad(400, "「%s」不在组「%s」里"
                                      % (display_member(member), group))
        was = HEALTH.clear_cooldown(member)
        if was:
            log("手动取消冷却：%s（组「%s」），新请求立即恢复试它"
                % (display_member(member), group))
        return self.send_json(200, {"ok": True, "was_cooling": bool(was)})


    def export_config(self):
        """把真正的 config.json（含明文密钥）下载走，方便自己留底。"""
        try:
            with open(CONFIG_PATH, "rb") as f:
                raw = f.read()
        except Exception as e:
            return self.fail(500, "读不到配置文件：%s" % e)
        self.send_bytes(200, "application/json; charset=utf-8", raw,
                        headers={"Content-Disposition":
                                 'attachment; filename="config.json"',
                                 # 里面是明文密钥，别让浏览器/中间层缓存下来
                                 "Cache-Control": "no-store"})

    # ---- POST ----
    def do_POST(self):
        path = self.clean_path()
        reload_config()          # 换过 listen_key 之后第一个请求就该认新的，别先 401 一次
        # keep-alive 下同一个 Handler 复用，先把上一单的入口模式洗干净。
        self._anthropic_mode = False
        self._anthropic_translator = None
        if path in ("/v1/chat/completions", "/v1/messages") and self.authed():
            # 排队超时也要按入口协议回错：Anthropic /v1/messages 要 error 外壳，
            # 不能因为在建立模式字段之前就等超时，漏成 OpenAI 形状。
            self._anthropic_mode = (path == "/v1/messages")
            # 高压时先等，不把压力翻译成客户端错误。请求体还留在内核缓冲区里，
            # 没拿到执行槽之前绝不读进 Python 堆；门外等位不抱几十 MB 行李。
            # 客户端在门外跑了也不白等，收手让路，不产生新错误。
            while memory_pressure():
                if self.client_gone(False):
                    self.close_connection = True
                    return
                time.sleep(0.2)
            if not SLOTS.acquire(timeout=float(CONFIG.get("queue_timeout") or 30)):
                self.close_connection = True
                message = ("本机排队超过 %g 秒还没轮到（max_concurrency=%s）"
                           % (float(CONFIG.get("queue_timeout") or 30),
                              CONFIG.get("max_concurrency") or 64))
                if path == "/v1/messages":
                    return self._anthropic_error(503, message, "transient",
                                                 {"Retry-After": "1"})
                return self.fail(503, message, None, {"retry_after": 1}, "transient")
            # 槽所有权归本请求：内存重试等位时先交还座位，由 finally 唯一归还。
            self._execution_slot_held = True
            try:
                return self._do_POST(path)
            finally:
                if getattr(self, "_execution_slot_held", False):
                    SLOTS.release()
                    self._execution_slot_held = False
        return self._do_POST(path)

    def _do_POST(self, path):

        # 先读 body：后面任何一条早退路径（401/403/404/501）都不会把 body
        # 留在连接里，keep-alive 复用才安全。
        raw, bad = self.read_body()
        if bad:
            # 这里不能用 fail()：它按 kind 把状态码统一改成 400，
            # 会把 411（要 Content-Length）和 413（太大）都吞掉。
            # 而且这几条之前没把 body 读走，同一条 keep-alive 连接上的
            # 下一个请求会被当成 body 残片，所以干脆关掉连接。
            msg, code = bad
            self.send_bytes(code, "application/json; charset=utf-8",
                            json.dumps({"error": {"message": msg,
                                                  "type": "invalid_request_error",
                                                  "code": "invalid_request_error"}},
                                       ensure_ascii=False).encode("utf-8"),
                            close=True, headers={"x-router-error-kind": "request"})
            self.close_connection = True
            return
        self.body_raw = raw

        if path == "/_test":
            if not self.same_origin_ok():
                return self.fail(403, "只接受本机页面发起的请求")
            return self.run_test()
        if path == "/_thinking_shapes":
            if not self.same_origin_ok():
                return self.fail(403, "只接受本机页面发起的请求")
            try:
                req = json.loads(raw.decode("utf-8") or "{}")
            except ValueError:
                req = {}
            if isinstance(req, dict) and req.get("clear"):
                thinking_shape.clear()
            return self.send_json(200, thinking_shape.state_view())
        if path == "/_config":
            if not self.same_origin_ok():
                return self.fail(403, "只接受本机页面发起的请求")
            return self.save_config()
        if path == "/_restore":
            if not self.same_origin_ok():
                return self.fail(403, "只接受本机页面发起的请求")
            return self.restore_backup()
        if path == "/_pin":
            if not self.same_origin_ok():
                return self.fail(403, "只接受本机页面发起的请求")
            return self.pin_member()
        if path == "/_live_cut":
            if not self.same_origin_ok():
                return self.fail(403, "只接受本机页面发起的请求")
            return self.live_cut_route()
        if path == "/_clear_cooldown":
            if not self.same_origin_ok():
                return self.fail(403, "只接受本机页面发起的请求")
            return self.clear_cooldown_route()
        if path == "/_concur":
            if not self.same_origin_ok():
                return self.fail(403, "只接受本机页面发起的请求")
            return self.forget_concur_route()
        if path == "/_speed":
            if not self.same_origin_ok():
                return self.fail(403, "只接受本机页面发起的请求")
            return self.run_speed()
        if path == "/_timeout_suggest":
            if not self.same_origin_ok():
                return self.fail(403, "只接受本机页面发起的请求")
            return self.timeout_suggest()
        # /v1/messages 是 Anthropic Messages 协议，下面会翻译成 OpenAI 再进 chat()；
        # /v1/responses 是 OpenAI 官方新接口，仍没做。
        if path not in ("/v1/chat/completions", "/v1/messages"):
            if path == "/v1/responses":
                return self.fail(501, "这里只实现了 OpenAI 接口（/v1/chat/completions）"
                                      "和 Anthropic 接口（/v1/messages），OpenAI 的 "
                                      "/v1/responses 没做。把客户端的接口格式切成 "
                                      "OpenAI Chat Completions 或 Anthropic Messages 兼容就能用")
            return self.fail(404, "no route for POST " + self.path, None, None, "missing")
        if not self.authed():
            return self.fail(401, "密钥不对（config.json 里的 listen_key）", None, None, "auth")
        parse_delay = 0.05
        while True:
            try:
                body = json.loads(raw.decode("utf-8") or "{}")
                break
            except MemoryError:
                # raw 还完整在手里，没必要重读连接；交出执行槽等余量再试。
                self._memory_backoff(parse_delay)
                parse_delay = min(parse_delay * 2, 1.0)
            except Exception as e:
                return self.fail(400, "请求体不是合法 JSON：%s" % e, None, None, "request")
        if not isinstance(body, dict):
            return self.fail(400, "请求体要是一个 JSON 对象，现在收到的是 %s"
                             % type(body).__name__, None, None, "request")
        # Anthropic 客户端走的是 Messages 协议：翻译成 OpenAI 请求，进同一条 chat()。
        # 原始字节只用于这次 JSON 解码；管理端点已在上面早退，chat 不再用它。
        # 大请求若一直把 raw 留到流结束，8 MB 请求会平白多背一份 8 MB。
        raw = b""
        self.body_raw = b""
        # 翻译失败（比如 any-llm 没装）就用 Anthropic 格式报错。
        # 注意 Handler 实例在 keep-alive 下跨请求复用，这两个字段每请求都要重置，
        # 否则上一个 Anthropic 请求会把状态漏给下一个 OpenAI 请求（响应被误翻译）。
        self._anthropic_mode = False
        self._anthropic_translator = None
        if path == "/v1/messages":
            if not anthropic_compat.available():
                return self._anthropic_error(501, "any-llm 没装，Anthropic 入口不可用。"
                                             "装一下：pip install --target C:\\pylibs "
                                             "\"any-llm-sdk[anthropic,openai]\"")
            try:
                body = anthropic_compat.anthropic_to_openai_request(body)
            except Exception as e:
                return self._anthropic_error(400, "Anthropic 请求格式不对：%s" % e)
            self._anthropic_mode = True
            if body.get("stream"):
                # 流式：OpenAI SSE 帧进 write() 前逐帧翻成 Anthropic 事件
                self._anthropic_translator = anthropic_compat.SSETranslator(
                    body.get("model") or "")
        return self._chat_with_memory_recovery(body)

    def _release_execution_slot(self):
        """交出执行槽。等内存时不要占着唯一座位睡觉，把路让给别的请求。"""
        if getattr(self, "_execution_slot_held", False):
            SLOTS.release()
            self._execution_slot_held = False

    def _memory_backoff(self, seconds):
        """MemoryError 后的安全等待：交还执行槽、等余量、再自己排队。

        这里没有重试次数上限，是故意的：只要客户端还在等，就继续等而
        不是把它弹成新错误。客户端断开（trust_half_close=False：响应还
        没给过，半关写端等响应是合法写法）才收手。后台 sleep 分片，
        断开不会被一次长睡拖住。
        """
        self._release_execution_slot()
        self._headers_buffer = []
        gc.collect()
        remaining = max(0.0, seconds)
        while remaining > 0:
            if self.client_gone(False):
                raise ClientGone()
            slice_wait = min(0.2, remaining)
            time.sleep(slice_wait)
            remaining -= slice_wait
        while True:
            if self.client_gone(False):
                raise ClientGone()
            if not memory_pressure() and SLOTS.acquire(timeout=0.2):
                self._execution_slot_held = True
                return
            time.sleep(0.2)

    def _chat_with_memory_recovery(self, body):
        """执行槽由 do_POST 持有；内存分配失败时收拾干净，让出座位再排队重试。

        不向客户端发明 memory_pressure 错误，也不把已经持有的大请求体重读一遍。
        已给客户端开过流式响应时不能从头重放，交给现有截断收尾并关闭连接。
        """
        self._system_inject_done = False
        retry_delay = 0.05
        while True:
            trace = None
            outcome = 'exception'
            retry = False
            try:
                # 接单就亮：拿到执行槽立刻登记一行进行中，finally 里随这次尝试撤掉。
                self.live_id = live_begin(bool(body.get("stream")))
                self._cut_event = (live_cut_reg(self.live_id) or {}).get("event")
                if body.get('stream'):
                    trace = StreamTrace(self.live_id, 'anthropic' if self._anthropic_mode else 'openai')
                self._stream_trace = trace
                self.chat(body)
                outcome = 'returned'
            except ClientGone:
                outcome = 'client_disconnected'
                self.close_connection = True
            except MemoryError:
                outcome = 'memory_pressure'
                retry = not getattr(self, '_response_started', False)
                if not retry:
                    self.close_connection = True
            finally:
                self._stream_trace = None
                try:
                    try:
                        live_end(getattr(self, "live_id", None))
                    except MemoryError:
                        # 进行中记录只是展示；响应已发出时也不能再分配重试。
                        pass
                finally:
                    try:
                        live_cut_unreg(getattr(self, "live_id", None))
                    except Exception:
                        pass
                    self._cut_event = None
                    if trace is not None:
                        try:
                            trace.event('request', outcome)
                            trace.finish()
                        except MemoryError:
                            # 取证是可选诊断，绝不能反过来把主服务带走。
                            pass
            if not retry:
                return
            self.body_raw = b""
            self._memory_backoff(retry_delay)
            retry_delay = min(retry_delay * 2, 1.0)

    def run_test(self):
        # 页面测试也占并发槽：以前绕过 SLOTS，max_concurrency 满了测试还能
        # 插队往上游打，等于绕过了用户自己设的并发上限
        if not SLOTS.acquire(timeout=5):
            return self.send_json(200, {"ok": False,
                                        "error": "服务并发已满（max_concurrency），测试也在排队，稍后再试"})
        try:
            return self._run_test_inner()
        finally:
            SLOTS.release()

    def _run_test_inner(self):
        """
        页面上的「测试」按钮打到这里：拿最小请求真的走一遍链路，
        顺便把结果写进健康记录，所以测完状态页的颜色会立刻变。

        整组测：把启用的成员按顺序每个都试一遍，逐个给结果——
        以前测到第一个通的就停，后面成员的死活根本不知道；
        单独测：body 里带 member 就只测那一个（停用的也放行，
        单独点名测一个，就是想知道它现在到底行不行）。
        """
        try:
            req = json.loads((getattr(self, "body_raw", b"") or b"{}").decode("utf-8") or "{}")
        except Exception:
            return self.send_json(400, {"ok": False, "error": "请求不合法"})
        if not isinstance(req, dict):
            return self.send_json(400, {"ok": False, "error": "请求格式不对"})
        reload_config()
        cfg = CONFIG               # 测试期间也用进入时的这一份
        self.cfg = cfg
        group = (req.get("group") or "").strip()
        only = (req.get("member") or "").strip()
        # 前端可能传显示名（名字/模型）：翻成 pid 串再比对
        only_pid = resolve_direct_member(only, cfg) if only and "/" in only else only
        if only and is_sub_ref(only):
            # 子组那一格不单独测：它不是成员，要测就测它指的那个组
            return self.send_json(200, {"ok": False,
                                        "error": "子组「%s」那一格不单独测，请直接测它指向的组"
                                                 % sub_ref_name(only)})
        chains = cfg.get("chains") or {}
        members = chains.get(group) or []
        if not members:
            return self.send_json(200, {"ok": False, "error": "没有这个组：%s" % group})
        if only:
            if only_pid not in members:
                return self.send_json(400, {"ok": False,
                                            "error": "「%s」不在组「%s」里" % (display_member(only_pid) if "/" in only_pid else only, group)})
            targets = [only_pid]
        else:
            # 测的应该是"请求真正会走的那条路"：停用的成员跳过，
            # 否则测出来的成功/失败跟实际请求对不上，人会以为链路修好了。
            off = disabled_of(cfg, group)
            targets = [m for m in members if m not in off]
            if not targets:
                return self.send_json(200, {"ok": False,
                                            "error": "这个组的模型都被停用了，先去启用一个再测"})
            targets = apply_pin(group, targets)
            # 测的应该是"请求真正会走的那条路"：子组引用展开成真实成员逐个测，
            # 子组本身不测（它不是成员）
            targets = expand_members(targets, cfg)
            if not targets:
                return self.send_json(200, {"ok": False,
                                            "error": "这个组里没有可测的成员（子组的成员都被停用了？）"})
        body = {"model": group,
                "messages": [{"role": "user", "content": "只回复两个字：正常"}],
                "max_tokens": 256, "stream": False}
        t0 = time.time()
        # 测试也要有整组预算，否则 budget() 会算出个 3 秒，慢模型必然"测不通"
        total = float(self.cfg.get("chain_timeout") or 0)
        self.deadline = (t0 + total) if total > 0 else 0
        self.deadline_kind = "整组" if total > 0 else ""
        self.hard_deadline = self.deadline
        results = []
        first_ok = None
        first_usage = {}     # 第一个测通的成员这次报的用量（跟着调用记录一起落盘）
        for mi, member in enumerate(targets):
            if self.deadline and time.time() > self.deadline:
                results.append({"skipped": True,
                                "reason": "整组已超过 %s，剩下的没测" % human_left(total)})
                break
            tok = HEALTH.acquire(member, force=True)
            if tok is None:
                # 现在有两种原因：还在冷却（force 本来就能绕过），或者并发已满
                # （force 也挡——它正被占着，这会儿测出来的"不通"是假的）
                why = HEALTH.block_reason(member) or "正在冷却"
                results.append({"member": display_member(member), "ok": False,
                                "cooling": "冷却" in why, "busy": "占着" in why,
                                "ms": 0, "reason": why})
                continue
            inf0 = HEALTH.inflight_of(member)
            t1 = time.time()
            try:
                ok, reason, kind = self.try_plain(member, body, deliver=False)
                ms = int((time.time() - t1) * 1000)
                HEALTH.settle(member, ok, "" if ok else (kind or "other"), reason, tok, cfg=cfg,
                              manual=True, inflight=inf0)
                results.append({"member": display_member(member), "ok": bool(ok), "ms": ms,
                                "text": (self.last_text or "").strip()[:60] if ok else "",
                                "reason": "" if ok else (reason or "")[:500],
                                "cooling": (not ok) and bool(HEALTH.block_reason(member))})
                if ok and first_ok is None:
                    first_ok = member
                    first_usage = dict(getattr(self, "last_usage", None) or {})
            except Exception as e:
                kind, _ = classify_exc(e)
                HEALTH.settle(member, False, kind, explain(e), tok, cfg=cfg,
                                  manual=True, inflight=inf0)
                results.append({"member": display_member(member), "ok": False,
                                "ms": int((time.time() - t1) * 1000),
                                "reason": explain(e)[:150],
                                # 前端据此提示「冷却维持原样」
                                "cooling": bool(HEALTH.block_reason(member))})
            finally:
                HEALTH.release(member, tok)
        total_ms = int((time.time() - t0) * 1000)
        if only:
            self.remember_test(group, only_pid,
                               "成功" if (results and results[0].get("ok")) else "失败", total_ms,
                               usage=first_usage)
        else:
            self.remember_test(group, first_ok or "",
                               "成功" if first_ok else "全部失败", total_ms, usage=first_usage)
        err = ""
        if not first_ok:
            bads = ["%s：%s" % (r.get("member"), r.get("reason") or "冷却中")
                    for r in results if not r.get("ok") and not r.get("skipped")]
            err = "一个都没通" + (" —— " + "；".join(bads[:3]) if bads else "")
        # 出口翻译兜底：skipped 行没翻，这里统一再过一遍（已翻的 display_member
        # 认不出 pid 会原样返回，不会二次翻译）
        for r in results:
            if r.get("member"):
                r["member"] = display_member(r["member"])
        return self.send_json(200, {
            "ok": bool(first_ok),
            "single": bool(only),
            "member": display_member(first_ok) if first_ok else "",
            "ms": total_ms,
            "text": (results[0].get("text") or "") if first_ok and results else "",
            "results": results,
            "error": err})

    def remember_test(self, group, member, result, ms, usage=None):
        row = {"time": time.strftime("%H:%M:%S"), "group": group, "member": member,
               "result": result, "ms": ms, "ask": "（页面测试）"}
        row.update(usage or {})
        remember(row, count=False)

    def _raw_save(self, result, ok, member=""):
        """调用记录落账之后，把这次请求抓到的原始回复存起来（Item 517）。

        只有真抓到东西（打到上游、拿到回复）才存；存失败只影响这份附属品，
        不影响调用记录与响应。紧跟在 remember() 后面调。"""
        cap = getattr(self, "_rawcap", None)
        if cap is None or not cap.has_content():
            return
        rawlog.save(getattr(self, "live_id", None),
                    {"time": time.strftime("%H:%M:%S"),
                     "group": getattr(self, "group", "") or "",
                     "member": member, "result": result, "ok": ok},
                    cap)

    def raw_view(self, cid):
        """按调用 id 取一份原始回复（Item 517）。读不到回明确错误，不甩 500。"""
        if not cid:
            return self.admin_bad(400, "缺 id 参数")
        doc, err = rawlog.load(cid)
        if err:
            return self.admin_bad(404, err)
        # 不走 send_json：它认 _anthropic_mode，这条管理路由不参与那套转换
        doc["ok"] = True
        return self.send_bytes(200, "application/json; charset=utf-8",
                               json.dumps(doc, ensure_ascii=False).encode("utf-8"))

    def member_history(self, member, page="1", size="50"):
        """某成员的完整历史：全局调用记录里属于它的行 ∪ 它的快照，按 id
        （老行回落指纹）去重，时间倒序分页。每页 20/50/100 可调，默认 50。
        走独立接口，不塞进轮询体：点成员才拉，翻页再请求。"""
        if not member:
            return self.fail(400, "缺 member 参数")
        with LOG_LOCK:
            rows = list(LOG)
        data = members.member_history(member, rows, page=page, size=size)
        out = []
        for x in data["rows"]:
            out.append({"time": x.get("time") or "", "id": x.get("id") or "",
                        "group": x.get("group") or "",
                        "ask": ask_view(x.get("ask")),
                        "member": display_member(x.get("member") or ""),
                        "sess": x.get("sess") or "",
                        "semoji": sessions.emoji_of(x.get("sess")),
                        "result": x.get("result") or "", "ms": x.get("ms") or 0,
                        "tok": x.get("tok") or 0, "ts": x.get("ts") or 0,
                        "tin": x.get("tin"), "tout": x.get("tout"),
                        "tcache": x.get("tcache"),
                        "ttot": x.get("ttot"), "est": bool(x.get("est")),
                        "ok": x.get("ok"),
                        "tries": len(x.get("attempts") or []),
                        "attempts": [{"member": display_member(a.get("member") or ""),
                                      **{k: v for k, v in a.items() if k != "member"}}
                                     for a in (x.get("attempts") or [])]})
        # 进行中行：当前成员正是这个成员的那些（按显示名对齐），弹窗里也实时跳
        want = display_member(member)
        live = [lr for lr in live_view_rows() if lr["member"] == want]
        return self.send_json(200, {"ok": True, "member": want,
                                    "rows": out, "total": data["total"],
                                    "page": data["page"], "size": data["size"],
                                    "live": live})

    def session_history(self, sess, page="1", size="50"):
        """某个会话的完整历史：全局调用记录里 sess 相同的行，去重、倒序分页。
        和成员历史一样走独立接口，点会话短号才拉。"""
        if not sess:
            return self.fail(400, "缺 sess 参数")
        try:
            page_n = max(1, int(page))
        except ValueError:
            page_n = 1
        try:
            size_n = max(1, min(int(size), 500))
        except ValueError:
            size_n = 50
        with LOG_LOCK:
            rows = [x for x in LOG if (x.get("sess") or "") == sess]
        rows.sort(key=lambda x: (x.get("ts") or 0, str(x.get("id") or "")), reverse=True)
        total = len(rows)
        start = (page_n - 1) * size_n
        page_rows = rows[start:start + size_n]
        out = []
        for x in page_rows:
            out.append({"time": x.get("time") or "", "id": x.get("id") or "",
                        "group": x.get("group") or "",
                        "ask": ask_view(x.get("ask")),
                        "member": display_member(x.get("member") or ""),
                        "sess": x.get("sess") or "",
                        "semoji": sessions.emoji_of(x.get("sess")),
                        "result": x.get("result") or "", "ms": x.get("ms") or 0,
                        "tok": x.get("tok") or 0, "ts": x.get("ts") or 0,
                        "tin": x.get("tin"), "tout": x.get("tout"),
                        "tcache": x.get("tcache"),
                        "ttot": x.get("ttot"), "est": bool(x.get("est")),
                        "ok": x.get("ok"),
                        "tries": len(x.get("attempts") or []),
                        "attempts": [{"member": display_member(a.get("member") or ""),
                                      **{k: v for k, v in a.items() if k != "member"}}
                                     for a in (x.get("attempts") or [])]})
        # 进行中行：同会话正在跑的（弹窗打开时也实时跳）
        live = [lr for lr in live_view_rows() if (lr["sess"] or "") == sess]
        return self.send_json(200, {"ok": True, "sess": sess,
                                    "rows": out, "total": total,
                                    "page": page_n, "size": size_n,
                                    "live": live})

    def timeout_suggest(self):
        """
        「按历史推荐」：拿调用记录里这个成员真实**跑通**的最长耗时，反推一个耐心值。

        为什么用整轮耗时而不是首字：calls.jsonl 里只有整轮 ms，没有首字时间；
        而首字一定早于整轮结束，所以「最长耗时 × 1.5」当首字耐心是保守上限——
        只要它这么久内开过口，这个值就一定够用（慢的会被放大，快的不会被压低）。

        只建议「比全局明显更慢」的成员（suggest=0 表示不用单独配）：否则人会被
        一堆毫无意义的数字包围。样本少于 2 次也不给——一两次短请求推不出耐心值。
        """
        reload_config()
        cfg = CONFIG
        glob = member_timeout("\x00none", cfg)["silent"]
        with LOG_LOCK:
            rows = list(LOG)
        per = {}
        for x in rows:
            m = x.get("member") or ""
            if not m or not str(x.get("result") or "").startswith("成功"):
                continue
            ms = x.get("ms")
            if not isinstance(ms, (int, float)) or ms <= 0:
                continue
            d = per.setdefault(m, {"n": 0, "max": 0})
            d["n"] += 1
            d["max"] = max(d["max"], int(ms))
        live = {m for ms in (cfg.get("chains") or {}).values() for m in ms}
        out = {}
        for m, d in per.items():
            if m not in live or d["n"] < 2:
                continue
            need = int(d["max"] / 1000.0 * 1.5) + 1       # 向上取整，别向下抹
            need = max(5, min(need, 900))
            out[m] = {"n": d["n"], "max_ms": d["max"],
                      "suggest": need if need > glob else 0}
        # 出口翻译：键翻成显示名（调用记录里是 pid 前缀）
        return self.send_json(200, {"ok": True, "global": int(glob),
                                    "members": {display_member(k): v
                                                for k, v in out.items()}})

    def run_speed(self):
        # 测速同样占并发槽（跟 run_test 一个道理）
        if not SLOTS.acquire(timeout=5):
            return self.send_json(200, {"ok": False,
                                        "error": "服务并发已满（max_concurrency），测速也在排队，稍后再试"})
        try:
            return self._run_speed_inner()
        finally:
            SLOTS.release()

    def _run_speed_inner(self):
        """
        页面上的「测速」按钮打到这里：给指定成员（或整组）发一个极小的请求，
        量出「输出 token 数 ÷ 整轮总耗时」（token/s）。

        为什么用这么小的请求体：测速是为了排序时有个参考，不该比正经请求还费额度。
        默认只要 32 token，价格是正常对话的零头。
        """
        try:
            req = json.loads((getattr(self, "body_raw", b"") or b"{}").decode("utf-8") or "{}")
        except Exception:
            return self.send_json(400, {"ok": False, "error": "请求不合法"})
        if not isinstance(req, dict):
            return self.send_json(400, {"ok": False, "error": "请求格式不对"})
        reload_config()
        cfg = CONFIG
        self.cfg = cfg
        member = (req.get("member") or "").strip()
        group = (req.get("group") or "").strip()
        if not member and not group:
            return self.send_json(400, {"ok": False, "error": "要么给 group，要么给 member"})
        # 前端可能传显示名（名字/模型）：翻成 pid 串再往下用
        member = resolve_direct_member(member, cfg) or member
        if member and is_sub_ref(member):
            # 子组不测速：速度看它的真实成员（页面上那一行也不发请求，这里兜底）
            return self.send_json(200, {"ok": False,
                                        "error": "子组不测速，速度看成员"})
        chains = cfg.get("chains") or {}
        if member:
            if "/" not in member:
                return self.send_json(400, {"ok": False, "error": "成员要写成 供应商/模型"})
            targets = [member]
        else:
            members = chains.get(group) or []
            if not members:
                return self.send_json(200, {"ok": False, "error": "没有这个组：%s" % group})
            off = disabled_of(cfg, group)
            # 子组引用展开成真实成员：子组本身不测速，整组测速只测展开后的真实成员
            members = expand_members(members, cfg)
            targets = [m for m in members if m not in off]
            if not targets:
                return self.send_json(200, {"ok": False,
                                            "error": "这个组里没有能测速的成员（都被停用了，或子组展开后没有真实成员）"})
        # 一轮一轮来：两个测速同时跑会互相抢带宽，测出来的数谁都不准
        if state.SPEED_BUSY:
            return self.send_json(409, {"ok": False, "error": "已经在测了，等这一轮跑完再点"})
        with SPEED_LOCK:
            if state.SPEED_BUSY:          # 双保险：判断和置位必须在同一把锁里
                return self.send_json(409, {"ok": False, "error": "已经在测了，等这一轮跑完再点"})
            state.SPEED_BUSY = True
        try:
            out = {}
            fails = []
            for m in targets:
                if m not in {x for ms in chains.values() for x in ms}:
                    out[m] = {"err": "这个成员已经不在任何组里了"}
                    continue
                tok = HEALTH.acquire(m, force=True)
                if tok is None:
                    why = HEALTH.block_reason(m) or "正在冷却"
                    out[m] = {"err": why}
                    fails.append("%s（%s）" % (display_member(m), why))
                    continue
                inf0 = HEALTH.inflight_of(m)
                try:
                    row = measure_member(m, cfg)
                    # 先 settle 再 release（与 run_test 同序）：release 先会把
                    # force 凭证 retire 掉，之后 settle 的探针去重就认不出这次
                    # settle 是谁的了，会误把并发的自动探针标记抹掉
                    if row.get("err") and row.get("kind") != "measure":
                        HEALTH.settle(m, False, row.get("kind") or "other", row["err"], tok,
                                      cfg=cfg, inflight=inf0)
                    elif not row.get("err"):
                        HEALTH.settle(m, True, tok=tok, cfg=cfg, manual=True, inflight=inf0)
                finally:
                    HEALTH.release(m, tok)
                if row.get("err"):
                    if row.get("kind") == "measure":
                        # 掐断 = 慢，不是坏：不记健康失败，免得一个只是慢的成员
                        # 被连测几次就测进冷却。读数位还是放失败记录给页面显示
                        fails.append("%s：%s" % (display_member(m), row["err"]))
                        with SPEED_LOCK:
                            SPEED[m] = {"err": row["err"], "at": int(time.time())}
                    else:
                        fails.append("%s：%s" % (display_member(m), row["err"]))
                        # 失败记录只放内存：页面能显示"测速失败"，但不写进
                        # speed.json——失败不是测量值，留着只会把文件越养越大
                        with SPEED_LOCK:
                            SPEED[m] = {"err": row["err"], "at": int(time.time())}
                else:
                    row["at"] = int(time.time())
                    with SPEED_LOCK:
                        # 保留最近 3 次（含这次）取中位：单次抖动直接覆盖会牵动排序
                        old = SPEED.get(m) if isinstance(SPEED.get(m), dict) else {}
                        hist = [h for h in (old.get("hist") or [])
                                if isinstance(h, dict) and isinstance(h.get("tps"), (int, float))]
                        hist.append({"tps": row["tps"], "at": row["at"]})
                        hist = hist[-3:]
                        tps_list = sorted(h["tps"] for h in hist)
                        row["hist"] = hist
                        if len(tps_list) > 1:
                            row["tps"] = round(tps_list[len(tps_list) // 2], 1)
                            row["median_note"] = "近 %d 次测速的中位数" % len(tps_list)
                        SPEED[m] = dict(row)
                    row["at_h"] = time.strftime("%H:%M:%S", time.localtime(row["at"]))
                out[m] = row
            save_speed()
            okn = [m for m, v in out.items() if not v.get("err")]
            # 出口翻译：results 的键翻成显示名（键名变化，前端只按值显示）；
            # speed 快照键是 pid，交给前端自己按显示名查
            disp_out = {display_member(k): v for k, v in out.items()}
            return self.send_json(200, {
                "ok": bool(okn), "results": disp_out, "speed": speed_snapshot(cfg),
                "error": ("；".join(fails[:3]) if fails and not okn else ""),
                "note": ("%d 个成员测通了" % len(okn)) if okn else ""})
        finally:
            with SPEED_LOCK:
                state.SPEED_BUSY = False

    def note_skip(self, member, why, kind=""):
        """同一个成员在这次请求里只留一条「跳过」记录。

        等位时每秒重扫一轮，冷却/占满的成员会被反复跳过——不合并的话，等半小时
        能堆出上万条，调用记录直接爆掉。真失败仍然逐条记（那是不同的尝试，
        删了就说不清发生过什么）。"""
        for a in self.attempts:
            if a.get("member") == member and a.get("skip"):
                a["why"] = why
                a["kind"] = kind
                return
        self.attempts.append({"member": member, "ok": False, "skip": True,
                              "kind": kind, "why": why, "ms": 0})

    def chat(self, body):
        msgs = body.get("messages")
        if not isinstance(msgs, list) or not msgs:
            # 以前这里会拿空 body 去请求默认组，上游心情好就回 200，
            # 客户端以为自己发对了。宁可当场说清楚缺什么。
            return self.fail(400, "请求里没有 messages（对话内容）", None, None, "request")
        # 请求体形状规范化：messages 只留标准字段。客户端回传的历史夹带什么
        # 私货字段都不管——所有供应商收到的都是同一份干净请求体
        strip_reasoning_from_history(body)
        # 注入块入口拦截：客户端/代理塞进消息的包装块（<acp>/<bili>/
        # <system-reminder> 等）不是用户说的话，在这里整块剥掉，不进发往
        # 上游的 messages——否则模型回显后随历史回传，越滚越大形成循环。
        strip_injected_blocks_from_history(body)
        # 思考打转防范（Item 518，历史侧）：被切过的脏段和别的来历的打转段
        # 整段不递上游——切掉的思考不再是下一轮打转的饲料。
        if CONFIG.get("loop_guard", True):
            nd, nl = loopguard.strip_loop_thinking_from_history(body)
            if nd or nl:
                log("剔除打转思考：脏段 %d 段、口径打转段 %d 段" % (nd, nl))
        # 请求进入时把配置"冻"住：后面不管谁在页面上保存，这次请求
        # 全程都用同一份（members 顺序、供应商地址、超时）。
        # 另一个会话改了顺序，也碰不到我已经开始的这一轮。
        # 拆分后 CONFIG 是 clear+update 就地更新（from-import 引用要看到新值），
        # 直接引用会被热重载改到在飞请求——浅拷贝一层，嵌套对象随旧引用冻结。
        cfg = dict(CONFIG)
        self.cfg = cfg
        raw_model = body.get("model")
        if raw_model is None or raw_model == "":
            wanted = ""                      # 没写 model：走默认组，这是允许的简写
        elif not isinstance(raw_model, str):
            # 以前 0 / False 会被 str() 成 "0"/"False" 悄悄走默认组，看着像成功
            return self.fail(400, "model 要是一个字符串（组名或别名），现在收到的是 %s"
                             % type(raw_model).__name__, None, None, "request")
        else:
            wanted = raw_model.strip()
        if len(wanted) > 200:
            return self.fail(400, "model 太长了（%d 个字符），组名不该有这么长"
                             % len(wanted), None, None, "request")
        try:
            group, _ = resolve_group(wanted)
        except AmbiguousGroup as e:
            return self.fail(400, "「%s」同时对得上好几个组：%s。请写全名"
                             % (e.name, "、".join(e.names)), None, None, "request")

        self.group = group
        # 返回给客户端的 model 字段要还原成它请求的那个名字。
        # 否则客户端会显示成上游的真实模型名（比如 ok-2），让人以为请求串了。
        self.requested_model = wanted or group
        # 系统提示词注入（词表「嘱咐」）：组定下来之后、发上游之前拼进 system。
        # 先于下面的会话指纹计算也没关系——指纹锚点本来就跳过 system 段，
        # 注入不改变这个会话的短号。测速/页面测试不经过 chat()，天然不注入。
        # MemoryError 后的内部重试复用同一个 body，不能重复拼一遍嘱咐。
        if not getattr(self, "_system_inject_done", False):
            apply_system_inject(body, cfg, group)
            self._system_inject_done = True
        self.tries = 0
        # 真正被派上场的「成员个数」。原地重试会在同一成员上连打几次，tries 记的是
        # 打出去的次数（明细/测速要它），但 x-router-tries 说好的是"试了几个成员"，
        # 拿次数去报会变成"试了 3 个"其实只碰过 1 个成员。
        self.tries_member = 0
        self.truncated = False    # 流没跑完（上游断在半截 / 以错误帧收场）——真截断
        # 发头后只允许在同一条 SSE 流内接手。工具一旦交付，整个请求禁止重放。
        self.headers_sent = False
        self.stream_error = None   # 上游在流里报的错，原样转给客户端
        self.stream_error_kind = ""  # keep-alive 下 Handler 实例跨请求复用，不重置会把上一请求的记账类型带过来
        self._dsml_woke = False    # 同上：DSML 唤醒每请求最多一次
        self.loop_cut = False      # 本趟思考打转被切断（Item 518），主循环消费
        self.manual_cut = False    # 用户在设置页手动切断（Item 518）
        loop_retries = {}          # 每成员同成员重试只给一次（Item 518）

        # 原始回复收集器（Item 517）：每次 chat 新起一份。上游回复在交给
        # MarkupFilter/strip 处理之前快照进来，调用落账时随记录一起存。
        self._rawcap = rawlog.RawCapture()
        self.recovery = StreamRecovery()
        self.last_tok = 0          # 本轮成功时上游报的输出 token 数（写进调用记录供自动测速）
        self.last_est = False      # 那个 token 数是上游给的还是我们自己估的
        # 首字等待（秒）：真实请求里第一个「真正发给客户端」的字节到达的时间
        # （思考会下发时思考也算），折算速度要用它。0 表示没记到
        self.last_ttft = 0.0
        # 正文首字（秒）：诊断用。和 last_ttft 不同就说明是思考先到、思考会下发
        self.last_ttft_c = 0.0
        # 上游这次响应报的完整用量（输入/输出/合计）。老版本只留了输出 token，
        # 输入那一半白扔了——「最近调用」要算一次请求贵不贵，缺了输入根本算不清
        self.last_usage = {}
        self.attempts = []         # 这一轮内部试了谁、为什么倒：跟着调用记录一起存，
                                   # 「最近调用」点开就能看到（以前只写日志，页面上看不见）
        members = (cfg.get("chains") or {}).get(group) or []
        # 拷贝一份：后面的停用过滤/置顶/亲和都要就地改顺序，cfg 是浅快照，
        # 嵌套的成员列表和 live CONFIG 是同一个 list，直接改会篡改全局配置
        members = list(members)
        if not members:
            # 直接写 供应商/模型 也可以，绕过组，方便临时试某个具体模型。
            # 客户端写的是供应商名字（人看的），配置里的成员串前缀是 pid——
            # 名字能对上就翻成 pid 串再往下走。
            direct = resolve_direct_member(group, cfg)
            if direct:
                members = [direct]
            elif not chain_names():
                return self.fail(400, "config.json 里还没配置任何路由组", None, None, "request")
            else:
                # 组名打错是最常见的事，与其回一句"缺少 model"，不如直接告诉他有哪些
                return self.fail(404, "没有叫「%s」的组。%s"
                                 % (group or "(空)", suggest_group(group)), None, None, "missing")
        # 停用的成员直接跳过（配置里留着，随时能启用回来）。
        # 按组算：同一个模型在别的组里可能还开着。
        off = disabled_of(cfg, group)
        if off:
            members = [m for m in members if m not in off]
            if not members:
                return self.fail(400, "组「%s」里的模型都被停用了，去页面启用一个"
                                 % group, None, None, "request")
        # 临时置顶：只影响接下来的请求，已经跑着的那次不受影响
        members = apply_pin(group, members)
        # 子组引用（@组名）：展开成目标组当前的成员链。引用语义——按请求进来
        # 时这份最新配置展开，不是保存时的快照，所以子组改了，父组下一轮就生效。
        # 放在置顶之后（置顶的那一格整体移动），亲和/降权之前（那两样都作用在
        # 真实成员上）。冷却/速度/健康全记在展开出来的真实成员上，子组本身不进
        # 任何一处。
        sub_notes = []
        members = expand_members(members, cfg, sub_notes)
        if not members:
            why = sub_notes[0] if sub_notes else "一个成员都没有"
            return self.fail(400, "组「%s」里没有可用的成员：%s" % (group, why),
                             None, None, "request")
        # 会话亲和：这个会话最近跑通的成员还健康就提到最前——同会话连打同一个
        # 成员，上游的隐式提示缓存才能命中（漂来漂去等于每轮全价重付 prompt）。
        # 只影响顺序，不改变换人/冷却逻辑：亲和的成员挂了照常往后换。
        sess = session_hash(body)
        # 手动置顶时亲和让位：用户点了「置顶」却在带亲和的会话上被悄悄挤到
        # 后面，等于置顶失效——有 pin 就不提亲和
        with PINS_LOCK:
            has_pin = group in PINS
        warm_member = None    # 本会话亲和钉着的成员（均衡负载重排要用；让位时为 None）
        if sess and not has_pin and cfg.get("session_affinity", True):
            warm = take_affinity(sess + "\x00" + group, members, HEALTH)
            if warm:
                warm_member = warm
                # 亲和必须让位于优先级：配置顺序里排在 warm 前面的成员（「上方」），
                # 只要还有一个「当前可用」（不在冷却、不在降权避让），就不能因为
                # 亲和把 warm 提到队首。否则一旦上方因偶发错误临时冷却、本会话漂到
                # 下方跑通，亲和会被每轮续期、把下方永久钉在队首——上方解冻后也轮
                # 不到被敲，累计额度的下方被一直消耗（不回切）。
                if affinity_yield(members, warm):
                    log("会话亲和让位：上方仍有可用成员，按配置顺序（不回钉下方）")
                else:
                    members.remove(warm)
                    members.insert(0, warm)
                    log("会话亲和：优先 %s（近 %d 分钟跑过）"
                        % (warm, state.AFFINITY_TTL // 60))
        # 降权：刚抖过的成员一律排到队尾——它还在队里，只是不该再被优先挑中。
        # 这一步必须放在亲和之后：同一个会话即使亲和在它身上，也别一直往
        # 刚抖过的那家撞（用户定的是「不稳定比慢更严重」）。
        # 手动置顶时让位：人明确点了「先试它」，系统就别偷偷改顺序。
        if not has_pin:
            members = order_by_demote(members)

        stream = bool(body.get("stream"))
        tried = list(sub_notes)
        t_start = time.time()
        total = float(cfg.get("chain_timeout") or 0)
        fuse = float(cfg.get("chain_fuse") or 0)
        # 整组不设上限（chain_timeout=0）时用保险丝兜底：只为防"一个卡死的连接
        # 永远占着并发槽"。熔断不算任何成员的错——它只是"这个请求到此为止"。
        # 注意 budget() 只在 chain_timeout>0 时才压缩成员的耐心值，所以保险丝
        # 模式下每个成员都能拿到自己完整的耐心值，不会被前面的人吃光时间。
        if total > 0:
            self.deadline = t_start + total
            self.deadline_kind = "整组"
        elif fuse > 0:
            self.deadline = t_start + fuse
            self.deadline_kind = "保险丝"
        else:
            self.deadline = 0
            self.deadline_kind = ""
        # hard_deadline 才是「真·整组上限」，只有 chain_timeout>0 时存在。
        # 成员的读超时只认它——保险丝不该把正在开口的慢成员掐死，它只负责
        # 「别再试下一个了」。这两个东西混用，慢模型就永远等不到自己的耐心值。
        self.hard_deadline = (t_start + total) if total > 0 else 0
        ask = first_ask(body)
        # 「这条属于哪个会话」：拿请求内容自算，不依赖任何中间代理的标签
        sess = sessions.session_id(body, self.headers)
        # 进行中记录的展示字段：组/会话/提问/流式与否/回退明细引用（明细随回退实时长）
        live_enrich(getattr(self, "live_id", None), group=group, sess=sess, stream=stream,
                    ask=ask or "", attempts=self.attempts)

        fired = 0          # 这一轮真的打出去几次（决定要不要重来）
        timed_out = False
        trimmed = False        # 超长裁剪重试只做一次
        retrim_round = 0       # 裁剪后的重跑计数
        last_wait_log = 0.0    # 等位日志节流（30 秒一条，等几十分钟也不刷屏）
        no_hope = False        # 组里只剩死局（额度真尽/key 坏/模型没了…），等也不会好
        dead_set = {}          # 本轮已确认「换谁都没用」的成员（余额/鉴权/模型/请求）
        fired_any = 0          # 整个请求一共真打出去几次（跨轮计数）
        defer_budget = HEALTHY_WAIT   # 愿为「马上解冻的健康成员」让出的等待总量（秒）
        recovery = self.recovery
        body_base = body
        last_request = None    # 上游说"你这个请求本身不行"时记下来，最后再透给客户端
        self.last_upstream_reason = ""   # 本轮上游原始报错，归一化文案之外另存一份，供 x-router-upstream-reason 头用
        last_kind = ""         # 最后一次失败的类别，决定最后回给客户端的错误形状
        balance_on = group_balance(cfg, group)
        while True:
            if getattr(self, "manual_cut", False):
                break
            fired = 0
            # 均衡负载打开的组：每轮（含等位后的回头重扫）都按「置顶 → 亲和 →
            # 负载率升序 → 降权」重排再逐个试；关着的一行不改走原路径。
            if balance_on:
                members = order_by_balance(members, cfg, group, warm=warm_member)
            for i, member in enumerate(members):
                # 客户端在首字前就断开时，别把这一组剩下的成员挨个敲完——
                # 敲了要给成员记冷却、写尝试记录，正是「断线收手」要避免的后台空转。
                # 但还没给客户端发过任何东西时，别把「半关闭（发了请求就关写端、
                # 仍在等响应）」当成「走了」——那是合法写法，误杀等于一个字节都不回。
                # 真走了的话，第一次 write 会抛 BrokenPipe，同样会收手。
                if self.client_gone(trust_half_close=(fired_any > 0)
                                    and (i > 0 or fired > 0)):
                    raise ClientGone("客户端在回退过程中断开" if i == 0
                                     else "客户端在回退成员前断开")
                # 不用 i+1 计数：前面几个成员可能在冷却里被跳过，
                # 那样 x-router-tries 会报"试了 3 个"，其实只打了 1 个。
                if self.deadline and time.time() > self.deadline:
                    lim = total if total > 0 else fuse
                    tried.append("%s已到 %s，不再继续"
                                 % (getattr(self, "deadline_kind", "整组"), human_left(lim)))
                    log("%s到点，停止回退" % getattr(self, "deadline_kind", "整组"))
                    timed_out = True
                    break
                if member in dead_set:
                    # 回头重扫时跳过「刚被确认不可用」的那些：它上一轮说的是
                    # "没额度/没 key/模型没了"，再敲一遍纯属白烧，还要多等一轮
                    why = "本轮已确认不可用（%s），不再重试" % dead_set[member]
                    tried.append("%s（%s）" % (member, why))
                    self.note_skip(member, why, dead_set[member])
                    continue
                # ---- 时间不够就别派它上场 ----
                # 剩余时间连它自己的耐心值都不够，派上去必然超时；然后我们会把
                # 这个"自己没给够时间"造成的超时记成它坏了、冻它一下——这是最冤的一种。
                # 「至少放过一个」（fired_any==0）是防呆：总时限设得比耐心值还小时，
                # 不能让请求一个都不试就直接报错。
                if self.deadline and fired_any > 0 and not recovery.error:
                    left = self.deadline - time.time()
                    need = member_timeout(member, cfg)["silent" if stream else "plain_first"]
                    if left < need:
                        why = ("%s只剩 %s，不够它开口（要 %s），这次没试它"
                               % (getattr(self, "deadline_kind", "整组"),
                                  human_left(left), human_left(need)))
                        tried.append("%s（%s）" % (member, why))
                        self.note_skip(member, why)
                        continue
                # 见缝就钻会吃亏：这一轮就是差 4 秒有个健康成员解冻，我们却立刻上了
                # 个 64 秒必死的免费池，整单白跑。这里反过来——只要组里有个「记录干净、
                # 马上解冻」的成员，就宁可这次先不占这种没把握的名额，等它出来。
                # 「没把握」= 有失败记录，或者一次都没跑通过（进程刚起、免费池、试过就
                # 死的那种）。有成功记录且没失败记录的才算「值得为它让位」。
                # fired == 0 是防呆：已经派出去过就别为了一个成员再拖一轮。defer_budget
                # 防止它一直让——健康成员的到期时间自己可能被推后，让到预算用完就用上。
                if fired == 0 and defer_budget > 0:
                    wleft, wmember = HEALTH.healthy_thaw(members, exclude=dead_set)
                    st_now = HEALTH.snapshot().get(member) or {}
                    weak = (st_now.get("fails", 0) or 0) > 0 or not st_now.get("ok_at")
                    if wmember and weak:
                        room = self.deadline - time.time() if self.deadline else None
                        if room is None or room > wleft + 1.0:
                            defer_budget -= wleft
                            why = "先不占：%s 只差 %s解冻，等它（省这次白跑）" % (
                                wmember, human_left(wleft))
                            tried.append("%s（%s）" % (member, why))
                            self.note_skip(member, why)
                            continue
                tok = HEALTH.acquire(member)
                if tok is None:
                    st = HEALTH.snapshot().get(member, {})
                    cap = concur_cap(member)
                    inf = HEALTH.inflight_of(member)
                    if st.get("left", 0) > 0:
                        why = "冷却中，还要 %s" % human_left(st["left"])
                    elif cap and inf >= cap:
                        # 满负荷不等于坏了：直接换下一个，不在这里排队等
                        why = "并发已满（%d/%d 在跑）" % (inf, cap)
                    else:
                        why = "刚到期，别的会话正在试"
                    tried.append("%s（%s）" % (member, why))
                    self.note_skip(member, why)
                    continue
                # 出发那一刻的角色：「我这一票在不在」的拥挤程度。settle 时
                # 自己的名额还没还，现数会把它自己算成「有人陪着」。
                inf0 = HEALTH.inflight_of(member)
                self.last_member = member      # 失败时也要能告诉客户端"最后试的是谁"
                # 进行中行：当前正在试哪个成员、这是第几个（回退换人实时反映在同一行）
                live_member(getattr(self, "live_id", None), member, self.tries_member + 1)
                # 抖动时先原地重试：这轮名额只占一次（tok 攥在手里），内部可以
                # 连打这个成员好几次。次数 0 = 关掉，退回「一抖就换人」的老行为。
                inline_total, inline_wait = inline_retry_policy(cfg, member)
                attempt_no = 0
                waking = False
                try:
                    while True:
                        attempt_no += 1
                        fired += 1
                        fired_any += 1
                        self.tries += 1
                        if attempt_no == 1:
                            # 只有"第一次碰这个成员"才算试了一个人；原地重试是
                            # 同一个人被打了几次，不该让 x-router-tries 跟着涨
                            self.tries_member += 1
                        t0 = time.time()
                        exc = None
                        recovery.action = None
                        trace = self._stream_trace
                        if trace is not None:
                            trace.attempt = self.tries
                            trace.event('router', 'attempt_start')
                        try:
                            ok, reason, kind = (self.try_stream(member, body) if stream
                                                else self.try_plain(member, body))
                        except ClientGone:
                            # 客户端走了，结果未知——绝不能记"成功"，否则一次断线
                            # 就把刚踩到的坑抹平了。名额交给外层 finally 归还。
                            log("客户端断开，%s 的结果未知" % member)
                            raise
                        except Exception as e:
                            exc = e
                            ok = False
                            kind, _ = classify_exc(e)
                            reason = explain(e)
                        if trace is not None:
                            trace.event('router', 'attempt_end', ok=ok and not self.truncated,
                                        action=recovery.action or 'none', error_kind=kind or None)
                        # ---- 思考打转防范（Item 518）主循环侧 ----
                        cev0 = getattr(self, "_cut_event", None)
                        if not ok and cev0 is not None and cev0.is_set():
                            self.manual_cut = True
                        if not ok and getattr(self, "manual_cut", False):
                            tried.append("%s（手动切断）" % member)
                            self.attempts.append({"member": member, "ok": False,
                                                  "kind": "transient",
                                                  "why": loopguard.MANUAL_CUT_TEXT,
                                                  "ms": int((time.time() - t0) * 1000)})
                            break
                        if (not ok and getattr(self, "loop_cut", False)
                                and not loop_retries.get(member)
                                and not recovery.error
                                and not recovery.delivered
                                and not (self.deadline and time.time() > self.deadline)):
                            # 网关判了思考打转：这一刀对客户端透明——哪怕
                            # 已发头（只发过思考帧）也在同一条 SSE 里继续：
                            # 先剔除毒思考重试同成员一次；再打转就走下面的
                            # 软故障换人。
                            loop_retries[member] = True
                            self.loop_cut = False
                            # 重试前剔毒：用刚记入脏档的指纹把历史再洗一遍，
                            # 与切断思考同源的段落不再发给上游；本轮切断的
                            # 思考也不经 recovery.thought 拼回重试 body。
                            loopguard.strip_loop_thinking_from_history(body)
                            recovery.thought = ''
                            tried.append("%s（思考打转切断，同成员重试）" % member)
                            self.attempts.append({"member": member, "ok": False,
                                                  "kind": "transient",
                                                  "why": loopguard.LOOP_CUT_REASON,
                                                  "ms": int((time.time() - t0) * 1000)})
                            log("%s 思考陷入死循环，已切断，同成员重试一次" % member)
                            continue
                        if (not ok and getattr(self, "loop_cut", False)
                                and loop_retries.get(member)):
                            # 同成员已重试过一次还在打转：不进抖动等待（它不是抖，
                            # 是病），直接记软故障换下一个成员。
                            HEALTH.settle(member, False, kind or "other", reason, tok,
                                          inflight=inf0)
                            tried.append("%s（%s）" % (member, reason))
                            self.attempts.append({"member": member, "ok": False,
                                                  "kind": kind or "other", "why": reason,
                                                  "ms": int((time.time() - t0) * 1000)})
                            break
                        if recovery.action in ('wake', 'handoff', 'continue'):
                            # 每次派发都用独立的流解析器。只有已发正文和交付状态跨尝试保留。
                            body = recovery.request_body(body_base)
                            if recovery.action == 'wake':
                                self.attempts.append({'member': member, 'ok': False,
                                                      'kind': kind, 'why': reason,
                                                      'ms': int((time.time() - t0) * 1000)})
                                if self.client_gone():
                                    raise ClientGone('工具唤醒前客户端已断开')
                                if self.deadline and time.time() >= self.deadline:
                                    timed_out = True
                                    break
                                log('%s 工具尚未交付，丢弃残片，唤醒一次' % member)
                                waking = True
                                continue
                            log('%s 断流，保留已发正文 %d 字，换人接手' % (member, len(recovery.prefix)))
                        elif not ok and recovery.delivered:
                            # 交付后的解析或连接异常也不能进入通用重试路径。
                            self.stream_error_kind = kind
                            self.stream_error = {'message': clean_reason(reason), 'type': 'server_error',
                                                 'code': 'upstream_error'}
                            recovery.error = {'error': self.stream_error}
                            recovery.terminal = {'error': self.stream_error}
                            self.truncated = ok = True
                        elif waking and not ok and not recovery.prefix:
                            # 纯工具轮唤醒连不上或返回空流，下一位只拿原始请求。
                            body = body_base
                        if ok:
                            if self.truncated:
                                # 内容发出去了，但只发了一半（或以错误帧收场）。这一次没法
                                # 重来（响应头已发），但得让这个成员背个记号，下次优先换别人。
                                # 冷却类别尽量跟着错误的真实类型走：quota 就按 quota 算，
                                # 别一律按 transient 给个短冷却把真故障放跑了
                                skind = getattr(self, "stream_error_kind", "") or "transient"
                                sreason = ((self.stream_error or {}).get("message")
                                           or "流式中途断开")[:120]
                                HEALTH.settle(member, False, skind, sreason, tok,
                                              cfg=self.cfg, inflight=inf0)
                                self.attempts.append({"member": member, "ok": False,
                                                      "kind": skind, "why": sreason,
                                                      "ms": int((time.time() - t0) * 1000)})
                                remember({"time": time.strftime("%H:%M:%S"), "id": getattr(self, "live_id", None),
                                          "group": group,
                                          "member": member, "result": "截断",
                                          "ms": int((time.time() - t0) * 1000), "ask": ask, "sess": sess,
                                          "ok": False, "attempts": self.attempts})
                                self._raw_save("截断", False, member)
                                self.finish_truncated()
                                return
                            HEALTH.settle(member, True, tok=tok, cfg=self.cfg, inflight=inf0)
                            record_affinity(sess + "\x00" + group, member)
                            self.attempts.append({"member": member, "ok": True,
                                                  "kind": "", "why": "",
                                                  "ms": int((time.time() - t0) * 1000)})
                            row_ok = {"time": time.strftime("%H:%M:%S"), "id": getattr(self, "live_id", None),
                                      "group": group,
                                      "member": member,
                                      "result": ("成功（工具唤醒）" if waking else
                                                 "成功（断流重试）" if recovery.woke else
                                                 "成功（断流续写）" if recovery.hops else
                                                 "成功（已裁剪重试）" if trimmed else "成功"),
                                      "ms": int((time.time() - t0) * 1000), "ask": ask, "sess": sess,
                                      "ok": True, "attempts": self.attempts}
                            # 自动测速读的就是这些行：有 token 数才算得出 tps
                            if getattr(self, "last_tok", 0):
                                row_ok["tok"] = int(self.last_tok)
                                row_ok["est"] = bool(getattr(self, "last_est", False))
                            # 首字等待（ms）：折算速度要它。没记到（比如非流式）就不写
                            if getattr(self, "last_ttft", 0):
                                row_ok["ttft"] = int(self.last_ttft * 1000)
                            # 正文首字（ms）：诊断用。读数不对时一眼分清是「思考没流」
                            # 还是「上游真在排大队」。没记到（非流式）就不写
                            if getattr(self, "last_ttft_c", 0):
                                row_ok["ttft_c"] = int(self.last_ttft_c * 1000)
                            # 这次请求的用量：输入 / 输出 / 合计。上游没报就一个字段都不写
                            # （页面显示「—」），绝不拿估算的数冒充上游报的数
                            row_ok.update(getattr(self, "last_usage", None) or {})
                            remember(row_ok)
                            self._raw_save(row_ok["result"], True, member)
                            return
                        last_kind = kind or "other"
                        # ---- 抖动：先原地重试同一成员，别急着降权换人 ----
                        # 一次限流/超时常常几秒就恢复。以前抖一下就降权、本轮直接
                        # 换下方，等于把上方（额度多、但不稳）白白让了出去。这里给
                        # 它几次机会：撑过去就继续用它（额度吃到、提示缓存也不丢），
                        # 真不行才记账换人。已发响应头（headers_sent）或到整组时限就
                        # 不再试——头一发出去，重试就会给客户端补第二个 200 状态行。
                        over_deadline = bool(self.deadline and time.time() > self.deadline)
                        # 时间闸门：重试要花 inline_wait 秒，花完之后还得给「下一个
                        # 成员」留够它开口的时间。否则就会出现最糟的一种：一个死掉的
                        # 上方把整组预算一口气耗光，下方成员在派发前因为"剩下不够它
                        # 开口"被跳过，整组直接失败——而几秒内本来就能落到下方。
                        # 没有下一个成员时（它是最后的希望）不设闸门，让它用完整预算。
                        nxt_need = 0.0
                        if self.deadline:
                            for nxt in members[i + 1:]:
                                if nxt in dead_set:
                                    continue
                                nxt_need = member_timeout(
                                    nxt, cfg)["silent" if stream else "plain_first"]
                                break
                        retry_affordable = retry_fits(self.deadline, inline_wait, nxt_need)
                        if (kind in SOFT_KINDS and attempt_no <= inline_total
                                and not recovery.error and not self.headers_sent and not over_deadline
                                and retry_affordable):
                            if exc is not None and isinstance(exc, urllib.error.HTTPError):
                                try:
                                    exc.close()      # 不关的话，每失败一次漏一个 socket
                                except Exception:
                                    pass
                            tried.append("%s（%s，原地重试 %d/%d）"
                                         % (member, reason, attempt_no, inline_total))
                            self.attempts.append({"member": member, "ok": False,
                                                  "kind": kind, "why": reason,
                                                  "ms": int((time.time() - t0) * 1000)})
                            log("%s 抖了一下（%s），%.0f 秒后原地重试 %d/%d"
                                % (member, reason, inline_wait, attempt_no, inline_total))
                            ended = time.time() + inline_wait
                            while time.time() < ended:
                                if self.client_gone():
                                    raise ClientGone("原地重试等待时客户端断开")
                                if self.deadline and time.time() > self.deadline:
                                    timed_out = True
                                    break
                                time.sleep(0.05)
                            if not timed_out:
                                continue
                            # 等重试等到了整组时限：这是自己没给够时间，不是它坏了。
                            # 绝不能记失败/冷却（和主循环里"到点停止回退"同一口径）。
                            log("%s到点，停止原地重试" % getattr(self, "deadline_kind", "整组"))
                            break
                        elif (kind in SOFT_KINDS and not retry_affordable
                                and not self.headers_sent and not over_deadline):
                            log("%s 抖了一下（%s），但再重试会挤掉后面成员开口的时间，直接换人"
                                % (member, reason))
                        # ---- 最终失败：记账 + 降权/冷却 ----
                        if exc is not None:
                            ra = retry_after_of(exc)
                            # 风控不吃上游的 Retry-After：封禁类文案带什么秒数都
                            # 是拍脑袋的，统一走 settle() 吃风控自己的 10 分钟→6 小时曲线
                            if kind == "risk":
                                HEALTH.settle(member, False, kind, reason, tok,
                                              cfg=self.cfg, inflight=inf0)
                            elif ra is not None and ra >= 0:
                                # Retry-After: 0 的意思是"马上可以再试"，按 1 秒放行；
                                # 以前 if ra: 会把 0 当成"没给"，回退去走指数表。
                                HEALTH.hold(member, max(1, ra), kind, reason, tok=tok)
                            else:
                                HEALTH.settle(member, False, kind, reason, tok,
                                              cfg=self.cfg, inflight=inf0)
                            if isinstance(exc, urllib.error.HTTPError):
                                try:
                                    exc.close()      # 不关的话，每失败一次漏一个 socket
                                except Exception:
                                    pass
                        else:
                            HEALTH.settle(member, False, kind or "other", reason, tok,
                                          inflight=inf0)
                        if kind in NO_RETRY_KINDS:
                            dead_set[member] = kind
                        tried.append("%s（%s）" % (member, reason))
                        self.attempts.append({"member": member, "ok": False,
                                              "kind": kind or "other", "why": reason,
                                              "ms": int((time.time() - t0) * 1000)})
                        log("%s %s：%s" % (member, "失败" if exc is not None else "不能用",
                                          reason))
                        if kind == "context" and not trimmed:
                            # 超长：裁历史降级重试（LiteLLM trim_messages 同思路）。
                            # system 与尾部工具链保留，中段从头丢。裁一次就够——
                            # 再超就是真放不下，别无限裁
                            nb = trim_messages_to_budget(body_base)
                            if nb is not None:
                                body_base = nb
                                body = recovery.request_body(body_base)
                                trimmed = True
                                log("上下文超长：已裁剪历史到 %.0f%%，后续成员按裁剪版重试"
                                    % (TRIM_RATIO * 100))
                        if exc is not None and kind == "request":
                            # 400/422 也可能只是「这个模型不吃这个参数」「上下文超长」，
                            # 换一个成员还有救。以前这里直接掐断整组，结果组里那个
                            # 128k 的模型永远轮不到。先记下，全组都不行再把它透出去。
                            last_request = (getattr(exc, "code", 400), reason)
                        break
                finally:
                    HEALTH.release(member, tok)

            if getattr(self, "manual_cut", False):
                # 用户手动切断（Item 518）：不等位、不换人，给一句干净的错误
                remember({"time": time.strftime("%H:%M:%S"), "id": getattr(self, "live_id", None),
                          "group": group, "member": "", "result": "手动切断",
                          "ms": int((time.time() - t_start) * 1000), "ask": ask, "sess": sess,
                          "ok": False, "attempts": list(self.attempts)})
                return self.fail(503, loopguard.MANUAL_CUT_TEXT, tried, None, "transient")

            # 超长裁剪过且打过上游：允许再跑一轮——已试成员用裁剪版重试
            # （窗口不够的成员裁剪后可能就过了）。只跑一轮：trim 只做一次，
            # body 不再变，第三轮对同一成员是逐字节相同的请求，纯白打
            retrim = trimmed and not timed_out and fired and retrim_round < 1
            if retrim:
                retrim_round += 1
                tried = []
                continue
            if timed_out:
                break
            # ---- 等位：只要组里还有「过一会儿会自己好」的成员，就继续等 ----
            # 合并了以前的三条路：全在冷却（原来直接 503）、全被并发占满
            # （原来最多等 20 秒一次）、都在探路（原来只等 1.5 秒一次）、
            # 以及打出去过全挂（原来 10 轮 × 90 秒）。四种现在同一套耐心：
            # 按成员的解冻时间 / 空位轮询走，上限只有整组时限（保险丝）和
            # 客户端自己断开。等的时候全局并发槽仍然占着——这是有意的：
            # 拿到槽的请求本来就该排到有成员可用，而不是被中间层提前判死。
            # 唯一不等的是死局（no_hope，见下面的失败分支）。
            # 保险丝只在「派发 / 读上游」时走表：排队等成员自己好不算在内——
            # 客户端还在、成员过会儿就会解冻，这时候把请求判死没有意义。
            # 整组总时限（chain_timeout>0）是用户明说的上限，照常算。
            # 思考打转（Item 518）：这一轮的失败全是打转切断时，等冷却没有意义
            # ——模型思考是坏的，不是抖动。不等位，直接失败给打转口径。
            loop_all_wait = bool(self.attempts) and fired and all(
                (a.get("why") or "") == loopguard.LOOP_CUT_REASON
                for a in self.attempts if not a.get("ok") and not a.get("skip"))
            if loop_all_wait:
                break
            fuse_mode = getattr(self, "deadline_kind", "") == "保险丝"
            wait_s, why = HEALTH.wait_plan(
                members, None if fuse_mode else self.deadline, dead_set)
            if wait_s <= 0:
                no_hope = True
                break
            if time.time() - last_wait_log >= 30:
                if self.deadline:
                    tail = "%s还剩 %s" % (getattr(self, "deadline_kind", "整组"),
                                          human_left(max(0, self.deadline - time.time())))
                else:
                    tail = "没设总时限，等到成员恢复或客户端断开"
                log("组 %s 暂时没有可用成员（%s），继续等（%s）" % (group, why, tail))
                last_wait_log = time.time()
            ended = time.time() + wait_s
            wait_began = time.time()
            hb_next = time.time() + HEARTBEAT_INTERVAL
            while time.time() < ended:
                if self.client_gone():
                    raise ClientGone("客户端在等待成员恢复时断开")
                cev = getattr(self, "_cut_event", None)
                if cev is not None and cev.is_set():
                    self.manual_cut = True
                    break
                if self.deadline and not fuse_mode and time.time() > self.deadline:
                    break
                if time.time() >= hb_next:
                    self.queue_keepalive()
                    hb_next = time.time() + HEARTBEAT_INTERVAL
                time.sleep(0.05)
            if fuse_mode and self.deadline:
                # 把刚才排队等的这段从保险丝预算里退回去，留给真正派发/读上游用
                self.deadline += time.time() - wait_began
            members = order_by_demote(members)
            tried = []
            continue

        left = HEALTH.soonest(members)
        probing = HEALTH.busy(members)
        sat = HEALTH.saturated(members)
        row_end = {"time": time.strftime("%H:%M:%S"), "id": getattr(self, "live_id", None),
                   "group": group, "member": "",
                   "result": ("截断" if (recovery.terminal or recovery.error) and self.headers_sent else
                              "没有可用成员" if no_hope else
                              "全部冷却" if left else
                              "恢复中" if probing else
                              "全部占满" if sat else "全部失败"),
                   "ms": int((time.time() - t_start) * 1000), "ask": ask, "sess": sess,
                   "ok": False, "attempts": list(self.attempts)}
        remember(row_end)
        self._raw_save(row_end["result"], False, "")
        if recovery.terminal and self.headers_sent:
            self.finish_truncated()
            return
        # 这一轮真的打过上游（fired>0）却全挂了：要把它真实的原因告诉客户端。
        # 额度用尽就回 429，key 错了就回 401——正是它们刚才把成员打进冷却的。
        # 如果此时先判「全在冷却」，客户端只会收到一句 503「服务器错误」，
        # 既不知道该改 key 还是该等，SDK 也不会退避。
        # 投票权只给「本轮真打出去又失败」的那些：正在长冷却的死成员这轮根本没被
        # 敲过，不该替这一轮发言（否则组里一个余额不足的成员会把每次失败都染成
        # "insufficient_quota"，客户端看到就不重试了）。
        tried_kinds = [a.get("kind") for a in self.attempts
                       if not a.get("ok") and not a.get("skip")]
        agg = worst_kind(tried_kinds, last_kind)
        # 思考打转（Item 518）：这一轮失败全是打转切断时，终局直接给打转口径，
        # 不包成泛泛的「暂时不可用」——这不是抖动，叫用户干等重试没用。
        loop_all = bool(tried_kinds) and all(
            (a.get("why") or "") == loopguard.LOOP_CUT_REASON
            for a in self.attempts if not a.get("ok") and not a.get("skip"))
        if fired and agg and not (timed_out and agg in ("transient", "other")):
            # 软原因（抖动/5xx）又恰好等到时限：那属于「等到头了」，
            # 交给下面的 timed_out 分支说清楚；硬原因（没钱/key/模型/风控）
            # 不管等多久都得照实报，不然客户端不知道该动手改什么
            extra = None
            head = "组 %s 里所有模型都失败了" % group
            if agg == "quota":
                # 有人在冷却就按真实剩余时间；一个都没冷却（比如设了"连续挂两次
                # 才冷却"）就别吓客户等一分钟——给个 5 秒，让它尽快再试一次。
                extra = {"retry_after": HEALTH.soonest(members) or 5}
            elif agg in ("transient", "other"):
                # 临时故障：结论先说"过几秒再来"，明细跟在后面。
                # 以前这里只说"所有模型都失败了"，客户端要么按服务器错误猛拍，
                # 要么直接放弃；带上 Retry-After，SDK 才会好好退避。
                extra = {"retry_after": HEALTH.soonest(members) or 3}
                head = ("组 %s 暂时不可用（上游限流或抖动），请几秒后重试"
                        % group)
            if loop_all:
                # 死循环口径只进内部排查（attempts 明细仍记 LOOP_CUT_REASON）；
                # 客户端拿正常人类可读的失败口径，绝不出现「思考死循环」。
                head = "组 %s 这轮没能给出可用回答，请过一会再试" % group
                extra = {"retry_after": HEALTH.soonest(members) or 3}
            return self.fail(KIND_TO_CODE.get(agg, 502), head, tried, extra, agg)
        if timed_out:
            # 等位是被自己的时限（整组时限 / 保险丝）掐断的。这一轮可能一个都
            # 没打出去（最后一眼刚好到点），也可能打出去过但都软失败——两种都
            # 得说清「等到了头」，别让客户端以为再等几秒就行。
            kind_out = agg or last_kind or "transient"
            if left:
                return self.fail(503, "组 %s 等到了%s，还没成员恢复（最快 %s 后）"
                                 % (group, getattr(self, "deadline_kind", "时限"),
                                    human_left(left)),
                                 tried, {"retry_after": left}, kind_out)
            return self.fail(503, "组 %s 等到了%s，成员还在抖，请几秒后重试"
                             % (group, getattr(self, "deadline_kind", "时限")),
                             tried, {"retry_after": 3}, kind_out)
        if no_hope:
            # 一个都没打出去，组里只剩「等也不会自己好」的死局：额度真用尽 /
            # key 坏 / 模型没了 / 风控封禁 / 请求被上游拒。以前这里统一报
            # 「全在冷却，最快 N 秒后恢复」，客户端就老老实实等，等到天亮也
            # 等不到。现在照实说——该退避的退避，该去改 key / 换模型的也好
            # 知道动手。（打出去过的走上面那条：本轮真打出来的原因更可信，
            # 也才有「风控混没钱 → 优先报风控」那套排序。）
            snap = HEALTH.snapshot()
            cool_kinds = [(snap.get(m) or {}).get("kind") or "" for m in members
                          if (snap.get(m) or {}).get("left")
                          and not (snap.get(m) or {}).get("avoid")]
            agg2 = worst_kind(cool_kinds, "", strict=True)
            if agg2 == "request" and last_request:
                # 请求本身被拒：透上游原话，比一句「不可用」有用得多
                self.last_upstream_reason = last_request[1]
                return self.fail(last_request[0],
                              client_error_message(classify_text(last_request[1])),
                                 tried, None, "request")
            if agg2 and agg2 != "transient":
                return self.fail(KIND_TO_CODE.get(agg2, 503),
                                 "组 %s 没有可用成员（%s），等也不会自己好"
                                 % (group, KIND_TO_HUMAN.get(agg2, agg2)),
                                 tried, None, agg2)
            # 几种死局混在一起（比如一个没钱、一个模型没了）：说不清该让人先
            # 干什么，但也别骗人说「再等等就好」——直接讲明等没用
            return self.fail(503, "组 %s 没有可用成员（几种故障混着，等也不会自己好）"
                             % group, tried, None, "transient")
        if left:
            # 一个都没打出去（全在冷却）：只有全组异口同声才照实说，
            # 两种硬原因混着就降级成"过几秒再试"。
            snap = HEALTH.snapshot()
            # 只有真的在冷却里的成员才投票：降权/避让留下的 kind 是"这次抖了一下"，
            # 不是"它坏了"，拿它去拼最后那句话会吓到客户端
            cool_kinds = [(snap.get(m) or {}).get("kind") or "" for m in members
                          if (snap.get(m) or {}).get("left")
                          and not (snap.get(m) or {}).get("avoid")]
            agg2 = worst_kind(cool_kinds, "", strict=True)
            # 冷却原因一致时用真实类别：额度用尽就回 429，key 错就回 401。
            # 否则同一时刻同一组，先到的客户端收到 429、后到的收到 503，
            # 一个会退避、一个会立刻重试，行为莫名其妙。
            return self.fail(503, "组 %s 全在冷却，最快 %s 后恢复" % (group, human_left(left)),
                             tried, {"retry_after": left}, agg2 or "transient")
        if probing:
            return self.fail(503, "组 %s 正在恢复（别的会话在试），2 秒后再来" % group,
                             tried, {"retry_after": 2}, "transient")
        if last_request:
            self.last_upstream_reason = last_request[1]
            return self.fail(last_request[0], client_error_message(classify_text(last_request[1])),
                             tried, None, "request")
        return self.fail(502, "组 %s 里所有模型都失败了" % group, tried, None, last_kind or "other")

    def queue_keepalive(self):
        if self.headers_sent:
            self.write(b": keep-alive\n\n", comment=True)

    # ---- 非流式 ----
    def sample_speed(self, member, tok, ms, est, ttft=0.0, ttft_c=0.0):
        """真实请求跑完一轮：把这轮的 token 数/耗时/首字等待记在 Handler 上，写调用
        记录时一起落盘。自动测速的读数就是从这里算的（speed.auto_stats 读 LOG），
        不再单独维护一份滑窗——两份数据迟早早晚会对不上。
        ttft = 第一个真正发给客户端的字节（秒），ttft_c = 正文首字（秒，诊断用）。
        采样失败绝不能影响正常请求，所以整个包裹在 try 里。"""
        try:
            self.last_tok = int(tok or 0)
            self.last_est = bool(est)
            self.last_ttft = float(ttft or 0.0)
            self.last_ttft_c = float(ttft_c or 0.0)
        except Exception:
            pass

    def try_plain(self, member, body, deliver=True):
        log("试 %s" % member)
        cfg = self.cfg or CONFIG
        self.loop_cut = False      # Item 518：每趟清零
        t0 = time.time()          # 自动测速：请求真正发出的时刻
        with upstream(member, body, False,
                      budget=self.budget(), cfg=cfg) as resp:
            # 手动切断（Item 518）：非流式靠关连接把阻塞读打断。
            # 注意关的是底层 socket 而不是 resp：resp.close() 要拿读文件锁，
            # 读线程正阻塞在 readline 上时锁不放，这个回调就会把设置页的请求
            # 一起挂住（Windows 上实测阻塞到读超时）。sock.close() 立刻返回，
            # 阻塞读靠读超时兜底醒来后走切断收尾。
            def _cut_abort(r=resp):
                try:
                    r.fp.raw._sock.close()
                except Exception:
                    try:
                        r.close()
                    except Exception:
                        pass
            live_cut_attach(getattr(self, "live_id", None), _cut_abort)
            ctype = resp.headers.get("Content-Type") or ""
            # 非流式是一口气把整个回答吐出来的，生成期间上游一个字节都不发是正常的
            # （尤其是思考型模型）。所以等首字节要宽容，但也不能无限——连上之后
            # 一声不吭，基本就是卡死了，早切下一个比让用户干等两分钟强。
            first_wait = int(member_timeout(member, cfg)["plain_first"])
            b = self.budget()          # 整组快没时间了，就别让这一个成员独占
            if b:
                first_wait = int(max(2, min(first_wait, b)))
            read_timeout(resp, first_wait)
            first = resp.read(1)
            if not first:
                return False, "连上了但一个字都没返回", "transient"
            # 续读也要看整组 deadline：以前只看 request_timeout，单个成员能把
            # 整组总时限拖爆（实测限 5 秒的组跑了 12 秒），后面的请求全在排队陪等。
            # 这里只认 hard_deadline：保险丝（chain_timeout=0 时的兜底）不该把
            # 一个正在开口的慢成员掐死，它只负责拦住"再试下一个"。
            wait = float(member_timeout(member, cfg)["request"])
            if self.hard_deadline:
                left = self.hard_deadline - time.time()
                if left <= 2:
                    return False, "整组时间不够读完这个成员的返回", "transient"
                wait = min(wait, left)
            read_timeout(resp, wait)
            raw = first + resp.read()
        # 原始回复抓取（Item 517）：整包快照，排在 json 解析/字段规范化/DSML 清理/
        # 工具标记修复之前——页面「原始回复」弹层要的就是上游发来的原样。
        cap = getattr(self, "_rawcap", None)
        if cap is not None:
            cap.add_plain(member, raw)
        try:
            data = json.loads(raw.decode("utf-8", "ignore"))
        except Exception:
            snippet = raw[:120].decode("utf-8", "ignore").replace("\n", " ")
            return (False, "返回的不是 JSON（%s）%s"
                    % (ctype.split(";")[0] or "无类型", snippet), "transient")
        ok, kind, reason = judge(data)
        if not ok:
            return False, reason, kind
        # 学这个成员的思考形状（非流式整包响应）
        thinking_shape.observe(member, data)
        # 自动测速采样：在字段规范化之前抓原始 usage / 文本（规范化会剥思考）。
        # tok 优先上游明报的 output token（out_tokens 对「思考单列不并入
        # completion_tokens」的网关做兜底）；没有就读正文+思考原文估算。
        auto_tok, auto_est = 0, True
        try:
            u = data.get("usage") or {}
            n = out_tokens(u)
            if n > 0:
                auto_tok, auto_est = n, False
            # 完整用量（输入/输出/合计）原样留下：页面「最近调用」要按次看花费，
            # 只留输出 token 的话，一次 3 万字的请求看起来像只花了 200 token。
            self.last_usage = usage_fields(u)
        except Exception:
            self.last_usage = {}
        if not auto_tok:
            try:
                ch0u = (data.get("choices") or [{}])[0]
                msg0u = ch0u.get("message") or {}
                if isinstance(msg0u, dict):
                    raw_txt = (msg0u.get("content") or "") + (msg0u.get("reasoning_content")
                                                              or msg0u.get("reasoning") or "")
                    auto_tok = est_tokens(raw_txt) if isinstance(raw_txt, str) and raw_txt.strip() else 0
            except Exception:
                pass
        # 字段规范化（形状收敛，与供应商无关）：message.reasoning → reasoning_content
        try:
            ch0 = (data.get("choices") or [{}])[0]
            msg0 = ch0.get("message") or {}
            if isinstance(msg0, dict) and "reasoning" in msg0 and "reasoning_content" not in msg0:
                msg0["reasoning_content"] = msg0.pop("reasoning")
                ch0["message"] = msg0
        except Exception:
            pass
        split_embedded_think(data)      # <think> 内嵌正文 → reasoning_content
        # DSML 残片（DeepSeek 系的内部工具标记漏进正文）：先删干净。删完正文
        # 什么都不剩、也没有工具调用，就是这一轮白跑了——唤醒一次让它接着说。
        # 顺序不能反：先清残片、正文确认为空，再往下走。
        try:
            chd = (data.get("choices") or [{}])[0]
            msgd = chd.get("message") or {}
            junk = 0
            if isinstance(msgd, dict) and isinstance(msgd.get("content"), str):
                body_d, junk = strip_dsml_junk(msgd["content"])
                if junk:
                    msgd["content"] = body_d
                    chd["message"] = msgd
                    log("正文里删掉 %d 个 DSML 残片" % junk)
            # 正文里的非标工具调用标记（上游没认出来、原样当正文发了）：认出来就
            # 换成真的 tool_calls。必须排在唤醒判定前面——那条件里有「没有工具调用」，
            # 修出调用之后就不该再唤醒（模型已经调过工具了）。
            markup_hits = 0
            if cfg.get("tool_markup_repair", True):
                tool_names = _declared_tool_names(body)
                if tool_names:
                    fixed, markup_hits = repair_message(data, tool_names)
                    if fixed:
                        log("正文里的工具调用标记已修成 %d 个工具调用" % fixed)
                    elif markup_hits:
                        log("正文里有 %d 个工具调用标记没修出来，只删了标记" % markup_hits)
            if ((junk or markup_hits) and not (msgd.get("content") or "").strip()
                    and not msgd.get("tool_calls")
                    and not getattr(self, "_dsml_woke", False)):
                self._dsml_woke = True
                if cfg.get("dsml_wakeup", True):
                    log("整轮只有 DSML 残片，唤醒一次让它接着说")
                    return self.try_plain(member, dsml_wake_body(body, ""), deliver=deliver)
        except Exception:
            pass
        # 反向合并（LiteLLM 同款）：思考包进 content——只给 merge 模式。
        # Anthropic 客户端走独立 thinking block，不合并。
        if merge_reasoning_on() and not getattr(self, "_anthropic_mode", False):
            merge_thinking_into_content(data)
        # 思考字段单选收敛（形状收敛，与供应商无关）：分离/规范化后统一收敛到
        # 设置页选定的字段名（reasoning_content 默认 / reasoning），绝不双发——
        # 「思考不下发」打开时两个思考字段都剥掉，思考就地消化。
        try:
            ch0 = (data.get("choices") or [{}])[0]
            msg0 = ch0.get("message") or {}
            if isinstance(msg0, dict):
                want = (CONFIG.get("reasoning_field") or "reasoning_content")
                other = "reasoning_content" if want == "reasoning" else "reasoning"
                changed = False
                if want in msg0 and other in msg0:
                    msg0.pop(other, None)
                    changed = True
                elif other in msg0 and want not in msg0:
                    msg0[want] = msg0.pop(other)   # 只带对方字段：改名到选定字段
                    changed = True
                if CONFIG.get("drop_thinking"):
                    for k in ("reasoning_content", "reasoning"):
                        if k in msg0:
                            msg0.pop(k, None)
                            changed = True
                if changed:
                    ch0["message"] = msg0
        except Exception:
            pass
        data["model"] = getattr(self, "requested_model", data.get("model"))
        try:
            self.last_text = ((data.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
        except Exception:
            self.last_text = ""
        if deliver:
            self.send_json(200, data, headers=self.trace_headers(member))
        if auto_tok > 0:
            # 耗时钳到至少 1ms：缓存命中/极快回包整轮可能 <1ms，取整成 0 的话
            # 这行会被 auto_stats 的 ms<=0 静默跳过，白白丢样本（与手动测速同口径）
            self.sample_speed(member, auto_tok,
                              max(1, int((time.time() - t0) * 1000)), auto_est)
        return True, "", ""

    # ---- 流式 ----
    def _dsml_wake(self, member, body, said, cfg, wait0):
        """整轮只剩 DSML 残片（模型想调工具、标记没发干净就收场）→ 再要一次
        「接着说」。成功返回新的响应对象，失败返回 None（调用方照常收场）。

        这里只做「能不能再要一次」，改不改已发出去的内容不归它管——那时还
        一个字都没发（d_out 为空），所以补一条 user 提示是安全的。"""
        wb = dsml_wake_body(body, said)
        try:
            resp = upstream(member, wb, True, budget=self.budget(), cfg=cfg, trace=self._stream_trace)
            read_timeout(resp, wait0)
            return resp
        except Exception as e:
            # 唤醒是补救，不是主路径：要不到就按原来的结局收场，别把它变成新错误
            log("唤醒请求没发出去（%s），按原结局收场" % explain(e))
            try:
                if isinstance(e, urllib.error.HTTPError):
                    e.close()
            except Exception:
                pass
            return None

    def _truncate_error(self, pending_tool):
        """只有工具帧仍留在网关时，才能确认这次调用没有执行。"""
        if pending_tool:
            return {"error": {
                "message": "上游中途断开，工具调用被切断、没有执行；以上内容不完整，"
                           "请重新发起这次工具调用",
                "type": "server_error", "code": "upstream_truncated"}}
        return {"error": {
            "message": "上游中途断开，以上内容可能不完整",
            "type": "server_error", "code": "upstream_truncated"}}

    def finish_truncated(self):
        """只在没有下一次派发时结束当前 SSE 响应。"""
        payload = self.recovery.terminal
        self.recovery.terminal = None
        if payload:
            self.write(b"data: " + json.dumps(payload, ensure_ascii=False).encode("utf-8") + b"\n\n")
            self.write(b"data: [DONE]\n\n")

    def try_stream(self, member, body):
        recovery = self.recovery
        trace = self._stream_trace
        cont_tail = recovery.prefix or None
        replay = TextReplay()
        log("试 %s（流式）" % member)
        cfg = self.cfg or CONFIG
        # 这三个都是「这一趟」的结论，每趟开头清零：续写是第二趟，上一趟的截断
        # 不清掉的话，第二趟跑通了也会被主循环当成截断（truncated 还是 True）
        self.truncated = False
        self.stream_error = None
        self.stream_error_kind = ""
        self.loop_cut = False      # Item 518：每趟清零，只有本趟切断才算数
        tc_reject = False
        # 思考打转防范（Item 518）：盯思考流的同段重复，正文永不进这里
        loop_det = (loopguard.ThinkingLoopDetector(cfg.get("loop_repeat_threshold"))
                    if cfg.get("loop_guard", True) else None)
        loop_cut = False           # 本趟思考打转被切断
        manual_cut = False         # 用户在设置页手动切断
        mt = member_timeout(member, cfg)
        silent = mt["silent"]
        total = mt["request"]
        t0 = time.time()          # 自动测速：请求真正发出的时刻
        started, buf = False, []
        saw_content, think_buf = False, []
        saw_tool = False         # 本轮出现过工具调用：工具调用也是「有输出」，不补正文
        # 工具调用先扣住：碎帧不实时下发，收到「上游说完了」（finish_reason 或 [DONE]）
        # 再一次性放出去。
        tc_hold_on = bool(cfg.get("hold_tool_calls", True))
        batch = ToolBatch()
        held_since = None
        last_heartbeat = time.monotonic()
        attempt_done = threading.Event()
        client_left = threading.Event()
        auto_text, auto_think = [], []   # 自动测速：累计正文/思考原文（规范化前）
        # 首字等待：第一段正文到达的时间；整轮只有思考时退回第一段思考的时间
        ttft_content, ttft_think = 0.0, 0.0
        # 进行中行的实时 token：正文+思考原文先攒进缓冲，250ms 才解析一次刷进 LIVE，
        # 热路径每帧只是字符串拼接，绝不每帧去抢 LIVE_LOCK
        self._live_last = 0.0
        self._live_chunk = ""            # 待刷的原文缓冲（节流到期一次性喂 live_text）
        auto_usage = 0                   # 上游若在流末发 usage，用它更准
        auto_use = {}                    # 流末那一帧的完整 usage（输入/输出/合计）
        saw_finish = False
        rep_last, rep_n = "", 0     # 复读检测：上一块内容 / 连续相同计数
        # 续写开头：上游常把已经说过的话重说一遍，所以先把开头扣住比对，裁掉复述的部分。
        # cont_cut < 0 = 还没比完；cont_tail 为 None 表示这一趟不是续写。
        cont_hold, cont_cut = [], -1
        # <think> 分离状态机：s_tail 扣着可能被切半的标签、s_in_think 在标签里、
        # s_split_any = 已经分离出过思考（补正文的兜底就别再掺和，免得思考重复）
        s_tail, s_in_think, s_split_any = "", False, False
        s_think_out = ""        # 分离出的思考（独立缓冲，不与上游结构化思考混流）
        # DSML 残片过滤（DeepSeek 系的内部工具标记漏进正文）：带尾巴缓存的
        # 状态机放在 thinking 模块里，这里只管喂/收。d_out 记真正发出去的正文，
        # 用来判断「这一轮是不是什么都没干、只漏了几个标记」。
        d_flt = DsmlFilter()
        d_out = []
        # 正文里的非标工具调用标记：认出来就造真调用，认不出就只删标记。
        # 工具名白名单取请求里声明过的——没声明工具就完全不动手。
        m_flt = MarkupFilter(_declared_tool_names(body),
                            bool(cfg.get("tool_markup_repair", True)))
        m_idx = 0               # 合成调用已经用掉几个序号
        woke = 0                # 已经自动唤醒过几次（最多 1 次，防死循环）
        # 反向合并（LiteLLM 同款）：思考包进 content——首帧前缀 <think>，
        # 首个正文帧前补 </think>，全程没正文就流末补闭合。状态只有两个
        # Anthropic 客户端走的是 Messages 协议，思考必须作为独立的
        # thinking block 走 content_block_delta，不能塞进正文 content 里，
        # 所以 Anthropic 模式强制 merge_mode 为 False（否则 merge 逻辑会把
        # 思考包进 <think> 标签再拼进 content，客户端看到的就是纯文本了）
        merge_mode = merge_reasoning_on() and not getattr(self, "_anthropic_mode", False)
        mst = {"open": False, "body": False}   # <think> 已开 / </think> 已补
        model_name = getattr(self, "requested_model", "")
        # 思考碎片归并（见 thinking.ThinkingFragmentMerger）：思考段之后漏到正文通道的第一帧
        # 先扣住，下一帧到达时定性它到底是没想完的思考还是真正文。merge 模式思考被包进
        # content、通道信息在网关内部就没了；drop 模式没有思考通道可并回——判据无从
        # 施加，这两种情况不启用（每轮尝试起一份新的，天然按响应重置）。
        # 续写接手（cont_tail）、断流接手（recovery.error）的正文本身会被上游重放，
        # 这时扣帧只会和 replay 复述去重 / 续写去重打架，一律不启用；anthropic 路同理。
        frag_on = ((not merge_mode) and thinking_forwardable()
                   and cont_tail is None and not recovery.error
                   and not getattr(self, '_anthropic_mode', False))
        frag = ThinkingFragmentMerger()

        def think_out_frame(text):
            """分离思考该发的帧：drop→None；merge→包进 content（首帧加 <think>）；
            单选→think_frame_bytes。"""
            if not isinstance(text, str) or not text.strip():
                return None
            if not thinking_forwardable():
                return None
            if merge_mode:
                if mst["open"] and mst["body"]:
                    # 正文已闭合后又来一段思考（上游穿插输出）：重开一段 <think>，
                    # 不能裸拼进正文——否则思考文本没标签直接混在答案中间
                    prefix = "<think>"
                    mst["body"] = False     # 新段未闭合，后续正文帧会再补 </think>
                elif mst["open"]:
                    prefix = ""             # 本段还没闭合，继续写
                else:
                    prefix = "<think>"
                mst["open"] = True
                return b"data: " + json.dumps(
                    {"id": "chatcmpl-chain", "object": "chat.completion.chunk",
                     "model": model_name,
                     "choices": [{"index": 0, "delta": {"content": prefix + text},
                                  "finish_reason": None}]},
                    ensure_ascii=False).encode("utf-8") + b"\n\n"
            return think_frame_bytes(text, model_name)

        def body_tail_frame(text):
            """尾巴正文帧：merge 模式下思考还开着就补 </think> 前缀。"""
            txt = text
            if merge_mode and mst["open"] and not mst["body"]:
                txt = "</think>" + txt
                mst["body"] = True
            return b"data: " + json.dumps(
                {"id": "chatcmpl-chain", "object": "chat.completion.chunk",
                 "model": model_name,
                 "choices": [{"index": 0, "delta": {"content": txt},
                              "finish_reason": None}]},
                ensure_ascii=False).encode("utf-8") + b"\n\n"
        def send_stream_headers():
            with self._response_lock:
                if self.headers_sent:
                    return
                try:
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                    self.send_header("Cache-Control", "no-cache")
                    self.send_header("Connection", "close")
                    self.send_header("Access-Control-Allow-Origin", "*")
                    self.send_header("Access-Control-Expose-Headers",
                                     "x-router-used, x-router-tries, x-router-chain, x-router-request-id")
                    if trace is not None:
                        self.send_header('x-router-request-id', trace.request_id)
                    for key, value in self.trace_headers(member).items():
                        self.send_header(key, value)
                    self.end_headers()
                except _WRITE_GONE as exc:
                    raise ClientGone("发送响应头时客户端断开") from exc
                self.close_connection = True
                self.headers_sent = True
                if trace is not None:
                    trace.event('downstream', 'http_status', status=200)

        def begin_stream():
            nonlocal started, buf
            send_stream_headers()
            for frame in buf:
                self.write(frame)
            buf = []
            started = True

        def cont_release():
            """续写开头扣着的那段：按比对结果发出去，被复述的部分裁掉。"""
            nonlocal cont_cut, cont_hold
            if cont_cut >= 0 or cont_tail is None:
                return
            held = "".join(cont_hold)
            rest = recovery.trim_echo(held)
            cont_cut = len(held) - len(rest)
            if trace is not None and cont_cut:
                trace.event('router', 'continuation_echo_removed', chars=cont_cut)
            cont_hold = []
            if rest:
                # 不能用 rest.strip():纯空白的续写开头也是正文，丢了下游会少一段
                begin_stream()      # 整段都被扣着时头还没发，先发头再写正文
                self.write(body_tail_frame(rest))
                d_out.append(rest)      # 真正发出去的正文，续写前缀要算上它

        def emit_body(text):
            if not text:
                return
            if cont_tail is not None and cont_cut < 0:
                cont_hold.append(text)
                if recovery.echo_ready(''.join(cont_hold)):
                    cont_release()
            else:
                begin_stream()
                self.write(body_tail_frame(text))
                d_out.append(text)

        def frag_body_now(held):
            """把定案成正文的一段立刻发出去（不再进碎片归并状态机）。"""
            nonlocal saw_content
            # 扣住只是推迟发，丢字和通道定性都还没做：发出前照样过同流复述去重
            # （replay）和 DSML 残片过滤（d_flt），不然被上游重放的同一段会再发一遍。
            # 扣住的这段到帧时已经喂过一次 replay（正文帧那一路），这里只认领复述：
            # record=False 保留去重、不再重复记账（重复记账会把复述窗口搞错）。
            held = replay.feed(held, record=False)
            if held:
                held = d_flt.feed(held)
            if not held:
                return
            frame0 = body_tail_frame(held)
            if started:
                self.write(frame0)
            else:
                buf.append(frame0)     # 头还没发：排进首帧缓冲，跟原有出字判断走
            d_out.append(held)
            saw_content = True
        
        def release_tc_hold():
            nonlocal held_since
            # 开始写入后即使后面的帧写失败，也不能重放。
            if not batch.complete():
                return False
            held_since = None
            begin_stream()
            recovery.delivered = True
            if trace is not None:
                trace.event('router', 'tool_delivery', frames=len(batch.frames))
            for frame in batch.frames:
                self.write(frame)
            batch.frames.clear()
            return True

        def keep_stream_alive():
            nonlocal last_heartbeat
            try:
                while not attempt_done.wait(0.5):
                    with self._response_lock:
                        if attempt_done.is_set():
                            return
                        now = time.monotonic()
                        if self.headers_sent:
                            due = (held_since is not None or recovery.error) and (
                                now - last_heartbeat >= HEARTBEAT_INTERVAL)
                        else:
                            due = held_since is not None and now - held_since >= TOOL_HEARTBEAT_DELAY
                        if due:
                            send_stream_headers()
                            self.queue_keepalive()
                            last_heartbeat = now
            except ClientGone:
                client_left.set()

        # 首字等待也受整组 deadline 约束：组只剩 3 秒，就别让成员用满 45 秒静默额
        # deadline 不够时在 upstream() 之前就退出——先建连再检查会把已经发出
        # 请求的连接整个漏掉（旧版就栽在这，try_plain 用 with 是成对的）
        wait0 = float(silent)
        if self.hard_deadline:
            left = self.hard_deadline - time.time()
            if left <= 0 or (left <= 2 and not recovery.error):
                return False, "整组时间不够等这个成员出字", "transient"
            wait0 = min(wait0, left)
        resp = None

        def dsml_wake_now():
            """这一轮是不是「只漏了几个 DSML 标记、什么都没干」。
            是的话关掉旧连接，换个请求再要一次「接着说」，成功返回 True。
            判定条件故意收紧——误判的代价是整个任务被重说一遍：
              · 真的删掉过标记（没标记就不关我们事）
              · 一个字正文都没发出去（有正文说明它干过活了，删掉标记就够）
              · 没出现过工具调用（有工具调用说明它正常工作，标记只是尾巴）
              · 还没唤醒过，上游也没报过错
            """
            nonlocal resp, d_flt, d_out, think_buf, woke, m_flt, m_idx
            nonlocal s_tail, s_in_think, s_split_any, s_think_out
            nonlocal saw_finish, rep_last, rep_n, buf
            if (woke or not (d_flt.dropped or m_flt.dropped) or saw_tool
                    or "".join(d_out).strip() or self.stream_error
                    or self.truncated):
                return False
            if not cfg.get("dsml_wakeup", True):
                return False
            if self.hard_deadline and self.hard_deadline - time.time() <= 5:
                log("整组快到期，不再唤醒，直接收场")
                return False
            woke += 1
            if trace is not None:
                trace.event('router', 'dsml_wake')
            log("%s 整轮只有坏标记（%d 个 DSML 残片 + %d 个工具调用标记），唤醒一次让它接着说"
                % (member, d_flt.dropped, m_flt.dropped))
            try:
                resp.close()
            except Exception:
                pass
            q = float(member_timeout(member, cfg)["silent"])
            if self.hard_deadline:
                q = max(2.0, min(q, self.hard_deadline - time.time()))
            new = self._dsml_wake(member, body, "", cfg, q)
            if new is None:
                return False
            resp = new
            # 新一轮从零开始算：上一轮的思考/标记不该混进来
            d_flt, d_out = DsmlFilter(), []
            m_flt = MarkupFilter(_declared_tool_names(body),
                                bool(cfg.get("tool_markup_repair", True)))
            m_idx = 0
            think_buf = []
            s_tail, s_in_think, s_split_any, s_think_out = "", False, False, ""
            saw_finish, rep_last, rep_n = False, "", 0
            if not started:
                buf = []
            return True

        # 整轮上限：silent 只管「两帧之间静默多久」，挡不住「每隔 40 秒挤一帧」的
        # 细水长流——那种上游能永远读下去，线程/并发名额/上游连接一直占着，客户端
        # 看到请求永不结束。request_timeout（页面上叫「一个成员最长读多久」）就是
        # 这个整轮总时长上限，必须真的用上。整组有时限时，取二者更早的。
        # 续期三件套：出字流畅的成员不该被总时长腰斩，但也不能放开到无限——
        #   · flow_gate：「流畅」的判定线，帧间隔 ≤ 它才算流畅。取 min(silent, 10)
        #     是防 silent 被配得很大时，细水长流（比如 40 秒挤一帧）钻进续期通道；
        #   · abs_end：绝对封顶，总时长最多 4 倍（默认 360×4 = 24 分钟），流畅
        #     到顶也走不到第 25 分钟——防线从「时间一刀切」换成「总预算」；
        #   · hard_deadline：整组有时限时（chain_timeout>0）仍然组优先，续期
        #     永远越不过它。
        abs_end = t0 + total * 4
        flow_gate = min(float(silent), 10.0)
        last_line = t0
        hard_end = t0 + total
        if self.hard_deadline:
            hard_end = min(hard_end, self.hard_deadline)
        if tc_hold_on or recovery.error:
            threading.Thread(target=keep_stream_alive, daemon=True, name="sse-heartbeat").start()
        try:
            resp = upstream(member, body, True, budget=self.budget(), cfg=cfg, trace=trace)
            # 手动切断（Item 518）：关闭动作挂进进行中登记，设置页随时可触发。
            # 关底层 socket 而不是 resp：resp.close() 要拿读文件锁，读线程阻塞
            # 在 readline 上时锁不放，会把设置页的请求一起挂住（见 try_plain 注释）。
            def _cut_abort(r=resp):
                try:
                    r.fp.raw._sock.close()
                except Exception:
                    try:
                        r.close()
                    except Exception:
                        pass
            live_cut_attach(getattr(self, "live_id", None), _cut_abort)
            read_timeout(resp, wait0)
            while True:
                cev = getattr(self, "_cut_event", None)
                if cev is not None and cev.is_set():
                    manual_cut = True
                    break
                if client_left.is_set():
                    raise ClientGone("等待接手时客户端已断开")
                # 每轮先把 readline 的超时收敛到「整轮还剩多少」：
                #  · 还剩很多 → 仍是 silent，两帧间隔照旧只受静默约束；
                #  · 快到期   → 缩到剩余秒数，到点必然抛超时，不会因为上游一直
                #               每 40 秒挤一帧就永远读下去；
                #  · 已到期   → 立刻收手：没出过字就换人，出过字就按断流收尾。
                remain = hard_end - time.time()
                if remain <= 0:
                    if trace is not None:
                        trace.event('router', 'deadline', scope='member_or_chain')
                    if not started and not batch.frames and not cont_hold:
                        return False, "整轮 %ds 没出字" % int(total), "transient"
                    # 消息报真实耗时而不是 total：出字流畅的成员会续期，到点
                    # 掐断时实际已经跑了 4 倍总时长，报 total 会让人看不懂
                    ran = int(time.time() - t0)
                    log("流式整轮超过 %ds，按断流收尾" % ran)
                    self.stream_error = {
                        "message": "这个成员整轮超过 %ds，已按断流收尾（内容可能不完整）"
                                   % ran,
                        "type": "server_error", "code": "member_timeout"}
                    self.stream_error_kind = "transient"
                    break
                read_timeout(resp, min(float(silent), remain))
                try:
                    line = resp.readline()
                except (TimeoutError, socket.timeout):
                    if remain <= float(silent):
                        # 本次读超时用的是整轮剩余预算，回到上面的整轮收尾。
                        hard_end = time.time()
                        continue
                    if trace is not None:
                        trace.event('upstream', 'read_error', cause='timeout')
                    # 读超时：注意 http.client 的坑——socket 一旦超时，这条连接就废了，
                    # 再读只会抛 OSError「cannot read from timed out object」，
                    # 所以这里没有「再等等」的余地。没出过字就换人；出过字就按
                    # 断流收尾（下面的收尾逻辑会补截断错误帧 + [DONE]）
                    if not started and not batch.frames and not cont_hold:
                        return False, "静默 %ds 没出字" % silent, "transient"
                    log("流式读超时，连接不可再读，按断流收尾")
                    break
                except (http.client.HTTPException, OSError) as e:
                    if trace is not None:
                        trace.event('upstream', 'read_error', cause=transport_failure(e))
                    # 上游把连接掰断（RST / IncompleteRead / chunked 解码炸）：这和
                    # 「读完了却没收到 finish 帧」是同一件事——话只说了一半。以前它
                    # 一路逃到主循环，而主循环在「头已发」时既不能原地重试也不能
                    # 换人，最后会往同一个还活着的响应里再写一个 200 状态行，报文
                    # 直接坏掉。在这儿接住，它就能和别的断流一样走收尾（并交给
                    # 续写逻辑）。客户端偏偏在这会儿走了才是另一回事，那必须照旧外抛。
                    if self.client_gone():
                        raise ClientGone("客户端在读流途中断开")
                    log("上游连接中断（%s），按断流收尾" % e.__class__.__name__)
                    break
                # 原始帧抓取（Item 517）：每一行在任何处理之前快照，保留上游
                # 原样（含注释行/空行，那就是原始流的一部分）。
                _cap = getattr(self, "_rawcap", None)
                if _cap is not None:
                    _cap.add_stream_line(member, line)
                if not line:
                    if trace is not None and trace.upstream_protocol == 'openai':
                        trace.event('upstream', 'eof')
                    # 上游没发 [DONE] 就断：先看要不要唤醒，不唤醒再往下收场
                    if dsml_wake_now():
                        continue
                    break
                # 出字流畅 → 续期：每收到一帧把整轮窗口重置为 now+total，
                # 被 abs_end（4 倍封顶）和整组 hard_deadline 双重夹住，不可能
                # 无限占用并发槽。未出字不续期——「整轮 N 秒没出字就换人」的
                # 原防线原样保留；帧间隔超过 flow_gate 也不续——细水长流的上游
                # 还是会被原来的总时长掐断。
                now = time.time()
                if started and (now - last_line) <= flow_gate:
                    hard_end = now + total
                    if self.hard_deadline:
                        hard_end = min(hard_end, self.hard_deadline)
                    hard_end = min(hard_end, abs_end)
                last_line = now
                if not line.startswith(b"data:"):
                    continue
                chunk = line[5:].strip()
                if trace is not None:
                    trace_stage = ('after_upstream_translation' if trace.upstream_protocol == 'anthropic'
                                   else 'upstream')
                if chunk == b"[DONE]":
                    if trace is not None:
                        trace.frame(trace_stage, chunk)
                    saw_finish = True
                    emit_body(replay.flush())
                    cont_release()
                    if batch.frames and not release_tc_hold():
                        tc_reject = True
                        break
                    # 有的上游不发 finish_reason 帧直接 [DONE]：分离缓冲里扣着的
                    # 尾巴（可能正好是半个标签前缀，比如正文以 "<th" 结尾）要在这
                    # 里冲出去，不然正文的最后几个字就悄悄丢了
                    if s_tail:
                        if s_in_think:
                            s_think_out += s_tail
                            s_split_any = True     # 分离过思考：drop 时不发帧也不许 fill 补正文
                            if s_think_out.strip():
                                tf = think_out_frame(s_think_out)
                                if tf:
                                    if started:
                                        self.write(tf)
                                    else:
                                        buf.append(tf)
                            s_think_out = ""
                        elif s_tail.strip():
                            cf = body_tail_frame(s_tail)
                            saw_content = True
                            if started:
                                self.write(cf)
                                d_out.append(s_tail)
                            else:
                                buf.append(cf)
                        s_tail, s_in_think = "", False
                    if dsml_wake_now():
                        continue
                    break
                # 帧与帧的分隔是「空行」。上游发的是 "data: {...}\n\n"，而 readline
                # 只读到前一段，那个空行会被下面的 startswith 判断丢掉。要是原样转发，
                # 客户端会把这些 data 行当成同一个事件拼在一起，json.loads 直接失败，
                # 整段流就废了（按 SSE 规范，多行 data 是拼接而不是分帧）。
                # 所以这里自己把空行补回来，顺便统一掉上游可能用的 \r\n。
                line = b"data: " + chunk + b"\n\n"
                try:
                    obj = json.loads(chunk)
                except Exception:
                    if trace is not None:
                        trace.event(trace_stage, 'invalid_frame', bytes=len(chunk))
                    log("上游有一帧不是合法 JSON，已跳过（%d 字节）" % len(chunk))
                    continue
                if trace is not None:
                    trace.frame(trace_stage, chunk, obj)
                # 流里塞 error：这是上游明确说自己错了，比任何文本猜测都可靠
                if isinstance(obj, dict) and obj.get("error"):
                    err = obj["error"]
                    msg = str(err.get("message") if isinstance(err, dict) else err)[:150]
                    sk = kind_from_error_obj(err)
                    loop_err = is_reasoning_loop_text(msg)
                    # 流内 error 也可能是超长（枚举表把它归 request）：
                    # 认出来才能走裁剪重试，别跟 HTTPError 头部路径行为分裂
                    if (not sk or sk == "request") and is_context_exceeded(msg):
                        sk = "context"
                    # 风控最优先：枚举说 transient、正文却在说封禁/违规时按风控走
                    if sk != "context" and (sk == "risk" or is_risk_text(msg)):
                        sk = "risk"
                    # 思考死循环：软故障，换人重试即可；文案后面再收成一句人话
                    if loop_err:
                        sk = "transient"
                    code = err.get("code") if isinstance(err, dict) else None
                    sk = sk or classify_text(msg)
                    if sk == "other" and (code == "upstream_truncated" or re.search(
                            r"\b(?:ECONNRESET|ETIMEDOUT|EPIPE)\b|connection reset|socket hang up",
                            msg, re.IGNORECASE)):
                        sk = "transient"
                    if not started and not batch.frames and not cont_hold:
                        return False, msg, sk
                    self.stream_error = {"message": clean_reason(msg),
                                         "type": KIND_TO_TYPE.get(sk, "server_error"),
                                         "code": ("reasoning_loop" if loop_err
                                                  else code if isinstance(code, str) else sk)}
                    log("上游在流里报错：%s" % msg)
                    self.stream_error_kind = sk
                    break
                delta = ((obj.get("choices") or [{}])[0] or {}).get("delta") or {}
                # 学这个成员的思考形状（在字段规范化之前看原始帧）
                if isinstance(delta, dict):
                    thinking_shape.observe(member, obj)
                # 自动测速：在字段规范化之前累计原始 usage / 正文 / 思考。
                # usage 走流末帧（out_tokens 含思考兜底），没有就靠文本估。
                try:
                    u = obj.get("usage") or {}
                    n = out_tokens(u)
                    if n > 0:
                        auto_usage = n
                    # 顺手把整份 usage 留下：同一帧里本来就有 prompt_tokens，
                    # 以前只挑走 completion_tokens，输入那一半就丢了
                    if isinstance(u, dict) and u:
                        auto_use = dict(u)
                except Exception:
                    pass
                if isinstance(delta, dict):
                    pc = delta.get("content")
                    if isinstance(pc, str) and pc:
                        auto_text.append(pc)
                        if not ttft_content:
                            ttft_content = time.time() - t0
                    th = thinking_text(delta)
                    if th:
                        auto_think.append(th)
                        if not ttft_think:
                            ttft_think = time.time() - t0
                        # 思考打转防范（Item 518）：规范化前的原文喂探测器
                        if loop_det is not None and loop_det.feed(th):
                            loop_cut = True
                            break
                    # 进行中 token：正文+思考原文都算（口径同 est_tokens），先攒进缓冲，
                    # 到 250ms 才解析一次刷进 LIVE，热路径上每帧只是字符串拼接
                    if pc and isinstance(pc, str):
                        self._live_chunk += pc
                    if th:
                        self._live_chunk += th
                    _now = time.time()
                    if self._live_chunk and _now - self._live_last >= LIVE_SYNC_MS / 1000.0:
                        live_text(getattr(self, "live_id", None), self._live_chunk)
                        self._live_chunk = ""
                        self._live_last = _now
                fr_now = ((obj.get("choices") or [{}])[0] or {}).get("finish_reason")
                if fr_now:
                    saw_finish = True
                    # 本帧也可能含最后一段参数。处理完 delta 才能校验和放行。
                    if fr_now == "tool_calls":
                        saw_tool = True
                # 复读检测（LiteLLM raise_on_model_repetition 同思路）：上游
                # 进入复读循环时，正文会以同一块内容无限重复。等到流耗尽或
                # 客户断开才发现就晚了——连续 N 个相同 chunk 直接按断流收尾
                # （错误帧 + 截断记账换人），别让客户端刷一屏重复垃圾。
                rep_c = delta.get("content")
                if isinstance(rep_c, str) and len(rep_c) > 2:
                    if rep_c == rep_last:
                        rep_n += 1
                    else:
                        rep_last, rep_n = rep_c, 1
                    if rep_n >= 100 and not self.stream_error:
                        log("上游疑似复读循环（连续 %d 个相同 chunk），掐断" % rep_n)
                        self.stream_error = {"message": "上游复读循环，内容已截断",
                                             "type": "server_error",
                                             "code": "upstream_repetition"}
                        self.stream_error_kind = "other"
                        break
                # 不带正文的帧（role/finish/usage/空 delta）不清零：上游夹
                # keep-alive 帧时复读计数不该丢，不然永远凑不满阈值
                # 先捕获思考（merge 模式下面字段会被删掉，包装进 content）
                think = thinking_text(delta)
                # 工具调用也算「这一轮有输出」：模型想完直接调工具、不写正文就不写。
                calls = delta.get("tool_calls")
                legacy_call = delta.get("function_call")
                if legacy_call and not calls:
                    calls = [{"function": legacy_call}]
                if calls:
                    saw_tool = True
                terminal_frame = bool(calls or fr_now)
                if think and not delta.get("content"):
                    if replay.matched:
                        emit_body(replay.flush())
                    replay.boundary()
                if terminal_frame and not delta.get("content"):
                    emit_body(replay.flush())
                # 字段规范化：①单选收敛——统一到设置页选定的字段名，对方字段
                # 剥掉，绝不双发；②「思考不下发」与「反向合并」都是两个思考
                # 字段都剥（drop 是就地消化；merge 是换到 content，见下方注入）
                changed = False
                if isinstance(delta, dict):
                    rc, r = delta.get("reasoning_content"), delta.get("reasoning")
                    if rc is not None or r is not None:
                        if merge_mode or CONFIG.get("drop_thinking"):
                            delta.pop("reasoning_content", None)
                            delta.pop("reasoning", None)
                        else:
                            want = (CONFIG.get("reasoning_field") or "reasoning_content")
                            other = "reasoning_content" if want == "reasoning" else "reasoning"
                            if delta.get(other) is not None:
                                delta.pop(other, None)
                            val = (delta.get(want) if want in delta else None)
                            if val is None:
                                delta[want] = (rc if rc is not None else r)
                        changed = True
                    if changed:
                        obj["choices"][0]["delta"] = delta
                        line = b"data: " + json.dumps(obj, ensure_ascii=False).encode("utf-8") + b"\n\n"
                piece = delta.get("content")
                # <think> 内嵌标签分离：正文 piece 先过状态机，
                # 思考部分以 reasoning_content 帧发给客户端（标准 DeepSeek 形状）
                think_frame = None
                text_piece = piece
                d_added = False
                think_arrived = False     # 本帧有没有出现思考通道（碎片归并定性用）
                if isinstance(piece, str) and piece:
                    out = []
                    s_buf = s_tail + piece
                    # 快路径：中间没有完整标签、尾部也不是被切半的标签前缀，
                    # 直接整段透传（s_tail 非空时必含 "<thi"，那时走不到这里）
                    if (not s_in_think and not THINK_OPEN.search(s_buf)
                            and _tag_prefix_len_any(s_buf) == 0):
                        s_tail = ""
                        text_piece = s_buf
                    else:
                        while s_buf:
                            if s_in_think:
                                m = THINK_CLOSE.search(s_buf)
                                if m:
                                    s_think_out += s_buf[:m.start()]
                                    s_buf = s_buf[m.end():]
                                    s_in_think = False
                                else:
                                    k = _tag_prefix_len_any(s_buf, closing=True)
                                    if k:
                                        s_think_out += s_buf[:-k]
                                        s_buf = s_buf[-k:]
                                    else:
                                        s_think_out += s_buf
                                        s_buf = ""
                                    break       # 整段都是思考（或留尾巴等下一帧）
                            else:
                                m = THINK_OPEN.search(s_buf)
                                if m:
                                    out.append(s_buf[:m.start()])
                                    s_buf = s_buf[m.end():]
                                    s_in_think = True
                                else:
                                    k = _tag_prefix_len_any(s_buf)
                                    if k:
                                        out.append(s_buf[:-k])
                                        s_buf = s_buf[-k:]
                                    else:
                                        out.append(s_buf)
                                        s_buf = ""
                                    break
                        s_tail = s_buf
                        text_piece = "".join(out)
                    # DSML 残片：漏进正文的 DeepSeek 内部工具标记，删掉再发。
                    # 尾巴上可能是半个标记，先扣着（下一帧拼全再判）
                    if isinstance(text_piece, str) and text_piece:
                        if not think:
                            text_piece = replay.feed(text_piece)
                        if terminal_frame:
                            text_piece += replay.flush()
                        text_piece = d_flt.feed(text_piece)
                        # 正文里的非标工具调用标记：认出来就攒成真调用，交给下面的
                        # tool_calls 扣留/校验/放行（客户端看到的就是标准帧）；认不出
                        # 就只删标记，留给唤醒/换人兜底。
                        if text_piece and m_flt.enabled:
                            text_piece = m_flt.feed(text_piece)
                            got = m_flt.take_calls()
                            if got:
                                calls = list(calls or []) + as_tool_calls(
                                    got, start=m_idx, index_base=MARKUP_INDEX_BASE)
                                m_idx += len(got)
                                terminal_frame = True
                                saw_tool = True
                                if isinstance(delta, dict):
                                    delta["tool_calls"] = calls
                                    line = (b"data: " + json.dumps(obj, ensure_ascii=False)
                                            .encode("utf-8") + b"\n\n")
                        if text_piece:
                            d_out.append(text_piece)
                            d_added = True
                    if text_piece != piece:
                        if text_piece:
                            delta["content"] = text_piece
                        else:
                            delta.pop("content", None)
                        line = b"data: " + json.dumps(obj, ensure_ascii=False).encode("utf-8") + b"\n\n"
                    if s_think_out:
                        s_split_any = True     # 分离过思考：drop 时不发帧也不许 fill 补正文
                        think_arrived = True
                        tf = think_out_frame(s_think_out)
                        if tf:
                            think_frame = tf
                        s_think_out = ""
                if isinstance(text_piece, str) and text_piece.strip():
                    saw_content = True
                if think:
                    if merge_mode:
                        # 反向合并：上游结构化思考也包进 content（首帧 <think>、
                        # 流末统一补 </think>），不再进 fill 缓冲
                        tfm = think_out_frame(think)
                        if tfm:
                            think_frame = tfm if not think_frame else think_frame + tfm
                        saw_content = True     # 已合并成正文，本帧算正文
                    else:
                        think_buf.append(think)
                        think_arrived = True
                # 流式每一帧的 model 也统一成客户端请求的名字，
                # 否则界面上会看到模型名变成了上游的真名，像请求串了一样
                want = getattr(self, "requested_model", "")
                if want and obj.get("model") and obj["model"] != want:
                    obj["model"] = want
                    line = b"data: " + json.dumps(obj, ensure_ascii=False).encode("utf-8") + b"\n\n"
                if frag_on and think_arrived and frag.pending:
                    # 下一帧是思考：扣住的那帧定案成思考，并进思考通道先发
                    held_t = frag.thinking()
                    hf = think_out_frame(held_t) if held_t else None
                    if hf:
                        think_frame = hf if not think_frame else hf + think_frame
                elif frag_on and think_arrived:
                    # 见过思考了：此后正文第一帧要扣住（碎片归并）
                    frag.see_thinking()
                if think_frame:
                    if started:
                        self.write(think_frame)   # 已经开始出字就直接写
                    else:
                        buf.append(think_frame)   # 还没开始就排进首帧缓冲
                if frag_on and frag.pending and (calls or fr_now):
                    # 工具调用 / 流结束到了：扣住的那帧定案成正文先发出（不丢）
                    frag_body_now(frag.take_body())
                # 正文和结束标记同帧时，先完成正文去重，再交付工具或结束标记。
                if terminal_frame and delta.get('content') and (tc_hold_on and calls or cont_cut < 0 and cont_tail):
                    delta.pop('content')
                    line = b'data: ' + json.dumps(obj, ensure_ascii=False).encode() + b'\n\n'
                    if d_added:
                        emit_body(d_out.pop())
                if fr_now or (calls and not tc_hold_on):
                    cont_release()
                if tc_hold_on and calls:
                    if held_since is None:
                        held_since = last_heartbeat = time.monotonic()
                    batch.add(calls, line)
                    if not fr_now:
                        continue
                if fr_now and tc_hold_on and (batch.frames or fr_now in ('tool_calls', 'function_call')):
                    if not release_tc_hold():
                        tc_reject = True
                        break
                    if calls:
                        continue  # 包含 finish 的工具帧已经整批写出
                if calls:
                    recovery.delivered = True
                if fr_now and recovery.error and not recovery.delivered and not ''.join(d_out).strip():
                    continue
                if cont_tail is not None and cont_cut < 0 and delta.get('content'):
                    if d_added:
                        d_out.pop()
                    cont_hold.append(delta['content'])
                    if recovery.echo_ready(''.join(cont_hold)):
                        cont_release()
                    continue
                # 碎片归并（1 帧前瞻）：思考段之后漏到正文通道的第一帧先扣住，
                # 下一帧到达时才定性它到底是没想完的思考还是真正文。判据只用通道顺序，
                # 不看一个字的内容（按内容剥离实测做不到，见 thinking.py）。
                if (frag_on and isinstance(text_piece, str) and text_piece
                    and delta.get("content")):
                    pieces, frag_held = frag.content(text_piece)
                    if frag_held:
                        # 这一帧不发也不计入流水：d_out 退回去，正文从 line 里摘掉
                        if d_added:
                            d_out.pop()
                            d_added = False
                        delta.pop("content", None)
                        line = b"data: " + json.dumps(obj, ensure_ascii=False).encode("utf-8") + b"\n\n"
                    elif len(pieces) > 1:
                        # 上一帧扣住的现在确认是正文：先发它，本帧照常发，顺序不变
                        frag_body_now(pieces[0])
                # 标签只加到实际发出的帧，比对和接手续写都使用原正文。
                content = delta.get('content')
                if merge_mode and mst['open'] and not mst['body'] and isinstance(content, str) and content:
                    delta['content'] = '</think>' + content
                    mst['body'] = True
                    line = b'data: ' + json.dumps(obj, ensure_ascii=False).encode('utf-8') + b'\n\n'
                if not started:
                    buf.append(line)
                if not started and (think_frame
                                    or (delta.get("content") or "").strip()
                                    or delta.get("tool_calls")
                                    or delta.get("function_call")
                                    or delta.get("reasoning")
                                    or delta.get("reasoning_content")):
                    started = True
                    log("%s 开始出字，锁定" % member)
                    # 进行中行：等待中 → 流式（首内容帧到达才能说它真在出字）
                    live_phase(getattr(self, "live_id", None), "stream")
                    try:
                        begin_stream()
                    except ClientGone:
                        raise
                elif started:
                    fr = ((obj.get("choices") or [{}])[0] or {}).get("finish_reason")
                    # 结束帧前冲掉分离缓冲里扣着的标签残余
                    if fr and s_tail:
                        if s_in_think:
                            s_think_out += s_tail
                            s_split_any = True     # 分离过思考：drop 时不发帧
                            if s_think_out.strip():
                                tf = think_out_frame(s_think_out)
                                if tf:
                                    self.write(tf)
                            s_think_out = ""
                        elif s_tail.strip():
                            piece2 = body_tail_frame(s_tail)
                            saw_content = True
                            self.write(piece2)
                            d_out.append(s_tail)
                        s_tail, s_in_think = "", False
                    self.write(line)
        finally:
            with self._response_lock:
                attempt_done.set()
            if resp is not None:
                resp.close()
        # ---- 思考打转 / 手动切断收尾（Item 518）----
        cev = getattr(self, "_cut_event", None)
        if cev is not None and cev.is_set():
            manual_cut = True
        if loop_cut or manual_cut:
            dirty = "".join(auto_think)
            if loop_cut and dirty.strip():
                loopguard.mark_dirty(dirty, member)
                log("%s 思考打转，已切断并记脏（%d 字）" % (member, len(dirty)))
            if manual_cut:
                log("%s 被手动切断" % member)
                self.manual_cut = True
                self.loop_cut = False
                msg, code = loopguard.MANUAL_CUT_TEXT, "manual_cut"
            else:
                self.loop_cut = True
                msg, code = loopguard.LOOP_CUT_REASON, "reasoning_loop"
            if manual_cut:
                # 手动切断：保持原样收尾——「被手动切断」是人话，可以给客户端。
                if not self.headers_sent:
                    return False, msg, "transient"
                self.stream_error = {"message": msg, "type": "server_error", "code": code}
                self.stream_error_kind = "transient"
                try:
                    self.write(b"data: " + json.dumps({"error": self.stream_error},
                                                      ensure_ascii=False).encode("utf-8") + b"\n\n")
                    self.write(b"data: [DONE]\n\n")
                except Exception:
                    pass
                self.truncated = True
                return True, '', ''
            # 自动打转切断（返工口径）：绝不给客户端写「思考死循环」错误帧。
            # 正文还没发出去时——哪怕已发头、只发过思考帧——都把失败交回
            # 主循环，在同一条 SSE 里继续：先剔除毒思考重试同成员，还打转
            # 再换成员。
            if not saw_content:
                return False, msg, "transient"
            # 正文已发出：原地重试/换人会重说一遍回答，不做；落到下面的
            # 正常断流收尾，口径是惯用的「内容可能不完整」。清掉打转标志，
            # 让主循环按正常截断处理（续写/接手）。
            self.loop_cut = False
        # 工具帧可能一直扣着，这次尝试即使还没开始下发，也要先收齐正文尾巴。
        # 尾巴和续写开头一起去重，实际下发后才计入下一次接手的前缀。
        if frag_on and frag.pending:
            # 流在「扣住一帧」的状态下直接结束：这帧当正文发出，不丢失
            frag_body_now(frag.take_body())
        emit_body(replay.flush())
        emit_body(d_flt.flush())
        emit_body(m_flt.flush())
        if s_tail and not s_in_think:
            emit_body(s_tail)
            s_tail = ""
        cont_release()
        if replay.discarded:
            if trace is not None:
                trace.event('router', 'same_stream_replay_removed', segments=replay.discarded)
            log("%s 跳过 %d 段逐帧重放的正文" % (member, replay.discarded))
        if started:
            if d_flt.dropped:
                log("%s 正文里删掉 %d 个 DSML 残片" % (member, d_flt.dropped))
            if s_tail:
                tf = think_out_frame(s_think_out + s_tail)
                if tf:
                    self.write(tf)
            # merge 模式收尾：思考开了但全程没正文——补 </think> 闭合帧，
            # 保证客户端拿到的是完整闭合的标签（回传历史时请求侧清洗能剥）
            if merge_mode and mst["open"] and not mst["body"]:
                try:
                    self.write(body_tail_frame(""))
                except ClientGone:
                    raise
                mst["body"] = True
        if started or batch.frames or tc_reject:
            pending = bool(batch.frames or tc_reject) and not recovery.delivered
            if not saw_finish or self.stream_error or pending:
                if self.stream_error:
                    # 归一化已在各处入口做过（上游原文进 stream_error 时清洗），
                    # 这里不再二次归类——否则网关自造的「整轮超时/内容不完整」
                    # 这类人话会被兜底成「上游返回错误」，把有用信息抹掉。
                    shown = dict(self.stream_error)
                    payload = {'error': shown}
                elif tc_reject:
                    payload = {'error': {'message': '工具调用内容不完整，没有执行，请重新发起这次工具调用',
                                         'type': 'server_error', 'code': 'tool_call_incomplete'}}
                else:
                    payload = self._truncate_error(pending)
                kind = self.stream_error_kind or 'transient'
                tool_retry = pending and (not self.stream_error or kind in SOFT_KINDS)
                code = (self.stream_error or {}).get('code')
                # 只发过思考、还没正文时，思考死循环仍可换人；
                # 正文已经发出去则保持原行为，只收尾，避免把回答重说一遍。
                temporary = (not self.stream_error or code == 'upstream_truncated'
                             or (kind in SOFT_KINDS and code not in ('member_timeout', 'repetition')
                                 and (code != 'reasoning_loop' or not saw_content)))
                can_continue = (not saw_finish and temporary and not saw_tool
                                and (recovery.retry_tool or cfg.get('continue_on_truncate', True)))
                recovery.action = recovery.interrupt(payload, ''.join(d_out) if started else '',
                                                     tool=tool_retry, can_continue=can_continue)
                if recovery.action != 'stop':
                    # 打转切断落下来的这一趟：切掉的思考是毒，不拼进续写体。
                    recovery.thought = (''.join(auto_think)
                                        if (can_continue and not loop_cut) else '')
                    return False, payload['error']['message'], kind
                if not self.headers_sent:
                    return False, payload['error']['message'], kind
                self.truncated = True
                return True, '', ''
            if recovery.error and not recovery.delivered and not ''.join(d_out).strip():
                return False, '接手成员没有补充正文或工具调用', 'transient'
            self.write(b'data: [DONE]\n\n')
            # 自动测速：只在真正跑完整轮时采样；截断/流内错误的轮不算（ distort）
            if not self.truncated:
                if auto_use:
                    self.last_usage = usage_fields(auto_use)
                stoks = auto_usage
                est = False
                if not stoks:
                    raw = "".join(auto_text) + "".join(auto_think)
                    stoks = est_tokens(raw) if raw.strip() else 0
                    est = True
                if stoks > 0:
                    # 耗时钳到至少 1ms：取整成 0 的行会被 auto_stats 静默跳过丢样本
                    # 首字等待取「第一个真正发给客户端的字节」：思考会下发时思考
                    # 先到就算它，不把整段思考时间全算成等待（口径见
                    # speed.first_visible_ttft）。正文首字另记一份 ttft_c 供诊断
                    self.sample_speed(member, stoks,
                                      max(1, int((time.time() - t0) * 1000)), est,
                                      ttft=first_visible_ttft(ttft_content, ttft_think,
                                                                thinking_forwardable()),
                                      ttft_c=ttft_content)
            # 流末把剩余未刷的原文一次性刷进进行中记录（与上面的 250ms 节流对齐）
            if self._live_chunk:
                live_text(getattr(self, "live_id", None), self._live_chunk)
                self._live_chunk = ""
            return True, "", ""
        return False, "一帧内容都没出", "transient"


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 256      # 默认只有 5，并发一上来就 RST
    timeout = 1                   # 让主循环能响应 Ctrl+C

    def process_request(self, request, client_address):
        # ThreadingHTTPServer 默认每 accept 一条连接就立刻造线程。系统高压时
        # 先让连接留在已 accept 的内核缓冲区里，别把线程栈和请求体一起请进堆。
        # 正在执行的流不受影响；余量恢复后照常开工，不向客户端发明错误。
        # shutdown() 不能被这道等位闸卡死：主人要停服务时立刻收掉这条
        # 已 accept 连接，让主循环退出去。
        while memory_pressure():
            if getattr(self, "_BaseServer__shutdown_request", False):
                self.shutdown_request(request)
                return
            time.sleep(0.2)
        while True:
            try:
                return super().process_request(request, client_address)
            except MemoryError:
                gc.collect()
                if getattr(self, "_BaseServer__shutdown_request", False):
                    self.shutdown_request(request)
                    return
                time.sleep(0.2)
            except RuntimeError as exc:
                if "can't start new thread" not in str(exc):
                    raise
                gc.collect()
                if getattr(self, "_BaseServer__shutdown_request", False):
                    self.shutdown_request(request)
                    return
                time.sleep(0.2)


def fetch_models(conf):
    """问一个上游要模型列表。返回 (ids, 错误说明)。"""
    url = join_url(conf.get("base"), "/v1/models")
    key = conf.get("key") or ""
    req = urllib.request.Request(url, method="GET", headers={
        "Authorization": "Bearer " + key, "x-api-key": key,
        "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            raw = r.read()
    except urllib.error.HTTPError as e:
        return [], "上游返回 HTTP %d（地址或密钥不对？）" % e.code
    except Exception as e:
        return [], "连不上 %s：%s" % (url, e)
    try:
        data = json.loads(raw.decode("utf-8", "ignore"))
    except Exception:
        return [], "返回的不是 JSON：" + raw[:80].decode("utf-8", "ignore")
    rows = data.get("data") if isinstance(data, dict) else data
    if not isinstance(rows, list):
        return [], "这个地址没有返回模型列表"
    out = []
    for it in rows:
        if isinstance(it, dict) and it.get("id"):
            out.append(str(it["id"]))
        elif isinstance(it, str):
            out.append(it)
    out.sort()
    return out, ""


def print_models(keyword=""):
    """命令行模式：把供应商的模型列出来，方便复制到 config.json。"""
    conf = load_config()
    if conf is None:
        return
    provs = conf.get("providers") or {}
    if not provs:
        print("config.json 里还没有 providers")
        return
    total = 0
    for name, c in provs.items():
        print("\n== %s   %s" % (name, (c or {}).get("base")))
        ids, err = fetch_models(c or {})
        if err:
            print("   拉不到：%s" % err)
            continue
        hit = [i for i in ids if not keyword or keyword.lower() in (name + "/" + i).lower()]
        for mid in hit:
            print("   %s/%s" % (name, mid))
        total += len(hit)
        if keyword and not hit:
            print("   （这个供应商里没有名字带「%s」的，共 %d 个）" % (keyword, len(ids)))
    if keyword:
        print("\n匹配「%s」的共 %d 个。把任意一行原样粘到 config.json 的 chains 里就行。" % (keyword, total))
    else:
        print("\n共 %d 个。太多了？加个关键词只挑你想要的，例如：" % total)
        print("   python chain_router.py --models nemotron")


def _stdout_is_console():
    """stdout 是不是真的长在人眼前那个终端窗口里。

    不能只信 sys.stdout.isatty()：Windows 上把 stdout 丢给 NUL（subprocess.DEVNULL）
    时它也返回 True——NUL 是字符设备。结果「输出扔进黑洞」被当成"手敲启动"，
    后台跑的实例照样弹浏览器。真控制台句柄才能通过 GetConsoleMode。
    """
    if os.name == "nt":
        try:
            import ctypes
            import msvcrt
            h = msvcrt.get_osfhandle(1)
            mode = ctypes.c_uint32()
            return bool(ctypes.windll.kernel32.GetConsoleMode(h, ctypes.byref(mode)))
        except Exception:
            return False
    try:
        return bool(sys.stdout.isatty())
    except Exception:
        return False


def want_open_browser(argv=None, isatty=None):
    """启动时要不要自动弹状态页。只有「用户亲手启动」这一种情况才开：

      · 传了 --no-browser 或设了 CHAIN_ROUTER_NO_BROWSER=1 → 不开（测试/脚本/自动重启用）
      · stdout 不是终端 → 不开。被回归脚本拉起来的实例 stdout 都指向文件或管道，
        跑一遍冒烟弹七八个标签页纯属骚扰；双击 .bat / 命令行手敲才有终端

    单独提出来是为了能测：main() 里那行 `if` 挂着一堆全局态，测不了。
    """
    argv = sys.argv if argv is None else argv
    if "--no-browser" in (argv or []) or os.environ.get("CHAIN_ROUTER_NO_BROWSER"):
        return False
    if isatty is None:
        return _stdout_is_console()
    return bool(isatty)


def main():
    try:                                    # Windows 控制台默认不是 UTF-8，中文/log 会炸
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    if "--models" in sys.argv or "-m" in sys.argv:
        flag = "--models" if "--models" in sys.argv else "-m"
        i = sys.argv.index(flag)
        kw = sys.argv[i + 1] if len(sys.argv) > i + 1 and not sys.argv[i + 1].startswith("-") else ""
        return print_models(kw)

    # 自动开浏览器只认「你亲手启动」这一种情况（判据见 want_open_browser）
    want_browser = want_open_browser()

    if not os.path.exists(CONFIG_PATH):
        demo = dict(DEMO_CONFIG)
        # 示例里的口令也用随机的：占位值（sk-my-router）人人都能猜到，等于没设
        demo["listen_key"] = random_listen_key()
        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(demo, f, ensure_ascii=False, indent=2)
        print("已生成配置文件：%s" % CONFIG_PATH)
        print("打开它，把 providers 里的 base / key 填好，再运行一次。")
        print("接口口令已经替你随机生成了一个，客户端接入时用它（也可以自己改）。")
        print("")
        print("  小技巧：填好 base/key 之后运行  python chain_router.py --models")
        print("         它会把这个供应商的所有模型列出来，直接复制粘贴，不用手打。")
        return

    _cfg0 = load_config()
    if _cfg0 is None:
        return
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            _raw_doc = json.load(f)     # normalize 前的原文，给迁移对照用
    except Exception:
        _raw_doc = {}
    # 一次性升级：老配置的成员串还是「名字/模型」时，先把配置翻成「pid/模型」
    # 写盘（留备份），再拿同一张映射把三份运行数据的旧键搬过来。顺序不能反：
    # 先迁数据的话 save_speed 按"不在 live 名单"过滤会把旧键全清掉。
    # 映射 = 磁盘原文的旧串（名字前缀）× normalize 后的 pid 对照。
    _mapping = legacy_member_map(_raw_doc, _cfg0)
    if _mapping:
        try:
            rotate_backup()
            write_config(_cfg0)
            log("已升级到供应商身份证（pid）：配置里的成员串全部改写，"
                "旧配置备份在 runtime/backups/")
        except Exception as e:
            log("pid 升级写盘失败（%s），成员串保持旧样，本次启动可能找不到供应商" % e)
            _mapping = {}
    set_config(_cfg0)
    ensure_listen_key()       # 从没设过口令就补一个随机的；设过（含清空）不碰
    load_speed()          # 上次测出来的速度接着用，不用每次开服务都重测一遍
    migrate_speed_keys(_mapping)   # 把测速读数搬到 pid 新键（停机改名/升级一并处理）
    load_calls()          # 调用记录也接着用：概览能往前翻，自动测速不用重新攒样本
    members.load_members()   # 各成员的成功快照：长期不用的成员靠它留住速度记忆
    if _mapping:
        members.migrate_member_snap_keys({}, CONFIG, _mapping)  # 快照旧键搬到 pid 新键
    members.backfill_from_calls(LOG)   # 升级首次启动：从现有记录给每个成员补 50 条
    sessions.load_sessions()   # 会话登记表：重启后老会话还能认出同一个短号
    load_concur(_mapping)         # 自己学到的并发上限也读回来：重启不该忘掉撞过的车
    load_runtime_state(_mapping)  # 冷却/降权/置顶/会话亲和：没到期的接着算
    thinking_shape.load()     # 各成员学到的思考形状：重启接着用，不重学
    start_state_saver()           # 状态变了由后台线程批量落盘

    SLOTS.reset(int(CONFIG.get("max_concurrency") or 64))
    port = int(CONFIG.get("listen_port") or 18800)
    state.ACTUAL_PORT = port
    # 横幅逐行进 raw()：终端照旧，网页「运行日志」页签里也能看到同一份
    raw("=" * 62)
    raw(" 路由组服务已启动")
    for name, ms in (CONFIG.get("chains") or {}).items():
        # 中文占两格，%-20s 会把列对歪，这里按显示宽度补空格
        w = sum(2 if east_asian_width(ch) in "WF" else 1 for ch in name)
        raw("   %s %d 个成员" % (name + " " * max(1, 20 - w), len(ms)))
        for i, m in enumerate(ms, 1):
            raw("        %d. %s" % (i, m))
    if not CONFIG.get("chains"):
        raw("   （还没有配置路由组，去 config.json 的 chains 里写一条）")
    raw(" 接口    http://127.0.0.1:%d/v1" % port)
    raw(" 模型名  就是上面那些组名，客户端里直接填（老的 combo:组名 也还认）")
    raw(" 状态页  http://127.0.0.1:%d/" % port)
    raw(" 并发    %s（排队最多等 %s 秒）"
        % (CONFIG.get("max_concurrency", 64), CONFIG.get("queue_timeout", 30)))
    raw(" 超时    流式 %s 秒没出字算死 / 非流式 %s 秒没回算死 / 整组 %s 秒"
        % (CONFIG.get("silent_timeout", 45),
           CONFIG.get("plain_first_timeout", 90),
           CONFIG.get("chain_timeout", 0)))
    raw(" 提示    改完 config.json 会自动生效，不用重启")
    raw("=" * 62)

    try:
        srv = Server(("127.0.0.1", port), Handler)
    except OSError as e:
        if e.errno in (48, 98, 10048):
            raw("")
            raw("端口 %d 已经被占用了。" % port)
            raw("  最可能：这个程序已经开着一个，直接打开 http://127.0.0.1:%d/ 看看" % port)
            raw("  如果确认没开：可能是上次关窗口没退干净，等 10 秒再试，")
            raw("  或者把 config.json 里的 listen_port 改成 18801 之类的别的数字。")
        else:
            raw("启动失败：%s" % e)
        return

    if CONFIG.get("open_browser", True) and want_browser:
        def _open():
            time.sleep(1.0)
            try:
                import webbrowser
                webbrowser.open("http://127.0.0.1:%d/" % port)
            except Exception:
                pass
        threading.Thread(target=_open, daemon=True).start()
    # 预热 anthropic SDK：首次 import 要 7～8 秒（拉 pydantic/httpx 那一串）。
    # 放在请求路径里就会把这 8 秒算进整组时限——实测 chain_timeout=8 的组第一次
    # 调 anthropic 供应商必报「整组时间不够读完这个成员的返回」，其实是网关自己
    # 在 import，跟上游一点关系都没有。所以开服时一次性把它导入，请求路径里只
    # 命中内存缓存；没装 anthropic 就一条异常，无副作用。
    if any((p or {}).get("protocol") == "anthropic"
           for p in (CONFIG.get("providers") or {}).values()):
        _t = time.time()
        try:
            import anthropic  # noqa: F401
            raw(" 预热 anthropic SDK 完成（%.1f 秒，之后调这个供应商不再等 import）"
                % (time.time() - _t))
        except Exception:
            raw(" 没装 anthropic SDK，协议翻译退回内置实现")

    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        raw("已停止")


if __name__ == "__main__":
    main()
