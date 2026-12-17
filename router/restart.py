# -*- coding: utf-8 -*-
"""
router/restart.py —— 重启服务：一次调用、结果确定、机器可读。

为什么要有这一份（2026-12-18 事故复盘）：
    重启.bat 老实现只认 `netstat :18800 LISTENING` 的监听者，而网关可能因为端口抢占
    后自己退出，留下一个「进程还在、端口已经不监听」的孤儿实例。老脚本永远杀不到孤儿，
    越重启僵尸越多；而 `start /min` 分离起的新进程一旦打印「端口已被占用」就退出，
    服务彻底没了——网关死了就没人接着说话，直接停摆。

这一份把「杀旧实例 → 起新实例 → 轮询 /healthz 确认起来」做成一条代码路径，
人和 AI 走同一个入口：

    python -X utf8 -m router.restart                  # 用 config.json 的 listen_port
    python -X utf8 -m router.restart --port 18899
    python -X utf8 -m router.restart --keep-pid 4792  # 临时端口自测时保护别的实例

三种结局（文案与退出码都确定，AI 读得懂，不用猜）：
    成功   重启成功 pid=<新PID> boot=<新boot> 版本=<version> 清掉旧实例=<pid列表>   exit 0
    没事干 无需重启：当前实例 pid=... 健康                                        exit 0
    失败   重启失败：<具体原因>（端口被非网关进程占用时另给占用者 PID，且不杀它）   exit 1

关键设计：
    1. 找实例按命令行匹配 `chain_router.py`，不看端口——僵尸不监听端口，只看端口
       永远找不到它。
    2. 起新进程必须等 /healthz 明确回来，且要求 boot 标识与重启前不同、pid 是新的：
       确认「确实是刚起的那个」，不会撞上一个旧实例蒙混过关。
    3. 没有任何需要清理的实例时，绝不杀也不起（幂等）：同一秒被调用两次，第二次只打印
       「无需重启」，不会起第二个实例去抢端口。
"""

import argparse
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request

APP_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT_SCRIPT = "chain_router.py"
HEALTHZ_PATH = "/healthz"
DEFAULT_PORT = 18800

# 保护名单：临时端口上自测时用它把别的机器实例圈出来，免得误杀。
KEEP_ENV = "CHAIN_ROUTER_RESTART_KEEP"
POLL_INTERVAL = 0.25
WAIT_EXIT_SEC = 10.0
PROBE_TIMEOUT = 1.5


# ---------------------------------------------------------------- 进程枚举


def _decode(raw):
    """按 UTF-8 解；解不动退回本地控制台编码（wmic 在中文 Windows 上吐 GBK）。

    这里只需要认出命令行里的 chain_router.py（纯 ASCII），退一步用替换字符也不影响
    判断，但不能因为一个编码错就让整条命令失败。
    """
    encodings = ["utf-8"]
    if os.name == "nt":
        encodings.append("mbcs")
    for enc in encodings:
        try:
            return raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", errors="replace")


def _run_lines(args, timeout=20):
    """跑一条只输出文本的命令，返回行列表。失败抛异常，不吞。"""
    out = subprocess.run(args, capture_output=True, timeout=timeout)
    if out.returncode != 0:
        raise RuntimeError("%s 失败（exit %d）：%s"
                           % (" ".join(args), out.returncode,
                              _decode(out.stderr or b"").strip()))
    return _decode(out.stdout or b"").splitlines()


def _looks_like_router(cmdline):
    return "chain_router.py" in (cmdline or "").replace("\\", "/")


def _list_processes():
    """本机全部进程 [(pid, cmdline)]。

    Windows 走 wmic：只有它给得出命令行（tasklist 不给），而没有命令行就分不清
    「网关实例」和「别的 python 进程」，只能按名字瞎杀。POSIX 走 ps。
    wmic 不可用时直接抛错——不许假装「一个实例都没有」。
    """
    if os.name == "nt":
        # 只问 python 系的进程：全量列 wmic 要吐两兆、好几秒才回，而网关一定是
        # python 起的。cmd.exe 也捎上——老 .bat 那种包装进程同样是实例，留着该一起清掉。
        rows = []
        for line in _run_lines(["wmic", "process", "where",
                                "name like '%python%' or name='py.exe' or name='cmd.exe'",
                                "get", "ProcessId,CommandLine"]):
            line = line.rstrip()
            if not line.strip():
                continue
            parts = line.rsplit(None, 1)
            if len(parts) == 2 and parts[1].isdigit():
                rows.append((int(parts[1]), parts[0]))
            elif len(parts) == 1 and parts[0].isdigit():
                rows.append((int(parts[0]), ""))       # 系统进程没有命令行
        return rows
    rows = []
    for line in _run_lines(["ps", "-eo", "pid=,args="]):
        parts = line.strip().split(None, 1)
        if parts and parts[0].isdigit():
            rows.append((int(parts[0]), parts[1] if len(parts) > 1 else ""))
    return rows


