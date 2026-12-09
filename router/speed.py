"""speed：测速（按输出 200 token 折算的平均速度，即 token/s）、speed.json 读写。"""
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
# 测速要按思考/正文分开统计「谁快谁慢」，拆分口径必须和出口一致，
# 所以直接用 thinking 模块的那份实现，不在这里重写一遍。
from .thinking import thinking_text, thinking_forwardable
from . import members        # 近期没攒够样本时回落到成员快照

# ------------------------------------------------------------ 测速

# 「这个模型大概多快」＝ FOLD_TOK（200）个 token 折算出来的平均速度（token/s，越大越快）。
# 口径：一轮真实对话按输出 200 token 算，首字等多久 + 之后按实测速度吐 200 字要多久，
# 两个时间加起来再除 200。**首字等待算在里面，不扣掉**——按用户的原话，响应速度卡的
# 那种模型，算出来的速度就该是慢的。实测出字速度（(tok-1) ÷ 首字之后的耗时）单独留一个
# raw_tps，前端悬停里给看。
# 测速的全局态（SPEED/SPEED_LOCK/SPEED_GATE/SPEED_BUSY 等）在 state.py：
# speed.json 是测量值不是配置， Handler（run_speed）也要改 SPEED_BUSY，
# 所以统一放全局态单点，speed.py 从那里 import。

FOLD_TOK = 200      # 折算长度：按一轮输出 200 token 算平均速度


def fold_tps(tok, ms, ttft_ms=0):
    """把「先等首字、再按实测速度吐字」还原成一轮 FOLD_TOK 个 token 的平均速度。
    首字等待算在里面。返回四舍五入到 0.1 的 float，数据不可用时返回 None。"""
    try:
        tok = float(tok)
        ms = float(ms)
    except (TypeError, ValueError):
        return None
    # NaN <= 0 恒为 False、inf 也照过，光看 <=0 挡不住；非有限数折算出来还是垃圾
    if not math.isfinite(tok) or not math.isfinite(ms) or tok <= 0 or ms <= 0:
        return None
    if tok <= 1:
        # 只吐得出一个字：分不出首字之后的出字速度，退回老口径（tok ÷ 整轮耗时）
        return round(tok * 1000.0 / ms, 1)
    try:
        ttft = float(ttft_ms or 0)
    except (TypeError, ValueError):
        ttft = 0.0
    if not math.isfinite(ttft) or ttft < 0:
        ttft = 0.0
    ttft = min(ttft, ms)          # 首字不可能晚于最后一个字
    gen_ms = max(1.0, ms - ttft)  # 上游一次性吐完（ttft≈ms）：按 1ms 算，别除零
    gen = (tok - 1) / (gen_ms / 1000.0)          # 首字之后每秒出多少 token
    fold = FOLD_TOK / (ttft / 1000.0 + FOLD_TOK / gen)
    if not math.isfinite(fold):
        return None
    return round(fold, 1)


def first_visible_ttft(ttft_content, ttft_think, forward_thinking):
    """首字等待＝「第一个真正发给客户端的字节」过了多久（秒，float；没量到 0.0）。

    取整段正文的时间是错的：推理模型先流式吐思考、后吐正文，思考会下发时
    客户端第 1 秒就见到字了，把整段思考时间记成首字等待，等于给每个推理模型
    凭空加十几秒等待，折算速度里这一项会把出字速度的差距全抹平（实测成员间
    3~6 倍差距塌到 1.2 倍）。所以：

    - 思考要下发（drop_thinking=False，含反向合并把思考包进 content）时：
      正文首字与思考首字谁先到算谁；
    - 思考不下发时用户压根看不到它：只认正文首字。
    - 两段都没记到（比如非流式）返回 0.0，和 ttft 缺失的老行一个口径。

    自动测速（probe_once）与真实请求（server 流式路径）共用这份判定，
    两条链口径才不会各说各话。"""
    try:
        c = float(ttft_content or 0.0)
        t = float(ttft_think or 0.0)
    except (TypeError, ValueError):
        return 0.0
    # 思考要下发时谁先到算谁；不下发时只认正文（用户根本看不到思考）
    first = c
    if forward_thinking and t and (not first or t < first):
        first = t
    if not math.isfinite(first) or first < 0:
        return 0.0
    return first


