"""health：成员健康登记、冷却与恢复。"""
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

# ------------------------------------------------------------ 健康 / 冷却

# 冷却（"冻结"）的默认曲线。页面「运行参数 → 冷却与恢复」能改，
# 也可以在 config.json 里写 cooldown / cooldown_by_member 精细控制。
COOLDOWN_DEFAULT = {
    "quota":     {"base": 15,  "max": 180,  "mult": 2},   # 额度/429：免费池的限流窗口通常很短
    "auth":      {"base": 300, "max": 360,  "mult": 2},   # 401/403：换 key 之前怎么试都没用
    "risk":      {"base": 600, "max": 21600, "mult": 2},  # 风控/封禁：等再久也白搭，要么换家、要么去申诉
    "transient": {"base": 15,  "max": 180,  "mult": 2},   # 网络、5xx
    "missing":   {"base": 60,  "max": 360,  "mult": 2},   # 404：模型下架了或地址多写了一层
    "request":   {"base": 10,  "max": 180,  "mult": 2},   # 400/422：请求本身上游不吃
    "other":     {"base": 15,  "max": 180,  "mult": 2},
}


def cooldown_table(cfg):
    """配置里的 cooldown 合并到默认表上；写错或漏写的字段沿用默认值。"""
    tbl = {k: dict(v) for k, v in COOLDOWN_DEFAULT.items()}
    raw = (cfg or {}).get("cooldown")
    if isinstance(raw, dict):
        for k in tbl:
            v = raw.get(k)
            if isinstance(v, dict):
                for f in ("base", "max", "mult"):
                    x = v.get(f)
                    if isinstance(x, (int, float)) and not isinstance(x, bool) and x > 0:
                        tbl[k][f] = x
    return tbl


def cooldown_wait(cfg, member, kind, fails):
    """
    这次失败要冷却多少秒。

    cooldown_by_member 优先：可以直接写一个秒数（固定冷却），
    也可以写 {base,max,mult} 只覆盖部分参数。没写就按错误类型走 cooldown 表。

    倍数从"达到阈值的第一次冷却"算起：fail_threshold=2 时，连续挂两次
    触发的那次冷却用 base，再往下多挂一次才 ×mult——不然第一次冷却
    就已经翻倍，"起始秒数"这个设置就名存实亡了。
    """
    tbl = cooldown_table(cfg)
    conf = tbl.get(kind) or tbl["other"]
    base, mx, mult = conf["base"], conf["max"], conf["mult"]
    ov = ((cfg or {}).get("cooldown_by_member") or {}).get(member)
    if isinstance(ov, (int, float)) and not isinstance(ov, bool):
        return int(max(1, min(ov, 7 * 86400)))
    if isinstance(ov, dict):
        b, m2, mu = ov.get("base"), ov.get("max"), ov.get("mult")
        if isinstance(b, (int, float)) and not isinstance(b, bool) and b > 0:
            base = b
        if isinstance(m2, (int, float)) and not isinstance(m2, bool) and m2 > 0:
            mx = m2
        if isinstance(mu, (int, float)) and not isinstance(mu, bool) and mu > 0:
            mult = mu
    thr = fail_threshold(cfg)
    # 风控特殊规则：一次命中就冻，绕过 fail_threshold。
    # 风控是平台/账号级别的问题，等再久也不会自己好，必须换家或申诉。
    if kind == "risk":
        n = min(max(0, int(fails) - 1), 6)   # 从 1 开始计
    else:
        n = min(max(0, int(fails) - thr), 6)    # 最多翻 6 次，再多就没意义了
    try:
        wait = base * (mult ** n)
    except OverflowError:
        wait = mx
    return int(max(1, min(wait, mx)))


def fail_threshold(cfg):
    """连续失败几次才真正冷却。2 = 抖一次不算故障，连着两次才冷却。"""
    try:
        t = int((cfg or {}).get("fail_threshold") or 2)
    except Exception:
        t = 2
    return max(1, min(t, 10))


def left_seconds(sec):
    """还剩多少秒，向上取整。还剩 0.4 秒时显示 0，人会以为已经解冻了，
    可实际上 acquire() 还挡着——差这一下就会让人反复点刷新。"""
    return max(0, int(math.ceil(sec)))


# ------------------------------------------------------------ 并发上限（忙 vs 坏）

# 这整套东西只解决一个问题：上游明明没坏，只是「同时跑的人太多」，却被
# 记成故障冷却掉——一个能用的模型被自己的两个会话撞进黑名单。
#
# 判据是「出现错误的那一刻，本机有几个请求正在打它」：
#   inflight >= 2 且错误像是拥挤导致的  → 忙，不记错，必要时降并发上限
#   inflight == 1 且是限流 429          → 别处也在用这把 key，短暂避让，不降上限
#   连续 BUSY_STREAK 次都报忙、中间没成功 → 兜底当真失败，正常冷却
#
# 「像是拥挤导致的」= 429 带 rpm/tpm 字样，或者 (inflight>=2 且 超时/5xx/断流)。
BUSY_STREAK = 3          # 连续几次报忙就改按真失败处理（防真限流被无限重试）
BUSY_AVOID = 4           # inflight==1 收到限流时避让几秒（别处占用，不是我们的锅）
CAP_MAX = 8              # 自学上限的天花板：再往上加没有意义，不如不限
CAP_HEAL_EVERY = 5       # 连续成功几次把上限放宽一格
CAP_MIN = 1

# 这些类别在「多个请求同时在跑」时才可能是拥挤造成的。auth/missing/risk/request
# 跟拥挤没关系，任何时候都是真故障。
BUSY_KINDS = ("transient", "other")

# ---- 降权（demote）：抖动不是故障 ----
# 用户的原话：「不稳定比慢更严重」。所以一次抖动不该记成故障（记了就会冷却、
# 就会换人、就会把错误甩给客户端），只该让它在这一小段时间里排到队尾。
#   demote  —— 降权到期时间。到期前排序靠后，但仍然可以被敲（队尾也是队里）
#   until   —— 顺便歇几秒，让本次请求先去试别人，别原地再撞一次
DEMOTE_AVOID = 5
SOFT_KINDS = ("transient",)   # 只降权的类别；quota/auth/risk/missing 是硬故障，照常冷却

# 但「抖一下」有个前提：它最近跑通过。
# SOFT_KINDS 只降权、不累加 fails，而冷却阈值是靠 fails 攒出来的——所以这类
# 错误永远攒不到阈值，等于没有上限。线上实测：loomy 一个成员被当"抖一下"
# 处理了 82 次，一次都没冷却，直到它偶然回 400（request 类）才停。
# 距离最后一次真跑通超过这么久，就不再当抖动：照样排到队尾，但同时按真失败
# 记账，攒够 fail_threshold 次就按 transient 曲线冷却。
SOFT_STALE = 3600


