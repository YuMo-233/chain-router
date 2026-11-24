# -*- coding: utf-8 -*-
"""
chain_router.py —— 路由组服务（单文件，纯 Python 标准库，无需安装任何东西）

做什么：
    配几个上游（地址 / 密钥 / 模型），再配几条"路由组"（按顺序排的模型）。
    对外是标准 OpenAI 接口，前面的模型用不了就自动往后换。

第一次运行：
    python chain_router.py      会生成 config.json，填好 base 和 key，再运行一次。

客户端：
    base_url = http://127.0.0.1:18800/v1
    api_key  = config.json 里的 listen_key
    model    = 组名（就是你起的名字，不加前缀；老的 combo:组名 也还认）

状态页：http://127.0.0.1:18800/     （能测链路、能拉供应商的模型清单）

看有哪些模型：  python chain_router.py --models

不想自动弹状态页：python chain_router.py --no-browser
    （双击 .bat / 命令行手敲时会自动打开；被脚本或测试拉起来时不打开——
      stdout 不是终端就算脚本，这条规则写在 server.want_open_browser 里）

设计要点（都是为"怪失败"和"日常好用"准备的）：
    1. 顺序回退，前一个失败才试下一个，不并发轰炸上游。
    2. 每个模型有健康记录：失败后进入冷却，冷却期内直接跳过，不会反复撞。
       429/额度 60s 起（×2 递增，封顶 1h）；401/403 300s 起；5xx/网络 15s 起。
    3. 冷却结束后只放一个请求去探活，成功后恢复正常，避免一窝蜂。
    4. 整组都在冷却 → 直接 503 + 还要等多久，不再空打上游。
    5. 200 也可能是假成功：body 里带 error、choices 空、正文空、
       正文是"余额不足/invalid api key/rate limit"这类短错误文案、返回 HTML —— 全部识别为失败。
    6. 反过来，思考型模型"只有思考没有正文"不算失败（以前会被冤枉冷却）。
       而且会把思考内容补成正文，客户端不至于看到一片空白。
    7. 改完 config.json 自动生效，不用重启——重启会丢掉所有"谁坏了"的记录。
    8. 组名打错、配置写错行、端口被占用，都给一句能看懂的话，不甩堆栈。
    9. 并发满了排队等，不当场拒绝；整组有总时长上限，不让客户端干等到断线。
   10. 响应头 x-router-used / x-router-tries 告诉你这次真正是谁答的。
   11. 页面改配置点保存就生效：正在出字的流一个字都不动（请求进来时就把
       当时的配置"冻"住，后续再改也影响不到它），下一个请求才用新的。
       停用是"按组"的：同一个模型在 A 组停用，B 组照样能用；置顶某个成员
       N 分钟只存在内存里，到期自动恢复，重启就忘。
   12. 冷却（冻结）能配：按错误类型设起始/封顶/倍数，也能给单个模型开小灶；
       还能设"连续失败几次才冷却"和"成功一次降一级还是直接清零"。
   13. 能给模型测速：点一下发一个只要几十 token 的小请求，量出「整轮总耗时 ÷
       输出 token 数」（等首字的时间也算），读数存在 speed.json，排序时有个依据。
"""

# 单文件已按功能拆分为 router/ 包：state/core/thinking/health/speed/
# config/page/server。本文件只保留启动入口，用法不变：
#   python chain_router.py [--models [关键词]]
#
# 可选依赖装在独立目录（Windows 下 C:\pylibs，避免第三方包的长路径与污染），
# 这里补进 sys.path；没装就当没这个目录，OpenAI 路径照样能用。
import os as _os
import sys as _sys

_EXTRA_LIBS = (r"C:\pylibs" if _os.name == "nt"
               else _os.path.expanduser("~/.pylibs"))
if _os.path.isdir(_EXTRA_LIBS) and _EXTRA_LIBS not in _sys.path:
    _sys.path.insert(0, _EXTRA_LIBS)

from router.server import main

if __name__ == "__main__":
    main()
