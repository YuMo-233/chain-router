# -*- coding: utf-8 -*-
"""会话指纹：调用记录里「这条属于哪个会话」，靠请求内容自算，不依赖中间代理。

测的是三步认人法：
  ① 自报身份（metadata.user_id / session_id / 头 x-session-id 等）
  ② 开头锚点（前 3 条有内容消息的哈希）
  ③ 尾巴锚点（后 5 条消息的哈希，开头被压缩改写时兜底）
外加：登记表落盘读回、过期清理、上限淘汰、_write 不在锁内调用（自锁死回归）。
"""
import io
import os
import shutil
import sys
import tempfile
import time

# emoji 有代理对字符，Windows 控制台默认 GBK 打不出来——统一转 UTF-8
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import router.state as st

PASS = []
FAIL = []


def check(label, cond, extra=None):
    (PASS if cond else FAIL).append(label)
    print(("ok   " if cond else "FAIL ") + label + ("" if cond or extra is None else "  " + str(extra)))


def msgs(*pairs):
    return [{"role": r, "content": c} for r, c in pairs]


# ---------- 单元：三步认人 ----------
tmp = tempfile.mkdtemp()
st.SESSIONS_PATH = os.path.join(tmp, "sessions.json")
st.SESSIONS.clear()

from router import sessions as SS

b1 = {"messages": msgs(
    ("system", "You are helpful."),
    ("user", "第一轮问题"),
    ("assistant", "第一轮回答"),
    ("user", "第二轮问题"),
)}
s1 = SS.session_id(b1)
check("首轮发 6 位短号", len(s1) == 6 and s1 != "", s1)
check("短号是十六进制", all(c in "0123456789abcdef" for c in s1), s1)

b2 = {"messages": b1["messages"] + msgs(("assistant", "第二轮回答"), ("user", "第三轮问题"))}
check("追加一轮仍认出同一会话", SS.session_id(b2) == s1)

b_new = {"messages": msgs(("system", "other"), ("user", "完全不同的问题"))}
s4 = SS.session_id(b_new)
check("新对话发新号", s4 != s1 and len(s4) == 6, (s1, s4))

# 头锚点被压缩改写：开头换掉了，尾巴还留着 → 靠尾巴认出
b3 = {"messages": msgs(
    ("system", "[Compressed conversation] 新的开头"),
    ("user", "<acp tokens=\"1\" type=\"text\">m00001</acp>"),
    ("user", "第一轮问题"),
    ("assistant", "第一轮回答"),
    ("user", "第二轮问题"),
    ("assistant", "第二轮回答"),
    ("user", "第三轮问题"),
)}
check("开头被压缩改写，尾巴锚点兜底认出", SS.session_id(b3) == s1)

# A→B→A 交替：头锚点还在登记表里 → 认出 A
check("A→B→A 交替仍认出 A", SS.session_id(b1) == s1)

# ---------- 自报身份 ----------
b_self = {"metadata": {"user_id": "user_abc__session_xyz"},
          "messages": msgs(("user", "内容随便"))}
sa = SS.session_id(b_self)
sb = SS.session_id({"metadata": {"user_id": "user_abc__session_xyz"},
                    "messages": msgs(("user", "内容完全不同 2"))})
check("自报身份跨内容稳定", sa == sb and len(sa) == 6, (sa, sb))
check("自报身份与内容指纹互不相干", sa != s1)

# 头部自报
h = {"x-claude-code-session-id": "sess-from-header"}
sc1 = SS.session_id({"messages": msgs(("user", "A"))}, h)
sc2 = SS.session_id({"messages": msgs(("user", "B"))}, h)
check("请求头自报身份也稳定", sc1 == sc2 and len(sc1) == 6, (sc1, sc2))

# ---------- 边界 ----------
check("空请求给空串", SS.session_id({"messages": []}) == "")
check("None 给空串", SS.session_id(None) == "")
check("没有 messages 给空串", SS.session_id({"model": "x"}) == "")

# ---------- 落盘读回 ----------
SS._flush()
n_before = len(st.SESSIONS)
st.SESSIONS.clear()
SS.load_sessions()
check("落盘后重启读回，短号不变", len(st.SESSIONS) == n_before and s1 in st.SESSIONS,
      (n_before, len(st.SESSIONS)))
