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


    def test_clear_then_acquire(self):
        # 点完「取消冷却」必须立刻能被选中，不能还卡着
        self.cool()
        self.assertTrue(health.HEALTH.clear_cooldown(MEMBER))
        tok = health.HEALTH.acquire(MEMBER)
        self.assertIsNotNone(tok)
        health.HEALTH.release(MEMBER, tok)

    def test_avoid_only_member_taken_after_clear(self):
        # 避让/降权只写 until 不记 fails：没到期不放行；取消后必须立刻能选中
        st = health.HEALTH._get(MEMBER)
        st.update(until=time.time() + 60, cooling=False, fails=0)
        self.assertIsNone(health.HEALTH.acquire(MEMBER))
        self.assertTrue(health.HEALTH.clear_cooldown(MEMBER))
        tok = health.HEALTH.acquire(MEMBER)
        self.assertIsNotNone(tok)
        health.HEALTH.release(MEMBER, tok)

    def test_expired_cooldown_single_probe(self):
        # 冷却到期后只放一个探针化冰，探针在飞时别人让路
        st = health.HEALTH._get(MEMBER)
        st.update(until=time.time() - 1, cooling=True, fails=3)
        tok = health.HEALTH.acquire(MEMBER)
        self.assertIsNotNone(tok)
        self.assertIsNone(health.HEALTH.acquire(MEMBER))
        health.HEALTH.release(MEMBER, tok)

    def test_hold_cooldown_single_probe(self):
        # Retry-After hold 出来的冷却不记 fails：到期后单探闸门照样生效
        st = health.HEALTH._get(MEMBER)
        st.update(until=time.time() - 1, cooling=True, fails=0)
        tok = health.HEALTH.acquire(MEMBER)
        self.assertIsNotNone(tok)
        self.assertIsNone(health.HEALTH.acquire(MEMBER))
        health.HEALTH.release(MEMBER, tok)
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

    def test_route_rejects_bad_target(self):
        status, d = self.post({"group": "nope", "member": MEMBER})
        self.assertEqual(status, 404)
        # 页面按 ok/errors 判成败，错误必须长成页面接口的形状，
        # 不能走 fail() 的 OpenAI 形状——否则前端只会弹「未知原因」
        self.assertFalse(d["ok"])
        self.assertTrue(d["errors"])
        self.assertIn("nope", d["errors"][0])
        status, d = self.post({"group": "g", "member": "ghost/m"})
        self.assertEqual(status, 400)
        self.assertFalse(d["ok"])
        self.assertTrue(d["errors"])
        self.assertIn("ghost/m", d["errors"][0])

    def test_route_accepts_display_name(self):
        # 页面可能传显示名（旧缓存/手写请求）：路由要按「名字→pid」翻回去再查成员表。
        # 曾经传的是 name_map（pid→名字），方向反了翻不动，显示名一律被判「不在组里」，
        # 页面上就表现为「取消未成功」。
        cfg = dict(CFG)
        cfg["providers"] = {"wanted": dict(CFG["providers"]["p1"], pid="p_00000001")}
        cfg["chains"] = {"g": ["p_00000001/m1"]}
        set_config(cfg)
        self.addCleanup(set_config, CFG)
        pm = "p_00000001/m1"
        st = health.HEALTH._get(pm)
        st.update(until=time.time() + 300, cooling=True, fails=4, kind="transient")
        status, d = self.post({"group": "g", "member": "wanted/m1"})
        self.assertEqual(status, 200, d)
        self.assertTrue(d["ok"])
        self.assertTrue(d["was_cooling"])
        self.assertEqual(health.HEALTH.state[pm]["until"], 0.0)



if __name__ == "__main__":
    unittest.main(verbosity=2)
