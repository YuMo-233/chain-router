# -*- coding: utf-8 -*-
"""思考跨供应商统一：请求侧形状 / 响应侧单选 / 换人 / 反证 / 确定性。"""
import json, os, sys, tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from router import thinking, thinking_shape

PASS, FAIL = [], []
def check(name, ok, got=None):
    (PASS if ok else FAIL).append(name)
    print(("  OK  " if ok else " FAIL ") + name + ("" if got is None else "  => %r" % (got,)))
def show(tag, obj):
    print("  [%s] %s" % (tag, json.dumps(obj, ensure_ascii=False)))

thinking_shape._STATE_PATH = os.path.join(tempfile.gettempdir(), "thinking_shape_test.json")
thinking_shape.load()
thinking_shape.clear()

DEFAULT_CONF = {"base": "http://127.0.0.1:9999/v1"}
OR_CONF = {"base": "https://openrouter.ai/api/v1"}

print("=== 1. 请求侧：历史里的思考按成员形状发（带 tools） ===")
p = {"messages": [{"role":"assistant","content":"答","reasoning_content":"想"}], "tools":[{"x":1}]}
n = thinking_shape.apply_history("fake/m0", p, DEFAULT_CONF, True)
m0 = p["messages"][0]
check("默认成员保留 reasoning_content", m0.get("reasoning_content")=="想" and "reasoning" not in m0, m0)
check("默认成员 apply_history 不改动(0 条)", n==0, n)

p2 = {"messages": [{"role":"assistant","content":"答","reasoning_content":"想"}], "tools":[{"x":1}]}
thinking_shape.observe("fake/m1", {"choices":[{"message":{"reasoning":"OR想"}}]})
n2 = thinking_shape.apply_history("fake/m1", p2, OR_CONF, True)
m1 = p2["messages"][0]
check("openrouter 族成员把思考发成 reasoning", m1.get("reasoning")=="想" and "reasoning_content" not in m1, m1)

p3 = {"messages": [{"role":"assistant","content":"答","reasoning_content":"想"}], "tools":[{"x":1}]}
thinking_shape.observe("fake/m3", {"choices":[{"message":{"content":"<thinking>标签想</thinking>答"}}]})
n3 = thinking_shape.apply_history("fake/m3", p3, {"base":"http://127.0.0.1:5555"}, True)
m3 = p3["messages"][0]
check("标签族成员内容包 <thinking>", m3.get("content")=="<thinking>想</thinking>\n答" and "reasoning_content" not in m3, m3)

p4 = {"messages": [{"role": "assistant", "content": [{"type": "thinking", "thinking": "思块", "signature": "S"}], "tool_calls": [{"id": "t", "type": "function", "function": {"name": "f", "arguments": "{}"}}]}]}
n4 = thinking_shape.apply_history("fake/m1", p4, OR_CONF, True)
m4 = p4["messages"][0]
check("Anthropic 历史 thinking block → field 成员拿到 reasoning", m4.get("reasoning")=="思块" and "reasoning_content" not in m4, m4)
check("Anthropic 历史 thinking block → content 里不再留 block", not (isinstance(m4.get("content"), list) and any(isinstance(b,dict) and b.get("type")=="thinking" for b in m4["content"])), m4.get("content"))
check("Anthropic 历史 thinking block → tool_calls 不丢", isinstance(m4.get("tool_calls"), list) and len(m4["tool_calls"])==1, m4.get("tool_calls"))
print("=== 2. Anthropic 目标：只回传本族签名，绝不伪造 ===")
thinking_shape.observe("fake/anth", {"content":[{"type":"thinking","thinking":"A","signature":"SIG_A"}]}, {"protocol":"anthropic"})
orig = [{"role":"user","content":"q"},{"role":"assistant","content":"a","reasoning_content":"想","reasoning_signature":"SIG_A"}]
conv = json.loads(json.dumps(orig))
nb = thinking_shape.apply_anthropic_blocks({"messages":conv}, orig, "fake/anth", True)
ab = conv[1]["content"]
check("anthropic 目标插回 thinking 块", nb==1 and isinstance(ab[0],dict) and ab[0]["type"]=="thinking" and ab[0]["signature"]=="SIG_A", ab)
conv2 = json.loads(json.dumps(orig))
nb2 = thinking_shape.apply_anthropic_blocks({"messages":conv2}, orig, "fake/other", True)
check("跨成员不搬运签名", nb2==0 and not any(isinstance(b,dict) and b.get("type")=="thinking" for b in conv2[1]["content"]), nb2)