def speed_max_tokens(cfg):
    """测速请求最多让它吐多少 token。小是刻意的：测速不该比正经请求还贵。"""
    try:
        n = int((cfg or {}).get("speed_max_tokens") or 512)
    except Exception:
        n = 512
    # 下限 64：再小就只够吐几个字，样本太少、抖动大，量出来的速度没意义
    n = max(64, min(n, 512))
    # 思考型模型可能把这一点额度全烧在思考上。开了"思考余量"就抬高到
    # 至少 128，给它留出正文空间——成本还是零头，但量出来的更接近全貌。
    if (cfg or {}).get("speed_think_headroom"):
        n = max(n, 128)
    return n


def speed_path():
    return os.path.join(RUNTIME_DIR, "speed.json")


def load_speed():
    try:
        with open(speed_path(), "r", encoding="utf-8") as f:
            d = json.load(f)
        set_speed({})
        dropped = 0
        if isinstance(d, dict):
            for k, v in d.items():
                if not isinstance(v, dict):
                    continue
                if v.get("err"):
                    continue          # 失败记录不该落盘，读到了也丢
                # 老版本把自动采样滑窗存在这里（auto.samples）。现在自动读数改成
                # 直接从调用记录算，文件里这份留着只会和真实数据打架，读进来就剥掉
                v.pop("auto", None)
                # 字段类型校验：手改过的 speed.json 若把 tps 写成字符串，
                # 前端排序会静默变成 NaN。坏一条别拖垮整张表。
                tps = v.get("tps")
                # NaN <= 0 恒为 False、inf 也照过，所以光看 <=0 挡不住脏值：
                # 非有限数会被 json.dumps 原样写成裸 NaN/Infinity，浏览器 JSON.parse
                # 直接抛错，整个状态接口拿不到数据、页面卡死。isdigit 之外必须查 isfinite。
                if (isinstance(tps, bool) or not isinstance(tps, (int, float))
                        or not math.isfinite(tps) or tps <= 0):
                    dropped += 1
                    continue          # 只剩自动读数的那种条目，剥掉 auto 后就是空的
                # 耗时和 token 数也得在：标题按「整轮 X 秒吐出 Y 个 token」拼，
                # 缺一个就写成「整轮 NaN 秒吐出 undefined 个 token」，不如不要这条
                ms, tok = v.get("ms"), v.get("tok")
                if (isinstance(ms, bool) or not isinstance(ms, (int, float))
                        or not math.isfinite(ms) or ms <= 0
                        or isinstance(tok, bool) or not isinstance(tok, (int, float))
                        or not math.isfinite(tok) or tok <= 0):
                    dropped += 1
                    continue
                if "raw_tps" not in v:
                    # 老文件：tps 还是「整轮 tok/ms」。按存着的 (tok, ms, ttft) 现场
                    # 折算一次，原值挪进 raw_tps；这个换算是确定的、可重复执行的。
                    ft = fold_tps(tok, ms, v.get("ttft"))
                    if ft is None:
                        dropped += 1
                        continue
                    v["raw_tps"] = tps
                    v["tps"] = ft
                SPEED[k] = v
        if dropped:
            # 只在真丢了东西时说一句：这是文件被手改坏/旧版本残留的信号，
            # 闷着丢掉会让人"明明测过怎么没了"
            log("speed.json 里有 %d 条读数不完整（缺 tps/耗时/token），已丢弃，重测一遍就好"
                % dropped)
    except Exception as e:
        set_speed({})
        log("speed.json 读不出来（%s），测速记录已清空，重新测一遍就好" % e)


