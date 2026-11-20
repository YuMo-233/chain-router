"""冒烟：回头重扫的两个旋钮，上限从 3 轮 / 60 秒放宽到 10 轮 / 180 秒。

为什么要放宽：限流窗口动辄几分钟（免费池尤其），原来填 5 轮、填 120 秒都直接被
页面判"要在 0 ~ 3 之间"、被 normalize 悄悄夹回去，只剩手改 config.json 一条路。

放宽不等于放任——三道闸门没动：单轮等待过 `retry_plan`（deadline 不够就不等）、
总时长过整组总时限/保险丝、客户端自己的超时先到就收场。

这个文件同时盯**四处定义别漂**：`health.RETRY_*_MAX`（唯一数字来源）、
`config.normalize`、`config.config_from_ui`、`page.py` 里的 JS 校验。

跑法：python -I 测试_回头上限.py
"""
import io
import os
import re
import sys
import time

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from router import state                                        # noqa: E402
from router.config import DEFAULTS, config_from_ui, normalize   # noqa: E402
from router.health import (HEALTH, RETRY_ROUNDS_MAX, RETRY_WAIT_MAX,  # noqa: E402
                           retry_plan, retry_policy)

fails = []


def check(label, cond, extra=""):
    print(("ok   " if cond else "FAIL ") + label + (("  " + str(extra)) if extra else ""),
          flush=True)
    if not cond:
        fails.append(label)


state.CONFIG.clear()
state.CONFIG.update({"chains": {"g": ["fake/a"]}, "providers": {}})

print("---- 上限本身 ----")
check("轮数上限 10（原来是 3）", RETRY_ROUNDS_MAX == 10, RETRY_ROUNDS_MAX)
check("单轮等待上限 180 秒（原来是 60）", RETRY_WAIT_MAX == 180, RETRY_WAIT_MAX)

print("---- retry_policy：边界与夹取 ----")
check("默认值没变：10 轮 / 90 秒 / short", retry_policy({}) == (10, 90.0, "short"), retry_policy({}))
check("10 轮照收（不再被夹成 3）", retry_policy({"retry_rounds": 10})[0] == 10,
      retry_policy({"retry_rounds": 10})[0])
check("11 轮夹到 10", retry_policy({"retry_rounds": 11})[0] == RETRY_ROUNDS_MAX,
      retry_policy({"retry_rounds": 11})[0])
check("180 秒照收（不再被夹成 60）", retry_policy({"retry_wait": 180})[1] == 180.0,
      retry_policy({"retry_wait": 180})[1])
check("181 秒夹到 180", retry_policy({"retry_wait": 181})[1] == float(RETRY_WAIT_MAX),
      retry_policy({"retry_wait": 181})[1])
check("负数夹到 0", retry_policy({"retry_rounds": -3, "retry_wait": -9})[:2] == (0, 0.0),
      retry_policy({"retry_rounds": -3, "retry_wait": -9})[:2])
check("写字符串不炸，回落默认", retry_policy({"retry_rounds": "abc", "retry_wait": "x"})[:2]
      == (10, 90.0), retry_policy({"retry_rounds": "abc", "retry_wait": "x"})[:2])

print("---- normalize：手改 config.json 也按同一把尺子 ----")
base = {"providers": {"p": {"base": "http://x", "key": "k"}},
        "chains": {"g": ["p/m"]}, "default_chain": "g"}


def norm(**kw):
    d = dict(base)
    d.update(kw)
    return normalize(d)[0]


check("99 → 10", norm(retry_rounds=99).get("retry_rounds") == RETRY_ROUNDS_MAX,
      norm(retry_rounds=99).get("retry_rounds"))
check("9999 → 180", norm(retry_wait=9999).get("retry_wait") == RETRY_WAIT_MAX,
      norm(retry_wait=9999).get("retry_wait"))
