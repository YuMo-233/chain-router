"""首字口径的单元测试：首字等待＝第一个「真正发给客户端」的字节。

上轮把速度改成折算口径后，首字记的是第一段正文的时间，推理模型先流思考、后出
正文，等于给每个推理模型凭空加十几秒等待，成员间的折算速度差距被抹平。现在
首字改成：思考会下发时谁先到算谁，思考不下发时只认正文。

钉四条：
1. 思考先到、正文后到 → ttft 取思考那段的时间
2. 只有正文没有思考 → ttft 取正文时间
3. drop_thinking = True → 只认正文时间
4. ttft_c 记的是正文时间，与 ttft 不同（真实请求靠 Handler.sample_speed 落盘）

纯单测：判据集中在 speed.first_visible_ttft 这个纯函数上，不起 HTTP 服务、
不连任何上游。跑法：python -I tests/测试_首字口径.py
"""
import io
import os
import sys
import types

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from router import speed, state                                   # noqa: E402
from router.server import Handler                                 # noqa: E402

fails = []


def check(label, cond, extra=""):
    print(("ok   " if cond else "FAIL ") + label + (("  " + str(extra)) if extra else ""),
          flush=True)
    if not cond:
        fails.append(label)


state.CONFIG.clear()
state.CONFIG.update({"chains": {}, "providers": {}, "drop_thinking": False})
check("默认 drop_thinking=False，思考会下发", speed.thinking_forwardable() is True)

fv = speed.first_visible_ttft

print("---- 1. 思考先到、正文后到：取思考 ----")
check("思考 0.4s、正文 3.0s → 0.4", fv(3.0, 0.4, True) == 0.4, fv(3.0, 0.4, True))
check("正文在前、思考更晚 → 仍取正文（先到原则）", fv(0.5, 3.0, True) == 0.5, fv(0.5, 3.0, True))
check("两段同时到 → 同值", fv(0.8, 0.8, True) == 0.8, fv(0.8, 0.8, True))

print("---- 2. 只有正文没有思考：取正文 ----")
check("只有正文 3.0 → 3.0", fv(3.0, 0.0, True) == 3.0, fv(3.0, 0.0, True))
check("思考缺失当 0（None 也认）", fv(3.0, None, True) == 3.0, fv(3.0, None, True))
check("整轮只有思考、没正文 → 取思考", fv(0.0, 0.6, True) == 0.6, fv(0.0, 0.6, True))
check("两段都没量到 → 0.0（非流式同口径）", fv(0.0, 0.0, True) == 0.0, fv(0.0, 0.0, True))

print("---- 3. drop_thinking=True：只认正文 ----")
check("思考不下发时，思考先到也不采信", fv(3.0, 0.4, False) == 3.0, fv(3.0, 0.4, False))
state.CONFIG["drop_thinking"] = True
check("thinking_forwardable() 跟着关掉", speed.thinking_forwardable() is False)
check("走真开关：思考 0.4s、正文 3.0s → 3.0",
      fv(3.0, 0.4, speed.thinking_forwardable()) == 3.0)
check("走真开关：整轮只有思考 → 首字没量到 0",
      fv(0.0, 0.6, speed.thinking_forwardable()) == 0.0)
state.CONFIG["drop_thinking"] = False

print("---- 4. ttft_c 记正文首字，与 ttft 不同 ----")
# 真实请求里服务端就是这么一调用：ttft 用首字口径，ttft_c 单独记正文首字
fake = types.SimpleNamespace()
Handler.sample_speed(fake, "m/model", 100, 1000, False,
                    ttft=fv(3.0, 0.4, True), ttft_c=3.0)
check("ttft 取思考 0.4s", getattr(fake, "last_ttft", None) == 0.4,
      getattr(fake, "last_ttft", None))
check("ttft_c 记正文 3.0s，两者不同", getattr(fake, "last_ttft_c", None) == 3.0,
      getattr(fake, "last_ttft_c", None))
check("两者确实不等（就是这一轮要分开记的意义）",
      getattr(fake, "last_ttft", 0) != getattr(fake, "last_ttft_c", 0))
# 只出正文时：两者同值，落盘也不会打架
fake2 = types.SimpleNamespace()
Handler.sample_speed(fake2, "m/model", 100, 1000, False,
                    ttft=fv(3.0, 0.0, True), ttft_c=3.0)
check("只出正文：ttft 与 ttft_c 同值",
      getattr(fake2, "last_ttft", 0) == getattr(fake2, "last_ttft_c", 0) == 3.0)
# 思考不下发时：ttft 也等于正文，ttft_c 同步
fake3 = types.SimpleNamespace()
Handler.sample_speed(fake3, "m/model", 100, 1000, False,
                    ttft=fv(3.0, 0.4, False), ttft_c=3.0)
check("思考不下发：ttft 退回正文，与 ttft_c 同值",
      getattr(fake3, "last_ttft", 0) == getattr(fake3, "last_ttft_c", 0) == 3.0)
# 非流式：ttft 传 0（保留现有行为，不写 ttft 字段）
fake4 = types.SimpleNamespace()
Handler.sample_speed(fake4, "m/model", 100, 1000, False)
check("非流式 ttft/ttft_c 都落 0",
      getattr(fake4, "last_ttft", 0) == 0.0 and getattr(fake4, "last_ttft_c", 0) == 0.0)

print("---- 落地行：ttft_c 只在 >0 时写 ----")
# 行构造是 Handler 里的那段：>0 才写，跟 ttft 一个口径
def row_fields(h):
    out = {}
    if getattr(h, "last_ttft", 0):
        out["ttft"] = int(h.last_ttft * 1000)
    if getattr(h, "last_ttft_c", 0):
        out["ttft_c"] = int(h.last_ttft_c * 1000)
    return out


fake5 = types.SimpleNamespace(last_ttft=0.4, last_ttft_c=3.0)
r = row_fields(fake5)
check("行里 ttft=400、ttft_c=3000",
      r.get("ttft") == 400 and r.get("ttft_c") == 3000, r)
fake6 = types.SimpleNamespace(last_ttft=0.0, last_ttft_c=0.0)
check("非流式行里两个字段都不写", row_fields(fake6) == {}, row_fields(fake6))

print()
if fails:
    print("失败 %d 项：%s" % (len(fails), "、".join(fails)))
    sys.exit(1)
print("首字口径全部通过")
