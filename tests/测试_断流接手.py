"""用本地假上游切断真实 HTTP 流，检查客户端和下一次上游请求。

跑法：python -I tests/测试_断流接手.py
"""
import json
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SAID = '我来帮你查天气。'


def frame(content=None, *, tool=None, finish=None, **delta):
    if content is not None:
        delta['content'] = content
    if tool:
        delta['tool_calls'] = [tool]
    return {'id': 'chatcmpl-test', 'object': 'chat.completion.chunk',
            'choices': [{'index': 0, 'delta': delta, 'finish_reason': finish}]}


def tool(args, name='', idx=0):
    t = {'index': idx, 'function': {'arguments': args}}
    if name:
        t.update(id='call_' + str(idx), type='function')
        t['function']['name'] = name
    return t


PART = frame(tool=tool('{"city":"断', 'weather'))
GOOD = frame(tool=tool('{"city":"北京"}', 'weather'))
END = frame(finish='tool_calls')
RESET = {'error': {'message': 'model request failed: read ECONNRESET', 'type': 'server_error'}}
RESET_SOCKET = object()
DONE = '[DONE]'
FULL = [GOOD, END, DONE]
TEXT_RUNS = (
    ("现在按", " A", " 方案改", "场景脚本", "：联盟", "取样", "取", "两个", "非盟主成员",
     "，交战对", "含盟主，", "为了不让「", "盟色", "=盟", "主王国色」撞上", "判", "据。\n\n"),
    ("判", "据工具", "自", "检已通过（", "`problems: []`）。", "接下来提交并推", "送到", "云端运行", "验证。"),
    ("主人", "问了两", "件事，我自己", "查代码回答", "，不派", "活。"),
)


class Fake(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        model = body['model']
        calls = self.server.calls.setdefault(model, [])
        calls.append(body)
        scripts = self.server.scripts[model]
        events = scripts[min(len(calls), len(scripts)) - 1]
        if isinstance(events, int):
            self.send_error(events)
            return
        self.send_response(200)
        self.send_header('Content-Type', 'text/event-stream')
        self.end_headers()
        for event in events:
            if event is RESET_SOCKET:
                time.sleep(.15)
                linger = struct.pack('hh' if sys.platform == 'win32' else 'ii', 1, 0)
                self.connection.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, linger)
                self.connection.close()
                return
            if isinstance(event, (int, float)):
                time.sleep(event)
                continue
            data = DONE if event == DONE else json.dumps(event, ensure_ascii=False)
            self.wfile.write(('data: ' + data + '\n\n').encode())
        # 不补结束标记。脚本在任意一帧结束，网关就会遇到 EOF。


class RecoveryTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.root = Path(tmp.name)
        shutil.copytree(ROOT / 'router', cls.root / 'router', ignore=shutil.ignore_patterns('__pycache__'))
        shutil.copy(ROOT / 'chain_router.py', cls.root)
        up = ThreadingHTTPServer(('127.0.0.1', 0), Fake)
        cls.addClassCleanup(up.server_close)
        up.scripts, up.calls = {}, {}
        cls.up = up
        threading.Thread(target=up.serve_forever, daemon=True).start()
        cls.addClassCleanup(up.shutdown)
        with socket.socket() as s:
            s.bind(('127.0.0.1', 0))
            port = s.getsockname()[1]
        cls.url = f'http://127.0.0.1:{port}'
        cases = [s for s in dir(cls) if s.startswith('test_')]
        cfg = {'listen_port': port, 'listen_key': 'test', 'chain_timeout': 9,
               'silent_timeout': 3, 'inline_retry': 2, 'inline_retry_wait': 0,
               'session_affinity': False, 'hold_tool_calls': True,
               'providers': {'fake': {'base': f'http://127.0.0.1:{up.server_port}/v1', 'key': 'k'}},
               'chains': {c: [f'fake/{c}_{i}' for i in range(3)] for c in cases}}
        (cls.root / 'config.json').write_text(json.dumps(cfg), encoding='utf-8')
        proc = subprocess.Popen([sys.executable, '-X', 'utf8', 'chain_router.py', '--no-browser'],
                                cwd=cls.root, stdout=subprocess.DEVNULL)
        cls.addClassCleanup(proc.wait, 5)
        cls.addClassCleanup(proc.terminate)
        for _ in range(100):
            try:
                with urllib.request.urlopen(cls.url + '/healthz', timeout=1):
                    return
            except OSError:
                if proc.poll() is not None:
                    break
                time.sleep(.1)
        raise RuntimeError('测试网关没有启动')

    def request(self, first, second=(FULL,), third=(FULL,), *, messages=False):
        case = self._testMethodName
        models = [f'{case}_{i}' for i in range(3)]
        self.up.scripts.update(zip(models, (first, second, third)))
        body = {'model': case, 'stream': True, 'max_tokens': 100,
                'messages': [{'role': 'user', 'content': '查天气'}]}
        path = '/v1/messages' if messages else '/v1/chat/completions'
        req = urllib.request.Request(self.url + path, data=json.dumps(body).encode(),
                                     headers={'Authorization': 'Bearer test', 'Content-Type': 'application/json'})
        # 首次调用 Messages 入口会加载协议转换依赖，测试客户端要等它加载完。
        with urllib.request.urlopen(req, timeout=45 if messages else 20) as resp:
            self.request_id = resp.headers.get('x-router-request-id')
            raw = resp.read().decode()
        self.calls = [self.up.calls.get(k, []) for k in models]
        self.assertNotIn('HTTP/1.', raw)
        self.assertEqual(raw.count('event: message_stop' if messages else DONE), 1, raw)
        data = [json.loads(s[5:]) for s in raw.splitlines() if s.startswith('data:') and DONE not in s]
        self.errors = [e['error'] for e in data if e.get('error')]
        self.choices = [c for e in data for c in e.get('choices', [])]
        self.text = ''.join(c['delta'].get('content', '') for c in self.choices)
        self.tools = [t for c in self.choices for t in c['delta'].get('tool_calls', [])]
        self.assertNotIn('断', ''.join(t['function'].get('arguments', '') for t in self.tools))
        return data

    def check_tool(self, text=SAID):
        self.assertFalse(self.errors)
        self.assertEqual(self.text, text)
        self.assertEqual([t['function']['name'] for t in self.tools if t['function'].get('name')], ['weather'])
        self.assertEqual(json.loads(''.join(t['function']['arguments'] for t in self.tools)), {'city': '北京'})
        self.assertEqual([c['finish_reason'] for c in self.choices if c.get('finish_reason')], ['tool_calls'])

    def test_mixed(self):
        self.request([[frame(SAID), PART], [PART]], [[frame(SAID), *FULL]])
        self.check_tool()
        self.assertEqual(list(map(len, self.calls)), [2, 1, 0])
        for call in (self.calls[0][1], self.calls[1][0]):
            msgs = call['messages']
            self.assertEqual(msgs[-2], {'role': 'assistant', 'content': SAID})
            self.assertIn('工具调用没有完整发出', msgs[-1]['content'])
            self.assertEqual(len(msgs), 3)

    def test_wake_unavailable(self):
        self.request([[frame(SAID), PART, END, DONE], 502], [503], [FULL])
        self.check_tool()
        self.assertEqual(list(map(len, self.calls)), [2, 1, 1])
        self.assertEqual(self.calls[2][0]['messages'][-2]['content'], SAID)

    def test_tool_error(self):
        self.request([[frame(SAID), PART, RESET], [PART, RESET]])
        self.check_tool()
        events = self.trace('model request failed: read ECONNRESET', '{"city":"断', 'weather')
        self.assertEqual(sum(e['event'] == 'error' and e['stage'] == 'upstream' for e in events), 2)
        self.assertEqual(sum(e['event'] == 'error' and e['stage'] == 'downstream' for e in events), 0)
        self.assertEqual(list(map(len, self.calls)), [2, 1, 0])

    def test_empty_wake(self):
        self.request([[frame(SAID), PART], [frame(finish='stop'), DONE]])
        self.check_tool()

    def test_thinking_only_wake(self):
        self.request([[frame(SAID), PART],
                      [frame(reasoning_content='接手但没生成结果'), frame(finish='stop'), DONE]])
        self.check_tool()
        self.assertEqual(list(map(len, self.calls)), [2, 1, 0])

    def test_tool_and_matching_text_same_frame(self):
        self.request([[frame(SAID, tool=tool('{', 'weather'))], [PART]],
                     [[frame(SAID, tool=tool('{"city":"北京"}', 'weather'), finish='tool_calls'), DONE]])
        self.check_tool()

    def test_mixed_frame_text_survives_reset(self):
        extra = '接下来查北京的天气。'
        mixed = frame(extra, tool=tool('{"city":"断', 'weather'))
        self.request([[frame(SAID), mixed, RESET_SOCKET], [PART]])
        self.check_tool(SAID + extra)
        self.assertEqual(list(map(len, self.calls)), [2, 1, 0])
        for call in (self.calls[0][1], self.calls[1][0]):
            self.assertEqual(call['messages'][-2], {'role': 'assistant', 'content': SAID + extra})

    def test_mixed_frame_buffered_text_survives_handoff(self):
        prefix = '我先检查这个表达式：x '
        partial = tool('{"city":"断', 'weather')
        self.request([[frame(prefix), PART, RESET_SOCKET], [frame('<', tool=partial), RESET_SOCKET]],
                     [[frame(' y。'), *FULL]])
        self.check_tool(prefix + '< y。')
        self.assertEqual(list(map(len, self.calls)), [2, 1, 0])
        self.assertEqual(self.calls[0][1]['messages'][-2], {'role': 'assistant', 'content': prefix})
        self.assertEqual(self.calls[1][0]['messages'][-2], {'role': 'assistant', 'content': prefix + '<'})

    def test_thinking(self):
        self.request([[frame(reasoning_content='只用于本次生成'), PART], [PART]])
        self.check_tool('')
        self.assertNotIn('只用于本次生成', str(self.calls[1][0]))

    def test_last_fragment_with_finish(self):
        self.request([[frame(tool=tool('{"city":', 'weather')),
                       frame(tool=tool('"北京"}'), finish='tool_calls'), DONE]])
        self.check_tool('')
        self.assertEqual(list(map(len, self.calls)), [1, 0, 0])

    def test_two_tools_one_partial(self):
        self.request([[frame(SAID), GOOD, frame(tool=tool('{', 'other', 1)), END, DONE]])
        self.check_tool()
        self.assertEqual(list(map(len, self.calls)), [2, 1, 0])

    def test_after_delivery(self):
        self.request([[GOOD, END, RESET]])
        self.assertEqual(len(self.tools), 1)
        self.assertEqual(len(self.errors), 1)
        self.assertEqual(list(map(len, self.calls)), [1, 0, 0])

    def test_messages(self):
        events = self.request([[frame(SAID), PART], [PART]], messages=True)
        self.assertFalse(self.errors)
        self.assertEqual(sum(e.get('content_block', {}).get('type') == 'tool_use' for e in events), 1)
        self.assertEqual(events[-2]['delta']['stop_reason'], 'tool_use')

    def test_text(self):
        said = '今天北京的天气很好，非常适合去'
        self.request([[frame(said)]], [[frame(said), frame('公园。'), frame(finish='stop'), DONE]])
        self.assertFalse(self.errors)
        self.assertEqual(self.text, said + '公园。')
        self.assertEqual(self.results(), ['成功（断流续写）'])

    def results(self):
        rows = (self.root / 'runtime' / 'calls.jsonl').read_text(encoding='utf-8').splitlines()
        return [r['result'] for r in map(json.loads, rows) if r['group'] == self._testMethodName]

    def test_text_reset_then_overload(self):
        first = '天气预报显示接下来半天有'
        extra = '间歇小雨，'
        overload = {'error': {'message': 'overloaded', 'type': 'overloaded_error'}}
        self.request([[frame(first), {'error': {'message': 'read ECONNRESET'}}]],
                     [[frame(first), frame(extra), overload]],
                     [[frame(first + extra + '出门记得带伞。', finish='stop'), DONE]])
        self.assertFalse(self.errors)
        self.assertEqual(self.text, first + extra + '出门记得带伞。')
        self.assertEqual(self.calls[2][0]['messages'][-1]['content'], first + extra)
        self.assertEqual(self.results(), ['成功（断流续写）'])

    def test_text_hard_error(self):
        self.request([[frame(SAID), {'error': {'message': '余额不足', 'type': 'insufficient_quota'}}]])
        self.assertEqual(self.text, SAID)
        self.assertEqual(len(self.errors), 1)
        self.assertEqual(list(map(len, self.calls)), [1, 0, 0])

    def test_text_read_timeout(self):
        first = '这段已经发给客户端，后面还要继续'
        self.request([[frame(first), 3.5]],
                     [[frame(first), frame('写完。', finish='stop'), DONE]])
        self.assertFalse(self.errors)
        self.assertEqual(self.text, first + '写完。')

    def test_text_connection_reset(self):
        first = '这一段已经收到，连接断了以后'
        self.request([[frame(first), RESET_SOCKET]],
                     [[frame(first), frame('接着说。', finish='stop'), DONE]])
        self.assertFalse(self.errors)
        self.assertEqual(self.text, first + '接着说。')
        self.assertEqual(self.calls[1][0]['messages'][-1]['content'], first)
        self.assertEqual(list(map(len, self.calls)), [1, 1, 0])

    def test_long_prefix_echo(self):
        first = '这是已经发给客户端的整段正文。' * 32
        self.request([[frame(first), RESET]],
                     [[frame(first[:307]), frame(first[307:]), frame('续写完成。', finish='stop'), DONE]])
        self.assertFalse(self.errors)
        self.assertEqual(self.text, first + '续写完成。')

    def test_handoff_exhausted(self):
        denied = {'error': {'message': 'invalid api key', 'type': 'authentication_error'}}
        self.request([[frame(SAID), PART], [denied]], [[denied]], [[denied]])
        self.assertEqual(self.text, SAID)
        self.assertFalse(self.tools)
        self.assertEqual(len(self.errors), 1)
        self.assertEqual(self.results(), ['截断'])

    def test_exact_replay_with_reasoning(self):
        chunks = [frame(text) for text in TEXT_RUNS[0]]
        self.request([[*chunks, frame(reasoning_content='再检查场景'), *chunks, *FULL]])
        self.check_tool(''.join(TEXT_RUNS[0]))
        self.assertEqual(list(map(len, self.calls)), [1, 0, 0])
        events = self.trace('再检查场景')
        fingerprints = {stage: [f['fp'] for e in events if e['stage'] == stage
                                for f in e.get('fragments', []) if f['kind'] == 'text']
                        for stage in ('upstream', 'downstream')}
        self.assertEqual(fingerprints['upstream'], fingerprints['downstream'] * 2)

    def test_exact_replay_without_separator(self):
        chunks = [frame(text) for text in TEXT_RUNS[1]]
        self.request([[*chunks, frame(reasoning_content='再检查结果'), *chunks, *FULL]])
        self.check_tool(''.join(TEXT_RUNS[1]))

    def test_short_same_line_replay(self):
        chunks = [frame(text) for text in TEXT_RUNS[2]]
        self.request([[*chunks, frame(reasoning_content='继续检查'), *chunks,
                       frame(finish='stop'), DONE]])
        self.assertFalse(self.errors)
        self.assertEqual(self.text, ''.join(TEXT_RUNS[2]))

    def test_rechunked_replay(self):
        original = TEXT_RUNS[2]
        replayed = ('主人问', '了两件事，', '我自己查代码', '回答，不派活。')
        self.assertEqual(''.join(replayed), ''.join(original))
        self.request([[*(frame(text) for text in original), frame(reasoning_content='继续检查'),
                       *(frame(text) for text in replayed), frame(finish='stop'), DONE]])
        self.assertFalse(self.errors)
        self.assertEqual(self.text, ''.join(original))
        events = self.trace(''.join(original), '继续检查')
        self.assertTrue(any(e['event'] == 'same_stream_replay_removed' and e.get('segments') == 1
                            for e in events))

    def test_intentional_repeated_line(self):
        chunks = [frame(text) for text in TEXT_RUNS[2]]
        self.request([[*chunks, *chunks, frame(finish='stop'), DONE]])
        self.assertFalse(self.errors)
        self.assertEqual(self.text, ''.join(TEXT_RUNS[2]) * 2)

    def test_replay_candidate_diverges(self):
        chunks = [frame(text) for text in TEXT_RUNS[1]]
        self.request([[*chunks, frame(reasoning_content='检查另一处'), *chunks[:3],
                       frame('另一个结果。'), *FULL]])
        self.check_tool(''.join(TEXT_RUNS[1]) + ''.join(TEXT_RUNS[1][:3]) + '另一个结果。')

    def test_replay_in_compat_thinking_mode(self):
        config = self.root / 'config.json'
        original = config.read_bytes()
        self.addCleanup(config.write_bytes, original)
        cfg = json.loads(original)
        cfg['thinking_mode'] = 'compat'
        config.write_text(json.dumps(cfg), encoding='utf-8')
        chunks = [frame(text) for text in TEXT_RUNS[2]]
        self.request([[*chunks, frame(reasoning_content='继续检查'), *chunks,
                       frame('检查完成。', finish='stop'), DONE]])
        self.assertFalse(self.errors)
        self.assertEqual(self.text, ''.join(TEXT_RUNS[2]) + '<think>继续检查</think>检查完成。')

    def trace(self, *private_strings):
        self.assertTrue(self.request_id)
        raw = (self.root / 'runtime' / 'stream-trace.jsonl').read_text(encoding='ascii')
        rows = [r for r in map(json.loads, raw.splitlines()) if r['id'] == self.request_id]
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row['dropped_events'], 0)
        self.assertEqual([e['seq'] for e in row['events']], list(range(1, len(row['events']) + 1)))
        for private in private_strings:
            for ascii_only in (True, False):
                self.assertNotIn(json.dumps(private, ensure_ascii=ascii_only)[1:-1], raw)
        return row['events']

    def test_trace_reset_and_replay_without_payload(self):
        chunks = ['不要记录的正文甲', '不要记录的正文乙', '不要记录的正文丙。']
        thought = 'private-thinking-canary'
        extra = '这里是接手后的答案。'
        self.request([[*(frame(s) for s in chunks), RESET_SOCKET]],
                     [[*(frame(s) for s in chunks), frame(reasoning_content=thought),
                       frame(extra, finish='length'), DONE]])
        self.assertEqual(self.text, ''.join(chunks) + extra)
        events = self.trace(*chunks, thought, extra, '查天气')
        self.assertIn(self.request_id, (self.root / 'runtime' / 'calls.jsonl').read_text(encoding='utf-8'))
        self.assertEqual([e['dispatch'] for e in events if e['event'] == 'dispatch'], [1, 2])
        self.assertTrue(any(e.get('cause') == 'connection_reset' for e in events))
        self.assertTrue(any(e.get('action') == 'continue' for e in events))
        self.assertTrue(any(e['event'] == 'continuation_echo_removed' for e in events))
        self.assertTrue(any(e.get('finish') == 'length' for e in events))

        def fingerprints(stage, dispatch):
            return [f['fp'] for event in events if event['stage'] == stage and event['dispatch'] == dispatch
                    for f in event.get('fragments', []) if f['kind'] == 'text']

        self.assertEqual(fingerprints('upstream', 1), fingerprints('upstream', 2)[:3])
        self.assertEqual(fingerprints('downstream', 1), fingerprints('upstream', 1))
        self.assertEqual(fingerprints('downstream', 2), fingerprints('upstream', 2)[3:])

    def test_trace_native_protocol_translation(self):
        config = self.root / 'config.json'
        original = config.read_bytes()
        self.addCleanup(config.write_bytes, original)
        cfg = json.loads(original)
        cfg['providers']['fake']['protocol'] = 'anthropic'
        cfg['chain_timeout'] = 35
        config.write_text(json.dumps(cfg), encoding='utf-8')
        private = '协议转换取证专用正文'
        canary = 'private-tool-input-canary'
        self.request([[
            {'type': 'message_start', 'message': {
                'id': 'msg_test', 'type': 'message', 'role': 'assistant', 'model': 'fake',
                'content': [], 'usage': {'input_tokens': 10, 'output_tokens': 0}}},
            {'type': 'content_block_start', 'index': 0, 'content_block': {'type': 'text', 'text': ''}},
            {'type': 'content_block_delta', 'index': 0, 'delta': {'type': 'text_delta', 'text': private}},
            {'type': 'content_block_stop', 'index': 0},
            {'type': 'content_block_start', 'index': 1,
             'content_block': {'type': 'tool_use', 'id': 'tool_private', 'name': 'weather', 'input': {}}},
            {'type': 'content_block_delta', 'index': 1,
             'delta': {'type': 'input_json_delta', 'partial_json': json.dumps({'city': canary})}},
            {'type': 'content_block_stop', 'index': 1},
            {'type': 'message_delta', 'delta': {'stop_reason': 'tool_use'}, 'usage': {'output_tokens': 15}},
            {'type': 'message_stop'},
        ]], messages=True)
        events = self.trace(private, canary, 'weather', 'tool_private', 'msg_test')
        text_rows = [(e['stage'], f['fp']) for e in events for f in e.get('fragments', []) if f['kind'] == 'text']
        self.assertEqual([stage for stage, _ in text_rows],
                         ['upstream', 'after_upstream_translation', 'before_client_translation', 'downstream'])
        self.assertEqual(len({fp for _, fp in text_rows}), 1)
        self.assertTrue(any(e.get('finish') == 'tool_calls' for e in events if e['stage'] == 'downstream'))
        self.assertTrue(any(f['kind'] == 'tool_input' for e in events for f in e.get('fragments', [])))


if __name__ == '__main__':
    unittest.main(verbosity=2)
