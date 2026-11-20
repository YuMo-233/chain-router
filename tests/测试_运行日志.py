"""
运行日志缓冲的单元测试：钉住「终端里滚出来的字，网页上也有一份」。

跑法：python -I tests/测试_运行日志.py
"""
import os, sys, io
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from router import state, core

fails = []
def check(label, cond):
    print(("ok   " if cond else "FAIL ") + label)
    if not cond: fails.append(label)

def clear():
    with state.RAW_LOCK:
        state.RAWS.clear()
        state.RAW_SEQ = 0

# 1) log() 进缓冲，带时间戳，类别是 log
clear()
core.log("普通一行")
with state.RAW_LOCK:
    rows = list(state.RAWS)
check("log 进缓冲", len(rows) == 1)
check("类别为 log", rows[0][3] == "log")
check("序号从 1 起", rows[0][0] == 1)
check("带 HH:MM:SS 时间戳", len(rows[0][1]) == 8 and rows[0][1].count(":") == 2)
check("正文原样", rows[0][2] == "普通一行")

# 2) raw() 进缓冲，不挂时间戳，类别 raw
clear()
core.raw("  ==== 横幅 ====")
with state.RAW_LOCK:
    rows = list(state.RAWS)
check("raw 进缓冲", len(rows) == 1)
check("类别为 raw", rows[0][3] == "raw")
check("raw 不带时间戳", rows[0][1] is None)
check("raw 保留原排版（前导空格没被剥）", rows[0][2] == "  ==== 横幅 ====")

# 3) 两类按调用顺序混排，序号连续
clear()
core.log("a")
core.raw("b")
core.log("c")
with state.RAW_LOCK:
    rows = list(state.RAWS)
check("混排三条", [r[3] for r in rows] == ["log", "raw", "log"])
check("序号连续递增", [r[0] for r in rows] == [1, 2, 3])

# 4) 满上限丢最老的（deque maxlen），序号继续往上走不回头
clear()
limit = state.RAW_KEEP
for i in range(limit + 3):
    core.raw("第 %d 条" % i)
with state.RAW_LOCK:
    rows = list(state.RAWS)
check("内存只留 RAW_KEEP 条", len(rows) == limit)
check("最老的是第 3 条", rows[0][2] == "第 3 条")
check("最新的是第 %d 条" % (limit + 2), rows[-1][2] == "第 %d 条" % (limit + 2))
check("序号没回卷", rows[0][0] == 4)

# 5) 默认上限是 2000
check("上限 2000", state.RAW_KEEP == 2000)

# 6) 多线程同时写不丢不重
clear()
import threading
def burst(tag):
    for i in range(50):
        core.log("%s-%d" % (tag, i))
ts = [threading.Thread(target=burst, args=("t%d" % k,)) for k in range(4)]
for t in ts: t.start()
for t in ts: t.join()
with state.RAW_LOCK:
    rows = list(state.RAWS)
    seqs = [r[0] for r in rows]
check("200 条一条不少", len(rows) == 200)
check("序号无重复", len(set(seqs)) == 200)
check("序号连续", seqs == list(range(1, 201)))
check("正文无丢失", len(set(r[2] for r in rows)) == 200)

print()
print("全部通过" if not fails else "有 %d 项失败：%s" % (len(fails), fails))
sys.exit(1 if fails else 0)
