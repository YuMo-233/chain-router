# -*- coding: utf-8 -*-
"""router/guard.py —— 常驻壳：把网关进程跟调用它的 AI/工具进程树彻底分开。

为什么要有这一层（2026-12-18 事故）：
    监工在工具调用里跑 python -m router.restart，脚本报告成功，但新网关是调用者的
    子孙进程；工具调用一结束，整棵进程树被收走，18800 立刻 ECONNREFUSED。
    DETACHED_PROCESS / CREATE_NEW_PROCESS_GROUP 挡不住「整棵进程树」被终止。

壳的规矩：
    1. 壳自己由任务计划程序（schtasks，ONLOGON）或 WMI Win32_Process 这类
       进程树外机制启动，父进程不是调用者（svchost / WmiPrvSE）。
    2. 壳只拥有一个网关子进程（python -X utf8 chain_router.py --no-browser，
       cwd=仓库根，输出仍写 runtime/gateway_console.log）；网关崩了自动拉起。
    3. 壳不退出；控制通道是 127.0.0.1 上的 TCP 端口（默认 18801），
       一行 JSON 请求 / 一行 JSON 响应：ping / status / restart / shutdown。
    4. 库里同时只许有一个壳（runtime/guard.lock + 控制端口绑定）和一个网关
       （按仓库根路径匹配命令行，清理同根残留下来的僵尸）。

入口：
    python -X utf8 -m router.guard                # 前台运行壳（调试）
    python -X utf8 -m router.guard --install      # 注册 ONLOGON 任务并立即启动
    python -X utf8 -m router.guard --status       # 只看壳和网关状态
    python -X utf8 -m router.guard --stop         # 让壳体面退出并收走它的网关
    python router/guard.py --serve --root DIR --control-port 18901   # 任务计划用
"""
import argparse
import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import time

APP_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT_SCRIPT = "chain_router.py"
HEALTHZ_PATH = "/healthz"
DEFAULT_GATEWAY_PORT = 18800
DEFAULT_CONTROL_PORT = 18801
CONTROL_HOST = "127.0.0.1"
TASK_NAME = "ChainRouterGuard"

ENV_CONTROL_PORT = "CHAIN_ROUTER_GUARD_PORT"
ENV_ROOT = "CHAIN_ROUTER_GUARD_ROOT"
ENV_TASK_NAME = "CHAIN_ROUTER_GUARD_TASK"
ENV_NO_AUTOSTART = "CHAIN_ROUTER_GUARD_NO_AUTOSTART"

GUARD_LOG = "guard.log"
STATE_FILE = "guard.json"
LOCK_FILE = "guard.lock"
GATEWAY_LOG = "gateway_console.log"

POLL_INTERVAL = 0.2
PROBE_TIMEOUT = 1.5


# ---------------------------------------------------------------- 通用小工具


def _emit_json(obj):
    """向 stdout 打一行 JSON（pythonw 下 stdout 可能是 None，静默跳过）。"""
    text = json.dumps(obj, ensure_ascii=False, sort_keys=True)
    out = sys.stdout
    if out is None:
        return
    try:
        out.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    try:
        out.write(text + "\n")
        out.flush()
    except Exception:
        pass


def _log(root, message):
    """壳自己的日志：runtime/guard.log，同时尽量打到 stdout。"""
    line = "[%s] %s" % (time.strftime("%Y-%m-%d %H:%M:%S"), message)
    try:
        runtime = os.path.join(root, "runtime")
        os.makedirs(runtime, exist_ok=True)
        with open(os.path.join(runtime, GUARD_LOG), "a", encoding="utf-8",
                  errors="replace") as f:
            f.write(line + "\n")
    except Exception:
        pass
    out = sys.stdout
    if out is not None:
        try:
            out.write(line + "\n")
            out.flush()
        except Exception:
            pass


def decode_bytes(raw):
    """控制台输出解码：UTF-8 优先，解不动退回本地控制台编码（中文 Windows 是 GBK）。"""
    if raw is None:
        return ""
    if isinstance(raw, str):
        return raw
    for enc in ("utf-8", "mbcs", "gbk"):
        try:
            return raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", errors="replace")


def decode_log_bytes(raw):
    """读日志文件用：GBK 老日志用 utf-8 硬解会抛 UnicodeDecodeError 刷屏。

    这里先按 UTF-8 严格试，再按本地编码（mbcs/gbk）试，最后 errors='replace' 兜底，
    保证读日志永远不会把重启流程打断。0xb3 这种 GBK 字节开头直接走本地编码。
    """
    if raw is None:
        return ""
    if isinstance(raw, str):
        return raw
    for enc in ("utf-8", "mbcs", "gbk"):
        try:
            return raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", errors="replace")


def read_log_text(path, limit_bytes=8192):
    """安全读日志尾部（字节数上限）；读不到返回空串，绝不抛异常。"""
    try:
        with open(path, "rb") as f:
            try:
                f.seek(-int(limit_bytes), os.SEEK_END)
            except OSError:
                f.seek(0)
            return decode_log_bytes(f.read())
    except OSError:
        return ""


def _tail(text, limit=600):
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    return "..." + text[-limit:]


def _norm_path(path):
    return os.path.normcase(os.path.normpath(os.path.abspath(path))).replace("/", "\\")


