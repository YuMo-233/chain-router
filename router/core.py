"""core：全局常量、日志、组解析、错误识别与解释、judge、上游请求、
思考处理全家、HTTP 基础异常——被其余所有模块共享的底层。"""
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
from . import state        # 亲和表 AFFINITY 要跨函数就地读写，用模块属性引用
from . import members      # 成员快照：每条成功真实流量顺手记一份
from . import anthropic_compat  # protocol="anthropic" 的供应商要翻请求/响应
from .stream_trace import transport_failure
from . import thinking_shape

def _raw_add(ts, msg, kind):
    """把一行塞进网页镜像用的环形缓冲。序号单调递增，页面按序号增量拉。"""
    with RAW_LOCK:
        state.RAW_SEQ += 1
        RAWS.append((state.RAW_SEQ, ts, msg, kind))


def raw(msg):
    """原样一行进终端 + 网页（不加时间戳）。

    启动横幅、多行报错指引这类「方块字」用它：自己在终端里排版，
    前面加个 [00:00:00] 反而把框弄歪。运行日志请用 log()。
    """
    _raw_add(None, msg, "raw")
    print(msg, flush=True)


def log(msg):
    ts = time.strftime("%H:%M:%S")
    _raw_add(ts, msg, "log")
    print("[%s] %s" % (ts, msg), flush=True)


# ---- 进行中请求：请求「接单就亮」的临时实时记录，只存内存、重启清空。
# 由 do_POST 的 try/finally 开关；只碰 LIVE_LOCK，绝不与 LOG_LOCK 嵌套。
def live_begin(stream=False):
    """拿到执行槽后立刻登记一行进行中，返回 rid 供 finally 撤掉。"""
    rid = members.new_id()
    rec = {"id": rid, "start": time.time(), "stream": bool(stream),
           "phase": "waiting", "group": "", "sess": "", "ask": "",
           "member": "", "tries": 0, "cjk": 0, "other": 0, "est_tok": 0,
           "attempts": None}
    with LIVE_LOCK:
        LIVE[rid] = rec
        if len(LIVE) > LIVE_KEEP:        # 超上限丢最旧的（dict 保序，前面就是最旧），别把内存撑爆
            for old_id in list(LIVE.keys())[:len(LIVE) - LIVE_KEEP]:
                LIVE.pop(old_id, None)
    return rid


def live_enrich(rid, **kw):
    """补组/会话/提问/attempts 等展示字段（只认白名单键）。"""
    with LIVE_LOCK:
        rec = LIVE.get(rid)
        if rec is not None:
            for k in ("group", "sess", "stream", "ask", "attempts"):
                if k in kw:
                    rec[k] = kw[k]


def live_member(rid, member, tries=0):
    """回退换成员时更新当前成员与尝试次数（一个请求始终一行）。"""
    with LIVE_LOCK:
        rec = LIVE.get(rid)
        if rec is not None:
            rec["member"] = member or ""
            rec["tries"] = int(tries or 0)


def live_phase(rid, phase):
    with LIVE_LOCK:
        rec = LIVE.get(rid)
        if rec is not None:
            rec["phase"] = phase


def live_text(rid, chunk):
    """流式每来一段正文/思考就累加。计数规则同 speed.est_tokens
    （ord>0x2E7F 记汉字、其余非空记拉丁）。只累加不重置，est_tok 为当前累计。"""
    if not chunk:
        return
    cjk = other = 0
    for ch in chunk:
        if ord(ch) > 0x2E7F:
            cjk += 1
        elif ch.strip():
            other += 1
    with LIVE_LOCK:
        rec = LIVE.get(rid)
        if rec is None:
            return
        rec["cjk"] += cjk
        rec["other"] += other
        rec["est_tok"] = int(math.ceil(rec["cjk"] + rec["other"] / 4.0))


def live_end(rid):
    """请求终态（成功/截断/被拒/全失败/超时/客户端断开）统一出口，撤进行中行。"""
    if not rid:
        return
    with LIVE_LOCK:
        LIVE.pop(rid, None)


# ---- 手动切断（Item 518）：设置页「进行中的调用」每行一个「切断」按钮 ----
# 每条进行中的调用登记一个切断事件；try_stream/try_plain 拿到上游连接后把
# 关闭动作挂进来，端点 /_live_cut 置事件 + 调关闭，读循环随即退出。
LIVE_CUTS = {}   # rid -> {"event": threading.Event, "abort": callable|None}


def live_cut_reg(rid):
    if not rid:
        return None
    rec = {"event": threading.Event(), "abort": None}
    with LIVE_LOCK:
        LIVE_CUTS[rid] = rec
    return rec


def live_cut_attach(rid, abort):
    with LIVE_LOCK:
        rec = LIVE_CUTS.get(rid)
        if rec is not None:
            rec["abort"] = abort


def live_cut_request(rid):
    """置切断事件并取回 abort 回调。返回 (是否存在, abort|None)。"""
    with LIVE_LOCK:
        rec = LIVE_CUTS.get(rid)
        if rec is None:
            return False, None
        rec["event"].set()
        return True, rec.get("abort")


def live_cut_unreg(rid):
    with LIVE_LOCK:
        LIVE_CUTS.pop(rid, None)


def live_rows():
    """进行中记录的浅拷贝列表，最新开始的在最前。

    用插入顺序倒序而不是按 start 排序：同一毫秒内并发进来的几条 start 完全相同，
    按 start 排结果不稳定，「最新在上」每秒会抖；dict 保序，倒过来就是稳定的时间序。"""
    with LIVE_LOCK:
        rows = [dict(r) for r in LIVE.values()]
    rows.reverse()
    return rows


def remember(row, count=True):
    """
    记一条调用。count=False 用于页面上的「测一下」——那是体检，不是真实流量，
    算进成功率会让概览显示"成功 1 / 100%"，人还以为自己跑通了什么。

    每条都落盘（calls.jsonl）：概览的「最近调用」能往前翻、自动测速也直接
    从这些记录里算，不用再单独维护一份滑窗。
    """
    snap = None
    row.setdefault("ts", int(time.time()))   # 跨天以后只靠 "HH:MM:SS" 认不出是哪一天
    row.setdefault("id", members.new_id())   # 身份证号：快照与全局记录靠它对上去重
    # 落盘口径：member 写显示名（供应商名字/模型）。pid 只活在内部，
    # calls.jsonl 的历史才有连续性（改名也不影响按名字翻旧账）。
    if row.get("member"):
        row["member"] = display_member(row["member"])
    with LOG_LOCK:
        LOG.insert(0, row)
        del LOG[CALLS_KEEP:]
        _CALLS_WRITTEN[0] += 1
        if _CALLS_WRITTEN[0] >= CALLS_ROTATE:
            snap = list(LOG)        # 攒够了：整表重写一次，顺带把本条写进去
    if snap is not None:
        _calls_rewrite(snap)
    else:
        _calls_append(row)
    members.record_snapshot(row)   # 合格的成功行顺手进该成员快照（不合格内部跳过）
    if not count:
        return
    # 成功/失败按「请求」计一次：一行一次请求，成功就是成功。
    # 以前是拿 result 字符串比 "成功"，结果 "成功（已裁剪重试）" 被算成失败，
    # 顶部成功率平白无故被打折。行里带了 ok 字段就听它的，老记录才回落字符串。
    ok = row.get("ok")
    if ok is None:
        ok = str(row.get("result") or "").startswith("成功")
    if ok:
        STATS["ok"] += 1
    else:
        STATS["fail"] += 1


_CALLS_WRITTEN = [0]      # 自上次压缩重写以来追加了多少行（模块级 list 免得 global）


def _calls_append(row):
    """追加一行到 calls.jsonl。写失败绝不影响正常请求。
    文件不会无限长：行数涨到 CALLS_ROTATE 就整表重写（见 remember）。"""
    e = dict(row)
    e.setdefault("ts", int(time.time()))
    try:
        line = json.dumps(e, ensure_ascii=False)
        with CALLS_LOCK:
            with open(CALLS_PATH, "a", encoding="utf-8") as f:
                f.write(line + "\n")
    except Exception:
        pass       # 磁盘满 / 只读：记录丢了就丢了，请求照样要过去


def _calls_rewrite(rows):
    """把文件压成 rows（调用方给的快照，新的在前）。只在 CALLS_LOCK 里做文件活，
    LOG_LOCK 已经在外面释放过了——两把锁不套着拿，就不会有死锁。"""
    tmp = None
    try:
        with CALLS_LOCK:
            fd, tmp = tempfile.mkstemp(prefix=".calls-", suffix=".tmp",
                                       dir=os.path.dirname(CALLS_PATH) or ".")
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                for r in reversed(rows):       # LOG 是新的在前，文件里按时间正序
                    e = dict(r)
                    e.setdefault("ts", int(time.time()))
                    f.write(json.dumps(e, ensure_ascii=False) + "\n")
            os.replace(tmp, CALLS_PATH)
            _CALLS_WRITTEN[0] = len(rows)
            tmp = None
    except Exception:
        pass
    finally:
        if tmp and os.path.exists(tmp):
            try:
                os.remove(tmp)
            except Exception:
                pass


