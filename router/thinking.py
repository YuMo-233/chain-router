"""thinking：思考内容的分离/收敛/清洗/合并（出口单选、不下发、
反向合并、历史清洗）。"""
import hashlib
import http.client
import json
import math
import os
import re
import secrets
import shutil
import socket
import tempfile
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unicodedata import east_asian_width

from .state import *
from .core import *

def ask_view(t):
    """
    状态页「问的什么」这一列怎么显示。
    这张表会被人截图发出去，默认只留前 6 个字，够认出来是哪一次就行。
    """
    t = (t or "").strip()
    if not t:
        return ""
    sp = CONFIG.get("show_prompt", "short")
    if sp is True:
        return t
    if sp in (False, "off", "none"):
        return "（已隐藏）"
    return (t[:6] + "…") if len(t) > 6 else t


def thinking_text(msg):
    t = msg.get("reasoning_content") or msg.get("reasoning") or ""
    if isinstance(t, list):
        t = "".join(b.get("text", "") for b in t if isinstance(b, dict))
    return t if isinstance(t, str) else ""


# 有些渠道（kilo 免费池的 Nemotron 等）不给独立的思考字段，
# 而是把思考用 <think>…</think> 标签直接写进正文。这边把标签剥出来
# 挪进 reasoning_content（DeepSeek / o 系列的标准字段），客户端就能
# 折叠收纳，正文只剩干净的回答。OFM 的免费车道上游没这个问题，
# 所以它没做这一步——这不是谁做错了，是上游给的形状不一样。
# 标签家族：不止 <think>——有的模型/托管栈用 <thinking>、<thought>、
# <reasoning>、<reasoning_scratchpad>（openclaude 项目同款清单）。
THINK_TAGS = ("think", "thinking", "thought", "reasoning", "reasoning_scratchpad")
THINK_OPEN = re.compile(r"<(?:%s)\s*>" % "|".join(THINK_TAGS), re.I)
THINK_CLOSE = re.compile(r"</(?:%s)\s*>" % "|".join(THINK_TAGS), re.I)
THINK_HINT = re.compile(r"</?\s*(?:%s)" % "|".join(THINK_TAGS), re.I)


def _tag_prefix_len(piece, tag):
    """piece 尾部有多长是 tag 的前缀（流可能把 <thi… 切在两帧中间）。
    返回 0~len(tag)-1，这段先扣着不发，等下一帧拼全再判。"""
    for k in range(min(len(piece), len(tag) - 1), 0, -1):
        if piece[-k:].lower() == tag[:k].lower():
            return k
    return 0


def _tag_prefix_len_any(piece, closing=False):
    """整个标签家族里，piece 尾部命中哪个前缀就扣多长。"""
    for tag in THINK_TAGS:
        k = _tag_prefix_len(piece, ("</" if closing else "<") + tag)
        if k:
            return k
    return 0


def think_delta(text):
    """思考 delta 的形状：按设置页「思考字段名」收敛成**单一字段**——
    reasoning_content（默认，DeepSeek 事实标准、客户端支持面最广）或
    reasoning（OpenRouter 系约定）。绝不双发：多发一个字段就多一分被
    客户端误渲染的风险。「思考不下发」打开时返回 None，思考就地消化。"""
    if CONFIG.get("drop_thinking"):
        return None
    if (CONFIG.get("reasoning_field") or "reasoning_content") == "reasoning":
        return {"reasoning": text}
    return {"reasoning_content": text}


def think_frame_bytes(text, model):
    """思考帧字节流。思考不下发时返回 None（调用方跳过发送）。"""
    d = think_delta(text)
    if d is None:
        return None
    return b"data: " + json.dumps(
        {"id": "chatcmpl-chain", "object": "chat.completion.chunk",
         "model": model,
         "choices": [{"index": 0, "delta": d, "finish_reason": None}]},
        ensure_ascii=False).encode("utf-8") + b"\n\n"


def thinking_forwardable():
    """思考内容当前是否要发给客户端。"""
    return not CONFIG.get("drop_thinking")


def merge_reasoning_on():
    """反向合并开关（LiteLLM merge_reasoning_content_in_choices 同款）：
    思考不按独立字段下发，而是包成 <think>…</think> 混进 content——给只认
    正文的客户端（OpenWebUI 类）。「思考不下发」优先：drop 开着时思考
    就地消化，没有东西可合并。"""
    return bool(CONFIG.get("merge_reasoning_content")) and not CONFIG.get("drop_thinking")


