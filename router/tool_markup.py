"""工具标记修复：把正文里的非标工具调用标记换成真正的 tool_calls。

有的上游会把工具调用当成正文文本输出：模型想调工具时吐一串自家格式的标记，
上游没认出来，原样透传给客户端。客户端看到一坨标记文本，既没工具调用也没
正经回答，这一轮就白跑了。

各家标记长得不一样（带命名空间前缀、属性形/元素形参数、全角尖括号、闭标签
干脆不发），所以**认的时候要宽**：只认「工具调用形状」这个结构签名，不钉死
某个词。但**改的时候要严**，三道闸门全过才敢造工具调用：
  ① 请求里声明了 tools（没有工具声明，模型不可能合法地调工具）
  ② 解析出的名字对得上声明的工具（大小写不敏感）
  ③ 参数能解析成 JSON 对象（null / 数组 / 半截 JSON 一律不认）
闸门不过就只删标记、不造调用——宁可少修一次，也不能凭空造一个工具调用出去。

和 thinking 里 DSML 残片过滤（DsmlFilter）的分工：那边是「删干净 + 唤醒
重说」，这边是「认出来就真造工具调用」。
"""
import json
import re

FENCE = "```"                      # 代码围栏：围栏里的东西一个标记都不认
TOOL_MARKUP_HOLD_MAX = 32          # 尾巴最多扣这么多字符，再多就不是标记了
TOOL_MARKUP_BLOCK_MAX = 65536      # 单块上限：超过就当它不是在调工具，原样吐出去
TOOL_MARKUP_MAX_CALLS = 8          # 一次正文里最多修出这么多个调用，防炸
MARKUP_INDEX_BASE = 1000           # 合成调用的 index 起点：躲开上游自己的 0/1/2

_SEP_OPT = r'(?:｜|\|){0,2}'        # 竖线：全角、半角、或者根本没有
_GT_OPT = r'[>＞]'
_GT_RE = re.compile(_GT_OPT)
_LT_ESC = r'[<＜]\s*\\?\s*/?\s*'  # 开尖括号：可能带反斜杠（转义过的标记）
_CL_ESC = r'[<＜]\s*(?:\\?\s*/\s*|/\s*\\?\s*)'  # 闭尖括号：斜杠前后哪个带反斜杠都认

# 工具调用块的「家族名」。不钉死某个牌子：同一个模型家族换个前缀、换个版本号
# 就换一套写法，认结构不认牌子。
_NAME_ROOTS = r'(?:tool[\s_-]?calls?|function[\s_-]?calls?|invoke|arguments?)'
_NS_PREFIX = r'(?:[A-Za-z][\w.-]{0,32}' + _SEP_OPT + r'\s*)?'
_HEAD_CORE = _LT_ESC + _SEP_OPT + r'\s*' + _NS_PREFIX + _NAME_ROOTS

TOOL_MARKUP_HEAD = re.compile(_HEAD_CORE, re.I)
"""标记的头（认到家族名为止）：用来认出「开了头还没闭合」的半个标记。"""

TOOL_MARKUP_CLOSE = re.compile(
    _CL_ESC + _SEP_OPT + r'\s*' + _NS_PREFIX + _NAME_ROOTS +
    r'[^<>＜＞]{0,60}' + _GT_OPT, re.I)
"""闭标签。有的上游干脆不发，所以它只是「块到头了」的一种信号。"""

# 块内的参数标签：arg_key/arg_value 是一族，key/value、name/definition 是另一族。
_ARG_KEY = r'(?:arg[\s_-]?key|key|name|definition|tool[\s_-]?name)'
_ARG_VAL = r'(?:arg[\s_-]?value|value|definition|arguments?)'
_NAME_ELEM = r'(?:tool[\s_-]?name|function[\s_-]?name|name)'
_NAME_KEYS = ("name", "tool_name", "function", "fn")
_ARGS_KEYS = ("arguments", "argument", "args", "params", "parameters", "input")

_DQ = chr(34)
_SQ = chr(39)
# 开标签上的属性：name="x" / name="x" / name=x 三种引号写法都吃。
_ATTR_ANY = re.compile(
    r'\b([A-Za-z_][\w-]{0,20})\s*=' + r'\s*' + r'(?:'
    + _DQ + '([^' + _DQ + ']{0,2000})' + _DQ
    + '|' + _SQ + '([^' + _SQ + ']{0,2000})' + _SQ
    + r'|[^\s' + _DQ + _SQ + r'<>＜＞]{1,2000})',
    re.S)
"""g1=属性名，g2/g3/g4=双引号值 / 单引号值 / 裸值。"""


