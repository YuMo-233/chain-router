# -*- coding: utf-8 -*-
"""思考打转防范（Item 518）判据与历史侧剔脏的单元测试。

只测纯逻辑，不起服务。口径（郁酱已拍板）：只认明显重复——同一思考段
原样/近原样连续重复达阈值才判打转，正常长思考不碰。
"""
import io
import os
import sys
import tempfile

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import router.core as C
import router.loopguard as G

PASS, FAIL = [], []


def check(label, cond, extra=None):
    (PASS if cond else FAIL).append(label)
    print(("ok   " if cond else "FAIL ") + label
          + ("" if cond or extra is None else "  " + str(extra)))


# 一个 40 字的「打转单元」：真实模型打转时复读的就是这种整句/整段
UNIT = "让我重新检查一下这个问题的解法是否正确以及计算过程有没有疏漏之处需要修正。"


def numbered_steps():
    """编号样板的正常推演：每步只差一个数字——历史侧的假阳性雷区。"""
    return "".join(
        "第%d步先检查配置里的端口和密钥，然后核对上游返回的字段名是否与预期一致，若有差异再记录日志。" % i
        for i in range(6))


print("=== 1. 判据：明显重复要认出来 ===")
u3 = UNIT * 3
check("同段×3 命中", G.tail_loop_unit(u3) is not None)
check("同段×4 命中", G.tail_loop_unit(UNIT * 4) is not None)
check("同段×2 不命中", G.tail_loop_unit(UNIT * 2) is None)
check("空白漂移仍命中", G.tail_loop_unit((" ".join([UNIT] * 3)).replace("，", "，\n")) is not None)
drifted = UNIT + UNIT[:20] + "丙" + UNIT[21:] + UNIT + UNIT[:20] + "丁" + UNIT[21:]
check("40 字单元要求逐字（2 处漂移不命中）", G.tail_loop_unit(drifted) is None)
big = (UNIT + UNIT) * 4
big_drift = big[:len(big) - 10] + "戊" + big[-9:] + big[:len(big) - 10] + "巳" + big[-9:]
check("长单元近原样（1 处漂移/100 字）命中", G.tail_loop_unit(big_drift) is not None)

print("=== 2. 判据：正常思考不能碰 ===")
check("编号样板（每步差一个数字）不命中", G.tail_loop_unit(numbered_steps()) is None)
check("措辞变化的长推演不命中", G.tail_loop_unit(      "".join("分析第%d种可能：参数%s，结果%s，于是排除。" % (i, "abc"[i % 3] * (i + 1), "xyz"[i % 3] * i) for i in range(40))) is None)
check("太短的重复不命中（单元<32 字）", G.tail_loop_unit("检查配置。" * 10) is None)
check("总重复长不足不命中", G.tail_loop_unit("检查" * 20) is None)
check("单字长串不命中（单元自身周期<32）", G.tail_loop_unit("思" * 2718) is None)

print("=== 3. 流式探测器 ===")
d = G.ThinkingLoopDetector(3)
fired = False
u4 = UNIT * 4
for i in range(0, len(u4), 7):
    if d.feed(u4[i:i + 7]):
        fired = True
        break
check("碎片喂入能命中", fired)
check("命中后定格不再重复报", d.feed(UNIT) is False and d.fired)
d2 = G.ThinkingLoopDetector(3)
ok2 = not d2.feed(UNIT * 2) and not d2.feed(numbered_steps()[:400])
check("2 次重复 + 正常推演不命中", ok2)
d_s = G.ThinkingLoopDetector(3)
check("单字长串喂入不触发", not d_s.feed("思" * 2718))
d3 = G.ThinkingLoopDetector(4)
hit4 = d3.feed(UNIT * 3)
check("阈值 4：3 次重复不命中", not hit4)
d4 = G.ThinkingLoopDetector(4)
hit4b = d4.feed(UNIT * 4)
check("阈值 4：4 次重复命中", hit4b)

print("=== 4. 历史侧口径 ===")
ok_l, why = G.looks_looping_text(UNIT * 3 + "（完）")
check("整段打转认得出", ok_l, why)
ok_n, _ = G.looks_looping_text(numbered_steps())
check("编号样板不算打转", not ok_n)
ok_s, _ = G.looks_looping_text(UNIT * 2)
check("2 次重复不算打转", not ok_s)
ok_t, _ = G.looks_looping_text(UNIT * 4, threshold=4)
check("阈值 4 下 4 次重复算打转", ok_t)

print("=== 5. 脏段指纹与历史剔除 ===")
tmp = tempfile.mkdtemp(prefix="loopguard_test_")
G.state.RUNTIME_DIR = tmp          # 指到临时目录，别污染真实 runtime
G._DIRTY.clear()
G._DIRTY_LOADED = False
check("太短的思考记不上指纹", G.mark_dirty("短思考") is False)
check("切断的思考记上指纹", G.mark_dirty(UNIT * 3, member="m1") is True)
check("原样回传认得是脏段", G.is_dirty_text(UNIT * 3))
check("空白漂移的脏段也认得", G.is_dirty_text(" " + UNIT + "\n" + UNIT + UNIT))
check("没切过的不算脏", not G.is_dirty_text(numbered_steps()))
body = {"messages": [
    {"role": "user", "content": "继续"},
    {"role": "assistant", "content": "好的", "reasoning_content": UNIT * 3},
    {"role": "assistant", "content": "再看", "reasoning_content": UNIT * 3 + "（别的来历的打转段）"},
    {"role": "assistant", "content": "正常", "reasoning_content": "先检查参数，再核对字段，最后汇总结果。"},
    {"role": "user", "content": UNIT * 3},
]}
nd, nl = G.strip_loop_thinking_from_history(body)
check("脏段整段剔掉", nd == 1 and "reasoning_content" not in body["messages"][1])
check("口径打转段剔掉", nl == 1 and "reasoning_content" not in body["messages"][2])
check("正常思考保留", body["messages"][3].get("reasoning_content") == "先检查参数，再核对字段，最后汇总结果。")
check("user 消息不碰", body["messages"][4]["content"] == UNIT * 3)
body2 = {"messages": [{"role": "assistant", "reasoning": numbered_steps()}]}
G.strip_loop_thinking_from_history(body2)
check("reasoning 键也认（编号样板不剔）", "reasoning" in body2["messages"][0])

print("=== 6. 持久化与客户端文案口径 ===")
path = os.path.join(tmp, "loop_dirty.json")
check("指纹落盘了", os.path.exists(path))
G._DIRTY.clear()
G._DIRTY_LOADED = False
check("重启后脏段还在", G.is_dirty_text(UNIT * 3))
check("切断原因命中死循环口径（内部判据）", C.is_reasoning_loop_text(G.LOOP_CUT_REASON))
check("死循环口径绝不出客户端（clean_reason 归一成人话）",
      C.clean_reason(G.LOOP_CUT_REASON) != C.REASONING_LOOP_TEXT
      and "死循环" not in C.clean_reason(G.LOOP_CUT_REASON),
      C.clean_reason(G.LOOP_CUT_REASON))

print()
print("通过 %d，失败 %d" % (len(PASS), len(FAIL)))
if FAIL:
    print("失败项：")
    for f in FAIL:
        print(" -", f)
    sys.exit(1)
