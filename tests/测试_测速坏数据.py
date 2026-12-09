"""冒烟：测速读数的坏数据不该变成「undefined tok/s」。

现场：概览里某个成员挂着 `undefined tok/s`，悬停写着「整轮 NaN 秒吐出 undefined 个
token」。两个来源叠在一起：

  1. `speed_snapshot` 会给「只有真实流量采样、从没手动测过」的成员造一个**空壳**
     （只有 auto，没有 tps/ms/tok），页面拿它当手动读数画了徽标；
  2. `load_speed` 只校验 tps，手改过 / 旧版本残留的「有 tps 没 ms」记录能进内存，
     标题除法就成 NaN。

跑法：python -I 测试_测速坏数据.py
"""
import io
import json
import os
import sys
import tempfile

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from router import speed, state                                  # noqa: E402

fails = []


def check(label, cond, extra=""):
    print(("ok   " if cond else "FAIL ") + label + (("  " + str(extra)) if extra else ""),
          flush=True)
    if not cond:
        fails.append(label)


tmp = tempfile.mkdtemp()
speed.RUNTIME_DIR = tmp         # speed_path() 按 RUNTIME_DIR 算，指到临时目录别碰真的

GOOD = {"tps": 40.9, "ms": 1442, "tok": 59, "est": False, "mode": "流式", "at": 1795118353}
recs = {
    "fake/good": dict(GOOD),
    # 手改坏 / 旧版本残留：缺耗时、缺 token、tps 是字符串、tps 是负数、布尔
    "fake/no_ms": {"tps": 50.0, "tok": 40},
    "fake/no_tok": {"tps": 50.0, "ms": 1000},
    "fake/tps_str": {"tps": "40.9", "ms": 1442, "tok": 59},
    "fake/tps_neg": {"tps": -1, "ms": 1000, "tok": 40},
    "fake/tps_bool": {"tps": True, "ms": 1000, "tok": 40},
    # 非有限数：<=0 挡不住它们，json.dumps 会原样写成裸 NaN/Infinity，
    # 浏览器 JSON.parse 直接抛错 → 整个状态接口拿不到、页面卡死
    "fake/tps_nan": {"tps": float("nan"), "ms": 1000, "tok": 40},
    "fake/tps_inf": {"tps": float("inf"), "ms": 1000, "tok": 40},
    "fake/ms_nan": {"tps": 50.0, "ms": float("nan"), "tok": 40},
    # 失败记录：不该落盘，读到了也丢
    "fake/err": {"err": "HTTP 429", "at": 1},
    # 只有自动采样的旧滑窗：读进来要剥掉，剥完是空的
    "fake/autoonly": {"auto": {"tps": 99}},
}
with open(os.path.join(tmp, "speed.json"), "w", encoding="utf-8") as f:
    json.dump(recs, f, ensure_ascii=False)

print("---- 读盘校验：坏一条丢一条，别拖垮整张表 ----")
speed.load_speed()
kept = dict(speed.SPEED)
# 老文件没有 raw_tps：load_speed 会按 (tok, ms, ttft) 折算一次，原 tps 挪进 raw_tps。
# GOOD 没存 ttft，按 0 算：2000/(0+200/((59-1)/1.442)) ≈ 40.2
good = kept.get("fake/good") or {}
check("好记录留下", "fake/good" in kept, sorted(kept))
check("老条目 tps 已折算", good.get("tps") == speed.fold_tps(59, 1442, 0), good.get("tps"))
check("老条目原值留在 raw_tps", good.get("raw_tps") == 40.9, good.get("raw_tps"))
check("缺耗时的丢了", "fake/no_ms" not in kept)
check("缺 token 的丢了", "fake/no_tok" not in kept)
check("tps 写成字符串的丢了", "fake/tps_str" not in kept)
check("tps 负数的丢了", "fake/tps_neg" not in kept)
check("tps 是布尔的丢了", "fake/tps_bool" not in kept)
check("tps 是 NaN 的丢了", "fake/tps_nan" not in kept)
check("tps 是 inf 的丢了", "fake/tps_inf" not in kept)
check("ms 是 NaN 的丢了", "fake/ms_nan" not in kept)
check("失败记录不进来", "fake/err" not in kept)
check("只剩自动滑窗的旧条目也丢", "fake/autoonly" not in kept)
check("没冤枉好记录：只剩它一条", list(kept.keys()) == ["fake/good"], list(kept.keys()))
for m, v in kept.items():
    check("%s 的三个数都是有限正数" % m,
          isinstance(v.get("ms"), (int, float)) and v["ms"] > 0
          and isinstance(v.get("tok"), (int, float)) and v["tok"] > 0)

print("---- 快照：只有自动读数的成员会拿到「空壳」，页面必须认得出 ----")
state.CONFIG.clear()
state.CONFIG.update({"chains": {"g": ["fake/auto"]}, "providers": {}})
# 三次真实请求的成功行 → 够样本，出自动读数
# tok 要过 speed.AUTO_MIN_TOK(32)：极短输出被当"量的是开销不是速度"滤掉
rows = [{"member": "fake/auto", "result": "成功", "tok": 1200, "ms": 1000, "ts": 100 + i}
        for i in range(3)]
with speed.LOG_LOCK:
    del speed.LOG[:]
    speed.LOG.extend(rows)
snap = speed.speed_snapshot(state.CONFIG)
row = snap.get("fake/auto") or {}
# 新折算口径：1200 tok / 1s、无首字时间 → (1199)/1 ≈ 1199 tok/s
check("自动读数算出来了", (row.get("auto") or {}).get("tps") == 1199.0, row.get("auto"))
check("空壳里没有 tps（页面据此不画手动徽标）", "tps" not in row, sorted(row.keys()))
check("空壳里没有 ms/tok（标题不会算出 NaN）",
      "ms" not in row and "tok" not in row, sorted(row.keys()))

print("---- 手动读数在旁边时，自动读数不该把它挤掉 ----")
with speed.LOG_LOCK:
    del speed.LOG[:]
speed.SPEED.clear()
speed.SPEED["fake/auto"] = dict(GOOD)
with speed.LOG_LOCK:
    speed.LOG.extend(rows)
snap = speed.speed_snapshot(state.CONFIG)
row = snap.get("fake/auto") or {}
check("手动三件套还在", row.get("tps") == 40.9 and row.get("ms") == 1442, row.get("tps"))
check("自动读数和手动并存", (row.get("auto") or {}).get("n") == 3, row.get("auto"))

print("\n%d 项失败" % len(fails))
for f in fails:
    print("  FAIL", f)
sys.exit(1 if fails else 0)
