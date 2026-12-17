"""工具标记修复：正文里的非标工具调用标记 → 真 tool_calls。

能独立跑：python -I -X utf8 tests/测试_工具标记修复.py
全过退出码 0，有失败退出码 1。
"""
import importlib.util
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
spec = importlib.util.spec_from_file_location("tool_markup", os.path.join(ROOT, "router", "tool_markup.py"))
tm = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tm)

NL = chr(10)
FENCE = chr(96) * 3
NAMES = ["get_weather", "search_web", "read_file"]

_ok = 0
_bad = []


def eq(name, got, want):
    global _ok
    if got == want:
        _ok += 1
    else:
        _bad.append("%s" % name)
        print("FAIL %s" % name)
        print("  got = %r" % (got,))
        print("  want= %r" % (want,))


def block(name="get_weather", args='{"city":"Beijing","unit":"c"}', tag="iquest_tool_call"):
    return NL.join([
        "<" + tag + ">",
        "<arg_key>name</arg_key>",
        "<arg_value>" + name + "</arg_value>",
        "<arg_key>arguments</arg_key>",
        "<arg_value>" + args + "</arg_value>",
        "</" + tag + ">",
    ])


# ① 截图原样：命名空间前缀 + arg_key/arg_value
t = "好的，我查一下。" + block() + NL + "稍等。"
calls, cleaned, hits = tm.parse_call_blocks(t, NAMES)
eq("①calls", calls, [{"name": "get_weather", "arguments": {"city": "Beijing", "unit": "c"}}])
eq("①hits", hits, 1)
eq("①clean", cleaned, "好的，我查一下。" + NL + "稍等。")

# ② 全角尖括号 + 全角竖线 + 转义反斜杠
t2 = "<|iquest｜tool_call|>" + NL + '<arg_key>name</arg_key><arg_value>search_web</arg_value>' \
     + NL + '<arg_key>arguments</arg_key><arg_value>{"q":"x"}</arg_value>' + NL + "</|iquest｜tool_call|>"
eq("②全角/前缀", tm.parse_call_blocks(t2, NAMES)[0], [{"name": "search_web", "arguments": {"q": "x"}}])
t2b = "<" + chr(92) + "iq" + "uest_tool_call>" + NL + "<arg_key>name</arg_key><arg_value>read_file</arg_value>" \
      + NL + '<arg_key>arguments</arg_key><arg_value>{"path":"/a"}</arg_value>' + NL + "</" + chr(92) + "iquest_tool_call>"
eq("②转义反斜杠", tm.parse_call_blocks(t2b, NAMES)[0], [{"name": "read_file", "arguments": {"path": "/a"}}])

# ③ 属性形：name= + arguments=（HTML 实体引号）
t3 = '<tool_call name="read_file" arguments="{&quot;path&quot;: &quot;/a.txt&quot;}">' + NL + "</tool_call>"
eq("③属性形", tm.parse_call_blocks(t3, NAMES)[0], [{"name": "read_file", "arguments": {"path": "/a.txt"}}])

# ④ 裸 JSON 信封
t4 = "<tool_call>" + NL + '{"name": "search_web", "arguments": {"q": "x"}}' + NL + NL + "后文"
eq("④裸JSON", tm.parse_call_blocks(t4, NAMES)[0], [{"name": "search_web", "arguments": {"q": "x"}}])

# ⑤ 元素形名字 + parameters 元素
t5 = "<invoke>" + NL + "<tool_name>get_weather</tool_name>" + NL + '<parameters>{"city":"S"}</parameters>' + NL + "</invoke>"
eq("⑤元素形", tm.parse_call_blocks(t5, NAMES)[0], [{"name": "get_weather", "arguments": {"city": "S"}}])

# ⑥ 闸门一：请求没声明 tools → 一个字节都不动
eq("⑥无tools", tm.parse_call_blocks(block(), []), ([], block(), 0))

# ⑦ 闸门二：名字对不上 → 只删不造
c7, cl7, h7 = tm.parse_call_blocks(block(name="delete_all"), NAMES)
eq("⑦名字不匹配", (c7, cl7, h7), ([], "", 1))

# ⑧ 闸门三：参数是 null / 数组 → 只删不造
eq("⑧null", tm.parse_call_blocks(block(args="null"), NAMES)[0], [])
eq("⑧数组", tm.parse_call_blocks(block(args="[1,2]"), NAMES)[0], [])
eq("⑧半截JSON", tm.parse_call_blocks(block(args='{"city":'), NAMES)[0], [])

# ⑨ 代码围栏里的不动
t9 = "示例：" + NL + FENCE + NL + block() + NL + FENCE + NL + "就这样"
eq("⑨围栏", tm.parse_call_blocks(t9, NAMES), ([], t9, 0))

# ⑩ 流式：5 字符一刀切，跨帧也要攒齐
f = tm.MarkupFilter(NAMES)
out = []
s = "开头" + block() + "结尾"
i = 0
while i < len(s):
    out.append(f.feed(s[i:i + 5]))
    i += 5
out.append(f.flush())
eq("⑩流式正文", "".join(out), "开头结尾")
eq("⑩流式调用", f.take_calls(), [{"name": "get_weather", "arguments": {"city": "Beijing", "unit": "c"}}])
eq("⑩流式计数", f.dropped, 1)

