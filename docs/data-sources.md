# SouWen Provider v2 数据源清单

本页由各源的 `source.py` 生成。Manifest Registry 与 Provider Manager 是唯一运行时事实来源。

核心动作是 `search` 和 `fetch`。CLI 通过 `stats` 查询原站收录量（`corpus`）或关键词命中量（`query`）。各源的收录范围和计量单位见[命令行指南](cli.md)。

## 摘要

| 指标 | 数量 |
|---|---:|
| Provider packages | **41** |
| Provider adapters | **41** |
| Search packages | **37** |
| Fetch packages | **4** |
| 收录量 | **14** |
| 关键词命中量 | **18** |

## 内置 Provider packages

| Provider | Capabilities | Stats | Availability | Auth references | Network contract | Browser | Costed |
|---|---|---|---|---|---|---:|---:|
| `arxiv` | `search` | corpus, query | `search:configured` | none | `export.arxiv.org` | no | no |
| `arxiv_fulltext` | `fetch` | — | `fetch:configured` | none | `arxiv.org` | no | no |
| `baidu` | `search` | — | `search:configured` | none | `www.baidu.com` | yes | no |
| `bing_news` | `search` | — | `search:configured` | none | `www.bing.com` | no | no |
| `brave` | `search` | — | `search:configured` | none | `search.brave.com` | yes | no |
| `builtin-fetch` | `fetch` | — | `fetch:always` | none | none | no | no |
| `coolapk` | `search` | — | `search:configured` | none | `html.duckduckgo.com` | yes | no |
| `crossref` | `search` | corpus, query | `search:configured` | none | `api.crossref.org` | no | no |
| `datacite` | `search` | corpus, query | `search:configured` | none | `api.datacite.org` | no | no |
| `doaj` | `search` | corpus, query | `search:always` | optional: `DOAJ_API_KEY` | `doaj.org` | no | no |
| `duckduckgo_news` | `search` | — | `search:configured` | none | `duckduckgo.com` | yes | no |
| `epo_ops` | `search` | — | `search:configured` | required: `EPO_CONSUMER_KEY`, `EPO_CONSUMER_SECRET` | `ops.epo.org` | no | no |
| `eric` | `search` | corpus, query | `search:configured` | none | `api.ies.ed.gov` | no | no |
| `europepmc` | `search` | corpus, query | `search:configured` | none | `www.ebi.ac.uk` | no | no |
| `figshare` | `search` | — | `search:configured` | none | `api.figshare.com` | no | no |
| `github` | `search` | query | `search:always` | optional: `GITHUB_TOKEN` | `api.github.com` | no | no |
| `google_news` | `search` | — | `search:configured` | none | `news.google.com` | no | no |
| `hal` | `search` | corpus, query | `search:configured` | none | `api.archives-ouvertes.fr` | no | no |
| `huggingface` | `search` | — | `search:configured` | none | `huggingface.co` | no | no |
| `iacr` | `search` | — | `search:configured` | none | `eprint.iacr.org` | no | no |
| `ietf` | `search` | corpus, query | `search:configured` | none | `datatracker.ietf.org` | no | no |
| `internet_archive` | `search` | corpus, query | `search:configured` | none | `archive.org` | no | no |
| `jina_reader` | `fetch` | — | `fetch:always` | optional: `JINA_API_KEY` | `r.jina.ai` | no | no |
| `juejin` | `search` | — | `search:configured` | none | `api.juejin.cn` | no | no |
| `library_of_congress` | `search` | corpus, query | `search:configured` | none | `www.loc.gov` | no | no |
| `open_library` | `search` | query | `search:configured` | none | `openlibrary.org` | no | no |
| `openaire` | `search` | corpus, query | `search:always` | optional: `OPENAIRE_API_KEY` | `api.openaire.eu` | no | no |
| `openalex` | `search` | corpus, query | `search:configured` | optional: `OPENALEX_API_KEY` | `api.openalex.org` | no | no |
| `osti` | `search` | query | `search:configured` | none | `www.osti.gov` | no | no |
| `patentsview` | `search` | — | `search:configured` | required: `PATENTSVIEW_API_KEY` | `search.patentsview.org` | no | no |
| `pubmed` | `search` | corpus, query | `search:configured` | optional: `PUBMED_API_KEY` | `eutils.ncbi.nlm.nih.gov` | no | no |
| `searxng` | `search` | — | `search:configured` | none | `configured_self_hosted_endpoint` | no | no |
| `so360` | `search` | — | `search:configured` | none | `www.so.com` | yes | no |
| `stackoverflow` | `search` | — | `search:always` | optional: `STACKOVERFLOW_API_KEY` | `api.stackexchange.com` | no | no |
| `uspto_odp` | `search` | — | `search:configured` | required: `USPTO_API_KEY` | `data.uspto.gov` | no | no |
| `wayback` | `fetch` | — | `fetch:always` | none | `archive.org`, `web.archive.org` | no | no |
| `wikipedia` | `search` | corpus, query | `search:always` | none | `zh.wikipedia.org` | no | no |
| `yahoo` | `search` | — | `search:configured` | none | `search.yahoo.com` | no | no |
| `yahoo_japan` | `search` | — | `search:configured` | none | `search.yahoo.co.jp` | yes | no |
| `youtube` | `search` | — | `search:configured` | required: `YOUTUBE_API_KEY` | `www.googleapis.com` | no | no |
| `zenodo` | `search` | query | `search:always` | optional: `ZENODO_ACCESS_TOKEN` | `zenodo.org` | no | no |

## 重新生成与校验

```bash
PYTHONPATH=src python3 tools/gen_docs.py --write
PYTHONPATH=src python3 tools/gen_docs.py --check
```
