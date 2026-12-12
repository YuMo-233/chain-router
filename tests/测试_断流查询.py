"""用临时取证文件验证查询命令。

跑法：python -I tests/测试_断流查询.py
"""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


COMMAND = Path(__file__).resolve().parents[1] / "查断流.py"
REQUEST_ID = "1760000000000-42"
PRIVATE = "PRIVATE-TEST-PAYLOAD"


class TraceLookupTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "stream-trace.jsonl"
        self.rotated = self.path.with_name(self.path.name + ".1")

    def query(self):
        return subprocess.run(
            [sys.executable, "-I", "-X", "utf8", str(COMMAND), REQUEST_ID, "--log", str(self.path)],
            cwd=self.path.parent, capture_output=True, encoding="utf-8", timeout=10,
        )

    def test_report_is_read_only_and_omits_payload(self):
        events = [
            {"stage": "upstream", "event": "read_error", "cause": "connection_reset", "ms": 21},
            {"stage": "router", "event": "attempt_end", "action": "continue", "attempt": 1},
            {"stage": "upstream", "event": "dispatch", "protocol": "anthropic", "attempt": 2, "dispatch": 2},
            {"stage": "downstream", "event": "chunk", "finish": "length", "content": PRIVATE,
             "fragments": [{"kind": "text", "fp": PRIVATE}, {"kind": "thinking"}, {"kind": "tool_input"}]},
            {"stage": "upstream", "event": "error", "error_type": PRIVATE, "message": PRIVATE},
        ]
        data = json.dumps({"version": 1, "id": REQUEST_ID, "dropped_events": 3, "events": events}) + "\n"
        self.path.write_bytes(data.encode("ascii"))
        result = self.query()
        self.assertEqual(result.returncode, 0, result.stderr)
        for item in ("连接重置", "21 ms", "准备换成员接续正文", "尝试 2 / 上游请求 2",
                     "达到输出长度上限", "覆盖 3 个早期事件", "写入客户端连接  1"):
            self.assertIn(item, result.stdout)
        self.assertNotIn(PRIVATE, result.stdout + result.stderr)
        self.assertEqual(self.path.read_bytes(), data.encode("ascii"))
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_lookup_uses_exact_id_and_checks_rotated_file(self):
        self.path.write_text(json.dumps({"id": REQUEST_ID + "0", "ref": REQUEST_ID}) + "\n", encoding="ascii")
        self.rotated.write_text(json.dumps({"version": 1, "id": REQUEST_ID, "client_protocol": "openai",
                                           "events": []}) + "\n", encoding="ascii")
        result = self.query()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("客户端 OpenAI", result.stdout)

    def test_missing_or_incomplete_record(self):
        self.path.write_text(f'{{"id":"{REQUEST_ID}"}}', encoding="ascii")
        result = self.query()
        self.assertEqual(result.returncode, 1)
        self.assertIn("未找到该请求", result.stderr)
        self.assertEqual(result.stdout, "")


if __name__ == "__main__":
    unittest.main()
