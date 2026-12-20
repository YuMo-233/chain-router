# -*- coding: utf-8 -*-
"""「连续软失败几次升级」/「软失败连续窗口」下发回归测试。

钉这几件事：
- public_config() 一定下发 soft_fail_streak 和 soft_streak_window 两个键（页面靠它画输入框）
- 默认 CONFIG 下分别是 3 和 600
- 下发的是 clamp 后的整数（1~10、30~21600），不是 NaN/None

跑法：python -I -X utf8 tests/测试_软失败配置下发.py
"""
import io
import os
import sys

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from router import config as _cfgmod                                # noqa: E402

fails = []


def check(label, cond, extra=""):
    print(("ok   " if cond else "FAIL ") + label + (("  " + str(extra)) if extra else ""),
          flush=True)
    if not cond:
        fails.append(label)


ORIG = _cfgmod.CONFIG


def with_config(d, fn):
    _cfgmod.CONFIG = d
    try:
        return fn()
    finally:
        _cfgmod.CONFIG = ORIG


print("---- 默认 CONFIG：两个键一定下发、值是 3 / 600 ----")
pub = _cfgmod.public_config()
check("下发 soft_fail_streak 这个键", "soft_fail_streak" in pub, pub.get("soft_fail_streak"))
check("下发 soft_streak_window 这个键", "soft_streak_window" in pub, pub.get("soft_streak_window"))
check("默认 soft_fail_streak == 3", pub.get("soft_fail_streak") == 3, pub.get("soft_fail_streak"))
check("默认 soft_streak_window == 600", pub.get("soft_streak_window") == 600, pub.get("soft_streak_window"))
check("两个值都是 int（不是 NaN/None/float）",
      isinstance(pub.get("soft_fail_streak"), int) and isinstance(pub.get("soft_streak_window"), int),
      (pub.get("soft_fail_streak"), pub.get("soft_streak_window")))

print("---- clamp：上限和下限都钉死，坏值不漏出去 ----")
pub = with_config({}, _cfgmod.public_config)
check("缺键：用默认 3 / 600", (pub.get("soft_fail_streak"), pub.get("soft_streak_window")) == (3, 600),
      (pub.get("soft_fail_streak"), pub.get("soft_streak_window")))
pub = with_config({"soft_fail_streak": 99, "soft_streak_window": 999999}, _cfgmod.public_config)
check("超上限：夹到 10 / 21600",
      (pub.get("soft_fail_streak"), pub.get("soft_streak_window")) == (10, 21600),
      (pub.get("soft_fail_streak"), pub.get("soft_streak_window")))
pub = with_config({"soft_fail_streak": -5, "soft_streak_window": 1}, _cfgmod.public_config)
check("低于下限：夹到 1 / 30",
      (pub.get("soft_fail_streak"), pub.get("soft_streak_window")) == (1, 30),
      (pub.get("soft_fail_streak"), pub.get("soft_streak_window")))
pub = with_config({"soft_fail_streak": 0, "soft_streak_window": 0}, _cfgmod.public_config)
check("0 按假值落回默认 3 / 600（既有口径，不改动）",
      (pub.get("soft_fail_streak"), pub.get("soft_streak_window")) == (3, 600),
      (pub.get("soft_fail_streak"), pub.get("soft_streak_window")))
pub = with_config({"soft_fail_streak": "乱写", "soft_streak_window": None}, _cfgmod.public_config)
check("坏值：不抛错，落回默认 3 / 600",
      (pub.get("soft_fail_streak"), pub.get("soft_streak_window")) == (3, 600),
      (pub.get("soft_fail_streak"), pub.get("soft_streak_window")))
pub = with_config({"soft_fail_streak": 5, "soft_streak_window": 120}, _cfgmod.public_config)
check("合法自定义值：原样下发 5 / 120",
      (pub.get("soft_fail_streak"), pub.get("soft_streak_window")) == (5, 120),
      (pub.get("soft_fail_streak"), pub.get("soft_streak_window")))

print("\n%d 项失败" % len(fails))
for f in fails:
    print("  FAIL", f)
sys.exit(1 if fails else 0)
