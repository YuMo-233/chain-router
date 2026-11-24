# -*- coding: utf-8 -*-
"""系统提示词注入（嘱咐）：往上游请求的 system 段末尾拼一段固定话术。

验证：
  - 无 system → 新建一条插最前
  - 有 system → 拼在第一条 system 末尾（换行隔开）
  - 组开关关 → 一个字不发
  - 组框有字 → 完全顶替预设
  - 组框空 + 预设开关开 → 用预设
  - 预设关 + 组框有字 → 组框的字照发
  - 预设关 + 组框空 → 不发
  - 超长（>2000字）保存时报错
  - 测速 / 页面测试不注入（不经过 chat 入口）
  - 会话指纹不受影响（锚点跳过 system）
"""
import io
import os
import sys
import tempfile

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from router.thinking import apply_system_inject, _inject_text, INJECT_MAX, INJECT_DEFAULT_TEXT
from router.config import config_from_ui, DEFAULTS

PASS = []
FAIL = []


def check(label, cond, extra=None):
    (PASS if cond else FAIL).append(label)
    print(("ok   " if cond else "FAIL ") + label + ("" if cond or extra is None else "  " + str(extra)))


def msgs(*pairs):
    return [{"role": r, "content": c} for r, c in pairs]


# ---------- 组装 old（完整可保存配置） ----------
old = dict(DEFAULTS)
old["providers"] = {"p1": {"pid": "p_1234abcd", "base": "http://localhost", "key": "k", "label": ""}}
old["chains"] = {"默认组": ["p_1234abcd/model"]}
old["system_inject"] = {}
old["system_inject_by_chain"] = {}

print("=== _inject_text 纯逻辑测试 ===")

# 1. 预设开关开，组无配置 → 预设
cfg = {"system_inject": {"on": True, "text": "预设文案"}, "system_inject_by_chain": {}}
check("预设开关开 无组配置 → 预设", _inject_text(cfg, "默认组") == "预设文案")

# 1b. 预设开关开但 text 从没配过 → 出厂默认文案（跟页面显示口径一致）
cfg = {"system_inject": {"on": True}, "system_inject_by_chain": {}}
check("预设开 但没配过text → 默认文案", _inject_text(cfg, "默认组") == INJECT_DEFAULT_TEXT)

# 1c. 预设开但用户把文案删空了 → 一个字不发（删得掉）
cfg = {"system_inject": {"on": True, "text": ""}, "system_inject_by_chain": {}}
check("预设开 但用户删空了 → 不发", _inject_text(cfg, "默认组") == "")

# 2. 预设开关关，组无配置 → 空
cfg = {"system_inject": {"on": False, "text": "预设文案"}, "system_inject_by_chain": {}}
check("预设开关关 无组配置 → 空", _inject_text(cfg, "默认组") == "")

# 3. 组开关关 → 空（无论预设/组框）
cfg = {"system_inject": {"on": True, "text": "预设"},
       "system_inject_by_chain": {"默认组": {"on": False, "text": "组框有字"}}}
check("组开关关 → 空", _inject_text(cfg, "默认组") == "")

# 4. 组开关开 + 组框有字 → 组框（顶替预设）
cfg = {"system_inject": {"on": True, "text": "预设"},
       "system_inject_by_chain": {"默认组": {"on": True, "text": "组自己写的"}}}
check("组开关开+组框有字 → 组框", _inject_text(cfg, "默认组") == "组自己写的")

# 5. 组开关开 + 组框空 + 预设开关开 → 预设
cfg = {"system_inject": {"on": True, "text": "预设"},
       "system_inject_by_chain": {"默认组": {"on": True, "text": ""}}}
check("组开关开+组框空+预设开 → 预设", _inject_text(cfg, "默认组") == "预设")

# 6. 组开关开 + 组框空 + 预设开关关 → 空
cfg = {"system_inject": {"on": False, "text": "预设"},
       "system_inject_by_chain": {"默认组": {"on": True, "text": ""}}}
check("组开关开+组框空+预设关 → 空", _inject_text(cfg, "默认组") == "")

# 7. 预设关 + 组开关开 + 组框有字 → 组框
cfg = {"system_inject": {"on": False, "text": "预设"},
       "system_inject_by_chain": {"默认组": {"on": True, "text": "组自己写的"}}}
check("预设关+组开+组框有字 → 组框", _inject_text(cfg, "默认组") == "组自己写的")

# 8. 不存在的组 → 预设（若预设开）
cfg = {"system_inject": {"on": True, "text": "预设"}, "system_inject_by_chain": {}}
check("不存在的组 → 预设", _inject_text(cfg, "不存在的组") == "预设")

