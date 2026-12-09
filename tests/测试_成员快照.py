"""成员快照的冒烟测试：每个成员单独留最近 50 条成功记录、带失败明细、
完整历史去重分页、自动测速回落+标旧、改名迁移。

跑法：python -I tests/测试_成员快照.py
"""
import os, sys, json, tempfile, io
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from router import core, state, speed, members

tmp = tempfile.mkdtemp()
core.CALLS_PATH = os.path.join(tmp, "calls.jsonl")
state.CALLS_PATH = core.CALLS_PATH
members.MEMBERS_PATH = os.path.join(tmp, "members.json")

fails = []
def check(label, cond, extra=""):
    print(("ok   " if cond else "FAIL ") + label + (("  " + str(extra)) if extra else ""))
    if not cond: fails.append(label)

def reset():
    with core.LOG_LOCK:
        del core.LOG[:]
    core._CALLS_WRITTEN[0] = 0
    with state.MEMBER_SNAP_LOCK:
        state.MEMBER_SNAP.clear()
    for p in (core.CALLS_PATH, members.MEMBERS_PATH):
        try: os.remove(p)
        except FileNotFoundError: pass

def row(member, ok=True, tok=100, ms=1000, ts=None, ask="hi", extra=None):
    r = {"time": "12:00:00", "group": "g", "member": member,
         "result": "成功" if ok else "失败", "ms": ms, "ask": ask,
         "ok": ok, "tok": tok}
    if ts is not None: r["ts"] = ts
    if extra: r.update(extra)
    return r

# ---------------------------------------------------------------- 1. id
print("---- id 唯一性 ----")
reset()
a, b = members.new_id(), members.new_id()
check("两次 new_id 不相等", a != b, "%s / %s" % (a, b))
check("id 带毫秒时间戳前缀", a.split("-")[0].isdigit())

core.remember(row("p/m1"))
ids = [r.get("id") for r in core.LOG]
check("remember 自动补 id", ids and ids[0], ids[:1])

# ---------------------------------------------------------------- 2. 快照滚动
print("---- 快照只留最近 50 条 ----")
reset()
for i in range(60):
    core.remember(row("p/m1", tok=100 + i, ms=1000, ts=1000 + i))
snap = members.snapshot_rows("p/m1")
check("快照最多 50 条", len(snap) == 50, len(snap))
check("快照新的在前（最后一条 tok 最大）", snap[0]["tok"] == 159, snap[0]["tok"])
check("最老的被挤出（0..59 取最后 50 = 10..59）", snap[-1]["tok"] == 110, snap[-1]["tok"])
# 落盘再读回来：留下的仍是最新的 50 条，顺序不能反
members._save_members()
with state.MEMBER_SNAP_LOCK:
    state.MEMBER_SNAP.clear()
members.load_members()
re = members.snapshot_rows("p/m1")
check("落盘读回仍是 50 条", len(re) == 50, len(re))
check("落盘读回顺序不反（最新仍在最前）",
      re[0]["tok"] == 159 and re[-1]["tok"] == 110, (re[0]["tok"], re[-1]["tok"]))

# ---------------------------------------------------------------- 3. 非合格不进快照
print("---- 测试行 / 截断 / 失败 不进快照 ----")
reset()
core.remember(row("p/m1", ask="（页面测试）"), count=False)
core.remember(row("p/m1", ok=False))
core.remember(row("p/m1", tok=0))
core.remember(row("p/m1", ms=0))
check("页面测试行不进快照", not members.snapshot_rows("p/m1"))
core.remember(row("p/m1"))
check("真实成功行才进快照", len(members.snapshot_rows("p/m1")) == 1)

# ---------------------------------------------------------------- 4. 成功行带失败明细
print("---- 成功行里夹带的失败明细跟着进快照 ----")
reset()
att = [{"member": "p/m0", "ok": False, "kind": "quota", "why": "额度用尽", "ms": 300},
       {"member": "p/m1", "ok": True, "kind": "", "why": "", "ms": 900}]
core.remember(row("p/m1", extra={"attempts": att}))
s = members.snapshot_rows("p/m1")[0]
check("快照行保留了 attempts", len(s.get("attempts") or []) == 2, s.get("attempts"))
check("失败原因还在", s["attempts"][0]["why"] == "额度用尽")

# ---------------------------------------------------------------- 5. 完整历史去重
print("---- 完整历史 = 全局 ∪ 快照，按 id 去重 ----")
reset()
# 全局记录里放 3 条成功；快照里会各存一份（同 id）
for i in range(3):
    core.remember(row("p/m1", ts=1000 + i))
# 再虚构一条只在快照、不在全局的旧记录
old = row("p/m1", ts=500)
old["id"] = "500-1"
with state.MEMBER_SNAP_LOCK:
    state.MEMBER_SNAP["p/m1"].append(old)
with core.LOG_LOCK:
    grows = list(core.LOG)
h = members.member_history("p/m1", grows, page=1, size=50)
check("去重后 4 条（3 全局 + 1 只在快照）", h["total"] == 4, h["total"])
check("时间倒序（最新 ts=1002 在最前）", h["rows"][0]["ts"] == 1002, h["rows"][0]["ts"])
check("最旧 ts=500 在最后", h["rows"][-1]["ts"] == 500, h["rows"][-1]["ts"])