def _clean_fence(text):
    """把代码围栏里的内容抹成空格（长度不变，指针位置不用换算）。"""
    out = list(text)
    opened = -1
    for m in re.finditer(re.escape(FENCE), text):
        if opened < 0:
            opened = m.start()
        else:
            for i in range(opened, m.end()):
                if out[i] != "\n":
                    out[i] = ' '
            opened = -1
    if opened >= 0:
        for i in range(opened, len(out)):
            if out[i] != "\n":
                out[i] = ' '
    return "".join(out)


def _nearest_tool_name(raw, tool_names):
    """从一段文字里挑最像工具名的词：精确 → 忽略大小写 → 容忍噪音（三级降级）。"""
    if not raw:
        return ""
    low = {}
    for n in tool_names:
        low[n.lower()] = n
    exact = set(tool_names)
    cands = re.findall(r"[A-Za-z_][\w.-]{1,60}", raw)
    for c in cands:
        if c in exact:
            return c
    for c in cands:
        if c.lower() in low:
            return low[c.lower()]
    for c in cands:
        for k, real in low.items():
            if len(k) >= 4 and k in c.lower():
                return real
    return ""


def _norm_args(val):
    """参数值转 dict。空当空对象；JSON 对象直接用；null/数组/数字一律判坏（None）。"""
    if val is None:
        return {}
    if isinstance(val, dict):
        return val
    if not isinstance(val, str):
        return None
    t = val.strip()
    if not t:
        return {}
    t = t.replace("&quot;", _DQ).replace("&apos;", _SQ).replace("&amp;", "&")
    for cand in (t, t.replace(_SQ, _DQ)):
        try:
            obj = json.loads(cand)
        except Exception:
            continue
        return obj if isinstance(obj, dict) else None
    return None


def _tag_open_re(kind):
    return re.compile(r'[<＜]\s*\\?\s*(?:' + kind + r')[^<>＜＞]{0,40}' + _GT_OPT, re.I)


def _tag_close_re(kind):
    return re.compile(r'[<＜]\s*\\?\s*/\s*(?:' + kind + r')[^<>＜＞]{0,40}' + _GT_OPT, re.I)


def _tag_inners(body, kind):
    """把 <tag>xxx</tag> 拆成 [(xxx, 起点, 终点)]，按出现顺序。"""
    op = _tag_open_re(kind)
    cl = _tag_close_re(kind)
    out = []
    pos = 0
    while True:
        m = op.search(body, pos)
        if not m:
            break
        c = cl.search(body, m.end())
        if not c:
            pos = m.end()
            continue
        out.append((body[m.end():c.start()].strip(), m.start(), c.end()))
        pos = c.end()
    return out


def _pair_args(body):
    """把块里的 key/value 标签拆成 (k, v) 列表：key 之后、下一个 key 之前的 value 算它的。"""
    keys = _tag_inners(body, _ARG_KEY)
    vals = _tag_inners(body, _ARG_VAL)
    pairs = []
    for i, (k, _ks, ke) in enumerate(keys):
        nxt = keys[i + 1][1] if i + 1 < len(keys) else len(body)
        for (v, vs, _ve) in vals:
            if ke <= vs < nxt:
                pairs.append((k, v))
                break
    return pairs


def _json_in(text):
    """块里直接是 JSON 的时候，把第一个能解析出来的对象找出来。"""
    t = text.replace("&quot;", _DQ).replace("&apos;", _SQ).replace("&amp;", "&")
    dec = json.JSONDecoder()
    for i, ch in enumerate(t):
        if ch != "{":
            continue
        try:
            obj, _end = dec.raw_decode(t[i:])
        except Exception:
            continue
        if isinstance(obj, dict):
            return obj
    return None


def _json_args(text):
    """JSON 形态的块：信封结构（name + arguments）剥掉名字，剩下的当参数。"""
    obj = _json_in(text)
    if not isinstance(obj, dict):
        return None
    for k, v in obj.items():
        if k.lower() in _ARGS_KEYS and isinstance(v, dict):
            return v
    return {k: v for k, v in obj.items() if k.lower() not in _NAME_KEYS}


def _collect_args(body):
    """块里的参数转 dict。参数不合规矩返回 None（整块不认）。"""
    out = {}
    for k, v in _pair_args(body):
        kl = k.lower()
        if kl in _NAME_KEYS:
            continue                      # 这是工具名，不是参数
        nv = _norm_args(v)
        if kl in _ARGS_KEYS:
            if not isinstance(nv, dict):
                return None               # 参数不是对象 → 整个块判坏
            out.update(nv)
            continue
        out[k] = nv if nv is not None else v
    if not out:
        got = _json_args(body)
        if isinstance(got, dict):
            return got
    return out