def _norm_cmd(cmdline):
    return (cmdline or "").replace("/", "\\").lower()


def _run_cmd(args, timeout=30, cwd=None):
    """跑一条命令，返回 (returncode, stdout文本, stderr文本)；不因编码/启动失败抛异常。"""
    try:
        done = subprocess.run(args, capture_output=True, timeout=timeout, cwd=cwd)
    except (OSError, subprocess.SubprocessError) as exc:
        return 127, "", "%s 执行失败：%s" % (" ".join(str(a) for a in args), exc)
    return done.returncode, decode_bytes(done.stdout or b""), decode_bytes(done.stderr or b"")


def _run_lines(args, timeout=30, cwd=None):
    rc, out, err = _run_cmd(args, timeout=timeout, cwd=cwd)
    if rc != 0:
        raise RuntimeError("%s 失败（exit %d）：%s"
                           % (" ".join(str(a) for a in args), rc, (err or out).strip()))
    return out.splitlines()


def python_executable(prefer_window=False):
    """找要用的 python 解释器；pythonw 给计划任务用（无控制台窗口），网关用 python。"""
    exe = sys.executable
    if os.name == "nt":
        base = os.path.basename(exe).lower()
        folder = os.path.dirname(exe)
        if prefer_window and base == "python.exe":
            cand = os.path.join(folder, "pythonw.exe")
            if os.path.exists(cand):
                return cand
        if (not prefer_window) and base == "pythonw.exe":
            cand = os.path.join(folder, "python.exe")
            if os.path.exists(cand):
                return cand
    return exe


def _parent_process_name(pid=None):
    """父进程 exe 名（Windows）；用来证明壳不是调用者的子孙。

    WMI 启动的壳父进程是 WmiPrvSE.exe（可能是别的完整性级别，OpenProcess 会被拒），
    所以拿不到 exe 名时再用 wmic 查 ParentProcessId → Name 兜底。
    """
    if os.name != "nt":
        return "?"
    me = int(os.getpid() if pid is None else pid)
    parent_hint = int(os.getppid()) if pid is None else 0
    try:
        import ctypes
        from ctypes import wintypes
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k.OpenProcess.restype = wintypes.HANDLE
        k.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD,
                                                 wintypes.LPWSTR,
                                                 ctypes.POINTER(wintypes.DWORD)]
        k.QueryFullProcessImageNameW.restype = wintypes.BOOL
        k.CloseHandle.argtypes = [wintypes.HANDLE]
        if parent_hint:
            h = k.OpenProcess(0x1000, False, parent_hint)
            if h:
                try:
                    buf = ctypes.create_unicode_buffer(1024)
                    size = wintypes.DWORD(1024)
                    if k.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
                        return os.path.basename(buf.value)
                finally:
                    k.CloseHandle(h)
    except Exception:
        pass
    try:
        _rc, out, _err = _run_cmd(
            ["wmic", "process", "where", "processid=%d" % me,
             "get", "ParentProcessId"], timeout=10)
        parent_pid = None
        for line in out.splitlines():
            line = line.strip()
            if line.isdigit():
                parent_pid = int(line)
        if parent_pid:
            _rc, out, _err = _run_cmd(
                ["wmic", "process", "where", "processid=%d" % parent_pid,
                 "get", "Name"], timeout=10)
            for line in out.splitlines():
                line = line.strip()
                if line.lower().endswith(".exe"):
                    return os.path.basename(line)
    except Exception:
        pass
    return "?"


# ---------------------------------------------------------------- 进程与端口


def _list_processes():
    """本机全部进程 [(pid, cmdline)]。Windows 走 wmic（只有它给命令行），POSIX 走 ps。"""
    if os.name == "nt":
        rows = []
        for line in _run_lines(["wmic", "process", "where",
                                ("name like '%python%' or name='py.exe' or name='cmd.exe'"),
                                "get", "ProcessId,CommandLine"]):
            line = line.rstrip()
            if not line.strip():
                continue
            parts = line.rsplit(None, 1)
            if len(parts) == 2 and parts[1].isdigit():
                rows.append((int(parts[1]), parts[0]))
            elif len(parts) == 1 and parts[0].isdigit():
                rows.append((int(parts[0]), ""))
        return rows
    rows = []
    for line in _run_lines(["ps", "-eo", "pid=,args="]):
        parts = line.strip().split(None, 1)
        if parts and parts[0].isdigit():
            rows.append((int(parts[0]), parts[1] if len(parts) > 1 else ""))
    return rows


def _looks_like_router(cmdline):
    return "chain_router.py" in (cmdline or "").replace("\\", "/")


def _cmdline_matches_root(cmdline, root):
    """命令行里的脚本是不是这个仓库根下的 chain_router.py（按根隔离，绝不误杀别处实例）。"""
    target = _norm_path(os.path.join(root, ROOT_SCRIPT)).lower()
    cmd = _norm_cmd(cmdline)
    return target in cmd


def find_instances(root=None, lister=None):
    """网关实例 [(pid, cmdline)]。root 给了就只认该仓库根下的；不给则全部（诊断用）。"""
    rows = (lister or _list_processes)()
    me = os.getpid()
    found = []
    for pid, cmdline in rows:
        if pid == me or pid <= 4:
            continue
        if not _looks_like_router(cmdline):
            continue
        if root is not None and not _cmdline_matches_root(cmdline, root):
            continue
        found.append((pid, cmdline))
    return found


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
        time.sleep(0.15)
    return False


