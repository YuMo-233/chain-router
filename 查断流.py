"""按请求 ID 查看已有的断流取证记录。"""

import argparse
from collections import Counter
import json
from pathlib import Path
import re


DEFAULT_LOG = Path(__file__).resolve().parent / "runtime" / "stream-trace.jsonl"
STAGES = {
    "upstream": "上游",
    "after_upstream_translation": "上游协议转换后",
    "router": "网关",
    "before_client_translation": "客户端协议转换前",
    "downstream": "写入客户端连接",
    "request": "请求",
}
CAUSES = {
    "timeout": "超时",
    "connection_reset": "连接重置",
    "incomplete_read": "数据未读完整",
    "connection_error": "连接异常",
    "other": "其他错误",
}
ACTIONS = {
    "wake": "准备让原成员再试",
    "handoff": "准备换成员接手工具调用",
    "continue": "准备换成员接续正文",
    "none": "本次尝试结束",
}
PROTOCOLS = {"openai": "OpenAI", "anthropic": "Anthropic"}
ERRORS = {
    "overloaded_error": "临时过载",
    "service_unavailable": "服务暂不可用",
    "upstream_truncated": "上游提前截断",
    "member_timeout": "成员超时",
    "tool_call_incomplete": "工具调用不完整",
    "rate_limit_error": "限流",
    "insufficient_quota": "额度不足",
    "authentication_error": "身份验证失败",
}
FINISHES = {
    "stop": "正常结束",
    "length": "达到输出长度上限",
    "tool_calls": "工具调用",
    "content_filter": "内容过滤",
    "pause_turn": "暂停",
    "refusal": "拒绝",
}


def find_trace(path, request_id):
    needle = json.dumps(request_id).encode("ascii")
    for candidate in (path, path.with_name(path.name + ".1")):
        try:
            with candidate.open("rb") as source:
                for line in source:
                    if needle not in line or not line.endswith(b"\n"):
                        continue
                    try:
                        record = json.loads(line)
                    except (ValueError, RecursionError):
                        continue
                    if isinstance(record, dict) and record.get("id") == request_id:
                        return record
        except FileNotFoundError:
            continue
    return None


def count(value):
    return value if type(value) is int and value >= 0 else 0


def describe(event):
    name = event.get("event")
    if name == "dispatch":
        return "请求上游 " + PROTOCOLS.get(event.get("protocol"), "未知协议")
    if name == "attempt_end":
        if event.get("ok") is True:
            return "本次尝试成功"
        return ACTIONS.get(event.get("action"), "本次尝试结束")
    if name in ("connect_error", "read_error", "write_error"):
        operation = {"connect_error": "连接", "read_error": "读取", "write_error": "写入"}[name]
        return operation + "失败 · " + CAUSES.get(event.get("cause"), "原因未知")
    if name == "http_status":
        return f"HTTP {count(event.get('status'))}"
    if name == "error":
        reason = ERRORS.get(event.get("code")) or ERRORS.get(event.get("error_type"))
        return "收到错误帧" + (f" · {reason}" if reason else "")
    if name == "tool_delivery":
        return f"放行工具调用 · {count(event.get('frames'))} 帧"
    if name == "continuation_echo_removed":
        return f"去掉接手续写的重复开头 · {count(event.get('chars'))} 字"
    if name == "same_stream_replay_removed":
        return f"去掉同一条流的重复正文 · {count(event.get('segments'))} 段"
    finish = FINISHES.get(event.get("finish"))
    if finish:
        return "结束标记 · " + finish
    return {
        "attempt_start": "开始尝试",
        "dsml_wake": "工具残片唤醒",
        "deadline": "达到成员或组的等待时限",
        "eof": "上游关闭数据流（EOF）",
        "returned": "处理结束",
        "client_disconnected": "客户端断开",
        "exception": "处理异常",
    }.get(name)


def report(request_id, record):
    protocol = PROTOCOLS.get(record.get("client_protocol"), "未知协议")
    print(f"请求 {request_id} · 客户端 {protocol}")
    dropped = count(record.get("dropped_events"))
    if dropped:
        print(f"记录已滚动覆盖 {dropped} 个早期事件，下面只统计保留部分。")

    totals = Counter()
    for event in record["events"]:
        stage = event.get("stage")
        if stage not in STAGES:
            continue
        totals[stage] += sum(fragment.get("kind") == "text"
                             for fragment in event.get("fragments", []))
        detail = describe(event)
        if detail:
            print(f"+{count(event.get('ms')):>6} ms  "
                  f"尝试 {count(event.get('attempt'))} / 上游请求 {count(event.get('dispatch'))}  "
                  f"{STAGES[stage]} · {detail}")

    print("正文分片数")
    for stage in ("upstream", "after_upstream_translation", "before_client_translation", "downstream"):
        if stage in totals or stage in ("upstream", "downstream"):
            print(f"  {STAGES[stage]}  {totals[stage]}")


def main():
    parser = argparse.ArgumentParser(description="按请求 ID 查看断流时间、接手和正文分片数。")
    parser.add_argument("request_id", metavar="请求ID", help="响应头 x-router-request-id 或调用记录 ID")
    parser.add_argument("--log", type=Path, default=DEFAULT_LOG, help="取证文件路径，默认读取本仓库的运行目录")
    args = parser.parse_args()
    if not re.fullmatch(r"[0-9]+-[0-9]+", args.request_id):
        parser.error("请求 ID 格式应为时间戳-序号，例如 1760000000000-42")

    try:
        record = find_trace(args.log, args.request_id)
    except OSError as exc:
        parser.exit(1, f"读取取证文件失败（系统错误 {exc.errno}）。\n")
    if record is None:
        parser.exit(1, "未找到该请求。确认请求已结束、使用流式接口，且记录仍在保留范围内。\n")
    events = record.get("events")
    if record.get("version") != 1 or not isinstance(events, list) or any(not isinstance(e, dict) for e in events):
        parser.exit(1, "取证记录格式无法识别。\n")
    report(args.request_id, record)


if __name__ == "__main__":
    main()
