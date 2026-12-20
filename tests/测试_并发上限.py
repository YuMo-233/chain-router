"""并发上限（忙 vs 坏）单元测试。

只测路由自己的记账逻辑，不真的打上游。验证这几件事：
- 撞车（inflight>=2 的限流/超时）不记错、不冷却，并把自学上限降下来
- 只有自己在跑还收到限流：只避让几秒，不降上限
- 连续报忙到上限：认输，按真失败正常冷却
- 成功后自学上限逐级放宽，到顶就丢弃
- 手填值优先，且系统不去改手填值
- acquire 到上限就挡（含 force），release 会归还名额
- 重启后自学值还在（concurrency.json）

跑法：python -I 测试_并发上限.py
"""
import io
import json
import os
import shutil
import sys
import tempfile

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

fails = []


def check(label, cond, extra=""):
    print(("ok   " if cond else "FAIL ") + label + (("  " + str(extra)) if extra else ""),
          flush=True)
    if not cond:
        fails.append(label)


# 隔离：让 concurrency.json 落到临时目录，别动真的那个
tmp = os.path.join(tempfile.gettempdir(), "crt_concur")
shutil.rmtree(tmp, ignore_errors=True)
os.makedirs(tmp)

import router.state as S     # noqa: E402
import router.health as H    # noqa: E402

S.CONCUR_PATH = os.path.join(tmp, "concurrency.json")
H.CONCUR_PATH = S.CONCUR_PATH

# fail_threshold=1：这份测试盯的是「撞车学并发」这条线，一次报忙就该按真失败冷却，
# 出厂默认（2 次）会让这里的断言变成"还没到阈值"
CFG = {"chains": {"g": ["fake/m1", "fake/m2"]}, "concurrency_by_member": {},
       "fail_threshold": 1}
H.CONFIG = CFG            # health 内部很多函数读 CONFIG


def reset():
    """每个场景前清空全局状态，免得互相污染。"""
    S.CONCUR.clear()
    H.HEALTH.state.clear()
    H.HEALTH.force_tok.clear()
    try:
        os.remove(S.CONCUR_PATH)
    except OSError:
        pass


# ---------------------------------------------------------------- 1 自学降档
reset()
h = H.HEALTH
tok = h.acquire("fake/m1")
check("acquire 拿到凭证", tok is not None, tok)
check("inflight 变 1", h.inflight_of("fake/m1") == 1, h.inflight_of("fake/m1"))
inf0 = h.inflight_of("fake/m1")
# 模拟撞车：另一个会话也在跑（inflight 到 2）
h.acquire("fake/m1")
check("第二个请求也进来了（还没上限）", h.inflight_of("fake/m1") == 2,
      h.inflight_of("fake/m1"))
# 第一个请求带回「to many requests」类错误，出发时 inf0 只是 1，但我们这里
# 直接按撞车场景给 inflight=2
h.settle("fake/m1", False, "transient", "429 rate limit reached for RPM", tok, cfg=CFG,
         inflight=2)
check("撞车后没进冷却", h.snapshot()["fake/m1"]["left"] == 0,
      h.snapshot()["fake/m1"])
check("撞车后没记失败次数", h.snapshot()["fake/m1"]["fails"] == 0,
      h.snapshot()["fake/m1"])
check("学到了上限 1", H.concur_cap("fake/m1") == 1, H.concur_cap("fake/m1"))
check("自学值落盘了", os.path.exists(S.CONCUR_PATH))
check("来源是自动", H.concur_snapshot(CFG)["fake/m1"]["src"] == "auto",
      H.concur_snapshot(CFG)["fake/m1"])

# ---------------------------------------------------------------- 2 上限生效
h.release("fake/m1", tok)
check("release 归还一个名额", h.inflight_of("fake/m1") == 1, h.inflight_of("fake/m1"))
# 现在上限是 1，inflight 已经 1，再 acquire 应该被挡
check("到上限就挡回去", h.acquire("fake/m1") is None)
check("force 也被挡（满时不测）", h.acquire("fake/m1", force=True) is None)
check("block_reason 说的是被占着", "占着" in h.block_reason("fake/m1"),
      h.block_reason("fake/m1"))

# ---------------------------------------------------------------- 3 单飞限流只避让
reset()
tok = h.acquire("fake/m2")
inf0 = h.inflight_of("fake/m2")
check("只有自己的 inflight 是 1", inf0 == 1, inf0)
h.settle("fake/m2", False, "transient", "429 rate limit reached for TPM", tok, cfg=CFG,
         inflight=inf0)
