# SouWen

中文 | **[English](README.en.md)**

> Free search & fetch for AI agents: two actions (`search`, `fetch`), two entries
> (MCP + HTTP API), and one core skill — making free sources actually work behind
> WARP, proxies, and a headless browser.

[![Python](https://img.shields.io/badge/python-≥3.10-blue)](https://www.python.org/)
[![License](https://img.shields.io/badge/license-GPLv3-blue)](LICENSE)
[![Version](https://img.shields.io/badge/version-3.0.0a5-orange)](https://github.com/BlueSkyXN/SouWen/releases/tag/v3.0.0a5)

**Author**: [@BlueSkyXN](https://github.com/BlueSkyXN) · **Repository**: [github.com/BlueSkyXN/SouWen](https://github.com/BlueSkyXN/SouWen) · **License**: [GPLv3](LICENSE)

> **Disclaimer: for learning and technical research only.** Do not use it in violation of
> applicable laws or third-party terms of service. All data comes from the public endpoints
> of each source; SouWen never proxies credential-gated content.

---

## Overview

SouWen does exactly two things:

- **`search(query, domain, limit)`** — concurrently queries several free sources in one
  domain, merges and dedupes by normalized URL, and falls through to the next batch of
  sources on failure. Domains: `web`, `news`, `paper`, `patent`, `book`, `code`,
  `community`, `wiki`, `videos`.
- **`fetch(url, max_chars, start)`** — retrieves a page's main content (Markdown); long
  pages continue via `start`. A site handler (arxiv paper pages) runs first, then generic
  fetch, with wayback as the unreachable-page fallback.

Underneath sits an egress ladder: `direct → impersonate (curl_cffi fingerprints) →
proxy (WARP / user proxy) → browser (Playwright Chromium)`. The most common death of a
free source is a datacenter-IP block — the ladder escalates within a single request and
the process remembers the last working level per host. Missing Chromium or a proxy simply
skips that level.

<!-- BEGIN AUTO: SOURCE METRICS -->
- **39 built-in Provider v2 packages** and **39 capability adapters**.
  - Search: **35** packages · LLM Search: **0** · Fetch: **4**.
<!-- END AUTO: SOURCE METRICS -->

The counts above and the default source lists below describe the current source tree.
The `uvx` and wheel examples use `v3.0.0a5`, which ships with 36 sources. To use Google
News RSS, 360 Search and Yahoo! JAPAN, run `python -m pip install ".[mcp,tls,web]"`
from the repository root in a new virtual environment, then start `souwen mcp` from that environment.

## MCP

stdio (Claude Code, Codex, and other hosts):

```json
{
  "mcpServers": {
    "souwen": {
      "command": "uvx",
      "args": ["--from", "souwen[mcp,tls,web] @ https://github.com/BlueSkyXN/SouWen/releases/download/v3.0.0a5/souwen-3.0.0a5-py3-none-any.whl", "souwen", "mcp"]
    }
  }
}
```

The MCP server exposes exactly two tools: `search(query, domain="web", limit=8)` and
`fetch(url, max_chars=20000, start=0)`. Source status travels as the `souwen://sources`
resource.

## HTTP API

```bash
# Install the HTTP service option below, then start the server
souwen serve --port 8000
```

| Route | Description |
|---|---|
| `POST /search` | `{"query": "...", "domain": "web", "limit": 8}` → `{"results": [...], "sources": [...], "partial": bool}` |
| `POST /fetch` | `{"url": "...", "max_chars": 20000, "start": 0}` → `{"title", "url", "content", "total_chars", "start", "next_start", "egress", "sources"}` |
| `GET /sources` | per-source domain and availability |
| `GET /healthz` | probe |
| `/mcp` | MCP streamable HTTP |

To search arXiv by title, send
`{"query":"ti:\"Attention Is All You Need\"","domain":"paper","providers":["arxiv"]}`
to `POST /search`. For `/fetch`, use an arXiv `/abs/` or `/html/` URL. Full-text extraction
requires an HTML version of the paper. The built-in fetcher does not parse PDFs.

Each `/fetch` request returns up to 200,000 characters. Pass `next_start` as `start`
until it is `null`. `total_chars` counts retrieved text, up to 1,000,000 characters.
The optional `"truncated": true` flag indicates that part of the original was unavailable.
A `wayback` entry in `sources` identifies an archived snapshot.

Auth: set `user_password` (env `SOUWEN_USER_PASSWORD`) and send
`Authorization: Bearer <password>` or `X-SouWen-Token`. Unset or invalid credentials
get 401 (fail-closed); set `user_password` to an empty string `""` to open the
endpoint explicitly.

## Python

```python
from souwen import search, fetch

results = await search("attention is all you need", domain="paper", limit=8)
page = await fetch("https://arxiv.org/abs/1706.03762", max_chars=20000)
```

## Install & deploy

Install the option you need in a virtual environment. Find packages and checksums on [GitHub Releases](https://github.com/BlueSkyXN/SouWen/releases).

```bash
wheel_url="https://github.com/BlueSkyXN/SouWen/releases/download/v3.0.0a5/souwen-3.0.0a5-py3-none-any.whl"
python -m pip install "souwen[tls,web] @ ${wheel_url}"          # Python library
python -m pip install "souwen[mcp,tls,web] @ ${wheel_url}"      # stdio MCP
python -m pip install "souwen[server,tls,web,robots,scraper] @ ${wheel_url}"  # HTTP service with /mcp
python -m pip install "souwen[browser] @ ${wheel_url}" && playwright install chromium  # optional browser egress

docker build -t souwen . && docker run -p 49265:49265 -e SOUWEN_USER_PASSWORD=... souwen
```

## Configuration

Zero-key sources run with no configuration. `souwen.example.yaml` is the full template:
search candidate order (`search_defaults`, refreshed from the census), WARP modes
(wireproxy / usque / external), and per-source settings for activation, proxies and
credentials. Omit `search_defaults` to follow future defaults. When the entire YAML
candidate table matches a previous template with an empty `images` entry, SouWen
uses the current defaults without rewriting the file. Custom lists retain their order.
The retired `semantic_scholar` entry in a paper list is skipped with a warning.

- For proxy-capable sources, `sources.<id>.proxy` selects the proxy for fallback.
  Use `inherit` for the global setting, `none` to disable proxies, or an explicit URL.
  Browser requests support a SOCKS5 upstream.
- `sources.<id>.timeout` limits one source attempt in seconds. Static retrieval and
  browser rendering share the same `builtin-fetch` budget. Disabling this source also
  disables its browser fallback.

- `web` starts with Yahoo! JAPAN, 360 Search and Baidu. Brave and Yahoo supplement sparse results. Explicitly configured source lists keep their order.
- `news` uses DuckDuckGo News and Google News RSS. Google News links may redirect.
- `patent` and `videos` have empty default lists. Configure the free credentials, enable
  the provider and add its ID to `search_defaults.patent` or `search_defaults.videos`.
- Run `souwen doctor` to check local settings or `souwen doctor --live --only google_news`
  to check a source over the network.

## Sources & census

Pushes to `main` and `agent-first` and a weekly Sunday schedule run the zero-key census
in the root image. The reports list per-source results, successful queries by domain,
and successful page fetches with WARP on and off. The source table names the commit and
run it covers. [Latest runs](https://github.com/BlueSkyXN/SouWen/actions/workflows/census.yml) · [Source table](docs/sources.md)

## Architecture

```
src/souwen/
  agent.py          facade: search / fetch / sources (shared by MCP, HTTP, Python)
  cli.py            souwen mcp | serve | doctor
  modules/search    domain selection, concurrency, dedupe, fallback, compact projection
  modules/fetch     site handlers → generic fetch → extractor chain → paginated cache
  common_runtime/   transport, egress ladder, SSRF, rate limiting, WARP support
  providers/        one package per source (declaration + spec + adapter) + private clients
  server/           FastAPI routes, auth, limiter, MCP server, doctor
```

SSRF validation (`common_runtime/security/fetch_target.py`) is non-negotiable: HTTP and
browser traffic (every redirect hop) is validated before connecting, and browser traffic
is pinned to the validated IP through a loopback proxy.

## License

[GPLv3](LICENSE)
