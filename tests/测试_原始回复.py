# -*- coding: utf-8 -*-
"""原始回复存储（rawlog）的单元测试：抓取器封顶、落盘读取、id 消毒、淘汰。"""
import io, json, os, shutil, sys, tempfile, time
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from router import rawlog

fails = []
def check(label, cond, extra=""):
    print(("ok   " if cond else "FAIL ") + label + (("  " + extra) if extra else ""))
    if not cond: fails.append(label)

# 把存储目录指到临时目录：测试不碰真 runtime
TMP = os.path.join(tempfile.gettempdir(), "rawlog_unit")
shutil.rmtree(TMP, ignore_errors=True)
os.makedirs(TMP)
rawlog.RAW_DIR = TMP

print("---- 抓取器：非流式整包 ----")
cap = rawlog.RawCapture()
cap.add_plain("v1/m1", b"{\"choices\": []}")
check("整包原样收进一段", len(cap.segments) == 1 and cap.segments[0]["kind"] == "plain")
check("段文本与上游字节一致", cap.segments[0]["text"] == '{"choices": []}')
check("段带成员名", cap.segments[0]["member"] == "v1/m1")
check("没超限时 truncated=False", cap.view()["truncated"] is False and cap.dropped == 0)
cap.add_plain("", "纯文本也行")
check("连续两个整包是两段", len(cap.segments) == 2)

print("---- 抓取器：流式逐行 ----")
cap = rawlog.RawCapture()
for ln in [b": ping\n", b'data: {"a":1}\n', b"\n", b'data: {"b":2}\n']:
    cap.add_stream_line("v1/m1", ln)
check("同成员连续帧并进一段", len(cap.segments) == 1, str(len(cap.segments)))
text = cap.segments[0]["text"]
check("注释行留在原始流里", ": ping" in text, text)
check("空行也保留（原始流的一部分）", "\n\n" in text or text.endswith("\n"), repr(text))
cap.add_stream_line("v2/m1", b'data: {"c":3}\n')
check("换成员另起一段", len(cap.segments) == 2 and cap.segments[1]["member"] == "v2/m1")
check("空行不开新段（还没内容时空行直接丢，有内容时并进去）",
      (lambda c: (c.add_stream_line("x", b"\n"), len(c.segments) == 0)[1])(rawlog.RawCapture()))

print("---- 抓取器：容量封顶 ----")
cap = rawlog.RawCapture(max_bytes=10)
cap.add_plain("m", "一二三四五六七八九十甲乙丙")   # 13 个汉字 > 10 字节上限
v = cap.view()
check("超限时 truncated=True", v["truncated"] is True)
check("dropped 记下没存进去的字节", v["dropped"] > 0, str(v["dropped"]))
saved = v["segments"][0]["text"].encode("utf-8")
check("存下的部分不超上限", len(saved) <= 10, str(len(saved)))
check("存下的是原文开头（10 字节恰好装下三个汉字）", v["segments"][0]["text"] == "一二三",
      repr(v["segments"][0]["text"]))
cap2 = rawlog.RawCapture(max_bytes=4)
for _ in range(5): cap2.add_stream_line("m", b"data: xx")
v2 = cap2.view()
check("流式超限也不崩、如实记 dropped", v2["truncated"] and v2["dropped"] > 0, str(v2))

print("---- 落盘与读取 ----")
cap = rawlog.RawCapture()
cap.add_plain("v1/m1", "{\"ok\": 1}")
ok = rawlog.save("1700000000000-1", {"time": "12:00:00", "group": "g", "member": "v1/m1",
                              "result": "成功", "ok": True}, cap)
check("save 回 True", ok is True)
p = os.path.join(TMP, "1700000000000-1.json")
check("文件按 id 落盘", os.path.exists(p))
doc, err = rawlog.load("1700000000000-1")
check("load 无错", err is None, str(err))
check("取回的段与存的一致", doc["segments"][0]["text"] == "{\"ok\": 1}")
check("带 size/时间/结果", doc.get("size") == 9 and doc.get("result") == "成功", str(doc))
check("空抓取不落盘", rawlog.save("1700000000000-2", {}, rawlog.RawCapture()) is False)
check("没文件时 load 说清楚", rawlog.load("1700000000000-2")[1] is not None)
check("load 的缺文件原因提到没存过", "没有存" in (rawlog.load("1700000000000-2")[1] or ""))

print("---- id 消毒：别往 runtime 外面写 ----")
for bad in ["../x", "..", ".hidden", "a/b", "a\\\\b", "", None, "x" * 65, "id with space"]:
    check("坏 id %r 被拒" % (bad,), rawlog._safe_id(bad) is None)
check("正常 id 放行", rawlog._safe_id("1700000000000-1") == "1700000000000-1")
check("坏 id 的 load 回明确错误", rawlog.load("../x") == (None, "id 不合法"))

print("---- 份数淘汰 ----")
old_keep = rawlog.RAW_KEEP
rawlog.RAW_KEEP = 3
for i in range(6):
    c = rawlog.RawCapture(); c.add_plain("m", "x")
    rawlog.save("170000000000%d-i" % i, {}, c)
    time.sleep(0.01)   # mtime 有分辨力，淘汰顺序才稳定
left = sorted(n for n in os.listdir(TMP) if n.endswith(".json"))
check("只剩最新 3 份", len(left) == 3, str(left))
check("淘汰的是最旧的", all(("0000000-0" not in n) and ("0000000-1" not in n) for n in left), str(left))
rawlog.RAW_KEEP = old_keep

shutil.rmtree(TMP, ignore_errors=True)
print("\n失败 %d 项" % len(fails))
sys.exit(1 if fails else 0)