def kill(pid, timeout=10.0):
    """杀掉一个进程并等它真的退出。杀不掉抛异常（不吞错）。"""
    if pid == os.getpid() or pid <= 4:
        raise RuntimeError("拒绝杀进程 pid=%d（自己的或系统进程）" % pid)
    if os.name == "nt":
        rc, out, err = _run_cmd(["taskkill", "/F", "/PID", str(pid)], timeout=30)
        if rc != 0:
            # 进程可能刚好自己退了：再看一眼，真没了就算成功
            if not pid_alive(pid):
                return True
            raise RuntimeError("taskkill pid=%d 失败：%s" % (pid, (err or out).strip()))
    else:
        try:
            os.kill(pid, 9)
        except ProcessLookupError:
            return True
    return _wait_pid_gone(pid, timeout)


def _port_owners(port):
    """LISTENING 该端口的进程 pid 列表（去重保序）。"""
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
            if (":%d" % port) not in line or "LISTEN" not in line:
                continue
            for field in line.replace("users:", " ").replace("((", "").split(","):
                field = field.strip().strip(")")
                if field.startswith("pid="):
                    pid = int(field[4:])
                    if pid not in pids:
                        pids.append(pid)
    return pids


# ---------------------------------------------------------------- 健康探测与版本


def probe(port, timeout=PROBE_TIMEOUT):
    """GET /healthz：返回 {ok, pid, boot, started_at, version}；探不到返回 None。"""
    import urllib.error
    import urllib.request
    try:
        with urllib.request.urlopen("http://127.0.0.1:%d%s" % (int(port), HEALTHZ_PATH),
                                    timeout=timeout) as resp:
            body = json.loads(resp.read().decode("utf-8"))
    except (OSError, ValueError, urllib.error.URLError):
        return None
    if not isinstance(body, dict) or not body.get("ok"):
        return None
    return {"ok": True, "pid": body.get("pid"), "boot": body.get("boot"),
            "started_at": body.get("started_at"), "version": body.get("version")}


def status(port, timeout=PROBE_TIMEOUT):
    """只读当前状态：{port, healthy, pid, boot, started_at, version}。"""
    info = probe(port, timeout)
    if info is None:
        return {"port": int(port), "healthy": False, "pid": None, "boot": None,
                "started_at": None, "version": None}
    return {"port": int(port), "healthy": True, "pid": info["pid"], "boot": info["boot"],
            "started_at": info["started_at"], "version": info["version"]}


def version_tag(root):
    """与 router/server.py 的 version_tag 同一口径：git 短 HEAD，取不到用 router/__init__.py mtime。"""
    root = os.path.abspath(root)
    try:
        done = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=root,
                              capture_output=True, timeout=5)
        if done.returncode == 0:
            text = decode_bytes(done.stdout).strip()
            if text:
                return text
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        mtime = os.path.getmtime(os.path.join(root, "router", "__init__.py"))
        return "mtime:%d" % int(mtime)
    except OSError:
        return "unknown"


def gateway_port_of(root):
    """该仓库根 config.json 里的 listen_port（读不到按 18800）。"""
    path = os.path.join(os.path.abspath(root), "config.json")
    try:
        with open(path, "r", encoding="utf-8") as f:
            cfg = json.load(f)
        return int(cfg.get("listen_port") or DEFAULT_GATEWAY_PORT)
    except (OSError, ValueError, TypeError):
        return DEFAULT_GATEWAY_PORT


def _state_path(root):
    return os.path.join(os.path.abspath(root), "runtime", STATE_FILE)