snap = h.snapshot()["fake/m2"]
check("单飞限流：短暂避让（有冷却时间）", snap["left"] > 0, snap)
check("单飞限流：没记失败次数", snap["fails"] == 0, snap)
check("单飞限流：不降上限", H.concur_cap("fake/m2") == 0, H.concur_cap("fake/m2"))

# ---------------------------------------------------------------- 4 连续报忙认输
reset()
for i in range(H.BUSY_STREAK):
    tok = h.acquire("fake/m2")
    if tok is None:
        # 避让期间挡住了，清掉 until 再继续模拟
        with h.lock:
            st = h._get("fake/m2")
            st["until"] = 0.0
            st["cooling"] = False
        tok = h.acquire("fake/m2")
    inf = h.inflight_of("fake/m2")
    h.settle("fake/m2", False, "transient", "429 rate limit reached for RPM", tok, cfg=CFG,
             inflight=inf)
    h.release("fake/m2", tok)
snap = h.snapshot()["fake/m2"]
check("连续报忙到上限后按真失败冷却", snap["left"] > 0, snap)
check("连续报忙到上限后记了失败次数", snap["fails"] >= 1, snap)

# ---------------------------------------------------------------- 5 成功逐级放宽
reset()
S.CONCUR["fake/m1"] = {"cap": 2, "at": 0, "ok": 0, "why": "测试"}
H.save_concur()
for i in range(H.CAP_HEAL_EVERY):
    tok = h.acquire("fake/m1")
    h.settle("fake/m1", True, tok=tok, cfg=CFG, inflight=h.inflight_of("fake/m1"))
    h.release("fake/m1", tok)
check("连续成功 5 次把上限放宽到 3", H.concur_cap("fake/m1") == 3, H.concur_cap("fake/m1"))

# 到顶丢弃
S.CONCUR["fake/m1"] = {"cap": H.CAP_MAX - 1, "at": 0, "ok": 0, "why": "测试"}
H.save_concur()
for i in range(H.CAP_HEAL_EVERY):
    tok = h.acquire("fake/m1")
    h.settle("fake/m1", True, tok=tok, cfg=CFG, inflight=h.inflight_of("fake/m1"))
    h.release("fake/m1", tok)
check("到顶后自学值丢弃（回到不限）", H.concur_cap("fake/m1") == 0, H.concur_cap("fake/m1"))

# ---------------------------------------------------------------- 6 手填优先且不改
reset()
CFG["concurrency_by_member"] = {"fake/m1": 3}
check("手填值优先", H.concur_cap("fake/m1") == 3, H.concur_cap("fake/m1"))
tok = h.acquire("fake/m1")
h.settle("fake/m1", False, "transient", "429 rate limit for RPM", tok, cfg=CFG, inflight=2)
check("撞车也不改手填值", H.concur_cap("fake/m1") == 3, H.concur_cap("fake/m1"))
check("撞车不写自学表", "fake/m1" not in S.CONCUR, S.CONCUR)
check("来源标成 manual", H.concur_snapshot(CFG)["fake/m1"]["src"] == "manual",
      H.concur_snapshot(CFG)["fake/m1"])
CFG["concurrency_by_member"] = {}

# ---------------------------------------------------------------- 7 重启读回
reset()
S.CONCUR["fake/m2"] = {"cap": 2, "at": 123, "ok": 3, "why": "撞过一次"}
H.save_concur()
S.CONCUR.clear()
H.load_concur()
check("重启后自学值读回来了", H.concur_cap("fake/m2") == 2, H.concur_cap("fake/m2"))
check("原因也读回来了", (S.CONCUR.get("fake/m2") or {}).get("why") == "撞过一次",
      S.CONCUR.get("fake/m2"))

# 坏文件不炸
with open(S.CONCUR_PATH, "w", encoding="utf-8") as f:
    f.write("{这不是 json")
S.CONCUR["x/y"] = {"cap": 1, "at": 0, "ok": 0, "why": ""}
H.load_concur()
check("坏文件当没有，不崩", H.concur_cap("x/y") == 0, H.concur_cap("x/y"))

# ---------------------------------------------------------------- 8 全组占满
reset()
S.CONCUR["fake/m1"] = {"cap": 1, "at": 0, "ok": 0, "why": ""}
H.save_concur()
h.acquire("fake/m1")       # m1 占满
check("m1 满了但 m2 没满：不算全组饱和", not h.saturated(["fake/m1", "fake/m2"]))
S.CONCUR["fake/m2"] = {"cap": 1, "at": 0, "ok": 0, "why": ""}
h.acquire("fake/m2")       # m2 也占满
check("两个都满：全组饱和", h.saturated(["fake/m1", "fake/m2"]))

