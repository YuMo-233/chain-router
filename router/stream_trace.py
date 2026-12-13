"""流式请求取证。只落盘固定事件、计数和单次请求内可比对的指纹。"""
import hashlib
import http.client
import json
import os
import secrets
import threading
import time
import urllib.error
from collections import deque

from .state import RUNTIME_DIR


TRACE_PATH = os.path.join(RUNTIME_DIR, 'stream-trace.jsonl')
TRACE_BYTES = 32 * 1024 * 1024
# 只保留末尾 1024 个元数据事件。实测满 12000 事件约占 7.8 MB，
# 64 路长思考仅诊断缓存就会多吃约 500 MB；截断点后的接手看末尾窗口足够。
TRACE_EVENTS = 1024
FRAME_TOOLS = 8
_FILE_LOCK = threading.Lock()

_EVENT_TYPES = frozenset((
    'message_start', 'message_delta', 'message_stop', 'content_block_start',
    'content_block_delta', 'content_block_stop', 'ping',
))
_FINISH = {
    'stop': 'stop', 'end_turn': 'stop', 'stop_sequence': 'stop',
    'length': 'length', 'max_tokens': 'length', 'tool_calls': 'tool_calls',
    'function_call': 'tool_calls', 'tool_use': 'tool_calls',
    'content_filter': 'content_filter', 'pause_turn': 'pause_turn', 'refusal': 'refusal',
}
_ERROR_TYPES = frozenset((
    'server_error', 'api_error', 'internal_server_error', 'overloaded_error', 'service_unavailable',
    'upstream_error', 'upstream_truncated', 'member_timeout', 'tool_call_incomplete',
    'upstream_repetition', 'reasoning_loop', 'rate_limit_error', 'insufficient_quota',
    'authentication_error', 'invalid_request_error', 'permission_error', 'not_found_error',
    'transient', 'quota', 'auth', 'risk', 'missing', 'request', 'context', 'other',
))


def _mapping(value):
    return value if isinstance(value, dict) else {}


def _label(value, allowed):
    return value if isinstance(value, str) and value in allowed else 'unknown'


def transport_failure(exc):
    if isinstance(exc, urllib.error.URLError):
        exc = exc.reason
    if isinstance(exc, TimeoutError):
        return 'timeout'
    if isinstance(exc, ConnectionResetError):
        return 'connection_reset'
    if isinstance(exc, http.client.IncompleteRead):
        return 'incomplete_read'
    if isinstance(exc, (ConnectionError, http.client.HTTPException, OSError)):
        return 'connection_error'
    return 'other'


class StreamTrace:
    def __init__(self, request_id, client_protocol):
        self.request_id = request_id
        self.client_protocol = client_protocol
        self.started_ms = int(time.time() * 1000)
        self.started = time.monotonic()
        self.events = deque(maxlen=TRACE_EVENTS)
        self.key = secrets.token_bytes(32)
        self.attempt = 0
        self.dispatch = 0
        self.upstream_protocol = 'openai'
        self.seq = 0
        self._lock = threading.Lock()

    def event(self, stage, event, **fields):
        """调用方只传代码内定义的标签和计数。上游字段只从 frame 进入。"""
        with self._lock:
            self.seq += 1
            self.events.append(dict(seq=self.seq, ms=int((time.monotonic() - self.started) * 1000),
                                    stage=stage, event=event, attempt=self.attempt,
                                    dispatch=self.dispatch, **fields))

    def connect(self, protocol):
        self.dispatch += 1
        self.upstream_protocol = protocol
        self.event('upstream', 'dispatch', protocol=protocol)

    def _fragment(self, fragments, kind, text):
        if isinstance(text, str) and text:
            digest = hashlib.blake2b(text.encode('utf-8', 'surrogatepass'),
                                     key=self.key, digest_size=16).hexdigest()
            fragments.append(dict(kind=kind, chars=len(text), fp=digest))

    def frame(self, stage, payload, obj=None):
        """只提取协议元数据。相同的文本片段经两种协议转换后仍有相同指纹。"""
        if payload == b'[DONE]':
            self.event(stage, 'done')
            return
        if obj is None:
            try:
                obj = json.loads(payload)
            except (ValueError, RecursionError):
                self.event(stage, 'invalid_frame', bytes=len(payload))
                return
        if not isinstance(obj, dict):
            self.event(stage, 'invalid_frame', bytes=len(payload))
            return
        fragments = []
        fields = {}
        event_type = obj.get('type')
        if 'error' in obj or event_type == 'error':
            err = _mapping(obj.get('error'))
            self.event(stage, 'error', code=_label(err.get('code'), _ERROR_TYPES),
                       error_type=_label(err.get('type'), _ERROR_TYPES))
            return
        if isinstance(event_type, str) and event_type in _EVENT_TYPES:
            delta = _mapping(obj.get('delta'))
            block = _mapping(obj.get('content_block'))
            self._fragment(fragments, 'text', delta.get('text') or block.get('text'))
            self._fragment(fragments, 'thinking', delta.get('thinking') or block.get('thinking'))
            self._fragment(fragments, 'tool_input', delta.get('partial_json'))
            self._fragment(fragments, 'tool_name', block.get('name'))
            finish = delta.get('stop_reason')
        else:
            event_type = 'chunk'
            choices = obj.get('choices')
            choice = _mapping(choices[0]) if isinstance(choices, list) and choices else {}
            delta = _mapping(choice.get('delta'))
            self._fragment(fragments, 'text', delta.get('content'))
            self._fragment(fragments, 'thinking', delta.get('reasoning_content') or delta.get('reasoning'))
            calls = delta.get('tool_calls')
            if not isinstance(calls, list):
                calls = [{'function': delta['function_call']}] if 'function_call' in delta else []
            for call in calls[:FRAME_TOOLS]:
                function = _mapping(_mapping(call).get('function'))
                self._fragment(fragments, 'tool_name', function.get('name'))
                self._fragment(fragments, 'tool_input', function.get('arguments'))
            if len(calls) > FRAME_TOOLS:
                fields['omitted_calls'] = len(calls) - FRAME_TOOLS
            finish = choice.get('finish_reason')
        if finish:
            fields['finish'] = _FINISH.get(_label(finish, _FINISH), 'unknown')
        if fragments:
            fields['fragments'] = fragments
        self.event(stage, event_type, bytes=len(payload), **fields)

    def output(self, stage, data):
        for line in data.splitlines():
            if line.startswith(b'data:'):
                self.frame(stage, line[5:].strip())

    def finish(self):
        path = TRACE_PATH
        row = dict(version=1, id=self.request_id, started_ms=self.started_ms,
                   client_protocol=self.client_protocol, dropped_events=self.seq - len(self.events),
                   events=list(self.events))
        line = json.dumps(row, separators=(',', ':')).encode('ascii') + b'\n'
        try:
            with _FILE_LOCK:
                if os.path.exists(path) and os.path.getsize(path) + len(line) > TRACE_BYTES:
                    os.replace(path, path + '.1')
                with open(path, 'ab') as out:
                    out.write(line)
        except OSError:
            # 取证文件不可写时，流式请求照常运行。
            pass