p1 = members.member_history("p/m1", grows, page=1, size=2)
p2 = members.member_history("p/m1", grows, page=2, size=2)
check("分页 size=2 第 1 页 2 条", len(p1["rows"]) == 2, len(p1["rows"]))
check("分页第 2 页 2 条", len(p2["rows"]) == 2, len(p2["rows"]))
check("两页不重叠", p1["rows"][0]["ts"] != p2["rows"][0]["ts"])

# ---------------------------------------------------------------- 6. auto_stats 回落+标旧
print("---- 自动测速：近期没样本时回落到快照并标旧 ----")
reset()
import router.speed as sp
# 让近期全局记录为空，但给成员塞 3 条快照旧账
# tok 要过 speed.AUTO_MIN_TOK(32) 才参与自动测速：用 2000 tok / 10s，
# 新折算口径下（首字时间缺失按 0）tps ≈ 199.9
osnap = [row("p/m2", tok=2000, ms=10000, ts=2000 + i) for i in range(3)]
with state.MEMBER_SNAP_LOCK:
    state.MEMBER_SNAP["p/m2"] = [dict(r) for r in reversed(osnap)]
a = sp.auto_stats("p/m2", [])
check("回落出了读数", a is not None)
check("回落读数带 stale", bool(a and a.get("stale")))
check("回落读数时间取快照最新那条 ts", a and a["at"] == 2002, a and a.get("at"))
check("回落 tps 正确（2000 tok / 10s 按 200 token 折算 ≈ 199.9）",
      a and abs(a["tps"] - 199.9) < 0.2, a and a.get("tps"))

# 近期样本够了：用近期的，不带 stale
fresh = [row("p/m2", tok=2000, ms=1000, ts=3000 + i) for i in range(3)]
a2 = sp.auto_stats("p/m2", list(reversed(fresh)))
check("近期够 3 条：不回落", a2 is not None and not a2.get("stale"), a2)

# 回落窗口是 AUTO_WINDOW(12)：快照存 50 条，但也只取最近 12 条（不再只取 3 条）
reset()
many = [row("p/m3", tok=1000, ms=1000, ts=5000 + i) for i in range(30)]
with state.MEMBER_SNAP_LOCK:
    state.MEMBER_SNAP["p/m3"] = [dict(r) for r in reversed(many)]
a3 = sp.auto_stats("p/m3", [])
check("快照回落最多 12 条", a3 is not None and a3["n"] == 12, a3)

# ---------------------------------------------------------------- 7. 改名迁移
print("---- 供应商改名：快照键跟着搬 ----")
reset()
with state.MEMBER_SNAP_LOCK:
    state.MEMBER_SNAP["old/m1"] = [row("old/m1", ts=1)]
    state.MEMBER_SNAP["old/m2"] = [row("old/m2", ts=2)]  # 新配置里没有 m2，应丢
old_cfg = {"chains": {"g": ["old/m1", "old/m2"]}}
new_cfg = {"chains": {"g": ["new/m1"]}}
members.migrate_member_snap_keys(old_cfg, new_cfg)
with state.MEMBER_SNAP_LOCK:
    has_new = "new/m1" in state.MEMBER_SNAP
    gone_old = "old/m1" not in state.MEMBER_SNAP
    gone_m2 = "old/m2" not in state.MEMBER_SNAP
check("old/m1 → new/m1", has_new)
check("旧键清掉", gone_old)
check("对不上的一对多/找不到就丢", gone_m2)

# ---------------------------------------------------------------- 8. 回填
print("---- 首次启动从 calls.jsonl 回填 ----")
reset()
rows = [row("p/m3", tok=10, ms=100, ts=100 + i) for i in range(60)]  # 新的在前
members.backfill_from_calls(list(reversed(rows)))     # LOG 新的在前
bf = members.snapshot_rows("p/m3")
check("回填最多 50 条", len(bf) == 50, len(bf))

# 已有快照的成员不被回填覆盖
reset()
with state.MEMBER_SNAP_LOCK:
    state.MEMBER_SNAP["p/m3"] = [row("p/m3", ts=9, tok=999)]
members.backfill_from_calls([row("p/m3", ts=1)])
check("已有快照不被更旧的全局记录覆盖", members.snapshot_rows("p/m3")[0]["tok"] == 999)

# ---------------------------------------------------------------- 9. 落盘/读回
print("---- members.json 落盘后能读回 ----")
reset()
core.remember(row("p/m9", tok=42, ms=800, ts=777))
core.remember(row("p/m9", tok=43, ms=900, ts=778))
members._save_members()
with state.MEMBER_SNAP_LOCK:
    state.MEMBER_SNAP.clear()
members.load_members()
re = members.snapshot_rows("p/m9")
check("读回 2 条", len(re) == 2, len(re))
check("读回的数据对", re[0]["tok"] == 43, re[0])

print("")
if fails:
    print("失败 %d 项：" % len(fails))
    for f in fails: print("  - " + f)
    sys.exit(1)
print("全部通过")
