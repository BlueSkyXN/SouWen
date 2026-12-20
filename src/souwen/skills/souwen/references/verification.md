# 核验与计数

## 查论文

按研究问题选关键词和必要的同义词。综合检索先用 `--domain paper`。要比较指定索引，明确给出 `--provider arxiv,openalex,crossref`，默认搜索在结果足够时会提前结束。

优先用 `identifiers` 中的 DOI 或 arXiv ID 对照原文。预印本和正式发表版可能重叠，标题相同而 DOI 冲突时分开核对。`citation_count` 为空时保留未知。引用量随索引和日期变化，勿跨源求和。只有元数据或摘要时，明确可核验的范围。

## 查新闻与网页

将原始公告、标准组织或作者发布的页面放在转载之前。分别核对发布日期、事件日期和更新日期。`fetch` 的 `url` 是落地页，查看 `sources` 中有无 `wayback`，并标明存档证据的时间范围。若不能确定原文时间，保留不确定性。

## 解释数字

| 字段 | 可以回答的问题 |
|---|---|
| `stats[].corpus_count` | 指定原站在 `observed_at` 时报告的收录量 |
| `stats[].matched` | 该数据源对当前检索条件报告的总命中数 |
| `stats[].returned` | 该源本次实际交给合并步骤的记录数 |
| `search` 顶层 `returned` | 合并、去重并应用 `--limit` 后交付的条数 |

`stats` 的口径包括 arXiv 文章、DataCite 公开 DOI、PubMed 记录和中文维基百科条目等。核对 `source_url`、`unit` 和时间。分源报告，不能由此推算自建库已入库多少条或有多少可下载全文。

`relation` 为 `eq` 时引用原站报告值，`gte` 时加“至少”，`estimate` 时加“约”。IETF 的 `breakdown` 将 RFC、草案和修订事件分开列出。引用文档量用主行，修订事件不能与文档数相加。

`reported` 可引用，`cached` 为真时同时说明观察时间。需要最新值时用 `stats --refresh`。`stale` 是刷新失败后保留的旧值。`unknown`、`failed`、`unavailable`、`unsupported` 均不能当作零。关键词计数实时查询，分词和覆盖范围因源而异。

## 处理失败

检索有效但 `partial` 为真时，保留有依据的结果并指出失败源。限流时减少重复请求。诊断配置先用 `config check` 和 `sources ID`，避免输出原始配置或凭据。只读取标准输出中的 JSON，诊断在标准错误。`stats` 即使没有可用数字也可能返回含状态的 JSON，结合退出码判断。