def load_calls():
    """启动时把上次的调用记录读回来（最多 CALLS_KEEP 条，新的在前）。
    文件坏了就当成空的：记录是附属品，不能拦住服务启动。"""
    rows = []
    try:
        with open(CALLS_PATH, "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    e = json.loads(line)
                except Exception:
                    continue          # 断电写了半行：跳过这一行，别丢整份
                if isinstance(e, dict):
                    rows.append(e)
    except FileNotFoundError:
        rows = []
    except Exception as e:
        log("calls.jsonl 读不出来（%s），调用记录从空的开始" % e)
        rows = []
    rows = rows[-CALLS_KEEP:]
    rows.reverse()
    with LOG_LOCK:
        del LOG[:]
        LOG.extend(rows)
    _CALLS_WRITTEN[0] = len(rows)



def chain_names():
    return list((CONFIG.get("chains") or {}).keys())


def disabled_of(cfg, group):
    """
    某个组里被停用的成员集合。

    停用是"组内"概念：同一个 供应商/模型 在 A 组停用，不影响它在 B 组继续用。
    配置里存成 {"组名": ["供应商/模型", ...]}。老版本存的是全局数组，加载时
    normalize 会翻译成按组的形式，这里再兜一层兼容。
    """
    d = (cfg or {}).get("disabled")
    if isinstance(d, dict):
        return {x for x in (d.get(group) or []) if isinstance(x, str)}
    if isinstance(d, list):
        return {x for x in d if isinstance(x, str)}
    return set()


# ---------------- 子组（组里能放的另一个组） ----------------
# 成员位除了「供应商/模型」还能放「@组名」，指向另一个路由组：调用到这一格时
# 展开成它当前的成员链、按它自己的顺序试。子组只是引用不是副本：子组改了，
# 引用它的父组下一轮就生效。冷却/速度/健康全记在展开后的真实成员上，
# 子组本身不参与冷却、不测速、没有自己的失败记录。
SUB_REF_MARK = "@"


def is_sub_ref(m):
    """这个成员位是不是子组引用（@组名）。成员位永远是「供应商/模型」形态，
    且组名禁止以 @ 开头（加载/保存校验拦着），所以 @ 前缀只能是子组引用。"""
    return isinstance(m, str) and m.startswith(SUB_REF_MARK)


def sub_ref_name(m):
    """子组引用指向的组名。"@god" -> "god"。"""
    return m[len(SUB_REF_MARK):] if isinstance(m, str) else ""


def group_refs(cfg, group):
    """一个组用子组引用指向的组名列表（按成员位顺序，可重复）。"""
    ms = ((cfg or {}).get("chains") or {}).get(group) or []
    return [sub_ref_name(m) for m in ms if is_sub_ref(m)]


def cycle_text(cyc):
    """环的展示文本：["a","b","a"] -> "a → b → a"。"""
    return " → ".join(cyc)


def find_group_cycles(cfg):
    """子组引用图找环：返回环列表，每个环首尾是同一个组名（A→B→A、自环 A→A 都算）。
    没环返回空列表。指向不存在组的引用不成环（那是悬空引用，另行处理）。"""
    chains = (cfg or {}).get("chains") or {}
    GRAY, BLACK = 1, 2
    color = {}
    cycles = []

    def walk(g, path):
        color[g] = GRAY
        for t in group_refs(cfg, g):
            if t not in chains:
                continue
            c = color.get(t)
            if c == GRAY:
                cycles.append(path[path.index(t):] + [t])
            elif c is None:
                walk(t, path + [t])
        color[g] = BLACK

    for g in list(chains):
        if color.get(g) is None:
            walk(g, [g])
    return cycles


def expand_members(members, cfg=None, notes=None):
    """把成员链里的 @子组 引用展开成目标组当前的成员链（引用语义：每次请求按
    当时的最新配置展开，不是保存时的快照）。

    - 子组占父组一格：展开成目标组当前的成员，按它自己的顺序，并滤掉目标组里
      已停用的成员（与直接请求那个组看到的一致）。
    - 嵌套引用递归展开。真遇到环（加载/保存已拦，这里只兜底）记清晰原因并跳过
      这一格，不把请求打炸。
    - 引用的组不存在 / 为空 / 成员全被停用：记原因、跳过这一格。
    notes 用来收集原因，调用方可以写进请求记录。

    冷却/测速/健康都记在展开出来的真实成员上，子组本身不进任何一处。"""
    cfg = cfg if cfg is not None else CONFIG
    chains = cfg.get("chains") or {}
    out = []

    def note(msg):
        log(msg)
        if notes is not None:
            notes.append(msg)

    def walk(ms, path):
        for m in ms:
            if not is_sub_ref(m):
                out.append(m)
                continue
            name = sub_ref_name(m)
            if name in path:
                note("子组引用成环（%s），这一格跳过" % cycle_text(path + [name]))
                continue
            target = chains.get(name)
            if not isinstance(target, list) or not target:
                note("子组「%s」不存在或里面一个成员都没有，这一格跳过" % name)
                continue
            off = disabled_of(cfg, name)
            sub = [x for x in target if x not in off]
            if not sub:
                note("子组「%s」的成员都被停用了，这一格跳过" % name)
                continue
            walk(sub, path + [name])

    walk(list(members or []), [])
    return out


def group_exposed(cfg, group):
    """这个组是否暴露给下游（要不要出现在 /v1/models 里）。按组配置存在
    system_inject_by_chain（组嘱咐也存那儿），默认 true=暴露。
    关掉不影响按正确模型名调用，只是不列出来。"""
    sib = (cfg or {}).get("system_inject_by_chain")
    gi = sib.get(group) if isinstance(sib, dict) else None
    if not isinstance(gi, dict):
        return True
    return bool(gi.get("expose", True))


def group_balance(cfg, group):
    """这个组是否打开均衡负载。按组配置存在 system_inject_by_chain（组嘱咐/暴露
    也存那儿），默认 false=不均衡，完全保持原配置顺序（ADR 0002：先榨上方
    免费额度）。打开后只在「没满、能接活」的成员里挑负载率最低的先试；
    并发上限仍由 acquire 硬挡，均衡只决定先试谁。"""
    sib = (cfg or {}).get("system_inject_by_chain")
    gi = sib.get(group) if isinstance(sib, dict) else None
    if not isinstance(gi, dict):
        return False
    return bool(gi.get("balance", False))


class AmbiguousGroup(Exception):
    """一个名字同时对得上好几个组：不能瞎猜，要让调用方看到候选。"""
    def __init__(self, name, names):
        self.name = name
        self.names = names
        Exception.__init__(self, name)


def _fold(n):
    """大小写 / 空格 / 下划线都不计较时的比较键。"""
    return (n or "").lower().replace(" ", "-").replace("_", "-")


def _match_name(name):
    """
    组名 / 别名 → 组名；找不到返回 None。
    先只按大小写不敏感比一遍（"CHAT" → chat），再退一步做空格/下划线折叠。
    折叠阶段如果命中多个组（同时存在 "a b" 和 "a-b"），直接报歧义：
    以前是静默取第一个，改个配置顺序就会悄悄打到另一个组。
    """
    name = (name or "").strip()
    if not name:
        return None
    chains = CONFIG.get("chains") or {}
    aliases = CONFIG.get("aliases") or {}
    if name in chains:
        return name
    if name in aliases:
        return aliases[name]
    low = name.lower()
    low_hits = [c for c in chain_names() if c.lower() == low]
    if len(low_hits) > 1:
        raise AmbiguousGroup(name, sorted(low_hits))
    if low_hits:
        return low_hits[0]
    alow_hits = sorted({k for k in aliases if k.lower() == low})
    if len(alow_hits) > 1:
        raise AmbiguousGroup(name, alow_hits)
    if alow_hits:
        return aliases[alow_hits[0]]
    folded = _fold(name)
    hits = [c for c in chain_names() if _fold(c) == folded]
    if len(hits) > 1:
        raise AmbiguousGroup(name, sorted(hits))
    if hits:
        return hits[0]
    ahit = sorted({v for k, v in aliases.items() if _fold(k) == folded})
    if len(ahit) > 1:
        raise AmbiguousGroup(name, ahit)
    if ahit:
        return ahit[0]
    return None


def resolve_group(wanted):
    """
    把客户端传来的 model 变成一个组名。

    组名就是模型名——用户起什么名字，客户端里就填什么，不加前缀。
    老的 combo:组名 写法照样认（已经配好的客户端不用改），只是页面和
    /v1/models 都不再提它了。先按原名精确匹配，再考虑剥前缀，这样
    万一真有人把组名起成 "combo:xxx"，也不会被自己的前缀吃掉。
    """
    name = (wanted or "").strip()
    if not name:
        return (CONFIG.get("default_chain") or "").strip(), True
    hit = _match_name(name)
    if hit:
        return hit, False
    if name.lower().startswith("combo:"):
        hit = _match_name(name[6:])
        if hit:
            return hit, False
    return name, False


PID_RE = re.compile(r"^p_[0-9a-f]{8}$")


def pid_map(cfg=None):
    """供应商名字 → pid。"""
    cfg = cfg if cfg is not None else CONFIG
    return {n: c.get("pid") for n, c in ((cfg or {}).get("providers") or {}).items()
            if isinstance(c, dict) and c.get("pid")}


def name_map(cfg=None):
    """pid → 供应商名字（显示用）。"""
    cfg = cfg if cfg is not None else CONFIG
    return {c.get("pid"): n for n, c in ((cfg or {}).get("providers") or {}).items()
            if isinstance(c, dict) and c.get("pid")}


def display_member(member, cfg=None):
    """内部成员串（pid/模型）→ 给人看的（供应商名/模型）。认不出原样返回。"""
    if not isinstance(member, str) or "/" not in member:
        return member
    pre, model = member.split("/", 1)
    nm = name_map(cfg).get(pre)
    return (nm + "/" + model) if nm else member


def resolve_direct_member(name, cfg=None):
    """客户端直写的「供应商/模型」（绕过组）→ pid/模型；认不出返回 None。

    客户端永远写供应商名字（人看的）；配置里的成员串前缀是 pid。这里按
    名字对号入座翻成 pid 串，找不到这个名字（或 model 空着）就返回 None，
    交给上层去报"没有这个组"。已经写 pid 的原样通过。
    """
    cfg = cfg if cfg is not None else CONFIG
    if not isinstance(name, str) or "/" not in name:
        return None
    pre, model = name.split("/", 1)
    if not model.strip():
        return None
    if PID_RE.match(pre):
        # 已经是 pid：确认它真在配置里，在就原样返回
        return name if pid_valid_in(cfg, pre) else None
    nm_pid = pid_map(cfg)
    pid = nm_pid.get(pre)
    if not pid:
        return None
    return pid + "/" + model


def suggest_group(name):
    """组名打错时，猜他想要哪个。"""
    names = chain_names()
    if not names:
        return ""
    import difflib
    hit = difflib.get_close_matches(name, names, n=1, cutoff=0.5)
    have = "、".join(names)
    if hit:
        return "你是不是想要「%s」？现有的组：%s" % (hit[0], have)
    return "现有的组：%s" % have


# 客户端/代理会往 user 消息里塞包装块：ACPV 的进度标记、system-reminder、
# 压缩工具的摘要头。它们不是人说的话，拿来当「问的什么」等于表格里全是
# `<acp tokens="41"…` 这种鬼东西。这里按「成对的开放/闭合标签」整块剥掉——
# 只剥认识的那几个，别搞通配，免得把用户本来就在讨论的 <div> 也吃了。
_ASK_STRIP_TAGS = ("acp", "bili", "system-reminder", "local-command-stdout",
                   "command-name", "command-message", "command-args")
_ASK_STRIP_RE = re.compile(
    r"<\s*(%s)\b[^>]*>.*?<\s*/\s*\1\s*>" % "|".join(_ASK_STRIP_TAGS),
    re.I | re.S)
# 自闭合的标记（<name …/>）以及裸露的单个开标签（没有闭合对，常见于被截断的
# 注入块——落盘只存前 26 字，`<acp tokens="41" type="tex` 就是被腰斩的这种）
# 也一并清掉，否则「先剥再判空」永远判不空。
_ASK_LONE_RE = re.compile(r"<\s*(?:%s)\b[^>]*(?:>|$)" % "|".join(_ASK_STRIP_TAGS),
                          re.I)
# 任何挂到字尾、没闭合的开标签（残留的半个）也算包装
_ASK_TAIL_TAG_RE = re.compile(r"<\s*[a-zA-Z][\w:-]*\b[^>]*$")
# 压缩工具写进来的摘要头：`[Compressed conversation section] — 主题` 这种。
# 落盘只留前 26 字，括号常常被切掉，所以「] 可有可无」。
_ASK_COMPRESSED_RE = re.compile(r"\[Compressed conversation[^\]]*\]?", re.I)
ASK_LOOKBACK = 10        # 最多往前翻这么多条 user 消息，够盖住常见的注入层数
# 翻遍了全是包装、没有一句人话时落盘的标记。单独占一个值而不是空串，是为了
# 和「压根没有 user 消息」（落盘空串、页面显示「—」）区分开。
ASK_INJECTED = "（系统注入）"


def ask_kind(text):
    """这句话是哪一类：'' 人话 / 'injected' 全是注入 / 'compressed' 压缩摘要。

    只判「整句都被包装占满」的情况——混着人话的交给 strip 处理，别一刀切。
    """
    t = (text or "").strip()
    if not t:
        return ""
    if _ASK_COMPRESSED_RE.match(t):
        return "compressed"
    if t.startswith("<"):
        # 有剩人话吗？剥一遍看看
        return "" if _strip_ask_tags(t) else "injected"
    return ""


def _strip_ask_tags(t):
    """剥掉注入块，剩下的就是人话（可能为空）。"""
    s = t.strip()
    if _ASK_COMPRESSED_RE.match(s):
        # 整条都是压缩工具写的摘要（`[Compressed conversation section] — 主题`），
        # 里面没有一个字是用户当次说的话，整条丢掉。
        return ""
    s = _ASK_STRIP_RE.sub(" ", s)
    s = _ASK_LONE_RE.sub(" ", s)
    s = _ASK_TAIL_TAG_RE.sub(" ", s)
    s = _ASK_COMPRESSED_RE.sub(" ", s)
    return " ".join(s.split())


def strip_injected_blocks(text):
    """剥掉消息正文里的注入包装块，只留人话（全剥空则返回空串）。

    公开给请求侧入口清洗（thinking.strip_injected_blocks_from_history）复用：
    客户端/代理塞进消息的 <acp>/<bili>/<system-reminder> 等不是用户说的话，
    必须在发给上游之前拦掉，而不是等模型看到后再剥离。
    没有命中任何包装块时原样返回，别顺手把正常正文的换行/空白折叠掉。
    """
    t = text or ""
    if not t:
        return t
    if not (_ASK_STRIP_RE.search(t) or _ASK_LONE_RE.search(t)
            or _ASK_TAIL_TAG_RE.search(t) or _ASK_COMPRESSED_RE.search(t)):
        return t
    return _strip_ask_tags(t)


def first_ask(body):
    """从 messages 里捞最近一句用户说的话，截短，用来在日志里认出是哪次对话。

    不再简单地取「最后一条 user」——那条常常是客户端/代理塞的包装块（`<acp …>`、
    `<system-reminder>`、压缩摘要），显示出来毫无可读性。现在：从后往前最多看
    ASK_LOOKBACK 条 user，每条先剥注入块，剥完还有字才算数。全剥空就返回空串，
    由显示层标成「（系统注入）」。
    """
    msgs = body.get("messages") or []
    seen = 0
    saw_user = False
    for m in reversed(msgs):
        if not isinstance(m, dict) or m.get("role") != "user":
            continue
        saw_user = True
        seen += 1
        if seen > ASK_LOOKBACK:
            break
        c = m.get("content")
        if isinstance(c, list):
            c = "".join(b.get("text", "") for b in c if isinstance(b, dict))
        if not isinstance(c, str):
            continue
        s = _strip_ask_tags(c)
        if s:
            return s.replace("\n", " ")[:26]
    return ASK_INJECTED if saw_user else ""


def client_wants_stream(body):
    return bool(body.get("stream"))


# ------------------------------------------------------------ 错误文案识别

# 顺序有意义：风控最先（它和别的词撞车时永远优先），再鉴权，再额度，
# 再模型缺失，再请求问题，最后才是临时故障。
# ------------------------------------------------------------ 思考死循环（病态重复）
# 有的上游自带「思考循环守卫」：模型在思考里原地打转（同一段话反复写）时，
# 它会直接掐断这一轮，并回一大段带「去重率 / 连续循环体量」判据的中文说明。
# 这不是请求写错了、也不是成员彻底坏了——重试一次或换个成员大概率就好。所以：
#   · 归类 transient（软故障：降权 + 换人，不进长冷却、不记死局）；
#   · 给客户端的文案收成一句人话——那段两万字的内部判据不该甩到 agent 终端上。
# 判别放在最前面：那段说明末尾常带「额度 128000 token 中…」，不先认出来会被
# 额度词表误判成 quota（硬故障 → 冷却 + 报「余额不足」），方向正好反了。
REASONING_LOOP_MARKS = ("病态重复", "思考陷入", "去重率", "连续循环体量",
                        "reasoning_loop", "reasoning loop")
REASONING_LOOP_TEXT = "上游模型思考陷入死循环，本轮没有完成（不是你的请求有问题）"


def is_reasoning_loop_text(text):
    """这段报错是不是上游的「思考死循环」中断说明。"""
    low = (text or "").lower()
    return any(w in low for w in REASONING_LOOP_MARKS)


CLIENT_ERROR_MESSAGES = {
    "transient": "上游暂时不可用，请稍后重试",
    "quota": "上游额度已用尽",
    "risk": "上游账号被限制",
    "missing": "上游没有这个模型",
    "request": "请求被上游拒绝",
    "context": "请求超过上下文长度",
    "auth": "上游密钥无效",
}

def client_error_message(kind):
    """把错误类别翻成一句人话；没登记的类别走兜底，绝不透上游原文。"""
    return CLIENT_ERROR_MESSAGES.get(kind or "", "上游返回错误")

def clean_reason(text):
    """给客户端看的原因：思考死循环的整段内部判据换成一句人话，其余一律
    按错误类别归一化成固定文案，不留上游原文。"""
    if is_reasoning_loop_text(text):
        return REASONING_LOOP_TEXT
    return client_error_message(classify_text(text))


def clean_tried(items):
    """失败明细（"成员（原因）"）里，把原因归一化成类别人话，保留成员名。"""
    out = []
    for s in items or ():
        if is_reasoning_loop_text(s):
            # 死循环走固定的特判人话，不进类别查表（它不是普通上游故障）
            head = s.split("（", 1)[0]
            out.append(head + "（思考死循环，本轮没有完成）")
            continue
        head, sep, tail = s.partition("（")
        if not sep:
            out.append(head)
            continue
        tail = tail[:-1] if tail.endswith("）") else tail
        out.append(head + "（" + client_error_message(classify_text(tail)) + "）")
    return out

ERROR_WORDS = [
    # 风控：平台/账号不让你过了。跟 quota 的区别是「等多久都白搭，要么换家、
    # 要么去申诉」；跟 request 的区别是「不是你参数写错了」。
    ("risk", ("封禁", "封号", "被封", "封停", "冻结", "拉黑", "黑名单",
              "风控", "风险控制", "账号存在风险", "账号异常", "账号存在异常",
              "停用", "禁用", "被限制", "限制使用", "限制访问", "受限",
              "违规", "涉嫌违规", "违规内容", "违规词", "敏感词", "敏感内容",
              "内容审查", "安全审核", "审核不通过", "未通过审核", "内容安全",
              "拦截", "被拦截", "拒绝访问",
              # 从 request 搬来的：平台审核不给你过，换家还有救，按风控冷却
              "审核", "content policy", "content filter", "safety system",
              "banned", "suspended", "account disabled", "deactivated",
              "risk control", "blacklisted", "blacklist", "blocked",
              "policy violation", "prohibited", "moderation", "unsafe content",
              "harmful content", "account flagged", "account restricted")),
    ("auth", ("invalid api key", "unauthorized", "authentication failed", "no permission",
              "token expired", "token invalid", "invalid token", "expired",
              "密钥", "未授权", "无权访问", "过期")),
    ("quota", ("insufficient", "no quota", "quota exceeded", "credit balance",
               "out of credit", "free usage limit", "exceeded your current",
               "余额", "额度", "积分", "欠费", "已用完")),
    ("missing", ("model not found", "does not exist", "no available", "not supported",
                 "unsupported model", "模型不存在", "无可用", "不支持该模型")),
    ("request", ("context length", "maximum context", "too long", "上下文长度")),
    ("transient", ("rate limit", "too many requests", "overloaded", "temporarily",
                   "bad gateway", "service unavailable", "timeout",
                   "超时", "限流", "繁忙", "不可用", "频繁", "饱和", "过载", "访问量过大")),
]


# 解释型：出现这些，说明它在讲概念、讲道理，不是在报错。
# 「错误的原因有三个」「HTTP 429 表示请求过多」都属此类。用户越是在排查
# 问题，越容易撞上这种回答——误伤它等于把健康模型冷却掉，还吃掉内容。
EXPLAIN_WORDS = ("是", "就是", "表示", "指的是", "意思", "意味着", "原因", "因为",
                 "用于", "用来", "例如", "比如", "可以", "通常", "一般", "所谓",
                 "定义", "说明", "表明", "判断", "导致", "引起", "所以", "因此",
                 "的时候", "时，", "时,", "时会",
                 "means", "refers to", "is a", "is an", "for example", "such as")

# 强宣告：祈使口吻，报错话术的典型特征。注意不能用单字「请」——「请求过多」
# 「申请额度」里都有「请」，会把正常句子全判成报错。
STRONG_WORDS = ("请稍", "请重", "请联", "请检", "请确", "请更", "请充", "请升",
                "请先", "请登", "请您", "请使用", "请提供", "请确保", "请刷新",
                "请等待", "稍后", "稍候", "重新登录", "重新获取", "重新申请",
                "please", "try again", "contact")

# 弱宣告：正常叙述里也可能出现（「过期的牛奶」「余额不足怎么翻译」），
# 单独不足以定罪，得配上额度/密钥这类上下文。
WEAK_WORDS = ("无效", "过期", "失效", "已用完", "已超出", "已达", "不足",
              "不可用", "无法", "failed", "exceeded", "invalid", "expired",
              "denied", "forbidden", "重试", "再试", "充值", "续费", "升级", "开通")

# 明确的故障名词：短句里出现基本就是报错
HARD_WORDS = ("失败", "错误", "异常", "不可用", "报错", "被拒绝", "繁忙", "限流",
              "过载", "饱和", "too many requests", "failed", "error", "exception",
              "bad gateway", "service unavailable", "not found", "overloaded")

# 只有出现在「账户/密钥/余额」旁边，才敢把额度类文案当报错
ACCOUNT_RE = re.compile(r"(\bkey\b|\btoken\b|\bapi\b|密钥|账户|账号|余额|额度|"
                        r"积分|配额|\bcredit\b|\bquota\b|\baccount\b|\bbilling\b)")

UPSTREAM_WORDS = ("上游", "接口", "服务", "网关", "upstream", "gateway", "server", "api")

SENT_END = "。！？.!?~）)」】"
# 中文正常句子常以这些语气词收尾，裸错误话术很少这么写
SOFT_END = "了的吗呢吧啊"


# ------------------------------------------------------------ 结构化错误信号
# 上游在错误体里给的 type / code 是枚举值，比 message 文本可靠得多。这是唯一
# 「不用猜」的接口：
#   OpenAI   {"error": {"message": "...", "type": "insufficient_quota"}}
#   Anthropic {"type": "error", "error": {"type": "overloaded_error"}}
# 客户端把错误染成红字，认的也是这套枚举，不是正文里写了什么。
ERROR_TYPE_MAP = {
    # 风控（平台/账号不给你过：换家或申诉。一次就冻，不占 fail_threshold）
    "account_deactivated": "risk", "account_suspended": "risk",
    "account_banned": "risk", "content_policy_violation": "risk",
    "risk_control": "risk", "policy_violation": "risk",
    # 额度（真没钱：改 key / 充值才能解决，客户端停下来才是对的）
    "insufficient_quota": "quota", "quota_exceeded": "quota", "billing_hard_limit_reached": "quota",
    "free_usage_limit": "quota", "payment_required": "quota",
    # 限流（此刻太挤：等一会儿就好）。归 transient 而不是 quota——归错了，
    # 最后那句汇总就会拿"余额不足"去劝客户端放弃重试，本来是等两秒的事。
    "rate_limit_exceeded": "transient", "rate_limit_error": "transient", "rate_limit": "transient",
    # 鉴权
    "authentication_error": "auth", "invalid_api_key": "auth", "permission_error": "auth",
    "insufficient_permissions": "auth",
    "invalid_authentication": "auth", "unauthorized": "auth", "forbidden": "auth",
    # 模型不存在
    "model_not_found": "missing", "not_found_error": "missing", "does_not_exist": "missing",
    # 请求本身的问题
    "invalid_request_error": "request", "invalid_request": "request",
    "context_length_exceeded": "request", "request_too_large": "request",
    "validation_error": "request",
    # 临时故障
    "server_error": "transient", "api_error": "transient", "internal_server_error": "transient",
    "overloaded_error": "transient", "service_unavailable": "transient",
    "upstream_error": "transient", "timeout": "transient",
    # 思考死循环（本机 OFM 等渠道包自带的守卫）：软故障，换人重试即可
    "reasoning_loop": "transient", "reasoningloop": "transient",
}


def kind_from_error_obj(err):
    """
    从结构化错误体里读类型。读不到就返回空串，交给文本兜底。
    先看 type，再看 code —— 有些中转只填 code。
    """
    if not isinstance(err, dict):
        return ""
    for key in ("type", "code", "status", "error_type"):
        v = err.get(key)
        if isinstance(v, int):
            v = str(v)
        if not isinstance(v, str):
            continue
        k = v.strip().lower().replace("-", "_").replace(" ", "_")
        if k in ERROR_TYPE_MAP:
            return ERROR_TYPE_MAP[k]
        # 有的中转写成 "insufficient_quota_error" 这种带后缀的
        for pat, kind in ERROR_TYPE_MAP.items():
            if k.startswith(pat):
                return kind
    return ""


# ---- 429 的两条命，光看状态码分不出来，得读文案 ----
# 「太挤」：per minute / rpm / too many requests / 免费池被挤满 / 请求过于频繁
# 「真没钱」：credit balance / 余额 / 欠费 / insufficient_quota / 该充值了
# 两边的词都可能同时出现（"quota exceeded for rpm"），所以调用方按
# 「枚举 > 太挤字样 > 真没钱字样 > 默认太挤」的顺序判，别让"额度"两个字抢先。
# 「默认太挤」是 2026-11-28 改的：免费池大量回裸 429（文案里没有任何线索），
# 老代码默认按 quota 判死局，wait_plan 连等都不等；分不清就当成"过几秒再来"，
# 让它进等位，真没钱由 hard_quota_text 兜住。
THROTTLE_MARKS = (
    "per minute", "per-min", "perminute", "per second", "per-second",
    "rpm", "tpm", "rps", "qps",
    "rate limit", "ratelimit", "rate_limit", "requests per",
    "too many request", "temporarily rate", "rate-limited", "rate limited",
    "throttl", "concurrent request", "request limit",
    "频率", "限流", "请求过多", "请求过于频繁", "访问过于频繁", "太快了",
    "并发限制", "队列已满", "过载", "繁忙", "拥挤",
)

HARD_QUOTA_MARKS = (
    "insufficient_quota", "insufficient quota", "insufficient balance",
    "insufficient_balance", "credit balance", "credit limit", "out of credit",
    "no credit", "billing", "payment required", "quota exceeded",
    "exceeded your current", "free usage limit", "not enough balance",
    "余额", "欠费", "积分", "充值", "配额不足", "额度",
)


def throttle_text(text):
    """这段报错像不像「此刻太挤」而不是「真没额度」。"""
    low = (text or "").lower()
    return any(w in low for w in THROTTLE_MARKS)


def hard_quota_text(text):
    """这段报错是不是在说「真没钱」。"""
    low = (text or "").lower()
    return any(w in low for w in HARD_QUOTA_MARKS)


# 风控文案常把关键词拆开写：「账号存在异常」「检测到当前账号…受限」
# 「内容涉嫌违规」。纯子串匹配在中间夹字时会漏，所以补几条宽松正则。
# 只认这几种固定句式，其余仍靠上面的裸词——正则写太宽会把正常回答吞掉。
RISK_RE = (
    re.compile(r"账号.{0,8}(异常|受限|限制|风险|封禁|封停|停用|禁用|锁定)"),
    re.compile(r"账户.{0,8}(异常|受限|限制|风险|封禁|封停|停用|禁用|锁定)"),
    re.compile(r"检测到.{0,12}(异常|违规|风险|恶意)"),
    re.compile(r"内容.{0,6}(违规|敏感|不安全)"),
    re.compile(r"功能.{0,6}(受限|被限制|已停用|已关闭)"),
    re.compile(r"account.{0,20}(restricted|suspended|banned|disabled)"),
    re.compile(r"(request|api|key|account).{0,20}(blocked|flagged|rejected)"),
)

# 用户自定义风控词：config.json 的 risk_marks_extra 是一个字符串数组，
# 以后遇到新写法直接往里加，不用改代码。读的时候现拼，配置热加载后立即生效。
RISK_EXTRA_KEY = "risk_marks_extra"


def risk_marks_extra(cfg):
    """配置里追加的风控词。写错（不是数组/混进非字符串）就当没写。"""
    v = ((cfg if cfg is not None else CONFIG) or {}).get(RISK_EXTRA_KEY)
    if not isinstance(v, (list, tuple)):
        return ()
    return tuple(x.strip().lower() for x in v if isinstance(x, str) and x.strip())


def is_risk_text(text, cfg=None):
    """这段「上游已经明确报错」的文案，是不是风控/封禁。

    规矩：只在报错口子（HTTP 非 2xx、流内 error、200 包 error 体）里调它，
    模型的正常正文（包括礼貌拒答）永不经过这里，从根上避免误伤。
    """
    low = (text or "").lower()
    if not low:
        return False
    if any(w in low for w in risk_marks_extra(cfg)):
        return True
    for k, words in ERROR_WORDS:
        if k == "risk" and any(w in low for w in words):
            return True
    return any(r.search(low) for r in RISK_RE)


def classify_text(text, cfg=None):
    # 思考死循环先认：它的判据说明里会夹带「额度」字样，别让它被误判成额度用尽
    if is_reasoning_loop_text(text):
        return "transient"
    low = (text or "").lower()
    for kind, words in ERROR_WORDS:
        if any(w in low for w in words):
            return kind
    # 裸词没命中，再给风控的夹字正则一次机会（其余类别没有正则兜底）
    if any(r.search(low) for r in RISK_RE):
        return "risk"
    if any(w in low for w in risk_marks_extra(cfg)):
        return "risk"
    return "other"


def looks_like_error(text):
    """
    判断一段「正文」其实是伪装成回答的报错。

    两条铁律：
      1. 宁可漏判，不可误伤。漏判的后果是用户看到一句错话；误伤的后果是
         健康模型被冷却、内容被吞掉，用户完全不知道发生了什么。
      2. 报错有语气。真报错在命令你（请稍后重试、请联系管理员），或者在
         陈述失效状态（额度已用完）。正常回答在解释（429 表示……）。
         所以先看有没有「解释腔」，再看有没有「命令腔」。
    """
    t = (text or "").strip()
    if not t or len(t) > 400:
        # 长文本不动：正经回答动辄上千字，里面出现「失败」「error」太正常
        return False
    low = t.lower()

    # 整段就是个 JSON 报错体
    if low.startswith("{") and '"error"' in low:
        return True

    explain = any(w in low for w in EXPLAIN_WORDS)
    strong = any(w in low for w in STRONG_WORDS)
    weak = any(w in low for w in WEAK_WORDS)
    kind = classify_text(t)

    # 「上游 502」这种短到只剩状态码的
    if len(t) < 20 and re.search(r"\b(4\d\d|5\d\d)\b", t) and any(u in low for u in UPSTREAM_WORDS):
        return True

    # 报错腔的开头必须带分隔符：「错误：」「Error:」。
    # 裸的「错误的原因是……」不算，那是在解释。
    head = low[:40].lstrip(" *`#>[]")
    if re.match(r"^(error|错误|失败|exception|traceback|bad request|forbidden|"
                r"unauthorized|invalid api key|服务异常|请求失败|调用失败|接口异常)"
                r"\s*[:：\-]", head):
        return True

    # 带 HTTP 状态码 + 报错词
    if any(c in low for c in ("http 4", "http 5", " 401", " 403", " 429", " 500",
                              " 502", " 503")) and any(
            w in low for w in ("http", "status", "code", "error", "错误", "失败")):
        if strong or not explain:
            return True

    # 解释腔且没有命令口吻：放过
    if explain and not strong:
        return False

    # 额度 / 鉴权 / 模型不存在：得提到账户或密钥，才当报错。
    # 光有弱信号不够——「这个 key 已经过期了」可能只是模型在跟你聊天；
    # 要么带命令口吻，要么明确对着「你/您」说。
    if kind in ("quota", "auth", "missing") and ACCOUNT_RE.search(low):
        if strong or (weak and re.search(r"[您你]", low)):
            return True

    # 限流 / 过载：必须有命令口吻（「请稍后重试」）
    if kind == "transient" and strong:
        return True

    # 明确故障词 + 命令口吻
    if strong and any(h in low for h in HARD_WORDS):
        return True

    # 最后一档：很短、没有句末标点、又带故障词——「服务繁忙」「密钥无效」
    if len(t) < 60 and t[-1] not in SENT_END and t[-1] not in SOFT_END:
        if any(h in low for h in HARD_WORDS):
            return True
        if kind in ("quota", "auth", "missing"):
            return True
    return False

def human_left(sec):
    """1906 秒比 32 分钟难懂，统一转成人话。"""
    sec = int(max(0, sec))
    if sec < 60:
        return "%d 秒" % sec
    if sec < 3600:
        return "%d 分钟" % (sec // 60)
    return "%.1f 小时" % (sec / 3600.0)



def judge(data):
    """
    看一个 200 响应的内容到底算不算成功。
    返回 (ok, kind, reason)。
    """
    if not isinstance(data, dict):
        return False, "transient", "返回不是 JSON 对象"
    err = data.get("error")
    if err:
        msg = err.get("message") if isinstance(err, dict) else str(err)
        msg = str(msg or err)[:150]
        # 超长优先于枚举映射：流内 error / 200 包裹 error 体里也写着超长
        # 文案，不在这里认出来，裁剪重试就永远轮不到（枚举表把
        # context_length_exceeded 归 request，两条路径行为会分裂）
        if is_context_exceeded(msg):
            return False, "context", msg
        if is_reasoning_loop_text(msg):
            return False, "transient", REASONING_LOOP_TEXT
        # 上游自己说了 type/code，就不用猜文本了
        kind = kind_from_error_obj(err) or classify_text(msg)
        # 风控最优先：结构体 type 说是 risk、或正文含风控词
        if kind == "risk" or is_risk_text(msg):
            return False, "risk", msg
        return False, kind, msg
    choices = data.get("choices")
    if not choices:
        # 少数上游把结果放在别的字段。但这里同样可能是报错文案，得先过一遍，
        # 否则 {"content":"余额不足，请充值"} 这种会被当成成功，还把健康记录清零。
        for k in ("output_text", "text", "content"):
            v = data.get(k)
            if isinstance(v, str) and v.strip():
                if looks_like_error(v):
                    return False, classify_text(v), v[:120].replace("\n", " ")
                return True, "", ""
        return False, "transient", "没有 choices"
    choice = choices[0] if isinstance(choices[0], dict) else {}
    msg = choice.get("message") or {}
    content = msg.get("content")
    if isinstance(content, list):
        content = "".join(b.get("text", "") for b in content if isinstance(b, dict))
    content = (content or "").strip() if isinstance(content, str) else ""
    if msg.get("tool_calls"):
        return True, "", ""
    # 模型拒答：这是正常的模型行为，不是故障。判失败会把一个听话的模型
    # 冷却掉，用户下一轮直接被跳过，还以为是模型坏了。
    refusal = msg.get("refusal")
    if isinstance(refusal, str) and refusal.strip():
        return True, "", ""
    if choice.get("finish_reason") == "content_filter":
        return True, "", ""
    if not content:
        # 思考型模型（Nemotron / o 系列 / R1 这类）可能把 token 全烧在思考上，
        # 正文确实是空的，但模型本身是好的。这种情况不能判失败，否则会把
        # 一个健康的模型直接冷却掉——这是最容易误伤的地方。
        think = msg.get("reasoning_content") or msg.get("reasoning") or ""
        if isinstance(think, list):
            think = "".join(b.get("text", "") for b in think if isinstance(b, dict))
        if isinstance(think, str) and think.strip():
            log("注意：正文为空，但模型输出了思考内容（max_tokens 可能给小了）")
            return True, "", ""
        if choice.get("finish_reason") == "length":
            log("注意：正文为空，finish_reason=length（被 max_tokens 截断）")
            return True, "", ""
        return False, "other", "空回复"
    if looks_like_error(content):
        return False, classify_text(content), content[:120].replace("\n", " ")
    return True, "", ""


def _http_body(err):
    """
    HTTPError 的 body 只能读一次，第二次读回来是空的。
    之前 classify_exc 读一遍、explain 再读一遍，日志里的上游原话就全丢了，
    只剩一句 "HTTP 400"——用户根本没法判断是 key 错了还是模型名错了。
    """
    if not hasattr(err, "_body"):
        try:
            err._body = err.read()
        except Exception:
            err._body = b""
    return err._body


def retry_after_of(err):
    """上游明确说了 Retry-After 就听它的，比自己拍的指数退避准。
    返回 None 表示上游没给这个头；0 也是有效值（意思是"马上可以再试"），
    两种情况必须分开——把 0 当成"没给"就会错误地走指数退避。"""
    h = getattr(err, "headers", None)
    if not h:
        return None
    v = h.get("Retry-After") or h.get("retry-after")
    try:
        return max(0, int(float(v)))
    except Exception:
        return None


def classify_exc(err):
    if isinstance(err, urllib.error.HTTPError):
        body = _http_body(err).decode("utf-8", "ignore")
        # 先读上游给的结构化枚举：400 里也可能写着 insufficient_quota，
        # 500 里也可能写着 model_not_found。光看状态码会判错，枚举不会。
        struct = ""
        try:
            obj = json.loads(body)
            if isinstance(obj, dict):
                inner = obj.get("error")
                struct = (kind_from_error_obj(inner if isinstance(inner, dict) else obj)
                          or kind_from_error_obj(obj))
        except Exception:
            pass

        # 风控最优先：跟 auth/quota/transient 撞车时永远归风控。
        # 用户实测：付费中转回 502 +「系统检测到当前账号存在异常调用」，
        # 老代码当 transient 只降权不记故障，5 秒后又去撞，等于没识别。
        # 只在这个「上游已明确报错」的口子里认，正常正文永不经过这里。
        if struct == "risk" or is_risk_text(body):
            return "risk", "HTTP %d 风控/账号受限" % err.code
        if is_reasoning_loop_text(body):
            return "transient", "HTTP %d 思考死循环" % err.code

        if err.code in (401, 403):
            return "auth", "HTTP %d" % err.code
        if err.code == 402:
            return "quota", "HTTP 402 余额不足"
        if err.code == 429:
            # 429 有两条命：太挤（等一会儿就好）和真没钱（等多久都白搭）。
            # 判定顺序：枚举 > 太挤字样 > 真没钱字样 > 默认太挤。
            # 「太挤字样优先」是 2026-11-20 改的：免费池被挤满时会回
            # "Too many requests for this free model"，老代码只认 rpm/tpm，
            # 认不出就记成"额度用尽"，最后整组被汇总成"余额不足"劝客户端放弃。
            # 「默认太挤」是 2026-11-28 改的：免费池大量回裸 429，文案里没有任何
            # 线索；再默认按额度就是把它判成死局、连等位都不等。分不清就按太挤，
            # 让它排队；真没钱的字样由 hard_quota_text 兜住。
            if struct == "transient":
                return "transient", "HTTP 429 频率限制"
            if struct == "quota":
                return "quota", "HTTP 429 额度用尽"
            if throttle_text(body):
                return "transient", "HTTP 429 频率限制"
            if hard_quota_text(body):
                return "quota", "HTTP 429 额度用尽"
            return "transient", "HTTP 429 频率限制（上游没说清，按临时太挤处理）"
        if err.code >= 500:
            # 有的中转把一切都包成 500，只有 error.type 说得出真话
            if struct in ("quota", "auth", "missing", "request"):
                return struct, "HTTP %d（%s）" % (err.code, struct)
            return "transient", "HTTP %d" % err.code
        if err.code == 404:
            # 404 基本都是「这个模型在这个供应商下架了 / 地址多写了一层」，
            # 属成员自己的毛病，换下一个还有救。要是当成请求错误直接终止，
            # 整组就被一个死成员拖死了——而 404 恰好是最常见的死法。
            # 归 missing（而不是 other）：最终回给客户端的形状就是 404 +
            # model_not_found，比一句笼统的"上游错误"有用。换人行为不变——
            # 只有 kind == "request" 才会终止整组。
            return "missing", "HTTP 404 模型不存在或地址不对"
        if err.code in (400, 413, 422):
            # 上下文超长：请求属性不是成员属性，不冷却（settle 跳过），
            # 换下一个成员还有救——组里可能有大窗口的模型
            if is_context_exceeded(body):
                return "context", "HTTP %d 上下文超长" % err.code
            # 请求错误一般是成员自己不吃这个参数，换下一个还有救。但如果枚举
            # 说的是额度/鉴权，那就是整组的事，得按那个冷却。
            if struct and struct != "request":
                return struct, "HTTP %d（%s）" % (err.code, struct)
            return "request", "HTTP %d" % err.code
        return struct or "other", "HTTP %d" % err.code
    if isinstance(err, (TimeoutError, socket.timeout)):
        return "transient", "超时"
    if isinstance(err, urllib.error.URLError):
        return "transient", "连不上"
    # 上游把连接掐了、TLS 握手到一半断了、读到的字节数不够——都算临时故障，
    # 不是这个成员"坏了"，过一会儿再来大概率又好。
    if isinstance(err, (ConnectionError, http.client.RemoteDisconnected,
                        http.client.IncompleteRead)):
        return "transient", "连接被上游中断"
    if isinstance(err, ValueError):
        return "other", str(err)[:120]
    return "other", type(err).__name__


def explain(err):
    kind, short = classify_exc(err)
    if isinstance(err, urllib.error.HTTPError):
        raw = _http_body(err).decode("utf-8", "ignore")
        if is_reasoning_loop_text(raw):
            return REASONING_LOOP_TEXT
        # 上游多半回的是 JSON。把 error.message 拆出来给人看，
        # 整段 {"error": {...}} 甩在页面上没人读得下去
        try:
            j = json.loads(raw)
            msg = j.get("error")
            msg = msg.get("message") if isinstance(msg, dict) else msg
            if isinstance(msg, str) and msg.strip():
                return "%s %s" % (short, msg.strip().replace("\n", " ")[:150])
        except Exception:
            pass
        if raw.strip():
            return "%s %s" % (short, raw.strip().replace("\n", " ")[:160])
        return "%s %s" % (short, err.reason or "")
    s = "%s %s" % (short, err)
    return clean_reason(s)


# ------------------------------------------------------------ 用量

def pick_like(d, name):
    """从嵌套对象里取一个非负整数（usage_fields 的内部小工具）。"""
    v = d.get(name)
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    return int(v) if v >= 0 else None


def usage_fields(u):
    """把上游的 usage 拆成页面要的四件套：输入 / 输出 / 合计 / 缓存命中。

    只认上游真报的数字，缺就是缺（页面显示「—」）。绝不拿字符数估算输入
    token——估出来的数和账单差得远，看多了反而对成本判断更没底。

    输入口径统一成「一共喂进去多少」，各家的分歧在这里归一：
      - OpenAI / DeepSeek：prompt_tokens 本来就含缓存命中的部分，原样用
      - Anthropic：input_tokens 不含缓存，要把 cache_read + cache_creation 加回来
    不归一的话，同一段 5000 token 的输入 Anthropic 报 200、OpenAI 报 5000，
    横向比会以为 Anthropic 便宜，其实只是记账方式不同。

    缓存命中字段（业界没有统一规范，四家的名字和位置都不一样）：
      - OpenAI：prompt_tokens_details.cached_tokens
      - Anthropic：cache_read_input_tokens（顶层平铺）
      - DeepSeek：prompt_cache_hit_tokens
      - Gemini：cachedContentTokenCount
    都没报就只留 tin/tout/ttot，页面那一列显示「—」，不自己瞎算。
    """
    if not isinstance(u, dict):
        return {}

    def pick(*names):
        for n in names:
            v = u.get(n)
            if isinstance(v, bool) or not isinstance(v, (int, float)):
                continue
            if v >= 0:
                return int(v)
        return None

    tin = pick("prompt_tokens", "input_tokens")
    tout = pick("completion_tokens", "output_tokens")
    ttot = pick("total_tokens")

    # 缓存命中的输入 token：四家四个名字，嵌套的那家单独拆
    det = u.get("prompt_tokens_details")
    cached = None
    if isinstance(det, dict):
        cached = pick_like(det, "cached_tokens")
    if cached is None:
        cached = pick("prompt_cache_hit_tokens", "cachedContentTokenCount")
    if cached is None:
        cached = pick("cache_read_input_tokens")     # Anthropic 的「读」就是命中
    cache_read = pick("cache_read_input_tokens")
    cache_write = pick("cache_creation_input_tokens")

    out = {}
    if tin is not None:
        # Anthropic 的 input_tokens 不含缓存那部分，加回去才和别家同口径。
        # 只看 cache_read/cache_write：那两个字段是 Anthropic 独有的，
        # 说明它的 tin 是不含缓存的；OpenAI/DeepSeek 没有这两个字段，
        # tin 已经含缓存，再加就成了双计。
        extra = (cache_read or 0) + (cache_write or 0)
        out["tin"] = tin + extra
    elif cached is not None:
        # 只报了缓存没报输入（罕见）：至少留个能看的数
        out["tin"] = cached
    if tout is not None:
        out["tout"] = tout
    if cached is not None and cached > 0:
        out["tcache"] = cached
    if ttot is not None:
        out["ttot"] = ttot
    elif "tin" in out and tout is not None:
        out["ttot"] = out["tin"] + tout
    return out


# ------------------------------------------------------------ 上游请求

def split_member(member, cfg=None):
    """成员串拆成 (pid, 模型)。成员串在内部一律是「pid/模型」——pid 是供应商
    的身份证号（providers 子对象里的 pid 字段），名字只是显示层。"""
    cfg = cfg if cfg is not None else CONFIG
    if "/" not in member:
        raise ValueError("成员要写成 供应商/模型：%s" % member)
    pid, model = member.split("/", 1)
    if not pid_valid_in(cfg, pid):
        raise ValueError("供应商 %s 没在 providers 里定义" % pid)
    return pid, model


def pid_valid_in(cfg, pid):
    """pid 在这份配置里存在吗。"""
    for c in ((cfg or {}).get("providers") or {}).values():
        if isinstance(c, dict) and c.get("pid") == pid:
            return True
    return False


def provider_of(cfg, pid):
    """pid → (名字, 配置 dict)。找不到返回 (None, None)。"""
    for name, c in ((cfg or {}).get("providers") or {}).items():
        if isinstance(c, dict) and c.get("pid") == pid:
            return name, c
    return None, None


def join_url(base, tail):
    base = (base or "").rstrip("/")
    # 有人把 base 填成 .../v1/messages（Anthropic SDK 会自动补这一层），
    # 我们这里再拼一次就成了 /v1/messages/v1/messages，上游只会回 404。
    while True:
        if base.endswith("/v1/messages"):
            base = base[:-len("/v1/messages")]
        elif base.endswith("/v1"):
            base = base[:-3]
        else:
            break
        base = base.rstrip("/")
    return base + tail


TIMEOUT_FIELDS = ("silent", "plain_first", "request")
TIMEOUT_CAP = 900


def member_timeout(member, cfg=None):
    """
    这个成员的耐心值：{"silent", "plain_first", "request"}，没单独配的落回全局。

    为什么要有这个：有的模型"能用但慢"——有的免费渠道开口要 60 秒，
    全局 45 秒的静默超时必然把它判死。而「测试」按钮走的是非流式（90 秒），
    于是出现"测试通过、真用就挂"的怪事。耐心值让"慢"变成可以单独说明的事，
    而不是所有成员一起被拖慢。

    配法（config.json → timeout_by_member）：
        "供应商/模型": 90                                   # 只写一个数 = 首字耐心
        "供应商/模型": {"silent": 90, "plain_first": 120}    # 细到分阶段
    """
    cfg = cfg if cfg is not None else CONFIG
    out = {"silent": float(cfg.get("silent_timeout") or 45),
           "plain_first": float(cfg.get("plain_first_timeout") or 90),
           "request": float(cfg.get("request_timeout") or 360)}
    raw = (cfg.get("timeout_by_member") or {}).get(member)
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        # 只写一个数：当成"首字耐心"，流式和非流式都按它来（最常用的用法）
        raw = {"silent": raw, "plain_first": raw}
    if isinstance(raw, dict):
        for k in TIMEOUT_FIELDS:
            v = raw.get(k)
            if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0:
                out[k] = float(min(v, TIMEOUT_CAP))
    return out


# 上游明确不认 stream_options 的 pid：第一次撞 400/422 就记住，以后这家不再带
NO_STREAM_OPTIONS = set()


# developer 是 OpenAI 自家才认的角色（客户端按新规范把系统提示词发成它）。
# 兼容 OpenAI 的服务端基本只认 system/user/assistant/tool，见到 developer 直接
# 400（报文就是 unsupported message role: developer）；测速/页面测试
# 自己拼的请求体只有 user，所以从来没撞上。出口处只改这一个角色名。
def normalize_roles(payload):
    msgs = payload.get("messages")
    if not isinstance(msgs, list):
        return
    if not any(isinstance(m, dict) and m.get("role") == "developer" for m in msgs):
        return
    payload["messages"] = [dict(m, role="system")
                           if isinstance(m, dict) and m.get("role") == "developer" else m
                           for m in msgs]


def upstream(member, body, stream, budget=None, cfg=None, trace=None):
    # cfg 是这个请求进入时的配置快照：中途在页面上保存新配置，
    # 不能把正在跑的这次请求换成另一套 base/key/超时。
    cfg = cfg if cfg is not None else CONFIG
    pid, model = split_member(member, cfg)
    _, conf = provider_of(cfg, pid)
    is_anthropic = conf.get("protocol") == "anthropic"
    pid_key = conf.get("pid") or ""
    added_so = False        # 这次请求的 stream_options 是不是我们自己加的
    payload = dict(body)
    if is_anthropic:
        # 方向B：OpenAI 请求体 → Anthropic messages.create 参数
        payload = anthropic_compat.openai_to_anthropic_request(payload, model, stream)
        # 按该成员学到的形状把有本族签名的思考注入 thinking block（无签名则降级不回传）
        thinking_shape.apply_anthropic_blocks(
            payload, body.get("messages"), member,
            bool(cfg.get("keep_reasoning_in_history")) or bool(body.get("tools")))
    else:
        payload["model"] = model
        payload["stream"] = stream
        normalize_roles(payload)
        # 按该成员学到的形状改写历史思考字段（默认成员不动，逐字节一致）
        thinking_shape.apply_history(
            member, payload, conf,
            bool(cfg.get("keep_reasoning_in_history")) or bool(payload.get("tools")))
        if conf.get("cache_breakpoints"):
            # provider 级高级开关：给 system+最后一条消息打 Anthropic 提示缓存断点
            payload = with_cache_breakpoints(payload)
        # 非 anthropic + 流式：请上游在流末补 usage（bili 窗口百分比全靠它）。
        # 部分自建/小众上游不认 stream_options 会直接 400 —— 撞一次就记住，
        # 去掉该字段重发一次，以后这家再也不带，不打冷却、不碰别家。
        if stream and "stream_options" not in payload and pid_key not in NO_STREAM_OPTIONS:
            payload["stream_options"] = {"include_usage": True}
            added_so = True
    if is_anthropic:
        path = "/v1/messages"
    else:
        path = "/v1/chat/completions"
    headers = {"Authorization": "Bearer " + (conf.get("key") or ""),
               "x-api-key": conf.get("key") or "",
               "Content-Type": "application/json"}
    if is_anthropic:
        # 官方 /v1/messages 强制要 anthropic-version，缺了直接 400；
        # 顺手把 Authorization 去掉，只留 Anthropic 认的 x-api-key。
        try:
            from anthropic._constants import ANTHROPIC_API_VERSION as _av
        except Exception:
            _av = "2023-06-01"
        headers.pop("Authorization", None)
        headers["anthropic-version"] = _av
    req = urllib.request.Request(
        join_url(conf.get("base"), path),
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    # 流式：等响应头的时间也算"首字静默"，所以这里就用 silent_timeout。
    # 非流式：整段生成可能很久，用 plain_first_timeout（比流式宽松，但也是有限的）。
    # 两者都先查这个成员的单独耐心值——"能用但慢"的模型不能跟着全局一起被掐死。
    mt = member_timeout(member, cfg)
    wait = mt["silent"] if stream else mt["plain_first"]
    if budget:
        # 整组只剩 20 秒了，就别让这一个成员独占整个请求超时
        wait = max(2, min(wait, budget))
    def open_response(request):
        if trace is None:
            return urllib.request.urlopen(request, timeout=wait)
        trace.connect('anthropic' if is_anthropic else 'openai')
        try:
            response = urllib.request.urlopen(request, timeout=wait)
        except urllib.error.HTTPError as exc:
            trace.event('upstream', 'http_status', status=exc.code)
            raise
        except (OSError, http.client.HTTPException) as exc:
            trace.event('upstream', 'connect_error', cause=transport_failure(exc))
            raise
        trace.event('upstream', 'http_status', status=response.status)
        return response

    try:
        resp = open_response(req)
    except urllib.error.HTTPError as e:
        body_bytes = _http_body(e)
        # 只有我们主动加的 stream_options 才会触发自动去掉重发
        if added_so and e.code in (400, 422) and b"stream_options" in body_bytes:
            NO_STREAM_OPTIONS.add(pid_key)
            log("%s 不认 stream_options，去掉重发一次（以后这家不再带）" % member)
            payload.pop("stream_options", None)
            req = urllib.request.Request(
                join_url(conf.get("base"), path),
                data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                headers=headers,
                method="POST",
            )
            resp = open_response(req)
        else:
            raise
    if is_anthropic:
        return _AnthropicRespWrapper(resp, stream, model, trace)
    return resp


class _AnthropicRespWrapper:
    """把 Anthropic SSE/Message 响应包装成 OpenAI 兼容的读取接口。

    上层 try_plain / try_stream 直接当 OpenAI 流用，不感知协议差异。
    关键：read_timeout(resp, ...) 会写 resp.fp.raw._sock，所以把 fp 等属性透传。
    """

    def __init__(self, resp, stream, model, trace=None):
        self._resp = resp
        self._stream = stream
        self._model = model
        self._trace = trace
        self._buf = b""          # 非流式：翻译后的完整 JSON 缓冲
        self._eof = False
        self._pending = []       # 流式：翻译后待发的 SSE 帧队列
        self._seen_finish = False   # 流式：是否见过上游的收尾帧（message_stop / message_delta 带 stop_reason）
        self._tr = None
        if stream:
            self._tr = anthropic_compat.AnthropicChunkTranslator(model)
        # 透传属性给 read_timeout
        self.fp = getattr(resp, "fp", None)
        self.headers = resp.headers
        self.status = resp.status
        self.reason = resp.reason

    def readline(self):
        if self._stream:
            return self._readline_stream()
        # 非流式用 read()，readline 不适用
        return self.read()

    def read(self, n=-1):
        if self._stream:
            # 流式上层只调 readline，这里兜底走 _readline_stream
            return self._readline_stream()
        return self._read_full(n)

    def _read_full(self, n):
        if not self._eof:
            raw = self._resp.read()
            self._eof = True
            self._translate_full(raw)
        if n is None or n < 0:
            out, self._buf = self._buf, b""
            return out
        out = self._buf[:n]
        self._buf = self._buf[n:]
        return out

    def _translate_full(self, raw):
        """非流式：Anthropic Message → OpenAI ChatCompletion JSON。

        翻译失败抛异常，让上层 classify_exc 走 transient/retry 分支，
        而不是把原始字节当 JSON 解析失败误判为 transient 触发换人重试。
        """
        import anthropic
        msg = anthropic.types.Message.model_validate(json.loads(raw.decode("utf-8", "ignore")))
        self._buf = json.dumps(
            anthropic_compat.anthropic_to_openai_response(msg),
            ensure_ascii=False,
        ).encode("utf-8")

    def _readline_stream(self):
        # 一次 feed 可能吐出多帧，必须先排队，保证 readline 一次只给一帧；
        # 上层按行解析，多帧挤在一行会 json.loads 失败、整段流就废了
        while not self._pending:
            if self._eof:
                return b""
            line = self._resp.readline()
            if not line:
                if self._trace is not None:
                    self._trace.event('upstream', 'eof')
                # 上游断连。分两种：
                #   ① 见过收尾帧（_seen_finish）→ 这是真正常结束，补 [DONE] 收场。
                #   ② 没见过收尾帧 → 半截断连。绝不能补 [DONE]，否则上层 saw_finish
                #      成立、被当成正常收尾，客户端"凭空停止"、网关还记一笔成功。
                #      改补一帧 error，让 try_stream 认出来走 truncated 分支
                #      （记账「截断」+ settle(False) 冷却降温 + 不写会话亲和）。
                self._eof = True
                if self._seen_finish:
                    tail = self._tr.finish() if self._tr else b""
                    if tail:
                        self._pending.append(tail)
                else:
                    self._pending.append(
                        b"data: " + json.dumps({"error": {
                            "message": "上游中途断开（anthropic 流未见收尾帧），以上内容可能不完整",
                            "type": "server_error", "code": "upstream_truncated",
                        }}, ensure_ascii=False).encode("utf-8") + b"\n\n")
                break
            if not line.startswith(b"data:"):
                continue        # event: 行等非数据行直接跳过
            payload = line[5:].strip()
            try:
                d = json.loads(payload)
            except Exception:
                d = {}
                if self._trace is not None:
                    self._trace.event('upstream', 'invalid_frame', bytes=len(payload))
            else:
                if self._trace is not None:
                    self._trace.frame('upstream', payload, d)
            # 记住「上游确实给了收尾」：message_stop，或 message_delta 里带了非空
            # stop_reason（tool_use/end_turn/max_tokens…）。EOF 分支据此区分
            # 「正常说完」与「半截断连」——后者绝不能补 [DONE] 伪装成正常收尾。
            if isinstance(d, dict):
                if d.get("type") == "message_stop":
                    self._seen_finish = True
                elif d.get("type") == "message_delta":
                    if (d.get("delta") or {}).get("stop_reason"):
                        self._seen_finish = True
            # message_stop → 补发 [DONE] 让上层 saw_finish 逻辑走通
            if isinstance(d, dict) and d.get("type") == "message_stop":
                self._eof = True
                self._pending.append(b"data: [DONE]\n\n")
                break
            # 流里塞 error：Anthropic 的 {"type":"error","error":{...}} 原样
            # 交给上层——try_stream 认识 obj["error"]，会按类型换人/收场。
            if isinstance(d, dict) and d.get("type") == "error":
                self._eof = True
                err = d.get("error") if isinstance(d.get("error"), dict) else d
                self._pending.append(
                    b"data: " + json.dumps({"error": err}, ensure_ascii=False).encode("utf-8") + b"\n\n")
                break
            out = self._tr.feed(line)
            if out:
                self._pending.extend(
                    p + b"\n\n" for p in out.split(b"\n\n") if p.strip())
        return self._pending.pop(0) if self._pending else b""

    def close(self):
        try:
            self._resp.close()
        except Exception:
            pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()
        return False


def read_timeout(resp, seconds):
    try:
        resp.fp.raw._sock.settimeout(seconds)
        return True
    except Exception:
        return False


# ------------------------------------------------------------ HTTP

class ClientGone(Exception):
    pass


# 错误类别 → 客户端认识的形状。状态码别乱给：429 让 SDK 退避，401 让人去改
# key，404 让人知道模型下架了。一律 502 的话，用户只能看到"服务器错误"。
KIND_TO_TYPE = {"risk": "risk_control", "quota": "insufficient_quota", "auth": "authentication_error",
                "missing": "model_not_found", "request": "invalid_request_error",
                "transient": "server_error", "other": "upstream_error",
                "context": "context_length_exceeded"}
KIND_TO_CODE = {"risk": 403, "quota": 429, "auth": 401, "missing": 404, "request": 400,
                "transient": 503, "other": 502, "context": 400}

# 说明「为什么等不到」时给人看的名字。等位等不到只剩死局，光甩一个英文
# kind（quota / risk）没人知道该去改什么；这几个词直接对着要动手的事。
KIND_TO_HUMAN = {"risk": "风控封禁", "auth": "key 失效", "quota": "额度用尽",
                 "missing": "模型不存在", "request": "请求被拒"}


# 一个组里几个成员同时坏，回给客户端哪个原因？
# 原则：挑最能指导下一步动作的那个。风控要人去申诉/换号，额度用尽要退避，
# key 错了要去改，模型没了要改配置——这些都比"服务器打了个嗝"更该被看见。
# risk 排第一：它最需要人动手（申诉/换号），不应被 503 掩盖。
# context 排在 request 旁边：超长也是请求属性，但换人可能有救（窗口更大的成员）。
KIND_RANK = ["risk", "auth", "quota", "missing", "request", "context", "transient", "other"]

# 这几种失败一旦出现，同一个成员在本次请求里就不该再敲第二遍：不是它这一下
# 状态不好，而是「换 key / 换配置 / 换请求」才能解决。回头重扫时跳过它们，
# 既不浪费额度，也不会把 429 越撞越高。context 故意不在里面——超长是裁剪后
# 还能重试的，跳过了裁剪重试就永远轮不到。
NO_RETRY_KINDS = ("risk", "auth", "quota", "missing", "request")


# 超长（上下文窗口超限）的跨厂商识别字符串表——LiteLLM exception_mapping 同款思路。
# 只收高置信度的标记，太宽泛的（"too long" 之类）容易把参数错误误判成超长。
CTX_MARKS = (
    "maximum context length",          # OpenAI
    "prompt is too long",              # Anthropic
    "context_length_exceeded",         # OpenAI 错误枚举
    "exceeds the available context size",   # llama.cpp
    # 注意不要收 "exceeds the maximum number of tokens" 这类：它会连
    # 「max_tokens 超上限」的参数错误一起吞——那是改参数能解决的事，
    # 误判成 context 会白裁一轮历史
    "context window full", "context window of",
    "input length exceeds", "input tokens exceed",
    "上下文长度", "超出上下文",
)


def is_context_exceeded(text):
    """上游的报错文本像不像「上下文超长」。body 里搜就行，不用解析 JSON。"""
    low = (text or "").lower()
    return any(m in low for m in CTX_MARKS)


TRIM_RATIO = 0.75
"""超长裁剪的预算比例：裁到出问题时的 75%，留出输出和估算误差的余量。
不追求精确 token 计数——chars 估算法对裁剪重试足够，LiteLLM trim_messages
用真 tokenizer 也只是把比例卡得更准而已。"""


def _msg_chars(m):
    """消息的粗略字符量。str content 直取；多模态块数组累加 text 字段；
    tool_calls 的 arguments/name 也算——它们都是会被裁掉的真实上下文，
    只数 str 会把图片/工具消息当 0 字「免费」丢掉，budget 全失真。"""
    n = 0
    c = m.get("content")
    if isinstance(c, str):
        n += len(c)
    elif isinstance(c, list):
        for b in c:
            if isinstance(b, dict):
                n += len(str(b.get("text") or ""))
    for tc in m.get("tool_calls") or []:
        if isinstance(tc, dict):
            f = tc.get("function") or {}
            n += len(str(f.get("arguments") or "")) + len(str(f.get("name") or ""))
    return n


def trim_messages_to_budget(body):
    """超长时的降级重试材料：裁剪 messages，保三样——
    ① system 全保留（超预算也不丢，宁可后面还是超）；② 尾部连续 tool 链
    原样保留（裁掉 tool response 会破坏 tool_call 配对，上游直接 400）；
    ③ 中段从头丢（丢尾部的对话记忆损失最小——LiteLLM 同方向），且
    assistant(tool_calls)+其后连续 tool 当**原子组**丢——丢到链中间会留下
    孤儿 tool 消息，上游一律 400，本可救回的请求反而全灭。
    裁完必须还剩 user 轮：全丢光等于交出空会话，不如不裁让上游报原始错。
    任何异常返回 None：宁可让上游报原始错误，也不自己弄出个坏请求。"""
    try:
        msgs = body.get("messages")
        if not isinstance(msgs, list) or len(msgs) < 3:
            return None
        total = sum(_msg_chars(m) for m in msgs)
        if total <= 0:
            return None
        budget = int(total * TRIM_RATIO)
        # 尾部 tool 链：tool 回复 / 携带 tool_calls 的 assistant 连续段
        keep_tail = 0
        for m in reversed(msgs):
            r = m.get("role")
            if r == "tool" or (r == "assistant" and m.get("tool_calls")):
                keep_tail += 1
            else:
                break
        head = 0
        while head < len(msgs) and msgs[head].get("role") == "system":
            head += 1
        systems = msgs[:head]
        mid = msgs[head:len(msgs) - keep_tail] if keep_tail else msgs[head:]
        tail = msgs[len(msgs) - keep_tail:] if keep_tail else []
        # mid 切成原子组：tool 链整组一起丢
        groups = []
        i = 0
        while i < len(mid):
            m = mid[i]
            if m.get("role") == "assistant" and m.get("tool_calls"):
                g = [m]
                i += 1
                while i < len(mid) and mid[i].get("role") == "tool":
                    g.append(mid[i])
                    i += 1
                groups.append(g)
            else:
                groups.append([m])
                i += 1
        used = total              # 剩余估算：从全量开始，丢一组减一组
        drop = 0
        for g in groups:
            if used <= budget:
                break
            used -= sum(_msg_chars(x) for x in g)
            drop += 1
        if not drop:
            return None
        kept = [x for g in groups[drop:] for x in g]
        # 空壳（没有 user 轮）宁可交白卷也不发：上游要么 400 要么答非所问
        if not kept or not any(x.get("role") == "user" for x in kept + tail):
            return None
        nb = dict(body)
        nb["messages"] = systems + kept + tail
        return nb
    except Exception:
        return None


# ---- 会话亲和：同一会话的连续请求尽量打到同一个成员上，让上游的
# 隐式提示缓存（prompt cache）能命中——会话漂到别的成员就全量重付 prompt。
# 依据是会话内容 hash（system + 首条 user），不是客户端 IP/key（都一样）。

def session_hash(body):
    try:
        msgs = body.get("messages") or []
        first_user = next((m for m in msgs if m.get("role") == "user"), None)
        sys0 = next((m for m in msgs if m.get("role") == "system"), None)
        u = first_user.get("content") if isinstance(first_user, dict) else ""
        s = sys0.get("content") if isinstance(sys0, dict) else ""
        key = (str(s)[:200] + "\x00" + str(u)[:300]).encode("utf-8", "ignore")
        return hashlib.sha1(key).hexdigest()
    except Exception:
        return ""


def take_affinity(sess, members, health):
    """这个会话最近跑在哪个成员上？还在名单里且不在冷却就返回它（不移出名单），
    调用方把它提到最前。过期/不在名单/在冷却都返回 None，走正常换人。"""
    with state.AFFINITY_LOCK:
        rec = state.AFFINITY.get(sess)
        if not rec:
            return None
        if time.time() - rec.get("at", 0) > state.AFFINITY_TTL:
            state.AFFINITY.pop(sess, None)
            return None
        m = rec.get("member")
    # snapshot 在锁外调（health 有自己的锁，锁里套锁容易锁序倒置）
    if m in members and (health.snapshot().get(m, {}) or {}).get("left", 0) <= 0:
        return m
    return None


def record_affinity(sess, member):
    if not sess or not member:
        return
    now = time.time()
    with state.AFFINITY_LOCK:
        state.AFFINITY[sess] = {"member": member, "at": now}
        # 写入顺手清过期：亲和表不该无限长大（清理与写入同锁，不会并发炸迭代）
        for k in [k for k, v in state.AFFINITY.items()
                  if now - v.get("at", 0) > state.AFFINITY_TTL]:
            state.AFFINITY.pop(k, None)
    state.RUNTIME_STATE_DIRTY.set()   # 亲和表也落盘，重启 10 分钟内还记得


def with_cache_breakpoints(payload):
    """provider 开了 cache_breakpoints：给 system 和最后一条消息打
    Anthropic cache_control 断点（很多 OpenAI 兼容聚合商原样透传给
    Anthropic，能吃到提示缓存）。content 得转成块数组形状；形状改不动的
    （非字符串 content）原样返回，绝不弄坏请求。
    两个硬约束：tool 角色的消息不碰（转块数组会破坏 tool_result 形状）；
    断点总数封顶 2——Anthropic 最多 4 个 cache_control 块，多条 system
    全打必 400。"""
    try:
        msgs = payload.get("messages")
        if not isinstance(msgs, list) or not msgs:
            return payload
        n = len(msgs)
        marks = 0
        out = []
        changed = False
        for i, m in enumerate(msgs):
            c = m.get("content")
            if (m.get("role") != "tool" and marks < 2
                    and isinstance(c, str) and c
                    and (m.get("role") == "system" or i == n - 1)):
                m = dict(m)
                m["content"] = [{"type": "text", "text": c,
                                 "cache_control": {"type": "ephemeral"}}]
                marks += 1
                changed = True
            out.append(m)
        if not changed:
            return payload
        p = dict(payload)
        p["messages"] = out
        return p
    except Exception:
        return payload