def demote_seconds(cfg):
    """降权持续多久。0 = 关掉降权，退回「一次失败就记一笔」的老行为。"""
    try:
        n = int((cfg or {}).get("demote_seconds", 60))
    except Exception:
        n = 60
    return max(0, min(n, 600))


def soft_stale(st, now):
    """这个成员是不是已经很久没跑通过了（久到不能再拿「抖一下」解释）。"""
    last = st.get("ok_at") or 0.0
    # ok_at 是内存态，进程重启后为 0：这时「有没有成功过」是未知，按未知=久未跑通
    # 处理。宁可让它在连续失败 fail_threshold 次后冻十几秒（探针会去试、成功即回血），
    # 也不要它无限重试——后者才是没有上限的那个 bug。
    return last <= 0 or (now - last) >= SOFT_STALE


# 「抖一下」还有第二个前提：它不能一直在抖。距离上次失败隔太久（超过窗口）就算
# 中断，重新数；连续软失败攒到 SOFT_STREAK 次，就不再当「真·单次抖动」，按真失败
# 记账。阈值和窗口都能在设置页/config.json 里调（见 soft_fail_streak / soft_streak_window）。
SOFT_STREAK = 3            # 连续几次软失败才按真失败记账（缺省 3，1~10 可调）
SOFT_STREAK_WINDOW = 600   # 软失败间隔超过这个秒数，连续计数归零（缺省 10 分钟）


def soft_fail_streak(cfg):
    """连续软失败几次就不再当「抖一下」。缺省 3：偶尔一次只降权，连着 3 次就记账。"""
    try:
        n = int((cfg or {}).get("soft_fail_streak") or SOFT_STREAK)
    except Exception:
        n = SOFT_STREAK
    return max(1, min(n, 10))


def soft_streak_window(cfg):
    """软失败的「连续」判定窗口（秒）。间隔超过它就重新数，别把几天前的失败连起来。"""
    try:
        w = int((cfg or {}).get("soft_streak_window") or SOFT_STREAK_WINDOW)
    except Exception:
        w = SOFT_STREAK_WINDOW
    return max(30, min(w, 6 * 3600))


# 「等位」：组里暂时没有能接的成员时，只要还有「过一会儿会自己好」的，
# 就一直等到保险丝到点 / 客户端断开，不再按「几轮 × 最多几秒」主动放弃。
#
# 唯一的例外是死局：额度真用尽、key 坏、模型没了、风控封禁、请求本身被上游拒。
# 这些等一万年也一样，组里只剩它们时立刻照实报错，别让客户端陪着干等。
# context（超长）不算死局：裁剪之后还能再试。
HOPELESS_KINDS = ("risk", "auth", "quota", "missing", "request")

# 冷却解冻时间已知，按它等；并发位什么时候空出来不可预知，一秒看一次。
# 节拍也别太稀：保险丝到点、客户端断开都靠这个粒度及时收手。
WAIT_TICK = 1.0

# 愿意为一个「马上解冻、记录干净」的成员多等几秒。组里只剩免费池这种 64 秒必死的
# 名额时，宁可等健康成员解冻，也别见缝就钻——省那几秒换个截断不划算。
HEALTHY_WAIT = 10.0


INLINE_RETRY_MAX = 5      # 抖动时同一成员原地重试的上限（再多就该换人了）
INLINE_RETRY_WAIT = 15    # 每次重试最多歇（秒）：给得太大等于让用户干等


def retry_fits(deadline, wait, next_need, now=None):
    """原地重试的时间闸门：这次重试会不会把「下一个成员开口」的时间挤掉？

    deadline 是整组时限（0/None = 不限），wait 是这次重试要等的秒数，
    next_need 是下一个可试成员开口所需的秒数（0 = 后面没人了）。

    返回 False 表示：再重试下去，花完 wait 之后剩余时间已经不够下一个成员
    开口——那就别重试，直接换人。否则会出现"死掉的上方把预算吃光、下方因
    剩余时间不够被跳过、整组失败"，而本来几秒内就能落到下方。

    没有 deadline、或后面没人了，一律允许（那是最后的希望，让它用完整预算）。
    """
    if not deadline or next_need <= 0:
        return True
    now = time.time() if now is None else now
    return (deadline - now - wait) >= next_need


def inline_retry_policy(cfg, member=None):
    """抖一下时，同一个成员在本轮内先原地重试几次再换人：(次数, 每次间隔秒)。

    次数 0 = 关掉（老行为：抖动一次就降权换人）。这是「额度多用不完、但发抖
    频繁」的线路专用旋钮——多给上方几次机会，撑过去就继续用它，既吃到额度，
    也不用把提示缓存来回炸。

    member（供应商/模型）在 retry_by_member 里单独配过次数时盖掉全局值，
    照样夹在 0..INLINE_RETRY_MAX；间隔秒数不分格，永远跟全局。"""
    def _n(key, lo, hi, dflt):
        try:
            v = float((cfg or {}).get(key, dflt))
        except Exception:
            return float(dflt)
        return max(float(lo), min(v, float(hi)))

    total = int(_n("inline_retry", 0, INLINE_RETRY_MAX, 0))
    if member:
        try:
            own = ((cfg or {}).get("retry_by_member") or {}).get(member)
            if own is not None and not isinstance(own, bool):
                total = int(max(0, min(float(own), float(INLINE_RETRY_MAX))))
        except Exception:
            pass
    return (total, _n("inline_retry_wait", 0, INLINE_RETRY_WAIT, 2))


def affinity_yield(members, warm, snap=None):
    """会话亲和该不该让位给优先级？返回 True = 让位（按配置顺序，别把 warm 提前）。

    规则：配置顺序里排在 warm 前面的成员（「上方」），只要还有一个当前可用
    （不在冷却、不在避让、未被降权），亲和就不该把 warm 提到队首。否则一旦上方
    因偶发错误临时冷却、本会话漂到下方跑通，亲和会被每轮续期、把下方永久钉在
    队首——上方解冻后也轮不到被敲，累计额度的下方被一直消耗（长期不回切）。

    snap 可传入现成的 HEALTH.snapshot()；不传就现取（health 自带锁，别在锁里调）。
    """
    if warm not in members:
        return False
    if snap is None:
        snap = HEALTH.snapshot()
    wi = members.index(warm)
    for m in members[:wi]:
        s = snap.get(m) or {}
        if s.get("left", 0) <= 0 and s.get("demote", 0) <= 0:
            return True
    return False


