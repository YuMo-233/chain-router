# -*- coding: utf-8 -*-
"""角色改写（developer → system）：兼容上游只认 system/user/assistant/tool。

客户端给声明了推理能力的模型会把系统提示词发成 role: developer（OpenAI 自家才认）。
兼容上游直接回 400 unsupported message role: developer，而测速/页面测试
自己拼的请求体只有 user，所以从来没撞上。网关在出口只改这一个角色名。

验证：
  - developer → system，内容 / 顺序 / 条数 / 其他字段一概不动
  - 没有 developer 时消息列表原样（不重建那个 list）
  - 客户端那份 body 不被就地改（chat() 还要拿它记账）
  - messages 缺失 / 不是 list / 混着非 dict → 不炸、原样留着
  - upstream 非 anthropic：真发出去的请求体里已经是 system
  - upstream anthropic：不走这条改写（角色交给协议翻译处理）
"""
import io
import json
import os
import sys

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from router import core

PASS = []
FAIL = []


def check(label, cond, extra=None):
    (PASS if cond else FAIL).append(label)
    print(("ok   " if cond else "FAIL ") + label
          + ("" if cond or extra is None else "  " + str(extra)))


print("---- normalize_roles 只改角色名 ----")
b = {"messages": [{"role": "developer", "content": "你是助手"},
                  {"role": "user", "content": "hi"}]}
core.normalize_roles(b)
check("developer 改成 system",
      [m["role"] for m in b["messages"]] == ["system", "user"],
      [m["role"] for m in b["messages"]])

b = {"messages": [{"role": "developer", "content": [{"type": "text", "text": "x"}],
                   "tool_calls": [], "name": "n"}]}
core.normalize_roles(b)
m0 = b["messages"][0]
check("只改 role，content/tool_calls/name 都留着",
      m0["role"] == "system" and m0["content"] == [{"type": "text", "text": "x"}]
      and m0["tool_calls"] == [] and m0["name"] == "n", m0)

b = {"messages": [{"role": "developer", "content": "a"},
                  {"role": "user", "content": "u"},
                  {"role": "developer", "content": "b"}]}
core.normalize_roles(b)
check("条数和顺序都不动",
      [m["role"] for m in b["messages"]] == ["system", "user", "system"],
      [m["role"] for m in b["messages"]])

orig = [{"role": "system", "content": "s"}, {"role": "user", "content": "hi"}]
b = {"messages": orig}
core.normalize_roles(b)
check("没有 developer 时不重建列表", b["messages"] is orig)

print("---- 缺东西 / 坏东西都不炸 ----")
cases = [("没有 messages", {}, {}),
         ("messages 是 null", {"messages": None}, {"messages": None}),
         ("messages 不是 list", {"messages": "x"}, {"messages": "x"}),
         ("列表里混着非 dict",
          {"messages": ["oops", {"role": "user", "content": "u"}]},
          {"messages": ["oops", {"role": "user", "content": "u"}]})]
for label, payload, want in cases:
    err = None
    try:
        core.normalize_roles(payload)
        ok = payload == want
    except Exception as e:
        ok, err = False, e
    check(label + "：原样留着、不抛异常", ok, err)

print("---- upstream 出口真的改写（假上游，不联网） ----")
CFG = {
    "providers": {
        "本机 OFM": {"pid": "p_22b57ee6", "base": "http://127.0.0.1:9/v1", "key": "k"},
        "官方": {"pid": "p_official", "base": "http://127.0.0.1:9/v1", "key": "k",
                "protocol": "anthropic"},
    },
    "silent_timeout": 30, "plain_first_timeout": 60, "request_timeout": 90,
}
MEMBER = "p_22b57ee6/deepseek-v4.1-flash"


class FakeResp:
    headers = {}
    status = 200
    reason = "OK"
    def read(self):
        return b'{"choices": []}'


SENT = []


def fake_urlopen(req, timeout=None):
    SENT.append(req)
    return FakeResp()


core.urllib.request.urlopen = fake_urlopen

body = {"messages": [{"role": "developer", "content": "你是助手"},
                     {"role": "user", "content": "只回复两个字：正常"}]}
core.upstream(MEMBER, body, False, cfg=CFG)
sent = json.loads(SENT[-1].data.decode("utf-8"))
check("发出去的那份已经是 system",
      [m["role"] for m in sent["messages"]] == ["system", "user"],
      [m["role"] for m in sent["messages"]])
check("客户端原 body 没被就地改",
      [m["role"] for m in body["messages"]] == ["developer", "user"],
      [m["role"] for m in body["messages"]])
check("model / stream 照旧补上",
      sent["model"] == "deepseek-v4.1-flash" and sent["stream"] is False)

print("---- anthropic 上游不走这条改写 ----")
_orig = core.anthropic_compat.openai_to_anthropic_request
core.anthropic_compat.openai_to_anthropic_request = \
    lambda payload, model, stream=None: {"model": model, "messages": payload["messages"]}
try:
    body2 = {"messages": [{"role": "developer", "content": "你是助手"},
                          {"role": "user", "content": "hi"}]}
    core.upstream("p_official/model-x", body2, False, cfg=CFG)
    sent2 = json.loads(SENT[-1].data.decode("utf-8"))
    check("角色原样交给协议翻译",
          [m["role"] for m in sent2["messages"]] == ["developer", "user"],
          [m["role"] for m in sent2["messages"]])
finally:
    core.anthropic_compat.openai_to_anthropic_request = _orig

print()
print("PASS: %d  FAIL: %d" % (len(PASS), len(FAIL)))
sys.exit(1 if FAIL else 0)
