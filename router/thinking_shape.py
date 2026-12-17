"""thinking_shape：按成员自适应、确定性地适配「发给上游」的思考形状。

出口（回给客户端）的字段仍由 thinking.py 的 reasoning_field / 单选收敛决定，
这一层只管入口方向：某个成员这次请求里，历史思考该以哪种形状随请求发回去。

形状来源三档，优先级写死（实测事实 > 供应商族静态规则 > 全局默认），
绝无模糊匹配、绝无「先发一次看会不会 400」的试错：
  1. observed —— 该成员真实响应里亲眼见过的明文形状（事实，记时间戳）
  2. vendor   —— 由 base URL / protocol 推出的供应商族，查 VENDOR_RULES 静态表
  3. default  —— 全局默认 reasoning_content（与项目改造前行为逐字节一致）

只学明文形状（顶层字段名 / block 类型 / 正文内嵌标签名），只认出现在观察到的
数据里的那一个值；不做推断、不靠字典顺序、不靠时序。所有匹配一律精确相等。
"""
import json
import os
import threading
import time
import urllib.parse

from .state import APP_ROOT, RUNTIME_DIR


# 顶层明文思考字段：精确枚举，绝不 in / startswith / 大小写模糊
FIELD_ALLOW = ("reasoning_content", "reasoning")
# content 数组里的思考 block 类型：精确枚举
BLOCK_ALLOW = ("thinking", "redacted_thinking")
# 正文内嵌标签名：精确枚举（内嵌标签不带签名，只能整段当明文）
TAG_ALLOW = ("think", "thinking", "analysis")

DEFAULT_SHAPE = {"style": "field", "field": "reasoning_content", "tag": "",
                 "source": "default"}

# base URL 的主机名 / protocol → 供应商族 → 思考形状。每条 basis 都可核。
VENDOR_RULES = (
    {"family": "anthropic", "matched_by": "protocol", "value": "anthropic",
     "style": "block", "field": "", "tag": "",
     "basis": "官方 /v1/messages：思考在 content 数组内，type=thinking/redacted_thinking，带 signature"},
    {"family": "openrouter", "matched_by": "host", "value": "openrouter.ai",
     "style": "field", "field": "reasoning", "tag": "",
     "basis": "OpenRouter Unified Reasoning：顶层 reasoning（字符串）+ reasoning_details"},
    {"family": "deepseek", "matched_by": "host", "value": "api.deepseek.com",
     "style": "field", "field": "reasoning_content", "tag": "",
     "basis": "DeepSeek 官方 API：assistant.reasoning_content"},
)

_STATE_PATH = os.path.join(RUNTIME_DIR, "thinking_shape.json")
_LOCK = threading.RLock()

LEARNED = {}   # member -> {"style","field","tag","at","rejects"}
SIGS = {}      # member -> [signature, ...] 该成员真实响应里出现过的思考签名


def _log(msg):
    """走项目统一日志（core.log）。函数内导入，避免与 core 的循环导入。"""
    from .core import log
    log(msg)


def _parse_base(base):
    """base URL → (hostname 小写, 端口)。解析不了给 ("", None)。"""
    try:
        u = urllib.parse.urlparse(str(base or ""))
    except ValueError:
        return "", None
    host = (u.hostname or "").lower()
    try:
        port = u.port
    except ValueError:
        port = None
    return host, port


def vendor_rule(conf):
    """按 VENDOR_RULES（写死顺序）找出该供应商属于哪个族。返回 (family, rule) 或 (None, None)。"""
    conf = conf if isinstance(conf, dict) else {}
    host, port = _parse_base(conf.get("base"))
    for rule in VENDOR_RULES:
        kind = rule["matched_by"]
        if kind == "protocol":
            if str(conf.get("protocol") or "") == rule["value"]:
                return rule["family"], rule
        elif kind == "host":
            if host and host == rule["value"]:
                return rule["family"], rule
        elif kind == "host_port":
            vh, vp = rule["value"]
            if host == vh and port == vp:
                return rule["family"], rule
    return None, None


