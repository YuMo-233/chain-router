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

# 老记录（first_ask 改造之前落盘的）没经过剥标签，原文只剩前 26 个字符，
# 救不回人话了，只能按特征打个标签——起码比 `<acp tokens="41" type="tex` 强。
def _ask_legacy_label(t):
    s = (t or "").lstrip()
    if s.startswith("<acp") or s.startswith("<bili"):
        return "（系统注入）"
    if s.startswith("[Compressed conversation"):
        return "（压缩上下文）"
    return ""


def ask_view(t):
    """
    状态页「问的什么」这一列怎么显示。
    这张表会被人截图发出去，默认只留前 6 个字，够认出来是哪一次就行。
    """
    t = (t or "").strip()
    if not t:
        return ""
    old = _ask_legacy_label(t)
    if old:
        return old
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


# 有些渠道（免费池的 Nemotron 类模型等）不给独立的思考字段，
# 而是把思考用 <think>…</think> 标签直接写进正文。这边把标签剥出来
# 挪进 reasoning_content（DeepSeek / o 系列的标准字段），客户端就能
# 折叠收纳，正文只剩干净的回答。也有些上游没这个问题，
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


# ------------------------------------------------------------ DSML 残片过滤
# DeepSeek V4 系（不少中转都在用）用一套内部标记 DSML 表示工具调用：
#     <｜｜DSML｜｜ tool_calls> … <｜｜DSML｜｜ invoke name="x"> … </｜｜DSML｜｜ invoke>
# 上游该把这套标记解析成结构化的 tool_calls 再删掉，但流式场景下常常只解析掉
# 开头、把**收尾的几个闭合标签**漏进正文（vLLM 的 issue #40801 / PR #40805 就
# 是这个）。客户端看到正文里冒出 `</｜｜DSML｜｜ invoke>`，同时这一轮既没工具
# 调用也没正文，就停在那儿——「模型卡死了」的真相。
#
# 注意标记里的竖线是**全角** ｜（U+FF5C），不是半角 |。两种都认，有的中转会换。
_SEP = r"(?:｜|\|){1,2}"
DSML_TAG = re.compile(
    r"[<＜]\s*/?\s*" + _SEP + r"\s*DSML\s*" + _SEP +
    r"[^<>＜＞]{0,200}[>＞]", re.I)
"""单个 DSML 标签（开/闭都算，含中间的属性）。属性长度封顶 200 字：万一
正文里孤零零出现一个没闭合的标记头，也不至于把后面一大段正文一起吃掉。"""

DSML_BLOCK = re.compile(
    r"[<＜]\s*/?\s*" + _SEP + r"\s*DSML\s*" + _SEP +
    r"\s*tool[_\s-]?calls[^>＞]*[>＞].*?"
    r"[<＜]\s*/\s*" + _SEP + r"\s*DSML\s*" + _SEP +
    r"\s*tool[_\s-]?calls[^>＞]*[>＞]", re.I | re.S)
"""整块 tool_calls（开标签到闭标签之间的一切）——漏整块时一起删，别留言。"""


DSML_HEAD = re.compile(
    r"[<＜]\s*/?\s*" + _SEP + r"\s*DSML\s*" + _SEP, re.I)
"""标记的头（到第二个 ｜｜ 为止）。用来认出「开了头但还没闭合」的半个标记。"""


def _dsml_partials():
    """标记的**前缀**集合。流可能把 `<｜｜DSML｜｜ invo` 切在两帧中间，
    尾部命中这些前缀就先扣着不发，等下一帧拼全再判。"""
    out = set()
    for sep in ("｜｜", "||", "｜", "|"):
        for lead in ("<", "</", "< ", "</ "):
            head = lead + sep + "DSML" + sep
            for k in range(2, len(head) + 1):
                out.add(head[:k])
    out.add("<")
    return frozenset(out)


DSML_PARTIALS = _dsml_partials()
DSML_HOLD_MAX = 16          # 最多扣这么多字符，再多就不是标记了


class DsmlFilter:
    """流式用：吃掉正文里的 DSML 残片，同时扣住可能是「半个标记」的尾巴。

    两件事必须一起做，分开做都会漏：
    - 只删完整标记不行：`<｜｜DSML｜｜ invo` 和 `ke>` 分两帧到，删的时候两边
      都匹配不上，结果整块原样发给客户端。
    - 只扣尾巴不行：完整的标记永远比尾巴长，扣不住。
    """

    def __init__(self):
        self.tail = ""      # 扣着没发的尾巴（可能是半个标记）
        self.dropped = 0    # 这一轮一共删掉几个标记

    def feed(self, text):
        """喂一帧正文，返回这一帧能安全下发的部分。"""
        if not text:
            return ""
        s = self.tail + text
        self.tail = ""
        s, n1 = DSML_BLOCK.subn("", s)
        s, n2 = DSML_TAG.subn("", s)
        if n1 or n2:
            self.dropped += n1 + n2
            # 标签删掉后只剩换行（`\\n</…>\\n</…>` → `\\n\\n`）：一起吞掉，
            # 否则客户端正文里会多出一截空行。正文中间的空行不动。
            if not s.strip():
                s = ""
            else:
                s = s.rstrip()
        hold = -1
        # ①开了头但还没闭合的标记（`<｜｜DSML｜｜ invo` 后面跟 `ke>`）：
        #    属性还没到齐，先扣住，等下一帧拼全了再删
        last = None
        for last in DSML_HEAD.finditer(s):
            pass
        if last is not None and not re.search(r"[>＞]", s[last.start():]):
            hold = last.start()
        # ②尾巴正好是标记的开头（`<｜｜DS`）：也扣住，别抢着发
        if hold < 0:
            for kk in range(min(len(s), DSML_HOLD_MAX), 0, -1):
                if s[-kk:] in DSML_PARTIALS:
                    hold = len(s) - kk
                    break
        if hold >= 0:
            self.tail = s[hold:]
            s = s[:hold]
        if not s.strip() and (self.tail or n1 or n2):
            # 剩下的只有空白、而且有标记在中间/旁边：空白也一起扣着，
            # 不然客户端正文里会多出一截空行
            self.tail = s + self.tail
            s = ""
        return s

    def flush(self):
        """流末把扣着的尾巴冲出去。尾巴若是半个标记（`<｜｜DS`）后面不会再来了，
        留着只会污染正文——直接丢；只扣下的换行同理（它原本紧挨着被删的标记）。"""
        t, self.tail = self.tail, ""
        if self.dropped and not t.strip():
            return ""
        if len(t) >= 2 and t.strip() in DSML_PARTIALS:
            return ""
        return t