check("合法值原样保留（7 轮 / 120 秒）",
      norm(retry_rounds=7, retry_wait=120).get("retry_rounds") == 7
      and norm(retry_rounds=7, retry_wait=120).get("retry_wait") == 120)
check("0 是合法值（不回头 / 不等）",
      norm(retry_rounds=0, retry_wait=0).get("retry_rounds") == 0
      and norm(retry_rounds=0, retry_wait=0).get("retry_wait") == 0)

print("---- config_from_ui：页面保存时的报错口径 ----")
raw = dict(DEFAULTS)
raw.update(dict(base))
raw.update({"retry_rounds": 11, "retry_wait": 181})
cfg, errs, _warns = config_from_ui(raw, {})
check("超上限会被拦下", cfg is not None and len(errs) == 2, errs)
check("轮数的报错写的是 0 ~ 10", any("0 ~ 10" in e for e in errs), errs)
check("等待的报错写的是 0 ~ 180", any("0 ~ 180" in e for e in errs), errs)
cfg2, errs2, _ = config_from_ui(dict(raw, retry_rounds=10, retry_wait=180), {})
check("贴边的 10 / 180 能存下去", cfg2 is not None and not errs2, errs2)
check("存下去的就是填的那个数",
      cfg2 and cfg2.get("retry_rounds") == 10 and cfg2.get("retry_wait") == 180,
      cfg2 and (cfg2.get("retry_rounds"), cfg2.get("retry_wait")))

print("---- 页面 JS 校验：数字必须和 health 里那一份一致 ----")
src = open(os.path.join(ROOT, "router", "page.py"), encoding="utf-8").read()
m_rr = re.search(r"rr>=0&&rr<=(\d+)", src)
m_rw = re.search(r"rw>=0&&rw<=(\d+)", src)
check("页面找得到轮数校验", bool(m_rr))
check("页面找得到等待校验", bool(m_rw))
check("轮数上限一致（页面 %s / 后端 %s）" % (m_rr and m_rr.group(1), RETRY_ROUNDS_MAX),
      bool(m_rr) and int(m_rr.group(1)) == RETRY_ROUNDS_MAX)
check("等待上限一致（页面 %s / 后端 %s）" % (m_rw and m_rw.group(1), RETRY_WAIT_MAX),
      bool(m_rw) and int(m_rw.group(1)) == RETRY_WAIT_MAX)
check("报错文案里的数字也一致",
      ("0 ~ %d 之间" % RETRY_ROUNDS_MAX) in src and ("0 ~ %d 秒之间" % RETRY_WAIT_MAX) in src)
check("控件说明里写清了区间",
      ("0 ~ %d" % RETRY_ROUNDS_MAX) in src and ("0 ~ %d 秒" % RETRY_WAIT_MAX) in src)

print("---- 放宽之后：原来等不到的解冻，现在等得起 ----")
st = HEALTH._get("fake/m8")
st["until"] = time.time() + 170        # 3 分钟才解冻：老上限 60 秒时直接放弃
st["cooling"] = True
w, why = retry_plan(["fake/m8"], {"retry_rounds": 1, "retry_wait": 180},
                    None, ["transient"])
check("170 秒的解冻现在会等", w > 0 and "解冻" in why, (round(w), why))
w2, _ = retry_plan(["fake/m8"], {"retry_rounds": 1, "retry_wait": 60},
                   None, ["transient"])
check("老上限 60 秒时同一个成员直接不等（对照）", w2 == 0, w2)
check("但整组只剩几秒时照样不等（闸门没被拆）",
      retry_plan(["fake/m8"], {"retry_rounds": 1, "retry_wait": 180},
                 time.time() + 5, ["transient"])[0] == 0)
check("全组都是硬故障（没钱/没 key）照样不等",
      retry_plan(["fake/m8"], {"retry_rounds": 10, "retry_wait": 180},
                 None, ["quota"])[0] == 0)

print("\n%d 项失败" % len(fails))
for f in fails:
    print("  FAIL", f)
sys.exit(1 if fails else 0)