def resolve(member, conf):
    """该成员这次请求的思考形状（确定性：同一 member+conf 恒定同输出）。"""
    with _LOCK:
        rec = LEARNED.get(member)
        if rec and rec.get("style") in ("field", "tag"):
            return {"style": rec["style"], "field": rec.get("field") or "",
                    "tag": rec.get("tag") or "", "source": "observed",
                    "at": rec.get("at") or 0}
    fam, rule = vendor_rule(conf)
    if rule:
        return {"style": rule["style"], "field": rule["field"],
                "tag": rule["tag"], "source": "vendor:" + fam,
                "basis": rule["basis"]}
    return dict(DEFAULT_SHAPE)


# ------------------------------------------------------------------ 观察/学习

def _content_blocks_text(content):
    """从 content 数组里取 thinking block 的 (明文, 签名)；没有返回 ("","")。"""
    if not isinstance(content, list):
        return "", ""
    for b in content:
        if not isinstance(b, dict):
            continue
        bt = b.get("type")
        if bt not in BLOCK_ALLOW:
            continue
        txt = b.get("thinking") or b.get("text") or ""
        if isinstance(txt, str) and txt:
            return txt, (b.get("signature") or "")
    return "", ""


def _inline_tag_text(content):
    """正文内嵌标签：content 以 <tag> 开头即认（精确枚举 TAG_ALLOW），返回 (明文, 标签名)。"""
    if not isinstance(content, str):
        return "", ""
    s = content.lstrip()
    for tag in TAG_ALLOW:
        head = "<" + tag + ">"
        tail = "</" + tag + ">"
        if s.startswith(head):
            end = s.find(tail, len(head))
            if end >= 0:
                return s[len(head):end], tag
            return s[len(head):], tag
    return "", ""


def _observe_shape(obj):
    """从一次真实响应里认出明文思考形状（message 或 delta 或 anthropic content）。"""
    out = {"style": "", "field": "", "tag": ""}
    msg = None
    if isinstance(obj, dict):
        chs = obj.get("choices")
        if isinstance(chs, list) and chs and isinstance(chs[0], dict):
            c0 = chs[0]
            for key in ("message", "delta"):
                if isinstance(c0.get(key), dict):
                    msg = c0[key]
                    break
        if isinstance(obj.get("content"), list) and "role" in obj:
            # Anthropic Message：content 是 block 数组
            txt, sig = _content_blocks_text(obj.get("content"))
            if txt:
                return {"style": "block", "field": "", "tag": ""}
    if isinstance(msg, dict):
        for f in FIELD_ALLOW:
            v = msg.get(f)
            if isinstance(v, str) and v.strip():
                return {"style": "field", "field": f, "tag": ""}
            if isinstance(v, list) and v and isinstance(v[0], dict):
                return {"style": "field", "field": f, "tag": ""}
        txt, _ = _content_blocks_text(msg.get("content"))
        if txt:
            return {"style": "block", "field": "", "tag": ""}
        txt, tag = _inline_tag_text(msg.get("content"))
        if txt:
            return {"style": "tag", "field": "", "tag": tag}
    return out


def _collect_signatures(obj):
    """收集一次响应里出现过的思考签名（不做任何推断）。"""
    sigs = []
    if not isinstance(obj, dict):
        return sigs
    msgs = []
    chs = obj.get("choices")
    if isinstance(chs, list) and chs and isinstance(chs[0], dict):
        for key in ("message", "delta"):
            if isinstance(chs[0].get(key), dict):
                msgs.append(chs[0][key])
    if isinstance(obj.get("content"), list):
        msgs.append(obj)   # Anthropic 原生 message：content 是 block 数组，无 role 也算
    for m in msgs:
        _, sig = _content_blocks_text(m.get("content"))
        if sig:
            sigs.append(sig)
        s = m.get("reasoning_signature")
        if isinstance(s, str) and s:
            sigs.append(s)
        ec = m.get("extra_content")
        if isinstance(ec, dict):
            a = ec.get("anthropic")
            if isinstance(a, dict) and isinstance(a.get("signature"), str) and a["signature"]:
                sigs.append(a["signature"])
        rd = m.get("reasoning_details")
        if isinstance(rd, list):
            for b in rd:
                if isinstance(b, dict) and isinstance(b.get("signature"), str) and b["signature"]:
                    sigs.append(b["signature"])
    return sigs


