# -*- coding: utf-8 -*-
"""「久未跑通」不再当抖动：软故障也必须有个上限。

背景：线上实测 loomy 一个成员从 18:25 到 20:32 被真打出去 104 次，其中 82 次是
同一个 502（`模型 … 的可用账号均在限流中`），一次冷却都没有，最后是它偶然回了
一个 400（request 类，走硬故障）才被冻住。根因：SOFT_KINDS 只降权、不累加
fails，而冷却阈值是靠 fails 攒出来的——软故障永远攒不到阈值，等于没有上限。

规则：距离最后一次真跑通超过 SOFT_STALE（1 小时）的成员，软故障照常记账，
攒够 fail_threshold 次就按 transient 曲线冷却；最近跑通过的成员维持原样
（抖一下只降权），这条是「不稳定比慢更严重」那条设计的原样保留。

跑法：python -I 测试_久未跑通冷却.py
"""
import io
import os
import sys
import time

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from router import state                              # noqa: E402
from router.health import Health, SOFT_STALE          # noqa: E402

MEMBERS = ["fake/s%d" % i for i in range(1, 6)]
state.CONFIG.clear()
state.CONFIG.update({"chains": {"g": MEMBERS}, "providers": {}})

# fail_threshold 用出厂默认 2：这份测试盯的是「软故障也要攒得到阈值」。
# soft_fail_streak 抬到 6：第 2 节要验的是「阈值内的抖动只降权」，所以把连续
# 软失败的升级阈值调到比 5 次还高，让 5 次抖动都留在「降权」这一档。
CFG = {"demote_seconds": 60, "fail_threshold": 2, "soft_fail_streak": 6}
h = Health()

fails = []


def check(label, cond, extra=""):
    print(("ok   " if cond else "FAIL ") + label + (("  " + str(extra)) if extra else ""),
          flush=True)
    if not cond:
        fails.append(label)


def settle(member, ok, kind="", reason=""):
    """走一遍 acquire→settle→release，和真实请求同序。冷却中就用 force 那条路
    （手动测试/探针也是这么进去的），否则测不到「冻着还继续撞」的样子。"""
    tok = h.acquire(member)
    if tok is None:
        tok = h.acquire(member, force=True)
    h.settle(member, ok, kind, reason, tok, cfg=CFG, inflight=1)
    h.release(member, tok)


def snap(member):
    return h.snapshot()[member]


print("---- 1. 没有成功记录（重启后正是这个状态）：软故障照样记账 ----")
settle("fake/s1", False, "transient", "HTTP 502 模型可用账号均在限流中")
s = snap("fake/s1")
check("第 1 次就记了失败（老代码这里是 0）", s["fails"] == 1, s["fails"])
check("还没到阈值，不冷却", s["cooling"] is False, s)
check("文案点明「久未跑通」", s["last"].startswith("久未跑通，第 1 次失败"), s["last"])
settle("fake/s1", False, "transient", "HTTP 502 模型可用账号均在限流中")
s = snap("fake/s1")
check("第 2 次进冷却（老代码这里永不冷却）", s["cooling"] is True and s["left"] > 0, s)
check("冻的是最短那一档（15 秒）", 10 <= s["left"] <= 15, s["left"])
check("冷却原因还是 transient，没改成 quota", s["kind"] == "transient", s["kind"])

print("---- 2. 刚跑通过的成员：阈值内的抖动只降权（soft_fail_streak=6） ----")
settle("fake/s2", True)
for _ in range(5):
    settle("fake/s2", False, "transient", "HTTP 429 频率限制")
s = snap("fake/s2")
check("连抖 5 次也不记失败", s["fails"] == 0, s["fails"])
check("连抖 5 次不进冷却", s["cooling"] is False, s)
check("仍然只是短暂避让（黄灯，不是红灯）", s["avoid"] is True, s)
check("挂了降权标记", s["demote"] > 0, s["demote"])

print("---- 3. 门槛就在 1 小时线上 ----")
settle("fake/s3", True)
h.state["fake/s3"]["ok_at"] = time.time() - (SOFT_STALE - 5)
settle("fake/s3", False, "transient", "HTTP 502 抖一下")
check("1 小时零 5 秒前差一点：仍算新鲜", snap("fake/s3")["fails"] == 0,
      snap("fake/s3")["fails"])
h.state["fake/s3"]["ok_at"] = time.time() - (SOFT_STALE + 5)
settle("fake/s3", False, "transient", "HTTP 502 抖一下")
check("越过 1 小时：开始记账", snap("fake/s3")["fails"] == 1, snap("fake/s3")["fails"])

print("---- 4. 冻完还挂：按曲线往上爬，不会又回到无限 ----")
# s1 在冷却里（fails=2、15 秒）。假装冷却到期、探针又撞回同一个 502
h.state["fake/s1"]["until"] = time.time() - 1
settle("fake/s1", False, "transient", "HTTP 502 模型可用账号均在限流中")
s = snap("fake/s1")
check("第 3 次失败：冷却翻到 30 秒", 25 <= s["left"] <= 30, s["left"])

print("---- 5. 探针跑通一次就回血，之后又只降权 ----")
settle("fake/s1", True)
s = snap("fake/s1")
check("成功即清零失败计数", s["fails"] == 0, s["fails"])
check("成功即解除冷却", s["cooling"] is False and s["left"] == 0, s)
settle("fake/s1", False, "transient", "HTTP 502 又抖一下")
check("刚回血就抖：只降权不记账", snap("fake/s1")["fails"] == 0, snap("fake/s1")["fails"])

print()
if fails:
    print("失败 %d 项：" % len(fails))
    for f in fails:
        print("  - " + f)
    sys.exit(1)
print("全部通过")