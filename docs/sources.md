# Source census

> 由 `tools/gen_sources_doc.py` 从最近的 census 报告生成；不要手改本文件。
> 判定口径：PASS = 3 查询 ≥2 有效；WARN = 1；FAIL = 0。取两次 leg 中较好的一次。
> SKIP 单列缺少配置或未启用的源。NOT PROBED 表示报告没有覆盖该源。
> 来源报告 leg：warp-on, warp-off（逐源取较优者，备注里保留该源实际来自哪条 leg）。
> run：[50654373267](https://github.com/BlueSkyXN/SouWen/actions/runs/50654373267)
> 源码 SHA：`fd5fa5904e28b947e10834c33a37755f8e972044`
> WARP：`warp=on verified after 1 attempts`

汇总：PASS 32 · SKIP 5 · WARN 4，共 41 源（其中 36 源有体检结果）。

| 源 | 结果 | 有效/总数 | 备注 |
|---|---|---|---|
| `arxiv` | PASS | 3/3 | [warp-on] all probes valid |
| `arxiv_fulltext` | PASS | 3/3 | [warp-on] all probes valid |
| `baidu` | PASS | 3/3 | [warp-on] all probes valid |
| `bing_news` | PASS | 3/3 | [warp-on] all probes valid |
| `builtin-fetch` | PASS | 3/3 | [warp-on] all probes valid |
| `crossref` | PASS | 3/3 | [warp-on] all probes valid |
| `datacite` | PASS | 3/3 | [warp-on] all probes valid |
| `doaj` | PASS | 3/3 | [warp-on] all probes valid |
| `eric` | PASS | 3/3 | [warp-on] all probes valid |
| `europepmc` | PASS | 3/3 | [warp-on] all probes valid |
| `figshare` | PASS | 3/3 | [warp-on] all probes valid |
| `github` | PASS | 3/3 | [warp-on] all probes valid |
| `google_news` | PASS | 3/3 | [warp-on] all probes valid |
| `hal` | PASS | 3/3 | [warp-on] all probes valid |
| `huggingface` | PASS | 3/3 | [warp-on] all probes valid |
| `iacr` | PASS | 2/3 | [warp-on] only 1 valid items |
| `ietf` | PASS | 3/3 | [warp-on] all probes valid |
| `internet_archive` | PASS | 3/3 | [warp-on] all probes valid |
| `jina_reader` | PASS | 3/3 | [warp-on] all probes valid |
| `juejin` | PASS | 3/3 | [warp-on] all probes valid |
| `library_of_congress` | PASS | 3/3 | [warp-on] all probes valid |
| `open_library` | PASS | 2/3 | [warp-on] invalid_upstream_response |
| `openaire` | PASS | 3/3 | [warp-on] all probes valid |
| `openalex` | PASS | 3/3 | [warp-on] all probes valid |
| `pubmed` | PASS | 3/3 | [warp-on] all probes valid |
| `so360` | PASS | 2/3 | [warp-on] deadline_exceeded |
| `stackoverflow` | PASS | 3/3 | [warp-on] all probes valid |
| `wayback` | PASS | 3/3 | [warp-on] all probes valid |
| `wikipedia` | PASS | 3/3 | [warp-on] all probes valid |
| `yahoo` | PASS | 2/3 | [warp-on] provider_unavailable |
| `yahoo_japan` | PASS | 3/3 | [warp-on] all probes valid |
| `zenodo` | PASS | 3/3 | [warp-on] all probes valid |
| `brave` | WARN | 1/3 | [warp-on] only 2 valid items |
| `coolapk` | WARN | 1/3 | [warp-on] only 0 valid items |
| `duckduckgo_news` | WARN | 1/3 | [warp-on] deadline_exceeded; provider_unavailable |
| `osti` | WARN | 1/3 | [warp-off] invalid_upstream_response |
| `epo_ops` | SKIP | – | [warp-on] missing_configuration |
| `patentsview` | SKIP | – | [warp-on] disabled |
| `searxng` | SKIP | – | [warp-on] missing_configuration |
| `uspto_odp` | SKIP | – | [warp-on] missing_configuration |
| `youtube` | SKIP | – | [warp-on] missing_configuration |
