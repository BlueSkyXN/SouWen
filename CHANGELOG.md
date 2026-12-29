# Changelog

## 导航

- [未发布](#未发布)
- [SouWen v3.4.0 正式版](#v340--正式版2026-12-24)
- [SouWen v3.3.0 正式版](#v330--正式版2026-12-22)
- [SouWen v3.2.0 正式版](#v320--正式版2026-12-20)
- [SouWen v3.1.0 正式版](#v310--正式版2026-12-20)
- [SouWen v3.0.0 正式版](#v300--正式版2026-12-20)
- [SouWen v3.0.0a6 零密钥搜索与抓取](#v300a6--零密钥搜索与抓取2026-12-20-alpha)
- [SouWen v3.0.0a5 默认分支升级](#v300a5--默认分支升级2026-12-01-alpha)
- [SouWen v3.0.0a4 自动发布](#v300a4--自动发布2026-11-22-alpha)
- [SouWen v3.0.0a3 发布流程试跑](#v300a3--发布流程试跑2026-11-22-alpha)
- [SouWen v3.0.0a2 MCP alpha](#v300a2--mcp-反代与配置2026-11-22-alpha)
- [Souwen v3.0.0a1 agent-first alpha](#v300a1--agent-first-重定义2026-11-14-alpha)
- [Souwen v2rc6 source candidate](#v200rc6--release-candidate2026-08-30-source-candidate)
- [Souwen v2rc5 source candidate](#v200rc5--release-candidate2026-07-30-source-candidate)
- [Souwen v2rc4 release candidate](#v200rc4--release-candidate2026-07-29)
- [Souwen v2rc3 release candidate](#v200rc3--release-candidate2026-07-28)
- [Souwen v2rc2 release candidate](#v200rc2--release-candidate2026-07-27)
- [v1.x history](#v112--ai-workflow-安全加固与功能深化2026-05-04)
- [v0.x history](#v090--v1-过渡版2026-04-22)

> v2 及更早版本的记录保留当时的接口和部署方式。当前用法见 [README](README.md)。

## 未发布

- Node SDK 新增 33 个搜索适配器，覆盖 9 个领域。普通论文和代码搜索保留原有默认来源。新增的学术源和 Stack Overflow 可用 `providers` 点名。5 个来源需要宿主提供专用传输。升级时请核对[来源类型、传输方法和出网范围](typescript/README.md#选择来源)。
- Node SDK 可按需启用 arXiv 全文、Jina Reader 和 Wayback 历史快照。网页读取默认关闭，向第三方发送目标网址前须在实例上[授权并点名阅读器](typescript/README.md#按需启用专项阅读器)。
- 增加[原生 Python 客户端](docs/search-fetch.md)，可复用实例执行搜索、抓取、来源查询和统计。原有包根函数仍返回文本。
- CLI 的 `--detailed`、HTTP 的 `detailed: true` 和 Node SDK 的详细模式提供逐源统计、归并结果、字段来源和附加消息。正文分页、上游截断、低质量提取及历史快照分别标注。
- 通过来源清单查看筛选能力。明确指定 OpenAlex 时可按文献语言、年份、开放获取状态和类型筛选。请求会校验字段类型、来源组合和筛选能力。HTTP 的默认响应和 `diagnostics` 保留原有格式。
- Zenodo、OSTI、HAL、DOAJ 和 Europe PMC 保留 DOI 和原站编号，跨源合并可区分同名但 DOI 不同的论文。发表日期保留来源精度。PubMed 无摘要记录可以与其他结果一起返回。Europe PMC 未给出开放获取状态时返回 `null`。
- 普通 HTTP 保留常用的数字和布尔字符串输入，普通 HTTP 和 Node 忽略附带的 `requestId`、`traceId`、`metadata` 等上下文。详细模式与新增筛选保持严格校验，见[输入兼容范围](docs/search-fetch.md#兼容边界)。
- 指定 `builtin-fetch` 时，Python 和 Node 都会报告抓取限流的来源和可用的等待时间。Node 用 `SouWenError.fetchProvider` 标明抓取来源，`SouWenError.provider` 保留原搜索源类型。
- 抓取拒绝 HTTP 206 和带 `Content-Range` 的局部 200，避免缓存残缺正文。内置抓取对目标站拒绝访问、无效响应和不支持的媒体使用一致的错误码和重试标记。
- 详细搜索区分 Crossref 的创建年和发表年，保留 OpenAIRE 原站编号与 DOI 写法，补充 DataCite 和 Figshare 的发表日期与摘要。新增上游结果不完整和解析丢失提示；多源失败时可查看限流来源的等待秒数。OpenAPI 说明省略领域时的推断规则。

## v3.4.0 — 正式版（2026-12-24）

- [.env 示例](.env.example)默认不设置服务密码。沿用早期示例的部署请检查 `SOUWEN_USER_PASSWORD=`，显式空值会允许匿名访问数据接口和 `/mcp`。需要鉴权时设置非空密码，使用 YAML 中的密码时省略该环境变量。详见[配置与诊断](docs/cli.md#配置与诊断)。
- [Node.js SDK](typescript/README.md#在-fake-ip-网络中读取网页) 支持用 `fetchDnsServers` 为单个实例的静态网页读取指定可信 DNS 服务器。在使用 Fake-IP 的网络中，可选用返回公网地址的解析器。所有地址仍须通过校验。
- 新增按需运行的[来源体检对比](docs/architecture.md#按需对比来源)。从 GitHub 运行日志导入双出口结果，查看有效率变化、连续失败次数和建议复查项。
- 更新 [MCP 接入](README.md#接入-mcp)、[HTTP 鉴权](README.md#http-api)和 [Space 部署指南](cloud/hfs/README.md)，补充 Codex 注册命令和可直接运行的 Python 示例。

## v3.3.0 — 正式版（2026-12-22）

- [Node.js 22+ SDK](typescript/README.md) 随 [GitHub Release](https://github.com/BlueSkyXN/SouWen/releases/tag/v3.3.0) 提供 `.tgz` 归档。支持 Crossref、OpenAlex、IETF 和 GitHub，提供 CommonJS、ESM 和类型声明。静态网页读取默认关闭，搜索代理、原生网络客户端和增强正文提取器可按需启用。
- 搜索、抓取、统计和联网体检支持指定出站网卡、本机源 IP、DNS 服务器和 Hosts 映射。可以按次传入参数，也可以使用 YAML 或环境变量。留空时沿用系统路由和解析器。
- `config check` 检查出站网卡和源 IP 能否绑定。`config show` 显示是否配置和条目数，隐藏地址。抓取和浏览器继续校验解析结果并固定连接目标。
- [内置来源说明](docs/source-guide.md)列出 41 个来源的用途、免 Key 情况、免费凭据申请方式和两条网络线路的实测结果。OpenAlex 的可选 Key 已同步到[数据源清单](docs/data-sources.md)。

## v3.2.0 — 正式版（2026-12-20）

- 新增 macOS、Linux（均支持 ARM64 和 x86-64）与 Windows x86-64 的单文件 CLI。内含 Agent Skill、TLS 和正文提取，无需预装 Python。MCP 与 HTTP 服务继续通过 Python 包或镜像使用。
- 14 个来源提供收录量，18 个来源提供查询命中量。`sources --json` 可查看 `stats_modes`，计数结果标注精确值、下界或估算。来源未给出总数时保留未知状态。
- 新增 IETF 标题、RFC 编号和草案名检索，返回可读原文。`stats ietf` 区分文档与修订事件。
- HAL 机构站同一记录使用规范链接。单文件安装 Skill 后保留实际入口路径，支持文件改名。

## v3.1.0 — 正式版（2026-12-20）

- 可直接运行 `souwen search`、`fetch` 和 `sources`。新增可选的 JSON 输出、来源与标识符、分页保存、配置检查和本地诊断。
- `stats` 分别查询 arXiv、OpenAlex、Crossref 的收录量和关键词命中量。`search --stats` 在一次检索中保留各源报告的数量。
- 基础安装可独立使用 CLI。`souwen skill install` 可为 Agent 安装随包提供的检索与核验指导。MCP 和 HTTP 按需安装。
- 启动时按需导入依赖，进程内复用源声明。发布包检查覆盖基础 CLI、Skill 和 MCP。
- 代码检索支持向 Stack Overflow 查询部分中英混合技术词，按上游提示处理限流。Europe PMC 可以保留同一批次中的有效记录。
- 新闻检索新增 Bing 新闻 RSS，保留报道链接、发布媒体与日期。原有新闻源超时或不可用时可以继续取得结果。
- Yahoo 国际站退出网页搜索的默认候选列表，仍支持指定来源及原有自定义列表。Yahoo! JAPAN 保留在默认列表中。
- 默认抓取在后备源可用时为它预留时间。Wayback 快照查询遇到空结果或服务故障时，可从索引核对相同 URL 的 HTML 存档。
- HTTP 搜索可选 `diagnostics` 查看各源的返回条数和失败原因。体检单列缺配置或已禁用的来源。
- 版本标签触发双出口复验。两组的六个核心领域、抓取和长文续读都达标后，工作流才发布安装包。

## v3.0.0 — 正式版（2026-12-20）

- SouWen 3.x 首个正式版提供 `search` 与 `fetch`，可通过 MCP、HTTP 和 Python 接入。内置 35 个搜索源和 4 个抓取源。
- 搜索支持按领域自动补查，长文可按偏移量续读。使用 `uvx` 接入 MCP 时，将 `--from` 中的 wheel 地址更新为正式版链接即可升级。
- Python 包版本和运行时版本统一为 `3.0.0`。中英文 README 均提供正式版的安装示例。

## v3.0.0a6 — 零密钥搜索与抓取（2026-12-20 alpha）

- 新增 Google 新闻 RSS、360 搜索和 Yahoo! JAPAN，共有 35 个搜索源和 4 个抓取源。默认搜索按去重后的结果数补查，保留手动配置的候选顺序。
- 网页抓取共用单源超时，过滤验证提示、购物确认页和空白加载页。最近的存档没有正文时，继续查找同一网址的有效 HTML 快照。
- 长文可用 `start` 分段续读。原文未能完整取得时，返回结果会标注截断。历史快照在 `sources` 中标为 `wayback`。
- 修复单源代理和禁用设置、限流等待及部分结果保留。命令行诊断区分未设置密码、显式开放和已设置密码。
- 安装包包含联网体检样本。发布前核对两个分发包的源码，并在独立环境中验证版本、MCP 工具和来源清单。双出口体检新增汇总报告，区分历史快照、WARP 回退和程序错误。

## v3.0.0a5 — 默认分支升级（2026-12-01 alpha）

- `main` 升至 3.x。中英文安装示例使用本版 GitHub Release 的 wheel。发布前会在独立环境中通过 stdio 连接已安装的 MCP 服务，并核对 `search` 和 `fetch` 两个工具。
- 新闻源初始化或首个结果页请求失败时，`search` 报告上游错误。有效的空结果页仍返回空列表，后续翻页失败时保留已经取到的新闻。
- `fetch` 在浏览器渲染后比较两次结果的正文质量和长度，保留较好的正文及其来源。
- `main` 的推送也会触发零 Key 体检。报告包含各搜索领域和抓取样本的实际成功数。

## v3.0.0a4 — 自动发布（2026-11-22 alpha）

- 推送版本标签后，GitHub Actions 验证该提交、构建 wheel 和源码包，并验证 wheel 可安装。
- CI 通过后，工作流核对发布草稿的附件和 SHA-256，再公开 GitHub Release。
- 使用标签说明生成 GitHub Release 的发布说明。

## v3.0.0a3 — 发布流程试跑（2026-11-22 alpha）

- 用版本标签验证云端构建和安装检查。

## v3.0.0a2 — MCP 反代与配置（2026-11-22 alpha）

- `/mcp` 使用 Host 和 Origin 允许列表，并启用 DNS 重绑定防护。默认允许回环 Host，
  部署环境设置 `SPACE_HOST` 时也接受该域名。自托管反代可配置实际转发的 Host。
- `souwen.example.yaml` 提供 `mcp_allowed_hosts` 和 `mcp_allowed_origins`，
  对应环境变量支持逗号分隔和 JSON 数组两种写法。
- 回归测试覆盖 MCP 握手、`search` 和 `fetch`、鉴权、Host 与 Origin 校验以及环境变量加载。

## v3.0.0a1 — Agent-first 重定义（2026-11-14 alpha）

### 定位变更

- SouWen 重新定义为**给 Agent 用的免费搜索与抓取工具**：只有 `search` 与 `fetch`
  两个动作，入口为 MCP（stdio 与 `/mcp` streamable HTTP）和精简 HTTP API
  （`POST /search`、`POST /fetch`、`GET /sources`、`GET /healthz`）。包根导出
  `from souwen import search, fetch`，CLI 提供 `souwen mcp | serve | doctor`（`doctor --live`
  支持按出口级别体检）。`2.0.0rc6` 的冻结 OpenAPI、生成 SDK、React Panel、Admin/guest
  角色与 LLM Search 全部移除；`/api/v1/*` 与 `/readiness` 路由不复存在。
- 搜索领域收敛为十个：web、news、paper、patent、book、code、community、wiki、images、
  videos（research_output 并入 paper，developer→code，cn_tech+social→community，
  knowledge→wiki）。
- 不点名源的搜索按领域候选列表并发取源（默认前 3 个），单源 10s 超时、整次 25s 预算、
  连续 3 次失败降级 10 分钟；候选顺序来自最近一次权威体检并随体检更新。
- 抓取提供 `max_chars`/`start` 分页与 10 分钟进程内缓存；默认链为站点处理器
  （arxiv 论文页）→ 通用抓取 → wayback 兜底（jina_reader 需 `jina_fallback_enabled`）；
  提取链 trafilatura → readability → newspaper。

### 出口阶梯

- 新增 egress 模块：direct → impersonate（curl_cffi 指纹）→ proxy（WARP/用户代理）→
  browser（Playwright Chromium）四级；源按 `min/max` 边界参与，进程内记住每主机
  最近可用的级别，失败在单请求内最多爬两级。未装 Chromium 或未配置代理时对应级别
  自动跳过，不报启动错误。
- Browser Worker 子进程（HMAC 回环协议、supervisor）并入主进程；浏览器流量经每请求
  的 PinnedLoopbackProxy 连接已校验 IP，连接级 SSRF 约束与 worker 时代等价。
- WARP 裁剪为 wireproxy / usque / external 三模式（kernel、warp-cli 需特权，删除）。
- 体检（`census.yml`）三轮驱动删源：20 个待浏览器/修一轮仍败的源删除，
  存活 36 源（32 搜索 + 4 抓取）；`souwen doctor --live` 输出每源每级结果与实际生效级别。

### 已知差距（截至本条目）

- 权威体检（run 43469882784，WARP 未注册、双腿直连）：web 9/10、paper/community/wiki
  10/10 达标；news 0/10、code 6/10、抓取 15/30 未达 90%/80% 目标，两轮改进记录见
  仓库 PLAN 进度表；images 领域已无零 Key 源。
- `image.yml` 只写未运行；线上 HFS 仍为 rc6，部署前需清理已删除配置的 Secrets。

## v2.0.0rc6 — Release Candidate（2026-08-30 source candidate）

### Release status

- 当前仓库源码候选为 **Souwen v2rc6**：Python/runtime/OpenAPI/SDK 为 `2.0.0rc6`，Panel
  为 `2.0.0-rc6`。本节不预先声明 `v2.0.0rc6` tag、GitHub prerelease 或 HFS promotion
  已完成；发布状态以 exact-main release workflow、GitHub Release 和 HFS 实时回读为准。
- RC6 保持 API major 2 与 RC5 的 target-only Search、LLM Search、Fetch 和 Provider Catalog
  契约。RC5→RC6 OpenAPI semantic diff 只允许 release version 变化，不引入 API shape 变化。
- 清理已退役的 External Smoke Gate 与自动失败 Issue 操作说明，删除无当前用途的
  `ci:external` / `smoke-failure` 标签，并使用 Dependabot 原生 minor/patch 分组和更低的
  open PR limit 降低依赖更新噪声；不恢复 AI workflow、自动 Issue 或自动合并系统。
- 将当前有效依赖更新收敛为一个已验证的维护变更：Ruff 固定为 `0.16.4`，Panel 使用
  Vite `8.2.2`、Vitest `4.1.11`、jsdom `30.0.1`、`@testing-library/jest-dom` `7.0.1`
  和 `@vitejs/plugin-react` `^6.1.0`，对应 lockfile、CI pin 与 toolchain contract 同步更新。
- RC6 不改变业务功能、数据库、Provider 选择或公开 API 行为，也不发布到 PyPI。正式 tag、
  Release 资产和 HFS promotion 只能由 repository owner 在 exact-main candidate 上通过中央
  release workflow 一次完成；既有 `v2.0.0rc5` tag 和 Release 保持不可变。

## v2.0.0rc5 — Release Candidate（2026-07-30 source candidate）

### Release status

- 当前仓库源码候选为 **Souwen v2rc5**：Python/runtime/OpenAPI/SDK 为 `2.0.0rc5`，Panel
  为 `2.0.0-rc5`。本节不预先声明 `v2.0.0rc5` tag、GitHub prerelease 或 HFS promotion
  已完成；发布状态以 exact-main release workflow、GitHub Release 和 HFS 实时回读为准。
- RC5 保持 API major 2 与 RC4 的 target-only Search、LLM Search、Fetch 和 Provider Catalog
  契约。RC4→RC5 OpenAPI semantic diff 只有 release version 变化，不引入 API shape 变更。
- Panel 按 Calm Precision 0.4 补齐稳定边缘、light/dark、窄屏、键盘焦点与明确状态层；HFS/GitHub
  文档新增全部 workspace 的直达 preview、角色和逐项验收。Search 表单改为单领域选择，避免在
  未显式 Provider 时发送 Server contract 必然拒绝的多 domain 默认请求。
- HFS v2.1 draft registry（正式公开基线仍为 v2.0）显式声明 `preview` / `primary` / `source`、
  commit version source、根 `.env` env 事实源，以及 `SOUWEN_CONFIG_B64` 对应的 gitignored 原始
  YAML 事实源；settings ownership 精确收敛到三个 workflow-managed Space Secrets 和一个
  provenance Variable。Secret 值 write-only，失败后不再用“旧 wrapper + 新/部分 settings”
  自动恢复，而是 fail closed pause，等待使用获批 Secret source 受控恢复。
- HFS promotion 在任何 settings mutation 前通过 exact candidate 的 production runtime assembly 对
  配置中唯一启用的 LLM Search Provider 执行 single-attempt live evidence gate；429、不可用或无
  structured evidence 均在写入前失败，不 retry、不自动换 model，也不会 pause 原健康 Space。对已经
  containment 的 `PAUSED` transaction，新增 owner-only `recover-hf-space.yml`，精确绑定失败 run、
  paused/prior wrapper 与 source SHA，覆盖 settings-only、direct-parent wrapper advance 和 validated
  recovery retry，完成 settings 重写、bounded resume barrier、单次 factory reboot 和完整 smoke。
  Recovery 与 central release
  共用覆盖 assemble/publish 的全局 concurrency，并在 validate 与 mutation 前双重证明 RC5 tag/Release
  absent；新 transaction 在 mutation 前先持久化 machine intent，结合 primary/retry containment 与 live
  paused topology 绑定恢复状态，post outcome 仅作补充证据。Release/recovery 禁止 rerun，intent 上线前
  的已知 RC5 failed run 仅接受一次性 exact-SHA legacy contract。Recovery 本身不创建 tag/Release，
  正式发布仍必须重新运行 central release workflow。
- HFS surface smoke 增加 authenticated admin config/ping/doctor 正向检查，并对 config 中未脱敏的
  credential-shaped string fail closed。
- 修正 Docker 文档：应用配置只读挂载到 `/app/souwen.yaml`，`/app/data` 专用于 WARP/runtime
  persistence。
- 修复 final-main 浏览器验收暴露的交互与运行时边界：Search 的 YAML
  `search_defaults` 精确覆盖 13 个 canonical domain，`paper` primary 改为 `crossref`，Panel domain
  从 frozen OpenAPI 生成；LLM Search 明确区分 evidence-only 与可选 answer；Fetch 实现 RC4-frozen
  `fallback`/`fanout` 契约，Panel 保持 `fallback`，IP-pinned HTTPX 以流式 gzip/deflate 解码执行
  解压后 10 MiB hard cap；Settings 不再读取已退休的 legacy `llm` 字段，并把 gateway 声明与
  Provider 实际可用性分开。
- 恢复 Python 3.10 对 HFS v2.1 TOML registry 测试的 `tomli` 兼容闭包，并把上述 post-RC4
  修复整体提升为一个新的、不可覆盖 RC4 tag 的发布候选。
- 无效 `trusted_proxies` 配置不再把原始值写入日志，避免误填的 credential、private endpoint
  或 token 进入 clear-text logging；新增回归测试固定该 redaction 边界。
- RC5 仍不是 `2.0.0` GA，不发布到 PyPI；正式 tag、12 项资产、provenance 和 HFS promotion
  只能由 repository-owner 在 exact-main candidate 上通过 central release workflow 创建。

## v2.0.0rc4 — Release Candidate（2026-07-29）

### Release status

- **Souwen v2rc4** 的 Python/runtime/OpenAPI/SDK 为 `2.0.0rc4`，Panel 为
  `2.0.0-rc4`。Annotated tag `v2.0.0rc4` 与 GitHub prerelease 已发布，精确指向
  source `51f092841696b1e6f898e7c6bea40e535f639f5c`，Release 包含 12 项正式 asset。
- RC4 保持 API major 2 与 RC3 的 target-only Search、LLM Search、Fetch 和 Provider Catalog
  契约。RC3→RC4 OpenAPI semantic diff 只有 release version 变化，不引入 API shape 变更。
- Panel 收敛为更明确的搜索引擎 Console 视觉，保留既有导航、generated SDK、认证、状态管理
  和服务端数据流；桌面、窄屏、light/dark、键盘焦点及 loading/empty/error 状态仍是发布门禁。
- 前端构建基线升级到 Node `>=22.22.0`、Vite `8.1.5`、TypeScript `7.0.2` 和
  `@vitejs/plugin-react` `5.2.0`，继续使用 npm、Vitest 和 single-file embedded artifact。
- Ruff 升级到 `0.16.0`，同时显式固定既有 `E4`/`E7`/`E9`/`F` lint policy；RC4 不把
  Ruff 0.16 新默认规则引发的全仓批量改写混入 release diff。
- 正式 release workflow
  [`30444286311`](https://github.com/BlueSkyXN/SouWen/actions/runs/30444286311) 在同一 source
  上完成四个平台 Server bundle、wheel/sdist、OpenAPI、SBOM、checksums、attestation、HFS
  promotion 及 surface/capability smoke。RC4 仍不是 `2.0.0` GA，也未发布到 PyPI。
- HFS 是可变运行环境，后续 deployment profile 可以运行 tag 之后的 main 修复；当前 runtime
  必须单独回读，不能由本 changelog 或相同的 `2.0.0rc4` version string 替代。

## v2.0.0rc3 — Release Candidate（2026-07-28）

### Release status

- **Souwen v2rc3** 的 Python/runtime/OpenAPI/SDK 为 `2.0.0rc3`，Panel 为
  `2.0.0-rc3`。Annotated tag `v2.0.0rc3` 与 GitHub prerelease 已发布，精确指向
  source `94e94d13b1cf72fbaea6e85f8b121c910780ab1d`，Release 包含 12 项正式资产。
- RC3 保持 API major 2 和 RC2 的 target-only Search、LLM Search、Fetch、Provider Catalog
  契约；版本化 OpenAPI artifact 与 Python/TypeScript SDK 重新生成，不引入 API shape 变更。
- 纳入 HFS v2 source-lane registry：保留 `BlueSkyXN/SouWen` Space 名与 exact-commit CD，
  Settings 继续由 candidate-pinned GitHub Actions 独占写入，通用 `hf_space_sync.py` 对该
  registry-only manifest fail closed。
- 补齐本地真值文件 ignore 边界；`.env`、`.env.*`、`config.toml`、根 `souwen.yaml` 和
  `local/` 不进入公开仓库，只有无密 example/template 允许跟踪。
- 正式 release workflow
  [`30334040123`](https://github.com/BlueSkyXN/SouWen/actions/runs/30334040123) 在同一 source
  上完成四个平台 Server bundle、wheel/sdist、OpenAPI、SBOM、checksums、attestation、HFS
  promotion 及 surface/capability smoke。2026-07-28 的 HFS 验收记录 source 为上述 tag commit、
  wrapper/runtime 为 `20af4a95372ee625fc18a5db81b5a0b31736b8e2`；Space 是可变运行环境，当前状态仍需实时读回。

## v2.0.0rc2 — Release Candidate（2026-07-27）

### Release status

- 当前产品/Release 展示名固定为 **Souwen v2rc2**，Python/runtime 为 `2.0.0rc2`，
  Panel 为 `2.0.0-rc2`。Annotated tag `v2.0.0rc2` 与 GitHub prerelease 已发布，
  并精确指向 source `19871b1bbae8f2af65fdd0bb418f6275dc4061d0`。
- Go / No-Go 规则固定在 docs/internal/rc-readiness-gates.md（该文档随内部规格文档一并移除）。
  所有 required gate 必须绑定同一个 candidate SHA；run URL、checksum、SBOM/provenance 与结论由
  `release-manifest.json` artifact 承载，不把一次性运行结果提交到仓库。
- 正式 release workflow `30223391225` 在同一 candidate SHA 上完成四个平台 Server
  bundle、wheel/sdist、OpenAPI、SBOM、checksums、attestation、HFS promotion 及
  post-deploy surface/capability smoke；GitHub Release 共发布 12 个正式 asset。
- 此版本仍是 RC，不是 `2.0.0` GA；PyPI 发布不在本候选范围。HFS 是可变运行环境，
  当前运行状态不能由本 changelog 替代独立 runtime readback。
- `.github/workflows/release-candidate.yml` 仅在 `evidence_profile=release`、
  `deploy_hfs=true`、全部 required gate 成功且 repository-owner dispatch/rerun 条件满足时，
  允许 `publish=true` 创建 tag 与 GitHub Release。

### RC2 target-only final state

- 公开数据操作只有 Search、LLM Search 与 Fetch；`GET /api/v1/providers` 是受认证的
  Provider catalog 投影，Admin 只保留 read-only config、doctor 与 ping。
- Python root 只暴露从 frozen OpenAPI 生成的 sync/async SDK；Panel 使用同一 contract
  生成的 TypeScript SDK，并收敛为单一 Calm Precision 界面。
- Provider runtime 的事实源是 built-in `ProviderManifest` catalog、`ManifestRegistry` 与
  `ProviderManager`。终态包含 104 个 Provider v2 package、110 个 capability adapter。
- Plugin System、CLI、MCP、PDF/Web2PDF、Summarize/Fetch-Summarize、editions、旧 registry、
  legacy routes 与多套 Panel skin 均已从当前产品面退役。
- Canonical artifact 为 `contracts/openapi/souwen-openapi-2.0.0rc2.json`；发布包含
  Linux amd64/arm64、macOS arm64、Windows amd64 四个 Server bundle。

### Historical pre-final development snapshot

以下条目保留用于审计 RC2 在 A1–A5、Provider 批量迁移和 C1/C2 最终收口前的中间状态。
它们不是当前 API、package、workflow、Panel 或 runtime surface 的说明；当前事实以上述
target-only final state、generated contracts 与 manifest catalog 为准。

#### Breaking changes

- Python 要求 `>=3.10`；旧 `souwen.facade`、`souwen.source_registry`、顶层 core shim、
  `souwen.scraper`、域级 re-export 和旧 `souwen.web.*` grouping package 不再是 public API。
- 搜索、抓取、归档和 registry 入口分别收敛到 `souwen.search`、`souwen.web.fetch`、
  `souwen.web.wayback` 与 `souwen.registry`；result `source` 统一为 adapter name。
- 旧 `api_password` / `visitor_password` 认证字段被拒绝；服务端使用 `user_password`、
  `admin_password`、`guest_enabled`，无密码 admin 只在显式 `SOUWEN_ADMIN_OPEN=1` 时开放。
- `SOUWEN_EDITION=basic|pro|full` 现在约束 source、fetch provider、LLM、WARP、MCP schema
  和预装 plugin 能力；显式请求当前 edition 不允许的能力返回明确的 edition error。
- Fetch 多 provider 响应以 `providers`、`meta.selected_provider` 和每条 result 的 `source`
  为准；单数 `provider` 仅保留为 RC 过渡字段。
- `fetch_pdf`、arXiv PDF 回退、`pdf`/`web2pdf` extras 和 SuperWeb2PDF 均已移除；
  `arxiv_fulltext` 仅保留 HTML 正文提取。

#### Registry, search and providers

- `SourceAdapter` / Source Catalog 成为 metadata、capability、credential、risk、distribution、
  stability、edition policy、CLI、API、doctor、Panel 和 docs 的单一事实源。
- 当前内置 registry 为 95 registered / 94 public / 1 hidden-internal；`fetch` 横切视图为
  24 providers（17 个主 `domain=fetch` + 7 个跨域源）。这些数字由 `gen_docs.py` 从
  registry 派生，不再在 README/architecture 手工维护。
- Catalog 支持完整多字段凭据、optional credential effect、self-hosted `base_url`、
  `available_by_default`、category/visibility、edition metadata，以及独立的
  `runtime_available` / `runtime_reason` importability 轴；兼容字段 `available` 仍保持
  edition/config/credentials 静态语义；`souwen sources --available-only` 明确合取两轴，
  公开 Catalog、MCP discovery 与 REST doctor 对任意 client loader/provider 异常使用稳定
  脱敏原因；edition-gated adapter 不再被 doctor 探测，本地 CLI 对允许项继续保留详细诊断。
- Patent catalog 新增/恢复 PatentsView 与 PQAI；Google Patents 的真实页面/API 回退、解析和
  experimental scraper 口径得到加强。
- OpenAlex 配置契约对齐当前官方 API：新增可选 `openalex_api_key` 与 channel API Key
  override，匿名模式继续可用；`openalex_email` 仅保留配置/构造器兼容且不再发送，
  doctor/docs 明确 Freemium 每日额度、429 和不匿名重放语义。
- Tavily、Firecrawl、Exa、XCrawl、Kimi Code、Metaso 与 Wayback 通过 registry
  `extra_domains={"fetch"}` 同时进入 fetch provider 视图；Metaso reader、Wayback fetch 与
  provider pagination/truncation 契约完成对齐。
- Python API、CLI、REST 与 MCP 对 query/source/engine/provider 的字符串或列表输入统一做
  trim、空值拒绝、registry 存在性和 edition 校验。

#### Fetch, LLM and MCP

- `fetch_content` 支持 `fallback` / `fanout`、单字符串归一化、多 provider 结果聚合、
  `start_index` / `max_length` 分页以及 `content_truncated` / `next_start_index`。
- SSRF 防护覆盖非规范数字 IPv4、DNS 解析、重定向和 provider-specific outbound path；
  browser pool、robots 和 provider error mapping 进入统一边界。
- LLM summarize / fetch-summarize 支持 OpenAI-compatible chat、Responses 与 Anthropic
  Messages 协议，统一 timeout、usage metadata、edition gate 和错误响应。
- MCP tool schema 从 registry/feature matrix 派生；fetch provider projection 分离 edition 声明、
  runtime 可导入项、缺依赖项与升级项，不再把声明能力称为“当前可选”；同时支持
  multi-provider strategy、links/sitemap 和 Bilibili 工具，并在 stdio 启动时加载配置插件。

#### Doctor, API and security

- `souwen doctor`、`GET /api/v1/doctor` 与 admin doctor 默认 `live=false`，只做静态
  registry/config/edition/dependency 判定；显式 live probe 才发起最小真实搜索，并通过
  `probe_mode`、顶层 `live_probe` 和 `sources[].live_probe` 单独报告当次观测。
- `stability` 是声明式成熟度；catalog `available` 是 edition/config/credential gate；
  doctor static `available` 是静态状态汇总。三者都不能冒充 live 成功证据。
- `/health` 与 `/readiness` 可回读版本和可选 40 位 `source_sha`；`/whoami` 分离角色
  `features`、`edition_capabilities` 与 admin-open/password 状态。
- 上游代理占用 `Authorization` 时，应用层可使用 `X-SouWen-Token`；private HFS smoke 将
  HF edge READ token 与 SouWen admin token 分离，显式无效应用 token 不回退。
- Admin config/proxy/source/WARP/plugin API 增加 trim/validation、URL 与嵌套 secret redaction、
  脱敏占位符写回拒绝、原子配置写入和标准化错误，避免 raw pip/provider exception 泄露。
- Public/admin 路由补齐稳定 OpenAPI schema、统一 error envelope、硬 timeout、rate limit 和
  User/Admin auth dependency；Wayback save 保持 admin-only。

#### Panel

- 五个 skin 共用 edition/auth/source status、server connection、redacted config、export、
  search media/memory 和 proxy/WARP 配置逻辑，避免各 skin 复制协议判断。
- Search/Fetch/Video/Sources/Network/WARP/Config 页面补齐 loading、empty、error、pagination、
  multi-provider、source availability、responsive 与 keyboard/accessibility 状态。
- Panel API base、token persistence、login/logout、source status、config editor 和插件页面与
  新 server contract 对齐；单文件 artifact 仍由 `build:local` 生成，不手改 `panel.html`。
- Panel 持久化 `/whoami` 的 `edition` / `edition_capabilities` 声明；Fetch selector 只消费 live
  Source Catalog，并按需升级、缺依赖、缺凭据、静态不可用和 runtime 未知分别 fail closed，
  不再以硬编码 provider 清单作为离线可执行 fallback。

#### Packaging and deployment

- Edition extras 提供 `edition-basic`、`edition-pro`、`edition-full` 以及互斥的
  `edition-full-crawl4ai` / `edition-full-scrapling` clean-install surface。
- HFS 的原生 Playwright Chromium 仅服务于 Browser Worker；它不依赖已移除的 PDF capture
  package。
- Root/HFS/ModelScope container、PyInstaller/Nuitka 三 edition × 四 target matrix、Panel
  artifact、wheel/sdist、SBOM/provenance 和 SHA256 inventory 纳入固定 RC gate。
- HFS smoke 区分 local surface、remote surface 与 capability；远端发现 admin-open 时
  required FAIL，且 `RUNNING` 不替代 source SHA、health/readiness 与真实 smoke。
- HFS promotion 在 mutation 前记录旧 wrapper/runtime/source rollback point，使用
  `parent_commit` 防并发写漂移；失败后 forward-restore 并 rebuild，无法证明恢复时 pause Space。

#### Validation

- Deterministic suite 覆盖 registry/catalog、edition/feature matrix、doctor、API/OpenAPI、
  CLI、MCP、LLM、fetch、redaction、plugin、Panel 和 package/import surface。
- `gen_docs.py --check` 同时验证 data source catalog、双 README、architecture metrics 和
  自动跨域表；legacy-term gate 与 Markdown link check 保护公开文档。
- Functional gates 覆盖 Scrapling、Crawl4AI、article extraction、plugin entry point、zero-key
  Google Patents/Wayback 与 HFS post-deploy smoke。
- `CI` / `V2 CI`、coverage、clean wheel installs、24 binaries、three-container smoke、security
  scans 和 immutable `release-manifest.json` 共同构成 RC evidence；没有单项历史通过可替代
  candidate-SHA 上的完整 gate。

## v1.1.2 — AI Workflow 安全加固与功能深化（2026-05-04）

### Features
- **ai-review.yml**: 新增空输出回退评论（Codex 无输出时自动发布诊断消息而非静默跳过）
- **ai-agent.yml**: 新增 `trigger_source` 输出字段（pr_comment / issue_comment / workflow_dispatch）
- **ai-agent.yml**: 新增触发来源能力分级（不同触发方式有不同 gh CLI 操作权限）
- **ai-agent.yml**: 新增 Job Summary 步骤（所有触发来源均可在 Actions Summary 中看到执行结果）
- **ai-agent.yml**: open-pr 更新时现在同步更新 title + base_ref（修复重复运行时 base 不同步问题）
- **ai-agent.yml**: 恢复 GH_TOKEN（使用 github.token）让 AI 可自主 `gh pr comment` / `gh issue comment`

### Security
- **ai-agent.yml**: 三重 OWNER 验证（YAML `if` + JS name check + API `admin` permission check）
- **ai-agent.yml**: `persist-credentials: false` + 单独凭据配置步骤（防止 git creds 泄露给 Codex workspace）
- **ai-agent.yml**: Direct mode 使用显式 `--force-with-lease=ref:sha` 防止覆盖并发推送
- **ai-agent.yml**: Prompt 安全红线：禁止打印/写入/发送 token 值
- **ai-review.yml**: 评审 Codex 不获取 GH_TOKEN（review 是只读操作）

### Observability
- 两个 workflow 均新增 Codex 前后诊断步骤（pre/post diagnostic）
- `RUST_LOG=info` 启用 Codex CLI 调试日志
- Codex timeout 统一 60 分钟

### Docs
- 两个 workflow 添加版本号 1.1.2 + 架构注释文档头
- 通知 Job 注释标明 ChatOps 评论 vs Job Summary 的适用场景
- ai-review.yml 底部评论从 `/ai-fix` 更新为 `/ai-do`（对齐新 ai-agent 命令）

## v1.1.1 — WARP 动态组件管理与非阻塞启动（2026-04-28）

### Features
- **新增 WarpInstaller 运行时安装器**：从 GitHub Releases 下载 usque/wireproxy/wgcf 到 `/app/data/bin/`，支持 `GH_PROXY` 代理
- **新增 5 个动态管理 API 端点**：`/admin/warp/components`、`/admin/warp/components/install`、`/admin/warp/components/uninstall`、`/admin/warp/switch`、`/admin/warp/events`（SSE 实时推送）
- **WarpManager 增强**：`_find_binary()` 搜索 runtime bin 目录，优先级：配置路径 > runtime bin > system PATH
- 新增 WARP 组件管理卡片：展示 usque / wireproxy / wgcf 安装来源与版本，并支持一键安装（5 个皮肤全覆盖）
- HFS/ModelScope Dockerfile 补装 usque v3.0.0 二进制

### Behavior
- **非阻塞启动**：entrypoint.sh 默认跳过同步 `warp-init.sh`（`WARP_ENTRYPOINT_INIT=0`），由 Python WarpManager 后台异步启动。设为 `1` 恢复旧行为

### Security
- WARP admin API 端点不再泄露内部异常信息，错误消息改为通用提示

### Docs
- CHANGELOG / README / warp-solutions.md / souwen.example.yaml 补充动态管理和非阻塞启动说明

## v1.1.0 — WARP 五模式扩展（2026-04-27）

### Features
- 新增 3 种 WARP 代理模式：usque MASQUE/QUIC、warp-cli 官方客户端、external 外部代理
- 新增前端 WarpPage 专属管理页面（souwen-nebula 皮肤）
- 新增 CLI `souwen warp` 命令组：status / enable / disable / modes / register / test
- 新增 API 端点：`/warp/modes`、`/warp/register`、`/warp/test`、`/warp/config`
- Dockerfile 预装 usque v3.0.0 二进制

### Behavior
- 自动模式降级链：external > kernel > usque > wireproxy
- NetworkPage WarpCard 简化为摘要卡片，引导至专属页面

### Docs
- 新增 WARP 方案对比文档：`docs/warp-solutions.md`

## Pre-RC note — Plugin System

### Architecture
- 新增插件系统：通过 setuptools entry_points 或配置文件发现外部数据源
- Fetch dispatch 重构：20 个 if/elif 分支 → handler 注册表模式
- 支持运行时发现；早期打包嵌入方案已在 RC 收口时改为外部插件 / 镜像预装。

### Features
- `src/souwen/plugin.py`：插件发现与加载模块
- `register_fetch_handler()`：外部 fetch provider 注册 API
- `_reg_external()`：外部适配器注册（重名自动跳过）
- `SOUWEN_PLUGINS` 环境变量 / `plugins` 配置字段支持手动指定插件
- `superweb2pdf` 保持外部插件包，由运行时安装或镜像预装接入。

### Docs
- 新增 `docs/plugin-integration-spec.md`：插件对接规范
- 新增 `examples/minimal-plugin/`：最小示例插件
- 更新 `docs/architecture.md`、`docs/adding-a-source.md`

### Tests
- 新增 `tests/test_plugin.py`（37 tests）：插件系统全覆盖
- 新增 `tests/test_fetch_handlers.py`（9 tests）：handler 注册表测试
- 更新 `tests/registry/test_consistency.py`：外部插件一致性检查

### CI
- 新增 `plugin-test` job：验证 entry_point 发现，并将可选 `superweb2pdf` 缺失记录为非阻断 WARN。
- import-check 步骤扩展：插件模块导入验证

## v0.9.0 — v1 过渡版（2026-04-22）

**架构级改造**：建立数据源单一事实源（registry），引入 facade 门面层，按 v1 的 10 个 domain 重组目录。保持所有 v0 入口（Python import / CLI 命令 / REST 路径）完全兼容。

### Architecture
- **feat(registry)**：建立 `souwen.registry` 单一事实源。76+ 源的元数据 + 执行适配（`MethodSpec.param_map`）集中在 `registry/sources.py`。新增源的代价从"改 7 处"降到"改 1-2 处"。
- **feat(adapter)**：定义 `SourceAdapter` + `MethodSpec` 抽象，替代 v0 的 `SourceMeta` + `_PAPER_SOURCES/_PATENT_SOURCES` 24 个 lambda + `engine_map/source_map` 两张 45 条映射表。
- **feat(facade)**：新增 `souwen.facade` 门面层：`search(domain=, capability=)` / `fetch_content(urls, provider=)` / `archive_lookup/save/fetch` / `search_all(domains=)`（D1 显式跨域聚合）。
- **feat(core)**：抽取平台层 `souwen.core`（http_client / rate_limiter / retry / session_cache / fingerprint / exceptions / scraper / parsing / concurrency）。原路径保留 shim，外部 import 不破坏。
- **feat(domain)**：按 v1 新增 domain 子包：`social/` / `video/` / `knowledge/` / `developer/` / `cn_tech/` / `office/` / `archive/` / `fetch/providers/`，`web/` 新增 `engines/` / `api/` / `self_hosted/` 子目录（均以 re-export shim 的形式；客户端文件暂留原位）。

### Domain 变化
- **archive 独立 domain**（原 v0 放在 fetch）：`souwen archive cdx/check/save/fetch`，底层共享 `WaybackClient`。
- **cn_tech 独立 category**：csdn / juejin / linuxdo 从杂项归入 `ALL_SOURCES["cn_tech"]`（v0 漏列）。
- **DeepWiki 归 fetch**（D2）：代码验证 DeepWikiClient 只有 `fetch`，没有 search。

### Patent
- **refactor**：统一 Google Patents 实现——删除 `patent/google_patents.py` 的 Playwright 孤儿版 + 自写 _BrowserPool，`GooglePatentsClient` 成为 `GooglePatentsScraper` 的别名。`scraper` extras 移除 `playwright` 依赖。

### Concurrency
- **fix(concurrency)**：`loop._souwen_sem = sem  # type: ignore` 黑魔法 → `core.concurrency.get_semaphore(channel)` 基于 `WeakKeyDictionary[loop, Semaphore]`。两个独立 channel（`search` / `web`）互不阻塞；loop GC 后自动清理。

### Integrations
- **refactor(mcp)**：`integrations/mcp_server.py` → `integrations/mcp/server.py`；`integrations/_tools_bilibili.py` → `integrations/mcp/tools/bilibili.py`。原路径 shim 保留。

### Tests
- **test(registry)**：新增 `tests/registry/test_consistency.py` 含 21 项硬断言（D11 的 8 项 + 13 项补充）。每个 MethodSpec 的方法名在 Client 上真实存在 / 每个 param_map 的目标参数是方法签名参数 / 每个 config_field 在 SouWenConfig 上存在 / SourceType 规范化后 ⊆ registry / 12 项标准 capability 全部覆盖 / 各 domain 至少 1 个源等。

### Dependencies
- **chore(deps)**：删除 `requirements.txt` / `requirements-server.txt` / `requirements-full.txt` 三份文件。pyproject.toml `[project.optional-dependencies]` 是唯一事实源。Docker/HFS/ModelScope 改用 `pip install ".[server,tls,web,scraper]"`。
- **chore(deps)**：`scraper` extras 移除 `playwright`（v1 不再使用）。

### CI
- **ci**：新增 `.github/workflows/registry-consistency.yml`（每 PR 运行 registry 一致性测试）
- **ci**：新增 `.github/workflows/panel-sync.yml`（检查 panel/src/** 改动是否同步到 src/souwen/server/panel.html）

### Tools
- **tools**：新增 `tools/gen_sourcetype.py`（从 registry 派生 SourceType + `--check` 模式供 CI）
- **tools**：新增 `tools/gen_docs.py`（从 registry 生成 docs/data-sources.md 的 Markdown 表格）

### Frontend
- **feat(hooks)**：新增 `panel/src/core/hooks/useSearchPage.ts` 通用搜索 hook（按 domain 参数化）。4 皮肤 SearchPage 的视图层改造按后续版本推进。

### Docs
- **docs**：全量重写 README.md（按 v1 特性组织）
- **docs**：重写 docs/architecture.md（v1 三层分离 / SourceAdapter 核心 / 12 capability 矩阵 / 21 项一致性测试）
- **docs**：`tools/gen_docs.py -o docs/data-sources.md` 生成完整数据源清单（83 个源）

### Misc
- **chore**：`.gitignore` 中 CLAUDE.md 条目加注释说明（已入库文件不受影响）

### Breaking Changes

**无**。所有 v0 符号通过 shim 保留：
- `from souwen.paper import OpenAlexClient` ✓
- `from souwen.web import DuckDuckGoClient` ✓
- `from souwen.http_client import SouWenHttpClient` ✓
- `souwen search paper "..."` CLI 命令 ✓
- `GET /api/v1/search/paper?q=...` REST 路径 ✓
- `SouWenConfig.openalex_email` 等配置字段 ✓

v0 的 ALL_SOURCES 在 v1 从 registry 派生，**数值修正**：
- `ALL_SOURCES["general"]` 从 16 → 21（补全 ddg_news/images/videos + bing_cn + metaso）
- `ALL_SOURCES["social"]` 从 3 → 5（补全 twitter + facebook）
- `ALL_SOURCES["cn_tech"]` 新分类（v0 漏列，3 源）
- 总计 73 → 83

---

## v0.8.0

大版本升级：76 数据源 × 4 皮肤 × 全模式适配。

### Feature
- **VideoPage 全皮肤适配**：YouTube 热门/视频搜索/字幕提取页面从 souwen-classic 移植到 carbon/apple/ios（含 useVideoPage hook 抽取）
- **ToolsPage 全皮肤适配**：Wayback Machine CDX/可用性检测/存档工具页面移植到全部 4 套皮肤（含 useToolsPage hook 抽取）
- **版本号 0.7.3 → 0.8.0**

### Fix
- `routes.py` VALID_FETCH_PROVIDERS 补齐 mcp/site_crawler/deepwiki（API 400 → 正常）
- `models.py` ALL_SOURCES[fetch] 5→19（/sources 端点完整暴露）
- `source_registry.py` 补齐 3 个 fetch 注册（doctor/sources 完整覆盖）
- Panel useFetchPage.ts Provider 类型 + 4 套 FetchPage PROVIDERS 数组补齐

### Docs
- README / data-sources / configuration / api-reference / CHANGELOG / .env.example / souwen.example.yaml 全面更新

## v0.7.4

整合 PR #7 / #12 / #13 / #14 / #15 / #23 — 数据源数量从 66 增至 76，全链路同步（registry / models / routes / panel / CLI）。

### Feature
- **PR #7 — 飞书云文档**：新增 `feishu_drive` 源（`office` 分类），通过自建应用 App ID + App Secret 搜索企业飞书 / Lark 文档、表格、多维表格。
- **PR #12 — 智谱 AI Web Search Pro**：新增 `zhipuai` 源（`professional` 分类），含 AI 摘要与中文优化。配置项 `zhipuai_api_key`。
- **PR #13 — 阿里云 IQS（通义晓搜）**：新增 `aliyun_iqs` 源（`professional` 分类），LLM 优化的多源实时搜索 + AI 摘要。配置项 `aliyun_iqs_api_key`。
- **PR #14 — SiteCrawler + DeepWiki**：fetch 新增两个零配置提供者。
  - `site_crawler`：BFS 多页爬虫（参照 deepwiki-mcp `httpCrawler.ts` 复现），适合批量抓取整个文档站点。
  - `deepwiki`：抓取 deepwiki.com 上 GitHub 仓库的 AI 生成文档，使用 site_crawler + jina_reader 双策略。
- **PR #15 — HuggingFace Papers**：新增 `huggingface` 论文源，社区精选 + 语义搜索 + upvotes 热度排行，每篇均关联 arXiv ID。
- **PR #23 — Bing 增强 + fetch_content MCP 工具**：
  - 新增 `bing_cn` 源（必应中文 cn.bing.com），更适合中文检索场景。
  - MCP server 新增 `fetch_content` 工具，使 AI Agent 可直接通过 MCP 协议调用网页抓取（共 5 个 MCP 工具）。
- **本次集成审计**：
  - `ALL_SOURCES`（display）扩充至 66；`source_registry` 总计 76 条目。
  - fetch 提供者增至 19（含 `mcp` 协议提供者），跨 registry / models / routes / 4 套前端皮肤 / CLI 全部对齐。
  - 文档（README、`docs/data-sources.md`、`docs/configuration.md`、`docs/api-reference.md`）按当前实际数据源数量重写。

## v0.7.3

新增 11 个网页内容抓取提供者（总计 16 个）。

### Feature
- **Crawl4AI**：开源 Playwright 无头浏览器，适合 JS 重度页面（源码目录执行 `pip install -e ".[crawl4ai]"`）
- **Scrapfly**：JS 渲染 + AI 提取 + 反爬绕过
- **Diffbot**：AI 结构化文章提取（作者、日期、元数据）
- **ScrapingBee**：代理池 + JS 渲染 + 反爬
- **ZenRows**：代理池 + JS 渲染 + 自动解析
- **ScraperAPI**：大规模代理池 + JS 渲染
- **Apify**：平台化 Actor 爬虫（4000+ 预构建任务）
- **Cloudflare Browser Rendering**：边缘浏览器渲染，直出 Markdown
- **Wayback Machine**：Internet Archive 存档快照（免费，无需 Key）
- **newspaper4k**：新闻文章专用提取（作者、日期、关键词、NLP 摘要，源码目录执行 `pip install -e ".[newspaper]"`）
- **readability-lxml**：Mozilla Readability 算法（源码目录执行 `pip install -e ".[readability]"`）
- 共享 HTML→Markdown 提取工具（`_html_extract.py`），供 HTML 返回型提供者复用
- 新增 `cloudflare_api_token` / `cloudflare_account_id` 配置字段
- 前端 4 皮肤 + CLI + API 全部同步支持 16 个提供者
- source_registry 新增 11 个 fetch 类注册条目

### Refactor
- **wayback** + **newspaper** 改为继承 `BaseScraper`，获得 curl_cffi TLS 指纹 + WARP 代理支持
  - wayback: 快照抓取走 BaseScraper（curl_cffi + WARP），可用性检查走 httpx
  - newspaper: HTML 抓取走 BaseScraper，newspaper4k 仅做解析（不再使用自带 requests）

## v0.7.1

Web 内容抓取功能增强与修复。

### Feature
- **网页内容抓取页面**：4 个皮肤（souwen-classic、carbon、apple、ios）新增 FetchPage，支持批量 URL 输入、多提供商选择（builtin/jina_reader/tavily/firecrawl/exa）、超时配置、结果导出。
- **内置抓取增强**：trafilatura 提取改为原生 Markdown 输出，支持链接、图片、表格保留。

### Breaking Change
- **`content_format` 字段变更**：内置抓取器（builtin fetcher）的 `FetchResult.content_format` 从 `"text"` 改为 `"markdown"`。下游消费者若依赖 `content_format == "text"` 分支需适配。

### Fix
- 修复 CJK（中日韩）内容因空格分词导致的误判过短问题
- 修复 `with_metadata=True` 导致 YAML front-matter 注入正文
- 修复 metadata 为 None 时丢弃有效提取内容
- 修复前端 30s 硬编码超时覆盖用户配置的超时值
- 修复 `final_url` 未校验协议导致的 XSS 风险
- 修复 `fetch.failed` i18n key 冲突
- 修复 apple/ios 皮肤大量硬编码英文字符串
- 新增前端 20 URL 上限校验
- 修复表单 label 缺少 htmlFor/id 关联
- 修复加载中按钮未禁用可重复提交

### Security
- **SSRF 重定向防护**：BuiltinFetcherClient 关闭自动重定向，手动跟踪每一跳并校验目标 IP，防止多跳 302 跳转到云元数据/内网地址
- BaseScraper 新增 `follow_redirects` 参数（默认 `True`，内置抓取器设为 `False`）
- Carbon 皮肤修复 i18n 插值缺失（`fetch.validUrls` 未传 `count` 参数）
- `pyproject.toml` 声明 `web` 可选依赖组（`trafilatura>=1.0`）

## v0.7.0

新增 8 个数据源 + 源分类体系重构。

### Feature
- **8 个新数据源**：GitHub Search、StackOverflow、Reddit、Bilibili、Wikipedia、YouTube、知乎、微博。覆盖代码仓库、问答社区、社交媒体、视频平台、百科全书五大类别。
- **integration_type 分类体系**：将原有的 `tier`（0/1/2）+ `is_scraper`（bool）双轴模型替换为单一的 `integration_type` 字符串字段：`open_api`（公开接口）、`scraper`（爬虫抓取）、`official_api`（授权接口）、`self_hosted`（自托管）。
- **source_registry 新增 `get_sources_by_integration_type()` 查询函数**。
- **CLI 增强**：`list_sources` 和 `sources` 表格新增集成类型列。

### Refactor
- `SourceMeta` dataclass 移除 `tier: int` 和 `is_scraper: bool` 字段，新增 `integration_type: str`；`is_scraper` 保留为计算属性。
- `doctor.py` 按集成类型分组报告，替代按 tier 分组。
- `routes.py` API 响应中 `tier`/`is_scraper` 替换为 `integration_type`（breaking change）。
- 前端 4 皮肤全面适配：徽章颜色、边框样式、矩阵视图均按集成类型区分。
- `tierBadgeColor()` → `integrationBadgeColor()`，`tierLabel()` → `integrationTypeLabel()`。

### Docs
- `souwen.example.yaml` 添加 8 个新数据源配置项。
- `api-reference.md` 更新 doctor 接口示例。
- 全量清理代码中残留的 tier 旧注释和文档引用。

### Test
- 新增 4 个 `TestSourceRegistryIntegrationType` 单元测试。
- `web_sources` 枚举测试扩展至 18 项。
- 总计 407 Python 测试 + 41 前端测试通过。

## v0.6.3

安全加固 + 前端美学升级。16 项安全/质量问题修复，4 皮肤视觉增强。

### Security
- **SSRF 防护**（`pdf_fetcher.py`）：URL 下载前做 DNS 解析 + CIDR 黑名单，阻断 `localhost`/`127.x`/`10.x`/`172.16-31.x`/`192.168.x`/`169.254.x` 等内网穿透。
- **时序安全认证**（`auth.py`）：消除 `check_search_auth()` 中的早期返回，visitor/admin 密码均用 `compare_digest()` 且结果在两次比较后才合并。
- **Sed 注入防护**（`warp-init.sh`）：对用户输入做 `sed` 元字符转义（反斜杠优先序）。
- **API Key 遮蔽**（`cli.py`）：`config show` 不再显示前 4 位明文。

### Fix
- **CSS Modules 后代选择器脆弱性**（`SourcesPage.module.scss` / `.tsx`，commit `6f11c6d`）：将 `.filterTabActive .filterTabCount` 后代选择器改为独立的 `.filterTabCountActive` 修饰符类，避免 CSS Modules 哈希变更时样式失效。
- **ETag RFC 合规**（`app.py`）：`_etag_matches()` 支持多值和 `*` 通配。
- **base_url 验证**（`routes.py`）：拒绝非 `http(s)://` 前缀。
- **atexit 死锁**（`google_patents.py`）：关闭回调加 5 秒超时。
- **session_cache 容错**（`session_cache.py`）：添加 `except` 日志，防止静默丢异常。
- **异步 I/O**（`pdf_fetcher.py`）：文件写入改用 `asyncio.to_thread()`。
- **惰性 Semaphore**（`web/search.py`）：避免事件循环外初始化。
- **退出码修正**（`cli.py`）：`CancelledError` 用 `exit(1)`。
- **日志 regex 扩展**（`logging_config.py`）：覆盖更多敏感字段名。
- **init 容错**（`cli.py`）：配置文件写入加 `try-except`。
- **去重复日志**（`routes.py`）：移除冗余异常日志。

### Style
- **四皮肤美学升级**：souwen-classic（多层阴影/hover 提升）、apple（毛玻璃/圆角）、carbon（辉光/扫描线）、ios（过渡动画/hairline 分割线）。23 文件 +200/−38 行。

### Docs
- **全代码库中文注释覆盖**：补齐 `src/souwen/**` 模块/类/函数的中文 docstring，统一注释风格，便于团队 onboarding 与 AI Agent 阅读。
- **README / CHANGELOG 准确性修复**：
  - 默认 Web 搜索引擎组合更正为 `DuckDuckGo + Bing`（与 `web/search.py:253` 实际默认值一致）。
  - 皮肤数量更新为 4 套（`souwen-classic` / `carbon` / `apple` / `ios`），同步构建/开发命令示例（含 `VITE_SKINS=apple|ios`）。
  - 配置章节新增双密码（`SOUWEN_VISITOR_PASSWORD` / `SOUWEN_ADMIN_PASSWORD`）说明，旧 `SOUWEN_API_PASSWORD` 标注为统一回退。
  - 零配置数据源数量从「22」更正为「18」（5 论文 + 2 专利 + 9 爬虫 + 2 自建）。

## v0.6.2

Docker/HFS 部署修复。单文件变更、无逻辑改动。

### Fix
- **Dockerfile**：`pip install ".[server]"` → `pip install ".[server,tls]"`。v0.6.0 将
  `curl-cffi` 从默认依赖移入 `[tls]` extras，但 Dockerfile 未同步更新，导致镜像构建
  阶段 `python -c "import curl_cffi"` 以 `ModuleNotFoundError` 失败（HuggingFace Spaces
  等基于 Dockerfile 的部署直接中断）。现同时安装 `server + tls` 两个 extras，保留专利
  爬虫/TLS 指纹反爬能力。

## v0.6.1

CLI/API Server 二轮评审后对功能缺陷、一致性、UX 的修复。均为向后兼容，非破坏性。

### CLI
- `--version` / `-V`：打印版本并退出（此前缺失）。
- 全局 `-v` / `-vv` / `-q`：控制日志级别（默认 WARNING，`-v`→INFO、`-vv`→DEBUG、`-q`→仅警告）。
- `Ctrl+C` 优雅退出：所有 `asyncio.run()` 调用统一走 `_run_async()`，捕获 `KeyboardInterrupt` / `CancelledError` 后 exit 130。
- `search paper/patent/web` 新增 `--timeout / -t`：端点硬超时（秒），超时 exit 124。
- `config show`：改为显示"已配置（前 4 位）"/"未配置"状态，不再完全隐藏。
- `serve` 启动摘要：输出密码保护/Admin 锁定/Docs/CORS/trusted_proxies/监听地址等关键配置。

### API Server
- 所有搜索端点 `q` 参数加 `min_length=1, max_length=500`（空串与超长请求由 422 拒绝）。
- 所有搜索端点（paper/patent/web）新增 `timeout` query 参数：超时返回 **504 gateway_timeout**。
- `/search/web` 补齐 `response_model=SearchWebResponse`，含 `meta(requested/succeeded/failed)`，与 paper/patent 对齐。
- `/search/web` 支持 `per_page` 别名（`max_results` 保留向后兼容）。
- 错误码映射扩展：500→`internal_error`、502→`bad_gateway`、503→`service_unavailable`、504→`gateway_timeout`。
- 限流 **429** 响应补齐 `X-RateLimit-Limit` / `X-RateLimit-Remaining` / `X-RateLimit-Reset` + `Retry-After`。
- 新增 `GET /readiness`：轻量就绪检查（不做网络），Kubernetes readiness probe 就绪。
- 面板 `panel.html` 响应加 `ETag` + `Cache-Control: public, max-age=3600`，支持 `If-None-Match` 304 命中（减少重发 860KB）。
- Lifespan 启动/关停时打印 WARP 状态（owner/mode/status），不干预外部进程。

### 测试
- 新增 `tests/test_cli.py`（5 个用例：version、help、config show、sources、Ctrl+C exit 130）。
- `tests/test_server.py` 追加 17 个用例（q 校验、per_page 别名、X-RateLimit 头、/readiness、panel ETag/304、timeout→504、状态码映射、WARP 启动日志）。
- 总计 **302 passed**（v0.6.0 基线 280 → +22）。

## v0.6.0

全面评审后批量修复 P0（阻塞）与 P1（重要）问题。详见 session plan.md。

### 破坏性变更
- **Admin 端点默认锁定**：未设置 `api_password` 且未显式 `SOUWEN_ADMIN_OPEN=1` 时，`/api/v1/admin/*` 返回 401（原先无密码即开放）。
- **`curl-cffi` 移出核心依赖**：改为可选 extras（`tls`、`scraper`）。依赖 TLS impersonation 的用户需在源码目录执行 `pip install -e ".[tls]"`。
- **`/docs` 与 `/redoc` 默认关闭**：通过 `SOUWEN_EXPOSE_DOCS=1` 或 `expose_docs: true` 启用。
- **`retry.py` 签名变更**：`make_retry()` 接受 `retry_on` 白名单，默认异常集合外移为 `DEFAULT_*_EXCEPTIONS`。

### 并发与资源安全（P0）
- `search.py`：全局 `Semaphore(10)` 改为 per-event-loop 懒加载，修复跨事件循环共享导致的死锁/RuntimeError；新增 `SOUWEN_MAX_CONCURRENCY`。
- `http_client.py`：`OAuthClient._ensure_token` 增加 `asyncio.Lock` 防止并发刷新雷鸣群；`httpx.AsyncClient` 显式 `Limits(max_connections=100, max_keepalive=20, keepalive_expiry=30)`。
- `session_cache.py`：`_get_db` 双重检查锁防止并发建表；新增 `aclose()`；`get_session_cache()` 加 `threading.Lock`；应用 lifespan 收尾调用 `aclose()`。
- `patent/google_patents.py`：`_BrowserPool.shutdown()` 幂等 + `atexit` 注册，防止 Chromium 僵尸进程。

### 数据源健壮性（P0/P1）
- 新增 `_parsing.safe_parse_date`：统一容错 `None` / 空串 / `YYYY` / `YYYY-MM` / `YYYY-MM-DD` / ISO-T。`openalex`、`semantic_scholar`、`patentsview`、`pqai` 均切换到共享实现。
- Semantic Scholar：处理 429 `Retry-After`、401/403/503。
- 新增测试覆盖 429 / 401 / 503 / 缺失或畸形日期路径。

### 服务端安全（P0/P1）
- `server/limiter.py`：重写，参数校验、`deque(maxlen)` 有界、`get_client_ip(request, trusted_proxies)` 支持可信代理 XFF 解析。
- `server/app.py`：无密码时记录 WARN；`_panel_cache` 加锁；Warp reconcile 改为 `await`。
- `server/routes.py`：`/admin/ping` 输出最小化。
- `config.py`：新增 `trusted_proxies`、`expose_docs`；`SOUWEN_*` 支持逗号分隔 list。

### 日志与配置加固（P1）
- `logging_config.py`：`SensitiveDataFilter` 脱敏 `Bearer`/`token`/`api_key`/`password`。
- `config.py`：`_validate_proxy_url` 协议白名单（http/https/socks*），禁止 `file://`、`javascript:` 等；`resolve_proxy` 出口再校验。
- 面板 `authStore`：增加 `issuedAt` 和 30 分钟 TTL；`api.ts` 新增 `assertBaseUrlAllowed` + `VITE_ALLOWED_API_HOSTS` 白名单。

### 打包与 CI（P1）
- `pyproject.toml`：`curl-cffi` → `tls`/`scraper` extras；`dev` extras 添加 `pytest-cov`。
- `.github/workflows/ci.yml`：`pytest --cov` + codecov 上报；移除 `continue-on-error`。
- `tests/conftest.py`：autouse `get_config.cache_clear()` 夹具。
- `scraper/base.py`：Playwright `ImportError` 改为日志降级，不再硬崩溃。

### 测试
- 新增并发测试（`test_search.py`、`test_infra.py`、`test_session_cache.py`），新增 `test_logging.py`（11）、`test_config.py::TestProxyValidation`（7）、`test_semantic_scholar.py`（8）、`test_server.py` 服务端鉴权/限流/白名单（11）。
- 总计 **280 passed**（基线 215）。

## v0.5.0

### 新增
- **运行时皮肤切换**：支持在不同皮肤间实时切换（需页面刷新），不再需要重新构建
  - Skin Registry 模式：`registerSkin()` / `getActiveSkin()` / `listSkinIds()`
  - Vite 虚拟模块 `virtual:skin-loader` 按 `VITE_SKINS` 环境变量加载
  - CSS 命名空间隔离：`html[data-skin='xxx']` 作用域
- **皮肤切换下拉面板**：替代原有的循环按钮，显示皮肤名称、描述、选中状态
- **Carbon 真正浅色模式**：白色背景、深色文字、适当对比度（原有"浅色"仅为稍浅的深色）
- **经典皮肤宽度优化**：内容最大宽度从 1200px 提升到 1520px
- **全界面作者信息**：所有页面展示 @BlueSkyXN、项目地址、GPLv3 协议
- 皮肤切换时自动重置模式和配色方案为目标皮肤默认值
- 下拉面板支持 Escape 键关闭和点击外部关闭
- 下拉面板增加 `aria-expanded`、`aria-haspopup` 无障碍属性
- 所有硬编码颜色替换为 CSS 变量（grid-line、hero-glow、overlay-bg 等）

### 修复
- 修复皮肤切换后渲染错误组件的 bug（ES 模块提升导致）
- Docker 构建支持 `SKINS` 参数配置
- `ruff format` 格式化 10 个 Python 文件，CI 不再失败

### 文档
- README 添加作者信息、项目地址、GPLv3 协议
- CHANGELOG 更新至 v0.5.0
- pyproject.toml 作者信息更新为 @BlueSkyXN

## v0.4.0

### 新增
- 11 个新搜索引擎：SerpAPI、Firecrawl、Perplexity Sonar、Linkup、ScrapingDog、Startpage、Baidu、Mojeek、Yandex、Whoogle、Websurfx
- 67 个 mock 测试（pytest-httpx），覆盖 OpenAlex、Crossref、ArXiv、PatentsView、PQAI、Web 聚合搜索
- 代理池轮换（`proxy_pool` 配置 + 随机选取）
- Playwright 浏览器实例池化（`_BrowserPool` 单例复用 Chromium）
- 抽象限流器接口 `RateLimiterBase(ABC)`，支持 Redis 等分布式限流器扩展
- 全局并发度控制 `asyncio.Semaphore(10)`，防止连接过载
- CLI 搜索结果显示失败源警告
- **前端管理面板全面重设计**：参照 Apple/Google 设计语言，升级 UI/UX
  - Command Center 搜索页布局（居中英雄区、渐变光球、建议标签、⌘K 快捷键）
  - 仪表盘页增强（渐变统计卡片、健康环形图、脉动状态指示器）
  - 数据源页增强（彩色左边框、层级徽章、状态指示器）
  - 配置页增强（毛玻璃卡片、微光按钮动画、分组显示）
  - 无密码时自动登录
- **前端视觉主题系统**：支持 3 种强调色方案（星云 Nebula / 极光 Aurora / 黑曜石 Obsidian），明暗模式切换
- **前端多皮肤架构**：core/ + skins/ 分层，支持构建时选择皮肤
  - 共享层（core/）：stores、API 客户端、类型定义、i18n、工具函数
  - 皮肤层（skins/）：完全独立的组件、页面、样式、路由
  - 三层分离：Skin（构建时）→ Mode（运行时明暗）→ Scheme（运行时配色）
  - Vite 路径别名：`@core` / `@skin`，通过 `VITE_SKIN` 环境变量选择皮肤
- **Docker 多阶段构建**：新增 Node.js 构建阶段，支持 `--build-arg SKIN=xxx` 选择前端皮肤

### 修复
- 所有 8 个论文客户端 `total=` → `total_results=`（Pydantic v2 静默忽略 bug）
- 所有 8 个论文客户端 `extra=` → `raw=`（元数据丢失 bug）
- OpenAlex 配置字段名 `openalex_mailto` → `openalex_email`
- ConfigError 构造函数签名错误（TypeError 崩溃）
- ArXiv/PubMed XML 解析崩溃保护（try/except ET.ParseError）
- PubMed 整数转换、除零、分页计算
- Google URL 解码空值 IndexError
- Scraper Retry-After 解析崩溃 + 120s 上限
- EPO OPS range 计算安全
- PDF 获取器 BOM 容忍、窄异常捕获
- YAML 配置加载器支持嵌套和扁平两种格式

### 改进
- 会话缓存从同步 sqlite3 迁移到异步 aiosqlite
- 浏览器指纹库从 3 个扩展到 10 个（Chrome + Edge + Safari + Android）
- 异常处理区分 ConfigError / RateLimitError / 其他
- 所有论文客户端填充 journal/venue 字段
- Pydantic 模型添加 `extra="forbid"` 防止字段名拼写错误
- 统一版本号为单一来源 `__version__`
- Web API 客户端添加 JSON 解析保护
- 数据源列表抽取为共享常量 `ALL_SOURCES`
- HTTP-date Retry-After 解析兼容
- OAuth 响应 KeyError 保护
- TokenBucketLimiter rate 合法性校验

### 依赖
- 新增 `aiosqlite>=0.20.0`

## v0.3.0

### 新功能
- **YAML 配置**: 支持 `souwen.yaml` 配置文件，优先级 env > yaml > .env > 默认值
- **CLI 工具**: `souwen` 命令行工具，支持 `search paper/patent/web`, `config show/init`, `sources`, `serve`
- **FastAPI 服务**: REST API 端点 `/api/v1/search/{paper,patent,web}`, OpenAPI 文档自动生成
- **统一搜索门面**: `search()`, `search_papers()`, `search_patents()` 一个函数搞定
- **web_search() 增强**: engine_map 补全全部 10 个引擎（5 爬虫 + 5 API）

### 修复
- 版本号统一为 0.3.0（pyproject.toml / __init__.py / User-Agent）
- ruff 未使用导入修复

### 依赖
- 新增: `typer>=0.12`, `pyyaml>=6.0`
- 新增可选: `fastapi>=0.111`, `uvicorn[standard]>=0.29`（server extras）

## [0.2.0] - 2026-04-04

### Added
- **常规网页搜索模块** (`souwen.web`) — 10 个搜索引擎
  - **爬虫类（无需 Key，零配置即用）**
    - DuckDuckGoClient — DuckDuckGo HTML 搜索（uddg= URL 解码）
    - YahooClient — Yahoo 搜索（Bing 驱动，RU=/RK= URL 解码）
    - BraveClient — Brave 独立索引搜索
    - GoogleClient — Google 搜索（高风险，TLS 指纹 + 多 snippet 选择器）
    - BingClient — Bing 搜索（li.b_algo 选择器）
  - **API 类（需 Key / 自建实例）**
    - SearXNGClient — SearXNG 元搜索（一个接入 = 250+ 引擎）
    - TavilyClient — Tavily AI 搜索（为 Agent 设计，内置内容提取）
    - ExaClient — Exa 语义搜索（神经索引 + find_similar）
    - SerperClient — Serper Google SERP API（含 Knowledge Graph）
    - BraveApiClient — Brave 官方 REST API（免费 2000 次/月）
  - `web_search()` — 并发多引擎聚合搜索（asyncio.gather + URL 去重）
- **新数据模型**
  - `WebSearchResult` — 统一网页搜索结果模型
  - 10 个 `SourceType.WEB_*` 枚举值
- **新配置项**
  - `searxng_url` / `tavily_api_key` / `exa_api_key` / `serper_api_key` / `brave_api_key`
- **过盾特性**
  - 所有爬虫引擎基于 `BaseScraper`（curl_cffi TLS 指纹 + 浏览器头）
  - Google/Bing 专门调优延迟和重试策略

### Fixed
- `BaseScraper.close()` 中 curl_cffi `AsyncSession.close()` 缺少 `await`（资源泄漏）

## [0.1.0] - 2026-04-03

### Added
- 项目初始化
- **基础设施层**
  - `config.py` — 统一配置管理（环境变量 / .env / 默认值）
  - `models.py` — Pydantic v2 统一数据模型（PaperResult, PatentResult, SearchResponse）
  - `exceptions.py` — 6 类自定义异常体系
  - `rate_limiter.py` — 令牌桶 + 滑动窗口限流器
  - `http_client.py` — httpx async 统一客户端 + OAuth 2.0 Token 自动管理
- **8 个论文数据源**
  - OpenAlex (无需 Key)
  - Semantic Scholar (可选 Key，含 TLDR)
  - Crossref (无需 Key，DOI 权威源)
  - arXiv (无需 Key，Atom XML 解析，全文免费)
  - DBLP (无需 Key，计算机科学权威)
  - CORE (需 Key，开放获取)
  - PubMed (可选 Key，两步 XML 检索)
  - Unpaywall (需 Email，OA PDF 查找)
  - PDF 回退链获取器 (5 级降级策略)
- **8 个专利数据源**
  - PatentsView (无需 Key，USPTO 数据)
  - PQAI (无需 Key，语义检索)
  - EPO OPS (OAuth 2.0，CQL 检索)
  - USPTO ODP (API Key)
  - The Lens (Bearer Token，动态限流)
  - CNIPA (OAuth 2.0，中国专利)
  - PatSnap (API Key，172 司法管辖区)
  - Google Patents (爬虫兜底)
- **爬虫层**
  - `BaseScraper` — 礼貌爬取基类（自适应限速、UA 轮换）
  - `GooglePatentsScraper` — Google Patents 爬虫实现
- **示例和测试**
  - `examples/search_papers.py` — 论文搜索示例
  - `examples/search_patents.py` — 专利搜索示例
  - 15 个基础设施层单元测试
