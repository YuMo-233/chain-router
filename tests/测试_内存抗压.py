"""内存峰值与高压降级：排队不抱请求体、取证有硬顶、MemoryError 不裸断。"""
import http.client
import json
import os
import sys
import traceback
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import router.server as server_module
from router.server import Handler, Server
from router.state import SLOTS
from router.stream_trace import StreamTrace
import router.stream_trace as trace_module


class QuietServer(Server):
    def handle_error(self, request, client_address):
        traceback.print_exc()


class MemoryHTTPTest(unittest.TestCase):
    def setUp(self):
        self.old_chat = Handler.chat
        self.old_authed = Handler.authed
        self.old_reload = server_module.reload_config
        self.old_read_body = Handler.read_body
        self.old_pressure = getattr(server_module, "memory_pressure", None)
        self.httpd = QuietServer(("127.0.0.1", 0), Handler)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self._cleanup)

    def _cleanup(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=3)
        Handler.chat = self.old_chat
        Handler.authed = self.old_authed
        Handler.read_body = self.old_read_body
        server_module.reload_config = self.old_reload
        if self.old_pressure is None:
            server_module.__dict__.pop("memory_pressure", None)
        else:
            server_module.memory_pressure = self.old_pressure
        SLOTS.reset(64)

    def request(self, marker="x", content="hello"):
        body = json.dumps({
            "model": "god", "stream": False,
            "messages": [{"role": "user", "content": content}],
            "x_test_marker": marker,
        }).encode()
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.request("POST", "/v1/chat/completions", body=body,
                     headers={"Authorization": "Bearer test", "Content-Type": "application/json"})
        response = conn.getresponse()
        raw = response.read()
        result = response.status, json.loads(raw or b"{}")
        conn.close()
        return result

    def allow_request(self):
        Handler.authed = lambda self: True
        server_module.reload_config = lambda: None
        server_module.memory_pressure = lambda: False

    def test_memory_error_is_retried_internally_without_client_error(self):
        self.allow_request()
        attempts = []

        def sometimes_out_of_memory(self, body):
            attempts.append(True)
            if len(attempts) == 1:
                raise MemoryError()
            self.send_json(200, {"ok": True})

        Handler.chat = sometimes_out_of_memory
        status, payload = self.request()
        self.assertEqual(status, 200)
        self.assertEqual(payload, {"ok": True})
        self.assertEqual(len(attempts), 2)
        Handler.chat = lambda self, body: self.send_json(200, {"ok": "still-alive"})
        self.assertEqual(self.request("after"), (200, {"ok": "still-alive"}))

    def test_json_parse_memory_error_retries_without_rereading_body(self):
        self.allow_request()
        Handler.chat = lambda self, body: self.send_json(200, {"ok": True})
        original_loads = json.loads
        injected = []

        def flaky_loads(value, *args, **kwargs):
            marker = value.decode() if isinstance(value, bytes) else value
            if "x_test_marker" in marker and not injected:
                injected.append(True)
                raise MemoryError()
            return original_loads(value, *args, **kwargs)

        with mock.patch.object(server_module.json, "loads", new=flaky_loads):
            status, payload = self.request()
        self.assertEqual((status, payload), (200, {"ok": True}))
        self.assertEqual(len(injected), 1)

    def test_thread_start_failure_waits_and_keeps_serving(self):
        self.allow_request()
        Handler.chat = lambda self, body: self.send_json(200, {"ok": True})
        original_start = threading.Thread.start
        injected = []

        def flaky_start(thread):
            if not injected:
                injected.append(True)
                raise RuntimeError("can't start new thread")
            return original_start(thread)

        with mock.patch.object(threading.Thread, "start", new=flaky_start):
            status, payload = self.request()
        self.assertEqual((status, payload), (200, {"ok": True}))
        self.assertEqual(len(injected), 1)

    def test_cleanup_memory_error_does_not_duplicate_response(self):
        self.allow_request()
        attempts = []

        def completed(self, body):
            attempts.append(True)
            self.send_json(200, {"ok": True})

        Handler.chat = completed
        with mock.patch.object(server_module, "live_end", side_effect=MemoryError):
            status, payload = self.request()
        self.assertEqual((status, payload), (200, {"ok": True}))
        self.assertEqual(len(attempts), 1)

    def test_keepalive_second_request_can_retry_after_first_response(self):
        self.allow_request()
        injected = []

        def chat(self, body):
            marker = body["x_test_marker"]
            if marker == "second" and not injected:
                injected.append(True)
                raise MemoryError()
            self.send_json(200, {"ok": marker})

        Handler.chat = chat
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            for marker in ("first", "second"):
                payload = json.dumps({"model": "god", "stream": False,
                                      "messages": [{"role": "user", "content": "hello"}],
                                      "x_test_marker": marker}).encode()
                conn.request("POST", "/v1/chat/completions", body=payload,
                             headers={"Authorization": "Bearer test",
                                      "Content-Type": "application/json"})
                response = conn.getresponse()
                self.assertEqual(response.status, 200)
                self.assertEqual(json.loads(response.read()), {"ok": marker})
        finally:
            conn.close()
        self.assertEqual(len(injected), 1)

    def test_anthropic_queue_timeout_keeps_error_shape(self):
        self.allow_request()
        SLOTS.reset(1)
        held = SLOTS.acquire()
        try:
            with mock.patch.dict(server_module.CONFIG, {"queue_timeout": 0.05}, clear=False):
                conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
                conn.request("POST", "/v1/messages", body=b"{}",
                             headers={"Authorization": "Bearer test",
                                      "Content-Type": "application/json"})
                response = conn.getresponse()
                payload = json.loads(response.read())
                conn.close()
            self.assertEqual(response.status, 503)
            self.assertEqual(payload["type"], "error")
            self.assertIn("message", payload["error"])
            self.assertEqual(response.headers.get("x-router-error-kind"), "transient")
            self.assertEqual(response.headers.get("Retry-After"), "1")
        finally:
            SLOTS.release()
            SLOTS.reset(2)

    def test_header_memory_error_before_flush_retries(self):
        self.allow_request()
        attempts = []
        original_send_header = Handler.send_header

        def fake_chat(self, body):
            attempts.append(True)
            if len(attempts) == 1:
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                raise MemoryError()
            self.send_json(200, {"ok": True})

        Handler.chat = fake_chat
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            payload = json.dumps({"model": "god", "stream": False,
                                  "messages": [{"role": "user", "content": "hello"}]}).encode()
            conn.request("POST", "/v1/chat/completions", body=payload,
                         headers={"Authorization": "Bearer test",
                                  "Content-Type": "application/json"})
            response = conn.getresponse()
            result = json.loads(response.read())
            conn.close()
        finally:
            Handler.send_header = original_send_header
        self.assertEqual(response.status, 200)
        self.assertEqual(result, {"ok": True})
        self.assertEqual(len(attempts), 2)

    def test_shutdown_is_not_blocked_by_process_pressure_gate(self):
        self.allow_request()
        stopper = threading.Event()

        def pressure():
            return not stopper.is_set()

        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        with mock.patch.object(server_module, "memory_pressure", side_effect=pressure):
            conn.connect()
            time.sleep(0.2)
            started = time.time()
            self.httpd.shutdown()
            elapsed = time.time() - started
        stopper.set()
        conn.close()
        self.thread.join(timeout=5)
        self.assertLess(elapsed, 2.0)

    def test_system_pressure_waits_then_returns_normal_response(self):
        Handler.authed = lambda self: True
        server_module.reload_config = lambda: None
        pressure = threading.Event()
        pressure.set()
        server_module.memory_pressure = pressure.is_set
        called = []
        Handler.chat = lambda self, body: (called.append(True), self.send_json(200, {"ok": True}))
        result = []
        request_thread = threading.Thread(target=lambda: result.append(self.request()), daemon=True)
        request_thread.start()
        time.sleep(0.25)
        self.assertFalse(called, "高压时不能一边报错一边继续往上压新请求")
        self.assertFalse(result)
        pressure.clear()
        request_thread.join(timeout=4)
        self.assertEqual(result, [(200, {"ok": True})])

    def test_waiting_for_slot_does_not_read_request_body(self):
        self.allow_request()
        SLOTS.reset(1)
        entered = threading.Event()
        release = threading.Event()
        read_lock = threading.Lock()
        reads = []
        original_read = self.old_read_body

        def counted_read(self):
            with read_lock:
                reads.append(time.monotonic())
            return original_read(self)

        def blocking_chat(self, body):
            if body.get("x_test_marker") == "first":
                entered.set()
                if not release.wait(3):
                    raise RuntimeError("测试等待释放超时")
            self.send_json(200, {"ok": True})

        Handler.read_body = counted_read
        Handler.chat = blocking_chat
        first_result = []
        def capture(marker, result):
            try:
                result.append(self.request(marker))
            except Exception as exc:
                result.append(("exception", repr(exc)))

        first = threading.Thread(target=capture, args=("first", first_result), daemon=True)
        first.start()
        self.assertTrue(entered.wait(2),
                        "reads=%r first_result=%r alive=%r slots=%r"
                        % (reads, first_result, first.is_alive(), getattr(SLOTS._sem, "_value", None)))
        self.assertEqual(getattr(SLOTS._sem, "_value", None), 0)
        second_result = []
        second = threading.Thread(target=capture, args=("second", second_result), daemon=True)
        second.start()
        try:
            time.sleep(0.25)
            with read_lock:
                self.assertEqual(len(reads), 1,
                                 "排队请求在执行槽可用前不应读取并持有请求体；reads=%r slots=%r"
                                 % (reads, getattr(SLOTS._sem, "_value", None)))
        finally:
            release.set()
        first.join(timeout=4)
        second.join(timeout=4)
        self.assertEqual(first_result[0][0], 200)
        self.assertEqual(second_result[0][0], 200)

    def test_raw_request_bytes_released_before_chat(self):
        self.allow_request()
        retained = []

        def capture(self, body):
            retained.append(len(getattr(self, "body_raw", b"") or b""))
            self.send_json(200, {"ok": True})

        Handler.chat = capture
        status, _ = self.request(content="x" * 1024 * 1024)
        self.assertEqual(status, 200)
        self.assertEqual(retained, [0])


