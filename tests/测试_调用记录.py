import os, sys, json, tempfile, io
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from router import core, state, speed

tmp = tempfile.mkdtemp()
core.CALLS_PATH = os.path.join(tmp, "calls.jsonl")
state.CALLS_PATH = core.CALLS_PATH

fails = []
def check(label, cond):
    print(("ok   " if cond else "FAIL ") + label)
    if not cond: fails.append(label)

def reset():
    with core.LOG_LOCK:
        del core.LOG[:]
    core._CALLS_WRITTEN[0] = 0
    for p in (core.CALLS_PATH,):
        if os.path.exists(p): os.remove(p)

# 1) 追加落盘 + 读回
reset()
core.remember({"time":"10:00:00","group":"g","member":"prov/m1","result":"成功","ms":100,"ask":"q1","tok":50})
core.remember({"time":"10:00:01","group":"g","member":"prov/m2","result":"请求被拒","ms":20,"ask":"q2"})
lines = open(core.CALLS_PATH, encoding="utf-8").read().strip().split("\n")
check("两条都追加到文件", len(lines) == 2)
e0 = json.loads(lines[0])
check("落盘带 ts", isinstance(e0.get("ts"), int) and e0["ts"] > 0)
core.load_calls()
check("读回两条", len(core.LOG) == 2)
check("读回是新的在前", core.LOG[0]["member"] == "prov/m2")

# 2) 内存上限
reset()
for i in range(state.CALLS_KEEP + 30):
    core.remember({"time":"t","group":"g","member":"prov/sw%03d" % i,"result":"成功","ms":5,"ask":"a"})
check("内存只留 CALLS_KEEP 条", len(core.LOG) == state.CALLS_KEEP)
check("留下的是最新的", core.LOG[0]["member"] == "prov/sw%03d" % (state.CALLS_KEEP + 29))

# 3) 轮转：文件不无限长
reset()
for i in range(state.CALLS_ROTATE + 5):
    core.remember({"time":"t","group":"g","member":"prov/rot","result":"成功","ms":5,"ask":"a"})
n = sum(1 for _ in open(core.CALLS_PATH, encoding="utf-8"))
check("轮转后文件不超过内存上限+一小段新行 (%d 行)" % n, n <= state.CALLS_KEEP + 50)
core.load_calls()
check("轮转后还能读回", len(core.LOG) == state.CALLS_KEEP)
check("轮转后文件里是有效 JSON", all(isinstance(json.loads(l), dict) for l in open(core.CALLS_PATH, encoding="utf-8") if l.strip()))

# 4) 文件损坏/半行
reset()
with open(core.CALLS_PATH, "w", encoding="utf-8") as f:
    f.write('{"member":"prov/ok","result":"成功","ts":1}\n')
    f.write('{"member":"prov/broken"')     # 断电写了半行
    f.write('\n')
core.load_calls()
check("坏行跳过、好行保留", len(core.LOG) == 1 and core.LOG[0]["member"] == "prov/ok")

# 5) 自动测速：样本不够不出读数
reset()
core.remember({"time":"t","group":"g","member":"prov/a","result":"成功","ms":10000,"ask":"a","tok":1000})
core.remember({"time":"t","group":"g","member":"prov/a","result":"成功","ms":10000,"ask":"a","tok":1000})
check("两次样本不出读数", speed.auto_stats("prov/a") is None)
core.remember({"time":"t","group":"g","member":"prov/a","result":"成功","ms":10000,"ask":"a","tok":1000})
a = speed.auto_stats("prov/a")
check("三次样本出折算读数 99.9 tok/s (得到 %s)" % (a and a["tps"]), a and a["tps"] == 99.9)
check("老口径原值留着 (raw_tps=%s)" % (a and a["raw_tps"]), a and a["raw_tps"] == 100.0)
check("n=3", a and a["n"] == 3)
# 失败/没 tok 的不算
core.remember({"time":"t","group":"g","member":"prov/a","result":"截断","ms":9999,"ask":"a","tok":9999})
check("截断轮不计入", speed.auto_stats("prov/a")["n"] == 3)
core.remember({"time":"t","group":"g","member":"prov/a","result":"成功","ms":1,"ask":"a"})
check("没 tok 的成功轮不计入", speed.auto_stats("prov/a")["n"] == 3)
# 裁剪重试成功也算成功
core.remember({"time":"t","group":"g","member":"prov/b","result":"成功（已裁剪重试）","ms":1000,"ask":"a","tok":1200})
core.remember({"time":"t","group":"g","member":"prov/b","result":"成功（已裁剪重试）","ms":1000,"ask":"a","tok":1200})
core.remember({"time":"t","group":"g","member":"prov/b","result":"成功（已裁剪重试）","ms":1000,"ask":"a","tok":1200})
check("裁剪重试也算成功样本", speed.auto_stats("prov/b")["n"] == 3)

# 窗口只取最近 AUTO_WINDOW 次：更早的样本不该拉平均（先灌一批慢的，再灌一批快的）
reset()
for _ in range(20):
    core.remember({"time":"t","group":"g","member":"prov/w","result":"成功","ms":12000,"ask":"a","tok":1200})
for _ in range(speed.AUTO_WINDOW):
    core.remember({"time":"t","group":"g","member":"prov/w","result":"成功","ms":1000,"ask":"a","tok":1200})
a = speed.auto_stats("prov/w")
check("窗口只取最近 %d 次 (n=%s)" % (speed.AUTO_WINDOW, a and a["n"]),
      a and a["n"] == speed.AUTO_WINDOW)
check("更早的慢样本没算进平均 (tps=%s)" % (a and a["tps"]), a and a["tps"] == 1199.0)

# 极短输出（< AUTO_MIN_TOK）不参与：那量的是网络开销，不是生成速度
reset()
for _ in range(6):
    core.remember({"time":"t","group":"g","member":"prov/s","result":"成功","ms":300,"ask":"a","tok":30})
check("极短输出凑不够数就不出读数", speed.auto_stats("prov/s") is None)
core.remember({"time":"t","group":"g","member":"prov/s","result":"成功","ms":3000,"ask":"a","tok":3000})
core.remember({"time":"t","group":"g","member":"prov/s","result":"成功","ms":3000,"ask":"a","tok":3000})
core.remember({"time":"t","group":"g","member":"prov/s","result":"成功","ms":3000,"ask":"a","tok":3000})
a = speed.auto_stats("prov/s")
check("长输出够数才出读数 (n=%s)" % (a and a["n"]), a and a["n"] == 3)

print("\n失败 %d 项" % len(fails))
sys.exit(1 if fails else 0)