def observe(member, obj, conf=None):
    """从该成员一次真实响应里学明文形状与签名。只在确有明文形状/签名时落盘。"""
    if not member or not isinstance(obj, dict):
        return
    shape = _observe_shape(obj)
    sigs = _collect_signatures(obj)
    if not shape.get("style") and not sigs:
        return
    changed = False
    with _LOCK:
        if sigs:
            bucket = SIGS.setdefault(member, [])
            for s in sigs:
                if s not in bucket:
                    bucket.append(s)
                    changed = True
        if shape.get("style") in ("field", "tag"):
            rec = LEARNED.get(member) or {}
            new = {"style": shape["style"], "field": shape.get("field") or "",
                   "tag": shape.get("tag") or "", "at": time.time(),
                   "rejects": rec.get("rejects", 0)}
            if (rec.get("style"), rec.get("field"), rec.get("tag")) != \
               (new["style"], new["field"], new["tag"]):
                _log("思考形状：成员「%s」学到 %s 形状（字段=%s 标签=%s）"
                     % (member, new["style"], new["field"] or "-", new["tag"] or "-"))
                changed = True
            LEARNED[member] = new
    if changed:
        save()


def signature_allowed(member, sig):
    """签名只许回传给产生它、并属于同一族的那个成员（I4：绝不伪造、绝不跨族）。"""
    if not sig or not member:
        return False
    with _LOCK:
        return sig in (SIGS.get(member) or [])


# ------------------------------------------------------------------ 明文抽取

def _extract(msg):
    """从一条 OpenAI 形状 assistant 消息取 (明文, 签名)，不动 msg。"""
    text, sig = "", ""
    for f in FIELD_ALLOW:
        v = msg.get(f)
        if isinstance(v, str) and v.strip():
            text = v
            break
        if isinstance(v, list):
            j = "".join(b.get("text", "") for b in v if isinstance(b, dict))
            if j.strip():
                text = j
                break
    if not text:
        text, sig = _content_blocks_text(msg.get("content"))
    if not text:
        text, _tag = _inline_tag_text(msg.get("content"))
    if not sig:
        s = msg.get("reasoning_signature")
        if isinstance(s, str) and s:
            sig = s
    if not sig:
        ec = msg.get("extra_content")
        if isinstance(ec, dict):
            a = ec.get("anthropic")
            if isinstance(a, dict) and isinstance(a.get("signature"), str):
                sig = a["signature"]
    if not sig:
        rd = msg.get("reasoning_details")
        if isinstance(rd, list):
            for b in rd:
                if isinstance(b, dict) and isinstance(b.get("signature"), str) and b["signature"]:
                    sig = b["signature"]
                    break
    return text, sig


def _strip_fields(m):
    """摘掉一条消息上的所有思考私货字段（改成别的形状前先清干净，防双发）。"""
    for k in ("reasoning_content", "reasoning", "reasoning_details",
              "reasoning_signature", "extra_content"):
        m.pop(k, None)


def apply_history(member, payload, conf, keep):
    """入口：把历史里 assistant 的思考改成该成员认识的形状。返回改动条数。

    默认成员（形状=reasoning_content）不碰字段，保证与改造前逐字节一致。"""
    msgs = payload.get("messages")
    if not isinstance(msgs, list):
        return 0
    shape = resolve(member, conf)
    style, field, tag = shape["style"], shape.get("field", ""), shape.get("tag", "")
    default_field = (style == "field" and field == "reasoning_content")
    changed = 0
    for m in msgs:
        if not isinstance(m, dict) or m.get("role") != "assistant":
            continue
        # 0) 先取值：content 数组里的 thinking block 也算明文（F1 修复），
        #    必须在下面摘 block 之前读，否则 Anthropic 形状的 historia 思考会丢。
        text, _sig = _extract(m)
        # 1) 任何上游都不认 openai 消息里的 thinking block → 从 content 数组摘除
        c = m.get("content")
        if isinstance(c, list):
            kept = [b for b in c if not (isinstance(b, dict) and b.get("type") in BLOCK_ALLOW)]
            if len(kept) != len(c):
                m["content"] = kept if kept else ""
                changed += 1
        if default_field and shape["source"] != "observed":
            continue
        if not keep or not text:
            continue
        if style == "tag" and tag in TAG_ALLOW:
            body = m.get("content")
            if body is None or isinstance(body, str):
                _strip_fields(m)
                m["content"] = "<%s>%s</%s>" % (tag, text, tag) + (("\n" + body) if body else "")
                changed += 1
        elif style == "field" and field in FIELD_ALLOW:
            m.pop("reasoning_content", None)
            m.pop("reasoning", None)
            m[field] = text
            changed += 1
    return changed


