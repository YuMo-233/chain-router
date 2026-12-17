# -*- coding: utf-8 -*-
"""
router/restart.py —— 向常驻壳下重启命令：一次调用、结果确定、机器可读。

为什么改成「向壳下命令」（2026-12-18 事故复盘）：
    老实现在调用者进程里直接 kill 旧实例、launch 新实例。脚本自报成功（pid=33708，
    /healthz ok），但工具调用一结束，调用者整棵进程树被收走，新网关作为子孙进程也
    一起没了，18800 立刻 ECONNREFUSED。DETACHED_PROCESS 挡不住整树终止。

现在：
    · 网关由常驻壳 router.guard 拥有并托管，壳自己由任务计划程序（schtasks，ONLOGON）
      或 WMI Win32_Process 在调用者进程树外启动；
    · 本文件只做客户端：连壳 → 下 restart 命令 → 读回结论；连不上壳就先让
      schtasks /Run 把壳拉起来（不行再走 WMI 同等机制），等壳 ready 再下命令；
      绝不自己起网关；
    · 结论固定为**一行 JSON**（同时带中文 message，人也能看），三种形状：
        {"ok":true, "status":"restarted",       "restarted":true,  "pid":..., "boot":..., "version":..., "killed":[...], "error":null, ...}
        {"ok":true, "status":"already_current", "restarted":false, "pid":..., "boot":..., "version":..., "killed":[],   "error":null, ...}
        {"ok":false,"status":"failed",          "restarted":false, "pid":null,"boot":null,"version":null,"killed":[...], "error":"原因", ...}
      退出码：成功 / 无需重启 → 0；失败 → 1。
    · 无需重启只在「当前实例健康且版本 == 当前代码版本（git 短 HEAD / mtime 兜底）且
      没有同根僵尸」时给出；不复述旧行为里「健康但版本旧也不重启」的含糊成功。
    · --force 可以跳过无需重启判定强制重启。

日志/命令输出解码统一走 guard.decode_bytes / decode_log_bytes：GBK 日志里 0xb3 这类
字节用 utf-8 硬解会抛 UnicodeDecodeError 刷屏，现在按 utf-8 → mbcs/gbk → errors='replace'
兜底，永远不因为编码打断重启。

用法：
    python -X utf8 -m router.restart                  # 用 root/config.json 的 listen_port
    python -X utf8 -m router.restart --port 18899
    python -X utf8 -m router.restart --keep-pid 4792  # 临时端口自测时保护别的实例
    python -X utf8 -m router.restart --force          # 版本没变也强制重启
    python -X utf8 -m router.restart --root DIR --guard-port 18901   # 测试/隔离环境
"""

import argparse
import json
import os
import sys

from . import guard as G

APP_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT_SCRIPT = G.ROOT_SCRIPT
HEALTHZ_PATH = G.HEALTHZ_PATH
DEFAULT_PORT = G.DEFAULT_GATEWAY_PORT
KEEP_ENV = "CHAIN_ROUTER_RESTART_KEEP"
POLL_INTERVAL = G.POLL_INTERVAL
PROBE_TIMEOUT = G.PROBE_TIMEOUT

# 只读/兼容入口：老代码和测试从 router.restart 拿这些名字。
probe = G.probe
status = G.status
_port_owners = G._port_owners
find_instances = G.find_instances
pid_alive = G.pid_alive
_decode = G.decode_bytes
decode_log_bytes = G.decode_log_bytes
read_log_text = G.read_log_text
version_tag = G.version_tag


# ---------------------------------------------------------------- 配置与地址


def _config(root):
    try:
        with open(os.path.join(os.path.abspath(root), "config.json"),
                  "r", encoding="utf-8") as f:
            cfg = json.load(f)
        return cfg if isinstance(cfg, dict) else {}
    except (OSError, ValueError):
        return {}


def gateway_port(root, explicit=None):
    """要操作的网关端口：命令行给的优先，否则读该 root 的 config.json。"""
    if explicit is not None:
        return int(explicit)
    try:
        return int(_config(root).get("listen_port") or DEFAULT_PORT)
    except (TypeError, ValueError):
        return DEFAULT_PORT


def resolve_control_port(root, guard_port=None):
    """壳控制端口：命令行 > 环境变量 > runtime/guard.json > 默认 18801。"""
    if guard_port is not None:
        return int(guard_port)
    env = os.environ.get(G.ENV_CONTROL_PORT)
    if env and str(env).strip().isdigit():
        return int(env)
    saved = G.read_state(root).get("control_port")
    try:
        if saved is not None:
            return int(saved)
    except (TypeError, ValueError):
        pass
    return G.DEFAULT_CONTROL_PORT


# ---------------------------------------------------------------- 壳的确保与命令


def _failure(error, reason="failed", occupier_pid=None, guard_pid=None,
             control_port=None, root=None, killed=None):
    return {"ok": False, "status": "failed", "restarted": False, "pid": None,
            "boot": None, "version": None, "started_at": None,
            "killed": list(killed or []), "error": error or "原因未知",
            "reason": reason, "occupier_pid": occupier_pid,
            "guard_pid": guard_pid, "control_port": control_port, "root": root}


