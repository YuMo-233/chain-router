"""冒烟：客户端掐断后，等待间隙要立刻停手，别再后台敲上游改健康状态。

以前断线只能在 write() 时暴露。全挂后「等几秒回头」是纯 sleep，
agent 把连接掐了，服务还按 retry_rounds 一轮轮重试——页面就看到
几个模型在「避让 / 未测试」之间自己跳。

跑法：python -I 测试_客户端断开.py
"""
import io
import os
import socket
import sys

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from router.server import Handler          # noqa: E402

fails = []


def check(label, cond, extra=""):
    print(("ok   " if cond else "FAIL ") + label + (("  " + str(extra)) if extra else ""),
          flush=True)
    if not cond:
        fails.append(label)


class Fake(object):
    def __init__(self, conn):
        self.connection = conn


print("---- MSG_PEEK 判据 ----")
a, b = socket.socketpair()
check("两端都开着 → 没走", Handler.client_gone(Fake(a)) is False)
b.sendall(b"X")
check("对面还有数据（流水线请求）→ 没走", Handler.client_gone(Fake(a)) is False)
a.recv(1)
b.close()
check("对面已关 → 走了", Handler.client_gone(Fake(a)) is True)
a.close()

print("---- 三段等待都要接上判据 ----")
src = open(os.path.join(ROOT, "router", "server.py"), encoding="utf-8").read()
n = src.count("self.client_gone(")   # 带参数的调用也要算进来
check("回退循环 + 两处等待都查了客户端", n >= 3, "调用数 %d" % n)
for word in ("客户端在回退过程中断开", "客户端在等待成员恢复时断开", "原地重试等待时客户端断开"):
    check("有明确断开原因：" + word, word in src)

print("---- ClientGone 不能被当成成员失败记账 ----")
# 主循环里 catch 到 ClientGone 只 raise，不能落进 settle/hold；也不能在这里
# release——探针由 finally 统一松开，这里再 release 一次会和 finally 叠着把
# inflight 扣两次（等于借走别的并发请求的名额）。这里直接看代码结构，
# 防止以后有人「顺手」改成 settle 或补一句 release。
i = src.find("log(\"客户端断开，%s 的结果未知\"")
i = src.rfind("except ClientGone:", 0, i)      # 主循环里离日志最近的那个 except
j = src.find("except Exception as e:", src.find("log(\"客户端断开，%s 的结果未知\"", i))
body = src[i:j] if 0 <= i < j else ""
check("断开分支在记账前抛出",
      0 <= i < j and "settle(" not in body and "hold(" not in body and "raise" in body)
check("断开分支不重复 release（交给 finally）",
      0 <= i < j and "HEALTH.release(member, tok)" not in body)

print(fails and ("\n%d 项失败" % len(fails)) or "\n全部通过")
sys.exit(1 if fails else 0)
