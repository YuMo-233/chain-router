# Chain Router

**上游模型限流、超时，或者回答到一半断了？Chain Router 自动重试或切到备用模型。**

客户端只配一个地址和一个组名，背后可以接多个供应商。断流满足接手条件时，备用模型能从已发出的正文接着写。

![Chain Router 将请求从出现临时故障的首选模型切换到备用模型](docs/images/chain-router.svg)

<p align="center">
  <img src="docs/images/badges.svg" width="430" alt="Python · OpenAI 兼容 API · 可选 Anthropic Messages">
  <a href="LICENSE"><img src="docs/images/mit.svg" width="120" alt="MIT 许可证"></a>
</p>

<p align="center">
  <a href="#快速开始">快速开始</a> ·
  <a href="#管理界面">界面</a> ·
  <a href="#主要功能">功能</a> ·
  <a href="#配置">配置</a> ·
  <a href="开发文档.md">开发文档</a>
</p>

## 快速开始

OpenAI 兼容入口使用 Python 标准库。下载仓库后，用下面的命令启动。

```bash
python chain_router.py
```

1. 首次运行会生成 `config.json` 和随机的接口口令。填好供应商的 `base`、`key` 和路由组里的模型名，再运行一次。
2. 打开管理页 `http://127.0.0.1:18800/`。Windows 也可以双击 [启动.bat](启动.bat)，命令行可加 `--no-browser` 跳过打开浏览器。
3. 客户端按下表填写。客户端的模型名填**路由组名**，例如 `demo`，切换上游时客户端配置可以继续用。

| 客户端设置 | 填写内容 |
| --- | --- |
| OpenAI 兼容 Base URL | `http://127.0.0.1:18800/v1` |
| API Key | `config.json` 里的 `listen_key` |
| 模型名 | 路由组名或别名，例如 `demo` |

<details>
<summary>使用 Anthropic Messages</summary>

```bash
python -m pip install "any-llm-sdk[anthropic,openai]"
```

用同一个 Python 环境启动网关。Anthropic 客户端的 Base URL 填 `http://127.0.0.1:18800`，请求会走 `/v1/messages`。若**上游供应商**使用 Anthropic 协议，在对应供应商的配置中加 `"protocol": "anthropic"`。

</details>

## 管理界面

![Chain Router 实际管理页，展示两个路由组、成员状态和成功调用数，全部使用演示数据](docs/images/dashboard.webp)

在页面里拖动成员调整优先级，按组停用或临时置顶模型，也能发测试请求、测速和查调用记录。截图由本地网关搭配假上游生成。

## 主要功能

| 功能 | 网关会做什么 |
| --- | --- |
| 🔀 路由与回切 | 把多个供应商的模型排成一条链。按健康状态重试、冷却和切换，优先成员恢复后可以回切。 |
| ⚡ 流式接手 | 遇到临时断流时，可保留已发正文并交给下一个成员接续。残缺的工具调用留在网关内，已经交付的工具调用受重放保护。 |
| 🚦 并发与测速 | 自动学习成员的并发上限，记录手动测速和真实调用的速度。 |
| 💭 思考字段 | 识别 `<think>` 等标签，清理 DSML 残片，统一思考字段。 |
| 🔎 调用记录与取证 | 查看成员尝试明细和历史。可按 `x-router-request-id` 对照断流事件，取证文件只保存元数据和分片指纹。 |

## 配置

下面定义了一个 `demo` 路由组，先尝试上游 A，再尝试上游 B。把示例地址、密钥和模型名替换成你自己的值。

```json
{
  "listen_port": 18800,
  "listen_key": "替换为你的接口口令",
  "providers": {
    "provider-a": {"base": "https://api.example-a.com/v1", "key": "", "label": "上游 A"},
    "provider-b": {"base": "https://api.example-b.com/v1", "key": "", "label": "上游 B"}
  },
  "chains": {
    "demo": ["provider-a/model-x", "provider-b/model-y"]
  },
  "default_chain": "demo"
}
```

> **密钥与配置**　`config.json` 含密钥，由 `.gitignore` 排除。供应商和路由配置保存后会热重载，改监听端口要重启服务。Windows 可用 [重启.bat](重启.bat)。

## 开发与测试

- [`chain_router.py`](chain_router.py) 是启动入口，[`router/`](router/) 包含网关和管理页。
- [`tests/`](tests/) 包含各自独立运行的回归脚本，`runtime/` 保存本地运行记录。
- [开发文档](开发文档.md) · [项目词汇](CONTEXT.md) · [架构决策](docs/adr/)

```bash
python -I tests/测试_断流接手.py
node tests/测试_分页.js
```

## 许可证

Chain Router 使用 [MIT 许可证](LICENSE)。管理页随附的 SortableJS 保留其[原始许可证](router/vendor/SortableJS.LICENSE.txt)。
