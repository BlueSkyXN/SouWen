# SouWen

[中文](README.md) | **English**

> Search public sources, read web pages and check scholarly index sizes with the CLI
> or the bundled Agent Skill. Python uses the same local core. MCP and HTTP are optional.

[![Python](https://img.shields.io/badge/python-≥3.10-blue)](https://www.python.org/)
[![License](https://img.shields.io/badge/license-GPLv3-blue)](LICENSE)
[![Version](https://img.shields.io/badge/version-3.3.0-brightgreen)](https://github.com/BlueSkyXN/SouWen/releases/tag/v3.3.0)

**Author**: [@BlueSkyXN](https://github.com/BlueSkyXN) · **Repository**: [github.com/BlueSkyXN/SouWen](https://github.com/BlueSkyXN/SouWen) · **License**: [GPLv3](LICENSE)

> **Disclaimer: for learning and technical research only.** Do not use it in violation of
> applicable laws or third-party terms of service. All data comes from the public endpoints
> of each source; SouWen never proxies credential-gated content.

---

## CLI and Agent Skill

Download the standalone CLI for your platform from [v3.3.0](https://github.com/BlueSkyXN/SouWen/releases/tag/v3.3.0).
On macOS and Linux, rename it to `souwen`, run `chmod +x souwen` and put it on your PATH.
On Windows, use `souwen.exe`. The binary includes a Python runtime, TLS support and text extraction.
It unpacks to a per-user cache on first use. The wheel provides the Python API and optional services.

```bash
souwen --version
souwen sources --domain paper
souwen stats arxiv
souwen stats ietf
souwen search "RFC 8200" --provider ietf --stats --json
souwen stats arxiv --query "ethernet" --json
souwen search "ethernet" --provider arxiv,openalex,crossref --limit 5 --stats --json
souwen fetch "https://arxiv.org/stats/monthly_submissions" --max-chars 3000
```

The CLI works on its own. To add the [Agent Skill](src/souwen/skills/souwen/SKILL.md),
run `souwen skill install`. The default destination is `~/.agents/skills/souwen`.
Use `--dir DIR` for a different skills parent directory or `--dry-run` for a preview.
Reload skills in the host after installation. Neither entry needs a running server.

`stats` reports each source's corpus size. Add `--query` for live query matches.
`search --stats` uses the same request to show matches and page sizes separately.
RFCs, drafts and draft revisions are reported separately. Collections overlap. See the [CLI guide in Chinese](docs/cli.md) for details.

## Overview

The core provides two operations.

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
**41 built-in sources** include 37 search and 4 fetch providers. 14 report collection sizes and 18 report query matches.
<!-- END AUTO: SOURCE METRICS -->

For stdio MCP from source, install `".[mcp,tls,web]"` and run `souwen mcp`.

## MCP

stdio (Claude Code, Codex, and other hosts):

```json
{
  "mcpServers": {
    "souwen": {
      "command": "uvx",
      "args": ["--from", "souwen[mcp,tls,web] @ https://github.com/BlueSkyXN/SouWen/releases/download/v3.3.0/souwen-3.3.0-py3-none-any.whl", "souwen", "mcp"]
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

For per-source diagnostics, add `"diagnostics": true` to `POST /search`. Each entry in
`provider_outcomes` gives the number of items returned by that source before merging,
or an error code such as `rate_limited`. The field is omitted by default.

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

## Node.js and TypeScript

The [Node.js SDK](typescript/README.md) runs inside a Node.js 22+ server process and searches Crossref, OpenAlex, IETF and GitHub. It needs no Python runtime or separate service. Once a version is released, npm can install the `.tgz` directly from GitHub Releases. For development, build the archive locally. Page reading is off by default. Applications can opt into proxies, native HTTP clients and article extractors through `souwen/optional`. See the [capability comparison](typescript/compatibility.md).

## Install & deploy

Install the option you need in a virtual environment. Find packages and checksums on [GitHub Releases](https://github.com/BlueSkyXN/SouWen/releases/tag/v3.3.0).

To install the base package from source, run `python -m pip install .` at the repository root.

```bash
wheel_url="https://github.com/BlueSkyXN/SouWen/releases/download/v3.3.0/souwen-3.3.0-py3-none-any.whl"
python -m pip install "souwen[tls] @ ${wheel_url}"              # CLI with TLS support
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

- Use `--interface`, `--egress-ip`, `--dns-server` and `--hosts` to select a local interface, source address, DNS servers and hostname mappings. Run `souwen config check` to verify local binding. See the [network options](docs/cli.md#指定出站网卡源-ipdns-和-hosts) and [source guide](docs/source-guide.md) in Chinese.
- For proxy-capable sources, `sources.<id>.proxy` selects the proxy for fallback.
  Use `inherit` for the global setting, `none` to disable proxies, or an explicit URL.
  Browser requests support a SOCKS5 upstream.
- `sources.<id>.timeout` limits one source attempt in seconds. Static retrieval and
  browser rendering share the same `builtin-fetch` budget. With a fallback available and
  no per-source timeout, the default fetch reserves up to eight seconds for fallback. Disabling this source also
  disables its browser fallback.

- `web` starts with Yahoo! JAPAN, 360 Search and Baidu. Brave supplements sparse results. Use `--provider yahoo` to request Yahoo explicitly. Custom lists keep their order.
- `news` uses Google News, Bing News and DuckDuckGo News. Bing News extracts article links from RSS. Google News links may redirect.
  If you keep a custom `search_defaults.news` list when upgrading from 3.0, add `bing_news` to include the new source.
- `patent` and `videos` have empty default lists. Configure the required credentials, enable
  the provider and add its ID to `search_defaults.patent` or `search_defaults.videos`.
- Run `souwen doctor` to check local settings or `souwen doctor --live --only google_news`
  to check a source over the network.

## Sources & census

GitHub Actions runs the zero-key census in the root image on Sundays and on pushes to
`main` and `agent-first`. Open a [census run](https://github.com/BlueSkyXN/SouWen/actions/workflows/census.yml)
to compare the six core domains, successful fetches and archived pages with WARP on and off.
Download `census-summary` for JSON and Markdown. A direct fallback is marked `UNVERIFIED`
when WARP cannot connect. The [source table](docs/sources.md) identifies its commit and run.
Releases require both runs to pass at least 9 of 10 searches in each core domain, fetch
at least 24 of 30 pages and complete a long-page continuation check. A failed WARP
connection blocks publication. Disabled and unconfigured sources are marked `SKIP`.

## Architecture

```
src/souwen/
  agent.py          shared search, fetch, source listing and detailed results
  runtime.py        provider discovery and service composition
  stats.py          corpus sizes and query matches
  cli.py            command line with optional service entry points
  skills/souwen/    bundled Agent Skill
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
