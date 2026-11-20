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
sys.path.insert(0, os.getcwd())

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
src = open(os.path.join("router", "server.py"), encoding="utf-8").read()
n = src.count("self.client_gone()")
check("回退循环 + 两处等待都查了客户端", n >= 3, "调用数 %d" % n)
for word in ("客户端在回退过程中断开", "客户端在等待成员空闲时断开", "客户端在回头等待时断开"):
    check("有明确断开原因：" + word, word in src)

print("---- ClientGone 不能被当成成员失败记账 ----")
# 主循环里 catch 到 ClientGone 只做 release + raise，不能落进 settle/hold。
# 这里直接看代码结构，防止以后有人「顺手」改成 settle。
i = src.find("except ClientGone:")
j = src.find("log(\"客户端断开，%s 的结果未知\"", i)
check("断开分支在记账前抛出",
      0 <= i < j and "HEALTH.release(member, tok)" in src[i:j] and "raise" in src[i:j])

print(fails and ("\n%d 项失败" % len(fails)) or "\n全部通过")
sys.exit(1 if fails else 0)