def merge_thinking_into_content(data):
    """非流式反向合并：思考包成闭合的 <think>…</think> 放进 content 并删掉
    思考字段。闭合形态保证客户端原样回传历史时，请求侧的「开头思考块清洗」
    能把它认出来剥掉——闭环安全。"""
    try:
        ch = (data.get("choices") or [])[0]
        msg = ch.get("message") or {}
        if not isinstance(msg, dict):
            return
        t = thinking_text(msg)
        if not isinstance(t, str) or not t.strip():
            return
        t = t.strip()
        c = msg.get("content")
        c = c if isinstance(c, str) else ""
        msg["content"] = "<think>" + t + "</think>" + (("\n" + c) if c.strip() else "")
        for k in ("reasoning_content", "reasoning"):
            msg.pop(k, None)
        ch["message"] = msg
        log("思考已反向合并进 content（<think> 标签包裹，%d 字）" % len(t))
    except Exception:
        pass


MSG_KEEP = ("role", "content", "tool_calls", "tool_call_id", "name")
"""messages 的字段白名单：OpenAI Chat Completions 的标准集。
客户端回传的历史常夹带各家私货（reasoning_content / reasoning / thinking /
reasoning_details……现在和将来的任何新字段），很多上游不认直接 400——
典型表现「旧会话挂、新会话正常」「中途换供应商就坏」。
通用做法不是逐个供应商适配，而是入口统一收敛到标准最小集。"""


def _drop_think_blocks(c):
    """历史 content **开头连着的** <think>…</think> 块整段丢弃（不是分离下发
    ——历史里的思考对上游没有任何好处，只会被模型模仿着把思考写进正文，
    「第一轮正常、后续轮思考全铺出来」就是客户端把思考拼回 content 的污染链）。
    只剥开头（LiteLLM parse_content_for_reasoning 同款语义，re.match）：
    典型污染形态就是「思考在前、正文在后」拼一起；正文**中间**的标签是
    字面量讨论（有人问模型这个标签怎么用），剥了反而丢内容。剥完开头
    连续的块后，content 以 </think> 开头（丢开标签的 R1 毛病被客户端原样
    抄回）也一刀切。返回 (正文, 是否动过)。"""
    body, dropped = c, False
    while True:
        m = THINK_OPEN.match(body)
        if not m:
            break
        dropped = True
        rest = body[m.end():]
        mc = THINK_CLOSE.search(rest)
        body = rest[mc.end():] if mc else ""    # 没闭合：整段都算思考（多半被截断）
    if not dropped:
        mc = THINK_CLOSE.match(body)
        if mc:
            body = body[mc.end():]
            dropped = True
    return body.lstrip() if dropped else body, dropped


def strip_reasoning_from_history(body):
    """请求侧清洗（形状规范化，与供应商无关）：messages 里只留标准字段，
    其余剥掉；content 里的 <think> 块也整段丢弃。路由回给客户端的响应不受影响。

    例外（工具轮豁免）：请求带 tools 时放行 assistant 消息的思考字段
    （先统一改名成 reasoning_content）——DeepSeek 官方要求带工具的请求
    必须完整回传 reasoning_content 否则 400，Qwen preserve_thinking 新模型
    与 Kimi K3 同理；漏了就是 new-api issue #6939 那种「重建时丢字段 →
    DeepSeek/MiMo 工具轮 400」的事故。无 tools 时照旧剥（多数场景上游
    忽略或不需要，剥掉正好治「旧会话挂」）。content 里混的思考标签则是
    两种情况都丢——上游需要的思考在 reasoning_content 字段里，正文必须干净。"""
    try:
        msgs = body.get("messages")
        if not isinstance(msgs, list):
            return
        keep_tools = bool(body.get("tools"))
        # 「历史思考回传」开关：DeepSeek thinking 模式要求多轮每个 assistant
        # 消息都带回 reasoning_content，缺了直接报错（LiteLLM 对 DeepSeek
        # 专门写 _fill_reasoning_content 无条件补字段）；但另一些严格上游
        # 收到未知字段反而 400（「旧会话挂」的根因）。通用网关无法两全，
        # 交给用户按自己常用的上游拨：默认剥（治旧会话挂），连 DeepSeek
        # thinking 直连就打开。带 tools 的请求始终豁免（工具轮硬需求）。
        keep_reasoning = bool(CONFIG.get("keep_reasoning_in_history")) or keep_tools
        n, dropped = 0, 0
        for m in msgs:
            if not isinstance(m, dict):
                continue
            # content 里混着的思考块无条件丢弃（客户端把思考拼回正文是
            # 「后续轮思考外显」的污染源；user 消息里也顺手洗一遍）
            c = m.get("content")
            if isinstance(c, str) and THINK_HINT.search(c):
                body_c, did = _drop_think_blocks(c)
                if did and body_c != c:
                    m["content"] = body_c
                    dropped += 1
            if keep_reasoning and m.get("role") == "assistant":
                # 工具轮：思考字段先收敛成一个再保留，其余私货照剥
                t = thinking_text(m)
                for k in ("reasoning_content", "reasoning"):
                    if k in m:
                        m.pop(k, None)
                details = m.pop("reasoning_details", None)
                if t:
                    m["reasoning_content"] = t
                    n += 1
                if details is not None:
                    m["reasoning_details"] = details   # OpenRouter 系签名块，丢了 Gemini 轮 400
                    n += 1
                for k in list(m.keys()):
                    if k not in MSG_KEEP + ("reasoning_content", "reasoning_details"):
                        m.pop(k, None)
                        n += 1
                continue
            for k in list(m.keys()):
                if k not in MSG_KEEP:
                    m.pop(k, None)
                    n += 1
        if n or dropped:
            log("已清洗请求历史（动过 %d 个字段、丢掉 %d 段混在正文里的思考%s）"
                % (n, dropped, "；本请求思考字段已豁免回传" if keep_reasoning else ""))
    except Exception:
        pass