def apply_anthropic_blocks(payload, orig_msgs, member, keep):
    """Anthropic 目标：把原始 openai messages 里有本族签名的思考，注入 thinking block。

    只能回传「该成员真实产生过」的签名，绝不伪造（I4）。消息数与原始不一致时
    整批跳过（确定性判定，不猜）。"""
    if not keep or not isinstance(orig_msgs, list):
        return 0
    plan = []
    for m in orig_msgs:
        if isinstance(m, dict) and m.get("role") == "assistant":
            text, sig = _extract(m)
            if text and sig:
                plan.append((text, sig))
            else:
                plan.append(None)
        else:
            plan.append(None)
    if not any(plan):
        return 0
    msgs = payload.get("messages")
    if not isinstance(msgs, list) or len(msgs) != len(orig_msgs):
        _log("思考形状：Anthropic 目标消息数与原始不一致，跳过思考注入（不伪造）")
        return 0
    n = 0
    for i, item in enumerate(plan):
        if not item:
            continue
        text, sig = item
        m = msgs[i]
        if not isinstance(m, dict) or m.get("role") != "assistant":
            continue
        if not signature_allowed(member, sig):
            _log("思考形状：成员「%s」的思考签名非本族产出，Anthropic 目标不回传（降级）" % member)
            continue
        content = m.get("content")
        if isinstance(content, list):
            blocks = content
        elif isinstance(content, str) and content:
            blocks = [{"type": "text", "text": content}]
        else:
            blocks = []
        blocks.insert(0, {"type": "thinking", "thinking": text, "signature": sig})
        m["content"] = blocks
        n += 1
    return n


# ------------------------------------------------------------------ 持久化

def load():
    """读回学习表。文件不存在是正常初态；坏文件留痕后按空表起步。"""
    global LEARNED, SIGS
    if not os.path.exists(_STATE_PATH):
        return
    with open(_STATE_PATH, "r", encoding="utf-8") as f:
        raw = f.read()
    try:
        data = json.loads(raw)
    except ValueError:
        _log("思考形状：学习表文件损坏，按空表起步（%s）" % _STATE_PATH)
        return
    if not isinstance(data, dict):
        return
    learned = data.get("learned")
    sigs = data.get("signatures")
    with _LOCK:
        if isinstance(learned, dict):
            LEARNED = {k: v for k, v in learned.items() if isinstance(v, dict)}
        if isinstance(sigs, dict):
            SIGS = {k: [s for s in v if isinstance(s, str)] for k, v in sigs.items()
                    if isinstance(v, list)}


def save():
    """落盘学习表（原子替换：先写临时文件再 rename）。"""
    with _LOCK:
        data = {"learned": LEARNED, "signatures": SIGS}
    try:
        os.makedirs(RUNTIME_DIR, exist_ok=True)
        tmp = _STATE_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        os.replace(tmp, _STATE_PATH)
    except OSError as exc:
        _log("思考形状：学习表落盘失败：%s" % exc)


def state_view():
    """给状态页/接口看的学习表快照。"""
    with _LOCK:
        return {"learned": json.loads(json.dumps(LEARNED, ensure_ascii=False)),
                "signatures": {k: list(v) for k, v in SIGS.items()}}


def clear():
    """清空学习表（页面手动重置用）。"""
    global LEARNED, SIGS
    with _LOCK:
        LEARNED = {}
        SIGS = {}
    save()
