# -*- coding: utf-8 -*-
"""组卡片「基本」段四个开关的保存端到端：保存 → 重载 → 回读，一个都不许丢。

背景（Item 512 修复）：「均衡负载」复选框的 data 属性名和处理器拼写对不上，
勾选根本没写进 S.cfg，点保存提交的是旧值。前端接线由 测试_控件契约.py 钉死，
这份测试钉死后端持久化：四个字段逐个做完整往返，确认值存得进去、重载读得回来。

覆盖字段（都在 system_inject_by_chain[组] 下）：
  on     组嘱咐启用
  expose 暴露给下游（缺键默认 true，和后端 group_exposed 一致）
  balance 均衡负载（缺键默认 false，和后端 group_balance 一致）
  text   只给这一组的嘱咐

跑法：python -I -X utf8 tests/测试_基本段保存.py
"""
import io
import os
import sys

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from router.core import group_balance, group_exposed    # noqa: E402
from router.config import config_from_ui, normalize     # noqa: E402

fails = []


def check(label, cond, extra=""):
    print(("ok   " if cond else "FAIL ") + label + (("  " + str(extra)) if extra else ""), flush=True)
    if not cond:
        fails.append(label)


MINI = {
    "providers": {"pa": {"base": "http://127.0.0.1:1/v1", "pid": "p1"}},
    "listen_port": 19999,
    "max_concurrency": 8,
    "chains": {"g": ["pa/1"]},
}


def save(inj_map):
    """前端点保存：config_from_ui 把页面提交的整份配置收敛成新配置。"""
    ui = dict(MINI)
    ui["system_inject_by_chain"] = inj_map
    cfg, errs, _ = config_from_ui(ui, {})
    return cfg, errs


def reload_and_read(cfg):
    """重启加载：normalize 之后就是运行时真正用的配置。"""
    n, bad = normalize(dict(cfg))
    return n, bad


# ============================================================
# 一、四项逐个往返：保存 → 重载 → 回读
# ============================================================
def roundtrip(label, inj_map, verify):
    cfg, errs = save(inj_map)
    check(label + "：保存不报错", cfg is not None and not errs, errs)
    if cfg is None:
        return None
    n, bad = reload_and_read(cfg)
    check(label + "：重载不报错", not bad, bad)
    verify(n)


def item_of(cfg):
    return (cfg.get("system_inject_by_chain") or {}).get("g") or {}


roundtrip("组嘱咐启用 on=True", {"g": {"on": True, "text": "T"}},
          lambda n: check("回读 on=True 存得进去", item_of(n).get("on") is True, item_of(n)))
roundtrip("组嘱咐启用 on=False", {"g": {"on": False, "text": "T"}},
          lambda n: check("回读 on=False 存得进去", item_of(n).get("on") is False, item_of(n)))
roundtrip("暴露给下游 expose=False", {"g": {"on": True, "text": "T", "expose": False}},
          lambda n: check("回读 expose=False 存得进去（group_exposed=False）",
                          group_exposed(n, "g") is False, item_of(n)))
roundtrip("暴露给下游 expose=True", {"g": {"on": True, "text": "T", "expose": True}},
          lambda n: check("回读 expose=True 存得进去（group_exposed=True）",
                          group_exposed(n, "g") is True, item_of(n)))
roundtrip("均衡负载 balance=True", {"g": {"on": True, "text": "T", "balance": True}},
          lambda n: check("回读 balance=True 存得进去（group_balance=True）",
                          group_balance(n, "g") is True, item_of(n)))
roundtrip("均衡负载 balance=False", {"g": {"on": True, "text": "T", "balance": False}},
          lambda n: check("回读 balance=False 存得进去（group_balance=False）",
                          group_balance(n, "g") is False, item_of(n)))
roundtrip("嘱咐文本有值", {"g": {"on": True, "text": "先说结论再解释"}},
          lambda n: check("回读 text 存得进去",
                          item_of(n).get("text") == "先说结论再解释", item_of(n)))
roundtrip("嘱咐文本改新值", {"g": {"on": True, "text": "换一句话"}},
          lambda n: check("回读改后的 text 存得进去",
                          item_of(n).get("text") == "换一句话", item_of(n)))
roundtrip("嘱咐文本删空", {"g": {"on": True, "text": ""}},
          lambda n: check("回读删空后 text 是空串（删得掉，不会被默认文案顶回来）",
                          item_of(n).get("text") == "", item_of(n)))

# ============================================================
# 二、四项一起保存：一次保存全存进去，重载全读得回来
# ============================================================
ALL = {"g": {"on": True, "text": "基本段四项", "expose": False, "balance": True}}
cfg, errs = save(ALL)
check("四项一起：保存不报错", cfg is not None and not errs, errs)
n, bad = reload_and_read(cfg or {})
check("四项一起：重载不报错", not bad, bad)
it = item_of(n)
check("四项一起：on 存得进去", it.get("on") is True, it)
check("四项一起：text 存得进去", it.get("text") == "基本段四项", it)
check("四项一起：expose 存得进去", group_exposed(n, "g") is False, it)
check("四项一起：balance 存得进去", group_balance(n, "g") is True, it)

# ============================================================
# 三、往返稳定性：读回来的形态再保存一次，值不许漂移
# ============================================================
cfg2, errs2 = save({"g": dict(it)})
check("读回的形态再保存不报错", cfg2 is not None and not errs2, errs2)
n2, _ = reload_and_read(cfg2 or {})
it2 = item_of(n2)
check("二次往返后四项不漂移",
      it2.get("on") is True and it2.get("text") == "基本段四项"
      and group_exposed(n2, "g") is False and group_balance(n2, "g") is True, it2)

# ============================================================
# 四、读取口径护栏（本次修复不许动它们）
# ============================================================
cfg3, _ = save({"g": {"on": True, "text": "T"}})
n3, _ = reload_and_read(cfg3 or {})
check("没写 expose 的组 → 默认暴露（缺键按 true）", group_exposed(n3, "g") is True, item_of(n3))
check("没写 balance 的组 → 默认不均衡（缺键按 false）", group_balance(n3, "g") is False, item_of(n3))

print()
if fails:
    print("FAILED " + str(len(fails)) + " 项：", flush=True)
    for x in fails:
        print("  - " + x, flush=True)
    sys.exit(1)
print("全部通过", flush=True)