"""
并发自学值的持久化与改名迁移。

钉两件事：
①学到的上限落盘 concurrency.json，重启 load_concur 读回（撞过的车不该忘）；
②供应商改名时 CONCUR 键跟着搬（migrate_member_keys）——不搬的话自学值
  挂在旧名上变孤儿，新名从头学，等于白学。

跑法：python -I tests/测试_并发学习持久化.py
"""
import os, sys, json, tempfile, io
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from router import state, health, server

tmp = tempfile.mkdtemp()
health.CONCUR_PATH = os.path.join(tmp, "concurrency.json")
state.CONCUR_PATH = health.CONCUR_PATH

fails = []
def check(label, cond, extra=None):
    line = ("ok   " if cond else "FAIL ") + label
    if not cond and extra is not None:
        line += "  " + repr(extra)
    print(line)
    if not cond: fails.append(label)

def reset():
    with state.CONCUR_LOCK:
        state.CONCUR.clear()
    if os.path.exists(health.CONCUR_PATH):
        os.remove(health.CONCUR_PATH)

# ------------------------------------------------ 1. 撞车 → 学到上限 → 落盘
print("---- 撞车学到上限，即时落盘 ----")
reset()
msg = health.HEALTH._cap_drop("p/m1", 1, "超时 read timed out")
check("学到上限有日志", "并发上限 1" in msg, msg)
with state.CONCUR_LOCK:
    cur = state.CONCUR.get("p/m1")
check("内存里记了 cap=1", cur and cur["cap"] == 1, cur)
check("记了原因", "超时" in (cur or {}).get("why", ""))
check("concurrency.json 已写出", os.path.exists(health.CONCUR_PATH))
disk = json.load(open(health.CONCUR_PATH, encoding="utf-8"))
check("磁盘内容一致", disk["p/m1"]["cap"] == 1)

# ------------------------------------------------ 2. 重启读回
print("---- 重启 load_concur 读回 ----")
with state.CONCUR_LOCK:
    state.CONCUR.clear()
health.load_concur()
with state.CONCUR_LOCK:
    back = state.CONCUR.get("p/m1")
check("重启后 cap 还是 1", back and back["cap"] == 1, back)
check("concur_cap 用上自学值", health.concur_cap("p/m1") == 1)
check("concur_cap 没学过的返回 0", health.concur_cap("p/nobody") == 0)

# ------------------------------------------------ 3. 连续成功放宽，同样落盘
print("---- 连续成功放宽也落盘 ----")
reset()
health.HEALTH._cap_drop("p/m2", 2, "HTTP 429")
before = json.load(open(health.CONCUR_PATH, encoding="utf-8"))
check("cap=2 已落盘", before["p/m2"]["cap"] == 2)
msgs = []
for i in range(health.CAP_HEAL_EVERY):
    msgs.append(health.HEALTH._cap_heal("p/m2"))
after = json.load(open(health.CONCUR_PATH, encoding="utf-8"))
check("攒够分放宽落盘", after["p/m2"]["cap"] == 3, after["p/m2"])
check("放宽有日志", any("放宽" in m for m in msgs if m), msgs)

# ------------------------------------------------ 4. 手填值压住自学值
print("---- 手填值优先，自学不越界 ----")
cfg = {"concurrency_by_member": {"p/m3": 4}}
msg = health.HEALTH._cap_drop("p/m3", 1, "超时", cfg)
with state.CONCUR_LOCK:
    learned = "p/m3" in state.CONCUR
check("手填了就不偷偷学", msg == "" and not learned, msg)
check("concur_cap 用手填值", health.concur_cap("p/m3", cfg) == 4)

# ------------------------------------------------ 5. 供应商改名：CONCUR 键跟着搬
print("---- 供应商改名：自学键跟着搬 ----")
reset()
with state.CONCUR_LOCK:
    state.CONCUR["oldprov/m1"] = {"cap": 2, "at": 1, "ok": 0, "why": "撞了"}
    state.CONCUR["oldprov/m2"] = {"cap": 3, "at": 1, "ok": 0, "why": "撞了"}
    state.CONCUR["other/m9"] = {"cap": 1, "at": 1, "ok": 0, "why": "撞了"}
old_cfg = {"chains": {"g": ["oldprov/m1", "oldprov/m2", "other/m9"]}}
new_cfg = {"chains": {"g": ["newprov/m1", "other/m9"]}}   # m2 没了，m9 没改名
server.migrate_member_keys(old_cfg, new_cfg)
with state.CONCUR_LOCK:
    c = state.CONCUR
check("oldprov/m1 → newprov/m1 搬了", c.get("newprov/m1", {}).get("cap") == 2, dict(c))
check("旧键清掉", "oldprov/m1" not in c)
check("没改名的 other/m9 原地不动", c.get("other/m9", {}).get("cap") == 1)
check("新配置里没有的 oldprov/m2 原样留着（孤儿键由页面按「在组里」过滤）",
      c.get("oldprov/m2", {}).get("cap") == 3)
check("搬动已落盘", json.load(open(health.CONCUR_PATH, encoding="utf-8"))
      .get("newprov/m1", {}).get("cap") == 2)

print()
print("全部通过" if not fails else "有 %d 项失败：%s" % (len(fails), fails))
sys.exit(1 if fails else 0)
