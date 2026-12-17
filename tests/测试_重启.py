"""重启的回归：找得到僵尸、杀得掉、起得来、不会二次重启。

为什么要有这几条（2026-12-18 停摆事故）：老的 重启.bat 只按「18800 有没有
LISTENING」找进程杀——不监听端口的孤儿实例永远杀不到，越重启僵尸越多；起新进程
又用 `start /min` 一扔不管，只确认「端口有人监听」，不确认「监听者是不是刚起的那一个」。
AI 读不到结论就再跑一遍重启，端口抢占、新实例退出、服务彻底没了。

这里用**假网关**覆盖逻辑面（自己写一份 chain_router.py 当替身：命令行能匹配、
行为可控），再真起一次真网关验 /healthz 的身份四件套。全部走临时端口（18899 /
18898），绝不碰 18800 上的线上实例。

跑法：python -I -X utf8 tests/测试_重启.py
"""
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from router import restart as R          # noqa: E402

PORT = 18899          # 假网关用的临时端口（不碰线上 18800）
REAL_PORT = None      # 真网关验 /healthz 用：开工时从一组冷门端口里挑空的
TMP = tempfile.mkdtemp(prefix="crt_restart_")


def pick_free(preferred):
    """18898 这类端口可能正好被别的测试占了：占了就顺延，绝不跟线上抢。"""
    for port in list(preferred):
        if not R._port_owners(port):
            return port
    raise RuntimeError("冷门端口都被占满了：%s" % (list(preferred),))
FAKE_DIR = os.path.join(TMP, "fake")
FAKE = os.path.join(FAKE_DIR, "chain_router.py")
SPAWNED = []
fails = []


def check(label, cond, extra=""):
    print(("ok   " if cond else "FAIL ") + label + (("  " + str(extra)) if extra else ""),
          flush=True)
    if not cond:
        fails.append(label)


FAKE_SRC = """
import json, os, sys, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

mode = sys.argv[1].strip()
if mode == "zombie":
    while True:                      # 只挂着不监听：老脚本按端口永远找不到它
        time.sleep(3600)
port = int(mode)
boot = sys.argv[2].strip()


class H(BaseHTTPRequestHandler):
    def do_GET(self):
        body = json.dumps({"ok": True, "pid": os.getpid(), "boot": boot,
                           "started_at": int(time.time()), "version": "fake"}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


ThreadingHTTPServer(("127.0.0.1", port), H).serve_forever()
"""


def dump_logs():
    out = []
    for name in sorted(os.listdir(TMP)):
        if name.endswith(".log"):
            with open(os.path.join(TMP, name), encoding="utf-8", errors="replace") as f:
                out.append("%s=%r" % (name, f.read()[:400]))
    return " | ".join(out) or "（没有日志）"


def _spawn(args):
    log_path = os.path.join(TMP, "spawn_%d.log" % (len(SPAWNED) + 1))
    log = open(log_path, "a", encoding="utf-8")
    proc = subprocess.Popen([sys.executable, "-X", "utf8", FAKE] + args,
                            cwd=FAKE_DIR, stdout=log, stderr=log)
    SPAWNED.append(proc.pid)
    return proc.pid


def spawn_live(port, boot):
    """起一个「真监听」的假网关，等它把 /healthz 答上来再返回。"""
    pid = _spawn([str(port), boot])
    deadline = time.time() + 10
    while time.time() < deadline:
        info = R.probe(port)
        if info and info.get("pid") == pid:
            return pid
        time.sleep(0.1)
    raise RuntimeError("假网关 10 秒还没起来（pid=%d port=%d）"
                       "\n  活着=%s 端口主人=%s probe=%s\n  日志：%s"
                       % (pid, port, R.pid_alive(pid), R._port_owners(port),
                          R.probe(port), dump_logs()))


def spawn_zombie():
    pid = _spawn(["zombie"])
    time.sleep(0.6)          # 没监听，只能按 pid 判断它活着
    if not R.pid_alive(pid):
        raise RuntimeError("僵尸假实例没起来")
    return pid


def fake_lister():
    """只看我们自己那份假 chain_router.py 起的实例；机器上别的实例一律不碰。"""
    return [(pid, cmd) for pid, cmd in R._list_processes()
            if FAKE_DIR.lower() in (cmd or "").lower()]


def kill_quietly(pid):
    if pid in SPAWNED and R.pid_alive(pid):
        R.kill(pid, timeout=5)


def clear_port(port):
    for pid in R._port_owners(port):
        if pid in SPAWNED:
            R.kill(pid)


def cleanup():
    for pid in list(SPAWNED):
        try:
            if R.pid_alive(pid):
                R.kill(pid, timeout=5)
        except Exception as exc:                 # 清理时报错只提示，不影响结论
            print("清理 pid=%d 失败：%s" % (pid, exc), flush=True)
    shutil.rmtree(TMP, ignore_errors=True)


def fetch_raw(port):
    try:
        with urllib.request.urlopen("http://127.0.0.1:%d/healthz" % port, timeout=1.5) as r:
            return json.loads(r.read().decode("utf-8"))
    except (OSError, ValueError):
        return None


