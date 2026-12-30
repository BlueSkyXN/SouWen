# SouWen 架构概览

SouWen 的核心动作是 `search` 与 `fetch`。命令行和 Python 直接使用本地运行时，Agent Skill 调用 CLI。MCP 宿主可启动本地 stdio 子进程，远程客户端可连接 HTTP 服务。[Node.js SDK](../typescript/README.md) 在宿主进程中独立运行，支持的来源和网络能力见[两端对照表](../typescript/compatibility.md)。

<!-- BEGIN AUTO: REGISTRY SUMMARY -->
**Provider v2 摘要**：Manifest Registry 从内置 package 发现 **41** 份 manifest、**41** 个 adapter。

Provider Manager 对 manifest、configuration、secret reference 和显式 factory 做 preflight，并按需构造 provider；旧 source registry 不参与启动、路由或文档生成。
<!-- END AUTO: REGISTRY SUMMARY -->

## 1. 分层与依赖方向

### Python 运行时

```text
Agent Skill → CLI     Python SDK / 文本函数     可选服务（HTTP / MCP）
                         │
                         ▼
agent.py 共享门面与 runtime.py 运行时组装
                         │
                         ▼
modules/search（领域选源、并发、回退、紧凑投影）
modules/fetch（站点处理器 → 通用抓取 → 提取链 → 分页缓存）
                         │
                         ▼
platform/（provider SPI、manifest registry、manager）
                         │
                         ▼
providers/*（一个源一个包，包内单文件 source.py）+ runtime_clients（共享传输助手）
common_runtime/（transport、egress 阶梯、SSRF、限流、WARP 支持）
```

- `inputs.py` 定义 SDK、CLI 和 HTTP 的搜索与抓取输入，`results.py` 定义[详细结果和消息](search-fetch.md)。HTTP 默认紧凑响应、Python 文本函数和 MCP 保留各自的展示方式。
- `sdk.py` 为每个 Python 客户端创建独立的 `AgentRuntime`。配置与浏览器池通过上下文变量传给子任务。关闭客户端时，先等待该实例正在执行的调用结束，再关闭运行时和浏览器池。
- `agent.py` 复用同一套选源、合并和正文读取逻辑。`search_detailed` 在交付前保留逐源计数、去重后总条数和执行状态。`stats` 供本地 CLI 和 Python 调用。
- `cli.py` 解析命令，`cli_commands.py` 管理一次性运行时，`cli_output.py` 输出文本与 JSON。
  `--help`、`--version` 和 `skill` 只需要标准库。
- `server/` 组装 FastAPI 应用、user 凭据鉴权、限流与 MCP streamable app（挂载在 `/mcp`）。
- `modules/` 只做编排：搜索的候选批、失败降级与 RRF 合并；抓取的处理器链与分页缓存。
- `common_runtime/egress/` 实现四级出口阶梯（下文第 3 节）；它不能反向依赖 modules 或
  具体源。
- 依赖方向由 `scripts/ci/check_architecture_dependencies.py` 门禁执行。

### Node.js 运行时