def migrate_speed_keys(mapping=None):
    """把 speed.json 里的旧键搬到新键。

    mapping 给定时（升级迁移：名字/模型 → pid/模型）按它精确搬；
    没给时退回老规则：按「模型名相同、前缀不同、恰好一对一」猜（停机期间改名）。
    搬不了的才丢弃（在 live 名单里找不到对应新键）。"""
    live = {m for ms in ((CONFIG or {}).get("chains") or {}).values() for m in ms}
    stale = [m for m in list(SPEED.keys()) if m not in live]
    moved = []
    for old in stale:
        if mapping:
            nm = mapping.get(old)
            if nm and nm not in SPEED:
                SPEED[nm] = SPEED[old]
                moved.append("%s → %s" % (old, nm))
            SPEED.pop(old, None)
            continue
        if "/" not in old:
            SPEED.pop(old, None)
            continue
        model = old.split("/", 1)[1]
        cands = [m for m in live if m.split("/", 1)[-1] == model and m not in SPEED]
        if len(cands) == 1:
            SPEED[cands[0]] = SPEED[old]
            moved.append("%s → %s" % (old, cands[0]))
        SPEED.pop(old, None)
    if moved:
        log("测速记录跟着搬家了：%s" % "；".join(moved))
        save_speed()


def save_speed():
    """原子写：写一半断电也不会留下半截 JSON，把下次启动的读数搞没。
    顺手清掉两类不该留在文件里的条目：已删除成员的幽灵读数、失败记录。"""
    with SPEED_LOCK:
        # 只过滤"写进文件的内容"，别动内存里的 SPEED：
        # 失败记录要留在内存给页面显示"测速失败"，只是不落盘
        live = {m for ms in ((CONFIG or {}).get("chains") or {}).values() for m in ms}
        on_disk = {m: v for m, v in SPEED.items()
                   if m in live and isinstance(v, dict) and not v.get("err")}
        data = json.dumps(on_disk, ensure_ascii=False, indent=2) + "\n"
        path = speed_path()
        tmp = None
        try:
            fd, tmp = tempfile.mkstemp(prefix=".speed-", suffix=".tmp",
                                       dir=os.path.dirname(path) or ".")
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(data)
            json.loads(data)
            os.replace(tmp, path)
            tmp = None
        except Exception as e:
            log("测速结果没存下来（不影响使用）：%s" % e)
        finally:
            if tmp and os.path.exists(tmp):
                try:
                    os.remove(tmp)
                except Exception:
                    pass


def speed_snapshot(cfg=None):
    """只下发还活着的成员，删掉的成员不会在页面上留下幽灵读数。

    顺手把「自动测速」一起算进 auto 字段：它的数据源是调用记录（calls.jsonl
    落盘、重启还在），不单独存一份滑窗——两份数据迟早会对不上。
    """
    cfg = cfg if cfg is not None else CONFIG
    live = {m for ms in (cfg.get("chains") or {}).values() for m in ms}
    with SPEED_LOCK:
        out = {m: dict(v) for m, v in SPEED.items() if m in live}
    with LOG_LOCK:
        rows = list(LOG)
    for m in list(out.keys()) + list(live):
        a = auto_stats(m, rows)
        row = out.get(m)
        if a:
            if row is None:
                # 只有真实流量样本、从没手动测过：这里造的是**空壳**，里面只有
                # auto，没有 tps/ms/tok。页面必须按"有没有 tps"决定要不要画手动
                # 徽标，否则那格会写成「undefined tok/s」+「整轮 NaN 秒」
                row = out[m] = {}
            row["auto"] = a
        elif row is not None:
            # 没有足够样本就别留着 speed.json 里那份旧滑窗读数：
            # 自动读数只有一个来源（调用记录），两份数据迟早对不上
            row.pop("auto", None)
    # 出口翻译：键翻成显示名（页面按名字查，和成员行展示口径一致）
    from .core import display_member as _disp
    return {_disp(k): v for k, v in out.items()}


# 自动测速直接读调用记录：真实请求每次成功都会带 tok/ms 落一行
AUTO_MIN_N = 3        # 少于这么多次不出读数：一两次测量说明不了这个成员现在的快慢
AUTO_WINDOW = 12      # 只取最近 12 次：上游速度和时段关系很大，攒 100 次等于
                      # 拿半天前的读数冒充现在，反应不出「刚才变快了/变卡了」
