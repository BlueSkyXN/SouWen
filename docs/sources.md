# Source census

> 由 `tools/gen_sources_doc.py` 从最近的 census 报告生成；不要手改本文件。
> 判定口径：PASS = 3 查询 ≥2 有效；WARN = 1；FAIL = 0。取两次 leg 中较好的一次。
> NOT PROBED 表示这次报告没有覆盖该源。可能是尚未接入、缺少免费 Key 或未配置自建实例。
> 来源报告 leg：warp-on, warp-off（逐源取较优者，备注里保留该源实际来自哪条 leg）。
> run：[48975157191](https://github.com/BlueSkyXN/SouWen/actions/runs/48975157191)
> 源码 SHA：`7a0d7595220f85cca30cc2594fbcc8edadad5aea`
> WARP：`warp=on verified after 1 attempts`

汇总：FAIL 3 · PASS 27 · WARN 5 · NOT PROBED 4，共 39 源（其中 35 源有体检结果）。

| 源 | 结果 | 有效/总数 | 备注 |
|---|---|---|---|
| `arxiv` | PASS | 3/3 | [warp-on] all probes valid |
| `arxiv_fulltext` | PASS | 3/3 | [warp-on] all probes valid |
| `baidu` | PASS | 3/3 | [warp-on] all probes valid |
| `brave` | PASS | 2/3 | [warp-off] only 2 valid items |
| `builtin-fetch` | PASS | 3/3 | [warp-on] all probes valid |
| `crossref` | PASS | 3/3 | [warp-on] all probes valid |
| `datacite` | PASS | 3/3 | [warp-on] all probes valid |
| `doaj` | PASS | 3/3 | [warp-on] all probes valid |
| `eric` | PASS | 3/3 | [warp-on] all probes valid |
| `figshare` | PASS | 3/3 | [warp-on] all probes valid |
| `github` | PASS | 3/3 | [warp-on] all probes valid |
| `google_news` | PASS | 3/3 | [warp-on] all probes valid |
| `hal` | PASS | 3/3 | [warp-on] all probes valid |
| `huggingface` | PASS | 3/3 | [warp-on] all probes valid |
| `iacr` | PASS | 2/3 | [warp-on] only 1 valid items |
| `internet_archive` | PASS | 2/3 | [warp-on] bad_gateway |
| `jina_reader` | PASS | 3/3 | [warp-on] all probes valid |
| `juejin` | PASS | 3/3 | [warp-on] all probes valid |
| `library_of_congress` | PASS | 3/3 | [warp-on] all probes valid |
| `open_library` | PASS | 2/3 | [warp-on] bad_gateway |
| `openaire` | PASS | 3/3 | [warp-on] all probes valid |
| `openalex` | PASS | 3/3 | [warp-on] all probes valid |
| `pubmed` | PASS | 3/3 | [warp-on] all probes valid |
| `stackoverflow` | PASS | 3/3 | [warp-on] all probes valid |
| `wayback` | PASS | 3/3 | [warp-on] all probes valid |
| `wikipedia` | PASS | 3/3 | [warp-on] all probes valid |
| `yahoo_japan` | PASS | 3/3 | [warp-on] all probes valid |
| `coolapk` | WARN | 1/3 | [warp-on] only 0 valid items |
| `duckduckgo_news` | WARN | 1/3 | [warp-on] gateway_timeout; bad_gateway |
| `osti` | WARN | 1/3 | [warp-off] bad_gateway |
| `so360` | WARN | 1/3 | [warp-on] gateway_timeout; only 2 valid items |
| `zenodo` | WARN | 1/3 | [warp-on] bad_gateway |
| `europepmc` | FAIL | 0/3 | [warp-on] bad_gateway |
| `searxng` | FAIL | 0/3 | [warp-on] bad_gateway |
| `yahoo` | FAIL | 0/3 | [warp-on] bad_gateway; gateway_timeout |
| `epo_ops` | NOT PROBED | – | needs free key: EPO_CONSUMER_KEY, EPO_CONSUMER_SECRET |
| `patentsview` | NOT PROBED | – | needs free key: PATENTSVIEW_API_KEY |
| `uspto_odp` | NOT PROBED | – | needs free key: USPTO_API_KEY |
| `youtube` | NOT PROBED | – | needs free key: YOUTUBE_API_KEY |
