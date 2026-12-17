# -*- coding: utf-8 -*-
"""思考形状探针：把真实函数喂上各种形状，打印实际吐出的 JSON。

报告 docs/思考字段矩阵.md 里的每一条结论都由本脚本输出生成，不手算。
跑法：python -I -X utf8 tests/思考形状探针.py
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from router import state
from router import thinking as T
from router import anthropic_compat as AC


def dump(title, obj):
    print('--- ' + title)
    print(json.dumps(obj, ensure_ascii=False, indent=1, sort_keys=True))


def cfg(**kw):
    c = dict(state.CONFIG)
    c.update({"drop_thinking": False, "merge_reasoning_content": False,
              "keep_reasoning_in_history": False, "reasoning_field": "reasoning_content",
              "split_embedded_think": True, "thinking_mode": "standard"})
    c.update(kw)
    state.CONFIG.clear()
    state.CONFIG.update(c)


SHAPES = {
    "reasoning_content": {"role": "assistant", "content": "答", "reasoning_content": "想A"},
    "reasoning": {"role": "assistant", "content": "答", "reasoning": "想B"},
    "reasoning_details": {"role": "assistant", "content": "答", "reasoning_details": [{"type": "reasoning.text", "text": "想C", "signature": "sigC"}]},
    "thinking_block": {"role": "assistant", "content": [{"type": "thinking", "thinking": "想D", "signature": "sigD"}, {"type": "text", "text": "答"}]},
    "inline_tag": {"role": "assistant", "content": "<think>想E</think>答E"},
    "signature_fields": {"role": "assistant", "content": "答", "reasoning_content": "想F", "reasoning_signature": "sigF", "thought_signature": "tsF", "extra_content": {"anthropic": {"signature": "sigG"}}},
}


def probe_request_side():
    print("===== 1. 请求侧清洗（strip_reasoning_from_history）")
    for use_tools in (False, True):
        for keep in (False, True):
            for name, msg in SHAPES.items():
                cfg(keep_reasoning_in_history=keep)
                body = {"messages": [{"role": "user", "content": "问"}, dict(msg)]}
                if use_tools:
                    body["tools"] = [{"type": "function", "function": {"name": "f", "parameters": {}}}]
                T.strip_reasoning_from_history(body)
                dump("tools=%s keep_history=%s 历史=%s" % (use_tools, keep, name),
                     body)


def probe_field_choice():
    print("===== 2. 出口字段单选（think_delta / think_frame_bytes）")
    for field in ("reasoning_content", "reasoning"):
        for drop in (False, True):
            cfg(reasoning_field=field, drop_thinking=drop)
            print("--- field=%s drop=%s think_delta=%r frame=%r"
                  % (field, drop, T.think_delta("想"),
                     (T.think_frame_bytes("想", "m") or b"")[:60]))


def probe_merge():
    print("===== 3. 反向合并（merge_thinking_into_content）")
    cfg(merge_reasoning_content=True)
    data = {"choices": [{"index": 0, "message": {"role": "assistant", "content": "答",
                         "reasoning_content": "想", "reasoning": "想2"}}]}
    T.merge_thinking_into_content(data)
    dump("merge 后", data)


def probe_read_side():
    print("===== 4. 读侧双认（thinking_text）")
    for name, msg in SHAPES.items():
        print("--- %s -> %r" % (name, T.thinking_text(msg)))


def probe_anthropic_io():
    print("===== 5. 跨协议：Anthropic 入口（方向A）请求侧")
    print("available:", AC.available(), "available_b:", AC.available_b())
    if AC.available():
        req = {"model": "m", "max_tokens": 64, "stream": False,
               "messages": [{"role": "user", "content": "问"},
                            {"role": "assistant", "content": [
                                {"type": "thinking", "thinking": "想", "signature": "sig"},
                                {"type": "text", "text": "答"}]}]}
        try:
            dump('Anthropic 历史(thinking block+signature) -> OpenAI 请求',
                 AC.anthropic_to_openai_request(req))
        except Exception as e:
            print('--- 转换失败:', e)
    if AC.available_b():
        oai = {"model": "m", "stream": False,
               "messages": [{"role": "user", "content": "问"},
                            {"role": "assistant", "content": "答", "reasoning_content": "想",
                             "reasoning_details": [{"type": "reasoning.text", "text": "想", "signature": "sig"}]}]}
        try:
            dump('OpenAI 历史(reasoning_content+details) -> Anthropic 请求',
                 AC.openai_to_anthropic_request(oai, 'm', False))
        except Exception as e:
            print('--- 转换失败:', e)


def probe_anthropic_resp():
    print("===== 6. 跨协议响应侧")
    if AC.available():
        oai_resp = {"id": "x", "object": "chat.completion", "created": 0, "model": "m",
                    "choices": [{"index": 0, "finish_reason": "stop", "message": {
                        "role": "assistant", "content": "答", "reasoning_content": "想"}}]}
        try:
            dump('OpenAI 响应(平铺 reasoning_content) -> Anthropic Message',
                 AC.openai_to_anthropic_response(oai_resp))
        except Exception as e:
            print('--- 转换失败:', e)
    if AC.available_b():
        anth = {"id": "msg_1", "type": "message", "role": "assistant", "model": "m",
                "content": [{"type": "thinking", "thinking": "想", "signature": "sig-1"},
                            {"type": "text", "text": "答"}],
                "stop_reason": "end_turn", "stop_sequence": None,
                "usage": {"input_tokens": 3, "output_tokens": 4}}
        try:
            dump('Anthropic 响应(thinking+signature) -> OpenAI 响应',
                 AC.anthropic_to_openai_response(anth))
        except Exception as e:
            print('--- 转换失败:', e)


def main():
    probe_request_side()
    probe_field_choice()
    probe_merge()
    probe_read_side()
    probe_anthropic_io()
    probe_anthropic_resp()


if __name__ == '__main__':
    main()