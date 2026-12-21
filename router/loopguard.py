# -*- coding: utf-8 -*-
"""思考打转防范（Item 518）：认出「同一段思考在原地打转」。

口径（郁酱已拍板，别翻案）：**只认明显重复**——同一思考段原样/近原样连续
重复达阈值才判打转；正常长思考（措辞有变化的推演）绝不碰。

两个落点：
  · 流式侧：`ThinkingLoopDetector` 盯 reasoning_content 流，文本尾部出现
    「同一单元连续重复 k 次（k ≥ 阈值）」即报给调用方去切断；
  · 历史侧：`strip_loop_thinking_from_history` 把脏段（本网关切掉的，
    指纹记档）和别的来历、本身就在「明显打转」的思考段整段剔掉，不递上游，
    断了下一轮打转的饲料。

判据为什么保守：重复单元归一化（去空白）后长 ≥ MIN_UNIT、总重复长 ≥
MIN_RUN、连续次数 ≥ 阈值才动手；近原样只容忍每个单元极少数位置的字
不同（汉明距离 ≤ L//TOL_RATIO，不足 50 字的单元要求逐字相同）。措辞有变化的正常推演凑不齐
「等长且几乎逐字相同」的连续单元，天然碰不到这条线。
"""
import hashlib
import json
import os
import re
import threading
import time

from . import state

# ---- 判据常量（保守起步，阈值可在设置页调，单元尺寸写死防拍脑袋） ----
MIN_UNIT = 32            # 重复单元归一化后最少多少字（短单元太容易撞正常文本）
MAX_UNIT = 600           # 重复单元最多多少字（再长就不像「打转」了）
MIN_RUN = 96             # 重复段总长至少多少字（阈值×单元的下限保护）
WINDOW = 8192            # 检测窗口：只看思考流尾部这么多字
CHECK_EVERY = 128        # 每来这么多新字才扫一次（热路径别每帧都扫）
TOL_RATIO = 50           # 近原样容忍：汉明距离 ≤ max(1, 单元长//TOL_RATIO)
DEFAULT_THRESHOLD = 3    # 同段连续重复几次才算打转（设置页默认值）
THRESHOLD_LO, THRESHOLD_HI = 2, 12
MIN_FP = 16              # 脏段指纹的最少字数（太短没法学指纹）
DIRTY_KEEP = 256         # 脏段指纹最多留多少条（按时间留最新）

# 客户端文案口径：切断原因里带「思考陷入」字样，clean_reason 会把它归一化成
# REASONING_LOOP_TEXT 那句人话（core.py 的死循环特判），不透任何上游原文。
LOOP_CUT_REASON = "思考陷入死循环，网关已切断"
MANUAL_CUT_TEXT = "这次调用被手动切断（设置页操作），本轮没有完成"

_WS = re.compile(r"\s+")


def _norm(text):
    return _WS.sub("", text or "")


def _blocks_close(run, unit, k, L):
    """尾部 kL 字切成 k 块，除第一块外每块与第一块「近原样」吗。
    逐字相同直接过；不同则允许 ≤ L//TOL_RATIO 个位置不一样（短单元 0 容忍，
    防「第1步…第2步…」这类编号样板被当成近原样重复）。"""
    tol = L // TOL_RATIO
    for i in range(1, k):
        blk = run[i * L:(i + 1) * L]
        if blk == unit:
            continue
        d = 0
        for a, b in zip(blk, unit):
            if a != b:
                d += 1
                if d > tol:
                    break
        if d > tol:
            return False
    return True