def ensure_guard(root, control_port, wait_sec=30.0, task_name=None, launcher=None):
    """保证壳在跑：已在跑直接返回；不在就用 schtasks / WMI 在进程树外拉起来。"""
    pong = G.ping(control_port, 0.7)
    if pong is not None:
        return {"ok": True, "via": "existing", "guard_pid": pong.get("pid")}
    if os.environ.get(G.ENV_NO_AUTOSTART):
        return {"ok": False,
                "error": "常驻壳没在运行，且已设置 %s 禁止自动拉起" % G.ENV_NO_AUTOSTART}
    if launcher is not None:
        try:
            res = launcher(root, control_port, task_name=task_name, wait_sec=wait_sec)
        except TypeError:
            try:
                res = launcher(root, control_port)
            except Exception as exc:
                return {"ok": False, "error": "拉起常驻壳失败：%s" % exc}
        except Exception as exc:
            return {"ok": False, "error": "拉起常驻壳失败：%s" % exc}
    else:
        try:
            res = G.launch_guard(root, control_port, wait_sec=wait_sec,
                                 task_name=task_name)
        except Exception as exc:
            return {"ok": False, "error": "拉起常驻壳失败：%s" % exc}
    if not isinstance(res, dict):
        return {"ok": False, "error": "拉起常驻壳的返回不是对象"}
    if not res.get("ok"):
        return {"ok": False, "error": res.get("error") or "拉起常驻壳失败"}
    ready = G.ping(control_port, 1.0)
    if ready is None:
        return {"ok": False, "error": "壳已拉起但控制端口 %d 没就绪" % int(control_port)}
    out = dict(res)
    out["guard_pid"] = ready.get("pid") or out.get("guard_pid")
    return out


def request_restart(port=None, wait_sec=30.0, *, root=None, guard_port=None,
                    keep_pids=None, force=False, expected_version=None,
                    launcher=None, task_name=None):
    """让常住壳重启网关；返回规范化结论 dict（ok/status/restarted/pid/boot/version/...）。"""
    root = os.path.abspath(root or APP_ROOT)
    control = resolve_control_port(root, guard_port)
    target_port = gateway_port(root, port)
    expected = expected_version if expected_version is not None else version_tag(root)

    guard_info = ensure_guard(root, control, wait_sec=max(5.0, float(wait_sec)),
                              task_name=task_name, launcher=launcher)
    if not guard_info.get("ok"):
        return _failure("无法启动常驻壳：%s" % guard_info.get("error"),
                        reason="guard_unavailable", control_port=control, root=root)

    payload = {"action": "restart", "port": target_port,
               "wait_sec": float(wait_sec), "version": expected,
               "force": bool(force), "keep_pids": list(keep_pids or ())}
    timeout = float(wait_sec) + 15.0
    try:
        resp = G.request(control, payload, timeout=timeout, connect_timeout=2.0)
    except G.GuardUnavailable as exc:
        # 壳可能正好在两次命令之间崩了：再拉起一次，只重试一次，避免循环。
        retry = ensure_guard(root, control, wait_sec=max(5.0, float(wait_sec)),
                             task_name=task_name, launcher=launcher)
        if not retry.get("ok"):
            return _failure("与常驻壳通信失败：%s；重新拉起也失败：%s"
                            % (exc, retry.get("error")),
                            reason="guard_unavailable", control_port=control, root=root)
        try:
            resp = G.request(control, payload, timeout=timeout, connect_timeout=2.0)
        except G.GuardUnavailable as exc2:
            return _failure("与常驻壳通信失败：%s" % exc2,
                            reason="guard_unavailable", control_port=control, root=root)
        guard_info = retry

    if not isinstance(resp, dict):
        return _failure("常驻壳返回的不是 JSON 对象", reason="bad_response",
                        control_port=control, root=root)
    if resp.get("ok"):
        restarted = bool(resp.get("restarted"))
        pid = resp.get("pid")
        boot = resp.get("boot")
        ver = resp.get("version")
        if pid is None or not boot or not str(ver or "").strip():
            return _failure("常驻壳返回的成功结论缺少 pid/boot/version（不允许含糊成功）",
                            reason="bad_response", guard_pid=resp.get("guard_pid"),
                            control_port=control, root=root)
        return {"ok": True,
                "status": "restarted" if restarted else "already_current",
                "restarted": restarted, "pid": pid, "boot": boot, "version": ver,
                "started_at": resp.get("started_at"),
                "killed": list(resp.get("killed") or []), "error": None,
                "reason": resp.get("reason") or
                          ("restarted" if restarted else "already_current"),
                "occupier_pid": resp.get("occupier_pid"),
                "guard_pid": resp.get("guard_pid") or guard_info.get("guard_pid"),
                "control_port": control, "root": root}
    error = resp.get("error") or "常驻壳没有给出失败原因"
    return _failure(error, reason=resp.get("reason") or "failed",
                    occupier_pid=resp.get("occupier_pid"),
                    guard_pid=resp.get("guard_pid") or guard_info.get("guard_pid"),
                    control_port=control, root=root,
                    killed=resp.get("killed") or [])