def _parse_one(block, tool_names):
    """解析单个块。返回 (name, args)；认不出返回 (None, None)。"""
    pairs = _pair_args(block)
    for k, v in pairs:
        if k.lower() in _NAME_KEYS:
            cand = _nearest_tool_name(v, tool_names)
            if cand:
                return cand, _collect_args(block)
    m = TOOL_MARKUP_HEAD.search(block)
    head = block[:m.end()] if m else block[:200]
    for am in _ATTR_ANY.finditer(head):
        if am.group(1).lower() in _NAME_KEYS:
            raw = am.group(2) or am.group(3) or am.group(4) or ""
            cand = _nearest_tool_name(raw, tool_names)
            if cand:
                return cand, _collect_args(block)
    for (txt, _s, _e) in _tag_inners(block, _NAME_ELEM):
        cand = _nearest_tool_name(txt, tool_names)
        if cand:
            return cand, _collect_args(block)
    tail = block[m.end():] if m else block
    cut = _tag_open_re(_ARG_KEY).search(tail)
    cand = _nearest_tool_name(tail[:cut.start()] if cut else tail[:200], tool_names)
    if cand:
        return cand, _collect_args(block)
    cand = _nearest_tool_name(block[:400], tool_names)
    if cand:
        return cand, _collect_args(block)
    return None, None


def _block_end(probe, gt_end):
    """块到哪儿收尾：优先闭标签；没有闭标签就认到空行（段落）为止。
    返回 -1 表示还没收尾（流式要接着等）。"""
    cm = TOOL_MARKUP_CLOSE.search(probe, gt_end)
    if cm:
        return cm.end()
    nxt = re.search(r"\n\s*\n", probe[gt_end:])
    if nxt:
        return gt_end + nxt.start()
    return -1


def parse_call_blocks(text, tool_names, fenced=True):
    """非流式入口。返回 (calls, cleaned, hits)。

    hits==0 表示压根没标记；hits>0 而 calls 为空表示标记认出来了但没过闸门
    （只删不造）。"""
    if not isinstance(text, str) or not text:
        return [], text, 0
    names = list(tool_names or ())
    if not names:
        return [], text, 0
    probe = _clean_fence(text) if fenced else text
    calls = []
    spans = []
    hits = 0
    pos = 0
    while pos < len(probe):
        m = TOOL_MARKUP_HEAD.search(probe, pos)
        if not m:
            break
        gt = _GT_RE.search(probe, m.end())
        if not gt:
            break
        end = _block_end(probe, gt.end())
        if end < 0 or end - m.start() > TOOL_MARKUP_BLOCK_MAX:
            pos = gt.end()
            continue
        hits += 1
        name, args = _parse_one(probe[m.start():end], names)
        if name and isinstance(args, dict) and len(calls) < TOOL_MARKUP_MAX_CALLS:
            calls.append({"name": name, "arguments": args})
        spans.append((m.start(), end))
        pos = end
    if not spans:
        return [], text, 0
    out = []
    last = 0
    for a, b in spans:
        out.append(text[last:a])
        last = b
    out.append(text[last:])
    return calls, "".join(out).strip(), hits


def as_tool_calls(calls, start=0, index_base=0):
    """内部形状转 OpenAI 形状。id / type / index 三个一个都不能少。"""
    out = []
    for i, c in enumerate(calls):
        n = start + i
        out.append({
            "id": c.get("id") or ("call_markup_%d" % n),
            "type": "function",
            "index": index_base + n,
            "function": {
                "name": c["name"],
                "arguments": json.dumps(c["arguments"], ensure_ascii=False),
            },
        })
    return out


def _hold_tail(s):
    """帧尾是不是半个标记？是就返回该扣住的位置，否则 -1。"""
    k = s.rfind("<")
    if k < 0 or len(s) - k > 61:
        return -1
    frag = s[k + 1:]
    if len(frag) > 60 or ">" in frag or "＞" in frag:
        return -1
    if not frag:
        return k
    c = frag[0]
    if ("a" <= c <= "z") or ("A" <= c <= "Z") or c == "_" or c == "\\" or c == "＼":
        return k
    return -1