# 9. 不存在的组 + 预设关 → 空
cfg = {"system_inject": {"on": False, "text": "预设"}, "system_inject_by_chain": {}}
check("不存在的组+预设关 → 空", _inject_text(cfg, "不存在的组") == "")

print("\n=== apply_system_inject 注入行为测试 ===")

# 10. 无 system → 新建插最前
body = {"messages": msgs(("user", "hello"))}
cfg = {"system_inject": {"on": True, "text": "嘱咐"}, "system_inject_by_chain": {}}
apply_system_inject(body, cfg, "默认组")
check("无 system → 新建插最前", body["messages"][0]["role"] == "system" and body["messages"][0]["content"] == "嘱咐")

# 11. 有 system → 拼在第一条末尾
body = {"messages": msgs(("system", "你是助手"), ("user", "hello"))}
apply_system_inject(body, cfg, "默认组")
check("有 system → 拼末尾", body["messages"][0]["content"] == "你是助手\n嘱咐")

# 12. 多条 system → 只拼第一条
body = {"messages": msgs(("system", "sys1"), ("system", "sys2"), ("user", "hello"))}
apply_system_inject(body, cfg, "默认组")
check("多条 system 只拼第一条", body["messages"][0]["content"] == "sys1\n嘱咐" and body["messages"][1]["content"] == "sys2")

# 13. 开关关 → body 不变
body = {"messages": msgs(("user", "hello"))}
cfg_off = {"system_inject": {"on": False, "text": "嘱咐"}, "system_inject_by_chain": {}}
apply_system_inject(body, cfg_off, "默认组")
check("开关关 → 不注入", len(body["messages"]) == 1 and body["messages"][0]["role"] == "user")

# 14. 组覆盖
body = {"messages": msgs(("user", "hello"))}
cfg_chain = {"system_inject": {"on": True, "text": "预设"},
             "system_inject_by_chain": {"默认组": {"on": True, "text": "组嘱咐"}}}
apply_system_inject(body, cfg_chain, "默认组")
check("组覆盖 → 用组嘱咐", body["messages"][0]["content"] == "组嘱咐")

print("\n=== config_from_ui 保存校验测试 ===")

# 15. 预设正常保存
raw = dict(old)
raw["system_inject"] = {"on": True, "text": "新预设"}
cfg, errs, warns = config_from_ui(raw, old)
check("预设正常保存", cfg.get("system_inject") == {"on": True, "text": "新预设"} and not errs)

# 16. 预设关闭保存
raw = dict(old)
raw["system_inject"] = {"on": False, "text": "新预设"}
cfg, errs, warns = config_from_ui(raw, old)
check("预设关闭保存", cfg.get("system_inject") == {"on": False, "text": "新预设"} and not errs)

# 17. 组嘱咐正常保存
raw = dict(old)
raw["system_inject_by_chain"] = {"默认组": {"on": True, "text": "组嘱咐"}}
cfg, errs, warns = config_from_ui(raw, old)
check("组嘱咐正常保存", cfg.get("system_inject_by_chain", {}).get("默认组") == {"on": True, "text": "组嘱咐"} and not errs)

# 18. 组嘱咐开关关
raw = dict(old)
raw["system_inject_by_chain"] = {"默认组": {"on": False, "text": "组嘱咐"}}
cfg, errs, warns = config_from_ui(raw, old)
check("组嘱咐开关关", cfg.get("system_inject_by_chain", {}).get("默认组") == {"on": False, "text": "组嘱咐"} and not errs)

# 19. 组嘱咐文案空（允许空 = 回落预设）
raw = dict(old)
raw["system_inject_by_chain"] = {"默认组": {"on": True, "text": ""}}
cfg, errs, warns = config_from_ui(raw, old)
check("组嘱咐文案空", cfg.get("system_inject_by_chain", {}).get("默认组") == {"on": True, "text": ""} and not errs)

# 20. 超长（>2000字）报错
raw = dict(old)
raw["system_inject"] = {"on": True, "text": "x" * 2001}
cfg, errs, warns = config_from_ui(raw, old)
check("超长报错", "超长" in str(errs) or "2000" in str(errs))

# 21. 组不存在 → 警告且不写入
raw = dict(old)
raw["system_inject_by_chain"] = {"已删组": {"on": True, "text": "xxx"}}
cfg, errs, warns = config_from_ui(raw, old)
check("组不存在警告", "已经不是路由组" in str(warns) and "已删组" not in cfg.get("system_inject_by_chain", {}))

print("\n=== INJECT_MAX 常量 ===")
check("INJECT_MAX = 2000", INJECT_MAX == 2000)

print("\n=== 结果 ===")
print(f"PASS: {len(PASS)}  FAIL: {len(FAIL)}")
if FAIL:
    for f in FAIL:
        print("  -", f)
    sys.exit(1)