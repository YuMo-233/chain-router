# -*- coding: utf-8 -*-
"""常驻壳 router.guard 的回归：进程树隔离、自动恢复、单实例、三种 JSON 结论、GBK 日志解码。

跑法：python -I -X utf8 tests/测试_常驻壳.py
"""
import io
import json
import os
import shutil
import socket
import stat
import subprocess
import sys
import time
import urllib.request

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from router import guard as G          # noqa: E402
from router import restart as R        # noqa: E402

PY = sys.executable
TMP = os.path.join(ROOT, "runtime", "_test_guard_%d" % os.getpid())
EMPTY = os.path.join(ROOT, "runtime", "_test_guard_empty_%d" % os.getpid())
TASK = "ChainRouterGuardTest_%d" % os.getpid()
fails = []
procs = []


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


def rmtree(path):
    def onerror(func, p, exc):
        try:
            os.chmod(p, stat.S_IWRITE)
            func(p)
        except Exception:
            pass
    shutil.rmtree(path, onerror=onerror)


def run_cli(args, env=None, timeout=90):
    full = dict(os.environ)
    if env:
        full.update(env)
    p = subprocess.run([PY, "-X", "utf8", "-m", "router.restart"] + list(args),
                       cwd=ROOT, env=full, capture_output=True, timeout=timeout)
    out = p.stdout.decode("utf-8", errors="replace")
    lines = [ln.strip() for ln in out.splitlines() if ln.strip()]
    obj = None
    if lines:
        try:
            obj = json.loads(lines[-1])
        except ValueError:
            obj = None
    return p.returncode, lines, obj, p.stderr.decode("utf-8", errors="replace")


def wait_health(port, version=None, timeout=30.0):
    deadline = time.time() + timeout
    info = None
    while time.time() < deadline:
        info = G.probe(port, 0.7)
        if info and (version is None or info.get("version") == version):
            return info
        time.sleep(0.2)
    return info


