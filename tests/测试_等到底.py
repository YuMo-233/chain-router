"""冒烟：组内「等位」——只要还有会自己恢复的成员就等，不再按轮数/秒数主动放弃。

背景：以前「全在冷却」直接 503、「并发已满」最多等 20 秒一次、打出去全挂后
10 轮 × 90 秒；免费池一抖，请求全在还有救的时候被判死。现在合并成一套：
软冷却按解冻时间等、并发满/探路按 1 秒轮询、死局（额度真尽/key 坏/模型没了/
风控/请求被拒）不等照实报错。上限只有整组时限（保险丝）和客户端断开。

这个文件盯三件事：
  1. HEALTH.wait_plan 的四种情形（软冷却 / 并发满 / 死局 / deadline 截断）
  2. 保险丝默认 1800、上限 86400（normalize 与 config_from_ui 一致）
  3. 旧旋钮彻底退休（配置里不再有 retry_rounds/retry_wait/retry_wait_mode，
     页面也没有对应控件）

跑法：python -I 测试_等到底.py
"""
import io
import os
import re
import sys
import time

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from router import state                                          # noqa: E402
from router.config import DEFAULTS, config_from_ui, normalize     # noqa: E402
from router.core import NO_RETRY_KINDS                            # noqa: E402
from router.health import (HEALTH, HOPELESS_KINDS, WAIT_TICK)     # noqa: E402

fails = []


def check(label, cond, extra=""):
    print(("ok   " if cond else "FAIL ") + label + (("  " + str(extra)) if extra else ""),
          flush=True)
    if not cond:
        fails.append(label)


state.CONFIG.clear()
state.CONFIG.update({"chains": {"g": ["fake/a", "fake/b"]}, "providers": {}})
state.CONCUR.clear()


def reset(*members):
    """把成员恢复成「健康、没在冷却、没人占」。"""
    with HEALTH.lock:
        for m in members:
            HEALTH._get(m).update({"fails": 0, "until": 0.0, "kind": "", "probing": False,
                                   "cooling": False, "inflight": 0, "demote": 0.0,
                                   "busy_streak": 0})


def set_state(member, **kw):
    with HEALTH.lock:
        HEALTH._get(member).update(kw)


print("---- 死局清单与硬故障口径一致 ----")
check("HOPELESS_KINDS 就是 NO_RETRY_KINDS", tuple(HOPELESS_KINDS) == tuple(NO_RETRY_KINDS),
      (HOPELESS_KINDS, NO_RETRY_KINDS))
check("context 不算死局（裁剪后还能再试）", "context" not in HOPELESS_KINDS)

print("---- wait_plan：软冷却按解冻时间等 ----")
reset("fake/a", "fake/b")
set_state("fake/a", until=time.time() + 170, cooling=True, kind="transient")
w, why = HEALTH.wait_plan(["fake/a"])
check("170 秒的软冷却会等", 160 <= w <= 171 and "解冻" in why, (round(w), why))
set_state("fake/a", until=time.time() + 1800, cooling=True, kind="transient")
w_long, _ = HEALTH.wait_plan(["fake/a"])
check("1800 秒的软冷却照样等（不再有 180 秒单轮上限）", w_long > 1000, round(w_long))

print("---- wait_plan：死局不等，混着就等软的那个 ----")
set_state("fake/a", until=time.time() + 60, cooling=True, kind="quota")
w_dead, _ = HEALTH.wait_plan(["fake/a"])
check("额度用尽（死局）不等", w_dead == 0, w_dead)
set_state("fake/b", until=time.time() + 5, cooling=True, kind="transient")
w_mix, why_mix = HEALTH.wait_plan(["fake/a", "fake/b"])
check("死局 + 软冷却混着 → 等软的那个", 4 <= w_mix <= 6 and "解冻" in why_mix,
      (round(w_mix), why_mix))

print("---- wait_plan：并发满 / 探路按 1 秒轮询 ----")
reset("fake/a", "fake/b")
state.CONFIG["concurrency_by_member"] = {"fake/a": 2}
set_state("fake/a", inflight=2)
w_busy, why_busy = HEALTH.wait_plan(["fake/a"])
check("并发已满 → 等一个节拍（%g 秒）" % WAIT_TICK, w_busy == WAIT_TICK, w_busy)
check("说明里点出是并发满", "在跑" in why_busy, why_busy)
reset("fake/a")
set_state("fake/a", cooling=True, fails=3, probing=True)   # 冷却刚到期，别人在探
w_probe, why_probe = HEALTH.wait_plan(["fake/a"])
check("别人正在探 → 也等一个节拍", w_probe == WAIT_TICK, w_probe)
check("说明里点出是在恢复", "恢复" in why_probe, why_probe)
state.CONFIG.pop("concurrency_by_member", None)

