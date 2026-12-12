# Source census

> 由 `tools/gen_sources_doc.py` 从最近的 census 报告生成；不要手改本文件。
> 判定口径：PASS = 3 查询 ≥2 有效；WARN = 1；FAIL = 0。取两次 leg 中较好的一次。
> NOT PROBED 表示这次报告没有覆盖该源。可能是尚未接入、缺少免费 Key 或未配置自建实例。
> 来源报告 leg：warp-on, warp-off（逐源取较优者，备注里保留该源实际来自哪条 leg）。
> run：[48952984563](https://github.com/BlueSkyXN/SouWen/actions/runs/48952984563)
> 源码 SHA：`8f9f0ac450353b8ac64d8a59a45b42720e909993`
> WARP：`warp=on verified after 1 attempts`

汇总：FAIL 2 · PASS 25 · WARN 6 · NOT PROBED 6，共 39 源（其中 33 源有体检结果）。

| 源 | 结果 | 有效/总数 | 备注 |
|---|---|---|---|
| `arxiv` | PASS | 3/3 | [warp-on] all probes valid |
| `arxiv_fulltext` | PASS | 3/3 | [warp-on] all probes valid |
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
| `wayback` | PASS | 2/3 | [warp-on] bad_gateway |
| `wikipedia` | PASS | 3/3 | [warp-on] all probes valid |
| `zenodo` | PASS | 3/3 | [warp-on] all probes valid |
| `baidu` | WARN | 1/3 | [warp-on] gateway_timeout |
| `brave` | WARN | 1/3 | [warp-off] gateway_timeout; only 2 valid items |
| `coolapk` | WARN | 1/3 | [warp-on] only 0 valid items |
| `duckduckgo_news` | WARN | 1/3 | [warp-on] gateway_timeout; bad_gateway |
| `europepmc` | WARN | 1/3 | [warp-on] gateway_timeout |
| `osti` | WARN | 1/3 | [warp-off] bad_gateway |
| `searxng` | FAIL | 0/3 | [warp-on] bad_gateway |
| `yahoo` | FAIL | 0/3 | [warp-on] bad_gateway; gateway_timeout |
| `epo_ops` | NOT PROBED | – | needs free key: EPO_CONSUMER_KEY, EPO_CONSUMER_SECRET |
| `patentsview` | NOT PROBED | – | needs free key: PATENTSVIEW_API_KEY |
| `so360` | NOT PROBED | – | not covered by this run |
| `uspto_odp` | NOT PROBED | – | needs free key: USPTO_API_KEY |
| `yahoo_japan` | NOT PROBED | – | not covered by this run |
| `youtube` | NOT PROBED | – | needs free key: YOUTUBE_API_KEY |
