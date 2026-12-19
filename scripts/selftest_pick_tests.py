# -*- coding: utf-8 -*-
"""scripts/pick_tests.py 的自测。

跑法：python -I -X utf8 scripts/selftest_pick_tests.py
全部断言基于仓库当前真实文件推导，不写死具体测试清单；
只断言口径行为（skip / full / ui / filters 四种模式与它们的触发条件）。
"""
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PICK = os.path.join(HERE, "pick_tests.py")

PY = sys.executable


def run(changed, diff="", prev_green=False):
    """调用 pick_tests.py，返回 (mode, filters, reason)。"""
    with tempfile.NamedTemporaryFile("w", suffix=".patch", delete=False,
                                     encoding="utf-8") as fh:
        fh.write(diff)
        patch = fh.name
    try:
        argv = [PY, "-I", "-X", "utf8", PICK,
                "--repo-root", ROOT,
                "--diff-file", patch,
                "--prev-green", "1" if prev_green else "0",
                "--json"]
        for c in changed:
            argv += ["--changed-file", c]
        proc = subprocess.run(argv, capture_output=True, text=True,
                              encoding="utf-8", cwd=ROOT)
        if proc.returncode != 0:
            raise SystemExit("pick_tests.py 退出码 %s\n%s" % (proc.returncode, proc.stderr))
        import json
        data = json.loads(proc.stdout)
        return data["mode"], data["filters"], data["reason"]
    finally:
        os.unlink(patch)


VERSION_DIFF = (
    "diff --git a/router/server.py b/router/server.py\n"
    "--- a/router/server.py\n"
    "+++ b/router/server.py\n"
    "@@ -258 +258 @@\n"
    '-        server_version = "chain-router/1.2"\n'
    '+        server_version = "chain-router/1.3"\n'
)

REAL_DIFF = (
    "diff --git a/router/speed.py b/router/speed.py\n"
    "--- a/router/speed.py\n"
    "+++ b/router/speed.py\n"
    "@@ -1 +1 @@\n"
    "-_F = 1\n"
    "+_F = 2\n"
)

FAILS = []


def check(name, got, want_mode, want_filter_rule=None):
    mode, filters, reason = got
    ok = mode == want_mode
    detail = "mode=%s reason=%s" % (mode, reason)
    if want_filter_rule and not want_filter_rule(filters):
        ok = False
        detail += " | filters 不满足口径"
    print("%-58s %s" % (name, "PASS" if ok else "FAIL"))
    print("      " + detail)
    if not ok:
        FAILS.append(name)


def main():
    # 仓库真实文件先确认存在，避免用例跟着文件改名悄悄失效
    for path in ["router/page.py", "router/config.py", "router/core.py",
                 "router/speed.py", "chain_router.py", "tests/_run_all.py"]:
        if not os.path.exists(os.path.join(ROOT, path)):
            raise SystemExit("仓库缺少 %s，自测前提不成立" % path)

    # ① 只改文档 -> 不跑任何测试
    check("只改 README.md -> skip", run(["README.md"]), "skip")
    check("只改 AGENTS.md -> skip", run(["AGENTS.md"]), "skip")
    check("只改 docs/ 下文档 -> skip", run(["docs/随便一篇.md"]), "skip")

    # ② 只改版本号 + 上一轮同提交 CI 绿 -> 跳过
    check("版本号 diff + 上轮绿 -> skip",
          run(["router/server.py"], VERSION_DIFF, True), "skip")
    check("版本号 diff + 上轮未绿 -> full",
          run(["router/server.py"], VERSION_DIFF, False), "full")
    check("真实代码 diff + 上轮绿 -> 仍要跑",
          run(["router/speed.py"], REAL_DIFF, True), "filters")

    # ③ 只动 UI 层 -> 只跑页面/JS 相关
    check("只改 router/page.py -> ui", run(["router/page.py"]), "ui")
    check("文档 + page.py -> ui", run(["docs/a.md", "router/page.py"]), "ui")
    check("ui 模式 filters 含 JS 页面测试", run(["router/page.py"]), "ui",
          lambda f: "测试_分页" in f)

    # ④ 公共基础层 / 构建脚本 / 运行器 -> 无条件全量
    check("router/config.py -> full", run(["router/config.py"]), "full")
    check("router/core.py -> full", run(["router/core.py"]), "full")
    check("chain_router.py -> 有映射或全量", run(["chain_router.py"]), "filters")
    check("tests/_run_all.py -> full", run(["tests/_run_all.py"]), "full")
    check("requirements.txt -> full", run(["requirements.txt"]), "full")
    check("scripts/pick_tests.py -> full",
          run(["scripts/pick_tests.py"]), "full")
    check(".github/workflows/test.yml -> full",
          run([".github/workflows/test.yml"]), "full")

    # ⑤ 普通业务模块 -> 映射到对应测试
    check("router/speed.py -> filters", run(["router/speed.py"]), "filters")
    check("直接改某个测试 -> 只跑它",
          run(["tests/测试_子组嵌套.py"]), "filters",
          lambda f: f == ["测试_子组嵌套"])

    # 边界：改动清单为空 -> skip
    check("空改动 -> skip", run([]), "skip")

    print("")
    if FAILS:
        print("FAIL %d 项：%s" % (len(FAILS), ", ".join(FAILS)))
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
