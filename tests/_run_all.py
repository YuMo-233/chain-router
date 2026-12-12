"""统一运行 Python 和管理页的回归脚本。"""

import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time


ROOT = Path(__file__).resolve().parents[1]
LOG = ROOT / "runtime" / "_run_all.log"
LANGUAGES = {"python": ".py", "js": ".js"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("filters", nargs="*", metavar="关键词", help="只运行文件名包含任一关键词的测试")
    parser.add_argument("--lang", choices=LANGUAGES, help="只运行一种语言的测试")
    args = parser.parse_args()
    suffixes = (LANGUAGES[args.lang],) if args.lang else LANGUAGES.values()
    files = sorted(path for path in (ROOT / "tests").glob("测试_*")
                   if path.is_file() and path.suffix in suffixes
                   and (not args.filters or any(word in path.name for word in args.filters)))
    if not files:
        parser.error("没有匹配的测试文件")

    commands = {".py": [sys.executable, "-I", "-X", "utf8"]}
    if any(path.suffix == ".js" for path in files):
        node = shutil.which("node")
        if not node:
            parser.error("运行管理页测试需要 Node.js。可用 --lang python 单独运行后端测试。")
        commands[".js"] = [node]
    try:
        limit = int(os.environ.get("PER_TEST_TIMEOUT", "240"))
        if limit <= 0:
            raise ValueError
    except ValueError:
        parser.error("PER_TEST_TIMEOUT 应为正整数秒数")

    LOG.parent.mkdir(exist_ok=True)
    failed = []
    with LOG.open("w", encoding="utf-8", newline="\n") as log:
        def say(message):
            print(message, flush=True)
            print(message, file=log, flush=True)

        for index, path in enumerate(files, 1):
            started = time.monotonic()
            try:
                result = subprocess.run([*commands[path.suffix], str(path)], cwd=ROOT,
                                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=limit)
                status = f"FAIL ({result.returncode})" if result.returncode else "PASS"
                output = result.stdout
            except subprocess.TimeoutExpired as exc:
                status = f"FAIL (TIMEOUT {limit}s)"
                output = exc.output or b""
            if status != "PASS":
                failed.append(path.name)
            say(f"[{index:02}/{len(files):02}] {status} {path.name} ({time.monotonic() - started:.1f}s)")
            print(output.decode("utf-8", errors="replace"), file=log, flush=True)

        say(f"\nTOTAL {len(files)}  PASS {len(files) - len(failed)}  FAIL {len(failed)}")
        for name in failed:
            say(f"  FAIL {name}")
        print(f"详细输出见 {LOG}", flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