def order_by_balance(members, cfg=None, group=None, warm=None):
    """均衡负载重排（只在组的 balance 开关打开时由 chat() 调用；关着不走这里，
    原配置顺序一字不动——ADR 0002）。

    四档，档内稳定（并列保持进来时的顺序，即配置顺序，靠前先）：
      0 置顶成员最前——手动指定压过均衡；
      1 本会话亲和钉着的成员（若没被降权）——保缓存、会话内粘住；
      2 其余成员按负载率升序：负载率＝在跑数÷并发上限；cap=0（无限并发）
        按在跑数计（在跑÷1），不特殊优待；
      3 被降权的成员最后——排除出均衡候选，仅当全组只剩它们才轮到。

    只决定先试谁：成员是否真的能用（冷却、并发满）仍由 acquire 硬挡，
    这里不替它把关；满/冷却的成员照样能被排在前面，只是敲不动。
    """
    if not members:
        return list(members)
    pinned = set()
    if group:
        now = time.time()
        with PINS_LOCK:
            p = PINS.get(group)
            if p and p["until"] > now and p["member"] in members:
                pinned.add(p["member"])

    def bucket(m):
        if m in pinned:
            return 0
        if HEALTH.demote_left(m) > 0:
            return 3
        if m == warm:
            return 1
        return 2

    def load(m):
        cap = concur_cap(m, cfg)
        return HEALTH.inflight_of(m) / float(cap if cap > 0 else 1)

    return sorted(members, key=lambda m: (bucket(m), load(m)))


def order_by_demote(members):
    """把刚抖过的成员挪到队尾。稳定的保持原来的顺序（排序要稳，不然
    配置里精心排的顺序每 5 秒就变一次，人根本记不住谁是谁）。"""
    hot, cold = [], []
    for m in members:
        (cold if HEALTH.demote_left(m) > 0 else hot).append(m)
    return hot + cold if cold else list(members)




def busy_error(kind, reason, inflight):
    """这次错误能不能解释成「挤」而不是「坏」。返回 True 就该当忙处理。"""
    if inflight < 1:
        return False
    low = (reason or "").lower()
    throttled = any(w in low for w in ("rpm", "tpm", "per minute", "per-min",
                                       "每分钟", "rate limit", "too many requests"))
    if kind == "quota" and throttled:
        # 429 额度/频率：带限流字样就是「此刻太挤」，不带才是「真没额度」。
        # classify_exc 已经把带 rpm/tpm 的归 transient 了，这里兜剩下没认出来的
        return True
    if kind == "transient" and throttled:
        # 带限流字样的 429（rpm/tpm）本身就是「挤」，哪怕只有自己在跑——
        # 说明同一把 key 在别处也被用了。这时只短暂避让，不降上限。
        return True
    if kind == "transient" and inflight >= 2:
        # 不带限流字样的超时 / 5xx / 断流：只有一个请求在跑就是它自己的毛病，
        # 两个以上同时在跑才有理由怀疑是撞车
        return True
    if kind == "other" and inflight >= 2 and throttled:
        return True
    return False


def concur_cap_manual(member, cfg=None):
    """人写死在 config.json 里的并发上限；没写返回 0。

    手填表跟其他 per-member 表一样由 normalize 翻成 pid 键；调用方传进来的
    串可能是 pid（内部）也可能是显示名（历史链接），两个方向都认。"""
    cfg = cfg if cfg is not None else CONFIG
    from .core import display_member as _disp
    t = (cfg.get("concurrency_by_member") or {})
    ov = t.get(member)
    if ov is None:
        for k, v in t.items():
            if _disp(k) == member:
                ov = v
                break
    if isinstance(ov, (int, float)) and not isinstance(ov, bool):
        try:
            n = int(ov)
        except Exception:
            n = 0
        if n >= 1:
            return n
    return 0


def concur_cap(member, cfg=None):
    """这个成员同时允许几个请求。手填优先，其次自学的，都没有返回 0 表示不限。"""
    n = concur_cap_manual(member, cfg)
    if n:
        return n
    with CONCUR_LOCK:
        learned = CONCUR.get(member)
        if not isinstance(learned, dict):
            # 自学值内部按 pid 记；收到显示名时翻回 pid 再查一遍
            from .config import to_pid_member
            from .core import pid_map
            learned = CONCUR.get(to_pid_member(member, pid_map()))
    if isinstance(learned, dict):
        c = learned.get("cap")
        if isinstance(c, int) and c >= 1:
            return c
    return 0


def save_concur():
    """原子写。学到的值丢了不算事，写坏文件才是事。"""
    with CONCUR_LOCK:
        data = json.dumps(CONCUR, ensure_ascii=False, indent=2) + "\n"
    tmp = None
    try:
        fd, tmp = tempfile.mkstemp(prefix=".concur-", suffix=".tmp",
                                   dir=os.path.dirname(CONCUR_PATH) or ".")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(data)
        json.loads(data)
        os.replace(tmp, CONCUR_PATH)
        tmp = None
    except Exception as e:
        log("并发上限没存下来（不影响使用）：%s" % e)
    finally:
        if tmp and os.path.exists(tmp):
            try:
                os.remove(tmp)
            except Exception:
                pass


def load_concur(mapping=None):
    """启动读回自学值。坏文件当没有——自学的值本来就可以重新学。

    mapping 给定时（升级到 pid 那一轮：名字/模型 → pid/模型）按它把旧键翻成
    新键，免得刚升级就把学到的并发上限全丢。"""
    try:
        with open(CONCUR_PATH, "r", encoding="utf-8") as f:
            d = json.load(f)
    except FileNotFoundError:
        return
    except Exception as e:
        log("concurrency.json 读不出来（%s），自学的并发上限清空，重新学" % e)
        with CONCUR_LOCK:
            CONCUR.clear()      # 说着「清空」就得真清，不然旧值还挂在内存里
        return
    with CONCUR_LOCK:
        CONCUR.clear()
        if isinstance(d, dict):
            for k, v in d.items():
                if not isinstance(k, str) or "/" not in k or not isinstance(v, dict):
                    continue
                if mapping:
                    nm = mapping.get(k)
                    if not nm:
                        continue
                    k = nm
                cap = v.get("cap")
                if not isinstance(cap, int) or isinstance(cap, bool) or cap < 1:
                    continue
                CONCUR[k] = {"cap": min(cap, CAP_MAX), "at": v.get("at") or 0,
                             "ok": v.get("ok") or 0, "why": str(v.get("why") or "")[:120]}


def concur_snapshot(cfg=None):
    """给页面看：每个成员现在允许几个、是谁定的、现在几个在跑。"""
    cfg = cfg if cfg is not None else CONFIG
    out = {}
    with HEALTH.lock:
        live = {m for ms in (cfg.get("chains") or {}).values() for m in ms}
        for m in live:
            st = HEALTH.state.get(m)
            inf = st.get("inflight", 0) if st else 0
            # 手填表可能仍以显示名为键（手改 config 没经过 normalize 的场景），
            # pid 键查不到再按显示名兜一遍，跟 concur_cap_manual 同口径
            cc_tbl = cfg.get("concurrency_by_member") or {}
            ov = cc_tbl.get(m)
            if ov is None:
                from .core import display_member as _d2
                for k, v in cc_tbl.items():
                    if _d2(k) == m:
                        ov = v
                        break
            manual = isinstance(ov, (int, float)) and not isinstance(ov, bool) and int(ov) >= 1
            with CONCUR_LOCK:
                learned = CONCUR.get(m) if isinstance(CONCUR.get(m), dict) else None
            if manual:
                out[m] = {"cap": int(ov), "src": "manual", "inflight": inf}
            elif learned:
                out[m] = {"cap": int(learned["cap"]), "src": "auto", "inflight": inf,
                          "why": learned.get("why") or "",
                          "at": learned.get("at") or 0,
                          "ok": learned.get("ok") or 0}
            else:
                out[m] = {"cap": 0, "src": "none", "inflight": inf}
    # 出口翻译：键翻成显示名（并发自学值内部仍按 pid 记）
    from .core import display_member as _disp
    return {_disp(k): v for k, v in out.items()}


