# Chain Router 项目规则

> 这个项目的**规矩**：命名怎么叫、改完怎么做、避哪些坑。
> 词对不上查 [CONTEXT.md](CONTEXT.md)，功能怎么用查 [README.md](README.md)，架构取舍查 [docs/adr/](docs/adr/)。

## 一、命名规范

**代码标识符**
- 模块、函数、变量一律 `snake_case`；模块名用单数（`thinking.py`，不用 `thinkings.py`）。
- 模块内部私有的东西加 `_` 前缀（`_load`、`_drop_think_blocks`）。
- **同一个概念只用同一个词**。思考相关标识符统一 `thinking_` 前缀（`thinking_text`、`thinking_forwardable`）；存量 `think_*` 旧名（`think_delta`、`think_frame_bytes`）是历史遗留，读到时以 `thinking_` 为准，新代码不再起 `think_*`。
- 配置键和已落盘字段**不随意改名**：改了必须带迁移兼容，否则用户的 `config.json` 会失效。

**文档术语**
- 一律对齐 [CONTEXT.md](CONTEXT.md) 词汇表。「路由组/成员/尝试/等位/换人接手」各有专指，别用「渠道、节点、重试」混着叫。
- 同一个词在文档、页面、日志里保持同一个说法；引入新词先在 CONTEXT.md 登记。

**配置键**
- `snake_case`，语义化，避免缩写（`hold_tool_calls` 不写 `htc`）。
- 语义变化就加新键 + 迁移，不覆盖旧键（参考 `config_from_ui` / `migrate_*_keys`）。

## 二、项目铁律（用户偏好）

- 不做、不报网络安全类问题（注入、鉴权绕过等一律不碰）。
- **改动前先读真实代码**，不凭印象改；大改前和用户对齐范围，别自作主张扩大。
- 挑刺用内置 `general-purpose` 子代理并行（逻辑/UX/UI 三方向），P1/P2/P3 带**行号或实测证据**，不许凭感觉。
- 验证优先 DOM 断言（playwright），用户不喜欢截图验证。
- 大量临时文件用 Python 直接删（`os.remove`/`shutil.rmtree`），不用回收站。

## 三、改动后必须做的事（惯例清单）

回归文件统一放在 `tests/`，命名 `测试_主题.py` 或 `测试_主题.js`。每个文件能在仓库根目录独立运行，失败返回非零退出码。起测试网关用临时配置、本地假上游、`--no-browser`。

1. `python3.11 -m py_compile chain_router.py router/*.py`
2. 抽出内嵌 JS 检查：正则 `<script>\n(.*?)</script>` 存临时文件跑 `node --check`
3. `/tmp` 下复制一份起实例 + 假上游冒烟（端口 18700+ 冷门），**测完用 Python 脚本 `os.kill` + `shutil.rmtree` 清理**。坑：`pkill -f` 的匹配串若出现在自己命令行里会杀掉自己的 shell——用 `[c]hain_router` 括号技巧，或把清理逻辑写进 .py 文件再执行。
4. 交付物：`chain_router.py` + `router/` 包 + `启动.bat`/`重启.bat`（不含 `__pycache__`、`runtime/`）
5. git 提交，**提交信息 ≤10 个汉字**
6. **重启服务用 `重启.bat`**（杀进程 + 起进程写在同一个脚本里）：只杀不起会让端口空着、客户端全报错，边界情况可能连着起两个实例抢同一端口。改完不重启，补丁等于没写。脚本/隐藏启动加 `--no-browser`，否则每重启弹一个标签页。

## 四、已知坑（都真实栽过）

- **`http.client` 读超时后连接即废**：再读必抛 `OSError cannot read from timed out object`，流式读超时没有「再等等」的余地，直接按断流收尾。
- `/_config` 保存带 `_version` 冲突检测：脚本直调接口必须先 GET 拿 version 再带回。
- 密钥掩码回传：保存时值 == 掩码 → 视为没改动，沿用旧值（`config_from_ui` 里有 warn）。
- `Health.settle` 的 `manual=True`：手动测试成功直接解冻；失败且在冷却 → 不覆盖原冷却原因。
- `cooldown` 表是「每错误类型 `{base,max,mult}`」扁平结构，不要写嵌套变体。
- 后台标签页定时器被钳到分钟级：有 `visibilitychange` 兜底。
- **子模块用具名依赖时必须显式导入**，别指望 `from .x import *` 传递。`router/speed.py` 用了 `thinking_text` 却只写了 `from .state import *` + `from .core import *`，而 thinking 模块又反过来依赖 core——星号导入链是单向的，`speed` 从来拿不到 `thinking_text`，测速一点就 NameError。全包靠 `python -c "import router.server"` 查不出来（只有真跑测速那一行才炸）：要么显式 `from .thinking import thinking_text`，要么加一条冒烟用例真调一次测速。
- **`import anthropic` 要 7～8 秒，且算进整组时限**：`upstream()` 里那句 `from anthropic._constants import ANTHROPIC_API_VERSION` 一执行就把 pydantic/httpx 整串拉起来，实测 7.64 秒。放在请求路径会让配了 `protocol="anthropic"` 的组第一次请求整组预算被网关自己的 import 吃光，报「整组时间不够读完这个成员的返回」。已改成 `main()` 里 `serve_forever()` 前预热一次。