print("=== 3. 响应侧单选与正文不吞 ===")
d = {"choices":[{"message":{"content":"<thinking>想</thinking>正文"}}]}
thinking.split_embedded_think(d)
mm = d["choices"][0]["message"]
check("内嵌标签 → reasoning_content=想", mm.get("reasoning_content")=="想", mm)
check("内嵌标签 → content=正文(不吞)", mm.get("content")=="正文", mm)
check("单选：content 里不再有 think 标签", "<think" not in str(mm.get("content")), mm)
d2 = {"choices":[{"message":{"content":[{"type":"text","text":"段落"}], "reasoning":"为何"}}]}
thinking.merge_thinking_into_content(d2)
c2 = d2["choices"][0]["message"]["content"]
check("合并保留数组正文", isinstance(c2,list) and any(isinstance(x,dict) and x.get("text")=="段落" for x in c2), c2)
old = thinking.CONFIG
thinking.CONFIG = {"reasoning_field":"reasoning_content"}
try:
    b = thinking.think_delta("x")
    check("think_delta 只出 reasoning_content", b == {"reasoning_content": "x"}, b)
finally:
    thinking.CONFIG = old

print("=== 4. 换人接手：成员2 收到的历史含思考 ===")
ph = {"messages":[{"role":"user","content":"q"},{"role":"assistant","content":"a","reasoning_content":"前因"}], "tools":[{"x":1}]}
thinking_shape.apply_history("fake/m2", ph, OR_CONF, True)
mh = ph["messages"][1]
check("换人后成员2 收到思考(reasoning)", mh.get("reasoning")=="前因" and "reasoning_content" not in mh, mh)

print("=== 5. 反证：近似不命中（G8） + 未知形状留痕（G10） ===")
thinking_shape.clear()
p8 = {"messages":[{"role":"assistant","content":"a","reasoning_content_v2":"x","reasoning_content":"真"}], "tools":[{"x":1}]}
t8, s8 = thinking_shape._extract(p8["messages"][0])
check("近似字段名不命中", t8=="真", t8)
sh = thinking_shape.resolve("fake/z", DEFAULT_CONF)
check("近似标签名不命中", sh["style"]=="field" and sh["source"]=="default", sh)
thinking_shape.observe("fake/unk", {"choices":[{"message":{"mystery":"weird"}}]})
sh2 = thinking_shape.resolve("fake/unk", DEFAULT_CONF)
check("未知形状回到默认、不参与回传", sh2["source"]=="default" and sh2["style"]=="field", sh2)

print("=== 6. 确定性（G7）：同输入两次逐字节相同 ===")
def mk():
    return {"messages":[{"role":"assistant","content":"答","reasoning_content":"想"}]}
a = mk(); b = mk()
thinking_shape.apply_history("fake/m1", a, OR_CONF, True)
thinking_shape.apply_history("fake/m1", b, OR_CONF, True)
check("确定性：两次 JSON 相同", json.dumps(a,sort_keys=True)==json.dumps(b,sort_keys=True), json.dumps(a,sort_keys=True))

print("")
print("%d 通过 / %d 失败" % (len(PASS), len(FAIL)))
if FAIL:
    print("失败项：" + "；".join(FAIL))
thinking_shape.clear()
sys.exit(1 if FAIL else 0)