check("读回后同请求仍认出原号", SS.session_id(b2) == s1)

# ---------- 过期清理 ----------
st.SESSIONS.clear()
b_old = {"messages": msgs(("user", "很久以前的会话"))}
sid_old = SS.session_id(b_old)
rec = st.SESSIONS[sid_old]
rec["last"] = time.time() - st.SESSION_TTL - 10
sid_fresh = SS.session_id(b_new)
check("过期会话被清掉，不再占着登记表", sid_old not in st.SESSIONS, sid_old)
# 短号是内容算出来的，过期清掉后再来一次还是同一个号——
# 这正是「重启后同会话照样对得上」的那条设计
check("短号随内容固定，过期清掉也不变", SS.session_id(b_old) == sid_old)

# ---------- 上限淘汰 ----------
st.SESSIONS.clear()
for i in range(st.SESSIONS_KEEP + 30):
    SS.session_id({"messages": msgs(("user", "会话编号 %d" % i))})
check("超过上限会淘汰", len(st.SESSIONS) <= st.SESSIONS_KEEP, len(st.SESSIONS))

# ---------- 自锁死回归：_save_throttled 必须能在 session_id 内部被调 ----------
st.SESSIONS.clear()
t0 = time.time()
sid = SS.session_id({"messages": msgs(("user", "自锁死回归样本"))})
dt = time.time() - t0
check("session_id 不自锁死（2 秒内返回）", dt < 2.0, "%.2fs" % dt)
check("回归样本也拿到短号", len(sid) == 6, sid)

# ---------- emoji：给会话一张脸 ----------
st.SESSIONS.clear()
e1 = SS.session_id({"messages": msgs(("user", "会话一号"))})
em1 = st.SESSIONS[e1].get("emoji")
check("会话第一次露面就认领 emoji", em1 in SS.EMOJI_POOL, em1)
e2 = SS.session_id({"messages": msgs(("user", "会话二号"))})
em2 = st.SESSIONS[e2].get("emoji")
check("两个会话拿到不同的 emoji", em1 and em2 and em1 != em2, (em1, em2))
check("emoji_of 查得到、查不到给空串",
      SS.emoji_of(e1) == em1 and SS.emoji_of("没这个号") == "" and SS.emoji_of(None) == "")

# 同一会话往后长一轮：emoji 不换（这里得真的把历史叠上去，换个说法就是新会话了）
e1_next = SS.session_id({"messages": msgs(("user", "会话一号"), ("assistant", "回答"),
                                          ("user", "接着问"))})
check("同一会话 emoji 永久固定", e1_next == e1 and SS.emoji_of(e1_next) == em1,
      (e1, e1_next, SS.emoji_of(e1_next)))

# 落盘读回：emoji 跟着登记表一起存
SS._flush()
st.SESSIONS.clear()
SS.load_sessions()
check("落盘读回后 emoji 还在", SS.emoji_of(e1) == em1, SS.emoji_of(e1))

# 池子够大：登记表上限 200，池子至少这个数，保证一人一个不撞
check("emoji 池子不少于会话上限", len(SS.EMOJI_POOL) >= st.SESSIONS_KEEP,
      "%d vs %d" % (len(SS.EMOJI_POOL), st.SESSIONS_KEEP))
check("池子里没有重复", len(set(SS.EMOJI_POOL)) == len(SS.EMOJI_POOL))

# 淘汰回收：最久没见的会话被挤掉后，它的 emoji 回到空闲池、能被新会话领走
# （分配是随机的，只验「重新领到了一个」，不验拿到同一个）
st.SESSIONS.clear()
first = SS.session_id({"messages": msgs(("user", "第一个会话"))})
first_emoji = SS.emoji_of(first)
st.SESSIONS.pop(first)
again = SS.session_id({"messages": msgs(("user", "重新来的会话"))})
check("淘汰后 emoji 能被重新领走", SS.emoji_of(again) in SS.EMOJI_POOL,
      (first_emoji, SS.emoji_of(again)))

SS._flush()
SS._DIRTY[0] = False        # 目录马上要删了，别让退出时的兜底写入刷一条假报错
shutil.rmtree(tmp, ignore_errors=True)

print("\n通过 %d 项，失败 %d 项" % (len(PASS), len(FAIL)))
sys.exit(1 if FAIL else 0)
