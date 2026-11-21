"""sessions：调用记录里「这条是哪个会话」——用请求内容自己算，不依赖任何代理。

为什么要算：客户端（Claude Code 等）每轮把**整段**对话历史重新发上来，所以同一
会话的请求长得像「同一棵树不断往上长」。但首条 user 消息常被客户端/中间代理塞满
包装块（`<acp …>`、`<system-reminder>`、`<bili>`、压缩摘要），拿它当标签没有可读性。
既然内容里有稳定线索（历史只会追加、开头和尾巴各自连续），就拿它算指纹。

认会话三步（依次尝试，第一步成功就停）：
  ① 客户端自报身份：`body.metadata.user_id` / `body.user` / 几个会话头。直连时最准。
  ② 开头锚点：最前面几条「有实质内容」的 user/assistant 消息的短哈希，登记表里有就认。
  ③ 尾巴锚点：上一轮末尾若干条消息的哈希；开头被压缩改写（折叠）时靠它兜底。

都认不出：发一个新短号（6 位 hex）。短号从内容哈希推出来，重启后同一会话仍是同号。
"""
import atexit
import hashlib
import json
import os
import random
import tempfile
import threading
import time

from .state import *

_SAVE_LOCK = threading.Lock()
_LAST_SAVE = [0.0]
_DIRTY = [False]

# 会话的标志形象：200 个风格差异大的 emoji，一个会话认领一个、用完不换。
# 6 位十六进制在表格里长一个样，翻记录时眼睛抓不住；emoji 一眼就分得清
# 「这条和上一条是不是同一轮对话」。登记表上限也是 200，池子刚好一人一个。
# 挑的时候刻意避开长得像的（😀😃😄 只留一个），也避开带明确褒贬含义、
# 容易被误读成「这个会话失败了」的脸。
EMOJI_POOL = [
    # —— 动物 ——
    "🐱", "🐶", "🦊", "🐼", "🦁", "🐸", "🐵", "🐷", "🐮", "🐯",
    "🐨", "🐰", "🐭", "🐹", "🦔", "🦦", "🦥", "🦄", "🐔", "🐧",
    "🦉", "🦆", "🦅", "🦋", "🐝", "🐢", "🐙", "🦑", "🦀", "🐡",
    "🐠", "🐬", "🐳", "🦈", "🐊", "🦎", "🐍", "🦕", "🦖", "🐘",
    "🦒", "🦓", "🐆", "🐅", "🐻", "🐺", "🦌", "🐐", "🐑", "🐴",
    # —— 表情 ——
    "👽", "🤖", "😎", "🥺", "🤯", "😴", "🤔", "🙃", "🥳", "😇",
    "🤠", "🥸", "🤓", "🧐", "😌", "🫠", "🥴", "🤪", "😵‍💫", "🫡",
    "👻", "🎃", "💀", "🤡", "🧙", "🧚", "🧜", "🧛", "🦸", "🦹",
    "👶", "🧑‍🚀", "🧑‍🍳", "🧑‍🎨", "🧑‍🔬", "🧑‍🌾", "🧑‍✈️", "🕵️", "💂", "🥷",
    # —— 食物 ——
    "🍕", "🍔", "🍟", "🌮", "🌯", "🍜", "🍣", "🍤", "🍩", "🍪",
    "🎂", "🍰", "🧁", "🍫", "🍬", "🍭", "🍦", "🍨", "🍧", "🥧",
    "🍓", "🍒", "🍑", "🍍", "🥝", "🍇", "🍉", "🍊", "🍋", "🥑",
    "🌽", "🥕", "🍄", "🥦", "🧄", "🧅", "🥐", "🥖", "🧀", "🥞",
    # —— 物件 ——
    "🚀", "🛸", "✈️", "🚁", "⛵", "🚂", "🚗", "🚲", "🛹", "🛼",
    "🎸", "🎺", "🥁", "🎹", "🎻", "🪕", "🎤", "🎧", "🎬", "📷",
    "🔮", "🧩", "🎲", "🎯", "🎰", "🪄", "🔭", "🔬", "🧪", "🧬",
    "⚙️", "🔧", "🔨", "🪚", "🧲", "🔋", "💡", "🕯️", "📚", "📜",
    "🗺️", "🧭", "⏳", "⌛", "🕰️", "🔔", "🎁", "🎈", "🎉", "🏆",
    "⭐", "🌟", "✨", "🌈", "🔥", "❄️", "🌊", "🌋", "🌪️", "⚡",
    "🌵", "🌻", "🌹", "🌷", "🍀", "🌿", "🍁", "🌲", "🌴", "🪴",
    "🌙", "☀️", "🌍", "🪐", "☄️", "🌠", "🫧", "💎", "🧊", "🪞",
]


