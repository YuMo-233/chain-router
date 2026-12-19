# -*- coding: utf-8 -*-
"""成员行「这格设置」的单独重试次数（retry_by_member）。

  1. 加载：normalize 把键认成 供应商/模型，值夹到 0~5，坏数据只忽略不崩
  2. 保存：config_from_ui 认页面填的值；不在任何组里的忽略；超范围报错；
     页面清空后磁盘上的旧值不复活
  3. 下发：public_config 把配过的条目带给页面
  4. 生效：inline_retry_policy(cfg, member) 里单格值盖掉全局次数，间隔秒数不分格

  跑法：python -I -X utf8 tests/测试_单格重试.py
"""
import io
import os
import sys

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from router import state                                     # noqa: E402
from router.config import config_from_ui, normalize           # noqa: E402
from router.health import INLINE_RETRY_MAX, inline_retry_policy  # noqa: E402

fails = []


def check(label, cond, extra=""):
    print(("ok " if cond else "FAIL ") + label + ((" " + str(extra)) if extra else ""), flush=True)
    if not cond:
        fails.append(label)


MINI = {
    "providers": {"pa": {"base": "http://127.0.0.1:1/v1", "pid": "p1"}},
    "listen_port": 19999, "max_concurrency": 8,
    "chains": {"g": ["pa/1", "pa/2"]},
}

# 成员键在配置里存的是「pid/模型」：供应商名先翻成 pid（写死会跟着改名一起错），
# 所以从规范化后的配置里取真实键
_N0, _ = normalize(dict(MINI))
M1 = _N0["chains"]["g"][0]
M2 = _N0["chains"]["g"][1]
NOT_LIVE = "p_zzz/9"          # pid 形状、但不在任何组里


# ============================================================
# 一、加载口径
# ============================================================
n1, bad1 = normalize(dict(MINI, retry_by_member={M1: 3}))
check("加载：正常条目原样保留", n1["retry_by_member"].get(M1) == 3, n1.get("retry_by_member"))
n2, _ = normalize(dict(MINI, retry_by_member={M1: 9}))
check("加载：超过上限夹到上限", n2["retry_by_member"].get(M1) == INLINE_RETRY_MAX,
      n2.get("retry_by_member"))
n3, _ = normalize(dict(MINI, retry_by_member={M1: -2}))
check("加载：负数夹到 0", n3["retry_by_member"].get(M1) == 0, n3.get("retry_by_member"))
n4, _ = normalize(dict(MINI, retry_by_member={M1: "4"}))
check("加载：字符串次数不认，忽略并记日志（保存路径才做宽容转换）", M1 not in (n4.get("retry_by_member") or {}), n4.get("retry_by_member"))
n5, _ = normalize(dict(MINI, retry_by_member={M1: True}))
check("加载：布尔值不当次数", M1 not in (n5.get("retry_by_member") or {}), n5.get("retry_by_member"))
n6, _ = normalize(dict(MINI, retry_by_member={"pa": 2}))
check("加载：键不带供应商/就忽略", "pa" not in (n6.get("retry_by_member") or {}), n6.get("retry_by_member"))
n7, _ = normalize(dict(MINI, retry_by_member={M1: float("nan")}))
check("加载：NaN 忽略", M1 not in (n7.get("retry_by_member") or {}), n7.get("retry_by_member"))
n8, _ = normalize(dict(MINI, retry_by_member="乱写"))
check("加载：整份不是对象就丢掉，不崩", "retry_by_member" not in n8, n8.get("retry_by_member"))
n9, _ = normalize(dict(MINI))
check("加载：没配过就不出现这个键", "retry_by_member" not in n9, n9.get("retry_by_member"))


# ============================================================
# 二、保存口径
# ============================================================
c1, e1, w1 = config_from_ui(dict(MINI, retry_by_member={M1: 3}), {})
check("保存：填的条数写进配置", c1 is not None and not e1 and not w1
      and c1["retry_by_member"].get(M1) == 3, e1 or w1 or (c1 or {}).get("retry_by_member"))
# 页面输入框送来的是字符串，保存路径要认（加载路径故意严格）
c1b, e1b, _ = config_from_ui(dict(MINI, retry_by_member={M1: "4"}), {})
check("保存：字符串条数认成整数", c1b is not None and not e1b and c1b["retry_by_member"].get(M1) == 4, e1b)
c2, e2, w2 = config_from_ui(dict(MINI, retry_by_member={NOT_LIVE: 2}), {})
check("保存：不在任何组里的成员忽略并提示",
      c2 is not None and NOT_LIVE not in (c2.get("retry_by_member") or {}) and any(NOT_LIVE in x for x in w2),
      (e2, w2, (c2 or {}).get("retry_by_member")))
c3, e3, _ = config_from_ui(dict(MINI, retry_by_member={M1: 9}), {})
check("保存：超范围直接报错（不悄悄改数）", bool(e3), e3)
c4, e4, _ = config_from_ui(dict(MINI, retry_by_member={M1: 0}), {})
check("保存：0 是合法值（关掉这格的原地重试）",
      c4 is not None and not e4 and c4["retry_by_member"].get(M1) == 0, e4)
old4 = dict(MINI, retry_by_member={M1: 3})
c5, e5, _ = config_from_ui(dict(MINI, retry_by_member={}), old4)
check("保存：页面清空后旧值不复活",
      c5 is not None and not e5 and "retry_by_member" not in c5, e5 or (c5 or {}).get("retry_by_member"))
c6, e6, _ = config_from_ui(dict(MINI), old4)
check("保存：整份没带这个字段时沿用旧值",
      c6 is not None and not e6 and c6["retry_by_member"].get(M1) == 3, e6 or (c6 or {}).get("retry_by_member"))


# ============================================================
# 三、下发口径
# ============================================================
state.CONFIG.clear()
state.CONFIG.update(n1)
from router import config as _cfgmod                          # noqa: E402
_cfgmod.CONFIG = state.CONFIG
pub = _cfgmod.public_config()
check("下发：配过的条目带给页面", (pub.get("retry_by_member") or {}).get(M1) == 3,
      pub.get("retry_by_member"))


# ============================================================
# 四、生效口径：单格次数盖全局，间隔不分格
# ============================================================
base = {"inline_retry": 2, "inline_retry_wait": 5}
check("没配单格时吃全局", inline_retry_policy(base)[0] == 2)
check("配了单格用单格", inline_retry_policy(dict(base, retry_by_member={M1: 4}), M1)[0] == 4)
check("别的成员不受影响", inline_retry_policy(dict(base, retry_by_member={M1: 4}), M2)[0] == 2)
check("单格也夹上限", inline_retry_policy(dict(base, retry_by_member={M1: 99}), M1)[0] == INLINE_RETRY_MAX)
check("单格 0 是关掉", inline_retry_policy(dict(base, retry_by_member={M1: 0}), M1)[0] == 0)
check("坏值不崩，退回全局", inline_retry_policy(dict(base, retry_by_member={M1: "x"},
      inline_retry=2), M1)[0] == 2)
check("间隔秒数永远跟全局",
      inline_retry_policy(dict(base, inline_retry_wait=9, retry_by_member={M1: 4}), M1)[1] == 9.0)
check("空配置不崩", inline_retry_policy(None, M1)[0] == 0, inline_retry_policy(None, M1))


print(("\n全部通过" if not fails else "\nFAILED " + str(len(fails)) + " 项：" + "；".join(fails)), flush=True)
sys.exit(1 if fails else 0)