## 五、冒烟测试要点（回归清单）

跑法见 [README.md](README.md)「开发与测试」：`python -I -X utf8 tests/_run_all.py`，末尾加关键词挑选，`--lang python|js` 只跑一种，详细输出在 `runtime/_run_all.log`。

- 流式：普通回归 / `<think>` 分离（跨帧截断）/ 纯思考补正文 / [DONE] 无 finish 时冲尾巴 / 截断错误帧成对
- 非流式：EMBED 分离 / THINK_ONLY / reasoning 规范化
- 思考单选：reasoning_content 默认 / reasoning 单选互换（含只带对方字段的改名）/ 双字段并存剥对方 / 绝不双发
- drop_thinking：开=思考帧全消+fill 也拦+纯思考流按换人报错 / 关=fill 正常补
- 工具轮豁免：带 tools 时 assistant 思考字段收敛保留、reasoning_details 保留、私货照剥；无 tools 全剥
- 历史标签清洗：开头连续 `<think>` 块剥净（含未闭合整条清空、`</think>` 开头一刀切）、**中间标签字面量不动**、user 消息也洗
- 标签家族 `<analysis>`：闭合分离（含 analysis+compress 复现 14K 泄漏事故）、未闭合整段进思考、只有闭合标签一刀切、大小写不敏感、流式跨帧 `<ana`/`lysis>`/`</analysis>` 扣留与分离（`tests/测试_思考标签.py` 21 项）
- 反向合并：开=非流式闭合包裹/流式首帧 `<think>`+正文帧前 `</think>`+纯思考流末补闭合/内嵌标签拆了再包/drop 优先；关=单选回归
- 历史回传开关：开=无 tools 思考收敛回传 / 关=仅 tools 豁免
- 设置页：/_config 下发新键、保存持久化、请求侧即时生效；/v1/messages、/v1/responses 显式 501
- 健康：手动测试放行冷却、测通解除、失败不覆盖原因、改名迁移
- 测速：半截样本 cut 标记、空流不记失败、中位数、SLOTS 占用、**折算成「输出 200 token 的平均速度」（首字算在里面）**、真实样本样板 7.3/32.5/238.9/107.7、首字主导（ttft≈ms）、`tok=1` 退回老口径、`tok=0`/`ms=0`/坏数/`ttft>ms`/`ttft` 缺失、旧 speed.json 只换算一次（`tests/测试_折算速度.py` 30 项）
- 成员快照：上限 50 条滚动（塞 60 剩 50、留下的必须是最新 50 条且顺序不反）、落盘读回一致、首次启动从 `calls.jsonl` 回填 50 条、改名迁移、长期不用仍能出读数且标「N 天前」（`tests/测试_成员快照.py` 31 项）
- 自动测速：样本 <3 次不出读数、**先取平均再折算**（avg_tok/avg_ms/avg_ttft，缺 ttft 按 0）、`AUTO_MIN_TOK=32` 边界（31 不收 / 32 收）、老口径 `raw_tps` 与平均 `ttft` 一起返回、快照回落窗口 12 条并标 stale（"输出"=completion 侧，不含输入）、样本不足回落时最多取 12 条、usage 优先/无则 est、截断与无 tok 的轮不计入、调用记录落盘与重启读回（`tests/测试_调用记录.py` 21 项）；流式请求的 `calls.jsonl` 行带正的 `ttft`（`tests/测试_调用记录端到端.py` 15 项）
- 最近调用分页：页码钳位、每页条数切换、全部模式、时间显示（今天/非今天）（`node tests/测试_分页.js`，从 page.py 里抠真函数跑，39 项，含尝试明细展开与 logMeta）
- 内部换人明细：假上游先 429 再 504 再成功 → 记录只有一行、3 条明细、类别对、重启后还在（`tests/测试_尝试明细.py` 16 项）
- 并发上限（忙≠坏）：撞车降档不记错、单飞限流未认输时只避让（硬冷却未到期则保持原状）、连续报忙认输、成功逐级放宽、到顶丢弃、手填优先且不被改、重启读回、坏文件不崩、全组饱和判定、**组并发汇总只做显示**（未停用成员 cap/inflight 相加、有人不限则 unlimited、停用不计、空组 0/False/0、老行缺 concur 按不限）（`tests/测试_并发上限.py` 34 项）；真实两路撞车 → 第二路换人成功、A 不被误伤、记录有「并发已满」明细（`tests/测试_并发上限端到端.py` 6 项）
- 额度墙四倍退避：单飞忙避让不清 `fails`，硬冷却未到期时不被忙避让截短；额度失败夹着报忙仍按配置退避（20s→80s→320s→1280s→5120s→10800s 封顶）（`tests/测试_额度墙四倍退避.py`）
- 错误口径（太挤≠没钱）：免费池 429 认得成 transient、quota exceeded for rpm 限流优先、**裸 429 / 空包默认 transient（2026-11-28）**、402/insufficient_quota/insufficient balance 仍是 quota、混合成因降级成 503+server_error+Retry-After 且响应体不含 `insufficient_quota`、长冷却死成员不投票、全组异口同声才照实说、避让 vs 冷却两种 avoid 标记（`tests/测试_错误口径.py` 70 项）
- 抖动降权（不稳定≠坏）：抖一下不记失败只降权、真故障照旧冷却、成功洗掉降权、抖过的排到队尾且保持稳定顺序、`demote_seconds=0` 退回老行为、retry_policy 边界与五种回头情形、端到端「抖一下→等 5 秒→回头成功」、混合组只重试能救的、全组没钱不白等（`tests/测试_抖动降权.py` 34 项）
- 久未跑通不再算抖动（2026-12-11）：无成功记录 / 距上次跑通超 1 小时的成员，`transient` 照常记账且第 2 次就按曲线冷却（15s→30s），刚跑通过的连抖 5 次仍 `fails=0` 只降权，探针跑通即回血（`tests/测试_久未跑通冷却.py` 16 项）
- 反复软失败升级（2026-12-13）：软故障分支加连续计数 `soft_streak`（窗口 `soft_streak_window` 秒内累计，成功清零），攒到 `soft_fail_streak`（默认 3）次就不再 return、照真失败记账冷却；真·单次抖动仍只降权不冷却，硬故障类别与退避曲线不动（`tests/测试_软失败升级冷却.py` 21 项）
- 等健康成员解冻（2026-12-12）：组里有个 `fails=0` 且十秒内解冻的成员时，`fails>0` 或从未跑通的成员**不再被见缝就钻**——让位一拍等它（`fired==0` + `defer_budget=HEALTHY_WAIT` 两道刹车），明细写「先不占」；判据 7 项 + 端到端 8 项（`tests/测试_等健康成员解冻.py` 15 项）
- 慢成员耐心（慢≠坏）：耐心值五种写法解析、同一个慢模型给了耐心就通/没给就被掐、`chain_timeout=0` 允许、保险丝到点收手且不记成员失败、没被敲的成员不背失败（`tests/测试_慢成员耐心.py` 15 项）
- 每次请求的用量：非流式三件套落盘、**流式流末帧 usage 也要捞到**、上游没报就字段全空（`None` 不是 0）、失败行无用量、老记录只有输出、`est` 估算标记（`tests/测试_用量记录.py` 29 项）
- token 列展示：千分位、`tin/tout/ttot` 三种来源取值、空格子三种原因、`≈` 估算、合计加粗，外加**降权黄灯接棒避让、不闪回未测试**（`node tests/测试_用量展示.js` 30 项）
- 测速徽标（没有数字就别画数字）：手动/自动合成**一格**（真实采样优先；采样是快照回落的旧账而手动更新时间则选手动）、悬停含来源/折算/整轮、半截记录不拼「整轮 NaN 秒」、err/weak/空对象、坏 tps 不画数字、档位分界（`node tests/测试_测速徽标.js` 63 项）；**组卡头并发徽标**「并发 x/y」/「并发 x/不限」、全组跑满 `tag warn`、悬停逐成员列 inf/cap 并声明不是组级限流、停用/空组/未知组不炸（同文件）；读盘校验只留三件齐全的记录、空壳里确实没有 tps（`tests/测试_测速坏数据.py` 20 项）
- 回头重扫上限（10 轮 / 180 秒）：`retry_policy` 与 `normalize` 同一把尺子、`config_from_ui` 报错文案里的数字、**页面 JS 校验数字必须与 `health.RETRY_*_MAX` 一致**、170 秒解冻现在会等而 60 秒上限时不等、deadline 与硬故障闸门仍在（`tests/测试_回头上限.py` 27 项）
- 自动弹状态页：`--no-browser` / 环境变量 / stdout 非终端三种判据、启动处那行 if 真接了判据、**所有测试的 Popen 都必须带 `--no-browser`**（`tests/测试_不弹浏览器.py` 12 项）
- 断线后收手：`client_gone()` 的 connected / 有流水线数据 / 已断开三态、回退循环与两处等待都接线、ClientGone 只 release 不 settle（`tests/测试_客户端断开.py` 8 项）
- 「高级」面板折叠：`advOpenAttr()` 默认收起 / 展开带 `open` / 再收回（同 `tests/测试_用量展示.js`）；轮询重绘不再折（toggle 捕获监听）
- developer 角色降级（2026-12-12）：出口只把 developer 改成 system，内容/顺序/条数不动、原 body 不被就地改、缺 messages 不炸、anthropic 路不改写（`tests/测试_角色改写.py` 12 项）
- UI：密钥三态全流程、下拉滚动/键盘不关、5 秒刷新 busy 恢复、toast 溢出、errbtn 新错误/清除、冷却徽标格式