def strip_dsml_junk(text):
    """非流式用：把正文里的 DSML 残片删干净。返回 (正文, 删掉几个标记)。

    只认带 `｜｜DSML｜｜`（或 `||DSML||`）的形状，正文里单纯聊 DSML 这个词
    不会被误伤。"""
    if not isinstance(text, str) or not text:
        return text, 0
    if "dsml" not in text.lower():
        return text, 0
    s, n1 = DSML_BLOCK.subn("", text)
    s, n2 = DSML_TAG.subn("", s)
    n = n1 + n2
    if not n:
        return text, 0
    if not s.strip():
        return "", n
    return s.rstrip(), n


DSML_WAKE_NOTE = ("（系统提示：你上一轮的输出没有产生任何可见内容，"
                  "看起来是工具调用没有正确发出。）\n"
                  "请接着继续完成任务：需要调用工具就直接调用，"
                  "不需要就直接写出正文。")


def dsml_wake_body(body, said=""):
    """造一个「接着往下说」的请求：把上一轮已经说出去的正文（如果有）补成
    assistant 消息，再追一条 user 提示。只动这一次请求，不回写、不落盘。"""
    nb = dict(body)
    msgs = list(body.get("messages") or [])
    if isinstance(said, str) and said.strip():
        msgs.append({"role": "assistant", "content": said})
    msgs.append({"role": "user", "content": DSML_WAKE_NOTE})
    nb["messages"] = msgs
    return nb


# ------------------------------------------------------------ 系统提示词注入（嘱咐）
# 路由器把请求转给上游之前，往 system 段末尾悄悄追加一段嘱咐（词表
# 「系统提示词注入」）。客户端看不到、不写进历史、不落盘；会话指纹的
# 锚点本来就跳过 system，短号不受影响。

INJECT_MAX = 2000
"""注入文案的字数上限。system 在超长裁剪时是「一条不丢」的（保 system
优先于保历史），手滑贴几万字进去会把对话历史挤掉，保存时就得拦。"""

INJECT_DEFAULT_TEXT = ("思考保持极简。不复述已知、不自我检查、不废话。"
                             "只在关键分叉处展开推理；其余直接从简到结论。"
                             "回答直接切入要点，一句能说清不用三句。"
                             "技术术语保持精确，代码块不变，报错原文引用。"
                             "模式：[现象] [动作] [原因]. [下一步].")


def _preset_text(inj):
    """预设文案。键不存在（从没配过）= 用出厂默认；配过就照存的来，
    包括用户自己删成了空串（那就是真的不发）。跟页面显示口径保持一致：
    页面上看到什么字，发出去的就是什么字。"""
    t = inj.get("text") if isinstance(inj, dict) else None
    if t is None:
        return INJECT_DEFAULT_TEXT
    return t.strip() if isinstance(t, str) else ""


def _inject_text(cfg, group):
    """这个组这一轮该注入的话。返回空串 = 不注入。

    组开关关 = 一个字不发；组框有字 = 完全顶替预设；组框空 + 全局开关开
    = 用预设。全局开关只管预设本身，组框写了字照发。"""
    inj = cfg.get("system_inject") if isinstance(cfg.get("system_inject"), dict) else {}
    by_chain = cfg.get("system_inject_by_chain") \
        if isinstance(cfg.get("system_inject_by_chain"), dict) else {}
    gi = by_chain.get(group)
    preset = _preset_text(inj) if inj.get("on") else ""
    if isinstance(gi, dict):
        if not gi.get("on"):
            return ""
        t = gi.get("text") or ""
        return t.strip() if t.strip() else preset
    return preset


def apply_system_inject(body, cfg, group):
    """把嘱咐拼进第一条 system 消息末尾（换行隔开）；没带 system 就新建一条
    插在最前。只改发往上游的请求体，返回 None（调用方直接继续用原 body）。"""
    try:
        t = _inject_text(cfg, group)
        if not t:
            return
        msgs = body.get("messages")
        if not isinstance(msgs, list) or not msgs:
            return
        head = 0
        while head < len(msgs) and isinstance(msgs[head], dict) \
                and (msgs[head].get("role") or "") in ("system", "developer"):
            head += 1
        if head:
            c = msgs[0].get("content")
            c = c if isinstance(c, str) else ""
            msgs[0]["content"] = (c + "\n" + t) if c.strip() else t
        else:
            msgs.insert(0, {"role": "system", "content": t})
        body["messages"] = msgs
        log("已注入系统提示词（%s，%d 字）" % (group or "默认组", len(t)))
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