def read_state(root):
    """读 runtime/guard.json（可能过期），读不到返回 {}。"""
    try:
        with open(_state_path(root), "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_state(root, data):
    path = _state_path(root)
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp.%d" % os.getpid()
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    except OSError:
        pass


def _remove_state(root, pid):
    path = _state_path(root)
    try:
        cur = read_state(root)
        if cur.get("pid") == pid:
            os.remove(path)
    except OSError:
        pass


# ---------------------------------------------------------------- 控制通道


class GuardUnavailable(Exception):
    """连不上壳 / 壳没给合法回应。"""


def request(control_port, payload, timeout=10.0, connect_timeout=1.5):
    """向壳发一条 JSON 请求，读回一行 JSON。连不上抛 GuardUnavailable。"""
    raw = (json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8")
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(float(connect_timeout))
    try:
        sock.connect((CONTROL_HOST, int(control_port)))
    except OSError as exc:
        sock.close()
        raise GuardUnavailable("连不上常驻壳 127.0.0.1:%s：%s" % (control_port, exc))
    buf = b""
    try:
        sock.settimeout(float(timeout))
        sock.sendall(raw)
        while b"\n" not in buf and len(buf) < 2_000_000:
            chunk = sock.recv(65536)
            if not chunk:
                break
            buf += chunk
    except OSError as exc:
        raise GuardUnavailable("与常驻壳 127.0.0.1:%s 通信失败：%s" % (control_port, exc))
    finally:
        try:
            sock.close()
        except OSError:
            pass
    line = buf.split(b"\n", 1)[0].strip()
    if not line:
        raise GuardUnavailable("常驻壳没有返回内容")
    try:
        obj = json.loads(line.decode("utf-8", errors="replace"))
    except ValueError as exc:
        raise GuardUnavailable("常驻壳返回的不是 JSON：%s" % exc)
    if not isinstance(obj, dict):
        raise GuardUnavailable("常驻壳返回的不是 JSON 对象")
    return obj


def ping(control_port, timeout=0.8):
    try:
        res = request(control_port, {"action": "ping"}, timeout=timeout,
                      connect_timeout=timeout)
    except GuardUnavailable:
        return None
    return res if res.get("ok") else None


def wait_ready(control_port, timeout=30.0, interval=0.25):
    deadline = time.monotonic() + max(0.0, float(timeout))
    while time.monotonic() < deadline:
        res = ping(control_port, 0.8)
        if res is not None:
            return res
        time.sleep(interval)
    return None


# ---------------------------------------------------------------- 壳的拉起（进程树外）


def task_name_of(explicit=None):
    return explicit or os.environ.get(ENV_TASK_NAME) or TASK_NAME


def _guard_command(root, control_port, prefer_window=True):
    root = os.path.abspath(root)
    exe = python_executable(prefer_window)
    script = os.path.join(root, "router", "guard.py")
    return [exe, "-X", "utf8", script, "--serve", "--root", root,
            "--control-port", str(int(control_port))]


def _ps_quote(text):
    return "'" + str(text).replace("'", "''") + "'"


def _launch_via_wmi(root, control_port):
    """同等机制：WMI Win32_Process.Create。父进程是 WmiPrvSE，不在调用者进程树里。"""
    root = os.path.abspath(root)
    cmdline = subprocess.list2cmdline(_guard_command(root, control_port, True))
    ps = (
        "$ErrorActionPreference='Stop';"
        "$r=Invoke-CimMethod -ClassName Win32_Process -MethodName Create "
        "-Arguments @{CommandLine=%s;CurrentDirectory=%s};"
        "if($r.ReturnValue -ne 0){Write-Error ('Win32_Process.Create 返回 '+$r.ReturnValue);exit 1};"
        "Write-Output $r.ProcessId"
    ) % (_ps_quote(cmdline), _ps_quote(root))
    exe = shutil.which("powershell") or shutil.which("pwsh") or "powershell"
    rc, out, err = _run_cmd([exe, "-NoProfile", "-NonInteractive", "-Command", ps],
                            timeout=30)
    if rc != 0:
        return {"ok": False, "error": "WMI Win32_Process.Create 失败：%s"
                % _tail((err or out).strip(), 300)}
    lines = [ln.strip() for ln in out.splitlines() if ln.strip().isdigit()]
    return {"ok": True, "pid": int(lines[-1]) if lines else None}


def launch_guard(root, control_port, wait_sec=30.0, task_name=None, allow_wmi=True):
    """把壳拉起来：先 schtasks /Run（任务计划程序），不行再 WMI（同等进程树外机制）。

    绝不用 subprocess 直接起（那就又成了调用者的子孙进程）。
    """
    root = os.path.abspath(root)
    control_port = int(control_port)
    started = time.monotonic()
    steps = []
    ready = ping(control_port, 0.6)
    if ready is not None:
        return {"ok": True, "via": "existing", "guard_pid": ready.get("pid"),
                "steps": steps}
    name = task_name_of(task_name)
    rc, out, err = _run_cmd(["schtasks", "/Run", "/TN", name], timeout=20)
    detail = (err or out).strip()
    steps.append({"step": "schtasks_run", "ok": rc == 0, "detail": _tail(detail, 200)})
    if rc == 0:
        budget = min(8.0, max(0.5, float(wait_sec) - (time.monotonic() - started)))
        ready = wait_ready(control_port, budget)
        if ready is not None:
            return {"ok": True, "via": "schtasks", "guard_pid": ready.get("pid"),
                    "steps": steps}
    if allow_wmi:
        wmi = _launch_via_wmi(root, control_port)
        steps.append({"step": "wmi_create", "ok": bool(wmi.get("ok")),
                      "detail": wmi.get("error") or ("pid=%s" % wmi.get("pid"))})
        if wmi.get("ok"):
            budget = max(0.5, float(wait_sec) - (time.monotonic() - started))
            ready = wait_ready(control_port, budget)
            if ready is not None:
                return {"ok": True, "via": "wmi", "guard_pid": ready.get("pid"),
                        "steps": steps}
    reasons = ["%s: %s" % (s["step"], s["detail"]) for s in steps if not s["ok"]]
    if not reasons and steps:
        reasons = ["壳已触发但 %g 秒内控制端口未就绪" % float(wait_sec)]
    return {"ok": False, "error": "；".join(reasons) or "无法拉起常驻壳", "steps": steps}


def install(root, control_port=None, task_name=None, wait_sec=30.0):
    """注册 ONLOGON 任务计划并立即启动壳；已在跑就直接返回。"""
    root = os.path.abspath(root)
    control_port = int(control_port or DEFAULT_CONTROL_PORT)
    name = task_name_of(task_name)
    existing = ping(control_port, 0.8)
    if existing is not None:
        return {"ok": True, "action": "install", "already_running": True,
                "mechanism": "existing", "task": name, "task_registered": None,
                "control_port": control_port, "guard_pid": existing.get("pid"),
                "root": root}
    script = os.path.join(root, "router", "guard.py")
    if not os.path.exists(script):
        return {"ok": False, "action": "install", "already_running": False,
                "task": name, "control_port": control_port, "root": root,
                "error": "找不到壳脚本：%s" % script}
    cmdline = subprocess.list2cmdline(_guard_command(root, control_port, True))
    rc, out, err = _run_cmd(["schtasks", "/Create", "/TN", name, "/TR", cmdline,
                             "/SC", "ONLOGON", "/RL", "LIMITED", "/F"], timeout=30)
    created = rc == 0
    task_error = "" if created else _tail((err or out).strip(), 300)
    if created:
        rc2, out2, err2 = _run_cmd(["schtasks", "/Run", "/TN", name], timeout=20)
        if rc2 == 0:
            ready = wait_ready(control_port, wait_sec)
            if ready is not None:
                return {"ok": True, "action": "install", "already_running": False,
                        "mechanism": "schtasks", "task": name, "task_registered": True,
                        "control_port": control_port, "guard_pid": ready.get("pid"),
                        "root": root}
            task_error = "计划任务已注册并触发，但 %g 秒内壳没就绪" % float(wait_sec)
        else:
            task_error = "计划任务已注册但立即启动失败：%s" % _tail((err2 or out2).strip(), 300)
    # schtasks 被拒（常见于非管理员/受限令牌）时，退到 WMI 同等进程树外机制立即启动
    wmi = _launch_via_wmi(root, control_port)
    if wmi.get("ok"):
        ready = wait_ready(control_port, wait_sec)
        if ready is not None:
            res = {"ok": True, "action": "install", "already_running": False,
                   "mechanism": "wmi", "task": name, "task_registered": bool(created),
                   "control_port": control_port, "guard_pid": ready.get("pid"),
                   "root": root}
            if task_error:
                res["warning"] = ("schtasks 注册失败（%s），已用 WMI 同等机制立即启动；"
                                  "登录自启需管理员身份重跑 --install" % task_error)
            return res
        task_error = ((task_error + "；") if task_error else "") + \
                     "WMI 已启动但 %g 秒内壳没就绪" % float(wait_sec)
    else:
        task_error = ((task_error + "；") if task_error else "") + \
                     "WMI 启动失败：%s" % wmi.get("error")
    return {"ok": False, "action": "install", "already_running": False, "task": name,
            "task_registered": bool(created), "control_port": control_port, "root": root,
            "error": "安装常驻壳失败：%s" % task_error}


def stop_guard(control_port, wait_sec=10.0):
    """让壳收走网关并退出。"""
    try:
        res = request(control_port, {"action": "shutdown"}, timeout=8.0,
                      connect_timeout=1.5)
    except GuardUnavailable as exc:
        return {"ok": True, "action": "stop", "already_stopped": True,
                "detail": str(exc), "control_port": int(control_port)}
    return {"ok": bool(res.get("ok")), "action": "stop", "control_port": int(control_port),
            "guard_pid": res.get("guard_pid"), "killed": res.get("killed") or [],
            "error": res.get("error")}


# ---------------------------------------------------------------- 单实例锁


class _GuardLock:
    """按仓库根的单实例锁：进程死了由操作系统自动释放，不会留假锁。"""

    def __init__(self, path):
        self.path = path
        self.file = None

    def acquire(self):
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            try:
                f = open(self.path, "r+b")
            except FileNotFoundError:
                f = open(self.path, "w+b")
            f.seek(0)
            f.write(b"0")
            f.flush()
            f.seek(0)
            if os.name == "nt":
                import msvcrt
                try:
                    msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                except OSError:
                    f.close()
                    return False
            else:
                import fcntl
                try:
                    fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                except OSError:
                    f.close()
                    return False
            self.file = f
            return True
        except OSError:
            return False

    def release(self):
        f = self.file
        self.file = None
        if f is None:
            return
        try:
            if os.name == "nt":
                import msvcrt
                f.seek(0)
                try:
                    msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
                except OSError:
                    pass
            else:
                import fcntl
                try:
                    fcntl.flock(f.fileno(), fcntl.LOCK_UN)
                except OSError:
                    pass
        finally:
            try:
                f.close()
            except OSError:
                pass


# ---------------------------------------------------------------- 壳的核心状态机


class GuardState:
    def __init__(self, root, control_port, gateway_port=None):
        self.root = os.path.abspath(root)
        self.control_port = int(control_port)
        self.gateway_port = int(gateway_port if gateway_port is not None
                                else gateway_port_of(self.root))
        self.child = None
        self.started_at = int(time.time())
        self.restart_count = 0
        self.fail_streak = 0
        self.next_spawn_at = 0.0
        self.running = True
        self.last_error = None
        self.parent_name = _parent_process_name()
        self.lock = threading.RLock()
        self.log_path = os.path.join(self.root, "runtime", GATEWAY_LOG)
        self.version = version_tag(self.root)
        self._spawn_mark = 0

    # ---- 进程托管 ----

    def _instances_locked(self):
        try:
            return find_instances(root=self.root)
        except Exception as exc:
            _log(self.root, "枚举网关进程失败：%s" % exc)
            return []

    def _kill_gateways_locked(self, keep=None):
        """杀掉该仓库根下所有 chain_router.py 实例（含壳自己托管的那一个）。"""
        keep = set(keep or ())
        targets = []
        for pid, _cmd in self._instances_locked():
            if pid not in keep and pid not in targets:
                targets.append(pid)
        if self.child is not None and self.child.poll() is None:
            pid = self.child.pid
            if pid not in keep and pid not in targets:
                targets.append(pid)
        killed, errors = [], []
        for pid in targets:
            try:
                kill(pid)
                killed.append(pid)
            except Exception as exc:
                errors.append("pid=%d：%s" % (pid, exc))
        if self.child is not None and self.child.pid in killed:
            try:
                self.child.wait(timeout=1.0)
            except Exception:
                pass
            self.child = None
        return killed, errors

    def _spawn_locked(self):
        script = os.path.join(self.root, ROOT_SCRIPT)
        if not os.path.exists(script):
            raise RuntimeError("启动脚本不存在：%s" % script)
        os.makedirs(os.path.dirname(self.log_path), exist_ok=True)
        cmd = [python_executable(False), "-X", "utf8", script, "--no-browser"]
        kwargs = dict(cwd=self.root, stdin=subprocess.DEVNULL,
                      stdout=None, stderr=subprocess.STDOUT)
        if os.name == "nt":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        with open(self.log_path, "ab") as log:
            kwargs["stdout"] = log
            proc = subprocess.Popen(cmd, **kwargs)
        self.child = proc
        self._spawn_mark = int(time.time())
        _log(self.root, "启动网关 pid=%d（cwd=%s）" % (proc.pid, self.root))
        return proc

    def start(self):
        with self.lock:
            killed, errors = self._kill_gateways_locked()
            if killed:
                _log(self.root, "启动前清掉旧网关：%s" % ",".join(str(p) for p in killed))
            if errors:
                self.last_error = "清理旧网关失败：" + "；".join(errors)
                _log(self.root, self.last_error)
            try:
                self._spawn_locked()
                self.fail_streak = 0
            except Exception as exc:
                self.last_error = "启动网关失败：%s" % exc
                self.fail_streak += 1
                self.next_spawn_at = time.monotonic() + 2.0
                _log(self.root, self.last_error)

    def tick(self):
        """主循环每次转一圈：网关崩了就自动拉起。"""
        if not self.running:
            return
        with self.lock:
            if self.child is not None:
                code = self.child.poll()
                if code is None:
                    return
                _log(self.root, "网关 pid=%d 退出（exit %s），准备拉起"
                     % (self.child.pid, code))
                self.child = None
                self.fail_streak = max(1, self.fail_streak + 1)
                self.next_spawn_at = time.monotonic() + min(1.0 + self.fail_streak, 10.0)
            now = time.monotonic()
            if now < self.next_spawn_at:
                return
            try:
                _killed, errors = self._kill_gateways_locked()
                if errors:
                    raise RuntimeError("清理残留网关失败：" + "；".join(errors))
                self._spawn_locked()
                self.fail_streak = 0
                self.last_error = None
            except Exception as exc:
                self.last_error = "拉起网关失败：%s" % exc
                self.fail_streak += 1
                self.next_spawn_at = now + min(1.0 + self.fail_streak, 10.0)
                _log(self.root, self.last_error)

    # ---- 请求处理 ----

    def _restart_result(self, ok, restarted, info=None, killed=None, error=None,
                        reason=None, occupier_pid=None):
        info = info or {}
        return {"ok": bool(ok), "restarted": bool(restarted),
                "pid": info.get("pid"), "boot": info.get("boot"),
                "version": info.get("version"), "started_at": info.get("started_at"),
                "killed": list(killed or []), "error": error, "reason": reason,
                "occupier_pid": occupier_pid, "guard_pid": os.getpid(),
                "control_port": self.control_port, "gateway_port": self.gateway_port}

    def _log_tail_for_error(self):
        return _tail(read_log_text(self.log_path), 500)

    def handle_restart(self, req):
        with self.lock:
            wait_sec = float(req.get("wait_sec") or 30.0)
            wait_sec = max(0.3, min(wait_sec, 300.0))
            force = bool(req.get("force"))
            expected = req.get("version")
            if expected is not None:
                expected = str(expected)
            req_port = req.get("port")
            if req_port is not None:
                try:
                    req_port = int(req_port)
                except (TypeError, ValueError):
                    req_port = None
            if req_port is not None and req_port != self.gateway_port:
                return self._restart_result(
                    False, False,
                    error="请求的端口 %d 与常驻壳托管的端口 %d 不一致（壳只认 root 的 config.json）"
                          % (req_port, self.gateway_port), reason="port_mismatch")
            if expected is None:
                expected = version_tag(self.root)

            health = probe(self.gateway_port)
            instances = self._instances_locked()
            child_alive = self.child is not None and self.child.poll() is None
            child_pid = self.child.pid if child_alive else None

            # 已经健康且就是最新代码（版本一致）且只有一个本根实例：无需重启
            if not force and health and health.get("version") == expected:
                zombie_pids = [p for p, _c in instances if p != health.get("pid")]
                if not zombie_pids and child_alive and child_pid == health.get("pid"):
                    return self._restart_result(True, False, info=health, killed=[],
                                                reason="already_current")

            # 端口被不是网关的进程占着：报占用者，一个都不杀
            gateway_pids = {p for p, _c in instances}
            if child_alive:
                gateway_pids.add(child_pid)
            if health is None:
                for pid in _port_owners(self.gateway_port):
                    if pid not in gateway_pids:
                        return self._restart_result(
                            False, False,
                            error="端口 %d 被非网关进程 %d 占用"
                                  % (self.gateway_port, pid),
                            reason="port_occupied", occupier_pid=pid)

            keep = set()
            for value in (req.get("keep_pids") or ()):
                try:
                    keep.add(int(value))
                except (TypeError, ValueError):
                    continue
            targets = [p for p, _c in instances]
            if child_alive and child_pid not in targets:
                targets.append(child_pid)
            protected = [p for p in targets if p in keep]
            if protected:
                return self._restart_result(
                    False, False,
                    error="当前实例 pid=%d 在保护名单里，按名单不重启" % protected[0],
                    reason="protected")
            if not targets and health is not None:
                # 端口上有个健康实例却不在本根实例清单里（极罕见），也不冒险乱杀
                return self._restart_result(
                    False, False, info=health,
                    error="端口 %d 上的实例 pid=%s 不属于仓库根 %s，拒绝重启"
                          % (self.gateway_port, health.get("pid"), self.root),
                    reason="foreign_instance")

            old_boot = health.get("boot") if health else None
            killed, kill_errors = self._kill_gateways_locked()
            if kill_errors:
                return self._restart_result(
                    False, False, killed=killed,
                    error="清理旧网关失败：" + "；".join(kill_errors),
                    reason="kill_failed")
            try:
                self._spawn_locked()
            except Exception as exc:
                return self._restart_result(False, False, killed=killed,
                                            error="启动网关失败：%s" % exc,
                                            reason="spawn_failed")
            new_pid = self.child.pid
            deadline = time.monotonic() + wait_sec
            while time.monotonic() < deadline:
                code = self.child.poll() if self.child is not None else None
                if code is not None:
                    tail = self._log_tail_for_error()
                    self.child = None
                    self.fail_streak += 1
                    return self._restart_result(
                        False, False, killed=killed,
                        error="新网关 pid=%d 启动后立即退出（exit %s）%s"
                              % (new_pid, code, ("；控制台日志：" + tail) if tail else ""),
                        reason="early_exit")
                info = probe(self.gateway_port)
                if (info and info.get("pid") == new_pid
                        and (old_boot is None or info.get("boot") != old_boot)):
                    if expected and str(info.get("version") or "") != expected:
                        return self._restart_result(
                            False, False, info=info, killed=killed,
                            error="新实例版本 %s 与当前代码 %s 不一致"
                                  % (info.get("version"), expected),
                            reason="version_mismatch")
                    self.restart_count += 1
                    return self._restart_result(True, True, info=info, killed=killed,
                                                reason="restarted")
                time.sleep(POLL_INTERVAL)
            tail = self._log_tail_for_error()
            return self._restart_result(
                False, False, killed=killed,
                error="启动超时：%g 秒内端口 %d 没有健康的新实例%s"
                      % (wait_sec, self.gateway_port,
                         ("；控制台日志：" + tail) if tail else ""),
                reason="start_timeout")

    def handle_status(self, req):
        with self.lock:
            health = probe(self.gateway_port, timeout=0.8)
            instances = self._instances_locked()
            child_alive = self.child is not None and self.child.poll() is None
            ver = version_tag(self.root)
            return {"ok": True, "action": "status", "guard_pid": os.getpid(),
                    "guard_parent": self.parent_name, "root": self.root,
                    "control_port": self.control_port,
                    "gateway_port": self.gateway_port,
                    "gateway": health, "healthy": health is not None,
                    "gateway_pid": self.child.pid if child_alive else None,
                    "instances": [p for p, _c in instances],
                    "current_version": ver,
                    "is_current": bool(health and health.get("version") == ver),
                    "restart_count": self.restart_count,
                    "started_at": self.started_at,
                    "last_error": self.last_error}

    def handle_shutdown(self, req):
        with self.lock:
            killed, errors = self._kill_gateways_locked()
            self.running = False
            return {"ok": not errors, "action": "shutdown", "guard_pid": os.getpid(),
                    "killed": killed,
                    "error": ("关闭时清理网关失败：" + "；".join(errors)) if errors else None}

    def handle(self, req):
        action = req.get("action")
        if action == "ping":
            return {"ok": True, "action": "pong", "pid": os.getpid(),
                    "guard_parent": self.parent_name, "root": self.root,
                    "control_port": self.control_port,
                    "gateway_port": self.gateway_port}
        if action == "status":
            return self.handle_status(req)
        if action == "restart":
            return self.handle_restart(req)
        if action == "shutdown":
            return self.handle_shutdown(req)
        return {"ok": False, "error": "未知动作：%r" % (action,)}


# ---------------------------------------------------------------- 服务循环


def serve(root, control_port, gateway_port=None):
    root = os.path.abspath(root)
    control_port = int(control_port)
    os.makedirs(os.path.join(root, "runtime"), exist_ok=True)
    lock = _GuardLock(os.path.join(root, "runtime", LOCK_FILE))
    if not lock.acquire():
        existing = wait_ready(control_port, 1.0)
        _emit_json({"ok": True, "already_running": True, "action": "serve",
                    "guard_pid": (existing or {}).get("pid"),
                    "control_port": control_port, "root": root})
        return 0
    state = GuardState(root, control_port, gateway_port)
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        if os.name == "nt":
            try:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            except OSError:
                pass
        else:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((CONTROL_HOST, control_port))
        sock.listen(16)
        sock.settimeout(0.25)
    except OSError as exc:
        try:
            sock.close()
        except OSError:
            pass
        lock.release()
        _emit_json({"ok": False, "action": "serve", "control_port": control_port,
                    "root": root,
                    "error": "控制端口 %s 绑定失败：%s" % (control_port, exc)})
        return 1
    _write_state(root, {"pid": os.getpid(), "control_port": control_port,
                        "gateway_port": state.gateway_port, "root": root,
                        "started_at": state.started_at, "version": state.version,
                        "parent": state.parent_name})
    _log(root, "常驻壳启动 pid=%d 父进程=%s 控制端口=%d 网关端口=%d 版本=%s"
         % (os.getpid(), state.parent_name, control_port, state.gateway_port,
            state.version))
    state.start()
    try:
        while state.running:
            state.tick()
            try:
                conn, _addr = sock.accept()
            except socket.timeout:
                continue
            except OSError as exc:
                if state.running:
                    _log(root, "控制通道 accept 失败：%s" % exc)
                continue
            with conn:
                try:
                    conn.settimeout(5.0)
                    data = b""
                    while b"\n" not in data and len(data) < 1_000_000:
                        chunk = conn.recv(65536)
                        if not chunk:
                            break
                        data += chunk
                    if not data.strip():
                        continue
                    try:
                        req = json.loads(data.split(b"\n", 1)[0].decode("utf-8", "replace"))
                    except ValueError as exc:
                        resp = {"ok": False, "error": "请求不是合法 JSON：%s" % exc}
                    else:
                        if isinstance(req, dict):
                            resp = state.handle(req)
                        else:
                            resp = {"ok": False, "error": "请求必须是 JSON 对象"}
                    try:
                        conn.sendall((json.dumps(resp, ensure_ascii=False,
                                                 sort_keys=True) + "\n").encode("utf-8"))
                    except OSError:
                        pass
                except OSError as exc:
                    _log(root, "控制通道处理失败：%s" % exc)
    except KeyboardInterrupt:
        try:
            state.handle_shutdown({})
        except Exception:
            pass
    finally:
        try:
            if state.child is not None and state.child.poll() is None:
                kill(state.child.pid)
        except Exception:
            pass
        try:
            sock.close()
        except OSError:
            pass
        _remove_state(root, os.getpid())
        lock.release()
        _log(root, "常驻壳退出 pid=%d" % os.getpid())
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="router.guard",
        description="网关常驻壳：托管唯一网关子进程，自己由任务计划程序（进程树外）启动")
    parser.add_argument("--root", default=os.environ.get(ENV_ROOT) or APP_ROOT,
                        help="仓库根目录（默认本仓库）")
    parser.add_argument("--control-port", type=int, default=None,
                        help="控制端口，默认 %d（也可用环境变量 %s）"
                             % (DEFAULT_CONTROL_PORT, ENV_CONTROL_PORT))
    parser.add_argument("--gateway-port", type=int, default=None,
                        help="托管网关的端口（默认读 root 的 config.json）")
    parser.add_argument("--task-name", default=None,
                        help="任务计划程序里的任务名（默认 %s）" % TASK_NAME)
    parser.add_argument("--wait", type=float, default=30.0, help="等待壳就绪的秒数")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--serve", action="store_true", help="前台运行壳（默认动作）")
    group.add_argument("--install", action="store_true", help="注册 ONLOGON 任务并立即启动")
    group.add_argument("--status", action="store_true", help="查看壳与网关状态")
    group.add_argument("--stop", action="store_true", help="让壳收走网关并退出")
    args = parser.parse_args(argv)
    root = os.path.abspath(args.root)
    control_port = args.control_port
    if control_port is None:
        env = os.environ.get(ENV_CONTROL_PORT)
        control_port = int(env) if env and env.isdigit() else DEFAULT_CONTROL_PORT
    if args.install:
        res = install(root, control_port, args.task_name, args.wait)
        _emit_json(res)
        return 0 if res.get("ok") else 1
    if args.status:
        try:
            res = request(control_port, {"action": "status"}, timeout=5.0,
                          connect_timeout=1.5)
        except GuardUnavailable as exc:
            res = {"ok": False, "error": str(exc), "control_port": int(control_port)}
        _emit_json(res)
        return 0 if res.get("ok") else 1
    if args.stop:
        res = stop_guard(control_port, args.wait)
        _emit_json(res)
        return 0 if res.get("ok") else 1
    return serve(root, control_port, args.gateway_port)


if __name__ == "__main__":
    sys.exit(main())