def split_embedded_think(data):
    """非流式版分离：message.content 里的 <think> 段挪进 reasoning_content。
    分离后正文为空时不分离（保持原样），交给 fill_thinking 的兜底逻辑。"""
    if not CONFIG.get("split_embedded_think", True):
        return
    try:
        ch = (data.get("choices") or [])[0]
        msg = ch.get("message") or {}
        c = msg.get("content")
        if not isinstance(c, str) or not THINK_HINT.search(c):
            return
        parts = THINK_OPEN.split(c)
        think, body = [], parts[0]
        for seg in parts[1:]:
            m = THINK_CLOSE.search(seg)
            if m:
                think.append(seg[:m.start()])
                body += seg[m.end():]
            else:
                think.append(seg)      # 没闭合：整段都算思考（多半被 max_tokens 截断）
        if not think and THINK_CLOSE.search(c):
            # DeepSeek R1 开权重的已知毛病：丢开标签、只有闭合标签。
            # 开闭配对匹配会静默把整段思考放行成正文——按闭合标签一刀切：
            # 前面全是思考，后面才是正文（dev.to 实战文章同款修法）
            m = THINK_CLOSE.search(c)
            think = [c[:m.start()]]
            body = c[m.end():]
        think_join = "\n".join(t.strip() for t in think if t.strip())
        body = body.strip()
        if not think_join:
            return
        if not body:
            # 整段只有思考：挪进 reasoning_content 并清空正文，让接着跑的
            # fill_thinking 按「思考内容当正文」开关决定要不要补回正文——
            # 跟流式的行为对齐（以前这里直接原样返回，原始标签就漏给客户端了）
            msg["content"] = ""
            msg["reasoning_content"] = think_join
            ch["message"] = msg
            log("正文只有 <think> 思考段，已挪进 reasoning_content（%d 字）" % len(think_join))
            return
        msg["content"] = body
        msg["reasoning_content"] = think_join   # 字段名由 try_plain 出口的单字段收敛统一定
        ch["message"] = msg
        log("正文里的 <think> 标签已分离成 reasoning_content（%d 字思考）" % len(think_join))
    except Exception:
        pass


def fill_thinking(data):
    """
    思考型模型可能只给思考内容、正文是空的。
    这时候直接把思考内容填进 content——否则客户端显示一片空白，
    你以为模型坏了，其实它想了半天只是没落到正文。
    """
    if not CONFIG.get("thinking_as_content", True):
        return
    if not thinking_forwardable():
        # 「思考不下发」开着时也别把思考补进正文——那等于换了个地方污染上下文
        return
    try:
        ch = (data.get("choices") or [])[0]
        msg = ch.get("message") or {}
        if (msg.get("content") or "").strip():
            return
        if msg.get("tool_calls"):
            # 这一轮是在调工具，不是「只想了没落正文」：工具调用就是它的输出。
            # 再补一遍正文等于把思考原样复制给客户端，正文里会重复整段思考。
            return
        t = thinking_text(msg)
        if t.strip():
            msg["content"] = t.strip()
            msg.setdefault("x-filled-from", "reasoning")
            ch["message"] = msg
    except Exception:
        pass


