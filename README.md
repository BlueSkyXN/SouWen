# SouWen 搜文

**[English](README.en.md)** | 中文

> SouWen 为 AI Agent 和自动化程序提供多源检索（`search`）和正文读取（`fetch`）。可以直接用 CLI、Skill、Python 或 Node.js，也可以通过 MCP 或 HTTP API 接入。

[![Python](https://img.shields.io/badge/python-≥3.10-blue)](https://www.python.org/)
[![License](https://img.shields.io/badge/license-GPLv3-blue)](LICENSE)
[![Version](https://img.shields.io/badge/version-3.4.0-brightgreen)](https://github.com/BlueSkyXN/SouWen/releases/tag/v3.4.0)

**作者**: [@BlueSkyXN](https://github.com/BlueSkyXN) · **项目地址**: [github.com/BlueSkyXN/SouWen](https://github.com/BlueSkyXN/SouWen) · **协议**: [GPLv3](LICENSE)

> **本项目仅供学习与技术研究使用。** 使用各来源时请遵守适用法律和服务条款。部分来源需要自行申请凭据，访问条件和额度见[内置来源说明](docs/source-guide.md#凭据申请)。

---

## 目录

- [CLI 和 Skill 快速开始](#cli-和-skill-快速开始)
- [搜索与抓取的输入、结果和统计](docs/search-fetch.md)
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

从 [v3.4.0 正式版](https://github.com/BlueSkyXN/SouWen/releases/tag/v3.4.0) 下载与你的系统和 CPU 匹配的单文件。无需预装 Python。macOS 和 Linux 用户将文件改名为 `souwen`，执行 `chmod +x souwen` 后放入 PATH。Windows 用户将它改名为 `souwen.exe`。详见[安装与平台选择](docs/cli.md#安装)。

单文件适合在本机搜索、抓取和统计，也能安装 Skill。需要 `souwen mcp` 或 `souwen serve` 时，请使用[带相应依赖的 Python 包](#安装与部署)。HTTP 服务也可用 Docker 部署。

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

执行 `souwen skill install`，把随包的 [SouWen Skill](src/souwen/skills/souwen/SKILL.md) 安装到 `~/.agents/skills/souwen`，再让宿主重新加载 Skill。其他宿主可用 `souwen skill install --dir DIR` 指定 skills 父目录。预览时加 `--dry-run`。Skill 直接调用本地 CLI，无需启动服务。

`stats` 查询原站收录量，添加 `--query` 查询关键词命中量。`search --stats` 复用同一次检索，给出各源命中量和本页条数。IETF 的 RFC、草案和修订事件分开列示。各来源的[统计能力](docs/data-sources.md)和覆盖范围有差异，分源报告。

当前源码可用 `souwen search "optics" --provider crossref,openalex --limit 2 --detailed` 查看命中量、重复记录数、受上限影响的条数和附加消息。`fetch --detailed` 会标注提取质量、历史快照和续读位置。这些功能尚未包含在 v3.4.0 发布包中，试用方式见[搜索与抓取详解](docs/search-fetch.md)。

[内置来源说明](docs/source-guide.md)按领域列出免费免 Key 的来源、免费凭据申请方式和中国大陆雷电网桥的实测结果。[命令行指南](docs/cli.md)说明缓存、配置优先级、JSON 字段和失败处理。

## 简介

CLI、Skill、Python、MCP 和 HTTP API 共用 Python 核心。[Node.js SDK](#nodejs-与-typescript) 独立运行，支持其中一部分来源。

- **`search(query, domain, limit)`** 在一个领域内并发检索多个来源，合并去重，结果不足时继续尝试后续来源。支持 `web`、`news`、`paper`、`patent`、`book`、`code`、`community`、`wiki` 和 `videos`。
- **`fetch(url, max_chars, start)`** 提取指定网页的正文，长文可用 `start` 续读。优先使用站点专用处理器，再尝试通用抓取。原网页不可达时，可尝试 Wayback 存档。

Python 运行时按来源支持的方式尝试直连、TLS 指纹模拟、代理（WARP 或用户代理）和浏览器渲染（Playwright Chromium）。缺少代理或浏览器时会跳过相应方式。详见[架构概览](docs/architecture.md)。

<!-- BEGIN AUTO: SOURCE METRICS -->
**41 个内置来源**，其中 37 个用于搜索、4 个用于抓取。14 个来源可查收录量，18 个可查关键词命中量。
<!-- END AUTO: SOURCE METRICS -->

## 接入 MCP

本地使用 stdio 时，由宿主启动 SouWen。以下两种配置都通过 `uvx` 运行 v3.4.0，需先安装 uv，并确保宿主能找到 `uvx`。首次启动要下载 Python 包和依赖。

**Codex CLI** 可直接注册服务。

```bash
codex mcp add souwen -- uvx --from "souwen[mcp,tls,web] @ https://github.com/BlueSkyXN/SouWen/releases/download/v3.4.0/souwen-3.4.0-py3-none-any.whl" souwen mcp
```

**Claude Code 等使用 `mcpServers` 的宿主** 可在 MCP 配置中加入以下条目。

```json
{
  "mcpServers": {
    "souwen": {
      "command": "uvx",
      "args": ["--from", "souwen[mcp,tls,web] @ https://github.com/BlueSkyXN/SouWen/releases/download/v3.4.0/souwen-3.4.0-py3-none-any.whl", "souwen", "mcp"]
    }
  }
}
```

从源码使用时，在仓库根目录执行 `python -m pip install ".[mcp,tls,web]"`，再让宿主运行该环境的 `souwen mcp`。连接已部署的服务时，使用 [Streamable HTTP 端点 `/mcp`](#http-api)。

MCP 提供两个工具。当前源码的搜索还可传入 `providers`、`match` 和文献筛选条件。试用前可用 `souwen search "RFC 8200" --match rfc --explain --json` 查看候选来源，详见[查询预览与精确匹配](docs/search-fetch.md#查一个编号或先预览选源)。这些选项尚未进入 v3.4.0。

- `search(query, domain="web", limit=8)` —— 返回编号结果（标题、URL、摘要；论文带年份作者）。
- `fetch(url, max_chars=20000, start=0)` —— 返回元信息和正文。有下一页时，末行提示续读所需的 `start`。

`souwen://sources` 是 MCP 资源，列出来源、领域和当前配置下的可用性。检查实际连通性可用 `souwen doctor --live`。

## HTTP API

安装 [HTTP 服务选项](#安装与部署)后，在启动服务的终端中导出非空的 `SOUWEN_USER_PASSWORD`。先用第一条命令确认 `user_auth` 为 `set`，再启动服务。示例只监听本机，省略 `--host` 时默认监听 `0.0.0.0`。

```bash
souwen config show --json
souwen serve --host 127.0.0.1 --port 8000
```

浏览器打开 [http://127.0.0.1:8000/](http://127.0.0.1:8000/) 默认会跳到 Swagger UI，可查看和调试接口。**3.x 已移除网页搜索界面和管理面板。** 搜索、抓取请使用下面的接口，配置通过 YAML 或环境变量管理。

| 路由 | 说明 |
|---|---|
| `POST /search` | 传入 `query`，默认 `domain="web"`、`limit=8`。返回 `results`、`sources` 和 `partial` |
| `POST /fetch` | 传入 `url`，可用 `provider` 指定来源。默认从 `start=0` 读取 20,000 个字符，返回正文 `content`、来源和续读位置 |
| `GET /sources` | 每个来源的领域、配置可用性和原因 |
| `/mcp` | MCP Streamable HTTP |
| `GET /healthz` | 匿名存活探针，返回进程状态和版本 |
| `GET /docs`、`GET /redoc`、`GET /openapi.json` | 默认可匿名访问的 Swagger UI、ReDoc 和 OpenAPI 描述 |

`/search`、`/fetch`、`/sources` 和 `/mcp` 共用 [YAML 中的 `server.user_password`](souwen.example.yaml)。进程环境变量 `SOUWEN_USER_PASSWORD` 优先于 YAML。

| 密码配置 | `user_auth` | 访问方式 |
|---|---|---|
| 未设置或 YAML 为 `~` | `unset (access denied)` | 拒绝请求，返回 401 |
| 非空密码 | `set` | 使用 `Authorization: Bearer <密码>` 或 `X-SouWen-Token: <密码>`。两者同时出现时以后者为准 |
| 显式空字符串 `""` | `open` | 允许不带凭据的请求。传入无效凭据仍返回 401 |

`/`、`/healthz` 和接口文档不校验上述密码。要关闭三个文档入口，在 YAML 的 `server` 分组下设置 `expose_docs: false`，或设置环境变量 `SOUWEN_EXPOSE_DOCS=false`。重启后，`/` 返回 JSON 服务信息。

在另一个终端中使用与服务端相同的非空密码，先检查进程，再查看来源清单。

```bash
curl -fsS http://127.0.0.1:8000/healthz
printf 'Authorization: Bearer %s\n' "${SOUWEN_USER_PASSWORD:?请先设置服务密码}" |
  curl -fsS -H @- http://127.0.0.1:8000/sources
```

在 Swagger UI 中试用 `POST /search` 时，可用以下 JSON 按题名检索 arXiv。

```json
{"query":"ti:\"Attention Is All You Need\"","domain":"paper","providers":["arxiv"]}
```

请求中加 `"diagnostics": true`，可用 `provider_outcomes` 查看各源合并前的返回条数或 `rate_limited` 等错误码。默认响应省略这个字段。

当前源码中的 `POST /search` 和 `POST /fetch` 可传 `"detailed": true`，与 Python SDK 和 CLI 详细 JSON 共用结果模型。搜索时 `detailed` 和 `diagnostics` 二选一。调用 `GET /sources?detailed=true` 可查看每个来源支持的统计和筛选条件。

将论文的 `/abs/` 或 `/html/` 链接交给 `POST /fetch`。全文提取依赖 arXiv 提供的 HTML 版本，内置抓取器不解析 PDF。

`max_chars` 每次最多可设为 20 万。把 `next_start` 作为下一次的 `start`，直到它为 `null`。`total_chars` 是已取得的正文长度，上限为 100 万字符。若原文还有未取得的部分，响应额外包含 `"truncated": true`。当 `sources` 包含 `wayback` 时，正文来自历史快照。

## Python

需要结构化结果时，从当前源码安装后使用[异步客户端](docs/search-fetch.md#从一次检索开始)。它在进程内执行搜索和抓取，可复用连接与正文缓存。

```python
import asyncio

from souwen import SouWen


async def main():
    async with SouWen() as client:
        result = await client.search("optics", providers=["crossref", "openalex"], limit=2)
        print(result.stats, result.messages)
        for hit in result.items:
            print(hit.title, hit.sources, hit.metadata.journal)


asyncio.run(main())
```

需要直接显示的文本时，安装 [Python 库](#安装与部署)后仍可使用以下两个异步函数，v3.4.0 也支持这组调用。

```python
import asyncio

from souwen import search, fetch


async def main():
    results = await search("attention is all you need", domain="paper", limit=8)
    print(results)
    page = await fetch("https://arxiv.org/abs/1706.03762", max_chars=20000)
    print(page)


if __name__ == "__main__":
    asyncio.run(main())
```

## Node.js 与 TypeScript

[原生 Node.js SDK](typescript/README.md) 在 Node.js 22+ 服务端进程内运行，可查询 Crossref、OpenAlex、IETF 和 GitHub，无需 Python 或独立服务。可用 npm 直接安装 [v3.4.0](https://github.com/BlueSkyXN/SouWen/releases/tag/v3.4.0) 的 `.tgz` 附件，开发时也可从源码打包。网页读取默认关闭。代理、原生网络客户端和增强正文提取器通过 `souwen/optional` 按需选用，见[能力差异](typescript/compatibility.md)。

## 安装与部署

在 Python 3.10 及以上版本的虚拟环境中，先设置 `wheel_url`，再按用途选择一条安装命令。需要浏览器渲染时，额外执行最后一条。安装包和校验文件见 [GitHub Releases](https://github.com/BlueSkyXN/SouWen/releases/tag/v3.4.0)。也可在源码根目录执行 `python -m pip install .` 安装基础包。

```bash
wheel_url="https://github.com/BlueSkyXN/SouWen/releases/download/v3.4.0/souwen-3.4.0-py3-none-any.whl"
python -m pip install "souwen[tls] @ ${wheel_url}"              # 轻量 CLI，支持 TLS 模拟
python -m pip install "souwen[tls,web] @ ${wheel_url}"          # Python 库
python -m pip install "souwen[mcp,tls,web] @ ${wheel_url}"      # stdio MCP
python -m pip install "souwen[server,tls,web,robots,scraper] @ ${wheel_url}"  # HTTP 服务（含 /mcp）
python -m pip install "souwen[browser] @ ${wheel_url}" && playwright install chromium  # 可选浏览器出口
```

Docker 镜像包含 WARP 组件和 Chromium。在仓库根目录构建，运行前将非空密码导出到当前终端的环境变量。下面将容器端口映射到本机 `49265`。

```bash
docker build -t souwen .
: "${SOUWEN_USER_PASSWORD:?请先导出非空服务密码}" &&
  docker run --rm -p 127.0.0.1:49265:49265 -e SOUWEN_USER_PASSWORD souwen
```

使用 [Docker Compose](docker-compose.yml) 时，`.env` 中的值会注入容器环境，覆盖容器内的 YAML。部署到 Hugging Face Spaces 请参阅[部署与验收指南](cloud/hfs/README.md)。

## 配置

本地 CLI 和 Python 可直接使用免 Key 来源。参阅 [YAML 示例](souwen.example.yaml)和[环境变量示例](.env.example)设置候选顺序、代理和凭据。`[web]` 安装选项用于提取网页正文，`[server]` 用于提供 HTTP 服务。

省略 `search_defaults` 即可跟随版本更新。加载仍含空 `images` 项且整张候选表与历史默认模板一致的 YAML 时，程序使用当前默认表，保留原文件。自定义列表保留原顺序，论文列表中的已退役项 `semantic_scholar` 会跳过并提示。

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

推送到 `main` 或 `agent-first` 后，以及每周日，GitHub Actions 都会在根镜像中运行免 Key 体检。打开[体检运行记录](https://github.com/BlueSkyXN/SouWen/actions/workflows/census.yml)，在摘要中对比 WARP 开关两组的六个核心领域、抓取和历史快照数量。下载 `census-summary` 可查看 JSON 和 Markdown。

[源状态表](docs/sources.md)标明了对应提交和运行编号。需要排查某个来源的波动时，可[在本机对比多次体检](docs/architecture.md#按需对比来源)，分别查看 WARP 开启和关闭时的有效率变化及连续失败次数。缺少配置或已禁用的来源单列为 `SKIP`。

正式发布要求两组出口各自在每个核心领域通过至少 9/10 条搜索、抓取至少 24/30 页，并完成一次长文续读。WARP 未连通时标注 `UNVERIFIED` 并暂停发布，回退直连的结果仅供参考。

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