# 单条样本的输出 token 下限（用户定的：32）。新公式把首字等待算进分母、再折算到
# FOLD_TOK 个 token，短轮和长轮是同一个口径，短请求不再虚高，所以门槛可以从原来的
# 1000 降到 32：样本多几十倍，读数也不用靠长输出去凑。
AUTO_MIN_TOK = 32


def auto_stats(member, rows=None):
    """从调用记录里算这个成员的自动读数：样本先取平均，再按 FOLD_TOK 个 token
    折算成平均速度（token/s），与手动测速同口径。

    只认真正跑完整的成功轮（截断/失败不记 tok）。近期样本不够时回落到该成员的
    快照（老的 50 条成功记录）——长期不用的成员靠它找回自己的速度记忆。回落出的
    读数带 stale=true 和 at（测量时间），页面据此标「N 天前」，不许冒充"现在"。
    返回 None 表示样本（近期和快照都）不够，页面就不显示。
    """
    if rows is None:
        with LOG_LOCK:
            rows = list(LOG)
    # 调用记录的 member 是显示名（落盘口径），live 名单是 pid 串：
    # 匹配前把 pid 串翻成显示名，两边的键才对得上
    disp = display_member(member)
    picked = []
    for x in rows:                      # LOG 是新的在前，所以走到够数就停
        if x.get("member") != disp:
            continue
        if not str(x.get("result") or "").startswith("成功"):
            continue
        tok = x.get("tok")
        ms = x.get("ms")
        if not isinstance(tok, (int, float)) or tok <= 0:
            continue
        if not isinstance(ms, (int, float)) or ms <= 0:
            continue
        if tok < AUTO_MIN_TOK:
            continue                        # 极短输出量的是网络开销，不是生成速度
        picked.append((tok, ms, bool(x.get("est")), x.get("ttft") or 0))
        if len(picked) >= AUTO_WINDOW:
            break
    stale = False
    if len(picked) < AUTO_MIN_N:
        # 近期流量不足：翻这个成员的快照旧账，凑够 AUTO_MIN_N 才出读数。
        # 回落窗口和近期一样取 AUTO_WINDOW 条（快照存 50 条，够翻）。
        picked = []
        for x in members.snapshot_rows(member):     # 新的在前
            if not members.snap_qualifies(x):
                continue
            tok, ms = x.get("tok"), x.get("ms")
            if not isinstance(tok, (int, float)) or tok < AUTO_MIN_TOK:
                continue                            # 与近期样本同口径
            picked.append((tok, ms, bool(x.get("est")), x.get("ttft") or 0))
            if len(picked) >= AUTO_WINDOW:
                break
        if len(picked) < AUTO_MIN_N:
            return None
        stale = True
    n = len(picked)
    # 先取平均再折算：平均 tok/ms/ttft 套同一个 fold_tps，和「一轮典型请求」同口径。
    # ttft 缺失（老行）按 0 计，不另造兜底分支。
    avg_tok = sum(p[0] for p in picked) / float(n)
    avg_ms = sum(p[1] for p in picked) / float(n)
    avg_ttft = sum((p[3] if isinstance(p[3], (int, float)) else 0)
                   for p in picked) / float(n)
    at = 0
    for x in rows:
        if x.get("member") == disp and x.get("ts"):
            at = int(x["ts"])
            break
    if stale:
        # 回落读数的时间取快照里最新那条的 ts（"这个数是哪天量的"）
        snap = members.snapshot_rows(member)
        if snap and snap[0].get("ts"):
            at = int(snap[0]["ts"])
    tps = fold_tps(avg_tok, avg_ms, avg_ttft)
    if tps is None:
        return None
    total_tok = sum(p[0] for p in picked)
    total_ms = sum(p[1] for p in picked)
    out = {"tps": tps,
           "raw_tps": round(total_tok / (total_ms / 1000.0), 1),
           "n": n, "ttft": int(round(avg_ttft)),
           "est": any(p[2] for p in picked), "at": at}
    if stale:
        out["stale"] = True
    return out