def forget_concur(member=None):
    """忘掉学到的值。member 为空就全忘。返回忘了几个。"""
    with CONCUR_LOCK:
        if member:
            n = 1 if CONCUR.pop(member, None) is not None else 0
        else:
            n = len(CONCUR)
            CONCUR.clear()
    if n:
        save_concur()
    return n


class Health(object):
    def __init__(self):
        self.lock = threading.Lock()
        self.state = {}
        # (member, gen) → 未归还的 force 凭证数。手动测试/测速拿的凭证和自动探针
        # 同代，但不该替探针清 probing——否则 force 失败回来一 release，
        # 探针去重就漏了（同一时刻好几个会话都去探同一个成员）
        self.force_tok = {}

    def _get(self, member):
        st = self.state.get(member)
        if st is None:
            # cooling：这一次失败链是否已经进过冷却。用来区分
            # "记着失败次数但还没到阈值"（不该限流）和"刚从冷却里出来"（只放一个探针）。
            st = {"fails": 0, "until": 0.0, "kind": "", "probing": False,
                  "gen": 0, "last": "", "ok_at": 0.0, "cooling": False,
                  # inflight：此刻本机有几个请求正在打它。判断「忙 vs 坏」的唯一依据。
                  # busy_streak：连续几次报忙。到 BUSY_STREAK 就认输，改成真失败冷却。
                  # demote：降权到期时间。抖动不记故障，只让它排到队尾（见 SOFT_KINDS）
                  # soft_streak / soft_streak_at：连续软失败的次数与上次发生时间。
                  # 攒到 soft_fail_streak 次就不再当「抖一下」，按真失败记账（见 settle）。
                  "inflight": 0, "busy_streak": 0, "demote": 0.0, "demote_why": "",
                  "soft_streak": 0, "soft_streak_at": 0.0}
            self.state[member] = st
        return st

    def _known(self, member):
        """成员还在当前配置里吗。改名保存后，改名前就在飞的请求回来记账，
        会在旧名上重建一条幽灵健康记录（一直挂着没人清）——这种直接不记。"""
        chains = CONFIG.get("chains") or {}
        for g in chains:
            if member in (chains[g] or []):
                return True
        return False

    def acquire(self, member, force=False):
        """
        能不能去试这个成员。返回一个「代际号」当作凭证，返回 None 表示别去。

        为什么要凭证：一个健康期发起的长请求，可能横跨「成员被别的会话打挂 →
        进入冷却 → 冷却到期 → 另一个会话抢到探针」整段。等它回来 release 时，
        无条件把 probing 清掉，就会把别人正在跑的探针标记抹掉，闸门又漏了。
        所以只认自己那一代的凭证。

        force=True 是给页面上手动测试/测速用的：冷却不放人这点对自动调度是对的，
        但人主动点「测试」就是想现在知道它行不行，拦着没意义；测通了直接解冻。
        注意 force 不能推进代际号：冷却到期时自动探针可能正拿着当前代际在飞，
        force 一推进，探针回来凭证对不上，probing 就永远清不掉，闸门从此卡死。
        返回当前代际号当凭证——探针和手动测试同代，谁后回来谁清 probing，无害。

        并发上限（concurrency_by_member / 自学值）在这里挡：到上限返回 None，
        调用方用 block_reason 区分「在冷却」还是「被别人占着」——两者处理不同，
        冷却要等，占着直接换人。
        """
        now = time.time()
        with self.lock:
            if not self._known(member):
                return None
            st = self._get(member)
            if force:
                # 手动测试也不越过并发上限：它已经在满负荷跑了，再塞一个进去
                # 测出来的「不通」是假的（明明是挤的）。满就直接挡回来，页面
                # 提示「它正被占着」，比给个误导性的红叉强。
                cap = concur_cap(member)
                if cap and st.get("inflight", 0) >= cap:
                    return None
                g = st["gen"]
                self.force_tok[(member, g)] = self.force_tok.get((member, g), 0) + 1
                st["inflight"] = st.get("inflight", 0) + 1
                return g
            if st["until"] > now:
                return None
            cap = concur_cap(member)
            if cap and st.get("inflight", 0) >= cap:
                # 到上限不是「坏了」，也不推进任何健康计数——直接换下一个成员。
                # 必须放在 probing 之前：先占探针再被并发挡回去，probing 会永远
                # 挂着（没人 release），闸门从此只放一个探针之后全卡死。
                return None
            if st["cooling"] and st["fails"] > 0:
                if st["probing"]:
                    return None
                st["probing"] = True
                st["gen"] += 1
            st["inflight"] = st.get("inflight", 0) + 1
            return st["gen"]

    def _retire_force(self, member, tok):
        """归还一张 force 凭证。返回 True 表示 tok 是 force 凭证（调用方就别动 probing 了）。"""
        n = self.force_tok.get((member, tok))
        if not n:
            return False
        if n <= 1:
            self.force_tok.pop((member, tok), None)
        else:
            self.force_tok[(member, tok)] = n - 1
        return True

    def release(self, member, tok=None):
        with self.lock:
            # 不在配置里的成员不记账：改名/删除后在飞的请求回来，_get 会在
            # 旧名上重建一条幽灵健康记录（页面状态表挂着没人清）。settle/hold
            # 都有这层守卫，这里不能漏。
            if not self._known(member):
                return
            st = self._get(member)
            # inflight 先减：不管凭证是什么代际都算还了一个名额。clamp 到 0 是
            # 防同一次请求被重复 release —— 多减一次会让「还有几个在跑」偏低，
            # 并发上限就形同虚设。
            st["inflight"] = max(0, st.get("inflight", 0) - 1)
            if tok is not None and self._retire_force(member, tok):
                return
            if tok is None or st["gen"] == tok:
                st["probing"] = False

    def inflight_of(self, member):
        """此刻有几个请求正在打它。acquire 成功但还没 release 的数量。"""
        with self.lock:
            return self._get(member).get("inflight", 0)

    def demote_left(self, member):
        """这个成员还要在队尾待多少秒（抖动降权）。0 = 正常排队。"""
        with self.lock:
            return max(0.0, self._get(member).get("demote", 0.0) - time.time())

    def settle(self, member, ok, kind="", reason="", tok=None, cfg=None, manual=False,
               inflight=None):
        """
        inflight：调用方在 acquire 之后立刻取的「此刻本机有几个请求在跑它」，
        **含自己这一票**。为什么不在这里现数：settle 回来时自己的名额还没
        release，现数也是含自己；但更关键的是要的是「我出发那会儿挤不挤」，
        中途别人走了走了都不该改变这次失败的归因。所以由调用方取一次带回来。
        """
        cfg = cfg if cfg is not None else CONFIG
        now = time.time()
        msg = ""
        with self.lock:
            if not self._known(member):
                return
            if kind == "context":
                # 超长是「请求 vs 模型窗口」的事，不是成员坏了：不记失败不冷却。
                # 换人循环自己会去试别的成员（可能有更大窗口）
                return
            st = self._get(member)
            if tok is not None and self._retire_force(member, tok):
                pass
            elif tok is None or st["gen"] == tok:
                st["probing"] = False
            if ok:
                st["busy_streak"] = 0     # 成功一次就重置「连续报忙」计数
                st["soft_streak"] = 0     # 成功一次也重置「连续软失败」计数（抖几次就好就回血）
                st["demote"] = 0.0        # 跑通一次立刻回原位：降权是可以随时洗掉的
                st["demote_why"] = ""
                learned = self._cap_heal(member, cfg)
                if learned:
                    st["last"] = learned
                if manual:
                    # 人手动点「测试」点通了，就是真通了：冷却直接解除，
                    # 失败计数也清零（自动调度的 heal 策略不掺和进来）。
                    st["ok_at"] = now
                    was_cooling = st["until"] > now or st["cooling"]
                    st.update({"fails": 0, "until": 0.0, "kind": "",
                               "last": "手动测试通过" + ("，冷却已提前解除" if was_cooling else ""),
                               "cooling": False})
                    if was_cooling:
                        msg = "%s 手动测试通过，冷却已提前解除" % member
                    return
                # 记下"最后一次真跑通"的时间：页面据此区分「没测过」和「刚刚可用」，
                # 否则刚启动、一次请求都没发过，也会全绿显示"正常"。
                st["ok_at"] = now
                if (cfg.get("heal_on_success") or "reset") == "reset":
                    # 成功即清零：适合"偶发抖动"的线路，一次成功就完全恢复
                    st["fails"] = 0
                elif st["fails"] > 0:
                    # 降一级：一次成功就把 fails 清零，会让「时好时坏」的成员永远在
                    # 最短冷却和满血之间来回抖，既不升级也不退役。
                    st["fails"] -= 1
                if st["fails"] > 0:
                    st["last"] = "刚成功一次，继续观察（再成功 %d 次才算彻底恢复）" % st["fails"]
                else:
                    st.update({"until": 0.0, "kind": "", "last": "正常", "cooling": False})
                return
            # ---- 忙 vs 坏：错误像是「挤」造成的，就不记错 ----
            # 用调用方出发时看到的 inflight。没传（老调用点）就现数：settle 时
            # 自己这一票还没还，所以要减 1 才是「别人」的数量。
            inf = (st.get("inflight", 0) if inflight is None else max(0, int(inflight)))
            if inflight is None:
                inf = max(0, inf - 1)
            busy_stop = False
            give_up_busy = False      # 连续报忙到上限：认输，按真失败走
            if busy_error(kind, reason, inf):
                st["busy_streak"] = st.get("busy_streak", 0) + 1
                if st["busy_streak"] < BUSY_STREAK:
                    busy_stop = True
                    if inf >= 2:
                        # 有别人同时跑：撞车。降并发上限，让它别再把两个请求同时
                        # 放进这个只能单飞的模型。取「当时并发数 - 1」——两个撞了
                        # 就是 1 个，三个撞了就是 2 个。
                        msg = self._cap_drop(member, max(CAP_MIN, inf - 1), reason, cfg)
                    elif not (st.get("cooling") and st.get("until", 0.0) > now):
                        # 只有自己在跑还是限流：别处也在用这把 key。不降上限，
                        # 只短暂避让，这期间 acquire 会挡着，请求自然换人。
                        # 按最轻的 transient 记（不走冷却倍数表，不会越避让越久）。
                        # 正在硬冷却里时这个「忙」什么都不做：既不能把硬冷却掐短，
                        # 也不能清失败计数——否则连续 quota 失败总被间歇性的限流 429
                        # 打断，四倍退避永远走不到第三档（Item 458）。
                        st["until"] = now + BUSY_AVOID
                        st["cooling"] = False
                        # 失败计数不清零：避让只是排期手段，不是恢复证明；恢复由
                        # 成功时的 heal_on_success 负责。一清零，「连续失败」就永远
                        # 停在阈值那一档，指数退避（四倍翻）再也没机会翻倍
                        # （Item 458：冷却恒 20s 不递增）。
                        if st.get("fails", 0) == 0:
                            st["kind"] = "transient"
                        st["last"] = "别处也在用（限流），先避让 %d 秒：%s" % (
                            BUSY_AVOID, (reason or "")[:80])
                else:
                    # 连续报忙到上限：认输。真限流的模型不能无限重试白烧额度，
                    # 落到下面按真失败正常冷却一次
                    give_up_busy = True
                    st["last"] = "连续 %d 次都说忙，按真失败处理：%s" % (
                        st["busy_streak"], (reason or "")[:80])
            else:
                st["busy_streak"] = 0
            if not busy_stop:
                # ---- 抖一下不记故障，只降权 ----
                # 记成故障的代价是三重的：冷却、换人、把错误甩给客户端。
                # 而一次限流/超时，几秒后大概率就能用。所以这里只留两个记号：
                # 排到队尾（demote）、先歇几秒（until，但 cooling 保持 False，
                # 页面上是黄灯「避让」而不是红灯「冷却」）。
                dsec = demote_seconds(cfg)
                stale = kind in SOFT_KINDS and soft_stale(st, now)
                # 连续软失败计数：一次抖动不记账，但反复 5xx/断流不能无限当"抖一下"。
                # 间隔超过窗口就算中断、重新数；攒到 soft_fail_streak 次就不再当
                # "真·单次抖动"，照常往下按真失败记账（Item 470）。
                soft_repeat = False
                if kind in SOFT_KINDS and dsec > 0 and not give_up_busy:
                    if now - st.get("soft_streak_at", 0.0) > soft_streak_window(cfg):
                        st["soft_streak"] = 0
                    st["soft_streak"] = st.get("soft_streak", 0) + 1
                    st["soft_streak_at"] = now
                    soft_repeat = st["soft_streak"] >= soft_fail_streak(cfg)
                    st["demote"] = now + dsec
                    st["demote_why"] = (reason or "")[:120]
                    if not stale and not soft_repeat:
                        if st["until"] <= now:
                            # 已经在长冷却里的别动它的 until/cooling——那是硬故障
                            # 留下的，改掉会变成"避让 3600 秒"这种自相矛盾的读数
                            st["until"] = now + DEMOTE_AVOID
                            st["cooling"] = False
                            st["kind"] = kind
                            st["last"] = ("刚抖了一下（%s）→ 歇 %d 秒，之后排到队尾；不记故障"
                                          % ((reason or "")[:70], DEMOTE_AVOID))
                        return
                    # 反复软失败 / 久未跑通：仍然只是排到队尾（上面已写 demote），
                    # 但往下按真失败记账——它已经不能用"几秒后就好了"解释，
                    # 再当抖动就是无限重试。
                # 并发风暴：第一个失败已经把 until 推到未来，同一瞬间进来的其他会话
                # 会陆续带回同样的错误。这时候再累加 fails，就等于"N 个并发把 60 秒
                # 冷却撞成半小时"——自己吓自己，还会把本来能用很久的恢复时间拖爆。
                # 所以同一个冷却窗口内只算一次故障。
                #
                # 关键限定：必须是真的「冷却」（cooling=True）才去重。避让/降权也会
                # 写 until，但那是「歇几秒」，不是故障记账。如果拿 until 去挡，
                # 成员刚进 5 秒避让时紧跟着来一个 402 余额不足，就会被这条 return
                # 吞掉——fails 不加、不冷却，坏成员被反复重试。所以只有 cooling
                # 为真时才认「已经在记了」。
                if st["until"] > now and st.get("cooling"):
                    if manual:
                        # 手动测试失败、且本来就在冷却里：冷却维持原样。
                        # 别拿测试报错把原来的冷却原因盖掉——页面徽标的 tooltip
                        # 还指着它解释「为什么在冷却」。
                        return
                    st["last"] = (reason or "")[:120]
                    return
                st["fails"] += 1
                thr = fail_threshold(cfg)
                # 风控不占阈值：一次命中就冻。平台/账号级别的问题不会因为
                # "再试一次"自己变好，多试只会多撞一次风控、把号越搞越黑。
                if kind != "risk" and st["fails"] < thr:
                    # 还没到阈值：只记账、不冷却，下一个请求照常可以试它。
                    # 以前这里是"失败一次立刻冷却"，对偶发抖动的线路太狠了。
                    soft_prefix = "久未跑通，" if stale else (
                        "连续 %d 次软失败，" % st["soft_streak"] if soft_repeat else "")
                    st["last"] = ("%s第 %d 次失败（连续 %d 次才冷却）：%s"
                                  % (soft_prefix, st["fails"], thr, (reason or "")[:80]))
                    return
                wait = cooldown_wait(cfg, member, kind, st["fails"])
                st["until"] = now + wait
                st["cooling"] = True
                st["kind"] = kind or "other"
                st["last"] = (reason or "")[:120]
                soft_suffix = "，久未跑通" if stale else ("，连续软失败" if soft_repeat else "")
                msg = "%s 冷却 %ds（%s，连续第 %d 次失败%s）" % (
                    member, wait, st["kind"], st["fails"], soft_suffix)
        # 日志放到锁外面打。Windows 控制台被鼠标选中（QuickEdit）时 print 会卡住，
        # 卡在锁里等于整个健康表一起停摆，所有请求跟着假死。
        if msg:
            log(msg)
        RUNTIME_STATE_DIRTY.set()

    def hold(self, member, seconds, kind="", reason="", tok=None):
        """上游给了 Retry-After，就照着它来，别自己瞎猜退避曲线。"""
        now = time.time()
        with self.lock:
            if not self._known(member):
                return
            st = self._get(member)
            # 清 probing 要像 settle 一样先认凭证/代际：请求带着旧代际回来
            # 不能把新探针的去重标记抹掉（否则闸门放第二个探针进去）
            if tok is not None and self._retire_force(member, tok):
                pass
            elif tok is None or st["gen"] == tok:
                st["probing"] = False
            st["until"] = now + max(1, min(int(seconds), 6 * 3600))
            st["cooling"] = True
            st["kind"] = kind or st.get("kind") or "other"
            st["last"] = (reason or "")[:120]
            left = int(st["until"] - now)
        log("%s 按上游要求冷却 %ds（Retry-After）" % (member, left))
        RUNTIME_STATE_DIRTY.set()

    def clear_cooldown(self, member):
        """人手动点「取消冷却」：立刻解冻，不经过测试。返回 True 表示原本有冷却记录。

        只清冷却相关字段（until/cooling/fails/kind/last/busy_streak）；
        降权（demote，抖动排队尾）是另一回事，不动；ok_at 留着，页面还能看上次成功。
        probing 不动：正在飞的探针回来照常 settle，凭证代际不受影响。
        """
        with self.lock:
            if not self._known(member):
                return False
            st = self._get(member)
            was = (st.get("until", 0.0) > time.time() or st.get("cooling")
                   or bool(st.get("fails")))
            st["until"] = 0.0
            st["cooling"] = False
            st["fails"] = 0
            st["kind"] = ""
            st["last"] = ""
            st["busy_streak"] = 0
        RUNTIME_STATE_DIRTY.set()
        save_runtime_state()   # 手动动作立即落盘：点完就重启也不丢
        return bool(was)


    def wait_plan(self, members, deadline=None, dead=None):
        """组里还有没有「过一会儿会自己好」的成员？有就返回 (等多久, 说明)。

        这是「等位」的唯一判据：不管是一个成员都还没打出去（全在冷却 / 全被
        并发占满 / 都在探路），还是打出去过全挂，都走它。0 表示没希望，别等了。

        - 冷却中：按解冻时间等。死局（HOPELESS_KINDS）等也不会自己好，不算希望。
        - 没冷却但进不去：并发上限满 / 冷却刚到期别人在探——都会自己好，只是
          不知道什么时候，WAIT_TICK 秒看一次。
        - dead（本轮已经硬失败过的）跳过。
        - 有 deadline（整组时限 / 保险丝）就按剩余时间截断；已经到点返回 0。
        """
        now = time.time()
        soon = None          # 最近的「可能变好」时刻，单位秒
        why = ""
        with self.lock:
            for m in members:
                if dead and m in dead:
                    continue
                st = self._get(m)
                left = st["until"] - now
                if left > 0:
                    if st.get("cooling") and (st.get("kind") or "") in HOPELESS_KINDS:
                        continue
                    if soon is None or left < soon:
                        soon = left
                        why = "最近 %s后解冻" % human_left(left)
                    continue
                if soon is None or WAIT_TICK < soon:
                    soon = WAIT_TICK
                    cap = concur_cap(m)
                    inf = st.get("inflight", 0)
                    if cap and inf >= cap:
                        why = "%s 正忙（%d/%d 在跑），等它的空位" % (m, inf, cap)
                    else:
                        why = "%s 正在恢复，等它一下" % m
        if soon is None:
            return 0.0, ""
        if deadline:
            room = deadline - time.time()
            if room <= 0:
                return 0.0, ""
            soon = min(soon, room)
        return max(0.05, soon), why

    def healthy_thaw(self, members, exclude=None, now=None):
        """组里「马上解冻」且记录干净的成员还要几秒？返回 (left, member)，没有就 (None, "")。

        干净 = 没失败记录（fails 为 0）、类别不是死局。这个判据只看「值不值得为它等」：
        死局等一万年也一样；fails 已经记过的成员说明它自己出过事，拿它当理由让人干等
        就本末倒置了。
        """
        now = time.time() if now is None else now
        best = None
        with self.lock:
            for m in members:
                if exclude and m in exclude:
                    continue
                st = self._get(m)
                left = st["until"] - now
                if left <= 0 or left > HEALTHY_WAIT:
                    continue
                if st.get("fails", 0):
                    continue
                if (st.get("kind") or "") in HOPELESS_KINDS:
                    continue
                if best is None or left < best[0]:
                    best = (left, m)
        return best if best else (None, "")

    def snapshot(self):
        now = time.time()
        with self.lock:
            return {m: {"fails": s["fails"], "left": left_seconds(s["until"] - now),
                        "kind": s["kind"], "last": s["last"],
                        "ok_at": s.get("ok_at", 0.0),
                        "cooling": bool(s.get("cooling")),
                        # avoid：被短暂避让挡着，但这不是故障（同一把 key 在别处被用了）。
                        # 页面必须单独一档黄色——判成"冷却"会夸大，判成"可用"是骗人：
                        # 绿灯亮着，门其实锁着，人就会问"明明还有一个可用，怎么全挂了"
                        "avoid": bool(s["until"] > now and not s.get("cooling")),
                        # demote：排在队尾的剩余秒数（抖动降权）。0 = 正常排队
                        "demote": left_seconds(s.get("demote", 0.0) - now)}
                    for m, s in self.state.items()}

    def soonest(self, members):
        """还要等多久才有成员可用。已经到期的不算，否则会被 0 拉平。"""
        now = time.time()
        with self.lock:
            lefts = [self._get(m)["until"] - now for m in members
                     if self._get(m)["until"] > now]
        return left_seconds(min(lefts)) if lefts else 0

    def block_reason(self, member):
        """acquire 会拒绝的几种情形，各自给人话。空串表示没被挡。"""
        now = time.time()
        with self.lock:
            st = self._get(member)
            if st["until"] > now:
                return "正在冷却，等它解冻再测（还剩 %d 秒）" % left_seconds(st["until"] - now)
            cap = concur_cap(member)
            inf = st.get("inflight", 0)
            if cap and inf >= cap:
                return "它正被占着（%d/%d 在跑），这会儿别测" % (inf, cap)
            if st["cooling"] and st["fails"] > 0 and st["probing"]:
                return "冷却刚到期，另一个请求正在探它，稍后再测"
        return ""

    def busy(self, members):
        """有几个成员正被别的会话「探路」——冷却刚到期，同一时刻只允许一个去试。"""
        now = time.time()
        with self.lock:
            return sum(1 for m in members
                       if self._get(m)["probing"] and self._get(m)["until"] <= now)

    def saturated(self, members):
        """这组成员是不是全被并发上限占满了（一个都挤不进去）。"""
        with self.lock:
            for m in members:
                st = self._get(m)
                cap = concur_cap(m)
                if not cap or st.get("inflight", 0) < cap:
                    return False
            return bool(members)

    def _cap_drop(self, member, cap, reason, cfg=None):
        """
        「撞车了」→ 记一条自学上限，下次别再同时放这么多请求进来。
        手填值不在这里改：人写死多少就是多少，系统只学自己的那一份。
        返回一句日志（锁内调用时 msg 由 settle 统一在锁外打）。
        """
        manual = concur_cap_manual(member, cfg)
        if manual:
            # 人已经写死了，就别偷偷学——否则页面上会出现「手填 4，实际 1」
            # 这种自相矛盾的读数，没人看得懂。
            return ""
        why = (reason or "")[:120]
        with CONCUR_LOCK:
            cur = CONCUR.get(member) or {}
            old = int(cur.get("cap") or 0)
            if old and cap >= old:
                # 不比现在更严就不重写上限，只把「连续成功」计数归零、更新原因。
                CONCUR[member] = {"cap": old, "at": int(time.time()), "ok": 0, "why": why}
                new = old
                msg = ""
            else:
                new = max(CAP_MIN, min(CAP_MAX, int(cap)))
                CONCUR[member] = {"cap": new, "at": int(time.time()), "ok": 0, "why": why}
                msg = ("%s 并发上限再降到 %d（同时有几个在跑撞上了）" % (member, new)
                       if old else
                       "%s 学到并发上限 %d（同时跑两个就报错，以后一个一个来）" % (member, new))
        if new != old or msg:
            save_concur()
        return msg

    def _cap_heal(self, member, cfg=None):
        """
        成功一次就给自学上限加一分，攒够 CAP_HEAL_EVERY 分放宽 1。
        只对自学值生效；到了 CAP_MAX 或已经超过手填值，就把自学值丢掉
        （让手填值接管，页面上也少一条噪音）。
        """
        if concur_cap_manual(member, cfg):
            return ""
        changed = False
        msg = ""
        with CONCUR_LOCK:
            cur = CONCUR.get(member)
            if cur:
                cap = int(cur.get("cap") or 0)
                if cap <= 0:
                    CONCUR.pop(member, None)
                    changed = True
                else:
                    okv = int(cur.get("ok") or 0) + 1
                    if okv < CAP_HEAL_EVERY:
                        cur["ok"] = okv
                    else:
                        new = cap + 1
                        if new >= CAP_MAX:
                            CONCUR.pop(member, None)
                            msg = "%s 连续跑通，并发上限放宽到顶（%d），自学值丢弃" % (member, cap)
                        else:
                            cur.update({"cap": new, "ok": 0, "at": int(time.time())})
                            msg = "%s 连续跑通 %d 次，并发上限放宽到 %d" % (
                                member, CAP_HEAL_EVERY, new)
                        changed = True
        if changed:
            save_concur()
        return msg