def find_instances(lister=None):
    """所有 chain_router.py 实例（含不监听端口的僵尸），返回 [(pid, cmdline)]。

    这是杀僵尸的关键：不监听端口的老实例按端口永远找不到。
    lister 可注入（测试用），默认现查机器。
    """
    rows = (lister or _list_processes)()
    me = os.getpid()
    found = []
    for pid, cmdline in rows:
        if pid == me or pid <= 4:
            continue                       # 不杀自己，也不碰系统小 pid
        if _looks_like_router(cmdline):
            found.append((pid, cmdline))
    return found


# ---------------------------------------------------------------- 健康探测


def probe(port, timeout=PROBE_TIMEOUT):
    """GET /healthz：返回 {ok, pid, boot, started_at, version}；探不到返回 None。"""
    try:
        with urllib.request.urlopen("http://127.0.0.1:%d%s" % (port, HEALTHZ_PATH),
                                    timeout=timeout) as resp:
            body = json.loads(resp.read().decode("utf-8"))
    except (OSError, ValueError, urllib.error.URLError):
        return None
    if not isinstance(body, dict) or not body.get("ok"):
        return None
    return {"ok": True, "pid": body.get("pid"), "boot": body.get("boot"),
            "started_at": body.get("started_at"), "version": body.get("version")}


def status(port, timeout=PROBE_TIMEOUT):
    """只读的当前状态：{port, healthy, pid, boot, started_at, version}，不杀不起。"""
    info = probe(port, timeout)
    if info is None:
        return {"port": port, "healthy": False, "pid": None, "boot": None,
                "started_at": None, "version": None}
    return {"port": port, "healthy": True, "pid": info["pid"], "boot": info["boot"],
            "started_at": info["started_at"], "version": info["version"]}


def _port_owners(port):
    """LISTENING 该端口的进程 pid 列表（v4/v6 各一行会重复，去重保序）。"""
    pids = []
    lines = _run_lines(["netstat", "-ano"] if os.name == "nt" else ["ss", "-ltnp"])
    for line in lines:
        if os.name == "nt":
            if (":%d" % port) not in line or "LISTENING" not in line:
                continue
            parts = line.split()
            if len(parts) >= 5 and parts[-1].isdigit():
                pid = int(parts[-1])
                if pid not in pids:
                    pids.append(pid)
        else:
            # tcp LISTEN 0 128 127.0.0.1:18899 0.0.0.0:* users:(("python",pid=1234,fd=3))
            if (":%d" % port) not in line or "LISTEN" not in line:
                continue
            for field in line.replace("users:", " ").replace("((", "").split(","):
                field = field.strip().strip(")")
                if field.startswith("pid="):
                    pid = int(field[4:])
                    if pid not in pids:
                        pids.append(pid)
    return pids


# ---------------------------------------------------------------- 杀与起


def kill(pid, timeout=WAIT_EXIT_SEC):
    """杀掉一个进程并等它真的退出。杀不掉抛异常（不吞错）。"""
    if pid == os.getpid() or pid <= 4:
        raise RuntimeError("拒绝杀进程 pid=%d（自己的或系统进程）" % pid)
    if os.name == "nt":
        done = subprocess.run(["taskkill", "/F", "/PID", str(pid)],
                              capture_output=True, text=True, timeout=30)
        if done.returncode != 0:
            raise RuntimeError("taskkill pid=%d 失败：%s"
                               % (pid, (done.stderr or done.stdout or "").strip()))
    else:
        os.kill(pid, 9)
    return _wait_pid_gone(pid, timeout)


def pid_alive(pid, lister=None):
    """这个 pid 还在不在（用命令行枚举，不依赖端口）。"""
    for other, _cmd in (lister or _list_processes)():
        if other == pid:
            return True
    return False


def _wait_pid_gone(pid, timeout):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not pid_alive(pid):
            return True
        time.sleep(0.2)
    return False


def launch(port=None, root=None, log_path=None):
    """起一个新的网关实例：--no-browser，输出进 runtime/gateway_console.log。

    port 只是记录用途（实例真监听哪个端口由它的 config.json 决定）。
    """
    root = os.path.abspath(root or APP_ROOT)
    script = os.path.join(root, ROOT_SCRIPT)
    if not os.path.exists(script):
        raise RuntimeError("启动脚本不存在：%s" % script)
    os.makedirs(os.path.join(root, "runtime"), exist_ok=True)
    log_path = log_path or os.path.join(root, "runtime", "gateway_console.log")
    log = open(log_path, "a", encoding="utf-8")
    cmd = [sys.executable, "-X", "utf8", script, "--no-browser"]
    kwargs = dict(cwd=root, stdin=subprocess.DEVNULL, stdout=log, stderr=log)
    if os.name == "nt":
        kwargs["creationflags"] = (subprocess.DETACHED_PROCESS
                                   | subprocess.CREATE_NEW_PROCESS_GROUP)
    else:
        kwargs["start_new_session"] = True
    return subprocess.Popen(cmd, **kwargs).pid


