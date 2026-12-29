# TypeScript 与 Python 的行为对照

TypeScript 在 Node.js 进程中独立运行。搜索来源以[静态注册表](src/providers/index.ts)为准。实例的 `capabilities` 只报告已实现且已启用的能力。离线测试不判断网络可达性。

## 来源范围

| 动作 | 状态 | Python 来源 ID |
|---|---|---|
| search | 已实现 | `crossref`、`openalex`、`ietf`、`github`、`datacite`、`zenodo`、`huggingface`、`eric`、`europepmc`、`hal`、`osti`、`openaire`、`figshare`、`doaj`、`arxiv`、`pubmed`、`iacr`、`stackoverflow`、`open_library`、`library_of_congress`、`internet_archive`、`wikipedia`、`google_news`、`bing_news`、`duckduckgo_news`、`baidu`、`so360`、`brave`、`yahoo`、`yahoo_japan`、`juejin`、`coolapk`、`epo_ops`、`patentsview`、`searxng`、`uspto_odp`、`youtube` |
| fetch | 已实现 | `builtin-fetch`、`arxiv_fulltext`、`jina_reader`、`wayback` |

上表表示源码中有对应适配器。32 个搜索源无需配置。另 5 个搜索源需要实例提供专用传输，见[选择来源](README.md#选择来源)。正文读取默认关闭。启用 `allowPublicFetch` 后只能直接使用内置阅读器。其他三个阅读器需要配置 [`additionalReaders`](README.md#按需启用专项阅读器) 并逐次指定 `provider`。宿主负责自建地址、鉴权和权限管理。Node 不启动 WARP 或浏览器，也不自动切换网络出口。

- arXiv 全文只读取对应编号的 HTML。Jina 和 Wayback 会收到目标网址，不接受第三方服务返回的 HTTP 跳转。Wayback 使用可用性接口返回的时间戳，不执行 CDX 补查或创建快照。
- 普通关键词查询保留原有 `paper` 和 `code` 默认范围。其他学术来源及 Stack Overflow 需要点名。
- 掘金、DuckDuckGo News 和 YouTube 只取首屏。已知有后续结果且本页不足时标注 `incomplete_results`。PubMed 的批量取详情和 DuckDuckGo News 的初始化都与搜索共用单源时限。Stack Overflow 的 `backoff` 对同一实例的后续请求生效。
- HTML 搜索依赖站点的结果结构。页面缺少可识别的结果或无结果提示时返回响应错误。网页源只解析静态响应。通过 `impers` 搜索时仅支持 GET。
- 新增来源用[同一组样例](../tests/fixtures/parity/search/catalog.json)检查请求和结果。Python 和 Node 都回放 28 个免配置来源，另 5 个来源通过 Node 专用传输回放合成响应。真实授权、配额、站点变化和宿主可达性需要单独验证。

## 怎样复核

1. 从仓库根在 Python 开发环境运行 `python3 -m pytest tests/test_typescript_parity.py -q`。[参考测试](../tests/test_typescript_parity.py)从 `AgentRuntime.search_detailed` 进入，在 HTTPX 层返回合成响应，保留客户端请求构造、模型校验、投影、归并和计数。
2. 在 `typescript/` 运行 `npm ci --ignore-scripts`、`npm run typecheck`、`npm test` 和 `npm run test:pack`。最后一步将真实归档独立安装，分别用 `require` 和静态 `import` 回放同一批样本。运行及声明文件均从安装包解析。
3. [基准样本](../tests/fixtures/parity/search/crossref-paper.json)提供请求、响应和完整预期。[边界样本](../tests/fixtures/parity/search/crossref-cases.json)沿用基准请求和 HTTP 外层，逐项替换 `message` 和预期。其他来源和[多源样本](../tests/fixtures/parity/search/multi-cases.json)逐一列出所有 HTTP 交换。按来源和各自的请求顺序核对次数、方法、路径、参数、结果及错误。两端分别验证，不用一端的输出生成另一端的预期。
4. `python3 -m pytest tests/test_sdk.py -q` 从 Python SDK、CLI 和 HTTP 三个入口分别回放[搜索样本](../tests/fixtures/parity/search/detailed.json)和[抓取样本](../tests/fixtures/parity/fetch/detailed.json)。Node 的源码及安装包测试使用相同样本。比较时只转换字段命名并单独检查耗时和实际取得时间，来源和值均保留。

## 详细模式

[共用输入和结果](../docs/search-fetch.md)以 Python 的 snake_case 为准，Node 的属性名和 `fieldSources` 中的字段名使用 camelCase。来源 ID、消息码、错误码保持一致。归并时保留首个有效值，其他来源只补缺失字段，保留零和布尔假值。不同来源的引用量分别存放。

| 行为 | Python SDK、HTTP 和 CLI | Node.js SDK |
|---|---|---|
| 选择结果 | SDK 直接返回详细结果，HTTP 用 `detailed`，CLI 用 `--detailed` | `detailed: true` 选择详细返回类型。常规搜索仍要求领域且上限为 100 |
| 搜索与筛选 | 详细模式 1–50 条。点名时推断领域，未点名默认 `web` | 同一上限，点名时可推断领域，未点名时必须指定已实现的领域 |
| 统计 | 详细搜索提供逐源命中量和本次合并统计。CLI 和 Python 可另查收录量 | 详细搜索使用同一统计口径，未实现独立的全库统计调用 |
| 抓取 | 可复用同一实例内的缓存，标注历史快照和上游截断 | 不缓存正文。Wayback 只读取已有快照，`meta.archived`、`archiveUrl` 和 `archivedAt` 记录快照信息。响应过大时报错 |
| 指定 `builtin-fetch` 的目标站响应 | 206、带 `Content-Range` 的 200、404 和空正文归为无效响应。401、403 归为策略拒绝，5xx 可重试 | 对照[同一组失败样本](../tests/fixtures/parity/fetch/rejected.json)检查错误码、来源和重试标记。下表中的搜索 API 状态处理只适用于搜索请求 |
| 指定 `builtin-fetch` 的 429 | `provider` 标明抓取源，`retry_after_seconds` 取目标站的等待时间，未知时为 `None`。未给出正数等待时间时，抓取器可按原有策略在内部重试 | 同一[限流样本](../tests/fixtures/parity/fetch/rate-limited.json)，`fetchProvider` 为 `'builtin-fetch'`，`provider` 为 `undefined`。搜索错误的 `provider` 仍为 `SourceId \| undefined`。`retryAfterSeconds` 未知时为 `undefined`。不自动重试 |

普通搜索和抓取沿用 v3.4.0 忽略宿主上下文的行为，如 `requestId`、`traceId` 和 `metadata`。详细模式拒绝未声明的选项。两种模式都拒绝跨入口参数、`cursor`、`filter`、`filters` 和已知错拼（`detaled`、`yearForm`、`maxChar`）。例如误把 HTTP 的 `open_access` 传给 Node 会报 `invalid_request`，请改用 `openAccess`。Node 不转换数字或布尔字符串。参见[普通 HTTP 输入兼容范围](../docs/search-fetch.md#兼容边界)。

## Crossref 的判断顺序

| 阶段 | 可观察结果 | 例子和验证位置 |
|---|---|---|
| HTTP 响应与集合 | JSON 解析失败、`message.items` 缺失或不是数组、数组中有非对象条目时，单源查询报 `invalid_upstream_response`。空数组有效 | [共享样本](../tests/fixtures/parity/search/crossref-cases.json)、[客户端测试](test/client.test.ts) |
| 单条解析 | Python `PaperResult` 接受空引用次数。单条的作者列表为 `null` 等错误会丢弃该条，其余记录重新连排 | `null-citation-keeps-item-without-abstract`、`null-author-drops-only-that-item` |
| 结果字段校验 | 对已解析的记录，缺失、为 `null` 或格式错误的 DOI、重复作者、年份越界、负引用次数、过长题名等会使整页失败。先检查 Python 的模型约束，再转换展示文本 | [Python 投影](../src/souwen/providers/information_sources/crossref/source.py)、[模型约束](../src/souwen/platform/provider_spi/dto.py)、[TS 适配器](src/providers/crossref/source.ts) |
| 合并与计数 | `returned` 统计通过解析的本页条数，先于合并。零命中与未知分开，`matched` 不跨源求和。限定在已验证的 JSON 数值样本 | `P02-empty-reported-zero`、`P02-empty-unknown-total`、`duplicate-doi-retains-first-record-and-counts-both` |

## 其他来源及多源行为

| 场景 | 支持范围与取舍 | 复查入口 |
|---|---|---|
| OpenAlex | 默认论文第二源，支持无 DOI 的 OpenAlex 标识、倒排摘要、作者与年份。`results` 必须是数组，允许空数组。单页超过 200 条或异常展开的摘要会被拒绝，避免不受限的归并和内存开销 | [共享样本](../tests/fixtures/parity/search/openalex-cases.json) |
| IETF | 只在点名时执行。按 RFC 编号、草案名或标题构造请求。有效 RFC 和草案的 `metadata.openAccess` 为 `true`，表示文档公开可读，具体许可需查原文。未知修订号回退文档页，忽略不可信的上游直链 | [共享样本](../tests/fixtures/parity/search/ietf-cases.json) |
| GitHub | 搜仓库，保留中文多词扩展和普通多词初查无结果时的一次补查。仅在 `incomplete_results` 明确为假时采用总数。凭据型链接被过滤 | [共享样本](../tests/fixtures/parity/search/github-cases.json) |
| 归并与回退 | 复用 Python 的 DOI 冲突优先规则、标识符补齐和 RRF 排序。仅默认选源允许提前收齐，点名多源等待全部或到期。限流从收到响应开始，普通失败连续三次后延后 600 秒 | [调度测试](test/multi.test.ts)、[归并代码](src/search/merge.ts) |
| 静态正文 | 需要显式开启，公开目标逐跳复核并绑定 IP。按 Unicode 码点续读，每次重新请求，不复用 Python 的多出口和缓存。纯文本在详细模式下先去掉首尾空白，普通模式保留原始偏移。HTML 解析器不同，段落空白可能不同 | [连接、正文与分页测试](test/fetch.test.ts)。站点或宿主环境变化时应另做实测 |
| 正文 DNS | TS 默认使用系统解析，拒绝含保留地址的结果。可在实例上设置 `fetchDnsServers`，仅用于公开网页读取。Python 的网卡、源 IP、DNS 和 Hosts 选项由 Python 运行时管理 | [Fake-IP 配置示例](README.md#在-fake-ip-网络中读取网页)及[解析测试](test/fetch.test.ts)。复查混合地址、重定向、取消和超时 |

## 有意保留的差异和复查条件

| 行为 | TS 选择及原因 | 验证与重新评估条件 |
|---|---|---|
| 空摘要 | Python 的空字符串在公开返回中用 `null` 表示。Python 对照层只对该字段作这一转换 | 缺摘要样本。变更空值契约时同时复核两端、声明和调用者 |
| 展示文本 | Python 只移除几种摘要 JATS 标签。TS 另将题名、作者和摘要的常见标记转为文本，忽略注释、脚本和样式内容，拒绝可识别的标记型 DOI。调用方仍须按文本渲染 | [文本用例](test/crossref.test.ts)。增加标记格式、出现科学表达式误判时补样本 |
| 重定向和重试 | Python 传输可跟随跳转、按配置重试。TS 只访问预定接口，3xx 返回 `invalid_upstream_response`，不自动重试传输错误。GitHub 的二次检索只由空结果触发。404 沿用 Python 的继续解析策略 | [默认传输测试](test/transport.test.ts)及客户端状态码测试。改变网络策略前评估宿主预算和来源响应 |
| 响应格式与大小 | TS 按请求检查 JSON、XML 或 HTML。ERIC 也接受 `text/plain` 标记的 JSON。解压后上限为 4 MiB，分别以 `unsupported_media_type` 和 `payload_too_large` 区分。默认传输在读取时限制，注入传输也须限制字节数和释放连接 | 默认传输覆盖恰好 4 MiB 及超出 1 字节，客户端覆盖注入传输。按实际来源和平台上限复查 |
| 身份与错误 | 无 `mailto` 参数时两端使用 `SouWen/1.0`。TS 不读取 Python 配置。401/403 对外归为 `provider_unavailable`，Python 单源可报 `invalid_config`。宿主可用 `SouWenError` 报告策略拒绝等分类 | 共享请求、传输测试与客户端测试。增加认证来源、配置或错误分类时复核 |
| 截止、取消与健康状态 | TS 默认总预算 25 秒、单源 10 秒。用户取消返回 `cancelled`，不更新健康状态。单源到期返回 `deadline_exceeded`，传输晚到的成功和失败均忽略。宿主负责执行实际 HTTP 中止 | [调度测试](test/scheduling.test.ts)和传输测试。新增并发来源时复测提前收齐、部分成功和取消 |
| 字符与数字 | JS 的小写转换、空白定义与 Python `casefold`、`strip` 有差别。JS 的 JSON 数字不能保留所有 Python 整数精度及整数和浮点的原始词法差异 | [归并逻辑](src/search/merge.ts)。扩展来源时使用非 ASCII、混合空白和大数样本复核 |

修改来源时同时复核样本、注册顺序、能力表与实际归档。宿主实测应分别记录类型检查、生产裁剪和网络结果。
