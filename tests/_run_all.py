import io
import os
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TDIR = os.path.join(ROOT, "tests")
LOG = os.path.join(ROOT, "runtime", "_run_all.log")
files = sorted(f for f in os.listdir(TDIR) if f.startswith("\u6d4b\u8bd5_") and f.endswith(".py"))
LIMIT = int(os.environ.get("PER_TEST_TIMEOUT", "240"))
logf = io.open(LOG, "w", encoding="utf-8", newline="\n")
results = []


def say(s):
    logf.write(s + "\n")
    logf.flush()
    sys.stdout.write(s.encode("utf-8", "replace").decode("ascii", "replace") + "\n")
    sys.stdout.flush()


for i, f in enumerate(files, 1):
    p = os.path.join(TDIR, f)
    t0 = time.time()
    try:
        r = subprocess.run([sys.executable, "-I", p], cwd=ROOT,
                           capture_output=True, timeout=LIMIT,
                           env=dict(os.environ, PYTHONIOENCODING="utf-8"))
        out = (r.stdout or b"").decode("utf-8", "replace")
        err = (r.stderr or b"").decode("utf-8", "replace")
        code = r.returncode
    except subprocess.TimeoutExpired:
        out, err, code = "", "TIMEOUT", -99
    dt = time.time() - t0
    ok = (code == 0)
    results.append((f, ok, code, dt))
    say("[%02d/%02d] %s %s (%.1fs)" % (i, len(files), "PASS" if ok else "FAIL", f, dt))
    logf.write("-------- stdout --------\n" + out + "\n")
    if err.strip():
        logf.write("-------- stderr --------\n" + err + "\n")
    logf.flush()

say("")
bad = [r for r in results if not r[1]]
say("TOTAL %d  PASS %d  FAIL %d" % (len(results), len(results) - len(bad), len(bad)))
for r in bad:
    say("  FAIL " + r[0] + "  code=" + str(r[2]))
badnames = [r[0] for r in bad]
logf.write("\nFAILED: " + "\n".join(badnames) + "\n")
logf.close()
sys.exit(1 if bad else 0)
