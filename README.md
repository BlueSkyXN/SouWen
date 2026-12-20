# SouWen 搜文

**[English](README.en.md)** | 中文

> 给 AI Agent 用的免费搜索与抓取工具：`search` 与 `fetch` 两个动作，
> MCP 与 HTTP API 两个入口，一项看家本领——让免费源在 WARP、代理和无头浏览器下确实能用。

[![Python](https://img.shields.io/badge/python-≥3.10-blue)](https://www.python.org/)
[![License](https://img.shields.io/badge/license-GPLv3-blue)](LICENSE)
[![Version](https://img.shields.io/badge/version-3.0.0a6-orange)](https://github.com/BlueSkyXN/SouWen/releases/tag/v3.0.0a6)

**作者**: [@BlueSkyXN](https://github.com/BlueSkyXN) · **项目地址**: [github.com/BlueSkyXN/SouWen](https://github.com/BlueSkyXN/SouWen) · **协议**: [GPLv3](LICENSE)

> **声明：本项目仅供学习与技术研究使用。** 请勿用于违反法律法规或第三方服务条款的用途。
> 所有数据均来自各源的公开接口，SouWen 不代理任何需要凭据的内容。

---

## 目录

- [简介](#简介)
- [接入 MCP](#接入-mcp)
- [HTTP API](#http-api)
- [Python](#python)
- [安装与部署](#安装与部署)
- [配置](#配置)
- [源与体检](#源与体检)
- [架构](#架构)
- [License](#license)

---

## 简介

SouWen 只做两件事：

- **`search(query, domain, limit)`** —— 在一个领域里并发调用多个免费源，按规范化 URL
  去重合并，失败自动换下一批源。领域：`web`、`news`、`paper`、`patent`、`book`、
  `code`、`community`、`wiki`、`videos`。
- **`fetch(url, max_chars, start)`** —— 抓一个 URL 的正文（Markdown），长页用 `start`
  续读；站点处理器（arxiv 论文页）优先，之后是通用抓取，页面不可达时走 wayback 兜底。

背后是一套出口阶梯：`direct → impersonate（curl_cffi 指纹）→ proxy（WARP / 用户代理）→
browser（Playwright Chromium）`。免费源最常见的死法是被数据中心 IP 拦截——阶梯在单次
请求内自动升级出口，进程内记住每个主机最近可用的级别。未装 Chromium 或未配置代理时，
对应级别自动跳过。

<!-- BEGIN AUTO: SOURCE METRICS -->
- **39 个内置 Provider v2 package**，共 **39 个 capability adapter**。
  - Search：**35** 个 package · LLM Search：**0** 个 · Fetch：**4** 个。
<!-- END AUTO: SOURCE METRICS -->

从 `v3.0.0a6` 起，安装包已包含 Google 新闻 RSS、360 搜索和 Yahoo! JAPAN。
从源码安装时，请在仓库根目录的新虚拟环境中运行 `python -m pip install ".[mcp,tls,web]"`，
然后用该环境的 `souwen mcp` 启动服务。

## 接入 MCP

stdio 方式（Claude Code、Codex 等宿主）：

```json
{
  "mcpServers": {
    "souwen": {
      "command": "uvx",
      "args": ["--from", "souwen[mcp,tls,web] @ https://github.com/BlueSkyXN/SouWen/releases/download/v3.0.0a6/souwen-3.0.0a6-py3-none-any.whl", "souwen", "mcp"]
    }
  }
}
```

MCP 恰好暴露两个工具：

- `search(query, domain="web", limit=8)` —— 返回编号结果（标题、URL、摘要；论文带年份作者）。
- `fetch(url, max_chars=20000, start=0)` —— 返回元信息行 + 正文；被截断时末行提示下一次
  调用应传的 `start`。

源清单与健康状态走 `souwen://sources` 资源，不占工具位。

## HTTP API

```bash
# 安装下文的 HTTP 服务选项后启动
souwen serve --port 8000
```

| 路由 | 说明 |
|---|---|
| `POST /search` | `{"query": "...", "domain": "web", "limit": 8}` → `{"results": [...], "sources": [...], "partial": bool}` |
| `POST /fetch` | `{"url": "...", "max_chars": 20000, "start": 0}` → `{"title", "url", "content", "total_chars", "start", "next_start", "egress", "sources"}` |
| `GET /sources` | 每个源的领域与可用性 |
| `GET /healthz` | 探针 |
| `/mcp` | MCP streamable HTTP |

HTTP 请求可以指定来源。例如向 `POST /search` 发送
`{"query":"ti:\"Attention Is All You Need\"","domain":"paper","providers":["arxiv"]}`
可按题名搜索 arXiv。读取论文时请传入 `/abs/` 或 `/html/` 链接。全文提取依赖
arXiv 提供的 HTML 版本，内置抓取器不解析 PDF。

`/fetch` 每次最多返回 20 万字符。把 `next_start` 作为下一次的 `start`，直到它为 `null`。
`total_chars` 是已取得的正文长度，上限为 100 万字符。若原文还有未取得的部分，响应额外包含
`"truncated": true`。当 `sources` 包含 `wayback` 时，正文来自历史快照。

鉴权：配置 `user_password`（环境变量 `SOUWEN_USER_PASSWORD`）后，所有请求需
`Authorization: Bearer <password>` 或 `X-SouWen-Token`。未配置或无效凭据一律 401
（fail-closed）；要把端点显式开放，把 `user_password` 设为空字符串 `""`。

## Python

```python
from souwen import search, fetch

results = await search("attention is all you need", domain="paper", limit=8)
page = await fetch("https://arxiv.org/abs/1706.03762", max_chars=20000)
```

## 安装与部署

在虚拟环境中按用途安装。预发行包和校验文件见 [GitHub Releases](https://github.com/BlueSkyXN/SouWen/releases)。

```bash
wheel_url="https://github.com/BlueSkyXN/SouWen/releases/download/v3.0.0a6/souwen-3.0.0a6-py3-none-any.whl"
python -m pip install "souwen[tls,web] @ ${wheel_url}"          # Python 库
python -m pip install "souwen[mcp,tls,web] @ ${wheel_url}"      # stdio MCP
python -m pip install "souwen[server,tls,web,robots,scraper] @ ${wheel_url}"  # HTTP 服务（含 /mcp）
python -m pip install "souwen[browser] @ ${wheel_url}" && playwright install chromium  # 可选浏览器出口

# Docker（内置 WARP 组件与 Chromium）
docker build -t souwen . && docker run -p 49265:49265 -e SOUWEN_USER_PASSWORD=... souwen
```

## 配置

最小配置即可运行（全部零 Key 源）。`souwen.example.yaml` 是完整模板：
搜索候选顺序（`search_defaults`，随体检更新）、WARP 模式（wireproxy / usque / external）、
按源设置启用状态、代理和凭据。省略 `search_defaults` 即可跟随版本更新。加载仍含空
`images` 项且整张候选表与历史默认模板一致的 YAML 时，程序使用当前默认表，保留原文件。
自定义列表保留原顺序，论文列表中的已退役项 `semantic_scholar` 会跳过并提示。

- `sources.<id>.proxy` 控制支持代理的源在升级出口时使用的代理。`inherit` 继承全局配置，
  `none` 禁用代理，也可指定代理地址。浏览器上游支持 SOCKS5。
- `sources.<id>.timeout` 限制单源尝试的秒数。`builtin-fetch` 的静态请求与浏览器渲染
  共用这段时间。禁用该源后，浏览器也不会代它抓取。

- `web` 默认先查 Yahoo! JAPAN、360 搜索和百度，结果不足时再查 Brave 和 Yahoo。已有自定义候选列表的部署保留原配置。
- `news` 默认使用 DuckDuckGo News 和 Google 新闻 RSS。后者返回的链接可能经聚合页跳转。
- `patent` 和 `videos` 默认候选为空。配置对应的免费凭据、启用源，并将源名填进模板的
  `search_defaults.patent` 或 `search_defaults.videos`，才可按领域搜索。
- `souwen doctor` 检查本地配置和可用源。用 `souwen doctor --live --only google_news` 联网检查指定源。

## 源与体检

推送到 `main` 或 `agent-first` 后，以及每周日，GitHub Actions 都会在根镜像中运行零 Key 体检。
打开[体检运行记录](https://github.com/BlueSkyXN/SouWen/actions/workflows/census.yml)，在摘要中对比
WARP 开关两组的六个核心领域、抓取和历史快照数量。下载 `census-summary` 可查看 JSON 和 Markdown。
WARP 未连通时会标注 `UNVERIFIED`，回退直连的结果仅供参考。[源状态表](docs/sources.md)标明了对应提交和运行编号。

## 架构

```
src/souwen/
  agent.py          门面：search / fetch / sources（MCP、HTTP、Python 共用）
  cli.py            souwen mcp | serve | doctor
  modules/search    领域选源、并发、合并去重、回退、紧凑投影
  modules/fetch     站点处理器 → 通用抓取 → 提取链 → 分页缓存
  common_runtime/   传输、egress 阶梯、SSRF、限流、WARP 支持
  providers/        一个源一个包（声明 + spec + adapter）与私有 client
  server/           FastAPI 路由、鉴权、限流、MCP server、doctor
```

SSRF 校验（`common_runtime/security/fetch_target.py`）不可关闭：HTTP、浏览器（含每跳
重定向）一律先校验后连接，浏览器流量经回环代理 pin 到已校验 IP。

## License

[GPLv3](LICENSE)
