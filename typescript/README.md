# SouWen for Node.js

在 Node.js 22 及以上版本的服务端项目中调用 `search` 和 `fetch`。TypeScript 实现直接运行在宿主进程，无需另装 Python、启动子进程或部署 SouWen 服务。提供 CommonJS 与 ESM 入口及各自的类型声明。

## 安装

GitHub Actions 将验收过的 `.tgz` 和包含其摘要的 `SHA256SUMS` 附到同一个 [GitHub Release](https://github.com/BlueSkyXN/SouWen/releases)。包保留 `private: true`，不上传到 npm 注册表。在应用根目录运行以下命令安装 v3.4.0。

```bash
npm install --ignore-scripts https://github.com/BlueSkyXN/SouWen/releases/download/v3.4.0/souwen-3.4.0.tgz
```

试用尚未发布的代码时，可从本仓库的 `typescript/` 目录构建并保留经过安装测试的归档。

```bash
npm ci --ignore-scripts
SOUWEN_PACK_OUTPUT="$(mktemp -d)" npm run test:pack
```

将输出中 `Verified archive` 指向的文件放到应用的 `vendor/` 目录，在应用根目录运行以下命令。

```bash
npm install --ignore-scripts --no-audit --no-fund ./vendor/souwen-3.4.0.tgz
```

当前源码使用 `parse5` 解析 HTML，使用 `saxes` 解析 Atom、RSS 和其他 XML，两者按需加载。它们的传递依赖为 `entities` 和 `xmlchars`。首次安装需要能取得这些依赖，已有完整 npm 缓存时可加 `--offline`。在应用中保留锁文件和归档，避免依赖开发机的绝对路径。

## 搜索

```ts
import { SouWen, SouWenError } from 'souwen'

const client = new SouWen({ timeoutMs: 8000, providerTimeoutMs: 4000 })
try {
  const result = await client.search({
    domain: 'paper',
    query: 'optical network reliability',
    limit: 5,
  })
  for (const item of result.items) console.log(item.title, item.url, item.sources)
  if (result.meta.partial) console.log(result.meta.failed)
} catch (error) {
  if (!(error instanceof SouWenError)) throw error
  console.log(error.code, error.retryAfterSeconds)
}
```

CommonJS 写法为 `const { SouWen, SouWenError } = require('souwen')`。两个入口共享同一组类。导入、构造及查看 `client.capabilities` 均不联网，执行查询时会把关键词发送给所选来源。

| 用途 | 参数 | 实际选择 |
|---|---|---|
| 论文 | `domain: 'paper'` | 默认 Crossref、OpenAlex，按标识符去重，综合排名后截取 |
| 指定论文源 | `domain: 'paper', providers: ['crossref']` | 仅请求点名来源 |
| RFC 和互联网草案 | `domain: 'paper', providers: ['ietf']` | 仅在点名时查询 IETF Datatracker |
| 代码仓库 | `domain: 'code'` | GitHub 仓库检索。中文普通多词会扩展搜索范围，英文普通多词首查为空时最多补查一次 |

- 常规模式下 `domain` 必填。`query` 在去除首尾空白前最多 4096 个 Unicode 码点。`limit` 默认为 8，取值 1–100。显式来源需非空、无重复、与领域一致。未知来源在请求前整体拒绝。
- `items` 是合并后的结果。`counts` 按成功来源给出合并前的 `returned` 和上游命中量 `matched`。零表示来源报告零命中，`null` 表示缺少可信命中量。各源命中量不能相加作为去重总数。
- 部分来源失败时读取 `meta.failed`。全败会抛出 `SouWenError`，按 `code` 分类，必要时检查 `failures`。遇到 `rate_limited` 可读取 `retryAfterSeconds`，复用实例以遵守冷却时间。
- 搜索错误的 `error.provider` 保持 `SourceId | undefined`。当前源码构建的 SDK 用 `error.fetchProvider` 单独标明抓取来源。网页抓取遇到 429 时，`error.fetchProvider` 标明本次使用的阅读器，`error.provider` 为 `undefined`。等待时间为 `0` 表示已到重试时间，`undefined` 表示没有可用的等待时间。
- 标题、作者、摘要和网页正文都来自外部。显示时使用文本节点或框架的文本插值，不要直接写入 `innerHTML`。

## 选择来源

以下扩展需要本地构建的 SDK。v3.4.0 正式归档只支持 Crossref、OpenAlex、IETF 和 GitHub 搜索。用 `client.capabilities.search` 查看本实例已启用的来源。实际访问情况见详细结果的 `meta.attempted`、`succeeded` 和 `failed`。

| 领域 | 关键词默认来源（按顺序） | 需要点名的来源 |
|---|---|---|
| `paper` | Crossref、OpenAlex | IETF、arXiv、DataCite、Zenodo、Hugging Face Papers、ERIC、Europe PMC、HAL、OSTI、OpenAIRE、Figshare、DOAJ、PubMed、IACR |
| `code` | GitHub | Stack Overflow |
| `web` | Yahoo! JAPAN、360、百度、Brave | Yahoo、SearXNG |
| `news` | Google News、Bing News、DuckDuckGo News | — |
| `book` | Library of Congress、Open Library、Internet Archive | — |
| `community` | 掘金、酷安（通过 DuckDuckGo 站点搜索） | — |
| `wiki` | 中文 Wikipedia | — |
| `patent` | — | EPO OPS、USPTO ODP、PatentsView |
| `videos` | — | YouTube |

完整来源 ID 见[来源表](compatibility.md#来源范围)。

```ts
const query = { query: 'optics', providers: ['datacite', 'zenodo'], detailed: true } as const
const papers = await client.search(query)
const answers = await client.search({ domain: 'code', query: 'async iterable', providers: ['stackoverflow'] })
```

32 个搜索源无需额外配置。另 5 个只在宿主为该来源提供 `sourceTransports` 后启用。未配置时，显式点名会在发请求前拒绝整次搜索。下例的宿主在调用时提供已获授权的 API Key，SDK 不读取环境变量。

```ts
import { SouWen, createFetchTransport } from 'souwen'

function patentClient(apiKey: string) {
  if (!apiKey) throw new Error('请先配置 USPTO API Key')
  const uspto = createFetchTransport((url, init) => fetch(url, {
    ...init, headers: { ...init.headers, 'X-API-Key': apiKey },
  }))
  return new SouWen({ sourceTransports: { uspto_odp: uspto } })
}
```

宿主按来源注入认证。EPO OPS 使用宿主管理的有效访问令牌，PatentsView 和 USPTO 使用各自的 API Key，YouTube 使用已开通配额的项目。SearXNG 传输收到相对路径 `/search?…`，须自行拼接受信任的实例地址并限制访问范围。不要从用户请求读取实例地址。各来源的专用传输遵守下文的取消、字节上限和重定向约定，失败时不会改走通用传输。

升级时请检查按 `SourceId` 或 `Domain` 穷举的类型映射。只展示部分来源的应用，可以用自身允许的 ID 联合类型声明标签表。自定义 `ApiTransport` 和 `ApiFetch` 要识别 `method` 及可选的字符串 `body`。Figshare、PatentsView 和酷安的站点检索使用 POST。可选的 Impers 传输只支持 GET。

## 结构化统计和附加信息

以下功能使用当前源码构建的归档。传入字面量 `detailed: true` 时，TypeScript 会推断出 `DetailedSearchResult` 或 `DetailedFetchResult`。搜索上限与 HTTP 和 CLI 的详细模式相同，默认 8 条，可选 1–50 条。点名来源后可以省略领域。

```ts
import { SouWen } from 'souwen'

const client = new SouWen()
const result = await client.search({
  query: 'optics', providers: ['crossref', 'openalex'], limit: 2, detailed: true,
})
console.log(result.counts, result.stats, result.messages)
for (const hit of result.items) {
  console.log(hit.metadata, hit.fieldSources, hit.citationCounts)
}
```

`stats.received` 是各来源本页解析出的条数之和。`duplicates` 是合并掉的重复数，`unique` 是去重后条数，`omitted` 是超出交付上限的条数，`returned` 是实际返回的条数。另查 `counts` 中各来源报告的命中量。收到 `more_matches` 表示来源报告的命中量超过了本页条数，收到 `result_limit` 表示本次已取得的去重记录还有一部分超出返回上限。

查看 `client.capabilities.searchFilters` 获取支持的条件。当前可以给 `providers: ['openalex']` 添加 `language: 'en'`、`yearFrom: 2020`、`yearTo: 2025`、`openAccess: false` 或 `resourceType: 'article'`。需要显式指定支持全部条件的来源。无法兑现的筛选会在请求前报错。

普通搜索和抓取会忽略宿主通过变量附带的上下文，如 `requestId`、`traceId` 和 `metadata`。详细模式拒绝未声明的字段。直接写 TypeScript 对象字面量时仍只传已声明的选项。两种模式都要求数字、布尔值使用原生类型，筛选字段使用 camelCase。把 HTTP 的 `open_access` 传给 Node 或把 `yearFrom` 写成 `yearForm` 都会在请求前报错。

在已开启网页读取的实例上使用 `fetch({ url, detailed: true, maxChars: 1000 })`。详细模式的 `maxChars` 范围为 1–200,000。`meta` 包含网页可提供的语言、作者、站点和日期，`stats.returnedChars` 按 Unicode 码点统计本页长度。质量根据整份正文判断，续读查看 `nextStart`。处理附加消息时使用 `messages[].code`。

## 读取公开静态正文

默认关闭。只有允许应用直接访问公开网站、且宿主支持 Node DNS 与套接字控制时，才设置 `allowPublicFetch: true`。由宿主负责授权和业务站点限制。

```ts
import { SouWen } from 'souwen'

const reader = new SouWen({ allowPublicFetch: true, timeoutMs: 8000 })
const page = await reader.fetch({ url: 'https://example.org/', maxChars: 1000 })
console.log(page.title, page.content)
if (page.nextStart !== null) {
  const next = await reader.fetch({ url: page.url, start: page.nextStart, maxChars: 1000 })
  console.log(next.content)
}
```

内置阅读器仅支持默认端口的 HTTP(S) 公开纯文本和静态 HTML。每跳校验全部地址，连接固定到已检查的 IP，最多 3 次重定向。传输和解压后的字节数分别限制为 4 MiB。不执行页面脚本，不接管登录、验证码、浏览器渲染或 PDF。正文为空、页面不可读或命中验证页时返回错误。

分页按 Unicode 码点。默认读取 20000 个码点，`nextStart: null` 表示末页。`truncated` 表示内容本身有截断，分页时是否还有下页以 `nextStart` 为准。每次调用重新读取，原网页变更可能使续页位置变化。

### 按需启用专项阅读器

`allowPublicFetch: true` 默认只启用 `builtin-fetch`。使用其他阅读器时，在实例的 `additionalReaders` 中授权，并在每次调用中指定 `provider`。省略 `provider` 始终使用内置阅读器。

```ts
const reader = new SouWen({ allowPublicFetch: true, additionalReaders: ['arxiv_fulltext'] })
const page = await reader.fetch({
  provider: 'arxiv_fulltext', url: 'https://arxiv.org/abs/1706.03762', detailed: true,
})
```

- `arxiv_fulltext` 仅接受 arxiv.org 的 HTTPS 摘要或 HTML 文章地址，读取相应版本的 HTML。没有 HTML 时不下载 PDF。
- `jina_reader` 将包括查询串在内的公开网址发送给 Jina Reader，返回 Markdown。请勿传入带签名、私密参数或内部标识的网址。
- `wayback` 将公开网址发送给 Internet Archive，只读取已有快照。详细结果用 `meta.archivedAt` 和 `meta.archiveUrl` 表示快照时间和地址。

专项阅读器拒绝跳转。SDK 分别校验目标地址和阅读服务的地址，直接连接使用经过检查的 IP。第三方如何获取原文由其自身网络策略决定。续读时请保留相同的 `provider` 和原始 `url`。若宿主不允许外发目标网址，保持 Jina 和 Wayback 关闭。

### 在 Fake-IP 网络中读取网页

SDK 默认使用系统 DNS。如果解析结果含 `198.18.0.0/15` 等保留地址，SDK 会返回 `policy_blocked`。从 v3.4.0 起，宿主可以为单个实例指定能返回真实公网地址的可信 DNS 服务器。示例中的环境变量由应用读取，填入管理员指定的 DNS 服务器 IP。

```ts
import { SouWen } from 'souwen'

const dnsServer = process.env.APP_FETCH_DNS
if (!dnsServer) throw new Error('请为 APP_FETCH_DNS 设置可信 DNS 服务器 IP')
const reader = new SouWen({ allowPublicFetch: true, fetchDnsServers: [dnsServer] })
const page = await reader.fetch({ url: 'https://www.rfc-editor.org/rfc/rfc8200.html' })
console.log(page.totalChars)
```

`fetchDnsServers` 接受非空的 IPv4 或 IPv6 地址列表，只影响网页读取。SDK 通过 [Node.js 独立解析器](https://nodejs.org/api/dns.html#class-dnspromisesresolver) 查询每次跳转的 A 和 AAAA 记录，不更改系统或其他客户端的设置。某一地址族没有记录时可使用另一族。查询出错、没有结果或任意地址受限时停止读取，不回退到系统 DNS。DNS 服务器应来自宿主配置，不能让外部请求指定。

## 按需增强

只需要默认传输和内置正文提取器时可跳过本节。以下依赖由应用选择安装，SDK 不会在运行时安装它们。每个客户端只选一种搜索传输、一个正文提取器，两者可以独立使用。缺少所选库时，工厂会报告 `unsupported_capability`。代理请求失败时不会自动改成直连。

| 用途 | 在应用内按需安装 | 从 `souwen/optional` 调用 |
|---|---|---|
| 连接已有 HTTP、HTTPS 或 SOCKS5 代理 | `npm install undici@7.30.2` | `await createProxyTransport(proxyUrl)` |
| 通过 Rust 原生模块访问搜索 API | `npm install impit@0.14.10` | `await createImpitTransport()` |
| 调用本地 libcurl | `npm install impers@0.1.6` | `await createImpersTransport()` |
| 提取文章正文 | `npm install defuddle@0.19.13 linkedom@0.18.12` | `await createHtmlExtractor('defuddle')` |
| 使用 Mozilla Readability | `npm install @mozilla/readability@0.6.0 linkedom@0.18.12` | `await createHtmlExtractor('readability')` |
| 使用 Trafilatura Core | `npm install @markdownee/trafilaturacore@0.8.11 linkedom@0.18.12` | `await createHtmlExtractor('trafilatura')` |

在服务启动时创建客户端并复用，结束时关闭代理。下面的例子使用 Undici、Defuddle 和 linkedom。代理地址来自服务端可信配置，请勿交给调用者指定或写入日志。

```ts
import { SouWen } from 'souwen'
import { createProxyTransport, createHtmlExtractor } from 'souwen/optional'

const htmlExtractor = await createHtmlExtractor('defuddle')
const proxy = await createProxyTransport(process.env.SOUWEN_SEARCH_PROXY!)
try {
  const client = new SouWen({ apiTransport: proxy.apiTransport, allowPublicFetch: true, htmlExtractor })
  const result = await client.search({ domain: 'paper', query: 'optical network', limit: 5 })
  const page = await client.fetch({ url: 'https://example.org/' })
  console.log(result.items.length, page.title)
} finally {
  await proxy.close()
}
```

- 代理和原生网络客户端只接管固定来源的 `search`。任意网址的 `fetch` 始终经过独立直连、逐跳地址检查和 IP 绑定。宿主要求所有请求走代理时，请保持网页读取关闭。没有内置 WARP 或浏览器进程。
- 使用原生传输时，将 `apiTransport` 设为 `await createImpitTransport()` 或 `await createImpersTransport()`。两者默认不指定浏览器配置，可传入 `'chrome'` 或 `'firefox'`。原生客户端的单次请求另有 10 秒上限。Impit 需保留匹配系统与架构的原生包。Impers 在进程启动前须设置 `IMPER_DOWNLOAD_LIBCURL=0`，并预装兼容的动态库。系统 libcurl 只能用于普通请求，指定浏览器配置需本地 curl-impersonate。
- Undici 8.14.1 也可使用，要求 Node.js 22.19+。Trafilatura Core 在 22、24 系列要求的最低小版本分别为 22.22.2、24.15.0，也可使用 Node 26+。按宿主实际版本选择插件。
- 自定义 `htmlExtractor` 接收 `{ html, url, signal }`，只在下载、登录页和验证页检查通过后处理 HTML。返回 `{ content, title? }` 或 `null`，后者保留内置结果。用纯文本返回内容，省略标题会沿用原标题。提取器须来自可信代码，不应自行联网。异步操作与下载共享时限，同步解析运行期间无法强制抢占线程。

## 传输和取消

- `timeoutMs` 默认 25000 毫秒，`providerTimeoutMs` 默认 10000 毫秒，只用于单个搜索源。GitHub 补查共用首次预算。将 `AbortSignal` 作为 `signal` 传入任一动作可取消调用。
- 内置抓取器发出请求后，超时（`deadline_exceeded`）或取消（`cancelled`）时 `error.fetchProvider` 为 `'builtin-fetch'`，`error.provider` 仍为 `undefined`。请求发出前取消或超时，包括首次 DNS 等待期间，两者都为 `undefined`。超时可重试，调用方主动取消不可重试。
- 固定搜索接口使用 Node 内置 `fetch`，不跟随跳转，3xx 返回 `invalid_upstream_response`。读取超过 4 MiB 的响应会返回 `payload_too_large`。
- 已有兼容 Fetch 的服务端客户端时，可从 `souwen` 导入 `createFetchTransport`，用 `apiTransport: createFetchTransport((url, init) => host.fetch(url, init))`。宿主须兑现 `signal` 和 `redirect: 'manual'`，并提供可取消的字节流。SDK 按流限制大小，无法撤回第三方库自行跟随的请求，也无法限制第三方库在返回流之前的内部缓冲。
- 直接实现 `ApiTransport` 时，宿主负责按 `request.maxBytes` 限制读取、传递取消信号、禁用自动跳转和释放连接。可抛出 `SouWenError` 报告策略拒绝等分类。SDK 会停止等待并忽略迟到结果。
- 网页正文始终经独立的直连路径读取，不复用搜索传输或传入的服务端凭据。

## 在 SouWen 仓库开发

在 `typescript/` 下执行。打包验证使用仓库共享样本，独立安装本地归档，分别通过 CJS 与 ESM 回放，并检查四种类型解析配置。

```bash
npm ci --ignore-scripts
npm run typecheck
npm test
npm run test:pack
```

要保留通过验收的归档，将 `SOUWEN_PACK_OUTPUT` 设为一个新的输出目录。许可证为 GPL-3.0-or-later，与 Python 主实现一致。

CI 在 Node 22、24、26 上分别验包，比较包内文件名和内容，再用 Node 22 的归档验证默认安装与 Linux 可选插件。插件只装在独立测试项目中。PR 会演练组装发行附件，版本标签触发的流程直接复用同一次 CI 中的 Node 22 归档。

需要检查公开来源时，在 GitHub Actions 的 CI 工作流中选择 Run workflow，勾选 `sdk_live`。它用仓库的固定样本测试 32 个免配置搜索源与四个阅读器（含 Jina 和 Wayback），按来源记录结果、错误分类和耗时。普通 PR 和标签构建默认跳过这组 SDK 外网请求。