`typescript/src/client.ts` 为每个实例保存超时、搜索健康状态和正文读取选项。搜索通过 `providers/index.ts` 选择已实现的固定 API，正文读取使用 `fetch/` 的独立连接。代理和自定义搜索传输只用于固定 API。读取公开网页时，SDK 逐跳校验 URL 和全部解析结果，把连接固定到通过校验的地址。可用 [`fetchDnsServers`](../typescript/README.md#在-fake-ip-网络中读取网页) 为单个实例的网页读取指定可信 DNS。

两端共享[检索样本](../tests/fixtures/parity/search/)，分别通过 Python 入口和安装后的 Node 包回放。修改共同来源时，同时检查参数、字段、计数、合并、限流和失败分类。只在一端支持的行为记录在差异表中。

## 2. Provider 与源声明

每个源一个 package（`providers/information_sources/<id>/` 或 `fetch_sources/<id>/`），
包内只有一个 `source.py`，它同时承载四件事：

- **声明**：`MANIFEST`（id、capability、adapter、可选 Key、`min_egress`/`max_egress`、
  `enabled_by_default`）与 `SPEC`（传输形态、域名、操作）。
- **请求构造与解析**：该源的传输 client 及其响应解析，原先分散在
  `providers/runtime_clients/` 的源专属代码已迁入本文件。
- **Provider 桥**：`PROVIDER_TYPE` 与错误映射。
- **注册入口**：`build_provider(configuration, secrets, config, reviewed_proxy)`。

可选钩子让源目录之外的组合根不必按源 id 写分支：`resolve_configuration`（自定义配置
解析）、`site_handler_matches`（抓取站点处理器）、`FALLBACK_ORDER` /
`FALLBACK_REQUIRES_OPT_IN`（最后兜底顺序）、`READINESS_REQUIRED`（运行时内部就绪检查的必选项）、
`SELF_HOSTED_CONFIG_FIELD`（自建实例的地址字段）。

`providers/catalog.py` 按目录发现 `source.py`，进程内复用只读的声明表。共用的声明构造器位于 `platform/provider_spec/manifest.py`。来源包声明 ID、主机、凭据引用和网络范围，支持搜索筛选的来源还通过 `SEARCH_FILTERS` 列出可接受的字段。
`runtime.py` 按配置创建 Provider Manager、选源器、抓取链和独立的限流状态。
`server/v2_runtime.py` 保留旧导入路径。新增源只需实现其 `source.py` 和对应的响应夹具与测试。

源通过 `SOURCE_METRICS` 分别声明 `CorpusMetric` 和 `QueryMetric`，可只提供其中一项。全库统计和分项从各自固定的公开地址获取，每项独立缓存。
`stats.py` 通过 `builtin-fetch` 读取收录量，按源缓存公开计数。关键词统计走原有检索路径。
搜索合并前保留各源的本页数量，仅对声明统计能力的源展示上游命中量。

搜索先按标识符、URL 和题名等判重，再按 RRF 排序。归并过程中保留新增标识符，待匹配完成后再补作者、日期、摘要等缺失字段，避免补入的字段改变后续匹配。统计分别记录上游命中量、本页收到的记录、去重后条数与最终交付条数。正文读取缓存同时保留提取元数据和取得正文时的来源记录，每次切片单独标注是否命中缓存。

## 3. 出口阶梯（核心能力）

四级：`direct`（httpx）→ `impersonate`（curl_cffi 指纹）→ `proxy`（WARP/用户代理）→
`browser`（Playwright Chromium）。要点：

- 每个源用 manifest 声明起步级与最高级；进程内按（主机，级别）记忆最近成败，失败爬级。
- 未到天花板的级别限时 4 秒快速失败，把预算留给更高级别；天花板级别保留完整重试语义。
- 抓取正文路径（IP-pin 的 SSRF 安全请求）同样接入阶梯：direct 被拒升级 proxy，
  验证页、JS 空壳和不足 500 字符的正文可触发浏览器渲染。保留质量较好的正文，
  拒绝缓存验证页。缓存按 URL 和点名源区分，同一页的并发读取共用一次抓取。
- 默认抓取配置了可用后备源时，为它保留剩余时间的三分之一，最多 8 秒。点名来源或显式设置
  `builtin-fetch` 超时时沿用原设置。总截止时间不变。Wayback 在快照查询为空、临时出错或最新快照
  无正文时，查询 CDX 索引，并核对原始 URL、时间戳、HTML 类型和成功状态码。索引连接失败或
  遇到临时网关错误时，在剩余时间内等待 1 秒后重试一次。限流、明确拒绝或有 `Retry-After`
  的响应不会触发索引重试。
- 搜索按每批最多三个已启用的候选源执行。降级源排在队尾，同批有健康源时最多延后 1 秒启动。
  默认查询按所有批次累计的去重结果数判断是否取足，取足后再等至多 0.5 秒，
  显式指定多源时等待全部候选或超时。遇到明确的限流等待时间，在到期前暂停调用该源。
- 浏览器级双重安全：页面级 route 策略（每个 URL 先过 SSRF 校验）+ 连接级
  `PinnedLoopbackProxy`（回环代理把流量 pin 到已校验 IP；配置了 WARP/用户代理时
  经上游代理转发，上游只见到 IP 字面量）。
- 未安装 Chromium 或未配置代理时对应级别自动跳过，不报启动错误。

## 4. MCP 与 HTTP API

[MCP 服务](../src/souwen/server/mcp_server.py)提供 `search(query, domain, limit)` 和 `fetch(url, max_chars, start)` 两个工具。`souwen://sources` 资源报告当前配置下的来源可用性。`souwen mcp` 使用 stdio，由宿主启动本地进程。`souwen serve` 在同一进程中提供 HTTP API 和 MCP Streamable HTTP，浏览器渲染也由该进程按需调用。

| 入口 | 实现与访问范围 |
|---|---|
| `POST /search`、`POST /fetch`、`GET /sources` | [FastAPI 路由](../src/souwen/server/agent_api.py)通过依赖注入执行用户鉴权和限流 |
| `/mcp` | ASGI 子应用通过 `McpAuthMiddleware` 校验相同的用户凭据，MCP 传输层另行校验 Host 和 Origin |
| `GET /healthz`、`GET /` | 无需应用凭据。前者只检查进程存活，后者默认重定向到 `/docs` |
| `/docs`、`/redoc`、`/openapi.json` | [应用启动](../src/souwen/server/app.py)时按 `server.expose_docs` 注册，默认允许匿名访问。关闭后三个入口均不可用，根路径返回 JSON |

[用户鉴权](../src/souwen/server/auth.py)区分三种配置。缺省或 YAML 的 `~` 拒绝访问。非空密码接受 Bearer 或 `X-SouWen-Token`，后者优先。显式空字符串允许不带凭据的请求，携带无效凭据仍返回 401。配置示例见 [HTTP API](../README.md#http-api)，反向代理下的接入和验证见 [Space 部署指南](../cloud/hfs/README.md)。

## 5. 体检与判定

`census.yml` 使用根镜像在 WARP 开启和关闭时分别运行 `scripts/census.py` 的固定样本。
单源的 3 次探测中，至少 2 次有效为 PASS，1 次为 WARN，全部失败为 FAIL。
`/sources` 返回的禁用、缺配置或不符合条件的来源单列为 SKIP，原始探测记录保留。
搜索体检启用 `diagnostics`，在 `provider_outcomes` 中记录每个来源合并前的条数或错误码。
`souwen doctor --live` 分出口探测可用性并区分程序错误与网络失败。

每组的六个核心领域各需通过至少 9/10，抓取至少通过 24/30。
体检会选取一篇长文，以每段 2 万字符续读到末尾，逐段比对内容和偏移。
汇总任务按提交 SHA、出口和固定输入复核两组报告，分别统计成功抓取中的历史快照。
单源和扩展领域结果供排查使用。运行摘要和 `census-summary` 附件包含分项结论。
展开存档记录可按样本查看可用性查询、索引重试、下载或正文提取的状态。`elapsed_ms` 表示
事件发生时已用的毫秒数。阶段记录只辅助诊断，抓取成绩由每个样本的最终响应判定。

抓取失败时，汇总的 `fetch_failures` 按固定样本编号分列服务最终状态 `final_http`、终止原因 `reason`、同一次请求最后观测到的静态与浏览器响应 `static_http`、`browser_http`，以及存档查询是否启动 `archive`。服务返回 403 不足以判定源站返回了 403。存档阶段有记录时标为 `started`，只有请求级记录明确未启动时才标为 `not_started`。旧报告缺少记录、无法唯一匹配或没有观测到响应时，相应字段保留 `unknown`。存档阶段的 `cancelled` 仅表示操作被取消。

`cause` 标明能从本次请求或体检探针确认的失败环节。存档的 `extract content` 只说明提取器得到非空文本。只有唯一一条匹配最终 502 的请求记录同时带有相符的原因码，才能判定后续在哪一步被拒。旧日志、来源不匹配或证据不足时保留 `unknown`。

| 失败环节 | 含义 |
|---|---|
| `archive_empty` | 存档返回的正文为空或只含空白。 |
| `archive_response` | 提取结果未通过存档客户端的响应字段校验。 |
| `archive_projection` | 将存档响应转换为统一抓取结果时，字段校验失败。 |
| `archive_interstitial` | 服务端将存档正文或标题判为验证、登录或错误提示页。 |
| `invalid_payload` | 服务返回 200，但响应中没有字符串类型的正文。 |
| `below_min_chars` | 服务返回 200，正文去掉首尾空白后不足体检规定的 500 个字符。 |
| `verification_marker` | 服务返回 200 且正文长度达标，但标题或正文前 4000 个字符命中体检的提示词。讨论验证码的文章也可能命中。 |

体检失败诊断只列固定原因码，不附标题、正文、链接或异常原文。失败环节不参与打分。只有有效样本才计入成功抓取和快照数量。

探针遇到 429 会重试一次。若最终仍为 429，服务入口限流可能让其中一次请求没有抓取记录，无法确认哪条记录属于末次请求。此时静态和浏览器状态均为 `unknown`。任一次有存档启动证据，整笔样本的 `archive` 就是 `started`，否则保留 `unknown`。

推送、定时体检和版本发布均要求两组通过。未达标为 `FAIL`，WARP 回退直连为 `UNVERIFIED`。
手动诊断时可以关闭 `require_pass`，保留上述结论并以警告结束。
报告缺失或损坏、可用来源漏测、MCP 或浏览器验证失败、诊断程序错误始终会使任务失败。

### 按需对比来源

需要排查某个源时，在仓库根目录用 `gh` 的已有登录态读取运行日志。下面第一条导入两次主分支体检，第二条补入最新一次已完成的主分支体检，第三条只用本地记录重新计算。

```bash
python3 tools/source_history.py --run-id 50672533064 --run-id 50994495995
python3 tools/source_history.py --latest
python3 tools/source_history.py
```

在 `local/source-history/history.md` 查看结果。输入为同一次运行的两个出口日志、汇总日志和对应提交的固定样本。工具核对镜像提交、WARP 状态、样本顺序和来源计数，只在本地保存结构化记录。日志过期、校验失败或 WARP 回退时，保留上一次结果。需要比较不同版本时，用 `--directory` 将发布记录与日常记录分开。

有效率按同一出口的有效样本数除以受测样本数计算，跳过项不进分母。连续失败只统计已导入的相邻运行，同一次运行重试时只取最后一次。样本变更、来源缺测或跳过都会中断连续计数。遇到单侧失败，先复测线路和限流；两侧都失败时，检查上游响应和解析，再决定修复、调整顺序或退役。对比结果不自动修改来源或发布门槛。

更新[来源状态表](sources.md)时，选择和当前来源目录匹配的一次完整记录。例如，以下命令从 v3.3.0 的运行生成两个出口的明细。

```bash
python3 tools/source_history.py --directory local/source-history/releases --run-id 50994801020
python3 tools/gen_sources_doc.py --snapshot local/source-history/releases/run-50994801020-1.json --write docs/sources.md
```

<!-- BEGIN AUTO: CROSS-DOMAIN FETCH SOURCES -->
以下 package 通过独立 adapter 提供多个公开能力：

| Provider package | Capabilities | Adapter IDs |
|---|---|---|
<!-- END AUTO: CROSS-DOMAIN FETCH SOURCES -->

## 6. 新增一个源

1. 在 `providers/<namespace>/<id>/` 增加一个 `source.py`：`MANIFEST`（领域、主机、
   egress 边界、可选 Key、`enabled_by_default`）、`SPEC`、传输 client 与解析、
   `PROVIDER_TYPE`、`build_provider`。需要站点处理器、兜底顺序或自建实例字段时，
   在源的 `source.py` 声明对应的可选钩子。
2. 为解析函数补真实响应夹具测试（`tests/fixtures/`）。
3. 在 `scripts/census/queries.json` 的 `sources` 里登记该源，让体检覆盖它。
4. 同步来源说明、自动生成的数据源清单和 TypeScript 能力分类。两端共有的来源要补充共享样本。
5. 运行下列检查，并用对应提交的体检核对实际可用性。连续失败按上述流程复查后处理。

## 7. 验证护栏

- `ruff check src tests scripts tools && ruff format --check src tests scripts tools`
- `python3 -m pytest tests/ -q`
- `python3 tools/gen_docs.py --check`
- `python3 tools/check_markdown_links.py`
- `python3 scripts/ci/check_no_legacy_terms.py`
- `python3 scripts/ci/check_architecture_dependencies.py`
- 推送 `main` 或 `agent-first` 触发 `census.yml`。手动指定 SHA 时，构建前会核对所选 ref 的提交。
- 在 `typescript/` 运行 `npm run typecheck`、`npm test` 和 `npm run test:pack`。CI 对比 Node 22、24、26 的包内容，分别验证默认安装与可选插件。勾选 `sdk_live` 的手动 CI 才会测试 SDK 外网访问。
- PR 由 `ci.yml` 运行基础检查，打包或版本相关改动另测安装包。版本标签触发 `release.yml`，验证同一提交的 CI、Python 包、五个平台的单文件 CLI 和双出口体检。发行流程复用该次 CI 验证的 Node 22 归档，核对版本、提交和全部附件摘要后发布 GitHub Release。线上 Space 部署由 `image.yml` 单独触发。
- 各平台从同一份 wheel 编译 CLI。Nuitka 按版本、平台和 wheel 内容区分缓存。验收在独立目录运行，核对来源清单、Skill、真实搜索、计数与抓取，随后汇总构建摘要。