def _pick_emoji():
    """从池子里随便挑一个还没被别的会话占着的。返回空串＝池子满了。

    随机而不是按顺序取第一个：按顺序的话，前几个会话永远拿🐱🐶🦊，
    开三年也是这几张脸，毫无意思。随机的代价是「同一个新会话在不同机器上
    脸不同」——但 emoji 只是给人眼的提示，真要对照还是看后面那个短号。

    只在这一步随机一次，结果立刻写进登记表，之后重启、翻页都不变。
    调用方必须已经持有 SESSIONS_LOCK。"""
    used = {rec.get("emoji") for rec in SESSIONS.values() if rec.get("emoji")}
    free = [e for e in EMOJI_POOL if e not in used]
    return random.choice(free) if free else ""


def _mint(code):
    """内容哈希 -> 短号。

    长度固定 6 位：调用记录里一行一格，再长就挤了。撞了（已有别的会话占了这 6 位）
    就把整段哈希当号——宁可长一点也不串会话。code 为空时返回空串（不参与会话）。"""
    if not code:
        return ""
    sid = code[:6]
    if sid not in SESSIONS:
        return sid
    # 6 位已占了：看看是不是自己（同一 code）——自报身份分支自己处理，这里不查
    # 直接换长号：内容锚点能再对上的会话本来就走②③分支，不会重复造号
    return code


def _digest(parts):
    """把若干条消息内容压成一个短哈希。空内容跳过，否则所有请求都一样。"""
    h = hashlib.sha1()
    for p in parts:
        p = (p or "").strip()
        if not p:
            continue
        h.update(p.encode("utf-8", "ignore"))
        h.update(b"\x00")
    return h.hexdigest()[:16]


def _msg_text(m):
    if not isinstance(m, dict):
        return ""
    c = m.get("content")
    if isinstance(c, list):
        c = "".join(b.get("text", "") for b in c if isinstance(b, dict))
    return c if isinstance(c, str) else ""


def _anchors(body):
    """算出这次请求的两个特征：开头锚点（前 3 条有内容的人话）和尾巴锚点（后 5 条）。

    两条硬规矩：
    1. **跳过 system 消息**。所有对话共用同一段系统提示词是常态，
       拿它当锚点会让毫不相干的会话全撞到一起，认人就成了笑话。
    2. 只认人话（user/assistant 的有内容消息）。工具输出、系统提醒这些
       跟着对话走但与"这轮是谁"无关。

    同一会话后续轮次里，前几轮的头几句话一定还是开头那几条，
    上一轮的尾巴也一定还在这轮历史里——所以两头都能对上。"""
    msgs = body.get("messages") or []
    filled = [m for m in msgs
              if isinstance(m, dict)
              and (m.get("role") or "") not in ("system", "developer")
              and _msg_text(m).strip()]
    head = [_digest([_msg_text(m)]) for m in filled[:3]]
    tail = [_digest([_msg_text(m)]) for m in filled[-5:]]
    return head, tail


def _self_reported(body, headers=None):
    """客户端自己报的会话身份。没有就返回空串。"""
    if isinstance(body, dict):
        md = body.get("metadata")
        if isinstance(md, dict):
            for k in ("user_id", "session_id", "conversation_id"):
                v = md.get(k)
                if isinstance(v, str) and v.strip():
                    return "meta:" + v.strip()
        for k in ("user", "session_id", "prompt_cache_key"):
            v = body.get(k)
            if isinstance(v, str) and v.strip():
                return "body:" + v.strip()
    if headers:
        for k in ("x-claude-code-session-id", "x-session-id", "session-id",
                  "x-acp-session", "x-opencode-session-id", "x-opencode-session"):
            v = headers.get(k)
            if isinstance(v, str) and v.strip():
                return "hdr:" + v.strip()
    return ""


def session_id(body, headers=None):
    """认出这次请求属于哪个会话，返回短号；给不出就给新号。
    页面测试这类不参与会话的请求，由调用方传 None/空 body 跳过。"""
    if not isinstance(body, dict):
        return ""
    msgs = body.get("messages") or []
    if not msgs:
        return ""
    head, tail = _anchors(body)
    self_id = _self_reported(body, headers)
    now = time.time()
    with SESSIONS_LOCK:
        # 先把过期的清掉，免得拿一个「早就死了」的号继续用
        for k in [k for k, v in SESSIONS.items()
                  if now - (v.get("last") or 0) > SESSION_TTL]:
            SESSIONS.pop(k, None)
        # ① 自报身份：按自报串算一个哈希当号（重启不变）
        if self_id:
            code = hashlib.sha1(self_id.encode("utf-8", "ignore")).hexdigest()[:16]
            sid = _find_or_mint(code, head, tail, now)
            _bump(sid, head, tail, now)
        else:
            # ②/③ 内容特征：先在开头锚点里找，再在尾巴锚点里找
            sid = ""
            for feat, key in ((head, "head"), (tail, "tail")):
                for anchor in feat:
                    if not anchor:
                        continue
                    hit = next((s for s, rec in SESSIONS.items()
                                if anchor in (rec.get(key) or [])), "")
                    if hit:
                        sid = hit
                        _bump(sid, head, tail, now)
                        break
                if sid:
                    break
            if not sid:
                # 都认不出：新号用开头锚点（或尾巴）推出来，重启后同会话照样对得上
                seed = head[0] if head else (tail[0] if tail else "")
                code = _digest([seed]) if seed else ""
                sid = _mint(code)
                _bump(sid, head, tail, now)
    # 写盘放在锁外：_write 自己也要拿 SESSIONS_LOCK，锁内调就是自锁死
    _save_throttled()
    return sid


