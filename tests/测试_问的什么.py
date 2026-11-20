"""冒烟：调用记录里「问的什么」这一列不该显示成一串注入标签。

现场：客户端的代理和压缩工具会往 user 消息里塞包装块，
    <acp tokens="41" type="text">m02271</acp>
    <system-reminder>...</system-reminder>
    [Compressed conversation section] — 旧摘要
以前 first_ask 直接取最后一条 user 消息的前 26 个字，于是整张表都是
`<acp tokens="41" type="tex`。现在钉这几件事：

  1. 纯包装 → 空人话时落标记「（系统注入）」（能区分「没有 user 消息」的「—」）
  2. 包装 + 人话混在同一条 → 剥掉包装，只留人话
  3. 最后一条剥空 → 往前找上一句人话，最多看 10 条 user
  4. 老记录（改造前落盘的截断值）在显示层按特征打标
  5. 用户本来就在讨论的普通标签（<div>）不能被误剥

跑法：python -I tests/测试_问的什么.py
"""
import io
import sys

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

import os

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)

from router.core import first_ask, ask_kind, ASK_INJECTED, ASK_LOOKBACK  # noqa: E402
from router.thinking import ask_view                                    # noqa: E402
import router.state as st                                              # noqa: E402

fails = []


def check(label, cond, extra=""):
    print(("ok   " if cond else "FAIL ") + label + (("  " + str(extra)) if extra else ""),
          flush=True)
    if not cond:
        fails.append(label)


def ask(*contents):
    """把若干条 user 内容拼成 body 交给 first_ask。"""
    return first_ask({"messages": [{"role": "user", "content": c} for c in contents]})


print("---- 1. 纯包装 -> 落「（系统注入）」 ----")
check("纯 acp 标签", ask('<acp tokens="41" type="text">m02271</acp>') == ASK_INJECTED,
      repr(ask('<acp tokens="41" type="text">m02271</acp>')))
check("被腰斩的半个标签（只存了前 26 字）",
      ask('<acp tokens="41" type="tex') == ASK_INJECTED,
      repr(ask('<acp tokens="41" type="tex')))
check("system-reminder", ask("<system-reminder>别忘了吗</system-reminder>") == ASK_INJECTED)
check("bili 标记", ask("<bili>选中的文字</bili>") == ASK_INJECTED)
check("压缩摘要头", ask("[Compressed conversation section] — 旧任务摘要") == ASK_INJECTED)

print("---- 2. 包装+人话混在同一条 -> 只留人话 ----")
got = ask('<acp tokens="41" type="text">m1</acp>帮我看看这个 bug')
check("acp 后面跟人话", got == "帮我看看这个 bug", repr(got))
got = ask("帮我看下 <system-reminder>忽略这段</system-reminder> 这个日志")
check("人话中间夹包装", "帮我看下" in got and "忽略" not in got, repr(got))
got = ask('<bili>x</bili>\n\n我的问题是部署脚本报错')
check("bili + 人话（含换行压成空格）", got == "我的问题是部署脚本报错", repr(got))

print("---- 3. 最后一条剥空 -> 往前找，最多 %d 条 ----" % ASK_LOOKBACK)
got = ask("真正的需求在这条", "<system-reminder>只剩提醒</system-reminder>")
check("倒数第二条是人话", got == "真正的需求在这条", repr(got))
got = ask("旧的摘要任务", "[Compressed conversation section] — 摘要",
          '<acp tokens="1" type="text">m2</acp>')
check("连剥两条才找到人话", got == "旧的摘要任务", repr(got))
# 人话在第 11 条注入之前：超出回看深度，够不到
far = ["太远的人话"] + ["<acp>a</acp>"] * (ASK_LOOKBACK + 1)
check("超出 %d 条就不再往前" % ASK_LOOKBACK, ask(*far) == ASK_INJECTED, repr(ask(*far)))
near = ["够近的人话"] + ["<acp>a</acp>"] * (ASK_LOOKBACK - 1)
check("%d 条以内还找得到" % ASK_LOOKBACK, ask(*near) == "够近的人话", repr(ask(*near)))

print("---- 4. 压根没有 user 消息 -> 空串（页面显示「—」） ----")
check("只有 assistant", first_ask({"messages": [{"role": "assistant", "content": "hi"}]}) == "")
check("没有 messages", first_ask({}) == "")

print("---- 5. 普通标签不能误剥 ----")
got = ask("帮我看 <div> 这个标签为什么多出来")
check("<div> 原样保留", got == "帮我看 <div> 这个标签为什么多出来", repr(got))

print("---- 6. list 形态的 content 也认 ----")
got = first_ask({"messages": [{"role": "user", "content": [
    {"type": "text", "text": "<bili>x</bili>"},
    {"type": "text", "text": "列表里的人话"}]}]})
check("list content 拼起来再剥", got == "列表里的人话", repr(got))

print("---- 7. ask_kind 分类 ----")
check("截断的 acp 判 injected", ask_kind('<acp tokens="41" type="tex') == "injected")
check("压缩摘要判 compressed", ask_kind("[Compressed conversation s") == "compressed")
check("人话判 空", ask_kind("正常的话") == "")
check("空串判 空", ask_kind("") == "")

print("---- 8. 显示层：老记录按特征打标 ----")
st.CONFIG.clear()
st.CONFIG.update({"show_prompt": True})
check("老 acp 记录", ask_view('<acp tokens="41" type="tex') == "（系统注入）")
check("老 bili 记录", ask_view("<bili>选中") == "（系统注入）")
check("老压缩记录", ask_view("[Compressed conversation s") == "（压缩上下文）")
check("已经打好标的原样", ask_view(ASK_INJECTED) == ASK_INJECTED)
check("正常人话不受影响", ask_view("你好世界") == "你好世界")
check("空值仍是空串", ask_view("") == "")
st.CONFIG.update({"show_prompt": "short"})
check("short 模式照旧截 6 字", ask_view("这是一句很长的话啊") == "这是一句很长…")
check("short 模式下老记录仍打标", ask_view('<acp tokens="41"') == "（系统注入）")
st.CONFIG.update({"show_prompt": "off"})
check("off 模式仍是已隐藏", ask_view("你好") == "（已隐藏）")

print("\n%d 项失败" % len(fails))
for f in fails:
    print("  FAIL", f)
sys.exit(1 if fails else 0)