_AUTO_LAST_SAVE = [0.0]   # 保留：老 speed.json 里的滑窗读数还在用，落盘节流还是要它


def flush_auto_speed(force=False):
    """节流写盘：手动测速和自动读数都走这里。高频路由下不能每个请求都 dump JSON，
    2 秒节流够守住「重启保留」又不伤性能。
    """
    now = time.time()
    if not force and now - _AUTO_LAST_SAVE[0] < 2.0:
        return
    _AUTO_LAST_SAVE[0] = now
    try:
        save_speed()
    except Exception:
        pass


def out_tokens(u):
    """从上游 usage 里取「输出 token 数」，对「思考是否算在 completion_tokens 里」做兜底。

    OpenAI / DeepSeek / Anthropic 的 completion_tokens 本来就含思考；
    但有的网关把思考单列（completion_tokens_details.reasoning_tokens，或只计进
    total_tokens）——那种情况下 completion_tokens 漏掉思考、而总耗时照样含思考，
    算出来的速度会被系统性低估，思考型模型白排到队尾。

    兜底：取 max(completion_tokens, total_tokens - prompt_tokens)。
    正常时两者相等（差额就是 completion 本身）；思考被单列时后者更大，自动补齐。
    输入侧字段名各家不一，复用 usage_fields 的认法（prompt_tokens / input_tokens）。
    两个都拿不到就返回 0，交给调用方走估算。
    """
    if not isinstance(u, dict):
        return 0
    n = 0
    ct = u.get("completion_tokens")
    if isinstance(ct, (int, float)) and not isinstance(ct, bool) and ct > 0:
        n = int(ct)
    try:
        f = usage_fields(u)
        pt, tt = f.get("tin"), f.get("ttot")
        if isinstance(pt, (int, float)) and isinstance(tt, (int, float)):
            d = int(tt) - int(pt)
            if d > n:
                n = d
    except Exception:
        pass
    return n


def est_tokens(text):
    """上游没给 usage 时的粗估：汉字约 1 token/字，拉丁字母约 4 字符/token。
    只用来比较快慢，不追求精确，页面上会标「估」。"""
    cjk = other = 0
    for ch in text:
        if ord(ch) > 0x2E7F:
            cjk += 1
        elif ch.strip():
            other += 1
    return max(1, int(math.ceil(cjk + other / 4.0)))


class MeasureAbort(RuntimeError):
    """测速被时间封顶掐断/读不完：这是「慢」，不是「坏」。
    绝不能计入健康失败——不然连测几次，一个只是慢的成员就被冷却了。
    也不该触发非流式重试：再发一次照样超时，纯白等白花钱。"""


