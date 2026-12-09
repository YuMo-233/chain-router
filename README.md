# chain_router

纯 Python 标准库实现的 OpenAI 兼容路由网关（无任何第三方依赖）。
多个上游供应商 + 多个模型组成「路由组」，客户端请求组名，网关按顺序试成员、
自动冷却坏成员、自动换人、自动重试，并把思考字段规范化后转发。

## 快速开始

```bash
python chain_router.py          # 默认 127.0.0.1:18800，首次启动会弹浏览器
python chain_router.py --port 18800 --no-browser
```

- 管理页：`http://127.0.0.1:18800/`
- OpenAI 兼容接口：`http://127.0.0.1:18800/v1/chat/completions`（用 `listen_key` 鉴权）
- Windows 可双击 `启动.bat` / `重启.bat`

## 配置

首次启动没有 `config.json` 时会自动生成一份示例（内容中性，照着改成你的上游即可）：

```json
{
  "listen_port": 18800,
  "listen_key": "sk-my-router",
  "providers": {
    "provider-a": {"base": "https://api.example-a.com/v1", "key": "", "label": "上游 A"},
    "local":      {"base": "http://127.0.0.1:8000/v1", "key": "", "label": "本机服务"}
  },
  "chains": {
    "demo": ["provider-a/model-x", "provider-b/model-y"]
  },
  "default_chain": "demo"
}
```

改完保存即可——配置文件支持热重载，不用重启。

**`config.json` 含真实密钥，已在 `.gitignore` 排除，不要提交。**

## 主要功能

- **路由组与换人**：一个组名背后是一条成员链，失败自动换下一个，支持别名（`gpt-4o` → 组名）
- **健康与冷却**：按错误类型（额度/限流/超时/断流…）冷却坏成员，恢复后自动回切
- **并发上限学习**：撞车后自动记住这家最多同时跑几个，存 `runtime/concurrency.json`
- **测速**：手动测速存 `runtime/speed.json`；平时没测过也会从真实流量自动算（样本不足时回落到快照并标注「旧数据」）
- **成员快照**：每个成员保留最近 50 条成功记录（含夹杂的失败详情），长期不用的模型也能恢复速度记忆；点成员名可看完整历史（分页）
- **思考字段规范化**：`<think>` 分离、DSML 残片清理、reasoning_content 收敛
- **运行日志页签**：终端里滚出来的字在网页上也能看（只存内存，重启清空）

## 目录结构

```
chain_router.py      入口（一行转发）
router/              全部实现
  state.py             全局态单点
  core.py              日志/组解析/错误识别/上游请求
  thinking.py          思考字段处理链
  health.py            冷却/并发/健康
  speed.py             测速
  members.py           成员快照
  config.py            配置加载/热重载/规范化
  server.py            HTTP Handler + 全部端点
  page.py              管理页（单文件 HTML+JS）
runtime/             运行产物（gitignore）：calls.jsonl / members.json /
                     speed.json / concurrency.json / backups/
tests/               冒烟测试（python -I tests/测试_xxx.py 或 node tests/测试_xxx.js）
docs/adr/            架构决策记录
CONTEXT.md           领域词汇表
开发文档.md           给后续接手者的项目说明书（读这页就能开工）
```

## 测试

```bash
python -I tests/测试_调用记录.py        # 每个文件独立可跑，全绿为过
node tests/测试_分页.js
```

详见 `开发文档.md` 第九节「冒烟测试要点」。