print("---- wait_plan：dead 跳过、deadline 截断 ----")
reset("fake/a", "fake/b")
set_state("fake/a", until=time.time() + 30, cooling=True, kind="transient")
check("本轮已硬失败的成员跳过", HEALTH.wait_plan(["fake/a"], None, {"fake/a": "quota"})[0] == 0)
w_cut, _ = HEALTH.wait_plan(["fake/a"], time.time() + 5)
check("整组只剩 5 秒 → 只等 5 秒", 4 <= w_cut <= 5.5, round(w_cut))
check("整组时限已过 → 不等", HEALTH.wait_plan(["fake/a"], time.time() - 1)[0] == 0)

print("---- 保险丝：默认 1800，上限 86400 ----")
check("DEFAULTS 默认 1800", DEFAULTS.get("chain_fuse") == 1800, DEFAULTS.get("chain_fuse"))
base = {"providers": {"p": {"base": "http://x", "key": "k"}},
        "chains": {"g": ["p/m"]}, "default_chain": "g"}


def norm(**kw):
    d = dict(base)
    d.update(kw)
    return normalize(d)[0]


check("缺省补齐 1800", norm().get("chain_fuse") == 1800, norm().get("chain_fuse"))
check("999999 夹到 86400", norm(chain_fuse=999999).get("chain_fuse") == 86400,
      norm(chain_fuse=999999).get("chain_fuse"))
check("1800 原样保留", norm(chain_fuse=1800).get("chain_fuse") == 1800)
check("写坏了回落 1800", norm(chain_fuse="abc").get("chain_fuse") == 1800,
      norm(chain_fuse="abc").get("chain_fuse"))

print("---- 旧旋钮退休 ----")
for k in ("retry_rounds", "retry_wait", "retry_wait_mode"):
    check("DEFAULTS 里没有 %s" % k, k not in DEFAULTS)
# 老 config.json 里残留的旧键，normalize 要顺手清掉：不然文件里永远挂着
# 两个不生效的数，浏览器旧页面还可能把它们当空值报校验错
_stale = norm(retry_rounds=10, retry_wait=90, retry_wait_mode="short")
check("normalize 清掉残留旧键",
      not any(k in _stale for k in ("retry_rounds", "retry_wait", "retry_wait_mode")),
      [k for k in ("retry_rounds", "retry_wait", "retry_wait_mode") if k in _stale])
raw = dict(DEFAULTS)
raw.update(dict(base))
raw.update({"retry_rounds": 10, "retry_wait": 90, "retry_wait_mode": "soonest"})
cfg, errs, _warns = config_from_ui(raw, {})
check("页面塞旧键也存不进去", cfg is not None and not any(k in cfg for k in
                                                     ("retry_rounds", "retry_wait", "retry_wait_mode")),
      cfg and [k for k in ("retry_rounds", "retry_wait", "retry_wait_mode") if k in cfg])
cfg2, errs2, _ = config_from_ui(dict(raw, chain_fuse=999999), {})
check("保险丝超上限会被拦下", cfg2 is not None and any("86400" in e for e in errs2), errs2)
cfg3, errs3, _ = config_from_ui(dict(raw, chain_fuse=86400), {})
check("贴边 86400 能存下去", cfg3 is not None and not errs3 and cfg3.get("chain_fuse") == 86400,
      errs3)

print("---- 页面不再有旧控件 ----")
src = open(os.path.join(ROOT, "router", "page.py"), encoding="utf-8").read()
check("页面没有 retry_rounds", "retry_rounds" not in src)
# 注意别用裸子串：inline_retry_wait 里就含 retry_wait
check("页面没有 retry_wait", '"retry_wait"' not in src)
check("页面没有「全挂后重试几轮」", "全挂后重试几轮" not in src)
check("保险丝说明改成了等位口径", "组里还有成员在冷却/排队就一直等" in src)

print("\n%d 项失败" % len(fails))
for f in fails:
    print("  FAIL", f)
sys.exit(1 if fails else 0)