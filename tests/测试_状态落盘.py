# -*- coding: utf-8 -*-
"""运行状态落盘：冷却/置顶/会话亲和重启读回、过期丢弃；手动测试测通即解冻。"""
import json
import sys
import tempfile
import time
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

    def test_manual_test_clears_cooldown(self):
        # 「取消冷却」按钮已经去掉：解冻的正路就是点「测试」——真打一发、通了才解冻。
        # 这条钉住的就是那条路：冷却中的成员 @manual=True 测通后必须立刻能用，
        # 而且不需要任何人去点别的按钮。以前这里要是坏了，用户看到的就是「取消不了冷却」。
        self.cool()
        before = health.HEALTH._get(MEMBER)
        self.assertTrue(before["cooling"])
        tok = health.HEALTH.acquire(MEMBER, force=True)   # 冷却中也能测：force 绕过冷却
        self.assertIsNotNone(tok, "冷却中的成员也必须能被手动测试打到")
        try:
            health.HEALTH.settle(MEMBER, True, tok=tok, manual=True)
        finally:
            health.HEALTH.release(MEMBER, tok)
        st = health.HEALTH.state[MEMBER]
        self.assertFalse(st["cooling"])
        self.assertEqual(st["fails"], 0)
        self.assertEqual(st["until"], 0.0)
        # 解冻之后正经请求不用再带 force 就能拿到它
        tok2 = health.HEALTH.acquire(MEMBER)
        self.assertIsNotNone(tok2, "测通解冻后，正常请求应该能直接试它")
        health.HEALTH.release(MEMBER, tok2)





class ClearCooldownRouteTest(unittest.TestCase):
    """页面「取消冷却」按钮背后的路由：复用 settle(manual=True) 解冻，不发上游请求。

    直接拿假 handler 调 clear_cooldown_route——这方法只碰 body_raw / send_json，
    不依赖真实 HTTP 往返，比起另起一个网关实例又轻又稳。
    """
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix=".tmp-clear-", dir=str(ROOT))
        self.addCleanup(self.tmp.cleanup)
        self.old_path = health.RUNTIME_STATE_PATH
        health.RUNTIME_STATE_PATH = str(Path(self.tmp.name) / "runtime_state.json")
        self.addCleanup(setattr, health, "RUNTIME_STATE_PATH", self.old_path)
        self.old_cfg = dict(state.CONFIG)
        set_config(CFG)
        self.addCleanup(set_config, self.old_cfg)
        self.old_health = dict(health.HEALTH.state)
        health.HEALTH.state.clear()
        self.addCleanup(self._restore_dict, health.HEALTH.state, self.old_health)

    @staticmethod
    def _restore_dict(d, old):
        d.clear()
        d.update(old)

    @staticmethod
    def _cool(member=MEMBER, until_offset=300, fails=3):
        st = health.HEALTH._get(member)
        st.update(until=time.time() + until_offset, cooling=True, fails=fails,
                  kind="transient", last="boom")

    @staticmethod
    def _call(payload=None, raw=None):
        """拿假 handler 调路由，返回 (status_code, obj)。"""
        from router.server import Handler
        h = Handler.__new__(Handler)          # 不走 __init__：没有真实 socket
        h.body_raw = raw if raw is not None else json.dumps(payload or {}).encode("utf-8")
        got = {}

        def fake_send_json(code, obj, headers=None, etag=False):
            got["code"] = code
            got["obj"] = obj

        h.send_json = fake_send_json
        h.clear_cooldown_route()
        return got["code"], got["obj"]

    def test_empty_group_400(self):
        code, obj = self._call(payload={"member": MEMBER})
        self.assertEqual(code, 400)
        self.assertEqual(obj["errors"], ["缺少 group（要解冻哪个组）"])

    def test_empty_member_400(self):
        code, obj = self._call(payload={"group": "g"})
        self.assertEqual(code, 400)
        self.assertEqual(obj["errors"], ["缺少 member（解冻哪个成员）"])

    def test_bad_group_404(self):
        code, obj = self._call(payload={"group": "没有这个组", "member": MEMBER})
        self.assertEqual(code, 404)
        self.assertIn("没有这个组", obj["errors"][0])

    def test_member_not_in_group_400(self):
        code, obj = self._call(payload={"group": "g", "member": "p1/别的"})
        self.assertEqual(code, 400)
        self.assertIn("不在组「g」里", obj["errors"][0])

    def test_bad_json_400(self):
        code, obj = self._call(raw=b"{not json")
        self.assertEqual(code, 400)
        self.assertTrue(obj["errors"][0].startswith("请求体不是合法 JSON"))

    def test_clears_cooldown_and_reports_was_cooling(self):
        self._cool()
        self.assertTrue(health.HEALTH.state[MEMBER]["cooling"])
        code, obj = self._call(payload={"group": "g", "member": MEMBER})
        self.assertEqual(code, 200)
        self.assertTrue(obj["ok"])
        self.assertTrue(obj["was_cooling"], "本来在冷却，回包应报 True")
        st = health.HEALTH.state[MEMBER]
        self.assertFalse(st["cooling"], "解冻后不应还在冷却")
        self.assertEqual(st["until"], 0.0)
        self.assertEqual(st["fails"], 0)

    def test_accepts_pid_passthrough(self):
        # 页面「保存」后成员串是 pid：路由用 to_pid_member 归一化，已是 pid 的原样返回
        self._cool()
        code, obj = self._call(payload={"group": "g", "member": "p1/m1"})
        self.assertEqual(code, 200)
        self.assertTrue(obj["ok"])

    def test_was_cooling_false_when_never_cooled(self):
        # 从没冷却过的成员点取消冷却：不报错，如实报「本来就没有冷却」
        code, obj = self._call(payload={"group": "g", "member": MEMBER})
        self.assertEqual(code, 200)
        self.assertFalse(obj["was_cooling"])

    def test_persists_immediately(self):
        # 手动动作立即落盘：settle 的 manual 分支提前 return、不置 DIRTY，
        # 路由补了 save_runtime_state()，所以点完就重启也不丢
        self._cool()
        self._call(payload={"group": "g", "member": MEMBER})
        self.assertTrue(Path(health.RUNTIME_STATE_PATH).exists(), "手动解冻应立即落盘")
        health.HEALTH.state.clear()
        health.load_runtime_state()
        # 记录会留着（ok_at 是刚才，页面据此显示「可用」），但冷却状态必须读回为 False
        st = health.HEALTH.state.get(MEMBER)
        if st is not None:
            self.assertFalse(st["cooling"], "读回后不应还在冷却")
            self.assertEqual(st["until"], 0.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