HEALTH = Health()


# 「要人动手修」的硬故障。剩下的（transient/request/context/other）都属于
# 「换个成员、或者过一会儿就好」的软故障。
HARD_KINDS = ("auth", "quota", "risk", "missing")


def worst_kind(kinds, last_kind="", strict=False):
    """
    这一轮该跟客户端交代哪句话。

    kinds 是「有投票权的成员的失败类别」——谁有票由调用方决定：
      · 真打过上游（fired>0）→ 传本轮真打出去又失败的那些
      · 一个都没打出去（全在冷却）→ 传全组成员的冷却原因，并开 strict
    以前这里收的是「全体成员」，于是正在长冷却的死成员（余额不足被冻一小时）
    会持续替后面每一次请求发言——哪怕这一轮敲的全是免费模型、只是太挤。
    「明明只是挤，客户端却收到余额不足」的源头就在这。

    strict=True：只有全组异口同声才照实说。两种硬原因混着（一个没钱、一个
    模型没了）本身就说不清该让人干什么，降级成"过几秒再试"更安全。
    """
    if last_kind == "context":
        # 超长不会进健康记录（settle 对 context 直接跳过），冷却成员残留的
        # request 等 kind 会把它压掉——客户端就丢了"该删历史"的信号。
        # 最后失败原因说了算
        return "context"
    pool = {k for k in (kinds or ()) if k}
    if last_kind:
        pool.add(last_kind)
    if not pool:
        return ""
    hard = pool & set(HARD_KINDS)
    soft = pool - hard
    if soft and hard:
        # 一软一硬：客户端该做的是"过几秒再试"，不是"去充值"。
        # 挑最重的说会把客户端直接劝退（实测：看到 insufficient_quota 就不再重试）
        return "transient"
    if strict and len(hard) > 1:
        return "transient"
    for k in KIND_RANK:
        if k in pool:
            return k
    return ""


