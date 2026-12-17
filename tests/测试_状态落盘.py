# -*- coding: utf-8 -*-
"""运行状态落盘：冷却/置顶/会话亲和重启读回、过期丢弃；手动取消冷却。"""
import http.client
import json
import sys
import tempfile
import threading
import time
import traceback
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import router.health as health
from router import state
from router.state import set_config

MEMBER = "p1/m1"
CFG = {"chains": {"g": [MEMBER]},
       "providers": {"p1": {"pid": "p1", "base": "http://x", "key": "k",
                            "models": {"m1": {"id": "m1"}}}}}


class RuntimeStateTest(unittest.TestCase):
    def setUp(self):
        # 临时目录放仓库里：本机沙箱把系统 TEMP 虚拟化后 mkstemp 会空转，仓库目录不会
        self.tmp = tempfile.TemporaryDirectory(prefix=".tmp-state-", dir=str(ROOT))
        self.addCleanup(self.tmp.cleanup)
        self.path = str(Path(self.tmp.name) / "runtime_state.json")
        self.old_path = health.RUNTIME_STATE_PATH
        health.RUNTIME_STATE_PATH = self.path
        self.addCleanup(setattr, health, "RUNTIME_STATE_PATH", self.old_path)
        self.old_cfg = dict(state.CONFIG)
        set_config(CFG)
        self.addCleanup(set_config, self.old_cfg)
        self.old_health = dict(health.HEALTH.state)
        health.HEALTH.state.clear()
        self.addCleanup(self._restore_dict, health.HEALTH.state, self.old_health)
        self.old_pins = dict(state.PINS)
        state.PINS.clear()
        self.addCleanup(self._restore_dict, state.PINS, self.old_pins)
        self.old_aff = dict(state.AFFINITY)
        state.AFFINITY.clear()
        self.addCleanup(self._restore_dict, state.AFFINITY, self.old_aff)

    @staticmethod
    def _restore_dict(d, old):
        d.clear()
        d.update(old)

    def cool(self, until_offset=300, fails=3):
        st = health.HEALTH._get(MEMBER)
        st.update(until=time.time() + until_offset, cooling=True, fails=fails,
                  kind="transient", last="boom", demote=time.time() + 60,
                  demote_why="抖", ok_at=time.time() - 5)

    def test_cooldown_roundtrip(self):
        self.cool()
        health.save_runtime_state()
        health.HEALTH.state.clear()
        health.load_runtime_state()
        st = health.HEALTH.state[MEMBER]
        self.assertGreater(st["until"], time.time() + 200)
        self.assertTrue(st["cooling"])
        self.assertEqual(st["fails"], 3)
        self.assertEqual(st["kind"], "transient")
        self.assertGreater(st["demote"], time.time())
        # 瞬时字段不落盘：在飞数/探针标记不该复活
        self.assertEqual(st["inflight"], 0)
        self.assertFalse(st["probing"])

    def test_expired_cooldown_not_revived(self):
        now = time.time()
        Path(self.path).write_text(json.dumps({
            "version": 1,
            "health": {MEMBER: {"until": now - 100, "cooling": True, "fails": 5,
                                "demote": now - 1, "kind": "transient"}},
            "pins": {"g": {"member": MEMBER, "until": now - 1}},
            "affinity": {"s": {"member": MEMBER, "at": now - 99999}},
        }), encoding="utf-8")
        health.load_runtime_state()
        st = health.HEALTH.state[MEMBER]
        self.assertEqual(st["until"], 0.0)     # 停机期间到期的冷却不背到重启后
        self.assertEqual(st["demote"], 0.0)
        self.assertEqual(st["fails"], 5)       # 失败计数保留：接着探针逻辑走
        self.assertNotIn("g", state.PINS)
        self.assertNotIn("s", state.AFFINITY)

    def test_pins_and_affinity_roundtrip(self):
        state.PINS["g"] = {"member": MEMBER, "until": time.time() + 600}
        state.AFFINITY["s"] = {"member": MEMBER, "at": time.time()}
        health.save_runtime_state()
        state.PINS.clear()
        state.AFFINITY.clear()
        health.load_runtime_state()
        self.assertEqual(state.PINS["g"]["member"], MEMBER)
        self.assertEqual(state.AFFINITY["s"]["member"], MEMBER)

    def test_unknown_member_not_restored(self):
        Path(self.path).write_text(json.dumps({
            "version": 1,
            "health": {"ghost/m": {"until": time.time() + 300, "fails": 2}},
        }), encoding="utf-8")
        health.load_runtime_state()
        self.assertNotIn("ghost/m", health.HEALTH.state)

    def test_corrupt_file_ignored(self):
        Path(self.path).write_text("{oops", encoding="utf-8")
        health.load_runtime_state()          # 不抛异常就算过
        self.assertNotIn(MEMBER, health.HEALTH.state)

    def test_clear_cooldown(self):
        self.cool()
        self.assertTrue(health.HEALTH.clear_cooldown(MEMBER))
        st = health.HEALTH.state[MEMBER]
        self.assertEqual(st["until"], 0.0)
        self.assertFalse(st["cooling"])
        self.assertEqual(st["fails"], 0)
        self.assertEqual(st["last"], "")
        self.assertGreater(st["demote"], time.time())   # 降权是另一回事，不动
        # 手动操作同步落盘，点完立刻重启也不丢
        d = json.loads(Path(self.path).read_text(encoding="utf-8"))
        rec = (d.get("health") or {}).get(MEMBER) or {}
        self.assertEqual(rec.get("until", 0.0), 0.0)
        self.assertFalse(health.HEALTH.clear_cooldown(MEMBER))  # 已经没冷却了
        self.assertFalse(health.HEALTH.clear_cooldown("ghost/m"))

    def test_saver_writes_when_dirty(self):
        self.cool()
        health.start_state_saver()
        state.RUNTIME_STATE_DIRTY.set()
        deadline = time.time() + 6
        while time.time() < deadline and not Path(self.path).exists():
            time.sleep(0.1)
        self.assertTrue(Path(self.path).exists(), "落盘线程 6 秒内应写出文件")
        d = json.loads(Path(self.path).read_text(encoding="utf-8"))
        self.assertIn(MEMBER, d["health"])