## 六、候选方向（没人拍板，别擅自做）

- 无标签思考的启发式识别（模型把思考裸写成正文、无 `<think>` 标签）——误判风险大，暂不做。
- 各家「关闭思考」参数映射透传（Qwen `enable_thinking:false` / GLM·Kimi·DeepSeek `thinking:{type:"disabled"}` / Gemini `thinkingBudget:0` / OpenAI `reasoning_effort`）——有「不可关闭」模型拒绝表，等真撞上再做。
- 测速与真实流量互斥目前只是静态文案，没做真正的互斥。
- 估算 `est_tokens` 公式（CJK 1 字 1 token / 拉丁 4 字符）可再校准。

> 注：LiteLLM 式「思考包进正文标签」反向合并**已做**（`merge_reasoning_content` 开关，默认关）。

## 七、待修备忘（P3，核实属实未修）

四路子代理 + CC 会话挑刺（2026-11-19），P1/P2 共 15 条已修，以下 P3 核实属实待择机处理：

1. `_drop_think_blocks` 剥完开头块后残留的 `</think>` 不一刀切（与 docstring 矛盾），thinking.py:156——修法：闭合检查移出 `if not dropped`
2. core.py STATS 计数无锁（`+=` 非原子，并发丢计数），core.py:36-40——挪进 `with LOG_LOCK`
3. server.py:1172 settle 漏传 `cfg=self.cfg`（热重载后冷却曲线用新配置，破坏请求级冻结语义）
4. fetch_models 的 HTTPError 不 `e.close()`，漏 socket
5. `/_state` untested 统计跨组成员重复计数（list 没去重，照 cooling 的 set 改）
6. drain_body 把连接超时降到 5s 后不恢复（keep-alive 后续请求读超时被永久压低）
7. SPEED_GATE 死全局（互斥实际靠 SPEED_LOCK+SPEED_BUSY）——删掉
8. cooldown_by_member 标量分支不拦负数/零（config.py:307）
9. 供应商名/组名 strip 后重名静默覆盖（`provs[name]=item` 无重名告警，对照 `_fold` 有）
10. 前端冷却校验漏 missing/request 两类且阈值口径与后端不一致（page.py:1462）
11. livedot 变红后永不恢复绿（loadState 成功分支没重置）
12. eye 看密钥明文期间 5 秒刷新永久停摆（keying 判定命中只读展示框）——加 `data-peek` 排除
13. 提示类 toast（`kind=bad` 但非错误）被记成顶栏「上次错误」——toast 加 `record` 参数
14. 测速文案「数 20 个数」与默认 32 矛盾；「冻结/冷却」术语混用；三处 checkbox 模板多拼引号；seg 点击整页 render 丢键盘焦点；mdropCurrent/num 死代码
15. 文档漂移已随本轮修复：`chat/try_stream/try_plain` 在 server.py 不在 core.py（架构表已更正）

> CC 弱模型会话路线已废弃（幻觉率高），后续挑刺只用内置 `general-purpose` 子代理。
> 冒烟基建：`mock_upstream.py`（形状分派按**去前缀短名** thinkonly/embedded/sametrim/twothink——路由转发 model 是去前缀成员名，不是组名也不是全名）+ `test_modes3.py`（23 项）。
