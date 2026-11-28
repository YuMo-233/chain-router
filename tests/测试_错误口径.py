"""冒烟：错误口径（429 归类 / 投票权 / 混合降级 / 避让徽标）。

为什么单独立一套：这套规矩的错法都很安静——不崩、不报错，只是把
「太挤了，等两秒」说成「你没钱了，别试了」。安静的错误最难发现，
所以每条都得钉死。

跑法：python -I 测试_错误口径.py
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

UP_PORT = 18891
RT_PORT = 18890
KEY = "t0k"

fails = []


def check(label, cond, extra=""):
    print(("ok   " if cond else "FAIL ") + label + (("  " + str(extra)) if extra else ""),
          flush=True)
    if not cond:
        fails.append(label)


def http_err(code, body, headers=None):
    """造一个带 body 的 HTTPError：classify_exc 要读 body 才分得清两条命。"""
    return urllib.error.HTTPError("http://x/v1", code, "err", headers or {},
                                  io.BytesIO(body.encode("utf-8")))


# ---------------------------------------------------------------- 纯函数
from router.core import ERROR_TYPE_MAP, classify_exc  # noqa: E402
from router.health import Health, worst_kind         # noqa: E402
from router import state                             # noqa: E402


def kind_of(code, body):
    k, _ = classify_exc(http_err(code, body))
    return k


print("---- 429 的两条命 ----")
# 你截图里那家：免费池被挤满，老代码认不出 rpm/tpm 就记成"额度用尽"
check("免费池被挤满 → 太挤（不是没钱）",
      kind_of(429, '{"error":{"message":"Too many requests for this free model"}}') == "transient",
      kind_of(429, '{"error":{"message":"Too many requests for this free model"}}'))
check("temporarily rate-limited → 太挤",
      kind_of(429, '{"error":{"message":"Provider returned error: temporarily rate-limited upstream"}}')
      == "transient")
check("quota exceeded for rpm → 太挤（限流字样优先）",
      kind_of(429, '{"error":{"message":"quota exceeded for rpm limit"}}') == "transient")
check("枚举 rate_limit_exceeded → 太挤",
      kind_of(429, '{"error":{"type":"rate_limit_exceeded"}}') == "transient")
check("ERROR_TYPE_MAP 里 rate_limit 系归 transient",
      ERROR_TYPE_MAP.get("rate_limit_exceeded") == "transient")
check("真没钱：insufficient_quota 枚举 → 额度",
      kind_of(429, '{"error":{"message":"Insufficient quota","type":"insufficient_quota"}}')
      == "quota")
check("真没钱：余额不足文案 → 额度",
      kind_of(429, '{"error":{"message":"余额不足，请充值"}}') == "quota")
check("真没钱：insufficient balance 文案 → 额度",
      kind_of(429, '{"error":{"message":"HTTP 429 insufficient balance"}}') == "quota")
check("分不出来 → 按太挤（可等，别把免费池判死）",
      kind_of(429, '{"error":{"message":"nope"}}') == "transient")
check("429 空包（无文案）→ 按太挤",
      kind_of(429, "") == "transient")
check("402 一律真没钱", kind_of(402, '{"error":{"message":"no credits"}}') == "quota")

print("---- 投票权 / 混合降级 ----")
check("混合（一软一硬）→ 降级成临时故障",
      worst_kind(["transient", "quota"]) == "transient")
check("异口同声都说没钱 → 照实说",
      worst_kind(["quota", "quota"]) == "quota")
check("只有本轮的票算数（长冷却的死成员不投票）",
      worst_kind(["transient"], "") == "transient")
check("全在冷却但全组都说没钱 → 照实说（strict）",
      worst_kind(["quota", "quota"], "", strict=True) == "quota")
check("全在冷却但两种硬原因混着 → 降级（strict）",
      worst_kind(["quota", "missing"], "", strict=True) == "transient")
check("超长信号不被压掉", worst_kind(["request"], "context") == "context")

print("---- 风控：识别与优先级 ----")
# 用户实测那句（付费中转回 502）：老代码当 transient，只降权不记故障，5 秒后又撞
RISK_SAMPLE = ("HTTP 502 raccoon: 系统检测到当前账号存在异常调用，模型调用功能已暂时受限。"
               "请稍后重试；如仍未恢复，或你认为是误判，请点击左下角头像，选择「问题反馈」提交说明。")
check("真实样本：502 + 账号异常/受限 → risk",
      kind_of(502, json.dumps({"error": {"message": RISK_SAMPLE}}, ensure_ascii=False)) == "risk",
      kind_of(502, json.dumps({"error": {"message": RISK_SAMPLE}}, ensure_ascii=False)))
check("裸词：账号被封禁", kind_of(500, '{"error":{"message":"该账号已被封禁"}}') == "risk")
check("裸词：内容违规", kind_of(400, '{"error":{"message":"内容违规，已拦截"}}') == "risk")
check("裸词：敏感词", kind_of(400, '{"error":{"message":"提示词含敏感词"}}') == "risk")
check("英文：policy violation", kind_of(400, '{"error":{"message":"Content policy violation detected"}}') == "risk")
check("英文：banned", kind_of(403, '{"error":{"message":"This account has been banned"}}') == "risk")
check("正则夹字：账号存在风险", kind_of(502, '{"error":{"message":"你的账号存在风险，已暂停服务"}}') == "risk")
check("正则夹字：检测到异常登录", kind_of(502, '{"error":{"message":"检测到异常登录行为"}}') == "risk")
check("风控优先于 auth：401 里也写着封禁 → risk",
      kind_of(401, '{"error":{"message":"账号被封禁，无法使用"}}') == "risk")
check("风控优先于 quota：429 里写着违规 → risk",
      kind_of(429, '{"error":{"message":"因内容违规，额度已被冻结"}}') == "risk")
check("风控优先于 transient：503 里写着停用 → risk",
      kind_of(503, '{"error":{"message":"账号已停用"}}') == "risk")
check("枚举 account_deactivated → risk",
      kind_of(401, '{"error":{"type":"account_deactivated"}}') == "risk")
check("枚举 content_policy_violation → risk",
      kind_of(400, '{"error":{"type":"content_policy_violation"}}') == "risk")
check("ERROR_TYPE_MAP account_deactivated 归 risk",
      ERROR_TYPE_MAP.get("account_deactivated") == "risk")
check("ERROR_TYPE_MAP content_policy_violation 归 risk",
      ERROR_TYPE_MAP.get("content_policy_violation") == "risk")
# 反面：别误伤
check("反面：余额不足仍是 quota", kind_of(402, '{"error":{"message":"余额不足，请充值"}}') == "quota")
check("反面：密钥无效仍是 auth", kind_of(401, '{"error":{"message":"invalid api key"}}') == "auth")
check("反面：上下文超长仍是 context",
      kind_of(400, '{"error":{"message":"maximum context length exceeded"}}') == "context")
check("反面：普通 500 仍是 transient", kind_of(500, '{"error":{"message":"internal error"}}') == "transient")
# 投票与排序
check("风控投票排第一（其余按原顺序）",
      worst_kind(["quota", "risk"]) == "risk")
check("全在冷却、全是风控 → 照实说（strict）",
      worst_kind(["risk", "risk"], "", strict=True) == "risk")
check("风控混别的硬原因 → 降级（strict，503）",
      worst_kind(["risk", "quota"], "", strict=True) == "transient")

print("---- 风控：冷却曲线与阈值绕过 ----")
from router.health import cooldown_wait, fail_threshold  # noqa: E402

check("风控起始 600 秒", cooldown_wait({}, "x/m", "risk", 1) == 600)
check("风控第二次 1200 秒", cooldown_wait({}, "x/m", "risk", 2) == 1200)
check("风控封顶 21600 秒", cooldown_wait({}, "x/m", "risk", 20) == 21600)
check("普通类别仍从阈值算起：quota 挂 1 次还没到阈值",
      cooldown_wait({}, "x/m", "quota", 1) == 15)


def _risk_freeze_once():
    """一次风控就要冻结，不能等第 2 次。"""
    state.CONFIG.clear()
    state.CONFIG.update({"chains": {"g": ["fake/m1"]}, "providers": {},
                         "fail_threshold": 2})
    hh = Health()
    hh.settle("fake/m1", False, "risk", "账号被封禁", None, cfg=state.CONFIG, inflight=1)
    snap = hh.snapshot()["fake/m1"]
    return snap


_snap = _risk_freeze_once()
check("风控一次命中就冻结（不等 fail_threshold=2）",
      _snap["left"] >= 590, _snap)
check("风控冻结期间 cooling=True（页面红灯）", _snap.get("cooling") is True, _snap)
check("风控冻结期间 avoid=False（不是黄灯避让）", _snap.get("avoid") is False, _snap)

print("---- 避让徽标 ----")
state.CONFIG.clear()
state.CONFIG.update({"chains": {"g": ["fake/m1"]}, "providers": {}})
h = Health()
st = h._get("fake/m1")
st["until"] = time.time() + 4
st["cooling"] = False
check("避让中：avoid=True（页面要亮黄灯）", h.snapshot()["fake/m1"]["avoid"] is True)
st["cooling"] = True
check("真冷却：avoid=False（页面要亮红灯）", h.snapshot()["fake/m1"]["avoid"] is False)


# ---------------------------------------------------------------- 假上游
class Up(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    lock = threading.Lock()
    seen = []

    def log_message(self, *a):
        pass

    def _send(self, code, obj, ctype="application/json"):
        raw = obj if isinstance(obj, bytes) else json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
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
        with Up.lock:
            Up.seen.append(model)
        if model == "throttle":
            # 免费池挤满：文案里一个 rpm/tpm 都没有
            self._send(429, {"error": {"message": "Too many requests for this free model"}})
        elif model == "pay":
            self._send(402, {"error": {"message": "This request requires more credits"}})
        elif model == "noquota":
            self._send(429, {"error": {"message": "Insufficient quota",
                                       "type": "insufficient_quota"}})
        elif model == "mis":
            self._send(404, {"error": {"message": "model not found"}})
        elif model in ("risk", "risk2"):
            # 用户实测原话：502 + 风控文案，老代码当 transient，5 秒后又去撞
            self._send(502, {"error": {"message":
                "系统检测到当前账号存在异常调用，模型调用功能已暂时受限。"
                "请稍后重试；如仍未恢复，或你认为是误判，请点击左下角头像，"
                "选择「问题反馈」提交说明。"}})
        else:
            self._send(200, {"id": "x", "object": "chat.completion",
                             "choices": [{"index": 0, "message": {"role": "assistant",
                                                                  "content": "好了"},
                                          "finish_reason": "stop"}],
                             "usage": {"completion_tokens": 2}})


def free_port(p):
    s = socket.socket()
    try:
        s.bind(("127.0.0.1", p))
        return True
    except OSError:
        return False
    finally:
        s.close()


tmp = os.path.join(tempfile.gettempdir(), "crt_kind")
shutil.rmtree(tmp, ignore_errors=True)
os.makedirs(tmp)
shutil.copy(os.path.join(ROOT, "chain_router.py"), os.path.join(tmp, "chain_router.py"))
shutil.copytree(os.path.join(ROOT, "router"), os.path.join(tmp, "router"),
                ignore=shutil.ignore_patterns("__pycache__"))

cfg = {
    "listen_port": RT_PORT, "listen_key": KEY, "max_concurrency": 8,
    "fail_threshold": 99,       # 别让冷却把后面的成员挡住：这里只验口径
    # 软故障成员不冷却，会被「等位」反复重敲到整组时限——时限得比一个成员的
    # 首字耐心（10 秒）大，否则第 2、3 家会因为「剩余不够它开口」被跳过，
    # 三家都敲不到的断言就假了。客户端超时 30 秒，等到 12 秒稳稳拿到最终错误
    "demote_seconds": 0,
    "silent_timeout": 10, "plain_first_timeout": 10,
    "request_timeout": 20, "chain_timeout": 12, "session_affinity": False,
    "providers": {"fake": {"base": "http://127.0.0.1:%d/v1" % UP_PORT, "key": "k"}},
    "chains": {"mix": ["fake/throttle", "fake/pay", "fake/noquota"],
               "allq": ["fake/noquota", "fake/pay"],
               "risk": ["fake/risk"],
               "riskq": ["fake/risk2", "fake/pay"],
               "one": ["fake/mis"]},
    "default_chain": "mix",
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
                        stdout=OUT, stderr=ERR,
                        creationflags=0x00000008 | 0x00000200)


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


def ask(model):
    """发一次请求，返回 (状态码, body字典, 响应头)。失败响应不当异常抛。"""
    req = urllib.request.Request(
        "http://127.0.0.1:%d/v1/chat/completions" % RT_PORT,
        data=json.dumps({"model": model,
                         "messages": [{"role": "user", "content": "你好"}]}).encode(),
        headers={"Content-Type": "application/json", "Authorization": "Bearer " + KEY})
    try:
        r = urllib.request.urlopen(req, timeout=30)
        return r.getcode(), json.loads(r.read().decode()), dict(r.headers)
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "replace")
        try:
            obj = json.loads(raw)
        except Exception:
            obj = {"raw": raw}
        return e.code, obj, dict(e.headers)


try:
    check("路由起来了", wait_port(RT_PORT))
    # 状态接口必须把 avoid 一路下发到成员行：少了这个字段，页面只能二选一，
    # 黄灯永远点不亮（改完后端忘了下发，是这套改动最容易漏的一环）
    st0 = json.loads(urllib.request.urlopen(
        "http://127.0.0.1:%d/_state" % RT_PORT, timeout=10).read().decode())
    rows0 = (st0.get("groups") or [{}])[0].get("members") or []
    check("状态下发的成员行都带 avoid 字段",
          bool(rows0) and all("avoid" in r for r in rows0),
          [sorted(r.keys()) for r in rows0[:1]])

    print("---- 端到端：一挤一没钱（你截图那一刻）----")
    code, body, hdr = ask("mix")
    err = body.get("error") or {}
    check("返回 503（可重试），不是 429", code == 503, code)
    check("枚举是 server_error，不是 insufficient_quota",
          err.get("type") == "server_error", err.get("type"))
    check("整份响应体里没有 insufficient_quota 这个枚举",
          "insufficient_quota" not in json.dumps(body, ensure_ascii=False))
    check("带 Retry-After（SDK 才会退避）", bool(hdr.get("Retry-After")),
          hdr.get("Retry-After"))
    check("结论先说「几秒后重试」", "几秒后重试" in (err.get("message") or ""),
          (err.get("message") or "")[:60])
    check("x-router-error-kind 是 transient", hdr.get("x-router-error-kind") == "transient",
          hdr.get("x-router-error-kind"))

    st8 = json.loads(urllib.request.urlopen(
        "http://127.0.0.1:%d/_state" % RT_PORT, timeout=10).read().decode())
    att = (st8.get("logs") or [{}])[0].get("attempts") or []
    kinds = [a.get("kind") for a in att]
    # 软冷却那家（throttle）会被等位反复重敲到整组时限，条数不再固定是 3；
    # 但第一轮一定是按配置顺序三家各敲一次
    check("三家都被敲过", len(att) >= 3, kinds)
    check("第一轮：免费池 transient / 402 quota / 没钱 quota",
          kinds[:3] == ["transient", "quota", "quota"], kinds[:6])

    print("---- 端到端：全组真的都没钱 ----")
    code2, body2, hdr2 = ask("allq")
    check("返回 429（照实说）", code2 == 429, code2)
    check("枚举是 insufficient_quota",
          (body2.get("error") or {}).get("type") == "insufficient_quota",
          (body2.get("error") or {}).get("type"))
    check("没钱也带 Retry-After", bool(hdr2.get("Retry-After")), hdr2.get("Retry-After"))

    print("---- 端到端：整组风控 → 403 ----")
    code4, body4, hdr4 = ask("risk")
    err4 = body4.get("error") or {}
    check("风控回 403（让 SDK 停下，人来处理账号）", code4 == 403, code4)
    check("枚举是 risk_control", err4.get("type") == "risk_control", err4.get("type"))
    check("x-router-error-kind 是 risk", hdr4.get("x-router-error-kind") == "risk",
          hdr4.get("x-router-error-kind"))
    check("风控不带 Retry-After（等再久也没用）",
          not hdr4.get("Retry-After"), hdr4.get("Retry-After"))

    print("---- 端到端：风控混余额（真打出去的那条路）----")
    code5, body5, hdr5 = ask("riskq")
    check("风控排第一 → 403（KIND_RANK 定风控最优先）", code5 == 403, code5)
    check("枚举是 risk_control",
          (body5.get("error") or {}).get("type") == "risk_control",
          (body5.get("error") or {}).get("type"))

    print("---- 端到端：模型下架 ----")
    code3, body3, hdr3 = ask("one")
    check("返回 404", code3 == 404, code3)
    check("枚举是 model_not_found",
          (body3.get("error") or {}).get("type") == "model_not_found",
          (body3.get("error") or {}).get("type"))
finally:
    try:
        proc.terminate()
        proc.wait(timeout=10)
    except Exception:
        pass
    up.shutdown()
    OUT.close()
    ERR.close()

    def _rm(p):
        try:
            if os.path.isdir(p):
                shutil.rmtree(p)
            elif os.path.exists(p):
                os.remove(p)
        except Exception:
            pass
    _rm(tmp)
    _rm(os.path.join(ROOT, "_js_check.js"))

print("\n失败 %d 项" % len(fails))
sys.exit(1 if fails else 0)