# ---------------------------------------------------------------- 9 组并发汇总（只显示）
# 纯函数：拿 state_json 已经算好的成员行做加法，不碰请求循环、不做组级限流
import router.server as srv                                    # noqa: E402

gc = srv.group_concur
rows = [
    {"id": "p/a", "concur": {"cap": 8, "inflight": 1}},
    {"id": "p/b", "concur": {"cap": 8, "inflight": 2}},
    {"id": "p/c", "concur": {"cap": 0, "inflight": 3}},      # cap=0：不限
]
check("三个成员 8/8/不限 → cap=16、unlimited、inflight=6",
      gc(rows) == {"cap": 16, "unlimited": True, "inflight": 6}, gc(rows))
rows2 = [dict(r) for r in rows]
rows2[1]["disabled"] = True                                   # 停用的不算
check("停用成员不计入（cap 只剩 8，inflight 1+3）",
      gc(rows2) == {"cap": 8, "unlimited": True, "inflight": 4}, gc(rows2))
check("空组 → 0/False/0", gc([]) == {"cap": 0, "unlimited": False, "inflight": 0}, gc([]))
check("行里没有 concur 按不限算（cap=0 即不限），不炸",
      gc([{}, {"concur": {"cap": 3, "inflight": 1}}])
      == {"cap": 3, "unlimited": True, "inflight": 1},
      gc([{}, {"concur": {"cap": 3, "inflight": 1}}]))
check("全部停用 → 0/False/0",
      gc([{"disabled": True, "concur": {"cap": 8, "inflight": 8}}])
      == {"cap": 0, "unlimited": False, "inflight": 0},
      gc([{"disabled": True, "concur": {"cap": 8, "inflight": 8}}]))


# ---------------------------------------------------------------- 10 冷却成员不计入组并发合计
# 郁酱那条口径：冷却（红，left>0）和暂让/避让（黄，avoid）此刻都不接请求，
# 「总并发上限」要把它们排除掉；只降权排队尾（demote>0 而 left==0）的照旧计入。
rows3 = [
    {"id": "p/a", "left": 0,   "concur": {"cap": 8, "inflight": 1}},
    {"id": "p/b", "left": 120, "concur": {"cap": 8, "inflight": 0}},   # 红色冷却
    {"id": "p/c", "left": 5,   "avoid": True, "concur": {"cap": 4, "inflight": 0}},  # 黄色暂让/避让
    {"id": "p/d", "left": 0,   "demote": 60, "concur": {"cap": 2, "inflight": 0}},   # 只排队尾，能接请求
]
check("冷却/暂让成员不计入合计（cap=8+2=10），降权排队尾的计入",
      gc(rows3) == {"cap": 10, "unlimited": False, "inflight": 1}, gc(rows3))
check("冷却中的「不限」成员也不再判成 unlimited",
      gc([{"left": 30, "concur": {"cap": 0, "inflight": 0}},
          {"left": 0,  "concur": {"cap": 6, "inflight": 0}}])
      == {"cap": 6, "unlimited": False, "inflight": 0},
      gc([{"left": 30, "concur": {"cap": 0, "inflight": 0}},
          {"left": 0,  "concur": {"cap": 6, "inflight": 0}}]))
check("冷却中的「不限」成员仍能把组判成 unlimited",
      gc([{"left": 0, "concur": {"cap": 6, "inflight": 0}},
          {"left": 0, "concur": {"cap": 0, "inflight": 0}}])
      == {"cap": 6, "unlimited": True, "inflight": 0},
      gc([{"left": 0, "concur": {"cap": 6, "inflight": 0}},
          {"left": 0, "concur": {"cap": 0, "inflight": 0}}]))
check("全组都在冷却 → 0/False/0（跟全停用一样空）",
      gc([{"left": 9, "concur": {"cap": 8, "inflight": 3}},
          {"left": 1, "concur": {"cap": 2, "inflight": 1}}])
      == {"cap": 0, "unlimited": False, "inflight": 0},
      gc([{"left": 9, "concur": {"cap": 8, "inflight": 3}},
          {"left": 1, "concur": {"cap": 2, "inflight": 1}}]))
check("没有 left 字段（老行）不受影响，行为跟以前一致",
      gc([{"concur": {"cap": 8, "inflight": 1}}, {"concur": {"cap": 8, "inflight": 2}}])
      == {"cap": 16, "unlimited": False, "inflight": 3},
      gc([{"concur": {"cap": 8, "inflight": 1}}, {"concur": {"cap": 8, "inflight": 2}}]))

print("\n失败 %d 项" % len(fails))
sys.exit(1 if fails else 0)