# ⑪ 流式：两块标记中间夹正文，两块都要修出来、中间正文留着
f2 = tm.MarkupFilter(NAMES)
s2 = block() + "中间一句话" + block(name="search_web", args='{"q":"y"}')
o2 = "".join([f2.feed(s2[:9]), f2.feed(s2[9:23]), f2.feed(s2[23:]), f2.flush()])
eq("⑪夹正文", o2, "中间一句话")
eq("⑪两块", [c["name"] for c in f2.take_calls()], ["get_weather", "search_web"])

# ⑫ 流式：块没收尾就断流 → flush 原样吐出，一个字节都不丢
f3 = tm.MarkupFilter(NAMES)
half = block()[:len(block()) - 22]
o3 = f3.feed(half) + f3.flush()
eq("⑫未闭合原样", o3, half)

# ⑬ 开关关掉：逐字节一致
f4 = tm.MarkupFilter(NAMES, enabled=False)
eq("⑬关开关", f4.feed(s) + f4.flush(), s)
eq("⑬关开关不造", f4.take_calls(), [])

# ⑭ 围栏跨帧：帧尾只到两个反引号也要认出来
f5 = tm.MarkupFilter(NAMES)
a = "前文" + FENCE[:2]
b = FENCE[2:] + NL + block() + NL + FENCE + NL + "后文"
o5 = f5.feed(a) + f5.feed(b) + f5.flush()
eq("⑭围栏跨帧", f5.take_calls(), [])
eq("⑭围栏内标记不动", block() in o5, True)

# ⑮ as_tool_calls：形状三件套齐全
got = tm.as_tool_calls([{"name": "get_weather", "arguments": {"a": 1}}], start=2, index_base=1000)
eq("⑮形状", got, [{"id": "call_markup_2", "type": "function", "index": 1002,
                  "function": {"name": "get_weather", "arguments": '{"a": 1}'}}])

# ⑯ repair_message：追加在既有调用后面、索引接着排、finish_reason 改掉
data = {"choices": [{"finish_reason": "stop", "message": {
    "role": "assistant",
    "content": "前" + block() + "后",
    "tool_calls": [{"id": "call_0", "type": "function", "index": 0,
                    "function": {"name": "search_web", "arguments": "{}"}}],
}}]}
eq("⑯修出数", tm.repair_message(data, NAMES), (1, 1))
msg = data["choices"][0]["message"]
eq("⑯保留上游", msg["tool_calls"][0]["id"], "call_0")
eq("⑯追加", msg["tool_calls"][1]["function"]["name"], "get_weather")
eq("⑯索引不撞", [c["index"] for c in msg["tool_calls"]], [0, 1])
eq("⑯finish", data["choices"][0]["finish_reason"], "tool_calls")
eq("⑯正文清干净", msg["content"], "前后")

# ⑰ 没有标记的响应：一个字段都不动
plain = {"choices": [{"finish_reason": "stop", "message": {"role": "assistant", "content": "纯正文"}}]}
before = json.dumps(plain, ensure_ascii=False, sort_keys=True)
eq("⑰不动", tm.repair_message(plain, NAMES), (0, 0))
eq("⑰逐字节", json.dumps(plain, ensure_ascii=False, sort_keys=True), before)

# ⑱ reasoning_content 里的标记也修
data2 = {"choices": [{"finish_reason": "stop", "message": {"role": "assistant",
                                                          "content": "",
                                                          "reasoning_content": block()}}]}
tm.repair_message(data2, NAMES)
eq("⑱思考里也修", data2["choices"][0]["message"]["tool_calls"][0]["function"]["name"], "get_weather")

# ⑲ 上限：一次最多修 TOOL_MARKUP_MAX_CALLS 个
many = "".join([block() for _ in range(tm.TOOL_MARKUP_MAX_CALLS + 4)])
eq("⑲上限", len(tm.parse_call_blocks(many, NAMES)[0]), tm.TOOL_MARKUP_MAX_CALLS)

# ⑳ 正文里只是聊到这个字段名，不该被当成标记
chat = "返回体里有个 tool_calls 字段，里面是工具调用数组。"
eq("⑳不误伤", tm.parse_call_blocks(chat, NAMES), ([], chat, 0))

# ㉑ 现场样本回归（Item 382）：iquest 前缀 + 开标签后直接跟工具名 + arg_key/arg_value 成对
FIELD = ("<iquest_tool_call>run_code"
         "<arg_key>code</arg_key><arg_value>print(1)</arg_value>"
         "<arg_key>description</arg_key><arg_value>查一下</arg_value>"
         "</iquest_tool_call>")
fc, fclean, fhits = tm.parse_call_blocks(FIELD, ["run_code"])
eq("㉑命中1条", fhits, 1)
eq("㉑解出1个调用", len(fc), 1)
eq("㉑名字", fc[0]["name"] if fc else None, "run_code")
eq("㉑参数含code", "code" in (fc[0]["arguments"] if fc else {}), True)
eq("㉑参数含description", "description" in (fc[0]["arguments"] if fc else {}), True)
eq("㉑标记删净", fclean, "")

print("")
if _bad:
    print("失败 %d 项 / 通过 %d 项" % (len(_bad), _ok))
    sys.exit(1)
print("全部通过：%d 项" % _ok)
