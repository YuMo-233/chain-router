"""冒烟：自动弹状态页的判据——只在「用户亲手启动」时才弹。

以前只要 `open_browser` 没关就无条件开，于是跑一遍回归（会起 9 个实例）
可能弹七八个标签页。现在三道判据：

  1. `--no-browser` 或环境变量 `CHAIN_ROUTER_NO_BROWSER=1` → 不开；
  2. stdout 不是终端（被脚本/测试拉起）→ 不开；
  3. 上面都过了才看配置里的 `open_browser`。

顺带盯着**测试自己**：任何 `subprocess.Popen(... "chain_router.py")` 没带
`--no-browser` 就 FAIL——将来新写的测试忘了带，也不会再弹窗。

跑法：python -I tests/测试_不弹浏览器.py
"""
import glob
import io
import os
import re
import sys

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from router.server import want_open_browser          # noqa: E402

fails = []


def check(label, cond, extra=""):
    print(("ok   " if cond else "FAIL ") + label + (("  " + str(extra)) if extra else ""),
          flush=True)
    if not cond:
        fails.append(label)


ENV = "CHAIN_ROUTER_NO_BROWSER"
os.environ.pop(ENV, None)

print("---- 判据本身 ----")
check("手敲启动（有终端、没参数）→ 开", want_open_browser([], True) is True)
check("带 --no-browser → 不开", want_open_browser(["--no-browser"], True) is False)
check("stdout 不是终端（脚本/测试拉起）→ 不开", want_open_browser([], False) is False)
check("真实环境（-I 跑测试，stdout 是管道）→ 不开", want_open_browser([]) is False,
      sys.stdout.isatty())
os.environ[ENV] = "1"
check("环境变量也能关", want_open_browser([], True) is False)
os.environ.pop(ENV, None)
check("别的参数不干扰（--models 也照样按终端判）",
      want_open_browser(["--models"], True) is True)
check("参数顺序无关", want_open_browser(["-X", "utf8", "--no-browser"], True) is False)

print("---- 页面里那行 if 真的接了判据 ----")
src = open(os.path.join(ROOT, "router", "server.py"), encoding="utf-8").read()
m = re.search(r"if CONFIG\.get\(\"open_browser\"[^\n]*", src)
check("启动处同时看配置和判据",
      bool(m) and "want_browser" in m.group(0) and "open_browser" in m.group(0),
      m.group(0).strip() if m else "没找到")
check("判据有被调用", "want_browser = want_open_browser()" in src)

print("---- 测试自己别忘带 --no-browser ----")
bad = []
SELF = os.path.basename(__file__)      # 本文件里也写着这些字符串，别自己咬自己
test_files = sorted(glob.glob(os.path.join(ROOT, "tests", "测试_*.py")))
check("找到了测试文件", len(test_files) > 1)
for p in test_files:
    if os.path.basename(p) == SELF:
        continue
    text = open(p, encoding="utf-8").read()
    for line in text.splitlines():
        if "subprocess.Popen(" in line and "chain_router.py" in line:
            if "--no-browser" not in line:
                bad.append("%s: %s" % (p, line.strip()[:70]))
    # 参数跨行的情况：Popen 后紧跟的几行里找
    if "subprocess.Popen(" in text and '"chain_router.py"]' in text:
        bad.append("%s: 还有没带 --no-browser 的启动" % p)
check("所有会起服务的测试都带了 --no-browser", not bad, bad)

print("\n%d 项失败" % len(fails))
for f in fails:
    print("  FAIL", f)
sys.exit(1 if fails else 0)
