# -*- coding: utf-8 -*-
"""Item 470：持续/反复的软失败（5xx/transient）要能升级为真失败并进冷却。

旧逻辑：soft_kinds 只写 demote/until/cooling=False，从不累加 fails，所以反复 5xx
永远攒不到 fail_threshold、永不冷却，被无限当「抖一下」。唯一让软失败记账的是
soft_stale（距上次成功超 1 小时）——一个 1 小时内跑通过、但此后持续 502 的成员
正好绕过这条，无限重试。

新逻辑：给每个成员记「连续软失败」计数（间隔超过 soft_streak_window 归零，成功
清零）。连续攒到 soft_fail_streak（缺省 3）次，就不再当「真·单次抖动」，照常
按真失败记账、进冷却。真·单次抖动（一次）仍然只降权、不记故障、不冷却。

跑法：python -I 测试_软失败升级冷却.py
"""
import io
import os
import sys
import time

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from router import state                                  # noqa: E402
from router.health import Health, soft_fail_streak, soft_streak_window  # noqa: E402

MEMBERS = ["fake/n%d" % i for i in range(1, 12)]
state.CONFIG.clear()
state.CONFIG.update({"chains": {"g": MEMBERS}, "providers": {}})

CFG = {"demote_seconds": 60}      # 其余走缺省：fail_threshold=2、soft_fail_streak=3
h = Health()

fails = []


def check(label, cond, extra=""):
    print(("ok   " if cond else "FAIL ") + label + (("  " + str(extra)) if extra else ""),
          flush=True)
    if not cond:
        fails.append(label)


def settle(member, ok, kind="", reason="", cfg=CFG):
    """走一遍 acquire→settle→release，和真实请求同序。"""
    tok = h.acquire(member)
    if tok is None:
        tok = h.acquire(member, force=True)
    h.settle(member, ok, kind, reason, tok, cfg=cfg, inflight=1)
    h.release(member, tok)


def snap(member):
    return h.snapshot()[member]

print("---- 0. 缺省值：阈值 3 次、窗口 600 秒 ----")
check("soft_fail_streak 缺省 = 3", soft_fail_streak({}) == 3, soft_fail_streak({}))
check("soft_streak_window 缺省 = 600", soft_streak_window({}) == 600, soft_streak_window({}))
check("阈值可配置", soft_fail_streak({"soft_fail_streak": 5}) == 5,
      soft_fail_streak({"soft_fail_streak": 5}))

print("---- 1. 真·单次抖动：只降权，不记账、不冷却 ----")
settle("fake/n1", True)
settle("fake/n1", False, "transient", "HTTP 502 抖一下")
s = snap("fake/n1")
check("1 次 502 不记失败", s["fails"] == 0, s["fails"])
check("1 次 502 不进冷却（黄灯避让不算冷却）", s["cooling"] is False, s)
check("只短暂避让（黄灯）", s["avoid"] is True, (s["avoid"], s["left"]))
check("文案仍是「抖一下」", "刚抖了一下" in s["last"], s["last"])

print("---- 2. 连续 N 次 502：到阈值升级为真失败，再攒到 fail_threshold 进冷却 ----")
# n2 也先跑通过，但它是「新鲜」成员，靠连续计数触发升级（不是 soft_stale）
settle("fake/n2", True)
for _ in range(2):
    settle("fake/n2", False, "transient", "HTTP 502 上游挂了")
s = snap("fake/n2")
check("前 2 次仍只降权（没到阈值 3）", s["fails"] == 0 and s["cooling"] is False,
      (s["fails"], s["cooling"]))
settle("fake/n2", False, "transient", "HTTP 502 上游挂了")   # 第 3 次，到阈值
s = snap("fake/n2")
check("第 3 次升级为真失败记账", s["fails"] == 1, s["fails"])
check("升级后文案不再叫「抖一下」", "刚抖了一下" not in s["last"] and "软失败" in s["last"],
      s["last"])