def _find_or_mint(code, head, tail, now):
    """自报身份分支用：同一个 code 已经登记过就用原号，否则发新号。"""
    for sid, rec in SESSIONS.items():
        if rec.get("code") == code:
            return sid
    sid = _mint(code)
    SESSIONS.setdefault(sid, {"code": code, "head": [], "tail": [],
                              "emoji": _pick_emoji(),
                              "first": now, "last": now, "n": 0})
    return sid


def emoji_of(sid):
    """这个会话的 emoji（认领过才有）。页面显示用。
    只读一个值，dict.get 本身是原子的，不必拿锁。"""
    rec = SESSIONS.get(sid or "")
    return (rec or {}).get("emoji") or ""


def _bump(sid, head, tail, now):
    """记下这个号又出现了一次：滚动更新特征集合，末见时间、计数往前推。"""
    rec = SESSIONS.get(sid)
    if not rec:
        rec = {"code": "", "head": [], "tail": [], "first": now, "last": now, "n": 0}
        SESSIONS[sid] = rec
    # 第一次露面就认领一个 emoji，写进登记表、以后不换（重启也不变）。
    # 池子被占满（200 个会话都在）就留空，页面只显示短号
    if not rec.get("emoji"):
        rec["emoji"] = _pick_emoji()
    rec["last"] = now
    rec["n"] = int(rec.get("n") or 0) + 1
    # 特征集合各留最近 8 个：会话「长」了，开头会加新条目，尾巴会往后挪
    for key, vals in (("head", head), ("tail", tail)):
        cur = list(rec.get(key) or [])
        for v in vals:
            if v and v not in cur:
                cur.append(v)
        rec[key] = cur[-8:]
    # 淘汰：最多 SESSIONS_KEEP 个，删最久没见的
    if len(SESSIONS) > SESSIONS_KEEP:
        order = sorted(SESSIONS.items(), key=lambda kv: kv[1].get("last") or 0)
        for k, _ in order[: max(0, len(SESSIONS) - SESSIONS_KEEP)]:
            SESSIONS.pop(k, None)


# ---- 落盘 ----

def _save_throttled():
    """2 秒节流写盘：清闲时立刻写，忙时合并成一次。
    与 members.py 同套路：记脏 + 定时器补写，进程被杀也不丢最后一条。"""
    now = time.time()
    with _SAVE_LOCK:
        _DIRTY[0] = True
        if now - _LAST_SAVE[0] < 2.0:
            if _TIMER[0] is None or not _TIMER[0].is_alive():
                _TIMER[0] = threading.Timer(2.0, _flush)
                _TIMER[0].daemon = True
                _TIMER[0].start()
            return
        _LAST_SAVE[0] = now
    _write()


_TIMER = [None]


def _flush():
    with _SAVE_LOCK:
        if not _DIRTY[0]:
            return
        _DIRTY[0] = False
        _LAST_SAVE[0] = time.time()
    _write()


def _write():
    try:
        with SESSIONS_LOCK:
            data = {k: dict(v) for k, v in SESSIONS.items()}
        fd, tmp = tempfile.mkstemp(dir=os.path.dirname(SESSIONS_PATH), suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        json.loads(open(tmp, encoding="utf-8").read())   # 落盘前自检：坏文件不许盖掉好的
        os.replace(tmp, SESSIONS_PATH)
    except Exception:
        try:
            from .core import log as _log
            _log("会话登记写在盘上失败了（不影响内存里认号）")
        except Exception:
            pass


def load_sessions():
    """启动时读回登记表。坏文件就当空的（不阻断启动）。"""
    global SESSIONS
    try:
        with open(SESSIONS_PATH, encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            data = {}
    except FileNotFoundError:
        data = {}
    except Exception:
        data = {}
    need_save = False
    with SESSIONS_LOCK:
        SESSIONS.clear()
        for k, v in data.items():
            if isinstance(v, dict) and isinstance(k, str):
                SESSIONS[k] = v
        # emoji 是后加的：老登记表里的会话还没有，读回时补发一遍。
        # 立刻写回盘，免得每次启动都重算（结果一样，只是白算）
        for rec in SESSIONS.values():
            if not rec.get("emoji"):
                rec["emoji"] = _pick_emoji()
                need_save = True
    if need_save:
        _save_throttled()


# 优雅退出前把没写下去的补上
atexit.register(_flush)