# ---------------------------------------------------------------- 重启主流程


def _keep_pids(extra):
    keep = {os.getpid(), os.getppid()}
    env = os.environ.get(KEEP_ENV)
    if env:
        for chunk in env.replace(";", ",").split(","):
            chunk = chunk.strip()
            if chunk.isdigit():
                keep.add(int(chunk))
    for pid in (extra or ()):
        if isinstance(pid, int):
            keep.add(pid)
    return keep


def _result(ok, killed, error=None, info=None, restarted=False):
    info = info or {}
    return {"ok": ok, "pid": info.get("pid"), "boot": info.get("boot"),
            "version": info.get("version"), "started_at": info.get("started_at"),
            "killed": list(killed), "restarted": restarted, "error": error,
            "occupier_pid": info.get("occupier_pid")}


def restart(port=DEFAULT_PORT, wait_sec=30.0, *, launcher=None, lister=None,
            killer=None, probe_fn=None, port_owners=None, keep_pids=None):
    """杀掉全部网关实例 → 起新的 → 轮询 /healthz 确认是新起来的那个。

    参数全部可注入（测试用假的启动器/枚举器，不碰线上实例），默认全是真实现。
    返回 {ok, pid, boot, version, started_at, killed, restarted, error, occupier_pid}。
    失败一律返回 ok=False + 原因，不抛异常：调用方是脚本和 AI，要的是可读结论。
    """
    probe_fn = probe_fn or probe
    launcher = launcher or launch
    killer = killer or kill
    port_owners = port_owners or _port_owners
    keep = _keep_pids(keep_pids)
    before = probe_fn(port)
    instances = find_instances(lister=lister)
    router_pids = {pid for pid, _cmd in instances}

    # 端口被「不是网关」的进程占着：先失败返回，一个都不杀。
    # 这种局面下杀光所有实例只会把服务彻底搞没，还顺手杀了别人的进程。
    if before is None:
        for pid in port_owners(port):
            if pid not in keep and pid not in router_pids:
                return _result(False, [],
                               error="端口 %d 被非网关进程 %d 占用" % (port, pid),
                               info={"occupier_pid": pid})

    # 当前正在服务的那个实例不算僵尸：它健康、又没别人在旁边挂着，就什么都不做。
    current = before["pid"] if before else None
    if current is not None and current in keep:
        return _result(False, [],
                       error="当前实例 pid=%d 在保护名单里，按名单不重启" % current)
    zombies = [pid for pid, _cmd in instances
               if pid != current and pid not in keep]

    if before and not zombies:
        # 本来就健康、也没有僵尸：幂等地什么都不做，不杀也不起。
        return _result(True, [], info=before, restarted=False)

    # 真要重启：连正在服务的那个一起杀。只杀僵尸、留着本体，新实例抢不到端口，
    # 反而会变成「服务没停、新的起不来」的假成功。
    killed = []
    for pid in [pid for pid, _cmd in instances if pid not in keep]:
        killer(pid)
        killed.append(pid)

    launcher(port)
    old_boot = before["boot"] if before else None
    old_ids = set(killed) | keep
    deadline = time.monotonic() + float(wait_sec)
    while time.monotonic() < deadline:
        info = probe_fn(port)
        if (info and info.get("pid") is not None and info["pid"] not in old_ids
                and (old_boot is None or info.get("boot") != old_boot)):
            return _result(True, killed, info=info, restarted=True)
        time.sleep(POLL_INTERVAL)
    return _result(False, killed,
                   error="启动超时：%g 秒内端口 %d 没有健康的新实例"
                         % (float(wait_sec), port))


# ---------------------------------------------------------------- 命令行


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="router.restart", description="重启网关：一次调用、结果确定、机器可读")
    parser.add_argument("--port", type=int, default=None,
                        help="要重启的端口，默认取 config.json 里的 listen_port")
    parser.add_argument("--wait", type=float, default=30.0,
                        help="等 /healthz 回来的秒数（默认 30）")
    parser.add_argument("--keep-pid", type=int, action="append", default=[],
                        help="不许杀的进程 pid（可重复）。临时端口自测时用它保护别的实例")
    args = parser.parse_args(argv)

    port = args.port
    if port is None:
        from .config import load_config
        cfg = load_config() or {}
        port = int(cfg.get("listen_port") or DEFAULT_PORT)

    out = restart(port, args.wait, keep_pids=args.keep_pid)

    if out["ok"] and out["restarted"]:
        print("重启成功 pid=%s boot=%s 版本=%s 清掉旧实例=%s"
              % (out["pid"], out["boot"], out["version"],
                 ",".join(str(p) for p in out["killed"]) or "（无）"))
    elif out["ok"]:
        print("无需重启：当前实例 pid=%s 健康" % out["pid"])
    else:
        print("重启失败：%s" % out["error"])
        if out.get("occupier_pid"):
            print("端口被进程 %d 占用（不是网关，已保留未杀）" % out["occupier_pid"])
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