def restart(port=DEFAULT_PORT, wait_sec=30.0, **kwargs):
    """兼容老函数名：语义已变为「向壳下命令」，不再自己 kill / launch。"""
    kwargs.pop("lister", None)
    kwargs.pop("killer", None)
    kwargs.pop("probe_fn", None)
    kwargs.pop("port_owners", None)
    launcher = kwargs.pop("launcher", None)
    kwargs.pop("launcher", None)
    # 旧调用里的 launcher/lister/killer 注入不再走本进程；保留 launcher 作为
    # 「拉起壳」的注入点（测试用），其余忽略。
    keep = kwargs.pop("keep_pids", None)
    if keep is None and os.environ.get(KEEP_ENV):
        keep = []
        for chunk in os.environ[KEEP_ENV].replace(";", ",").split(","):
            chunk = chunk.strip()
            if chunk.isdigit():
                keep.append(int(chunk))
    root = kwargs.pop("root", None)
    guard_port = kwargs.pop("guard_port", None)
    force = kwargs.pop("force", False)
    expected = kwargs.pop("expected_version", None)
    task_name = kwargs.pop("task_name", None)
    if kwargs:
        # 未知关键字不静默吞掉，方便测试发现拼错；但为了老调用兼容只报最常用的
        raise TypeError("restart() 不认识的参数：%s" % ", ".join(sorted(kwargs)))
    return request_restart(port, wait_sec, root=root, guard_port=guard_port,
                           keep_pids=keep, force=force, expected_version=expected,
                           launcher=launcher, task_name=task_name)


# ---------------------------------------------------------------- 机器可读结论


def conclusion(out):
    """把内部结果整理成确定的一行 JSON 对象（含人类可读 message）。"""
    status = out.get("status") or ("restarted" if out.get("restarted") else
                                   ("already_current" if out.get("ok") else "failed"))
    if status == "restarted":
        message = ("重启成功 pid=%s boot=%s 版本=%s 清掉旧实例=%s"
                   % (out.get("pid"), out.get("boot"), out.get("version"),
                      ",".join(str(p) for p in out.get("killed") or []) or "（无）"))
    elif status == "already_current":
        message = ("无需重启：当前实例 pid=%s 健康，版本=%s 已是最新代码"
                   % (out.get("pid"), out.get("version")))
    else:
        message = "重启失败：%s" % (out.get("error") or "原因未知")
        if out.get("occupier_pid"):
            message += "（端口被进程 %s 占用，不是网关，已保留未杀）" % out["occupier_pid"]
    return {"ok": bool(out.get("ok")), "status": status,
            "restarted": bool(out.get("restarted")),
            "pid": out.get("pid"), "boot": out.get("boot"),
            "version": out.get("version"), "started_at": out.get("started_at"),
            "killed": list(out.get("killed") or []),
            "error": out.get("error"), "reason": out.get("reason"),
            "occupier_pid": out.get("occupier_pid"),
            "guard_pid": out.get("guard_pid"),
            "control_port": out.get("control_port"),
            "root": out.get("root"), "message": message}


def conclusion_line(out):
    return json.dumps(conclusion(out), ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"))


# ---------------------------------------------------------------- 命令行


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="router.restart",
        description="向常驻壳下重启命令：结果确定、机器可读（一行 JSON）")
    parser.add_argument("--port", type=int, default=None,
                        help="要重启的端口，默认取 root/config.json 里的 listen_port")
    parser.add_argument("--wait", type=float, default=30.0,
                        help="等新实例健康回来的秒数（默认 30）")
    parser.add_argument("--keep-pid", type=int, action="append", default=[],
                        help="不许杀的进程 pid（可重复）。临时端口自测时用它保护别的实例")
    parser.add_argument("--guard-port", type=int, default=None,
                        help="常驻壳控制端口（默认 %d，可用环境变量 %s）"
                             % (G.DEFAULT_CONTROL_PORT, G.ENV_CONTROL_PORT))
    parser.add_argument("--root", default=None,
                        help="仓库根（默认本仓库；测试/隔离环境指向临时目录）")
    parser.add_argument("--force", action="store_true",
                        help="即使当前实例健康且版本一致也强制重启")
    args = parser.parse_args(argv)

    root = os.path.abspath(args.root or APP_ROOT)
    port = gateway_port(root, args.port)
    out = request_restart(port, args.wait, root=root, guard_port=args.guard_port,
                          keep_pids=args.keep_pid, force=args.force)
    line = conclusion_line(out)
    out_stream = sys.stdout
    if out_stream is not None:
        try:
            out_stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
        try:
            out_stream.write(line + "\n")
            out_stream.flush()
        except Exception:
            pass
    return 0 if out.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