def run_cli(argv):
    """跑 router.restart 的命令行入口，返回 (输出行, 退出码)。"""
    buf = io.StringIO()
    old = sys.stdout
    try:
        sys.stdout = buf
        code = R.main(list(argv))
    finally:
        sys.stdout = old
    return [ln for ln in buf.getvalue().splitlines() if ln.strip()], code


def main():
    os.makedirs(FAKE_DIR, exist_ok=True)
    with open(FAKE, "w", encoding="utf-8") as f:
        f.write(FAKE_SRC)

    global REAL_PORT
    REAL_PORT = pick_free([18898, 18897, 18896, 18895, 18894])
    check("真网关端口挑了空的 %d（不抢线上 18800）" % REAL_PORT,
          not R._port_owners(REAL_PORT))

    print("---- 1. 僵尸杀得到：按命令行找，不按端口找 ----")
    live_pid = spawn_live(PORT, "boot-old")
    zombie_pid = spawn_zombie()
    found = dict(R.find_instances(lister=fake_lister))
    check("新实例找得到", live_pid in found)
    check("不监听端口的僵尸也找得到", zombie_pid in found)
    check("两个都在（按端口找只会有一个）", len(found) >= 2, len(found))
    by_port = R._port_owners(PORT)
    check("对照：老口径只看端口，僵尸漏网",
          live_pid in by_port and zombie_pid not in by_port, by_port)

    print("---- 2. restart 之后旧的没了、新实例 boot 变了 ----")
    before = R.probe(PORT)
    out = R.restart(PORT, wait_sec=20,
                    launcher=lambda p: spawn_live(p, "boot-new"),
                    lister=fake_lister, killer=R.kill)
    check("restart 成功", out["ok"] is True, out.get("error"))
    check("旧实例真的死了", not R.pid_alive(live_pid))
    check("僵尸也被清掉了", not R.pid_alive(zombie_pid))
    check("清掉名单里两个都在", set(out["killed"]) >= {live_pid, zombie_pid}, out["killed"])
    check("新 pid 是新的", out["pid"] not in (live_pid, zombie_pid), out["pid"])
    check("新 boot 与重启前不同", out["boot"] != before["boot"],
          (before["boot"], out["boot"]))
    check("端口上只剩一个监听者且就是它", R._port_owners(PORT) == [out["pid"]],
          R._port_owners(PORT))

    print("---- 3. 起不来时返回失败和原因，不抛异常 ----")
    clear_port(PORT)                     # 先让端口空出来，逼它必须真起
    sleeper = spawn_zombie()             # 这次的「新实例」只会睡，永远不会监听
    try:
        bad = R.restart(PORT, wait_sec=1.5, launcher=lambda p: sleeper,
                        lister=fake_lister, killer=R.kill)
    except Exception as exc:             # 真抛异常就是这条要抓的回归
        bad = {"ok": None, "error": "抛异常了：%r" % exc}
    check("返回 ok=False", bad.get("ok") is False, bad)
    check("带得出原因（超时）", "超时" in (bad.get("error") or ""), bad.get("error"))
    kill_quietly(sleeper)

    print("---- 4. 端口被非网关进程占着：报 PID、不杀 ----")
    occ = subprocess.Popen([sys.executable, "-X", "utf8", "-m", "http.server", str(PORT),
                            "--bind", "127.0.0.1"],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    SPAWNED.append(occ.pid)
    time.sleep(1.0)
    busy = R.restart(PORT, wait_sec=1.5, launcher=lambda p: 0, lister=lambda: [])
    check("返回 ok=False", busy["ok"] is False, busy)
    check("报告了占用者 PID", busy.get("occupier_pid") == occ.pid,
          (busy.get("occupier_pid"), occ.pid))
    check("没有杀占用者", R.pid_alive(occ.pid))
    R.kill(occ.pid)

    print("---- 5. 已经健康且没有僵尸：不杀不启 ----")
    pid5 = spawn_live(PORT, "boot-stay")
    calls = []
    same = R.restart(PORT, wait_sec=5, launcher=lambda p: calls.append("start:%s" % p),
                     lister=fake_lister, killer=lambda p: calls.append("kill:%d" % p))
    check("认为无需重启", same["ok"] is True and same["restarted"] is False, same)
    check("pid 没变", same["pid"] == pid5, (same["pid"], pid5))
    check("一个都没杀、也没起", calls == [] and same["killed"] == [], calls)
    check("实例还活着", R.pid_alive(pid5))

    print("---- 6. 真网关 /healthz 的身份四件套 ----")
    install = os.path.join(TMP, "install")
    os.makedirs(os.path.join(install, "router"), exist_ok=True)
    shutil.copy2(os.path.join(ROOT, "chain_router.py"), install)
    for name in os.listdir(os.path.join(ROOT, "router")):
        if name.endswith(".py"):
            shutil.copy2(os.path.join(ROOT, "router", name),
                         os.path.join(install, "router", name))
    with open(os.path.join(install, "config.json"), "w", encoding="utf-8") as f:
        json.dump({"listen_port": REAL_PORT, "listen_key": "test-key",
                   "providers": {}, "chains": {}}, f, ensure_ascii=False)

    def real_up():
        proc = subprocess.Popen([sys.executable, "-X", "utf8", "chain_router.py", "--no-browser"],
                                cwd=install, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL)
        SPAWNED.append(proc.pid)
        # 只要 /healthz 答了就算起来了；答的内容对不对由下面几条各自断言，
        # 这样旧版（没有 pid/boot/version）会逐条红，而不是一抛异常就看不到后面的项。
        deadline = time.time() + 90
        while time.time() < deadline:
            raw = fetch_raw(REAL_PORT)
            if raw is not None:
                return proc.pid, raw
            time.sleep(0.25)
        raise RuntimeError("真网关 90 秒没起来（pid=%d）" % proc.pid)

    pid_a, raw_a = real_up()
    check("四个字段都在",
          all(k in raw_a for k in ("pid", "boot", "started_at", "version")),
          sorted(raw_a))
    check("pid 是那个进程自己的", raw_a.get("pid") == pid_a, (raw_a.get("pid"), pid_a))
    check("boot 是 12 位十六进制",
          isinstance(raw_a.get("boot"), str) and len(raw_a["boot"]) == 12,
          raw_a.get("boot"))
    check("started_at 是 epoch 秒",
          isinstance(raw_a.get("started_at"), int)
          and abs(raw_a["started_at"] - time.time()) < 180, raw_a.get("started_at"))
    check("version 非空（git 短号或 mtime）",
          bool(str(raw_a.get("version") or "").strip()), raw_a.get("version"))
    check("原有 ok 字段还在（向后兼容）", raw_a.get("ok") is True)
    R.kill(pid_a)
    pid_b, raw_b = real_up()
    check("两次启动 boot 不同", raw_a.get("boot") != raw_b.get("boot"),
          (raw_a.get("boot"), raw_b.get("boot")))
    R.kill(pid_b)

    print("---- 7. 幂等：连着调两次不会出现两个监听者 ----")
    clear_port(PORT)
    first = R.restart(PORT, wait_sec=20, launcher=lambda p: spawn_live(p, "boot-one"),
                      lister=fake_lister, killer=R.kill)
    second_calls = []
    second = R.restart(PORT, wait_sec=5,
                       launcher=lambda p: second_calls.append("start:%s" % p),
                       lister=fake_lister,
                       killer=lambda p: second_calls.append("kill:%d" % p))
    check("第一次起来了", first["ok"] is True, first.get("error"))
    check("第二次什么都没干",
          second["ok"] is True and second["restarted"] is False and second_calls == [],
          (second, second_calls))
    check("第二次 pid 与第一次一致", second["pid"] == first["pid"],
          (second["pid"], first["pid"]))
    check("端口上只有一个监听者", len(R._port_owners(PORT)) == 1, R._port_owners(PORT))

    print("---- 8. 命令行文案与退出码 ----")
    real_restart = R.restart
    try:
        R.restart = lambda *a, **k: {"ok": True, "restarted": True, "pid": 4242,
                                     "boot": "abcdef123456", "version": "0bf9cc8",
                                     "killed": [11, 22], "error": None,
                                     "occupier_pid": None, "started_at": 1}
        lines, code = run_cli(["--port", str(PORT)])
        check("成功文案对得上",
              lines[0] == "重启成功 pid=4242 boot=abcdef123456 版本=0bf9cc8 清掉旧实例=11,22",
              lines)
        check("成功退出码 0", code == 0, code)
        R.restart = lambda *a, **k: {"ok": True, "restarted": False, "pid": 777,
                                     "boot": "b", "version": "v", "killed": [],
                                     "error": None, "occupier_pid": None, "started_at": 1}
        lines, code = run_cli(["--port", str(PORT)])
        check("无需重启文案对得上", lines[0] == "无需重启：当前实例 pid=777 健康", lines)
        check("无需重启退出码 0", code == 0, code)
        R.restart = lambda *a, **k: {"ok": False, "restarted": False, "pid": None,
                                     "boot": None, "version": None, "killed": [],
                                     "error": "端口 18899 被非网关进程 999 占用",
                                     "occupier_pid": 999, "started_at": None}
        lines, code = run_cli(["--port", str(PORT)])
        check("失败文案带原因",
              lines[0] == "重启失败：端口 18899 被非网关进程 999 占用", lines)
        check("另外单独点名占用者且说明没杀",
              len(lines) > 1 and "999" in lines[1] and "未杀" in lines[1], lines)
        check("失败退出码 1", code == 1, code)
    finally:
        R.restart = real_restart


if __name__ == "__main__":
    try:
        main()
    finally:
        cleanup()
    print("\n%d 项失败" % len(fails))
    for f in fails:
        print("  FAIL", f)
    sys.exit(1 if fails else 0)
