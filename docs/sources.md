# Source census

> 由 `tools/gen_sources_doc.py` 生成。结果对应下列体检运行。
> 每个受测来源有 3 个固定样本。至少 2 个有效为 PASS，1 个为 WARN，0 个为 FAIL。汇总按每个来源表现较好的一侧计算。
> SKIP 表示缺少配置或未启用。NOT PROBED 表示报告没有覆盖该源。
> 运行开始时间（UTC）：2026-12-22T06:54:35Z，第 1 次尝试。两侧均经过核验，表中数字为有效样本数 / 总样本数。
> run：[50994801020](https://github.com/BlueSkyXN/SouWen/actions/runs/50994801020)
> 源码 SHA：`43dffbb973bba75dd27b53c965261ad592563d48`

汇总：PASS 32 · SKIP 5 · WARN 4，共 41 源（其中 36 源有体检结果）。

| 来源 | 较好结果 | WARP 开启 | WARP 关闭 | 未达标样本 |
|---|---|---:|---:|---|
| `arxiv` | PASS | 3/3 | 3/3 | — |
| `arxiv_fulltext` | PASS | 3/3 | 3/3 | — |
| `bing_news` | PASS | 3/3 | 3/3 | — |
| `builtin-fetch` | PASS | 3/3 | 3/3 | — |
| `crossref` | PASS | 3/3 | 3/3 | — |
| `datacite` | PASS | 3/3 | 2/3 | 关：`deadline_exceeded` |
| `doaj` | PASS | 3/3 | 3/3 | — |
| `eric` | PASS | 3/3 | 3/3 | — |
| `europepmc` | PASS | 3/3 | 3/3 | — |
| `figshare` | PASS | 3/3 | 3/3 | — |
| `github` | PASS | 3/3 | 3/3 | — |
| `google_news` | PASS | 3/3 | 3/3 | — |
| `hal` | PASS | 3/3 | 3/3 | — |
| `huggingface` | PASS | 3/3 | 3/3 | — |
| `iacr` | PASS | 2/3 | 2/3 | 开：样本未达标；关：样本未达标 |
| `ietf` | PASS | 3/3 | 3/3 | — |
| `internet_archive` | PASS | 3/3 | 3/3 | — |
| `jina_reader` | PASS | 3/3 | 3/3 | — |
| `juejin` | PASS | 3/3 | 3/3 | — |
| `library_of_congress` | PASS | 2/3 | 3/3 | 开：`deadline_exceeded` |
| `open_library` | PASS | 2/3 | 2/3 | 开：`invalid_upstream_response`；关：`invalid_upstream_response` |
| `openaire` | PASS | 3/3 | 3/3 | — |
| `openalex` | PASS | 3/3 | 3/3 | — |
| `osti` | PASS | 0/3 | 3/3 | 开：`deadline_exceeded` |
| `pubmed` | PASS | 2/3 | 2/3 | 开：`invalid_upstream_response`；关：`invalid_upstream_response` |
| `so360` | PASS | 0/3 | 2/3 | 开：`deadline_exceeded`；关：样本未达标 |
| `stackoverflow` | PASS | 3/3 | 3/3 | — |
| `wayback` | PASS | 3/3 | 3/3 | — |
| `wikipedia` | PASS | 2/3 | 3/3 | 开：`invalid_upstream_response` |
| `yahoo` | PASS | 0/3 | 2/3 | 开：`provider_unavailable`、`deadline_exceeded`；关：`provider_unavailable` |
| `yahoo_japan` | PASS | 3/3 | 3/3 | — |
| `zenodo` | PASS | 3/3 | 3/3 | — |
| `baidu` | WARN | 1/3 | 1/3 | 开：`deadline_exceeded`；关：`deadline_exceeded` |
| `brave` | WARN | 0/3 | 1/3 | 开：`deadline_exceeded`；关：样本未达标 |
| `coolapk` | WARN | 0/3 | 1/3 | 开：样本未达标；关：样本未达标 |
| `duckduckgo_news` | WARN | 1/3 | 0/3 | 开：`provider_unavailable`；关：`provider_unavailable` |
| `epo_ops` | SKIP | 缺配置 | 缺配置 | — |
| `patentsview` | SKIP | 已禁用 | 已禁用 | — |
| `searxng` | SKIP | 缺配置 | 缺配置 | — |
| `uspto_odp` | SKIP | 缺配置 | 缺配置 | — |
| `youtube` | SKIP | 缺配置 | 缺配置 | — |