def wait_port_owners(port, timeout=10.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        owners = G._port_owners(port)
        if owners:
            return owners
        time.sleep(0.2)
    return []


def guard_ping(cp):
    return G.ping(cp, 1.0)


def setup_root():
    rmtree(TMP)
    os.makedirs(os.path.join(TMP, "router"))
    shutil.copy2(os.path.join(ROOT, "chain_router.py"), TMP)
    for name in os.listdir(os.path.join(ROOT, "router")):
        if name.endswith(".py"):
            shutil.copy2(os.path.join(ROOT, "router", name),
                         os.path.join(TMP, "router", name))
    common = subprocess.run(["git", "rev-parse", "--git-common-dir"], cwd=ROOT,
                            capture_output=True, text=True, check=True).stdout.strip()
    if not os.path.isabs(common):
        common = os.path.join(ROOT, common)
    subprocess.run(["git", "init", "-q"], cwd=TMP, check=True, capture_output=True)
    subprocess.run(["git", "symbolic-ref", "HEAD", "refs/heads/master"], cwd=TMP,
                   check=True, capture_output=True)
    os.makedirs(os.path.join(TMP, ".git", "objects", "info"), exist_ok=True)
    with open(os.path.join(TMP, ".git", "objects", "info", "alternates"),
              "w", encoding="utf-8") as f:
        f.write(os.path.join(common, "objects").replace("\\", "/"))


def git_short(cwd, rev):
    return subprocess.run(["git", "rev-parse", "--short", rev], cwd=cwd,
                          capture_output=True, text=True, check=True).stdout.strip()


def cleanup():
    try:
        G.request(CP, {"action": "shutdown"}, timeout=3.0, connect_timeout=0.5)
    except Exception:
        pass
    time.sleep(0.3)
    try:
        for pid, cmd in G._list_processes():
            low = (cmd or "").lower()
            if (TMP.lower() in low or EMPTY.lower() in low) and pid != os.getpid():
                try:
                    G.kill(pid, timeout=3.0)
                except Exception:
                    pass
    except Exception:
        pass
    for proc in procs:
        try:
            if proc.poll() is None:
                proc.kill()
        except Exception:
            pass
    try:
        subprocess.run(["schtasks", "/Delete", "/TN", TASK, "/F"],
                       capture_output=True, timeout=10)
    except Exception:
        pass
    for path in (TMP, EMPTY):
        try:
            rmtree(path)
        except Exception:
            pass


def main():
    global CP
    setup_root()
    CP = pick_port()
    PORT = pick_port()
    while PORT == CP:
        PORT = pick_port()
    with open(os.path.join(TMP, "config.json"), "w", encoding="utf-8") as f:
        json.dump({"listen_port": PORT, "listen_key": "test-key",
                   "providers": {}, "chains": {}}, f, ensure_ascii=False)
    common_cur = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT,
                                capture_output=True, text=True, check=True).stdout.strip()
    p = subprocess.run(["git", "rev-parse", "611bce7"], cwd=ROOT,
                       capture_output=True, text=True)
    old_full = "611bce7" if p.returncode == 0 else subprocess.run(
        ["git", "rev-parse", "HEAD~1"], cwd=ROOT, capture_output=True,
        text=True, check=True).stdout.strip()
    CUR_SHORT = git_short(ROOT, common_cur)
    OLD_SHORT = git_short(TMP, old_full)
    subprocess.run(["git", "update-ref", "refs/heads/master", old_full], cwd=TMP,
                   check=True)

    print("---- A. 壳由进程树外机制启动（WMI），版本不一致时重启成功且调用者树被杀后网关还活着 ----")
    inst = subprocess.run([PY, "-X", "utf8", "-m", "router.guard", "--install",
                           "--root", TMP, "--control-port", str(CP),
                           "--task-name", TASK, "--wait", "35"],
                          cwd=ROOT, capture_output=True, timeout=90)
    inst_out = inst.stdout.decode("utf-8", errors="replace")
    inst_lines = [ln for ln in inst_out.splitlines() if ln.strip()]
    inst_obj = None
    if inst_lines:
        try:
            inst_obj = json.loads(inst_lines[-1])
        except ValueError:
            pass
    check("--install 成功并拉起壳", inst.returncode == 0 and bool(inst_obj and inst_obj.get("ok")),
          (inst.returncode, inst_out[:300], inst.stderr.decode("utf-8", "replace")[:300]))
    check("--install 说明机制（schtasks 或 WMI 同等机制）",
          bool(inst_obj and inst_obj.get("mechanism") in ("schtasks", "wmi")),
          inst_obj and inst_obj.get("mechanism"))
    if inst_obj and inst_obj.get("mechanism") == "wmi":
        check("WMI 降级时带 warning 说明登录自启需管理员",
              bool(inst_obj.get("warning")), inst_obj.get("warning"))
    pong = guard_ping(CP)
    parent = (pong or {}).get("guard_parent")
    check("壳父进程不是 python（是 WmiPrvSE / svchost 这类进程树外宿主）",
          str(parent or "").lower() in ("wmiprvse.exe", "svchost.exe", "taskeng.exe"),
          parent)
    old_info = wait_health(PORT, OLD_SHORT, timeout=35)
    check("初始网关 healthy 且版本是旧提交 %s" % OLD_SHORT,
          bool(old_info and old_info.get("version") == OLD_SHORT), old_info)
    old_pid = (old_info or {}).get("pid")
    old_boot = (old_info or {}).get("boot")
    old_guard = (pong or {}).get("pid")

    # 代码版本变新：把临时 root 的嵌套 git 切回当前提交，网关还是旧的。
    subprocess.run(["git", "update-ref", "refs/heads/master", common_cur], cwd=TMP,
                   check=True)
    check("版本切换后 version_tag 是当前提交 %s" % CUR_SHORT,
          G.version_tag(TMP) == CUR_SHORT, G.version_tag(TMP))

    caller = os.path.join(TMP, "_caller.py")
    caller_src = "\n".join([
        "import sys, time",
        "sys.path.insert(0, %r)" % ROOT,
        "from router import restart",
        "out_path = sys.argv[1]",
        "real = sys.stdout",
        "fh = open(out_path, 'w', encoding='utf-8')",
        "sys.stdout = fh",
        "try:",
        "    code = restart.main(sys.argv[2:])",
        "finally:",
        "    try: fh.flush()",
        "    except Exception: pass",
        "    sys.stdout = real",
        "    fh.close()",
        "open(out_path + '.done', 'w').write(str(code))",
        "time.sleep(120)",
    ])
    with open(caller, "w", encoding="utf-8") as f:
        f.write(caller_src)
    result_path = os.path.join(TMP, "caller_result.json")
    proc_log = open(os.path.join(TMP, "caller.log"), "wb")
    proc = subprocess.Popen([PY, "-X", "utf8", caller, result_path,
                             "--root", TMP, "--guard-port", str(CP),
                             "--port", str(PORT), "--wait", "35"],
                            cwd=ROOT, stdout=proc_log, stderr=subprocess.STDOUT)
    procs.append(proc)
    deadline = time.time() + 90
    while time.time() < deadline and not os.path.exists(result_path + ".done"):
        time.sleep(0.2)
    done = os.path.exists(result_path + ".done")
    raw_out = ""
    if os.path.exists(result_path):
        with open(result_path, "r", encoding="utf-8", errors="replace") as f:
            raw_out = f.read()
    check("调用者拿到了重启结论", bool(done) and bool(raw_out.strip()), raw_out[:200])
    out_lines = [ln.strip() for ln in raw_out.splitlines() if ln.strip()]
    obj = None
    if out_lines:
        try:
            obj = json.loads(out_lines[-1])
        except ValueError:
            pass
    check("重启后版本不一致被真实重启（restarted=true）",
          bool(obj and obj.get("ok") is True and obj.get("restarted") is True
               and obj.get("status") == "restarted"), obj)
    check("新实例 pid/boot 与旧的不同、版本=当前提交",
          bool(obj and obj.get("pid") and obj.get("pid") != old_pid
               and obj.get("boot") != old_boot and obj.get("version") == CUR_SHORT),
          (old_pid, obj and obj.get("pid"), obj and obj.get("version")))
    check("旧实例被记进 killed",
          bool(obj and old_pid in (obj.get("killed") or [])), obj and obj.get("killed"))
    new_pid = obj.get("pid") if obj else None
    subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                   capture_output=True, timeout=15)
    try:
        proc.wait(timeout=5)
    except Exception:
        pass
    time.sleep(0.6)
    after = G.probe(PORT, 1.0)
    check("调用者整棵进程树被杀后，新网关仍然健康",
          bool(after and after.get("pid") == new_pid and after.get("version") == CUR_SHORT),
          after)
    check("调用者树外的壳仍然在线", bool(guard_ping(CP)), guard_ping(CP))
    check("同根只剩一个网关实例",
          [p for p, _c in G.find_instances(root=TMP)] == [new_pid],
          G.find_instances(root=TMP))

    print("---- B. 已是最新且健康：无需重启不杀不启；--force 才强制重启 ----")
    pid_now = new_pid
    rc, lines, b1, err = run_cli(["--root", TMP, "--guard-port", str(CP),
                                  "--port", str(PORT), "--wait", "30"])
    check("第二次调用输出恰好一行 JSON，退出码 0",
          rc == 0 and len(lines) == 1 and isinstance(b1, dict), (rc, lines, err))
    check("status=already_current、restarted=false、pid/boot 不变、killed 空",
          bool(b1 and b1.get("ok") is True and b1.get("status") == "already_current"
               and b1.get("restarted") is False and b1.get("pid") == pid_now
               and b1.get("version") == CUR_SHORT and b1.get("killed") == []
               and b1.get("error") is None), b1)
    check("无需重启的 message 写明当前 pid 和版本",
          bool(b1 and str(pid_now) in b1.get("message", "")
               and CUR_SHORT in b1.get("message", "")), b1 and b1.get("message"))
    rc, lines, b2, err = run_cli(["--root", TMP, "--guard-port", str(CP),
                                  "--port", str(PORT), "--wait", "35", "--force"])
    check("--force 返回 restarted=true、新 pid、版本当前、旧 pid 在 killed",
          bool(rc == 0 and b2 and b2.get("ok") is True and b2.get("restarted") is True
               and b2.get("status") == "restarted" and b2.get("pid")
               and b2.get("pid") != pid_now and b2.get("version") == CUR_SHORT
               and pid_now in (b2.get("killed") or [])), (rc, b2, err))
    pid_now = b2.get("pid") if b2 else None

    print("---- C. 壳被杀：重新拉起后清掉残留网关并恢复健康 ----")
    pong = guard_ping(CP)
    old_guard = (pong or {}).get("pid")
    old_gw = pid_now
    G.kill(old_guard, timeout=8.0)
    time.sleep(0.5)
    check("壳确实被杀", not G.pid_alive(old_guard), old_guard)
    rc, lines, c1, err = run_cli(["--root", TMP, "--guard-port", str(CP),
                                  "--port", str(PORT), "--wait", "35"])
    check("壳不在时 restart 能自动把壳拉起并返回成功",
          bool(rc == 0 and c1 and c1.get("ok") is True), (rc, c1, err))
    pong2 = guard_ping(CP)
    new_guard = (pong2 or {}).get("pid")
    check("新壳 pid 与旧壳不同，父进程仍在进程树外",
          bool(new_guard and new_guard != old_guard
               and str((pong2 or {}).get("guard_parent") or "").lower()
               in ("wmiprvse.exe", "svchost.exe", "taskeng.exe")),
          (old_guard, new_guard, pong2 and pong2.get("guard_parent")))
    after_c = wait_health(PORT, CUR_SHORT, timeout=20)
    check("恢复后的网关 healthy、版本当前、pid 已换新",
          bool(after_c and after_c.get("version") == CUR_SHORT
               and after_c.get("pid") != old_gw), (old_gw, after_c))
    pid_now = (after_c or {}).get("pid")
    check("旧网关已不在、同根只剩一个实例",
          not G.pid_alive(old_gw) and [p for p, _c in G.find_instances(root=TMP)] == [pid_now],
          (old_gw, G.find_instances(root=TMP)))

    print("---- D. 单实例：重复 --serve 直接返回已在运行；僵尸清干净 ----")
    p0 = guard_ping(CP)
    dup = subprocess.run([PY, "-X", "utf8", "-m", "router.guard", "--serve",
                          "--root", TMP, "--control-port", str(CP)],
                         cwd=ROOT, capture_output=True, timeout=20)
    dup_out = dup.stdout.decode("utf-8", errors="replace")
    dup_lines = [ln for ln in dup_out.splitlines() if ln.strip()]
    dup_obj = None
    if dup_lines:
        try:
            dup_obj = json.loads(dup_lines[-1])
        except ValueError:
            pass
    check("重复启动的壳直接退出并说明 already_running",
          dup.returncode == 0 and bool(dup_obj and dup_obj.get("already_running") is True),
          (dup.returncode, dup_out[:300], dup.stderr.decode("utf-8", "replace")[:300]))
    check("常驻的壳 pid 没被替换", (guard_ping(CP) or {}).get("pid") == (p0 or {}).get("pid"),
          (p0, guard_ping(CP)))
    zombie = subprocess.Popen(
        [PY, "-c", "import time; time.sleep(3600)", os.path.join(TMP, "chain_router.py")],
        cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    procs.append(zombie)
    found_z = []
    deadline = time.time() + 12
    while time.time() < deadline:
        found_z = [p for p, _c in G.find_instances(root=TMP) if p == zombie.pid]
        if found_z:
            break
        time.sleep(0.2)
    check("假僵尸（不监听端口、命令行含 root/chain_router.py）能被按命令行找到",
          found_z == [zombie.pid], G.find_instances(root=TMP))
    rc, lines, d1, err = run_cli(["--root", TMP, "--guard-port", str(CP),
                                  "--port", str(PORT), "--wait", "35", "--force"])
    check("--force 重启成功", bool(rc == 0 and d1 and d1.get("ok") is True
                                   and d1.get("restarted") is True), (rc, d1, err))
    check("僵尸也被清掉且不在存活",
          not G.pid_alive(zombie.pid), zombie.poll())
    pid_now = d1.get("pid") if d1 else None
    check("同根只剩新网关一个实例",
          [p for p, _c in G.find_instances(root=TMP)] == [pid_now],
          G.find_instances(root=TMP))

    print("---- E. 三种结论形状：成功/无需重启/失败 ----")
    for label, o in (("成功", obj), ("无需重启", b1), ("失败", None)):
        pass
    def shape_ok(o, status, ok):
        need = ("ok", "status", "restarted", "pid", "boot", "version",
                "started_at", "killed", "error", "message")
        return (isinstance(o, dict) and all(k in o for k in need)
                and o.get("status") == status and o.get("ok") is ok
                and isinstance(o.get("message"), str) and bool(o.get("message")))
    check("成功形状：ok=true status=restarted restarted=true pid/boot/version 齐全",
          shape_ok(obj, "restarted", True) and obj.get("restarted") is True
          and obj.get("error") is None, obj)
    check("无需重启形状：ok=true status=already_current restarted=false error=null",
          shape_ok(b1, "already_current", True) and b1.get("restarted") is False
          and b1.get("error") is None, b1)
    os.makedirs(EMPTY, exist_ok=True)
    with open(os.path.join(EMPTY, "config.json"), "w", encoding="utf-8") as f:
        json.dump({"listen_port": pick_port(), "providers": {}, "chains": {}}, f)
    cp2 = pick_port()
    rc, lines, e1, err = run_cli(
        ["--root", EMPTY, "--guard-port", str(cp2), "--port", str(pick_port())],
        env={G.ENV_NO_AUTOSTART: "1"}, timeout=30)
    check("失败形状（壳不可用）：ok=false status=failed、单行 JSON、退出码 1",
          bool(rc == 1 and len(lines) == 1 and shape_ok(e1, "failed", False)
               and e1.get("restarted") is False and e1.get("pid") is None
               and e1.get("error") and any(w in e1.get("error", "")
               for w in ("常驻壳", "guard"))), (rc, e1, err))
    check("失败 message 以重启失败开头",
          bool(e1 and e1.get("message", "").startswith("重启失败")),
          e1 and e1.get("message"))

    # 端口被非网关进程占用：报 occupier_pid，一个都不杀。
    G.stop_guard(CP, wait_sec=5)
    deadline = time.time() + 10
    while time.time() < deadline and G._port_owners(PORT):
        time.sleep(0.2)
    occ = subprocess.Popen([PY, "-X", "utf8", "-m", "http.server", str(PORT),
                            "--bind", "127.0.0.1"], cwd=ROOT,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    procs.append(occ)
    wait_port_owners(PORT, 8)
    ok_guard = G.launch_guard(TMP, CP, wait_sec=25, task_name=TASK)
    check("占用场景下壳仍能拉起", bool(ok_guard.get("ok")), ok_guard)
    rc, lines, e2, err = run_cli(["--root", TMP, "--guard-port", str(CP),
                                  "--port", str(PORT), "--wait", "5"])
    check("端口被非网关占用：failed + occupier_pid 正确 + 占用者未被杀",
          bool(rc == 1 and e2 and shape_ok(e2, "failed", False)
               and e2.get("occupier_pid") == occ.pid
               and "占用" in (e2.get("error") or "")
               and occ.poll() is None), (rc, e2, err))
    check("失败 JSON 也带 reason=port_occupied",
          bool(e2 and e2.get("reason") == "port_occupied"), e2 and e2.get("reason"))
    try:
        occ.kill()
    except Exception:
        pass

    print("---- F. GBK 日志/命令输出解码不抛异常 ----")
    raw_gbk = "尝试读取旧日志".encode("gbk")
    check("decode_log_bytes 能解 GBK（0xb3 这类开头不再 UnicodeDecodeError）",
          G.decode_log_bytes(raw_gbk) == "尝试读取旧日志", repr(G.decode_log_bytes(raw_gbk)))
    check("decode_bytes 同样能解 GBK",
          G.decode_bytes(raw_gbk) == "尝试读取旧日志", repr(G.decode_bytes(raw_gbk)))
    log_path = os.path.join(TMP, "gbk.log")
    with open(log_path, "wb") as f:
        f.write(raw_gbk)
    check("read_log_text 读 GBK 日志文件得到正确中文",
          G.read_log_text(log_path) == "尝试读取旧日志", repr(G.read_log_text(log_path)))
    check("restart.decode_log_bytes 这是同一个容错实现",
          R.decode_log_bytes(raw_gbk) == "尝试读取旧日志", repr(R.decode_log_bytes(raw_gbk)))
    check("乱码字节也只是替换字符，不抛异常",
          isinstance(G.decode_log_bytes(b"\xff\xfe\xfd"), str))
    rc_cmd, out_cmd, err_cmd = G._run_cmd(
        [PY, "-c", "import sys; sys.stdout.buffer.write('尝试读取旧日志'.encode('gbk'))"])
    check("_run_cmd 读 GBK 控制台输出不抛异常且中文对",
          rc_cmd == 0 and "尝试读取旧日志" in out_cmd, (rc_cmd, repr(out_cmd), err_cmd))


if __name__ == "__main__":
    try:
        main()
    finally:
        cleanup()
    print("\n%d 项失败" % len(fails))
    for f in fails:
        print("  FAIL", f)
    sys.exit(1 if fails else 0)
