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
    "quota":     {"base": 60,  "max": 3600, "mult": 2},   # 额度/429
    "auth":      {"base": 300, "max": 3600, "mult": 2},   # 401/403
    "transient": {"base": 15,  "max": 300,  "mult": 2},   # 网络、5xx
    "missing":   {"base": 60,  "max": 3600, "mult": 2},   # 404：模型下架了或地址多写了一层
    "request":   {"base": 10,  "max": 300,  "mult": 2},   # 400/422：请求本身上游不吃
    "other":     {"base": 30,  "max": 600,  "mult": 2},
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
    n = min(max(0, int(fails) - thr), 6)    # 最多翻 6 次，再多就没意义了
    try:
        wait = base * (mult ** n)
    except OverflowError:
        wait = mx
    return int(max(1, min(wait, mx)))


def fail_threshold(cfg):
    """连续失败几次才真正冷却。1 = 失败一次就冷却（旧行为）。"""
    try:
        t = int((cfg or {}).get("fail_threshold") or 1)
    except Exception:
        t = 1
    return max(1, min(t, 10))


def left_seconds(sec):
    """还剩多少秒，向上取整。还剩 0.4 秒时显示 0，人会以为已经解冻了，
    可实际上 acquire() 还挡着——差这一下就会让人反复点刷新。"""
    return max(0, int(math.ceil(sec)))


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
                  "gen": 0, "last": "", "ok_at": 0.0, "cooling": False}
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
        """
        now = time.time()
        with self.lock:
            if not self._known(member):
                return None
            st = self._get(member)
            if force:
                g = st["gen"]
                self.force_tok[(member, g)] = self.force_tok.get((member, g), 0) + 1
                return g
            if st["until"] > now:
                return None
            if st["cooling"] and st["fails"] > 0:
                if st["probing"]:
                    return None
                st["probing"] = True
                st["gen"] += 1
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
            if tok is not None and self._retire_force(member, tok):
                return
            if tok is None or st["gen"] == tok:
                st["probing"] = False

    def settle(self, member, ok, kind="", reason="", tok=None, cfg=None, manual=False):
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
                if (cfg.get("heal_on_success") or "step") == "reset":
                    # 成功即清零：适合"偶发抖动"的线路，一次成功就完全恢复
                    st["fails"] = 0
                elif st["fails"] > 0:
                    # 降一级：一次成功就把 fails 清零，会让「时好时坏」的成员永远在
                    # 最短冷却和满血之间来回抖，既不升级也不退役。
                    st["fails"] -= 1
                if st["fails"] > 0:
                    st["last"] = "刚成功一次，继续观察（再成功 %d 次恢复满血）" % st["fails"]
                else:
                    st.update({"until": 0.0, "kind": "", "last": "正常", "cooling": False})
                return
            # 并发风暴：第一个失败已经把 until 推到未来，同一瞬间进来的其他会话
            # 会陆续带回同样的错误。这时候再累加 fails，就等于"N 个并发把 60 秒
            # 冷却撞成半小时"——自己吓自己，还会把本来能用很久的恢复时间拖爆。
            # 所以同一个冷却窗口内只算一次故障。
            if st["until"] > now:
                if manual:
                    # 手动测试失败、且本来就在冷却里：冷却维持原样。
                    # 别拿测试报错把原来的冷却原因盖掉——页面徽标的 tooltip
                    # 还指着它解释「为什么在冷却」。
                    return
                st["last"] = (reason or "")[:120]
                return
            st["fails"] += 1
            thr = fail_threshold(cfg)
            if st["fails"] < thr:
                # 还没到阈值：只记账、不冷却，下一个请求照常可以试它。
                # 以前这里是"失败一次立刻冷却"，对偶发抖动的线路太狠了。
                st["last"] = ("第 %d 次失败（连续 %d 次才冷却）：%s"
                              % (st["fails"], thr, (reason or "")[:80]))
                return
            wait = cooldown_wait(cfg, member, kind, st["fails"])
            st["until"] = now + wait
            st["cooling"] = True
            st["kind"] = kind or "other"
            st["last"] = (reason or "")[:120]
            msg = "%s 冷却 %ds（%s，连续第 %d 次失败）" % (member, wait, st["kind"], st["fails"])
        # 日志放到锁外面打。Windows 控制台被鼠标选中（QuickEdit）时 print 会卡住，
        # 卡在锁里等于整个健康表一起停摆，所有请求跟着假死。
        if msg:
            log(msg)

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

    def snapshot(self):
        now = time.time()
        with self.lock:
            return {m: {"fails": s["fails"], "left": left_seconds(s["until"] - now),
                        "kind": s["kind"], "last": s["last"],
                        "ok_at": s.get("ok_at", 0.0),
                        "cooling": bool(s.get("cooling"))}
                    for m, s in self.state.items()}

    def soonest(self, members):
        """还要等多久才有成员可用。已经到期的不算，否则会被 0 拉平。"""
        now = time.time()
        with self.lock:
            lefts = [self._get(m)["until"] - now for m in members
                     if self._get(m)["until"] > now]
        return left_seconds(min(lefts)) if lefts else 0

    def block_reason(self, member):
        """acquire 会拒绝的两种情形，各自给人话。空串表示没被挡。"""
        now = time.time()
        with self.lock:
            st = self._get(member)
            if st["until"] > now:
                return "正在冷却，等它解冻再测（还剩 %d 秒）" % left_seconds(st["until"] - now)
            if st["cooling"] and st["fails"] > 0 and st["probing"]:
                return "冷却刚到期，另一个请求正在探它，稍后再测"
        return ""

    def busy(self, members):
        """有几个成员正被别的会话「探路」——冷却刚到期，同一时刻只允许一个去试。"""
        now = time.time()
        with self.lock:
            return sum(1 for m in members
                       if self._get(m)["probing"] and self._get(m)["until"] <= now)


HEALTH = Health()


def worst_kind(members, last_kind=""):
    """
    把"这一轮打出去的"和"正在冷却的"原因合起来看。
    只看 last_kind 会漏掉冷却中的成员：先试 A（连不上）→ B 在冷却被跳过 →
    明明 B 是额度用尽，客户端却收到 503 "服务器错误"，于是立刻重试，
    把额度耗尽的组当成临时故障空打。
    """
    if last_kind == "context":
        # 超长不会进健康记录（settle 对 context 直接跳过），冷却成员残留的
        # request 等 kind 会把它压掉——客户端就丢了"该删历史"的信号。
        # 最后失败原因说了算
        return "context"
    snap = HEALTH.snapshot()
    kinds = set()
    if last_kind:
        kinds.add(last_kind)
    for m in members:
        k = (snap.get(m) or {}).get("kind") or ""
        if k:
            kinds.add(k)
    for k in KIND_RANK:
        if k in kinds:
            return k
    return ""
