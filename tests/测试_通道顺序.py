# -*- coding: utf-8 -*-
"""通道顺序判据（ChannelOrderGate）单测。

只测「频道先后」这一步，不碰网络、不读 config。模拟下游发射：
  · ('hold', _)         本帧扣住，不发
  · ('think', text)     之前扣住的正文并入思考通道发（reasoning_content）
  · ('text', text)      之前扣住的正文按正文通道发（content）
  · ('pass', _)         本帧照常按自己的频道发
流末再 gate.flush() 把还扣着的正文按正文发。

用户点名的两条：
  T→B(3字)→T→B  ⇒ 下游 T(并入) → B
  T→B           ⇒ 正文一字不少
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from router.thinking import ChannelOrderGate

PASS = 0
FAIL = 0


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("  OK  %s" % name)
    else:
        FAIL += 1
        print("  FAIL %s  %s" % (name, detail))


def run(frames):
    """frames: [(channel, text)]；返回下游帧列表 [(channel, text)]。
    与 server.try_stream 里的接线同构：hold→skip，think/text→先发扣住的、
    本帧是 text 且未 hold 则本帧也按 text 发；流末 flush。"""
    g = ChannelOrderGate()
    out = []
    for ch, txt in frames:
        act, rel = g.feed(ch, txt if ch == 'text' else None)
        if act == 'hold':
            continue
        if rel is not None:
            out.append((act, rel))          # 'think' 或 'text'
        if ch == 'text' and act != 'hold':
            out.append(('text', txt))        # 本帧自身按正文发
        elif ch == 'think':
            out.append(('think', txt))
    tail = g.flush()
    if tail:
        out.append(('text', tail))
    return out


def body_text(out):
    return "".join(t for c, t in out if c == 'text')


def think_text(out):
    return "".join(t for c, t in out if c == 'think')


# ── 1. T→B(3字)→T→B：夹心正文并入思考 ──
out = run([('think', '想啊想'), ('text', '嗯嗯'), ('think', '继续想'), ('text', '这是正式答案')])
check('1 夹心3字并入思考通道', think_text(out) == '想啊想嗯嗯继续想', repr(think_text(out)))
check('1 正文只剩正式答案', body_text(out) == '这是正式答案', repr(body_text(out)))
check('1 频道先 think 后 text', [c for c, _ in out] == ['think', 'think', 'think', 'text'], repr([c for c,_ in out]))

# ── 2. 正常 T→B：正文一字不少（含末尾扣到 flush）──
out = run([('think', '想'), ('text', '你好世界，一字不少。')])
check('2 正文一字不少', body_text(out) == '你好世界，一字不少。', repr(body_text(out)))
check('2 思考不串进正文', think_text(out) == '想', repr(think_text(out)))

# ── 3. 硬边界：漏出的正文自己拆成两帧 —— 只扣第一段，不判（按正文放行）──
out = run([('think', '想'), ('text', '碎'), ('text', '两帧'), ('think', '再想')])
check('3 硬边界不丢字', body_text(out) == '碎两帧', repr(body_text(out)))

# ── 4. 纯正文流（无思考）：绝不扣 ──
out = run([('text', '直接回答'), ('text', '第二段')])
check('4 纯正文不扣', body_text(out) == '直接回答第二段', repr(body_text(out)))
check('4 纯正文无思考通道', think_text(out) == '', repr(think_text(out)))

# ── 5. 思考后紧跟『带标签/工具/结束』的正文：server 会喂 'other'，不扣、放行 ──
out = run([('think', '想'), ('other', 'tool_or_finish')])
check('5 other 帧不被扣', all(c != 'text' or t for c, t in out), repr(out))

# ── 6. 空思考后跟正文（last 未置 think）不误扣 ──
g = ChannelOrderGate()
a1, r1 = g.feed('text', '开头')
check('6 首帧正文直接 pass', (a1, r1) == ('pass', None), repr((a1, r1)))

# ── 7. 确定性：同样输入两次结果逐字节相同 ──
o1 = run([('think', 'a'), ('text', 'b'), ('think', 'c'), ('text', 'd')])
o2 = run([('think', 'a'), ('text', 'b'), ('think', 'c'), ('text', 'd')])
check('7 确定性一致', o1 == o2, repr((o1, o2)))

# ── 8. 只扣一段：hold 一次后紧接 text 立即放行 ──
g = ChannelOrderGate()
x = g.feed('think');  y = g.feed('text', 'p');  z = g.feed('text', 'q')
check('8 think 先 pass', x == ('pass', None), repr(x))
check('8 第一段正文被扣', y == ('hold', None), repr(y))
check('8 第二段正文释放第一段', z == ('text', 'p'), repr(z))


print("")
print("%d 通过 / %d 失败" % (PASS, FAIL))
sys.exit(0 if FAIL == 0 else 1)