def _min_period(s):
    """字符串的最小周期长（整个串是某个长度为 p 的片段的整数次重复）。
    平凡情形返回 len(s) 本身。用来排除「单字刷屏」这类假重复：
    「思」×2718 在 L=32 下也能凑出 32 字的同块，但它的最小周期是 1，
    不是真的一段话在打转。"""
    n = len(s)
    for p in range(1, n // 2 + 1):
        if n % p == 0 and s[:p] * (n // p) == s:
            return p
    return n


def tail_loop_unit(tail_norm, threshold=DEFAULT_THRESHOLD):
    """文本的尾部是不是「某单元连续重复 threshold 次」。

    入参可以是原始文本（内部会去空白归一化）。返回 (单元, 次数) 或 None。
    只查 k=threshold：尾部若有 ≥threshold 次重复，取最后 threshold 次必然命中。
    """
    try:
        k = int(threshold)
    except (TypeError, ValueError):
        k = DEFAULT_THRESHOLD
    k = k if THRESHOLD_LO <= k <= THRESHOLD_HI else DEFAULT_THRESHOLD
    tail_norm = _norm(tail_norm)
    n = len(tail_norm)
    lmax = min(MAX_UNIT, n // k)
    for L in range(MIN_UNIT, lmax + 1):
        kL = k * L
        if kL < MIN_RUN:
            continue
        run = tail_norm[-kL:]
        unit = run[:L]
        if _blocks_close(run, unit, k, L):
            # 单元本身得是一段真话（最小周期 ≥ MIN_UNIT），不是单字/短词的
            # 无脑循环凑出来的同块——「只认明显重复」的口径在这里落第二道闸。
            if _min_period(unit) < MIN_UNIT:
                continue
            return unit, k
    return None


class ThinkingLoopDetector:
    """流式思考打转探测器：一次尝试一份，feed() 命中口径即返回 True。

    只喂思考流（reasoning_content），正文永远不进这里——切的是打转的思考，
    不是正常回答。命中后调用方负责断上游、标脏、按对齐结论重试/换人。"""

    def __init__(self, threshold=None):
        try:
            thr = int(threshold)
        except (TypeError, ValueError):
            thr = DEFAULT_THRESHOLD
        self.threshold = (thr if THRESHOLD_LO <= thr <= THRESHOLD_HI
                          else DEFAULT_THRESHOLD)
        self.parts = []      # 思考碎片（拼接后才是全文）
        self._new = 0        # 距上次扫描累计的新字数
        self.fired = False   # 命中过就定格，不再重复报
        self.unit = ""       # 命中时的重复单元（诊断用）

    def feed(self, text):
        if not text or self.fired:
            return False
        self.parts.append(text)
        self._new += len(text)
        if self._new < CHECK_EVERY:
            return False
        self._new = 0
        return self._scan()

    def _scan(self):
        text = "".join(self.parts)
        if len(text) > WINDOW * 2:
            # 判定只看尾部窗口，缓冲太肥就裁掉前面——长思考不白占内存
            text = text[-WINDOW:]
            self.parts = [text]
        tail = text[-WINDOW:]
        norm = _norm(tail)
        if len(norm) < MIN_RUN:
            return False
        hit = tail_loop_unit(norm, self.threshold)
        if hit:
            self.fired = True
            self.unit = hit[0]
            return True
        return False


def looks_looping_text(text, threshold=DEFAULT_THRESHOLD):
    """整段思考是不是「明显打转」（尾部为同一单元连续重复达阈值）。
    历史侧剔「非本网关切掉的打转段」用。返回 (是否打转, 一句判据)。"""
    if not isinstance(text, str):
        return False, ""
    norm = _norm(text)
    if len(norm) < MIN_RUN:
        return False, ""
    # 尾部容一点杂字：历史段可能在打转之后还带尾巴（切断残留/收尾字），
    # 最多去掉 MIN_UNIT 个字再试——重复段本体必须在尾部附近。
    hit = None
    for slack in range(0, MIN_UNIT + 1):
        seg = norm[:len(norm) - slack] if slack else norm
        hit = tail_loop_unit(seg, threshold)
        if hit:
            break
    if not hit:
        return False, ""
    unit, k = hit
    return True, "同一段思考连续重复 %d 次（每次约 %d 字）" % (k, len(unit))


# ------------------------------------------------------------ 脏段指纹档
# 被切断那轮的思考在这里记指纹（归一化后 sha256）。之后客户端把历史带回来，
# 命中指纹的 assistant 思考字段整段不递上游——切掉的思考不再是下一轮打转的饲料。
# 落盘在 runtime/loop_dirty.json，重启不丢；只留最新 DIRTY_KEEP 条。
_DIRTY_LOCK = threading.Lock()
_DIRTY = {}
_DIRTY_LOADED = False


def _dirty_path():
    return os.path.join(state.RUNTIME_DIR, "loop_dirty.json")


def _fingerprint(text):
    n = _norm(text)
    if len(n) < MIN_FP:
        return ""
    return hashlib.sha256(n.encode("utf-8")).hexdigest()


def _load_dirty():
    global _DIRTY_LOADED
    if _DIRTY_LOADED:
        return
    _DIRTY_LOADED = True
    try:
        with open(_dirty_path(), encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict):
            for fp, info in list(data.items())[-DIRTY_KEEP:]:
                _DIRTY[fp] = info if isinstance(info, dict) else {"ts": 0, "member": ""}
    except Exception:
        pass


def _save_dirty():
    try:
        items = sorted(_DIRTY.items(),
                       key=lambda kv: (kv[1] or {}).get("ts") or 0)[-DIRTY_KEEP:]
        tmp = _dirty_path() + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(dict(items), fh, ensure_ascii=False)
        os.replace(tmp, _dirty_path())
    except Exception:
        pass


def mark_dirty(text, member=""):
    """给被切断的思考段记指纹。返回是否记上了（太短记不上）。"""
    fp = _fingerprint(text)
    if not fp:
        return False
    _load_dirty()
    with _DIRTY_LOCK:
        _DIRTY[fp] = {"ts": int(time.time()), "member": member or ""}
        if len(_DIRTY) > DIRTY_KEEP:
            old = sorted(_DIRTY, key=lambda f: (_DIRTY[f] or {}).get("ts") or 0)
            for fp0 in old[:len(_DIRTY) - DIRTY_KEEP]:
                _DIRTY.pop(fp0, None)
        _save_dirty()
    return True


def is_dirty_text(text):
    fp = _fingerprint(text)
    if not fp:
        return False
    _load_dirty()
    with _DIRTY_LOCK:
        return fp in _DIRTY


def _thinking_of(m):
    t = m.get("reasoning_content")
    if t is None:
        t = m.get("reasoning")
    if isinstance(t, list):
        t = "".join(b.get("text", "") for b in t if isinstance(b, dict))
    return t if isinstance(t, str) else ""


def strip_loop_thinking_from_history(body, threshold=DEFAULT_THRESHOLD):
    """请求侧入口清洗（历史侧，标记+口径双保险）：打转的思考整段不递上游。

    只认 assistant 消息的 reasoning_content/reasoning 字段（形状规范化之后
    要回传的思考都在这些键里；content 里混的思考标签由 strip_reasoning_from_history
    负责剥，这里不碰）。两条判据：
      1. 脏段：本网关切掉的思考（指纹在档）→ 整段剔掉；
      2. 口径段：别的来历、本身就在「明显打转」的思考段 → 同样整段剔掉。
    返回 (剔掉的脏段数, 剔掉的口径打转段数)；正常思考一段不动。"""
    removed_dirty = removed_loop = 0
    try:
        msgs = body.get("messages") if isinstance(body, dict) else None
        if not isinstance(msgs, list):
            return 0, 0
        for m in msgs:
            if not isinstance(m, dict) or m.get("role") != "assistant":
                continue
            t = _thinking_of(m)
            if not t:
                continue
            if is_dirty_text(t):
                removed_dirty += 1
            elif looks_looping_text(t, threshold)[0]:
                removed_loop += 1
            else:
                continue
            m.pop("reasoning_content", None)
            m.pop("reasoning", None)
    except Exception:
        pass
    return removed_dirty, removed_loop
