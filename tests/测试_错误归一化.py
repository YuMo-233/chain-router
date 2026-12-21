"""冒烟：上游错误文案统一归一化（client_error_message / clean_reason / clean_tried）。

以前给客户端看的 message 会把上游原始报错原文直接拼进去（如「上游拒绝了这个请求：xxx」），
原文里混着成员名、内部 ID 和各家措辞，客户端看不懂也没必要看到。现在透给客户端的原因
一律查表归一化成固定人话；上游原文只进日志和 x-router-upstream-reason 头。

跑法：python -I 测试_错误归一化.py
"""
import io
import os
import sys

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from router.core import (  # noqa: E402
    CLIENT_ERROR_MESSAGES, REASONING_LOOP_TEXT, clean_reason, clean_tried,
    client_error_message, is_reasoning_loop_text)

fails = []


def check(label, cond, extra=""):
    print(("ok   " if cond else "FAIL ") + label + (("  " + str(extra)) if extra else ""),
          flush=True)
    if not cond:
        fails.append(label)


# ---------------------------------------------------------------- A：查表
print("---- A：client_error_message 查表 ----")
for kind, want in [("transient", "上游暂时不可用，请稍后重试"),
                   ("quota", "上游额度已用尽"),
                   ("risk", "上游账号被限制"),
                   ("missing", "上游没有这个模型"),
                   ("request", "请求被上游拒绝"),
                   ("context", "请求超过上下文长度"),
                   ("auth", "上游密钥无效"),
                   ("other", "上游返回错误")]:
    check("kind=%r 返回固定文案" % kind, client_error_message(kind) == want,
          client_error_message(kind))
check("未登记/空类别走兜底", client_error_message("") == "上游返回错误" and
      client_error_message("没见过") == "上游返回错误")
check("表只登记 7 类", set(CLIENT_ERROR_MESSAGES) ==
      {"transient", "quota", "risk", "missing", "request", "context", "auth"},
      sorted(CLIENT_ERROR_MESSAGES))


# ---------------------------------------------------------------- B：clean_reason
print("---- B：clean_reason 不透上游原文 ----")
UP_TEXT = "loomy: 响应超时，请重试"
got = clean_reason(UP_TEXT)
check("不含成员名 loomy", "loomy" not in got, got)
check("不含原文「响应超时」", "响应超时" not in got, got)
check("归一化成 transient 固定文案", got == client_error_message("transient"), got)
for text, kind in [("Insufficient quota", "quota"),
                   ("account banned", "risk"),
                   ("model not found", "missing"),
                   ("context length exceeded", "request"),
                   ("invalid api key", "auth")]:
    g = clean_reason(text)
    check("原文 %r 不泄漏" % text, text.lower() not in g.lower(), g)
    check("原文 %r 归一成 %s" % (text, client_error_message(kind)),
          g == client_error_message(kind), g)
# 死循环口径只进内部排查：clean_reason 不再特判，一律走类别归一化（客户端绝不见死循环）
LOOP = "模型思考陷入死循环，连续循环体量过大，已中断这一轮"
check("思考死循环归一成类别人话（不含死循环字样）",
      clean_reason(LOOP) != REASONING_LOOP_TEXT
      and "死循环" not in clean_reason(LOOP)
      and is_reasoning_loop_text(LOOP),
      clean_reason(LOOP))


# ---------------------------------------------------------------- C：clean_tried
print("---- C：clean_tried 不透上游原文 ----")
tried = ["kimi（loomy: 响应超时，请重试）", "glm（该账号已被封禁）",
         "ds（Insufficient quota）"]
got = clean_tried(tried)
check("保留成员名", [s.split("（")[0] for s in got] == ["kimi", "glm", "ds"], got)
for s in got:
    check("明细不透原文：%s" % s,
          "loomy" not in s and "响应超时" not in s and "已被封禁" not in s
          and "Insufficient" not in s, s)
check("明细都是类别人话",
      got == ["kimi（" + client_error_message("transient") + "）",
              "glm（" + client_error_message("risk") + "）",
              "ds（" + client_error_message("quota") + "）"], got)
check("没有括号的裸成员名原样保留", clean_tried(["kimi"]) == ["kimi"],
      clean_tried(["kimi"]))
check("空列表/None 安全", clean_tried([]) == [] and clean_tried(None) == [])


# ---------------------------------------------------------------- D：源码不再拼原文
print("---- D：源码不再拼上游原文 ----")
with open(os.path.join(ROOT, "router", "core.py"), encoding="utf-8") as f:
    core_src = f.read()
with open(os.path.join(ROOT, "router", "server.py"), encoding="utf-8") as f:
    server_src = f.read()
check("core.py 不再有「上游拒绝了这个请求：」拼接",
      "上游拒绝了这个请求：" not in core_src)
check("server.py 不再有「上游拒绝了这个请求：」拼接",
      "上游拒绝了这个请求：" not in server_src)
cr_body = core_src.split("def clean_reason")[1].split("def clean_tried")[0]
ct_body = core_src.split("def clean_tried")[1].split("ERROR_WORDS")[0]
check("clean_reason 不再 return text 直通", "    return text" not in cr_body)
check("clean_tried 不再 return text 直通", "    return text" not in ct_body)
check("server.py 加了 x-router-upstream-reason 头",
      "x-router-upstream-reason" in server_src)


print("")
if fails:
    print("FAIL %d" % len(fails))
    sys.exit(1)
print("PASS 全部通过")