check("第 1 次记账还没到冷却阈值，不冷却", s["cooling"] is False, s)
settle("fake/n2", False, "transient", "HTTP 502 上游挂了")   # 第 4 次，fails 到 2
s = snap("fake/n2")
check("再攒到 fail_threshold，进冷却", s["cooling"] is True and s["left"] > 0,
      (s["cooling"], s["left"]))
check("冷却原因仍是 transient", s["kind"] == "transient", s["kind"])

print("---- 3. 阈值可配：调高到 5 次 ----")
CFG5 = {"demote_seconds": 60, "soft_fail_streak": 5}
settle("fake/n3", True)
for _ in range(4):
    settle("fake/n3", False, "transient", "HTTP 503 抖一下", cfg=CFG5)
s = snap("fake/n3")
check("4 次（<5）仍只降权", s["fails"] == 0 and s["cooling"] is False,
      (s["fails"], s["cooling"]))
settle("fake/n3", False, "transient", "HTTP 503 抖一下", cfg=CFG5)
check("第 5 次升级记账", snap("fake/n3")["fails"] == 1, snap("fake/n3")["fails"])

print("---- 4. 连续窗口：隔太久，连续计数归零，不误伤 ----")
CFGW = {"demote_seconds": 60, "soft_fail_streak": 3, "soft_streak_window": 60}
settle("fake/n4", True)
settle("fake/n4", False, "transient", "HTTP 502 抖一下", cfg=CFGW)
settle("fake/n4", False, "transient", "HTTP 502 抖一下", cfg=CFGW)
# 假装隔了 100 秒（超过窗口），再来一次：应重新从 1 数，不升级
h.state["fake/n4"]["soft_streak_at"] = time.time() - 100
settle("fake/n4", False, "transient", "HTTP 502 抖一下", cfg=CFGW)
s = snap("fake/n4")
check("窗口过期后重新计数，未升级", s["fails"] == 0 and s["cooling"] is False,
      (s["fails"], s["cooling"]))
check("文案又回到「抖一下」", "刚抖了一下" in s["last"], s["last"])

print("---- 5. 成功一次就清零连续计数 ----")
settle("fake/n5", True)
for _ in range(2):
    settle("fake/n5", False, "transient", "HTTP 502 抖一下")
settle("fake/n5", True)                               # 成功清零
for _ in range(2):
    settle("fake/n5", False, "transient", "HTTP 502 抖一下")
s = snap("fake/n5")
check("成功后再抖 2 次仍不升级", s["fails"] == 0 and s["cooling"] is False,
      (s["fails"], s["cooling"]))

print("---- 6. 不伤 Item 458：硬冷却不被间歇性 429 打断 ----")
# 先跑通（新鲜成员），再让它吃一次硬故障（402 额度不足）进硬冷却，然后塞一次软抖动。
# fail_threshold=1：一次硬故障就冻，这样才谈得上「硬冷却被软抖动打断」。
CFG1 = {"demote_seconds": 60, "fail_threshold": 1}
settle("fake/n6", True)
settle("fake/n6", False, "quota", "HTTP 402 余额不足", cfg=CFG1)
hard_until = h.state["fake/n6"]["until"]
hard_fails = h.state["fake/n6"]["fails"]
settle("fake/n6", False, "transient", "HTTP 429 频率限制")
s = snap("fake/n6")
check("硬冷却维持原样", s["cooling"] is True and h.state["fake/n6"]["until"] == hard_until,
      (s["cooling"], h.state["fake/n6"]["until"], hard_until))
check("硬故障计数没被软抖动清掉", s["fails"] == hard_fails and s["fails"] >= 1,
      (s["fails"], hard_fails))
check("冷却原因仍是 quota", s["kind"] == "quota", s["kind"])

print()
print("失败 %d 项" % len(fails))
sys.exit(1 if fails else 0)