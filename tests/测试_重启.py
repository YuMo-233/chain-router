# -*- coding: utf-8 -*-
"""重试入口 router.restart 的轻量回归：三种机器可读结论 + 壳低层工具。

完整常驻壳集成测试（进程树隔离、WMI/schtasks、崩溃恢复、单实例、僵尸清理、GBK 解码）
在 tests/测试_常驻壳.py；这里只做秒级检查，保证 CLI 文案/字段/退出码稳定。
跑法：python -I -X utf8 tests/测试_重启.py
"""
import io
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from router import guard as G          # noqa: E402
from router import restart as R        # noqa: E402

fails = []


def check(label, cond, extra=""):
    print(("ok   " if cond else "FAIL ") + label + (("  " + str(extra)) if extra else ""), flush=True)
    if not cond:
        fails.append(label)


def pick_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def run_main(fake_out, argv, env=None):
    buf = io.StringIO()
    old_stdout = sys.stdout
    old_req = R.request_restart
    old_env = {}
    if env:
        for k, v in env.items():
            old_env[k] = os.environ.get(k)
            os.environ[k] = v
    try:
        R.request_restart = lambda *a, **k: fake_out
        sys.stdout = buf
        code = R.main(list(argv))
    finally:
        sys.stdout = old_stdout
        R.request_restart = old_req
        for k, v in old_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
    lines = [ln for ln in buf.getvalue().splitlines() if ln.strip()]
    return code, lines


def main():
    port = pick_port()
    print("---- 1. 成功/无需重启/失败三种单行 JSON 与退出码 ----")
    ok_out = {"ok": True, "status": "restarted", "restarted": True, "pid": 4242,
              "boot": "abcdef123456", "version": "0bf9cc8", "started_at": 1,
              "killed": [11, 22], "error": None, "reason": "restarted",
              "occupier_pid": None, "guard_pid": 7, "control_port": 18801, "root": ROOT}
    code, lines = run_main(ok_out, ["--port", str(port)])
    obj = json.loads(lines[-1]) if lines else {}
    check("成功退出码 0 且只有一行 JSON", code == 0 and len(lines) == 1, (code, lines))
    check("成功 status=restarted / restarted=true / pid boot version killed 齐",
          obj.get("ok") is True and obj.get("status") == "restarted"
          and obj.get("restarted") is True and obj.get("pid") == 4242
          and obj.get("boot") == "abcdef123456" and obj.get("version") == "0bf9cc8"
          and obj.get("killed") == [11, 22] and obj.get("error") is None, obj)
    check("成功 message 文案保持人读格式",
          obj.get("message") == "重启成功 pid=4242 boot=abcdef123456 版本=0bf9cc8 清掉旧实例=11,22",
          obj.get("message"))

    same_out = {"ok": True, "status": "already_current", "restarted": False, "pid": 777,
                "boot": "b", "version": "v", "started_at": 1, "killed": [],
                "error": None, "reason": "already_current", "occupier_pid": None,
                "guard_pid": 7, "control_port": 18801, "root": ROOT}
    code, lines = run_main(same_out, ["--port", str(port)])
    obj = json.loads(lines[-1]) if lines else {}
    check("无需重启退出码 0、status=already_current、restarted=false",
          code == 0 and obj.get("status") == "already_current"
          and obj.get("restarted") is False and obj.get("ok") is True, (code, obj))
    check("无需重启 message 写明 pid 与最新版本",
          obj.get("message") == "无需重启：当前实例 pid=777 健康，版本=v 已是最新代码",
          obj.get("message"))

    bad_out = {"ok": False, "status": "failed", "restarted": False, "pid": None,
               "boot": None, "version": None, "started_at": None, "killed": [],
               "error": "端口 %d 被非网关进程 999 占用" % port, "reason": "port_occupied",
               "occupier_pid": 999, "guard_pid": 7, "control_port": 18801, "root": ROOT}
    code, lines = run_main(bad_out, ["--port", str(port)])
    obj = json.loads(lines[-1]) if lines else {}
    check("失败退出码 1、ok=false、status=failed、pid=null、带原因和占用者",
          code == 1 and obj.get("ok") is False and obj.get("status") == "failed"
          and obj.get("pid") is None and obj.get("occupier_pid") == 999
          and "占用" in (obj.get("error") or ""), (code, obj))
    check("失败 message 以重启失败开头并说明占用者未杀",
          obj.get("message", "").startswith("重启失败")
          and "999" in obj.get("message", "") and "未杀" in obj.get("message", ""),
          obj.get("message"))

    print("---- 2. 壳低层工具与配置口径 ----")
    tmp = tempfile.mkdtemp(prefix="crt_restart_")
    try:
        with open(os.path.join(tmp, "config.json"), "w", encoding="utf-8") as f:
            json.dump({"listen_port": 18777}, f)
        check("gateway_port 读 root/config.json", R.gateway_port(tmp) == 18777)
        check("没有 config.json 时回落到 18800",
              R.gateway_port(os.path.join(tmp, "nope")) == 18800)
        raw = "尝试读取旧日志".encode("gbk")
        check("decode_log_bytes 解 GBK 不抛异常", G.decode_log_bytes(raw) == "尝试读取旧日志")
        log = os.path.join(tmp, "old.log")
        with open(log, "wb") as f:
            f.write(raw)
        check("read_log_text 读 GBK 日志正确", G.read_log_text(log) == "尝试读取旧日志")
        check("G 与 R 的解码实现一致", R.decode_log_bytes(raw) == G.decode_log_bytes(raw))
        git_short = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT,
                                   capture_output=True, text=True).stdout.strip()
        check("version_tag 与 git 短 HEAD 同口径",
              bool(git_short) and G.version_tag(ROOT) == git_short,
              (G.version_tag(ROOT), git_short))
        st = R.status(port, 0.5)
        check("空端口 status healthy=false 且字段齐",
              st.get("healthy") is False and st.get("port") == port
              and st.get("pid") is None and st.get("version") is None, st)
        check("空端口 _port_owners 为空", R._port_owners(port) == [])
        check("find_instances(root=tmp) 能找到根过滤接口",
              isinstance(G.find_instances(root=tmp), list))
        old_env = os.environ.get(G.ENV_NO_AUTOSTART)
        os.environ[G.ENV_NO_AUTOSTART] = "1"
        try:
            res = R.ensure_guard(tmp, pick_port(), wait_sec=1.0,
                                 launcher=lambda *a, **k: (_ for _ in ()).throw(
                                     AssertionError("不应调用 launcher")))
        finally:
            if old_env is None:
                os.environ.pop(G.ENV_NO_AUTOSTART, None)
            else:
                os.environ[G.ENV_NO_AUTOSTART] = old_env
        check("NO_AUTOSTART 时 ensure_guard 直接失败、不自己起壳",
              res.get("ok") is False and "禁止自动拉起" in res.get("error", ""), res)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    try:
        main()
    finally:
        print("\n%d 项失败" % len(fails))
        for f in fails:
            print("  FAIL", f)
    sys.exit(1 if fails else 0)