# ---------------- 运行状态落盘 ----------------
# 存什么：健康表里的冷却/降权（都是「到期的绝对时间戳」）、失败计数、上次成功时间、
# 临时置顶、会话亲和。不存 inflight/probing/gen 这类只在本次进程里有意义的瞬时值。
# 为什么存绝对时间戳：重启时拿当前时间一比就知道还有效没有——今天冻的，明天重启
# 自然解冻，不会把昨天的冷却背到今天。

def save_runtime_state():
    """原子写 runtime_state.json。写坏了不影响运行，下次状态变化还会再写。"""
    now = time.time()
    with HEALTH.lock:
        health = {}
        for m, st in HEALTH.state.items():
            rec = {"until": st.get("until", 0.0), "cooling": bool(st.get("cooling")),
                   "fails": st.get("fails", 0), "kind": st.get("kind", ""),
                   "last": st.get("last", ""), "ok_at": st.get("ok_at", 0.0),
                   "demote": st.get("demote", 0.0),
                   "demote_why": st.get("demote_why", "")}
            if rec["until"] > now or rec["demote"] > now or rec["fails"] or rec["ok_at"]:
                health[m] = rec
    with PINS_LOCK:
        pins = {g: {"member": p.get("member"), "until": p.get("until", 0.0)}
                for g, p in PINS.items() if p.get("until", 0.0) > now}
    with AFFINITY_LOCK:
        affinity = {k: {"member": v.get("member"), "at": v.get("at", 0.0)}
                    for k, v in AFFINITY.items()
                    if now - v.get("at", 0.0) <= AFFINITY_TTL}
    data = json.dumps({"version": 1, "health": health, "pins": pins,
                       "affinity": affinity}, ensure_ascii=False, indent=2) + "\n"
    tmp = None
    try:
        fd, tmp = tempfile.mkstemp(prefix=".runtime-state-", suffix=".tmp",
                                   dir=os.path.dirname(RUNTIME_STATE_PATH) or ".")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(data)
        os.replace(tmp, RUNTIME_STATE_PATH)
        tmp = None
    except Exception as e:
        log("运行状态没存下来（不影响使用）：%s" % e)
    finally:
        if tmp and os.path.exists(tmp):
            try:
                os.remove(tmp)
            except Exception:
                pass


