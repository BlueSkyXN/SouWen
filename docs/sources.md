# Source census

> 由 `tools/gen_sources_doc.py` 从最近的 census 报告生成；不要手改本文件。
> 判定口径：PASS = 3 查询 ≥2 有效；WARN = 1；FAIL = 0。取两次 leg 中较好的一次。
> NOT PROBED 表示这次报告没有覆盖该源。可能是尚未接入、缺少免费 Key 或未配置自建实例。
> 来源报告 leg：warp-on, warp-off（逐源取较优者，备注里保留该源实际来自哪条 leg）。
> run：[47642302702](https://github.com/BlueSkyXN/SouWen/actions/runs/47642302702)
> 源码 SHA：`979e6fa0435da1925d0d118d5d0eda5b63ef35a1`
> WARP：`warp=on verified after 1 attempts`

汇总：FAIL 4 · PASS 24 · WARN 4 · NOT PROBED 5，共 37 源（其中 32 源有体检结果）。

| 源 | 结果 | 有效/总数 | 备注 |
|---|---|---|---|
| `arxiv` | PASS | 3/3 | [warp-on] all probes valid |
| `arxiv_fulltext` | PASS | 3/3 | [warp-on] all probes valid |
| `baidu` | PASS | 2/3 | [warp-on] only 0 valid items |
| `builtin-fetch` | PASS | 3/3 | [warp-on] all probes valid |
| `crossref` | PASS | 3/3 | [warp-on] all probes valid |
| `datacite` | PASS | 3/3 | [warp-on] all probes valid |
| `doaj` | PASS | 3/3 | [warp-on] all probes valid |
| `eric` | PASS | 3/3 | [warp-on] all probes valid |
| `europepmc` | PASS | 3/3 | [warp-on] all probes valid |
| `figshare` | PASS | 3/3 | [warp-on] all probes valid |
| `github` | PASS | 2/3 | [warp-on] bad_gateway |
| `hal` | PASS | 3/3 | [warp-on] all probes valid |
| `huggingface` | PASS | 3/3 | [warp-on] all probes valid |
| `iacr` | PASS | 2/3 | [warp-on] only 1 valid items |
| `internet_archive` | PASS | 3/3 | [warp-on] all probes valid |
| `jina_reader` | PASS | 3/3 | [warp-on] all probes valid |
| `juejin` | PASS | 3/3 | [warp-on] all probes valid |
| `open_library` | PASS | 2/3 | [warp-on] bad_gateway |
| `openaire` | PASS | 3/3 | [warp-on] all probes valid |
| `openalex` | PASS | 3/3 | [warp-on] all probes valid |
| `pubmed` | PASS | 3/3 | [warp-on] all probes valid |
| `stackoverflow` | PASS | 3/3 | [warp-on] all probes valid |
| `wayback` | PASS | 3/3 | [warp-on] all probes valid |
| `wikipedia` | PASS | 3/3 | [warp-on] all probes valid |
| `brave` | WARN | 1/3 | [warp-off] gateway_timeout; only 1 valid items |
| `coolapk` | WARN | 1/3 | [warp-on] only 0 valid items |
| `duckduckgo_news` | WARN | 1/3 | [warp-on] gateway_timeout; bad_gateway |
| `osti` | WARN | 1/3 | [warp-on] bad_gateway |
| `library_of_congress` | FAIL | 0/3 | [warp-on] gateway_timeout |
| `searxng` | FAIL | 0/3 | [warp-on] bad_gateway |
| `yahoo` | FAIL | 0/3 | [warp-on] only 0 valid items; gateway_timeout |
| `zenodo` | FAIL | 0/3 | [warp-on] gateway_timeout |
| `epo_ops` | NOT PROBED | – | needs free key: EPO_CONSUMER_KEY, EPO_CONSUMER_SECRET |
| `google_news` | NOT PROBED | – | not covered by this run |
| `patentsview` | NOT PROBED | – | needs free key: PATENTSVIEW_API_KEY |
| `uspto_odp` | NOT PROBED | – | needs free key: USPTO_API_KEY |
| `youtube` | NOT PROBED | – | needs free key: YOUTUBE_API_KEY |