class MarkupFilter:
    """流式用：吃掉正文里的标记块，攒齐一整块再决定造不造调用。

    三件事得一起做，少一样就漏：
    - 只删完整标记不行：标记被切在两帧中间时两边都匹配不上，整块原样漏给客户端；
    - 只扣尾巴也不行：完整的块永远比尾巴长，扣不住；
    - 代码围栏里的东西不能动：示例代码里常有这类字样，动了就毁正文。
    """

    def __init__(self, tool_names, enabled=True):
        self.tool_names = list(tool_names or ())
        self.enabled = bool(enabled) and bool(self.tool_names)
        self.tail = ""          # 扣着没发的尾巴（半个标记 / 半个围栏）
        self.buf = ""           # 开了块还没收尾的一整块
        self.pending = False
        self.in_fence = False
        self.dropped = 0        # 吃掉过几个块
        self.calls = []         # 修出来的调用

    def take_calls(self):
        out = self.calls
        self.calls = []
        return out

    def _take(self, block):
        self.dropped += 1
        name, args = _parse_one(block, self.tool_names)
        if name and isinstance(args, dict) and len(self.calls) < TOOL_MARKUP_MAX_CALLS:
            self.calls.append({"name": name, "arguments": args})

    def _scan(self, piece):
        """扫一段正文。返回 (能下发的文字, 扣着的尾巴)。"""
        out = []
        s = piece
        hold = ""
        while s:
            if self.pending:
                block = self.buf + s
                end = _block_end(block, 0)
                if end >= 0:
                    self._take(block[:end])
                    s = block[end:]
                    self.buf, self.pending = "", False
                    continue
                if len(block) > TOOL_MARKUP_BLOCK_MAX:
                    out.append(block)
                    self.buf, self.pending = "", False
                    s = ""
                    break
                self.buf = block
                s = ""
                break
            m = TOOL_MARKUP_HEAD.search(s)
            if not m:
                h = _hold_tail(s)
                if h >= 0:
                    hold = s[h:]
                    out.append(s[:h])
                else:
                    out.append(s)
                s = ""
                break
            gt = _GT_RE.search(s, m.end())
            if not gt:
                hold = s[m.start():]
                out.append(s[:m.start()])
                s = ""
                break
            out.append(s[:m.start()])
            block = s[m.start():]
            end = _block_end(block, gt.end() - m.start())
            if end >= 0:
                self._take(block[:end])
                s = block[end:]
                continue
            if len(block) > TOOL_MARKUP_BLOCK_MAX:
                out.append(block)
                s = ""
                break
            self.buf, self.pending = block, True
            s = ""
            break
        return "".join(out), hold

    def feed(self, text):
        """喂一帧正文，返回这帧能安全下发的部分；修出来的调用进 self.calls。"""
        if not text:
            return ""
        s = self.tail + text
        self.tail = ""
        if not self.enabled:
            return s
        out = []
        i = 0
        while i < len(s):
            if self.in_fence:
                j = s.find(FENCE, i)
                if j >= 0:
                    out.append(s[i:j + 3])
                    i = j + 3
                    self.in_fence = False
                    continue
                piece = s[i:]
                t = len(piece) - len(piece.rstrip("`"))
                if 0 < t < 3:
                    self.tail = piece[len(piece) - t:]
                    piece = piece[:len(piece) - t]
                out.append(piece)
                i = len(s)
                break
            j = s.find(FENCE, i)
            if j < 0:
                piece = s[i:]
                bhold = ""
                t = len(piece) - len(piece.rstrip("`"))
                if 0 < t < 3:
                    bhold = piece[len(piece) - t:]
                    piece = piece[:len(piece) - t]
                txt, mhold = self._scan(piece)
                out.append(txt)
                hold = mhold + bhold
                if hold:
                    self.tail = hold
                i = len(s)
                break
            txt, mhold = self._scan(s[i:j])
            out.append(txt + mhold)
            out.append(FENCE)
            i = j + 3
            self.in_fence = True
        return "".join(out)

    def flush(self):
        """流末调用：扣着的东西原样吐出来（没凑成完整调用，一个字节都不能丢）。"""
        rest = self.tail + self.buf
        self.tail, self.buf, self.pending = "", "", False
        return rest


def repair_message(data, tool_names, limit=TOOL_MARKUP_MAX_CALLS):
    """非流式入口：把一条响应里的工具调用标记换成真的 tool_calls。

    返回 (fixed, hits)。上游已经解析好的调用保留在前，修出来的接在后面、
    索引接着排，不覆盖上游的成果。"""
    try:
        if not tool_names or not isinstance(data, dict):
            return 0, 0
        ch = (data.get("choices") or [{}])[0] or {}
        msg = ch.get("message") or {}
        if not isinstance(msg, dict):
            return 0, 0
        exist = list(msg.get("tool_calls") or [])
        fixed = 0
        hits = 0
        for key in ("content", "reasoning_content"):
            src = msg.get(key)
            if not isinstance(src, str) or not src:
                continue
            calls, cleaned, h = parse_call_blocks(src, tool_names)
            if not h:
                continue
            hits += h
            if calls and fixed < limit:
                take = calls[:limit - fixed]
                exist = exist + as_tool_calls(take, start=len(exist))
                fixed += len(take)
            msg[key] = cleaned
        if not hits:
            return 0, 0
        if exist:
            msg["tool_calls"] = exist
        ch["message"] = msg
        if fixed and ch.get("finish_reason") in (None, "", "stop"):
            ch["finish_reason"] = "tool_calls"
        return fixed, hits
    except Exception:
        return 0, 0