class ClearCooldownRouteTest(unittest.TestCase):
    """走真 HTTP 端点：鉴权/同源/路由分发/翻名都过一遍。"""

    def setUp(self):
        import router.server as server_module
        from router.server import Handler, Server

        class QuietServer(Server):
            def handle_error(self, request, client_address):
                traceback.print_exc()

        self.old_cfg = dict(state.CONFIG)
        # Server 初始化会 reload_config() 读真实 config.json，把测试配置冲掉，先堵住
        self.old_reload = server_module.reload_config
        server_module.reload_config = lambda: None
        self.addCleanup(setattr, server_module, "reload_config", self.old_reload)
        set_config(CFG)
        self.addCleanup(set_config, self.old_cfg)
        self.old_health = dict(health.HEALTH.state)
        health.HEALTH.state.clear()
        self.addCleanup(self._restore_health)
        self.old_authed = Handler.authed
        Handler.authed = lambda self: True
        self.addCleanup(setattr, Handler, "authed", self.old_authed)
        # 临时目录放仓库里：本机沙箱把系统 TEMP 虚拟化后 mkstemp 会空转，仓库目录不会
        self.tmp = tempfile.TemporaryDirectory(prefix=".tmp-state-", dir=str(ROOT))
        self.addCleanup(self.tmp.cleanup)
        self.old_path = health.RUNTIME_STATE_PATH
        health.RUNTIME_STATE_PATH = str(Path(self.tmp.name) / "runtime_state.json")
        self.addCleanup(setattr, health, "RUNTIME_STATE_PATH", self.old_path)
        self.httpd = QuietServer(("127.0.0.1", 0), Handler)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self._stop)

    def _restore_health(self):
        health.HEALTH.state.clear()
        health.HEALTH.state.update(self.old_health)

    def _stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=3)

    def post(self, body):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        c.request("POST", "/_clear_cooldown", json.dumps(body),
                  {"Content-Type": "application/json",
                   "Origin": "http://127.0.0.1:%d" % self.port})
        r = c.getresponse()
        raw = r.read()
        c.close()
        return r.status, json.loads(raw or b"{}")

    def test_route_clears(self):
        st = health.HEALTH._get(MEMBER)
        st.update(until=time.time() + 300, cooling=True, fails=4, kind="transient")
        status, d = self.post({"group": "g", "member": MEMBER})
        self.assertEqual(status, 200, d)
        self.assertTrue(d["ok"])
        self.assertTrue(d["was_cooling"])
        self.assertEqual(health.HEALTH.state[MEMBER]["until"], 0.0)
        # 再点一次：没冷却也返回 ok，只是 was_cooling=False
        status, d = self.post({"group": "g", "member": MEMBER})
        self.assertEqual(status, 200)
        self.assertFalse(d["was_cooling"])

    def test_missing_group_shape(self):
        # 前端按钮漏了 data-group 时发的就是这种 body：JSON.stringify 把
        # undefined 丢掉，请求里没有 group。后端失败回包必须是
        # {ok: False, errors: [...]}——前端只读 errors[0]，走 fail() 的
        # {error: {...}} 形状就没东西可读，只剩默认文案。
        status, d = self.post({"member": MEMBER})
        self.assertIn("ok", d, "失败回包必须带 ok 字段，实际：%r" % (d,))
        self.assertIs(d["ok"], False)
        errs = d.get("errors")
        self.assertIsInstance(errs, list, "失败回包要带 errors 数组，实际：%r" % (d,))
        self.assertTrue(errs and isinstance(errs[0], str) and errs[0].strip(),
                        "errors[0] 得是非空字符串，实际：%r" % (d,))
        self.assertNotIn("error", d, "不该退回 fail() 的 {error: ...} 形状")

    def test_unknown_group_shape(self):
        # 组名不存在时同样走 {ok, errors}，不能退回 fail()
        status, d = self.post({"group": "__不存在__", "member": MEMBER})
        self.assertEqual(status, 404)
        self.assertIn("ok", d, "失败回包必须带 ok 字段，实际：%r" % (d,))
        self.assertIs(d["ok"], False)
        errs = d.get("errors")
        self.assertIsInstance(errs, list, "失败回包要带 errors 数组，实际：%r" % (d,))
        self.assertTrue(errs and isinstance(errs[0], str) and errs[0].strip(),
                        "errors[0] 得是非空字符串，实际：%r" % (d,))
        self.assertNotIn("error", d)

    def test_bad_json_shape(self):
        # 请求体不是合法 JSON 也走同一个失败形状
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        c.request("POST", "/_clear_cooldown", "{not json",
                  {"Content-Type": "application/json",
                   "Origin": "http://127.0.0.1:%d" % self.port})
        r = c.getresponse()
        raw = r.read()
        c.close()
        d = json.loads(raw or b"{}")
        self.assertEqual(r.status, 400, d)
        self.assertIs(d.get("ok"), False)
        self.assertTrue(d["errors"] and isinstance(d["errors"][0], str)
                        and d["errors"][0].strip(), d)
        self.assertNotIn("error", d)
    def test_route_rejects_bad_target(self):
        status, _ = self.post({"group": "nope", "member": MEMBER})
        self.assertEqual(status, 404)
        status, _ = self.post({"group": "g", "member": "ghost/m"})
        self.assertEqual(status, 400)


if __name__ == "__main__":
    unittest.main(verbosity=2)
