"""折算速度的单元测试：测速口径改成「按输出 200 token 折算的平均速度」。

钉这几件事：
- 四个真实样本（线上 speed.json 抄下来的）折算出来的数
- 首字等待算进速度、不扣掉；首字≈整轮耗时的时候由首字主导
- tok<=1 退回老口径，坏数据返回 None
- auto_stats 先平均再折算、AUTO_MIN_TOK=32 的边界
- 老 speed.json（没有 raw_tps）load 时换算一次，再存再读不重复换算

跑法：python -I tests/测试_折算速度.py
"""
import io
import json
import os
import sys
import tempfile

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from router import speed, state, members                        # noqa: E402

fails = []


def check(label, cond, extra=""):
    print(("ok   " if cond else "FAIL ") + label + (("  " + str(extra)) if extra else ""),
          flush=True)
    if not cond:
        fails.append(label)


def near(a, b, tol=0.5):
    return isinstance(a, (int, float)) and abs(a - b) <= tol


tmp = tempfile.mkdtemp()
speed.RUNTIME_DIR = tmp                 # speed.json 落临时目录
members.MEMBERS_PATH = os.path.join(tmp, "members.json")
with state.MEMBER_SNAP_LOCK:
    state.MEMBER_SNAP.clear()
state.SPEED.clear()
state.CONFIG.clear()
state.CONFIG.update({"chains": {}, "providers": {}})
with speed.LOG_LOCK:
    del speed.LOG[:]

print("---- 真实样本折算 ----")
SAMPLES = [
    # 成员, tok, ms, ttft(ms), 期望 fold
    ("kimi-k3.1-pro", 114, 26512, 25319, 7.3),
    ("loomy", 400, 6153, 6141, 32.5),
    ("qiniu/conatus-free", 151, 802, 697, 238.9),
    ("trae/deepseek-v4.1-flash", 57, 1234, 989, 107.7),
]
for name, tok, ms, ttft, want in SAMPLES:
    v = speed.fold_tps(tok, ms, ttft)
    check("%s 折算 ≈ %.1f" % (name, want), near(v, want), v)

print("---- 首字等待算在里面 ----")
# 憋 6 秒一次吐完：整轮 6153ms，首字 6141ms → 几乎全是等待，速度被首字主导
v = speed.fold_tps(400, 6153, 6141)
check("ttft≈ms：折算值≈200/6.141s", near(v, 200 / 6.141, 0.2), v)
# 同样 400 token / 6.153s，若首字只花 0.5s，出字速度不再被等待拖住，明显更快
v2 = speed.fold_tps(400, 6153, 500)
check("首字短的同样 token 数明显更快", v2 > v * 1.5, (v, v2))

print("---- 边界与坏数据 ----")
check("tok=1：退回老口径 tok*1000/ms", speed.fold_tps(1, 1000) == 1.0)
check("tok=1、2 秒：0.5", speed.fold_tps(1, 2000) == 0.5)
check("tok=0 → None", speed.fold_tps(0, 1000) is None)
check("ms=0 → None", speed.fold_tps(50, 0) is None)
check("ms 负数 → None", speed.fold_tps(50, -1) is None)
check("tok=None → None", speed.fold_tps(None, 1000) is None)
check("tok 是乱码字符串 → None", speed.fold_tps("abc", 1000) is None)
check("tok NaN → None", speed.fold_tps(float("nan"), 1000) is None)
check("ttft 缺失按 0 算（老行没存 ttft）", speed.fold_tps(59, 1442) == speed.fold_tps(59, 1442, 0),
      speed.fold_tps(59, 1442))
check("ttft>ms 时夹到 ms（跟 ttft=ms 同值）",
      speed.fold_tps(100, 1000, 3000) == speed.fold_tps(100, 1000, 1000),
      speed.fold_tps(100, 1000, 3000))
# 首字吃掉整轮：ms-ttft 按 1ms 算，不许除零
v = speed.fold_tps(100, 2000, 2000)
check("ttft=ms 不除零、由首字主导", near(v, 100, 0.2), v)

print("---- auto_stats：先平均再折算 ----")
state.CONFIG.update({"chains": {"g": ["p/avg"]}, "providers": {}})
rows = [
    {"member": "p/avg", "result": "成功", "tok": 400, "ms": 3000, "ttft": 1000, "ts": 300},
    {"member": "p/avg", "result": "成功", "tok": 200, "ms": 1000, "ttft": 500, "ts": 200},
    {"member": "p/avg", "result": "成功", "tok": 300, "ms": 2000, "ts": 100},   # 老行没 ttft
]
a = speed.auto_stats("p/avg", rows)      # 注意顺序：LOG 是新的在前
# 平均：tok 300、ms 2000、ttft 500（缺 ttft 的按 0：(1000+500+0)/3）
want = speed.fold_tps(300, 2000, 500)
check("n=3", a and a["n"] == 3, a)
check("tps 用平均后的 tok/ms/ttft 折算", a and a["tps"] == want, a and a.get("tps"))
check("raw_tps 是老口径 total_tok/total_ms",
      a and a["raw_tps"] == round(900 / 6.0, 1), a and a.get("raw_tps"))
check("ttft 是平均首字（整数 ms）", a and a["ttft"] == 500, a and a.get("ttft"))
check("读数时间取最新一行", a and a["at"] == 300, a and a.get("at"))

print("---- AUTO_MIN_TOK=32 的边界 ----")
rows31 = [{"member": "p/short", "result": "成功", "tok": 31, "ms": 1000, "ts": 100 + i}
          for i in range(3)]
check("31 token：样本不够，不出读数", speed.auto_stats("p/short", rows31) is None)
rows32 = [{"member": "p/short", "result": "成功", "tok": 32, "ms": 1000, "ts": 100 + i}
          for i in range(3)]
a = speed.auto_stats("p/short", rows32)
check("32 token：收", a is not None and a["n"] == 3, a)
# 每轮 32 token/1s，首字 0 → 出字速度 31/s，折算 200/(200/31) = 31
check("32 token 折算 ≈ 31.0", a and near(a["tps"], 31.0, 0.1), a and a.get("tps"))

print("---- 老 speed.json：load 时换算一次，不重复换算 ----")
old = {"tps": 46.2, "ms": 1234, "tok": 57, "ttft": 989, "est": False,
       "mode": "流式", "at": 1795118353}
with open(speed.speed_path(), "w", encoding="utf-8") as f:
    json.dump({"fake/old": old}, f, ensure_ascii=False)
state.CONFIG.update({"chains": {"g": ["fake/old"]}, "providers": {}})
speed.load_speed()
v = speed.SPEED.get("fake/old") or {}
check("老条目 tps 换成折算值", near(v.get("tps"), 107.7, 0.5), v.get("tps"))
check("原 tps 留在 raw_tps", v.get("raw_tps") == 46.2, v.get("raw_tps"))
check("ms/tok/ttft 原样留着",
      v.get("ms") == 1234 and v.get("tok") == 57 and v.get("ttft") == 989, v)
# 存回去再读：raw_tps 已经在，不能再折算第二遍
speed.save_speed()
state.SPEED.clear()
speed.load_speed()
v2 = speed.SPEED.get("fake/old") or {}
check("再读 tps 不变", v2.get("tps") == v.get("tps"), (v.get("tps"), v2.get("tps")))
check("再读 raw_tps 不变", v2.get("raw_tps") == 46.2, v2.get("raw_tps"))

print("\n%d 项失败" % len(fails))
for f in fails:
    print("  FAIL", f)
sys.exit(1 if fails else 0)