class MemoryGuardTest(unittest.TestCase):
    def test_retry_does_not_inject_system_prompt_twice(self):
        class StopAttempt(Exception):
            pass

        handler = object.__new__(Handler)
        handler._execution_slot_held = True
        handler._response_started = False
        handler._stream_trace = None
        handler._anthropic_mode = False
        handler.body_raw = b""
        body = {"model": "god", "stream": False,
                "messages": [{"role": "system", "content": "原始"},
                             {"role": "user", "content": "你好"}]}
        calls = []

        def stop_at_session_hash(_body):
            calls.append(True)
            if len(calls) == 1:
                raise MemoryError()
            raise StopAttempt()

        config = {"chains": {"god": ["provider/model"]}, "session_affinity": False,
                  "system_inject": {"on": True, "text": "嘱咐"}}
        with mock.patch.dict(server_module.CONFIG, config, clear=True), \
                mock.patch.object(server_module, "live_begin", return_value="memory-test"), \
                mock.patch.object(server_module, "live_end"), \
                mock.patch.object(server_module.SLOTS, "acquire", return_value=True), \
                mock.patch.object(server_module.SLOTS, "release"), \
                mock.patch.object(Handler, "client_gone", return_value=False), \
                mock.patch.object(server_module, "apply_pin", side_effect=lambda _g, members: members), \
                mock.patch.object(server_module, "session_hash", side_effect=stop_at_session_hash):
            with self.assertRaises(StopAttempt):
                handler._chat_with_memory_recovery(body)
        self.assertEqual(body["messages"][0]["content"], "原始\n嘱咐")
        self.assertEqual(len(calls), 2)


    def test_physical_or_commit_pressure_pauses_admission(self):
        from router import memory_guard

        enough = (memory_guard.MIN_AVAILABLE_PHYSICAL, memory_guard.MIN_AVAILABLE_COMMIT)
        with mock.patch.object(memory_guard, "_memory_status", return_value=enough):
            self.assertFalse(memory_guard.memory_pressure())
        with mock.patch.object(memory_guard, "_memory_status",
                               return_value=(enough[0] - 1, enough[1])):
            self.assertTrue(memory_guard.memory_pressure())
        with mock.patch.object(memory_guard, "_memory_status",
                               return_value=(enough[0], enough[1] - 1)):
            self.assertTrue(memory_guard.memory_pressure())
        with mock.patch.object(memory_guard, "_memory_status", return_value=None):
            self.assertFalse(memory_guard.memory_pressure())



class StreamTraceBudgetTest(unittest.TestCase):
    def test_trace_tail_is_bounded_and_reports_dropped_events(self):
        self.assertLessEqual(trace_module.TRACE_EVENTS, 1024,
                             "单条流的取证尾窗必须封顶，避免 64 路长思考吃掉数百 MB")
        directory = ROOT / ".tmp-memory-test"
        directory.mkdir(exist_ok=True)
        path = directory / ("trace-%d.jsonl" % os.getpid())
        with mock.patch.object(trace_module, "TRACE_PATH", str(path)):
            trace = StreamTrace("1790000000000-1", "openai")
            for index in range(trace_module.TRACE_EVENTS + 25):
                trace.event("router", "probe", index=index)
            trace.finish()
            row = json.loads(path.read_text(encoding="ascii").strip())
        path.unlink()
        self.assertEqual(len(row["events"]), trace_module.TRACE_EVENTS)
        self.assertEqual(row["dropped_events"], 25)
        self.assertEqual(row["events"][-1]["index"], trace_module.TRACE_EVENTS + 24)
        self.assertEqual(row["events"][-1]["seq"], trace_module.TRACE_EVENTS + 25)


if __name__ == "__main__":
    unittest.main(verbosity=2)
