# SouWen 搜文

**[English](README.en.md)** | 中文

> 使用单文件 CLI 或 Agent Skill 检索论文、IETF 标准和网页，读取原文并核对来源收录量。
> CLI 和 Python 直接调用本地核心，也可以按需启用 MCP 或 HTTP 服务。

[![Python](https://img.shields.io/badge/python-≥3.10-blue)](https://www.python.org/)
[![License](https://img.shields.io/badge/license-GPLv3-blue)](LICENSE)
[![Version](https://img.shields.io/badge/version-3.3.0-brightgreen)](https://github.com/BlueSkyXN/SouWen/releases/tag/v3.3.0)

**作者**: [@BlueSkyXN](https://github.com/BlueSkyXN) · **项目地址**: [github.com/BlueSkyXN/SouWen](https://github.com/BlueSkyXN/SouWen) · **协议**: [GPLv3](LICENSE)

> **声明：本项目仅供学习与技术研究使用。** 请勿用于违反法律法规或第三方服务条款的用途。
> 所有数据均来自各源的公开接口，SouWen 不代理任何需要凭据的内容。

---

## 目录

- [CLI 和 Skill 快速开始](#cli-和-skill-快速开始)
- [简介](#简介)
- [接入 MCP](#接入-mcp)
- [HTTP API](#http-api)
- [Python](#python)
- [Node.js 与 TypeScript](#nodejs-与-typescript)
- [安装与部署](#安装与部署)
- [配置](#配置)
- [源与体检](#源与体检)
- [架构](#架构)
- [License](#license)

---

## CLI 和 Skill 快速开始

从 [v3.3.0 正式版](https://github.com/BlueSkyXN/SouWen/releases/tag/v3.3.0) 下载与你的系统和 CPU 匹配的单文件。无需预装 Python。macOS 和 Linux 用户将文件改名为 `souwen`，执行 `chmod +x souwen` 后放入 PATH。Windows 用户将它改名为 `souwen.exe`。详见[安装与平台选择](docs/cli.md#安装)。

```bash
souwen --version
souwen sources --domain paper
souwen stats arxiv
souwen stats ietf
souwen search "RFC 8200" --provider ietf --stats --json
souwen stats arxiv --query "ethernet" --json
souwen search "ethernet" --provider arxiv,openalex,crossref --limit 5 --stats --json
souwen fetch "https://arxiv.org/stats/monthly_submissions" --max-chars 3000
```

只用命令行时，以上命令就够了。需要 Agent 自动选择工具时，执行 `souwen skill install`，
把随包的 [SouWen Skill](src/souwen/skills/souwen/SKILL.md) 安装到 `~/.agents/skills/souwen`。
其他宿主用 `souwen skill install --dir DIR` 指定 skills 父目录。预览可加 `--dry-run`。
安装后按宿主的方式重新加载 Skill。CLI 和 Skill 都无需启动服务。

`stats` 查询原站收录量，添加 `--query` 查询关键词命中量。`search --stats` 复用同一次检索，
给出各源命中量和本页条数。IETF 的 RFC、草案和修订事件分开列示。各来源的[统计能力](docs/data-sources.md)和覆盖范围有差异，分源报告。
[内置来源说明](docs/source-guide.md)按领域列出免费免 Key 的来源、免费凭据申请方式和中国大陆雷电网桥的实测结果。[命令行指南](docs/cli.md)说明缓存、配置优先级、JSON 字段和失败处理。

## 简介

核心提供两个动作。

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
**41 个内置来源**，其中 37 个用于搜索、4 个用于抓取。14 个来源可查收录量，18 个可查关键词命中量。
<!-- END AUTO: SOURCE METRICS -->

## 接入 MCP

从源码启用 stdio MCP 可用 `python -m pip install ".[mcp,tls,web]"`，然后启动 `souwen mcp`。

以下是 Claude Code、Codex 等宿主使用已发布版本的配置。

```json
{
  "mcpServers": {
    "souwen": {
      "command": "uvx",
      "args": ["--from", "souwen[mcp,tls,web] @ https://github.com/BlueSkyXN/SouWen/releases/download/v3.3.0/souwen-3.3.0-py3-none-any.whl", "souwen", "mcp"]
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

在 `POST /search` 请求中加 `"diagnostics": true`，可用 `provider_outcomes` 查看各源合并前的
返回条数或 `rate_limited` 等错误码。默认响应省略这个字段。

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

## Node.js 与 TypeScript

[原生 Node.js SDK](typescript/README.md) 在 Node.js 22+ 服务端进程内运行，可查询 Crossref、OpenAlex、IETF 和 GitHub，无需 Python 或独立服务。可用 npm 直接安装 [v3.3.0](https://github.com/BlueSkyXN/SouWen/releases/tag/v3.3.0) 的 `.tgz` 附件，开发时也可从源码打包。网页读取默认关闭。代理、原生网络客户端和增强正文提取器通过 `souwen/optional` 按需选用，见[能力差异](typescript/compatibility.md)。

## 安装与部署

在虚拟环境中按用途安装。安装包和校验文件见 [GitHub Releases](https://github.com/BlueSkyXN/SouWen/releases/tag/v3.3.0)。

也可在源码根目录执行 `python -m pip install .` 安装基础包。

```bash
wheel_url="https://github.com/BlueSkyXN/SouWen/releases/download/v3.3.0/souwen-3.3.0-py3-none-any.whl"
python -m pip install "souwen[tls] @ ${wheel_url}"              # 轻量 CLI，支持 TLS 模拟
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

- 多网卡设备可[指定出站网卡、源 IP、DNS 和 Hosts](docs/cli.md#指定出站网卡源-ipdns-和-hosts)。留空时沿用系统路由和解析器。
- `sources.<id>.proxy` 控制支持代理的源在升级出口时使用的代理。`inherit` 继承全局配置，
  `none` 禁用代理，也可指定代理地址。浏览器上游支持 SOCKS5。
- `sources.<id>.timeout` 限制单源尝试的秒数。`builtin-fetch` 的静态请求与浏览器渲染
  共用这段时间。启用后备源且未单独指定超时时，默认抓取为后备源预留最多 8 秒。
  禁用 `builtin-fetch` 后，浏览器也停止参与抓取。

- `web` 默认先查 Yahoo! JAPAN、360 搜索和百度，结果不足时再查 Brave。Yahoo 国际站仍可用 `--provider yahoo` 点名。已有自定义顺序继续生效。
- `news` 默认使用 Google 新闻、Bing 新闻和 DuckDuckGo News。Bing 新闻会提取 RSS 中的报道链接，Google 新闻链接可能经聚合页跳转。
  从 3.0 升级时，如果保留了自己的 `search_defaults.news` 列表，可以在其中加入 `bing_news`。
- `patent` 和 `videos` 默认候选为空。配置对应来源的凭据、启用源，并将源名填进模板的
  `search_defaults.patent` 或 `search_defaults.videos`，才可按领域搜索。
- `souwen doctor` 检查本地配置和可用源。用 `souwen doctor --live --only google_news` 联网检查指定源。

## 源与体检

推送到 `main` 或 `agent-first` 后，以及每周日，GitHub Actions 都会在根镜像中运行零 Key 体检。
打开[体检运行记录](https://github.com/BlueSkyXN/SouWen/actions/workflows/census.yml)，在摘要中对比
WARP 开关两组的六个核心领域、抓取和历史快照数量。下载 `census-summary` 可查看 JSON 和 Markdown。
WARP 未连通时会标注 `UNVERIFIED`，回退直连的结果仅供参考。[源状态表](docs/sources.md)标明了对应提交和运行编号。
需要排查某个来源的波动时，可[在本机对比多次体检](docs/architecture.md#按需对比来源)，分别查看 WARP 开启和关闭时的有效率变化及连续失败次数。
正式发布要求两组出口各自在每个核心领域通过至少 9/10 条搜索、抓取至少 24/30 页，并完成一次长文续读。
WARP 未连通时暂停发布。单源统计将缺少配置或已禁用的来源单列为 `SKIP`。

## 架构

```
src/souwen/
  agent.py          共享 search / fetch / sources 和详细检索结果
  runtime.py        组装提供者、选源和抓取服务
  stats.py          公开收录量和关键词命中量
  cli.py            命令行，按需加载运行时和可选服务
  skills/souwen/    随包分发的 Agent Skill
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
