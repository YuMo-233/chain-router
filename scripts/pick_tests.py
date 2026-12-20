"""按改动范围裁剪测试范围（给 tests/_run_all.py 喂 filters）。

口径（全部落地，无例外）：
  ① 只改文档/README/AGENTS.md 等非代码          → skip（不跑任何测试）
  ② 只改版本号且上一轮同提交 CI 绿              → skip（不跑任何测试）
  ③ 只动 UI 层（router/page.py 之类页面模板）    → 只跑引用该 UI 模块的测试（页面/JS 类）
  ④ 碰公共基础层（全局配置/常量/工具库/公共数据模型与协议/构建脚本/tests/_run_all.py）
                                                 → full（无条件全量）
  ⑤ 其余按改动模块映射到对应测试文件名关键词      → filters
  ⑥ 当前环境跑不了的测试（缺 wmic / ANSI 代码页不是 936）→ 从范围里剔除并注明原因

映射不是手填表：模块清单、导入图、反向依赖闭包、UI 判定、测试引用关系
全部在运行时从仓库实际文件扫描算出来，仓库加文件/改名不会漂移。

用法：
  python scripts/pick_tests.py --changed-file router/speed.py --json
  git diff --name-only origin/main...HEAD | python scripts/pick_tests.py --changed-file-from - --json
  python scripts/pick_tests.py --changed-file router/server.py --diff-file d.patch --prev-green 1

输出 mode：skip / full / filters，filters 可直接给 tests/_run_all.py 当位置参数；skipped 是当前环境跑不了的测试及原因。
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import re
import shutil
import sys
from pathlib import Path

# ---- 口径阈值（由仓库实测推导，不是逐模块清单）--------------------------------
# UI 判定：页面模板模块的 HTML/JS 模板标记数量级远高于普通模块（本仓 page.py 290，
# 其余模块 ≤1）。取 50 做分界，任何新页面模板模块都会被自动认成 UI 层。
UI_MARKER_THRESHOLD = 50
HTML_MARKER = re.compile(r"<!DOCTYPE|<html|<div|<table|<script|<style|text/html")
# 公共基础层判定：一个模块被（反向依赖闭包里）半数以上模块依赖，或它自己直接 import
# 半数以上模块，就是全仓共用的底层，改它必须全量。config/core/state 等自然命中。
FOUNDATION_FRACTION = 0.5

# 公共基础层的角色关键词：由仓库实际文件名推导（config/constants/utils/core/model/protocol
# 这类命名）。新加的基础层模块只要沿用这类命名，自动被认出来，不用改这张表。
# 不含 page 这类 UI 命名，所以 UI 层不会被误判成基础层。
FOUNDATION_ROLE_HINTS = (
    "config", "constant", "const", "util", "core", "model", "protocol",
    "type", "state", "store", "data", "schema",
)

# 只改版本号的判定：仓库里带版本号的写法就这三种（名字含 version 的赋值 / 依赖钉版 /
# JSON 的 "version" 项）。命中不了的行一律不算版本行，宁可不 skip。
VERSION_PIN = re.compile(r"^\s*[A-Za-z0-9_.\-]+\s*(?:==|>=|<=|~=)\s*\d+\.\d+(?:\.\d+)*\s*$")
VERSION_ASSIGN = re.compile(
    r"^\s*(?:[A-Za-z_][\w.]*)?[Vv]ersion[A-Za-z_]*\s*[:=]\s*['\"]?[^'\"\s]+['\"]?,?\s*$")
VERSION_JSON = re.compile(r"^\s*['\"]version['\"]\s*:\s*['\"][^'\"]+['\"]\s*,?\s*$")

# 构建/配置类改动：命中即按「公共基础层」走全量。
BUILD_BASENAMES = {
    "requirements.txt", "package.json", "package-lock.json",
    "pyproject.toml", "setup.py", "setup.cfg",
}
BUILD_SUFFIXES = {".bat", ".cmd", ".ps1", ".sh", ".yml", ".yaml"}
DOC_SUFFIXES = {".md", ".rst", ".png", ".jpg", ".jpeg", ".gif", ".svg", ".txt"}
DOC_BASENAMES = {"LICENSE", ".gitignore", ".gitattributes"}


def _norm(path: str) -> str:
    """统一成仓库相对路径、正斜杠。"""
    p = str(path).strip().replace("\\", "/")
    while p.startswith("./"):
        p = p[2:]
    return p


def discover_modules(root: Path) -> dict:
    """模块名 -> 源文件。router/*.py（除 __init__）+ 仓库根下的一层 .py。"""
    mods = {}
    router = root / "router"
    if router.is_dir():
        for p in sorted(router.glob("*.py")):
            if p.stem != "__init__":
                mods[p.stem] = p
    for p in sorted(root.glob("*.py")):
        if not p.name.startswith("."):
            mods.setdefault(p.stem, p)
    return mods


def import_graph(modules: dict) -> dict:
    """模块名 -> 它直接 import 的模块名集合（含相对 import，只保留仓内模块）。"""
    names = set(modules)
    graph = {}
    for name, path in modules.items():
        deps = set()
        try:
            tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
        except (SyntaxError, OSError):
            graph[name] = deps
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                if node.level:
                    if node.module:
                        deps.add(node.module.split(".")[0])
                    else:
                        deps.update(a.name for a in node.names)
                elif node.module and node.module.split(".")[0] == "router":
                    parts = node.module.split(".")
                    if len(parts) > 1:
                        deps.add(parts[1])
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    parts = alias.name.split(".")
                    if parts[0] == "router" and len(parts) > 1:
                        deps.add(parts[1])
        graph[name] = {d for d in deps if d in names and d != name}
    return graph


def reverse_closure(module: str, graph: dict) -> set:
    """哪些模块（直接或间接）依赖 module。"""
    seen, stack = set(), [module]
    while stack:
        cur = stack.pop()
        for name, deps in graph.items():
            if cur in deps and name not in seen and name != module:
                seen.add(name)
                stack.append(name)
    return seen


def ui_marker_count(path: Path) -> int:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return 0
    return len(HTML_MARKER.findall(text))


def discover_tests(root: Path) -> list:
    """tests/测试_*.py|js —— 和 tests/_run_all.py 的 glob 完全一致。"""
    tdir = root / "tests"
    if not tdir.is_dir():
        return []
    return sorted(p for p in tdir.glob("测试_*")
                  if p.is_file() and p.suffix in {".py", ".js"})


def test_references(root: Path, tests: list, modules: dict) -> dict:
    """模块名 -> 引用它的测试文件名（整词匹配模块名；JS 测试读源码也算引用）。"""
    refs = {name: [] for name in modules}
    patterns = {name: re.compile(r"\b" + re.escape(name) + r"\b") for name in modules}
    for t in tests:
        text = t.read_text(encoding="utf-8", errors="replace")
        for name, pat in patterns.items():
            if pat.search(text):
                refs[name].append(t.name)
    return refs


def classify_module(name, modules, graph) -> str:
    """foundation / ui / module —— 全部按仓库实测特征判定。"""
    total = max(1, len(modules) - 1)
    closure = reverse_closure(name, graph)
    if len(closure) / total >= FOUNDATION_FRACTION:
        return "foundation"
    if len(graph.get(name, ())) / total >= FOUNDATION_FRACTION:
        return "foundation"
    if any(hint in name for hint in FOUNDATION_ROLE_HINTS):
        return "foundation"
    if ui_marker_count(modules[name]) >= UI_MARKER_THRESHOLD:
        return "ui"
    return "module"


def _version_only_lines(lines: list) -> bool:
    """这些 diff 的 +/- 行是不是全都是版本号行。"""
    real = [ln for ln in lines if ln.strip() and not ln.startswith("---")
            and not ln.startswith("+++")]
    if not real:
        return False
    for ln in real:
        body = ln[1:]
        if not (VERSION_PIN.match(body) or VERSION_ASSIGN.match(body)
                or VERSION_JSON.match(body)):
            return False
    return True


def diff_touched_files(diff_text: str) -> dict:
    """unified diff -> {文件: [改动行...]}（只记 +/- 行）。"""
    files, cur = {}, None
    for ln in diff_text.splitlines():
        if ln.startswith("diff --git "):
            cur = None
            continue
        if ln.startswith("+++ "):
            raw = ln[4:].strip()
            if raw and raw != "/dev/null":
                cur = _norm(raw[2:] if raw.startswith("b/") else raw)
                files.setdefault(cur, [])
            continue
        if cur and (ln.startswith("+") or ln.startswith("-")):
            files[cur].append(ln)
    return files


# ---- ⑥ 环境能力缺口 ------------------------------------------------------------
# 新版 Windows 镜像已移除 wmic，英文系统的 ANSI 代码页不是 936(GBK)。本仓的进程枚举/
# GBK 日志解码用例只在中国区 Windows 上通过（实测：GitHub windows-latest 上 测试_常驻壳 /
# 测试_重启 稳定失败，根因是 WinError 2 与 cp1252 把 GBK 解成乱码）。
# 哪些测试依赖哪种能力不手填：扫描测试源码特征算出来。
WMIC_USE = re.compile(r"wmic|find_instances|_list_processes")
GBK_BUILD = re.compile(r"""encode\(\s*['"]gbk['"]""", re.IGNORECASE)
GAP_REASONS = {
    "wmic": "wmic 已被新版 Windows 镜像移除，进程枚举类测试跑不了",
    "gbk936": "ANSI 代码页不是 936(GBK)，GBK 日志解码用例会误判",
}


def _ansi_codepage():
    """Windows ANSI 代码页（936=GBK，1252=西欧等）；非 Windows 或取不到时返回 None。"""
    if os.name != "nt":
        return None
    try:
        import ctypes
        return int(ctypes.windll.kernel32.GetACP())
    except Exception:
        return None


def detect_env_gaps() -> dict:
    """本机环境能力缺口：{"wmic": 缺?, "gbk936": 缺?}，True 表示缺。
    自测可用环境变量 PICK_TESTS_ENV_GAPS 强制指定（none 表示都不缺，或逗号分隔的缺口名）。"""
    forced = os.environ.get("PICK_TESTS_ENV_GAPS")
    if forced is not None:
        forced = forced.strip().lower()
        if forced in {"", "none", "0"}:
            return {"wmic": False, "gbk936": False}
        want = {k.strip() for k in forced.split(",") if k.strip()}
        return {k: (k in want) for k in ("wmic", "gbk936")}
    return {
        "wmic": shutil.which("wmic") is None,
        "gbk936": os.name == "nt" and _ansi_codepage() not in (None, 936),
    }


def env_dependent_tests(root: Path) -> dict:
    """测试文件 stem -> 它依赖的环境能力集合；按测试源码特征扫描，不手填清单。"""
    need = {}
    for t in discover_tests(root):
        try:
            text = t.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        hits = set()
        if WMIC_USE.search(text):
            hits.add("wmic")
        if GBK_BUILD.search(text):
            hits.add("gbk936")
        if hits:
            need[t.stem] = hits
    return need


def env_skips(root: Path, gaps: dict) -> list:
    """当前环境跑不了的测试：[{"file", "missing", "reason"}]。"""
    out = []
    for stem, hits in sorted(env_dependent_tests(root).items()):
        missing = sorted(k for k in hits if gaps.get(k))
        if missing:
            out.append({"file": stem, "missing": missing,
                        "reason": "；".join(GAP_REASONS[k] for k in missing)})
    return out


def decide(root: Path, changed: list, diff_text: str = "", prev_green: bool = False,
           env: dict = None) -> dict:
    root = Path(root)
    modules = discover_modules(root)
    graph = import_graph(modules)
    tests = discover_tests(root)
    refs = test_references(root, tests, modules)
    changed = [_norm(c) for c in changed if _norm(c)]
    detail = {"changed": changed, "modules": [], "ui": [], "foundation": [], "unknown": []}

    # ⑥ 先算出当前环境跑不了的测试，任何返回结果都统一从范围里剔除
    gaps = env if env is not None else detect_env_gaps()
    skips = env_skips(root, gaps)
    skip_stems = {s["file"] for s in skips}

    def out(mode, reason, filters=None, **extra):
        result = {"mode": mode, "reason": reason, "filters": sorted(set(filters or [])),
                  "skipped": skips,
                  "details": detail}
        result.update(extra)
        if result["mode"] != "skip" and skips:
            if result["mode"] == "full":
                # full = 跑当前环境能跑的全部：把可跑集合变成 filters 交给运行器
                result["filters"] = sorted({t.stem for t in tests} - skip_stems)
                dropped = skips
            else:
                dropped = [s for s in skips if s["file"] in result["filters"]]
                result["filters"] = [f for f in result["filters"]
                                     if f not in skip_stems]
            if dropped:
                names = "、".join(s["file"] for s in dropped)
                if not result["filters"]:
                    result["mode"] = "skip"
                    result["reason"] = ("改动只命中当前环境跑不了的测试（%s），"
                                        "不跑任何测试" % names)
                else:
                    result["reason"] = "%s；剔除当前环境跑不了的测试：%s" % (
                        reason, names)
        return result

    if not changed:
        return out("skip", "没有改动文件")

    docs, build, test_files, unknown = [], [], [], []
    touched_modules = {}
    for path in changed:
        p = root / path
        name = Path(path).name
        parts = path.split("/")
        if path.startswith(".github/") or path.startswith("scripts/"):
            build.append(path)
        elif path == "tests/_run_all.py":
            build.append(path)
        elif parts[0] == "tests" and name.startswith("测试_"):
            test_files.append(path)
        elif name in BUILD_BASENAMES or Path(path).suffix.lower() in BUILD_SUFFIXES:
            build.append(path)
        elif name in DOC_BASENAMES or Path(path).suffix.lower() in DOC_SUFFIXES \
                or parts[0] == "docs":
            docs.append(path)
        else:
            stem = Path(path).stem
            if stem in modules and (parts[0] == "router" or len(parts) == 1):
                touched_modules[stem] = classify_module(stem, modules, graph)
            else:
                unknown.append(path)

    # ① 只改文档/非代码 -> 跳过
    if docs and not (build or test_files or touched_modules or unknown):
        return out("skip", "只改文档/非代码文件：%s" % ", ".join(docs))

    # ② 只改版本号 + 上一轮同提交 CI 绿 -> 跳过
    # 放在 unknown/build/foundation 判定之后、UI 映射之前：先证明「改动全是版本号行」才谈跳过，
    # 否则任何非版本行都会把这次改动当成真实改动，照常跑（不静默漏测）。
    if diff_text:
        touched = diff_touched_files(diff_text)
        if unknown or build or test_files:
            pass  # 改到测试/构建文件时按实际归属走，不走版本跳过
        elif touched and all(_version_only_lines(lines)
                             for lines in touched.values()):
            if prev_green:
                return out("skip", "只改版本号，且上一轮同提交 CI 已绿：不跑任何测试")
            return out("full", "只改版本号，但上一轮同提交 CI 未绿：保守跑全量")

    if unknown:
        detail["unknown"] = unknown
        return out("full", "改到无法判定归属的文件，保守全量：%s" % ", ".join(unknown))

    if build:
        detail["foundation"] = build
        return out("full", "碰到构建/CI/运行器：%s，无条件全量" % ", ".join(build))

    foundation = [m for m, kind in touched_modules.items() if kind == "foundation"]
    if foundation:
        detail["foundation"] = foundation
        return out("full", "碰到公共基础层：%s，无条件全量" % ", ".join(foundation))

    ui = [m for m, kind in touched_modules.items() if kind == "ui"]
    code = [m for m, kind in touched_modules.items() if kind == "module"]
    detail["ui"] = ui
    detail["modules"] = code

    filters, reasons = set(), []
    for name in test_files:
        filters.add(Path(name).stem)
        reasons.append("直接改了测试 %s" % Path(name).name)

    if ui:
        for name in ui:
            filters.update(Path(t).stem for t in refs.get(name, []))
        if not filters:
            return out("full", "UI 层 %s 没有引用它的测试，保守全量" % ", ".join(ui))
        mode = "ui"
        reasons.append("只动 UI 层：%s -> 页面/JS 相关测试" % ", ".join(ui))
    else:
        mode = "filters"

    for name in code:
        hit = refs.get(name, [])
        if not hit:
            return out("full", "模块 %s 没有任何引用它的测试，保守全量" % name)
        filters.update(Path(t).stem for t in hit)
        reasons.append("%s -> %d 个测试" % (name, len(hit)))

    if not filters:
        return out("skip", "改动没有命中任何测试")

    return out(mode, "；".join(reasons), filters)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="按改动范围裁剪测试范围")
    ap.add_argument("--repo-root", default=".", help="仓库根目录，默认当前目录")
    ap.add_argument("--changed-file", action="append", default=[],
                    help="改动文件（可重复）；不给则从 --changed-file-from 读")
    ap.add_argument("--changed-file-from", default=None,
                    help="从文件读改动清单，一行一个；- 表示 stdin")
    ap.add_argument("--diff-file", default=None,
                    help="unified diff 文件，用来判定「只改版本号」")
    ap.add_argument("--prev-green", default="0",
                    help="上一轮同提交 CI 是否绿：1/true/yes 视为绿")
    ap.add_argument("--json", action="store_true", help="输出 JSON（默认人读格式）")
    args = ap.parse_args(argv)

    changed = list(args.changed_file)
    if args.changed_file_from:
        src = sys.stdin if args.changed_file_from == "-" else \
            open(args.changed_file_from, encoding="utf-8")
        with src as fh:
            changed.extend(ln.strip() for ln in fh if ln.strip())

    diff_text = ""
    if args.diff_file:
        with open(args.diff_file, encoding="utf-8", errors="replace") as fh:
            diff_text = fh.read()

    prev_green = str(args.prev_green).strip().lower() in {"1", "true", "yes", "y"}
    result = decide(args.repo_root, changed, diff_text, prev_green)

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print("mode: " + result["mode"])
        print("reason: " + result["reason"])
        for s in result.get("skipped", []):
            print("skipped: %s（%s）" % (s["file"], s["reason"]))
        if result["filters"]:
            print("filters: " + " ".join(result["filters"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