def probe_once(member, cfg, stream):
    """
    真发一次小请求，量耗时和 token。返回 {tps,ms,tok,ttft,est,rtok,rtok_est}。

    思考型模型（o1 / R1 / 开思考的 claude）会先吐一大段 reasoning 再出正文：
    - usage 里的 completion_tokens 在主流家（OpenAI/DeepSeek/Anthropic）本来就
      含思考，分子分母都是真账；个别网关把思考单列的，out_tokens 会用
      total-prompt 兜底补齐（见 out_tokens）；
    - usage 里若带 reasoning_tokens 明细（OpenAI o 系列），原样带回去给页面显示；
    - 没 usage 只能估算时，把 delta 里的思考文本也收进来一起数字符，
      否则"思考 20 秒吐 5 个字"会被算成超快，严重失真。
    """
    mt = speed_max_tokens(cfg)
    body = {"model": member,
            "messages": [{"role": "user", "content": SPEED_PROMPT}],
            "max_tokens": mt, "temperature": 0}
    # 总时限：正常模型几秒就完；思考型模型想了 90 秒还没完就掐，
    # 不然一次测速可能挂好几分钟，还把费用拖到不可控
    mt = member_timeout(member, cfg)
    # 总时限：正常模型几秒就完；思考型/慢模型想了半天还没完就掐，
    # 不然一次测速可能挂好几分钟，还把费用拖到不可控。
    # 慢成员的耐心值比 SPEED_TOTAL_CAP 大时，上限跟着它抬——否则测速会把
    # "只是慢"的成员一律掐成半截读数，和真实请求的判定又对不上。
    cap = int(min(mt["request"], max(float(SPEED_TOTAL_CAP), mt["silent"])))
    deadline = time.time() + cap
    cut = False
    cut_why = ""
    if stream:
        body["stream"] = True
        # 让上游在最后一帧带上 usage，这样 token 数是"真的"而不是估的。
        # 不支持这个字段的上游会报 400，外层会退回非流式再试一次。
        body["stream_options"] = {"include_usage": True}
    t0 = time.time()
    tok = 0
    rtok = 0            # usage 里明确报的思考 token 数（o 系列有，别的家不一定）
    ttft = 0.0
    ttft_c = 0.0        # 正文首字（诊断用，与 ttft 分开记）
    ttft_th = 0.0       # 思考首字
    text = []
    think = []          # 流里收到的思考文本（没 usage 时靠它估算）
    resp = upstream(member, body, stream, cfg=cfg)
    try:
        if stream:
            while True:
                left = deadline - time.time()
                if left <= 0:
                    cut = True
                    cut_why = "思考/生成超过 %d 秒被掐断，这个数只是前一段的吞吐" % cap
                    break
                # readline 本身也能把人挂住：每次都把 socket 超时收紧到
                # 「剩余总时限」以内，到点必断，不会偷偷多挂一个 silent_timeout
                read_timeout(resp, min(left, mt["silent"]))
                try:
                    line = resp.readline()
                except (TimeoutError, socket.timeout):
                    # 上游半路没声了：手里这半截也量完了。必须标记成 cut——
                    # 以前不带标记，半截样本冒充正常读数参与排序
                    cut = True
                    cut_why = "上游中途没声了（超时），这个数只是已收到部分的吞吐"
                    break
                if not line:
                    break
                if not line.startswith(b"data:"):
                    continue
                chunk = line[5:].strip()
                if chunk == b"[DONE]":
                    break
                try:
                    obj = json.loads(chunk)
                except Exception:
                    continue
                if isinstance(obj, dict) and obj.get("error"):
                    err = obj["error"]
                    raise RuntimeError(str(err.get("message") if isinstance(err, dict)
                                           else err)[:500])
                u = obj.get("usage")
                if isinstance(u, dict):
                    try:
                        # out_tokens：思考被网关单列时用 total-prompt 补齐，
                        # 不然分子漏掉思考、分母照样含思考，读数被低估
                        n = out_tokens(u)
                        if n > 0:
                            tok = n
                    except Exception:
                        pass
                    det = u.get("completion_tokens_details")
                    if isinstance(det, dict):
                        try:
                            r = int(det.get("reasoning_tokens") or 0)
                            if r > 0:
                                rtok = r
                        except Exception:
                            pass
                d = ((obj.get("choices") or [{}])[0] or {}).get("delta") or {}
                piece = d.get("content")
                if isinstance(piece, str) and piece:
                    if not ttft_c:
                        ttft_c = time.time() - t0
                    text.append(piece)
                th = thinking_text(d)
                if th:
                    if not ttft_th:
                        ttft_th = time.time() - t0
                    think.append(th)
        else:
            # 非流式之前完全没管总时限：思考型模型可以从 90 秒一路想到天荒地老。
            # 读超时压到剩余时限以内，到点还没读完就明说「量不出」，不冒充完整测量
            left = deadline - time.time()
            if left <= 0:
                raise MeasureAbort("思考/生成超过 %d 秒被掐断，量不出速度" % cap)
            read_timeout(resp, min(left, mt["plain_first"]))
            try:
                data = json.loads(resp.read().decode("utf-8", "ignore"))
            except (TimeoutError, socket.timeout):
                raise MeasureAbort("思考/生成超过 %d 秒没读完，被掐断，量不出速度" % cap)
            # 非流式能读完整就说明上游已经生成完毕：tok 是完整 usage，这是有效读数，
            # 别再标 cut 说"只是前一段的吞吐"（以前文案与事实不符）
            u = data.get("usage") if isinstance(data, dict) else None
            if isinstance(u, dict):
                try:
                    tok = out_tokens(u)     # 含思考兜底，与流式口径一致
                except Exception:
                    tok = 0
            msg0 = ((data.get("choices") or [{}])[0] or {}).get("message") or {}
            content = msg0.get("content") or ""
            if isinstance(content, str) and content:
                text.append(content)
            th = thinking_text(msg0 if isinstance(msg0, dict) else {})
            if th:
                think.append(th)
    finally:
        try:
            resp.close()
        except Exception:
            pass

    # 首字等待＝第一个真正发给客户端的字节（思考会下发时思考也算），
    # 与 server 流式路径共用同一份判定，两条链口径一致
    ttft = first_visible_ttft(ttft_c, ttft_th, thinking_forwardable())
    elapsed = max(0.001, time.time() - t0)
    est = False
    rtok_est = 0
    if tok <= 0:
        if not text and not think:
            raise MeasureAbort("一个字都没返回，量不出速度")
        # 估算要连思考一起算：只数正文的话，思考 20 秒吐 5 个字
        # 会被算成"超快"，排序时就全是假象
        tok = est_tokens("".join(text) + "".join(think))
        est = True
        if think:
            rtok_est = est_tokens("".join(think))
    # 样本太小（只回了三五个 token，或者 1ms 就结束）算出来的速度没有意义，
    # 标一下让页面别把它当成正经读数——宁可写"这个不准"，也别给个 2000 tok/s 骗人。
    weak = bool(tok < 8 or elapsed < 0.12)
    raw_tps = round(tok / elapsed, 1)      # 老口径（整轮 tok/ms），悬停里给看
    tps = fold_tps(tok, elapsed * 1000, ttft * 1000)
    if tps is None:
        tps = raw_tps                      # 折算不出来（理论上到不了这）退回老口径
    out = {"tps": tps, "raw_tps": raw_tps, "ms": int(elapsed * 1000), "tok": tok,
           "ttft": int(ttft * 1000), "est": est, "weak": weak}
    if not text and think:
        out["think_only"] = True      # 只吐了思考没吐正文：量的是思考速度，页面要说明
    if cut:
        # 掐断过的读数只代表"那一段"的吞吐，悬停里要说明，别冒充完整测量
        out["cut"] = True
        out["reason"] = cut_why or ("思考/生成超过 %d 秒被掐断，这个数只是前一段的吞吐" % cap)
    if rtok:
        out["rtok"] = rtok                 # usage 明报的思考 token 数
    elif rtok_est:
        out["rtok_est"] = rtok_est         # 估出来的思考 token 数
    return out


def measure_member(member, cfg):
    """先流式（能顺便量首字），不行再退回非流式。"""
    try:
        r = probe_once(member, cfg, True)
        r["mode"] = "流式"
        return r
    except Exception as e1:
        if isinstance(e1, MeasureAbort):
            # 慢，不是坏：不进非流式白等（再发照样超时），也别让外层记健康失败
            return {"err": explain(e1), "kind": "measure", "cut": True}
        kind, _ = classify_exc(e1)
        # 超时/鉴权/额度/模型不存在：再发一次只是白等白花钱。
        # 但 request（400）要重试——最常见的原因是上游不认识 stream_options，
        # 换成非流式往往就通了，这也是保留非流式这条路的原因。
        if kind in ("transient", "auth", "quota", "missing"):
            return {"err": explain(e1), "kind": kind}
        try:
            r = probe_once(member, cfg, False)
            r["mode"] = "非流式"
            return r
        except Exception as e2:
            # 把错误类型带回去：429 要按额度冷却，不能一律当成"其它"
            k2, _ = classify_exc(e2)
            return {"err": explain(e2), "kind": k2}

