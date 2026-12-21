# 内置来源说明

SouWen 有 37 个搜索源和 4 个抓取源。想直接开始检索，可先试 `crossref`、`arxiv`、`baidu` 或 `github`。这四个源均可不填 Key 查询，在下表的雷电网桥测试中都返回了有效结果。

- **免费免 Key** 只看本程序使用的公开查询或阅读方式。网页、RSS 和公开接口都可能限流，检索到记录也不保证能下载付费全文。自建服务另计部署和上游成本。
- **免费凭据** 说明是否有可用的免费申请渠道。标为“可选”时可先不填，标为“必填”时须申请并配置。“—”表示 SouWen 在该入口没有使用凭据。账户条件、额度和配置字段见[凭据申请](#凭据申请)。
- **默认** 表示内置候选，表内顺序就是同领域的默认尝试顺序。可用 `--provider ID` 单独指定来源。`收录` 和 `命中` 分别指收录量和关键词命中量，详见[统计能力](cli.md#查收录量和命中量)。

## 怎样读网络实测

2026-12-21，在中国大陆同一台 macOS 设备上对照测试。**默认网络**沿用当时的系统路由和隧道。**雷电网桥**显式指定 Thunderbolt Bridge、网桥源 IP 和网桥 DNS，未启用 SouWen 的 WARP 或上游代理。结果只描述该设备在测试时段的表现。其他地区、运营商和时间可按[网络选项](cli.md#指定出站网卡源-ipdns-和-hosts)复测。

对每个来源用 `souwen doctor --live --level direct --only <来源 ID>` 运行两轮相同的 [3 个固定样本](../scripts/census/queries.json)，分别使用源码环境和本地安装的 wheel。表中显示**达标次数 / 6 次尝试**。每次搜索至少返回 3 条带标题和有效链接的结果才计入，抓取要求正文至少 500 字符且通过验证页检查。部分网页源按声明从指纹模式起步。未配置凭据、自建地址或已停用的源记作“未测”。

在 36 个实际测试的来源中，雷电网桥有 **19 个来源两轮均达标**（每轮至少 2/3），`so360` 两轮分别为 2/3 和 1/3。其余 16 个来源在这些样本中均为 0/6。另有 5 个来源缺少配置或已禁用。

**0/6** 表示这些样本没有达标，可能是超时、限流、拒绝访问或有效结果太少。举例来说，`builtin-fetch` 的固定样本都是维基百科页面，另用同一网桥读取 RFC 8200 能取得正文。`figshare` 和 `library_of_congress` 复测时均收到 HTTP 403。自动体检环境的历史结果另见[源状态表](sources.md)。

## 网页 `web`（6 个）

| 来源 | 适合查询的内容 | 默认 | 统计 | 免费免 Key | 免费凭据 | 默认网络 | 雷电网桥 |
|---|---|---|---|---|---|---|---|
| `yahoo_japan` | Yahoo! JAPAN 的日文网页搜索结果 | 是 | — | 是 | — | 6/6 | 0/6 |
| `so360` | 360 搜索的中文网页 | 是 | — | 是 | — | 5/6 | 3/6 |
| `baidu` | 百度网页的自然搜索结果 | 是 | — | 是 | — | 6/6 | 6/6 |
| `brave` | Brave Search 的公开网页结果，使用网页入口 | 是 | — | 是 | — | 0/6 | 0/6 |
| `yahoo` | Yahoo 国际站的网页结果，使用 `--provider yahoo` 点名 | 否 | — | 是 | — | 0/6 | 0/6 |
| `searxng` | 自建 SearXNG 聚合搜索，需先配置 `searxng_url` | 否 | — | 自建决定 | — | 未测 | 未测 |

## 新闻 `news`（3 个）

| 来源 | 适合查询的内容 | 默认 | 统计 | 免费免 Key | 免费凭据 | 默认网络 | 雷电网桥 |
|---|---|---|---|---|---|---|---|
| `google_news` | Google 新闻 RSS，保留媒体、日期和报道链接 | 是 | — | 是 | — | 6/6 | 0/6 |
| `bing_news` | Bing 新闻 RSS，提取原报道链接 | 是 | — | 是 | — | 6/6 | 0/6 |
| `duckduckgo_news` | DuckDuckGo 新闻，按关键词检索报道 | 是 | — | 是 | — | 1/6 | 0/6 |

## 论文与学术 `paper`（16 个）

| 来源 | 适合查询的内容 | 默认 | 统计 | 免费免 Key | 免费凭据 | 默认网络 | 雷电网桥 |
|---|---|---|---|---|---|---|---|
| `huggingface` | Hugging Face Papers，适合查机器学习新论文 | 是 | — | 是 | — | 6/6 | 0/6 |
| `crossref` | [Crossref](https://www.crossref.org/documentation/retrieve-metadata/rest-api/access-and-authentication) 的论文、期刊和 DOI 元数据 | 是 | 收录、命中 | 是 | — | 6/6 | 6/6 |
| `openalex` | OpenAlex 学术作品、引用数和开放获取信息 | 是 | 收录、命中 | 是，低额度 | 可申请，可选 | 6/6 | 6/6 |
| `datacite` | [DataCite](https://support.datacite.org/docs/rest-api) 注册的公开数据集、软件和预印本 DOI | 是 | 收录、命中 | 是 | — | 1/6 | 4/6 |
| `zenodo` | Zenodo 开放仓储中的论文、数据和软件 | 是 | 命中 | 是 | 可申请，可选 | 6/6 | 5/6 |
| `eric` | 美国教育科学研究所 [ERIC](https://eric.ed.gov/?api=) 教育研究文献 | 是 | 收录、命中 | 是 | — | 6/6 | 5/6 |
| `pubmed` | NCBI PubMed 的生物医学文献和摘要 | 是 | 收录、命中 | 是 | 可申请，可选 | 4/6 | 4/6 |
| `figshare` | [Figshare](https://docs.figshare.com/v2/) 公开数据、论文和研究附件 | 是 | — | 是 | — | 6/6 | 0/6 |
| `europepmc` | Europe PMC 生命科学文献和开放全文线索 | 是 | 收录、命中 | 是 | — | 4/6 | 6/6 |
| `hal` | 法国 [HAL](https://api.archives-ouvertes.fr/docs/search) 学术开放存档 | 是 | 收录、命中 | 是 | — | 6/6 | 6/6 |
| `doaj` | DOAJ 开放获取期刊中的文章 | 是 | 收录、命中 | 是 | 出版方账户 | 6/6 | 6/6 |
| `iacr` | IACR ePrint 密码学预印本 | 是 | — | 是 | — | 4/6 | 4/6 |
| `arxiv` | [arXiv](https://info.arxiv.org/help/api/user-manual.html) 的预印本、摘要和论文链接 | 是 | 收录、命中 | 是 | — | 6/6 | 6/6 |
| `openaire` | OpenAIRE Graph 收录的研究成果 | 是 | 收录、命中 | 是 | 可申请，可选 | 6/6 | 6/6 |
| `osti` | 美国能源部 [OSTI](https://www.osti.gov/api/v1/docs) 科技报告和研究成果 | 是 | 命中 | 是 | — | 6/6 | 6/6 |
| `ietf` | [IETF Datatracker](https://datatracker.ietf.org/api/) 的 RFC 和互联网草案，使用 `--provider ietf` 点名 | 否 | 收录、命中 | 是 | — | 6/6 | 6/6 |

## 专利 `patent`（3 个，默认候选为空）

| 来源 | 适合查询的内容 | 默认 | 统计 | 免费免 Key | 免费凭据 | 默认网络 | 雷电网桥 |
|---|---|---|---|---|---|---|---|
| `epo_ops` | 欧洲专利局 OPS 的公开专利文献 | 否 | — | 否 | 可申请，必填 | 未测 | 未测 |
| `patentsview` | 美国 PatentsView 旧检索接口，默认禁用 | 否 | — | 否 | 暂停新发 | 未测 | 未测 |
| `uspto_odp` | 美国专利商标局开放数据门户的专利申请记录 | 否 | — | 否 | 须验证，必填 | 未测 | 未测 |

## 图书 `book`（3 个）

| 来源 | 适合查询的内容 | 默认 | 统计 | 免费免 Key | 免费凭据 | 默认网络 | 雷电网桥 |
|---|---|---|---|---|---|---|---|
| `library_of_congress` | [美国国会图书馆](https://www.loc.gov/apis/json-and-yaml/working-within-limits/) 图书目录 | 是 | 收录、命中 | 是 | — | 6/6 | 0/6 |
| `open_library` | [Open Library](https://openlibrary.org/developers/api) 书目、作品和版本信息 | 是 | 命中 | 是 | — | 4/6 | 0/6 |
| `internet_archive` | [Internet Archive](https://archive.org/advancedsearch.php) 文本类馆藏 | 是 | 收录、命中 | 是 | — | 0/6 | 0/6 |

## 代码 `code`（2 个）

| 来源 | 适合查询的内容 | 默认 | 统计 | 免费免 Key | 免费凭据 | 默认网络 | 雷电网桥 |
|---|---|---|---|---|---|---|---|
| `stackoverflow` | Stack Overflow 编程问答，支持中英文技术词 | 是 | — | 是 | 可申请，可选 | 6/6 | 6/6 |
| `github` | GitHub 公开仓库的名称、描述和 README | 是 | 命中 | 是 | 可申请，可选 | 6/6 | 6/6 |

## 社区 `community`（2 个）

| 来源 | 适合查询的内容 | 默认 | 统计 | 免费免 Key | 免费凭据 | 默认网络 | 雷电网桥 |
|---|---|---|---|---|---|---|---|
| `juejin` | 掘金技术文章和社区内容 | 是 | — | 是 | — | 6/6 | 6/6 |
| `coolapk` | 经 DuckDuckGo 网页检索酷安帖子 | 是 | — | 是 | — | 1/6 | 0/6 |

## 百科 `wiki`（1 个）

| 来源 | 适合查询的内容 | 默认 | 统计 | 免费免 Key | 免费凭据 | 默认网络 | 雷电网桥 |
|---|---|---|---|---|---|---|---|
| `wikipedia` | 中文维基百科条目 | 是 | 收录、命中 | 是 | — | 6/6 | 0/6 |

## 视频 `videos`（1 个，默认候选为空）

| 来源 | 适合查询的内容 | 默认 | 统计 | 免费免 Key | 免费凭据 | 默认网络 | 雷电网桥 |
|---|---|---|---|---|---|---|---|
| `youtube` | YouTube Data API v3 的视频检索 | 否 | — | 否 | 可申请，必填 | 未测 | 未测 |

## 抓取源（4 个，`fetch` 使用）

| 来源 | 适合读取的内容 | 免费免 Key | 免费凭据 | 默认网络 | 雷电网桥 |
|---|---|---|---|---|---|
| `builtin-fetch` | 通用网页正文提取，优先静态读取，必要时尝试浏览器渲染 | 是 | — | 6/6 | 0/6 |
| `arxiv_fulltext` | 读取有 HTML 版本的 arXiv 论文全文 | 是 | — | 6/6 | 6/6 |
| `wayback` | 查询 Internet Archive 历史快照，作为原网页的后备 | 是 | — | 6/6 | 0/6 |
| `jina_reader` | 通过 Jina Reader 提取正文，默认关闭自动兜底 | 是 | 可申请，可选 | 6/6 | 0/6 |

## 凭据申请

以下按 SouWen 当前调用的接口列出。把环境变量名去掉 `SOUWEN_` 前缀并转成小写，即为常规 YAML 字段名。专利和视频领域的默认候选为空，配置凭据后可以先用 `--provider` 单独查询。要按领域自动选源，再把来源加入完整的 `search_defaults` 表。示例见 [souwen.example.yaml](../souwen.example.yaml)。

| 来源 | 申请方式和免费范围 | 环境变量或 YAML 字段 |
|---|---|---|
| `openalex` | [免费账户](https://help.openalex.org/access/pricing/)每天有 1 美元等值的 API 预算。[匿名查询](https://help.openalex.org/api/authentication/)额度较低，超出免费预算前请检查账户的预付设置。 | `SOUWEN_OPENALEX_API_KEY` |
| `pubmed` | 从 [NCBI 账户设置](https://www.ncbi.nlm.nih.gov/sites/books/NBK53593/?report=printable)创建 Key。常规上限从每秒 3 次提高到每秒 10 次。 | `SOUWEN_PUBMED_API_KEY` |
| `openaire` | [注册后获取访问令牌](https://graph.openaire.eu/docs/8.0.1/apis/terms/)，认证后请求上限更高。使用有效的访问令牌，过期后需要更新。 | `SOUWEN_OPENAIRE_API_KEY` |
| `zenodo` | 在 [Zenodo 开发者设置](https://developers.zenodo.org/)创建个人令牌。公开记录可以匿名查询，认证后允许更大的单页结果集。 | `SOUWEN_ZENODO_ACCESS_TOKEN` |
| `doaj` | [公开检索](https://blog.doaj.org/2026/03/03/doajs-new-premium-metadata-services/)免费。DOAJ 另提供[出版方账户密钥](https://doaj.org/apply/publisher-responsibilities/)，普通读者无需申请，未确认通用免费提额途径。 | `SOUWEN_DOAJ_API_KEY` |
| `github` | 在 GitHub 账户中创建个人访问令牌。公开仓库可匿名搜索，[仓库搜索上限](https://docs.github.com/en/rest/search/search)通常为匿名每分钟 10 次、认证后每分钟 30 次。 | `SOUWEN_GITHUB_TOKEN` |
| `stackoverflow` | 在 [Stack Apps 注册应用](https://stackapps.com/apps/oauth/register)取得请求 Key，[配额](https://api.stackexchange.com/docs/throttle)按应用和 IP 等条件计算。 | `SOUWEN_STACKOVERFLOW_API_KEY` |
| `epo_ops` | [注册 EPO OPS 并创建应用](https://www.epo.org/en/searching-for-patents/data/web-services/ops)取得一对凭据。非付费账户每周可用 4 GB。 | `SOUWEN_EPO_CONSUMER_KEY` 和 `SOUWEN_EPO_CONSUMER_SECRET` |
| `uspto_odp` | [注册 USPTO.gov 账户](https://www.uspto.gov/subscription-center/2026/register-access-usptos-open-data-portal)，按[门户说明](https://data.uspto.gov/apis/getting-started)完成所需验证并申请个人 Key。账户资格和实际发放以门户为准。 | `SOUWEN_USPTO_API_KEY` |
| `patentsview` | [原接口说明](https://github.com/PatentsView/PatentSearch-API/blob/main/docs/docs/Search%20API/SearchAPIReference.md)标注暂停发新 Key。[数据已向 ODP 迁移](https://www.uspto.gov/subscription-center/2026/patentsview-migrating-uspto-open-data-portal-march-20)。旧源默认禁用，未验证旧 Key 仍可用。 | `SOUWEN_PATENTSVIEW_API_KEY` |
| `youtube` | 按 [Google 官方步骤](https://developers.google.com/youtube/v3/getting-started)创建项目、启用 YouTube Data API v3、创建 API Key。项目有默认免费查询配额，超额需要申请。 | `SOUWEN_YOUTUBE_API_KEY` |
| `jina_reader` | [Reader](https://jina.ai/en-US/reader)支持免 Key 阅读和免费 Key。启用后会把要读的 URL 发给 Jina。 | YAML 中设置 `sources.jina_reader.api_key`，自动兜底另设 `jina_fallback_enabled: true` |

## 统计能力汇总

- 同时支持收录量与命中量（14 个）：`arxiv`、`crossref`、`datacite`、`doaj`、`eric`、`europepmc`、`hal`、`ietf`、`internet_archive`、`library_of_congress`、`openaire`、`openalex`、`pubmed`、`wikipedia`。
- 仅支持命中量（4 个）：`github`、`open_library`、`osti`、`zenodo`。
- 机器可读字段对应的能力、鉴权引用和目标域名见[自动生成的数据源清单](data-sources.md)。
