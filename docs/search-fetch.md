# 搜索与抓取的输入、结果和统计

这份说明对应当前源码中的详细模式。已发布的 v3.4.0 仍可按原方式使用。试用新功能时，在仓库根目录用 Python 3.10+ 的虚拟环境执行 `python -m pip install .`。需要 HTTP 服务时改用 `python -m pip install ".[server,tls,web,robots,scraper]"`。Node.js 22+ 使用[本地构建的归档](../typescript/README.md#安装)。

## 选择调用方式

| 入口 | 搜索和抓取 | 查看能力，无需发起上游请求 |
|---|---|---|
| Python SDK | `await client.search(...)`、`await client.fetch(...)` 直接返回有类型的详细结果 | `client.sources()` |
| CLI | `souwen search ... --detailed`、`souwen fetch ... --detailed` 输出详细 JSON | `souwen sources --json` |
| HTTP | 向 `POST /search` 或 `POST /fetch` 的 JSON 请求体传入 `"detailed": true` | `GET /sources?detailed=true` |
| Node.js SDK | `client.search({ ..., detailed: true })`、`client.fetch({ ..., detailed: true })` | `client.capabilities` |

SouWen 在项目内定义这套字段和统计口径。Python、CLI 和 HTTP 共用[输入模型](../src/souwen/inputs.py)与[结果模型](../src/souwen/results.py)。Node 独立实现[同一组语义](../typescript/src/types.ts)，属性名按 JavaScript 习惯使用 camelCase，错误码、消息码和来源 ID 保持原拼写。双方用同一组样本验证[多源搜索](../tests/fixtures/parity/search/detailed.json)和[正文续读](../tests/fixtures/parity/fetch/detailed.json)。HTTP 的请求模型和响应类型也可在服务开启文档时通过 `/docs` 和 `/openapi.json` 查看。

### 从一次检索开始

以下示例都明确查询 Crossref 和 OpenAlex，最多交付两条去重记录。调用时，检索词会发送给所选来源。

```bash
souwen search "optics" --provider crossref,openalex --limit 2 --detailed
souwen fetch "https://example.org/article" --max-chars 1000 --detailed
```

HTTP 沿用[现有鉴权](../README.md#http-api)。以下两个请求体分别用于 `POST /search` 和 `POST /fetch`。示例网页地址须替换为实际要读的公开 URL。

```json
{"query":"optics","providers":["crossref","openalex"],"limit":2,"detailed":true}
```

```json
{"url":"https://example.org/article","max_chars":1000,"detailed":true}
```

```python
import asyncio

from souwen import SouWen, SouWenError


async def main():
    async with SouWen() as client:
        try:
            result = await client.search("optics", providers=["crossref", "openalex"], limit=2)
        except SouWenError as exc:
            print(exc.code, exc.provider, exc.failures, exc.retry_after_seconds)
            return
        print(result.stats.returned, result.stats.duplicates, result.meta.failed)
        for hit in result.items:
            print(hit.title, hit.url, hit.sources, hit.citation_counts)
        for message in result.messages:
            print(message.code, message.message)


asyncio.run(main())
```

使用 `result.model_dump(mode="json")` 取得可直接序列化的字典，或用 `result.model_dump_json()` 得到 JSON 字符串。客户端构造时复制配置，可以显式传入 `SouWen(config=SouWenConfig(...))`。同一事件循环内可并发调用、复用客户端。退出 `async with` 或调用 `await client.aclose()` 会停止接收新请求，等待在途请求结束并释放本实例的资源。

```ts
import { SouWen } from 'souwen'

const client = new SouWen()
const result = await client.search({
  query: 'optics', providers: ['crossref', 'openalex'], limit: 2, detailed: true,
})
console.log(result.stats, result.meta.failed, result.messages)
for (const hit of result.items) console.log(hit.title, hit.sources, hit.citationCounts)
```

Node 当前实现 Crossref、OpenAlex、IETF 和 GitHub 搜索。读取网页时须显式创建 `new SouWen({ allowPublicFetch: true })`，只支持 `builtin-fetch` 直连公开静态网页。具体差异见[兼容性说明](../typescript/compatibility.md)。

## 查一个编号，或先预览选源

以下命令使用当前源码。旧版 HTTP 可能忽略新字段并实际发送检索词。需要只预览时，先确认 CLI 的 `search --help` 列出了 `--explain`，或通过 `GET /sources?detailed=true` 确认服务返回 `search_matches`。安装版的版本号可能和开发版相同。

```bash
souwen search "RFC 8200" --match rfc --explain --json
souwen search "RFC 8200" --match rfc --detailed
souwen search "10.1038/nature14539" --match doi --detailed
souwen search "1706.03762v2" --match arxiv --detailed
souwen search "optics" --domain paper --year-from 2020 --no-open-access --explain --json
```

预览只读取配置和声明，无需访问上游。CLI 用 `--explain`，HTTP 在 `POST /search` 传 `{"query":"RFC 8200","match":"rfc","explain":true}`。Python 客户端调用同步方法 `client.explain("RFC 8200", match="rfc")`，执行时改用 `await client.search("RFC 8200", match="rfc")`。Node 示例见 [SDK 指南](../typescript/README.md)。MCP 的 `search` 接受同名的 `match`、`providers`、筛选条件和 `explain`，返回计划 JSON 文本或带编号的结果。

计划提供领域 `domain`、匹配方式 `match`、上限 `limit`、生效条件 `filters`、候选顺序 `eligible` 和按来源列出的排除原因 `excluded`。例如 `unsupported_filter` 表示不支持全部条件，`unsupported_match` 表示不支持该编号，`not_default` 表示未进入该域候选列表，`missing_configuration` 和 `disabled` 要检查配置。手动点名时只看这些来源。计划不探测实时连通性，实际参与者以详细结果的 `meta` 为准。空候选可以预览，执行时会报错。HTTP 的 `explain`、`diagnostics`、`detailed` 只选一个，CLI 预览不能同时用 `--stats` 或 `--detailed`。

| 模式 | 接受的值 | 匹配和选源 |
|---|---|---|
| `text`（默认） | 任意普通检索词 | 保留来源原生语法。仅输入编号不会自动改变领域或变成严格查号。 |
| `rfc` | `8200`、`RFC 8200`、`RFC-08200` | 将编号规范化为 `rfc8200`，自动选择 IETF，核对返回的标准编号。 |
| `doi` | 单个裸 DOI、`doi:` 前缀或 DOI 解析器链接 | 按论文候选顺序在 Crossref、OpenAlex、DataCite 中选择可用来源，用详情接口读取并忽略大小写核对 DOI。Node 支持前两个。 |
| `arxiv` | `1706.03762`、`arXiv:1706.03762v2`、`hep-th/9901001` | Python 通过 arXiv 的 ID 列表查询。给出版本时须完全匹配，不指定时允许返回同一论文的版本号。 |

明确查号时使用 `paper` 领域，不能同时加文本筛选。可以进一步点名支持该编号的来源。来源返回其他编号记作该源响应异常，不会改查相近标题。DOI 详情返回 404 时该来源成功返回空页，详情接口没有报告检索命中总数。多个来源分别保留证据，同一 DOI 只交付一条。

## 搜索输入

| Python / HTTP | CLI | 约束 |
|---|---|---|
| `query` | 第一个位置参数 | 1–4096 个 Unicode 码点，先检查长度，再去掉首尾空白。拒绝空白检索词 |
| `providers` | `--provider` | 可选的同领域来源 ID 列表，1–10 项，不能重复。CLI 支持逗号分隔或重复传参 |
| `domain` | `--domain` | 关键词默认 `web`，点名时推断领域，精确编号走 `paper`。Node 普通关键词检索需给出 `paper` 或 `code` |
| `limit` | `--limit` | 详细模式为 1–50 的整数，默认 8。上限作用于合并后的结果 |
| `language` | `--language` | 两个英文字母，转为小写，例如 `zh`、`en`。筛选文献语言 |
| `year_from`、`year_to` | `--year-from`、`--year-to` | 1–9999，含边界，可只设一端 |
| `open_access` | `--open-access`、`--no-open-access` | 布尔值。省略时两类都可以返回 |
| `resource_type` | `--resource-type` | 来源支持的资源类型，例如 `article` |

HTTP 客户端希望按来源推断领域时，省略 `domain`。例如只指定 `providers: ["crossref"]` 会推断为 `paper`。显式传入 `web` 则与来源冲突，服务返回 422。OpenAPI 的字段说明列出推断规则，没有固定的默认领域。

最后四行是文献筛选条件，当前由 OpenAlex 支持。传 `domain="paper"` 可按能力自动选源。手动点名时，每个来源都须支持全部筛选条件，否则在发送前拒绝整次查询。用 `search_filters` 和 `search_matches` 查看各源条件及精确查询类型，Node 对应 `capabilities.searchFilters` 和 `capabilities.searchMatches`。

先把筛选条件发给上游，收到记录后再逐条核对，只有可验证的匹配记录进入归并。条件冲突优先于缺字段，同一条只计一次。CLI 和 MCP 的文本结果会说明各源排除的条数与原因。程序需要这些计数时使用详细结果的 `messages`。未筛选的查询继续保留字段不全的记录。MCP 的 `souwen://sources` 资源列出支持的查号方式和筛选条件。

```bash
souwen sources openalex --json
souwen search "optics" --provider openalex --year-from 2020 --language en --open-access --detailed
```

查询字符串使用各来源自身支持的语法。限定字段、布尔表达式等高级写法可能只对特定来源生效。抓取接受 URL，返回的 `meta.language` 表示页面提供的语言信息，不会翻译正文。

## 搜索结果和完整性

先检查 `meta`，再读 `counts` 和 `stats`。一次成功检索的范围限于选中的来源和取得的记录。即使没有失败，也无法据此判断全网或各来源的全部匹配项都已取得。

| 字段 | 解释 |
|---|---|
| `meta.requested`、`attempted` | 本轮候选来源、已进入执行的来源。后者按来源计数，同一来源内部可能请求多次 |
| `meta.succeeded`、`failed`、`partial` | 成功的来源、失败的来源及原因、有成功也有失败。成功源可以返回零条。限流冷却期的来源可直接列入失败，不再请求 |
| `meta.skipped`、`cancelled` | 默认选源已取得足量结果时，分别记录未启动和已启动后取消的来源。点名检索不因条数足够提前收尾 |
| `counts[]` | 每个成功源各一行。`returned` 是该源本页通过解析和筛选核验的条数，`matched` 是上游报告的命中量。缺失时为 `null`，真实零命中保留 `0` |
| `counts[].status`、`relation` | `reported` 有上游数字，`unknown` 缺少可信数字，`unsupported` 未提供此统计。关系为精确值 `eq`、下界 `gte`、估计值 `estimate` 或 `null` |
| `stats` | `received` 为各源本页条数之和，`unique` 为去重后条数，`duplicates = received - unique`，`returned` 为实际交付条数，`omitted = unique - returned`，`duration_ms` 为本次执行耗时 |

Crossref 的 `message.items` 和 OpenAlex 的 `results` 必须是数组。`[]` 表示本页为空，字段缺失或类型错误则记为该来源失败，即使 HTTP 状态为 200。部分来源失败时，`counts` 只统计成功来源，`meta.partial` 为真。所有来源都失败时返回错误。

在[离线样本](../tests/fixtures/parity/search/detailed.json)中，两个来源分别报告命中 7、11 条，本页各交回 2 条。4 条中有 1 条重复，剩下 3 条，受 `limit=2` 限制交付 2 条，另有 1 条未交付。两个来源覆盖范围可能重叠，不能把 7 和 11 加起来当作去重总量。

`items[]` 包含 `id`、`rank`、`title`、`url`、`snippet`、`authors`、`year`、`identifiers` 和 `sources`。`metadata` 保留可核实的类型、自然语言、开放获取状态、引用量、期刊、出版方和发表日期。日期按来源精度保留年、年月或年月日。代码仓库的星标、分叉、编程语言、许可证、主题、更新时间和存档状态位于 `metadata.repository`。未知的标量保留 `null`，不直接透传源响应。

合并重复记录时按选源顺序保留首个有效值。后续记录补上的字段在 `field_sources` 标注来源，标识符取并集。不同来源的引用量分别保留在 `citation_counts`，包括 `0`。程序可按来源单独使用，避免把同一次引用算多次。

两条论文都有 DOI 时，优先按 DOI 判断。仅大小写不同的 DOI 会合并为一条记录，`identifiers` 保留两种写法和原站编号。DOI 不同时，即使题名和年份相同也分开返回。缺少摘要的 PubMed 记录仍可返回，`snippet` 为空时可用 `url` 继续查阅。来源只给出 `2024-03` 时，`metadata.published_date` 保留到月，不补成 3 月 1 日。

Crossref 按 `published-print`、`published-online`、`published`、`issued` 的顺序读取发表日期。只有 `created` 时，详细结果的发表年和日期留空，可由其他来源补齐。紧凑结果仍可用创建年作显示回退。合并时，已有发表年与其他来源的日期年份不符就跳过该日期，继续检查其他字段。

OpenAIRE 的 `id` 可使用小写 DOI，`identifiers` 另保留原站编号和 DOI 的原始写法。DataCite 和 Figshare 从列表响应读取发表日期和摘要，不逐条请求详情。创建、修改时间和方法说明不用于填补发表日期或摘要。

独立查询全库收录量用 `await client.stats("openalex")` 或 `souwen stats openalex --json`。查询特定检索词的命中量用 `await client.stats("openalex", query="optics")` 或 `souwen stats openalex --query optics --json`。已完成的检索直接读 `counts`，无需为统计重复检索。详见[统计单位和缓存](cli.md#查收录量和命中量)。

## 抓取与续读

传入公开 HTTP(S) 地址 `url`，可指定一个抓取源 `provider`。从 `start=0` 开始，`max_chars` 默认 20,000，详细模式允许 1–200,000。CLI 对应 `--provider`、`--start` 和 `--max-chars`。位置和长度按 Unicode 码点计，包含非 BMP 字符时请直接使用 `next_start`。

`builtin-fetch` 在详细模式下先去掉纯文本正文的首尾空白，再计算总长度和分页位置。声明为 `UTF-16` 且带字节顺序标记（BOM）时，开头的标记用于选择字节序，不计入正文。声明为 `UTF-8`、`UTF-16LE` 或 `UTF-16BE` 时，开头的 `U+FEFF` 也计入正文。Node 普通模式保留原有解码方式和首尾空白，续读时请沿用同一模式。

```python
async def read_pages(client, url):
    start = 0
    while True:
        page = await client.fetch(url, start=start, max_chars=1000)
        yield page
        if page.next_start is None:
            break
        start = page.next_start
```

- `title`、`url`、`content`、`sources` 和 `egress` 说明实际取得的正文、最终地址、成功来源和出口。`meta.requested_url` 是原请求地址，`meta.attempted` 记录取得该份正文时尝试的来源。
- `stats.returned_chars` 是本页长度，`total_chars` 是已取得的全文长度。`next_start` 为 `null` 表示已读完这份内容。`truncated=true` 表示原站内容在取得时就被截断，继续翻页也只能读到已取得的部分。
- `meta.quality` 评估整份提取文本，短于 200 个码点时标记为 `low`。正文质量低或上游截断时 `meta.partial` 为真。分页本身不会改变质量判断。
- `meta` 还提供可取得的正文格式、媒体类型、编码、作者、站点、语言、发表日期和取得时间。历史快照用 `archived`、`archived_at`、`archive_url` 单独标注。快照日期和文章发表日期分开。
- Python 客户端和 HTTP 服务可在同一实例内复用正文，`meta.cached` 表示本页是否命中缓存。续读时保持原 URL 和来源不变。CLI 每次独立执行，Node 每次重新读取，期间网页可能变化。
- 正文抓取请求整页。收到 HTTP 206 或带 `Content-Range` 的 200 时，该次读取失败，局部正文不进入缓存。自动选源时仍可能从其他来源取得正文，检查 `sources` 确认实际来源。

## 附加消息与错误

成功响应的 `messages` 是数组，每项包含稳定的 `code`、级别 `level` 和可展示的 `message`。多个情况可同时出现。程序按代码处理，避免解析展示文字。

| 消息码 | 调用方应检查什么 |
|---|---|
| `partial_results`、`early_stop` | 失败详情，或因收齐而跳过及取消的候选 |
| `incomplete_results` | 上游明确报告结果不完整，例如 GitHub 的 `incomplete_results: true`。搜索的 `meta.partial` 仍只表示有来源成功、也有来源失败 |
| `records_dropped` | 有来源在解析列表时丢弃记录，消息说明来源和条数。当前覆盖 GitHub、Crossref、OpenAIRE、DataCite、Figshare 中可计数的解析损失 |
| `filter_mismatch`、`filter_unverified` | 条件冲突、缺少核实字段。读取 `provider` 和 `count` 获取来源与条数。若本页均被排除，不报告 `no_results` |
| `more_matches`、`result_limit` | 上游命中量超过本页取得的条数（含已知解析损失及筛选排除），或本次去重后仍有记录超过返回上限 |
| `no_results` | 成功的来源均无可交付记录，且没有上述不完整或解析损失信号。仍需查看是否有来源失败 |
| `archive_snapshot`、`low_quality` | 快照时间及提取质量 |
| `source_truncated`、`more_content` | 原文已被截断，或当前已取得的正文还有下一页 |

请求无效或全部来源失败时，Python 和 Node 抛出 `SouWenError`。CLI 把 JSON 错误写到标准错误，HTTP 返回相应的 4xx 或 5xx。关注 `code`、`provider`、`retryable` 和 `retry_after_seconds`，多源失败列表在 SDK 异常的 `failures` 或 JSON 的 `failed`。限流等待时间有据可查时，HTTP 429 同时给出 `Retry-After`。HTTP 鉴权和服务限流沿用原有的服务错误格式。

多源搜索全部失败且原因不同时，详细错误在对应的限流来源下保留已知等待秒数。其他来源可能因解析失败而无法交付，整次请求没有统一等待时间。

指定 `builtin-fetch` 时，目标站的 401、403 归为 `policy_blocked`，404、局部响应和空正文归为 `invalid_upstream_response`，不支持的 PDF 和二进制内容归为 `unsupported_media_type`。这些错误不建议原样重试。目标站的 5xx 归为可重试的 `provider_unavailable`。可对照[抓取失败样本及服务响应状态](../tests/fixtures/parity/fetch/rejected.json)。

指定 `builtin-fetch` 抓取网页时，目标站返回的 `Retry-After` 可以是秒数或 HTTP 日期。已到期的日期和明确给出的零秒都按 `0` 秒处理。普通和详细 HTTP 429 响应都将可用的等待秒数向上取整，至少为 `1`，写入 `Retry-After` 响应头。目标站未提供有效等待时间时，两种模式均省略该头。可查看[各入口共用的限流样本](../tests/fixtures/parity/fetch/rate-limited.json)。

## 兼容边界

Python 包根的 `search()` 和 `fetch()` 仍返回文本。CLI 默认文本和 `--json`、HTTP 默认紧凑响应及 Node 默认返回结构继续可用。HTTP 查询预览要使用规范字段和类型。详细模式直接带逐源统计，CLI 无需再加 `--stats`。MCP 继续使用原有两个工具。

新代码请按 OpenAPI 传 JSON 数字和布尔值。普通模式指省略 `detailed` 或传布尔值 `false`。相较 v3.4.0，以下旧写法仍可使用：

- 普通 HTTP 的 `limit`、`start`、`max_chars` 沿用旧版对整数字符串的解析，例如 `"2"`、`" 2 "`、`"2.0"`，转换后仍检查范围。搜索的 `diagnostics` 接受 `"true"/"false"`、`"yes"/"no"`、`"on"/"off"`、`"1"/"0"`、`"t"/"f"` 和 `"y"/"n"`，字母不区分大小写。仅兼容字符串写法，整数位置不接受 JSON 浮点数或布尔值，布尔位置不接受 JSON 数字。
- 普通 HTTP 和 Node 会忽略调用方附带的上下文，例如 `requestId`、`traceId` 和 `metadata`。这些字段不会改变查询或转发给来源。HTTP 追踪请用 `X-Request-ID` 请求头。详细模式拒绝所有未声明的字段。
- 两种模式都会拒绝用错入口的参数、`cursor`、嵌套的 `filter` 或 `filters`，以及 `year_form`、`detaled`、`max_char` 等已知错拼。普通模式无法识别任意拼写错误。需要逐项核对字段名时，请使用详细模式。

详细模式始终要求规范类型。`detailed` 开关和新增筛选在两种模式下都严格校验。例如普通 HTTP 可以同时使用 `"limit":"2"` 和 `"open_access":false`，但 `"open_access":"false"` 或 `"yearFrom":2020` 会在查询前报错。Node 要求原生数字和布尔值，使用 `openAccess`、`yearFrom` 等拼写。CLI 按参数声明转换，参数错误退出码为 2。Node 普通搜索上限仍为 100，详细模式与其他入口一致。

Node 的 `error.provider` 保持搜索源类型 `SourceId | undefined`。内置抓取器遇到目标站 429 时，Node 的 `error.fetchProvider`、Python SDK 和 CLI JSON 的 `provider` 为 `builtin-fetch`。普通 HTTP 响应仅在 `detail` 中标明来源（`builtin-fetch: rate_limited`），没有独立的 `provider` 和 `retry_after_seconds` 字段。详细 HTTP 响应另含 `provider` 和原始等待秒数 `retry_after_seconds`，例如等待 2.5 秒时响应头为 `3`，响应体保留 `2.5`。等待时间未知时，Python SDK 返回 `None`，CLI JSON 和详细 HTTP 返回 `null`，Node 的 `retryAfterSeconds` 为 `undefined`。