def load_runtime_state(mapping=None):
    """启动读回运行状态。坏文件当没有；已过期的一律丢弃；改名按 mapping 翻键。

    只恢复当前配置里还存在的成员：删掉/改名认不出的成员不重建幽灵记录。
    """
    try:
        with open(RUNTIME_STATE_PATH, "r", encoding="utf-8") as f:
            d = json.load(f)
    except FileNotFoundError:
        return
    except Exception as e:
        log("runtime_state.json 读不出来（%s），本次按没有历史状态启动" % e)
        return
    if not isinstance(d, dict):
        return
    now = time.time()
    live = {m for ms in (CONFIG.get("chains") or {}).values() for m in ms}

    def mapped(k):
        return (mapping or {}).get(k, k)

    n_cool = 0
    with HEALTH.lock:
        for k, rec in (d.get("health") or {}).items():
            if not isinstance(k, str) or not isinstance(rec, dict):
                continue
            m = mapped(k)
            if m not in live:
                continue
            try:
                until = float(rec.get("until") or 0.0)
                demote = float(rec.get("demote") or 0.0)
                ok_at = float(rec.get("ok_at") or 0.0)
                fails = int(rec.get("fails") or 0)
            except (TypeError, ValueError):
                continue
            # 绝对时间戳：停机期间已到期的冷却/降权直接作废
            if until <= now:
                until = 0.0
            if demote <= now:
                demote = 0.0
            st = HEALTH._get(m)
            st["until"] = until
            st["cooling"] = bool(rec.get("cooling"))
            st["fails"] = max(0, fails)
            st["kind"] = str(rec.get("kind") or "")
            st["last"] = str(rec.get("last") or "")
            st["ok_at"] = ok_at
            st["demote"] = demote
            st["demote_why"] = str(rec.get("demote_why") or "")
            if until > now:
                n_cool += 1
    n_pin = 0
    with PINS_LOCK:
        for g, rec in (d.get("pins") or {}).items():
            if not isinstance(rec, dict):
                continue
            try:
                until = float(rec.get("until") or 0.0)
            except (TypeError, ValueError):
                continue
            if until <= now:
                continue
            PINS[g] = {"member": mapped(str(rec.get("member") or "")), "until": until}
            n_pin += 1
    n_aff = 0
    with AFFINITY_LOCK:
        for k, rec in (d.get("affinity") or {}).items():
            if not isinstance(rec, dict):
                continue
            try:
                at = float(rec.get("at") or 0.0)
            except (TypeError, ValueError):
                continue
            if now - at > AFFINITY_TTL:
                continue
            m = mapped(str(rec.get("member") or ""))
            if m not in live:
                continue
            AFFINITY[k] = {"member": m, "at": at}
            n_aff += 1
    if n_cool or n_pin or n_aff:
        log("读回运行状态：%d 条冷却未到期、%d 条置顶、%d 条会话亲和"
            % (n_cool, n_pin, n_aff))


_SAVER_STARTED = False


def state_saver_loop(interval=2.0):
    """后台落盘：谁改了状态谁把 RUNTIME_STATE_DIRTY 置上，这里批量写，
    免得每次请求成功都同步写一次盘。"""
    while True:
        RUNTIME_STATE_DIRTY.wait(interval)
        if RUNTIME_STATE_DIRTY.is_set():
            RUNTIME_STATE_DIRTY.clear()
            save_runtime_state()


def start_state_saver():
    global _SAVER_STARTED
    if _SAVER_STARTED:
        return
    _SAVER_STARTED = True
    t = threading.Thread(target=state_saver_loop, name="runtime-state-saver", daemon=True)
    t.start()
