# SouWen

[中文](README.md) | **English**

> SouWen lets AI agents and automation scripts search across public sources (`search`) and read page content (`fetch`). Use the CLI, Agent Skill, Python or Node.js locally, or connect over MCP or HTTP.

[![Python](https://img.shields.io/badge/python-≥3.10-blue)](https://www.python.org/)
[![License](https://img.shields.io/badge/license-GPLv3-blue)](LICENSE)
[![Version](https://img.shields.io/badge/version-3.4.0-brightgreen)](https://github.com/BlueSkyXN/SouWen/releases/tag/v3.4.0)

**Author**: [@BlueSkyXN](https://github.com/BlueSkyXN) · **Repository**: [github.com/BlueSkyXN/SouWen](https://github.com/BlueSkyXN/SouWen) · **License**: [GPLv3](LICENSE)

> **For learning and technical research only.** Follow applicable laws and each source's terms of service. Some sources require credentials. See the [source guide](docs/source-guide.md#凭据申请) for access requirements and quotas.

---

## CLI and Agent Skill

Download the standalone CLI for your platform from [v3.4.0](https://github.com/BlueSkyXN/SouWen/releases/tag/v3.4.0).
On macOS and Linux, rename it to `souwen`, run `chmod +x souwen` and put it on your PATH.
On Windows, use `souwen.exe`. The binary includes a Python runtime, TLS support and text extraction.
It unpacks to a per-user cache on first use. The standalone CLI includes the Skill installer. For `souwen mcp` and `souwen serve`, [install the Python package with the appropriate extras](#install--deploy). Docker also provides the HTTP service.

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
RFCs, drafts and draft revisions are reported separately. Collections overlap. See the [CLI guide](docs/cli.md), [source guide](docs/source-guide.md) and [source catalog](docs/data-sources.md) for details in Chinese.

The current source tree adds [structured results](docs/search-fetch.md) for the CLI, HTTP API and both SDKs. These features require a local build until the next release. Try `souwen search "optics" --provider crossref,openalex --limit 2 --detailed` to see per-source matches, duplicate counts, omitted records and messages. Use `fetch --detailed` for extraction quality, snapshot details and continuation offsets.

## Overview

The CLI, Skill, Python, MCP and HTTP API share the Python core. The [Node.js SDK](#nodejs-and-typescript) runs independently and supports a subset of sources.

- **`search(query, domain, limit)`** queries sources in parallel, merges results, removes duplicates and tries more sources when needed. Choose from `web`, `news`, `paper`, `patent`, `book`, `code`, `community`, `wiki` and `videos`.
- **`fetch(url, max_chars, start)`** extracts the main text of a page. Use `start` to continue reading. Site-specific handlers run first, followed by generic extraction. Wayback can supply a snapshot if the original page is unavailable.

The Python runtime can try direct connections, TLS impersonation, proxies (WARP or a user proxy) and browser rendering (Playwright Chromium). It skips unavailable options and respects the connection methods supported by each source. See the [architecture guide](docs/architecture.md) in Chinese.

<!-- BEGIN AUTO: SOURCE METRICS -->
**41 built-in sources** include 37 search and 4 fetch providers. 14 report collection sizes and 18 report query matches.
<!-- END AUTO: SOURCE METRICS -->

## MCP

For local stdio connections, the host starts SouWen. Both examples use `uvx` to run v3.4.0. Install uv and make sure the host can find `uvx`. The first launch downloads the package and its dependencies.

**Codex CLI** can register the server directly.

```bash
codex mcp add souwen -- uvx --from "souwen[mcp,tls,web] @ https://github.com/BlueSkyXN/SouWen/releases/download/v3.4.0/souwen-3.4.0-py3-none-any.whl" souwen mcp
```

**Claude Code and other hosts that use `mcpServers`** can use this JSON configuration.

```json
{
  "mcpServers": {
    "souwen": {
      "command": "uvx",
      "args": ["--from", "souwen[mcp,tls,web] @ https://github.com/BlueSkyXN/SouWen/releases/download/v3.4.0/souwen-3.4.0-py3-none-any.whl", "souwen", "mcp"]
    }
  }
}
```

To run from source, execute `python -m pip install ".[mcp,tls,web]"` at the repository root, then have the host run `souwen mcp` from that environment. For a deployed server, connect to the [Streamable HTTP endpoint at `/mcp`](#http-api).

The current source build adds source selection, identifier lookup and query previews to search. Try `souwen search "RFC 8200" --match rfc --explain --json` locally. See the [query guide](docs/search-fetch.md). These options require a newer build than v3.4.0.

MCP provides two tools, `search(query, domain="web", limit=8)` and `fetch(url, max_chars=20000, start=0)`. The `souwen://sources` resource lists sources, domains and availability under the current configuration. Use `souwen doctor --live` to check connectivity.

## HTTP API

Install the [HTTP service extras](#install--deploy) and export a nonempty `SOUWEN_USER_PASSWORD` in the server's shell. Check that the first command reports `user_auth` as `set` before starting the server. This example listens only on the local machine. Omitting `--host` binds to `0.0.0.0`.

```bash
souwen config show --json
souwen serve --host 127.0.0.1 --port 8000
```

Open [http://127.0.0.1:8000/](http://127.0.0.1:8000/) to view and try requests in Swagger UI. **SouWen 3.x no longer includes a search page or admin panel.** Use the endpoints below for search and retrieval, and YAML or environment variables for configuration.

| Route | Description |
|---|---|
| `POST /search` | Send `query`. Defaults to `domain="web"` and `limit=8`. Returns `results`, `sources` and `partial` |
| `POST /fetch` | Send `url` and optionally `provider`. Reads 20,000 characters from `start=0` by default. Returns `content`, sources and a continuation offset |
| `GET /sources` | Domain, configured availability and reason for each source |
| `/mcp` | MCP Streamable HTTP |
| `GET /healthz` | Public liveness check with process status and version |
| `GET /docs`, `GET /redoc`, `GET /openapi.json` | Swagger UI, ReDoc and the OpenAPI schema, public by default |

`/search`, `/fetch`, `/sources` and `/mcp` share [`server.user_password` in YAML](souwen.example.yaml). The process environment variable `SOUWEN_USER_PASSWORD` overrides YAML.

| Password setting | `user_auth` | Access |
|---|---|---|
| Unset or YAML `~` | `unset (access denied)` | Requests return 401 |
| Nonempty password | `set` | Send `Authorization: Bearer <password>` or `X-SouWen-Token: <password>`. The latter takes precedence if both are present |
| Explicit empty string `""` | `open` | Requests without credentials are allowed. Invalid credentials still return 401 |

`/`, `/healthz` and the documentation routes do not check this password. To disable all three documentation routes, set `server.expose_docs` to `false` in YAML or set `SOUWEN_EXPOSE_DOCS=false` and restart. The root then returns service information as JSON.

In a second terminal with the same nonempty password, check liveness and list the configured sources.

```bash
curl -fsS http://127.0.0.1:8000/healthz
printf 'Authorization: Bearer %s\n' "${SOUWEN_USER_PASSWORD:?Set the server password first}" |
  curl -fsS -H @- http://127.0.0.1:8000/sources
```

To search arXiv by title, try this JSON body with `POST /search` in Swagger UI.

```json
{"query":"ti:\"Attention Is All You Need\"","domain":"paper","providers":["arxiv"]}
```

For per-source diagnostics, add `"diagnostics": true` to `POST /search`. Each entry in
`provider_outcomes` gives the number of items returned by that source before merging,
or an error code such as `rate_limited`. The field is omitted by default.

In a build from source, set `"detailed": true` on `POST /search` or `POST /fetch` to get the same JSON fields as the Python SDK and CLI detailed mode. Choose either `detailed` or `diagnostics` for search. Call `GET /sources?detailed=true` to discover each source's supported statistics and filters.

For `POST /fetch`, use an arXiv `/abs/` or `/html/` URL. Full-text extraction requires an HTML version of the paper. The built-in fetcher does not parse PDFs.

Set `max_chars` to return up to 200,000 characters per request. Pass `next_start` as `start`
until it is `null`. `total_chars` counts retrieved text, up to 1,000,000 characters.
The optional `"truncated": true` flag indicates that part of the original was unavailable.
A `wayback` entry in `sources` identifies an archived snapshot.

## Python

Install the current source tree with `python -m pip install .` for the typed async client. Reuse one instance within an event loop. The client also provides `fetch()`, `sources()` and `stats()`.

```python
import asyncio

from souwen import SouWen


async def main():
    async with SouWen() as client:
        result = await client.search("optics", providers=["crossref", "openalex"], limit=2)
        print(result.stats, result.messages)
        for hit in result.items:
            print(hit.title, hit.sources, hit.metadata.journal)


asyncio.run(main())
```

The following async functions return formatted text and also work with the [v3.4.0 Python package](#install--deploy).

```python
import asyncio

from souwen import search, fetch


async def main():
    results = await search("attention is all you need", domain="paper", limit=8)
    print(results)
    page = await fetch("https://arxiv.org/abs/1706.03762", max_chars=20000)
    print(page)


if __name__ == "__main__":
    asyncio.run(main())
```

## Node.js and TypeScript

The [Node.js SDK](typescript/README.md) runs inside a Node.js 22+ server process and searches Crossref, OpenAlex, IETF and GitHub. It needs no Python runtime or separate service. Install the `.tgz` from the [v3.4.0 release](https://github.com/BlueSkyXN/SouWen/releases/tag/v3.4.0) with npm, or build it locally for development. Page reading is off by default. Applications can opt into proxies, native HTTP clients and article extractors through `souwen/optional`. See the [capability comparison](typescript/compatibility.md).

## Install & deploy

In a Python 3.10+ virtual environment, set `wheel_url` and choose one install command for your use case. Add the last command if you need browser rendering. Find packages and checksums on [GitHub Releases](https://github.com/BlueSkyXN/SouWen/releases/tag/v3.4.0). To install the base package from source, run `python -m pip install .` at the repository root.

```bash
wheel_url="https://github.com/BlueSkyXN/SouWen/releases/download/v3.4.0/souwen-3.4.0-py3-none-any.whl"
python -m pip install "souwen[tls] @ ${wheel_url}"              # CLI with TLS support
python -m pip install "souwen[tls,web] @ ${wheel_url}"          # Python library
python -m pip install "souwen[mcp,tls,web] @ ${wheel_url}"      # stdio MCP
python -m pip install "souwen[server,tls,web,robots,scraper] @ ${wheel_url}"  # HTTP service with /mcp
python -m pip install "souwen[browser] @ ${wheel_url}" && playwright install chromium  # optional browser egress
```

The Docker image includes WARP components and Chromium. Build it at the repository root and export a nonempty password in the current shell before running it. This example publishes port `49265` on the local machine only.

```bash
docker build -t souwen .
: "${SOUWEN_USER_PASSWORD:?Export a nonempty server password first}" &&
  docker run --rm -p 127.0.0.1:49265:49265 -e SOUWEN_USER_PASSWORD souwen
```

[Docker Compose](docker-compose.yml) passes values from `.env` into the container environment, overriding YAML in the container. If you used an earlier template, check for `SOUWEN_USER_PASSWORD=`. An empty value allows anonymous access. Set a nonempty password or remove the variable to use the password from YAML. For Hugging Face Spaces, see the [deployment guide](cloud/hfs/README.md) in Chinese.

## Configuration

The CLI and Python can use sources that require no key without configuration. See the [YAML example](souwen.example.yaml) and [environment example](.env.example) for source order, proxies and credentials. The `[web]` extra adds article extraction. The `[server]` extra provides the HTTP service.

Omit `search_defaults` to follow future defaults. When the entire YAML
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

To investigate a source, [compare multiple runs locally](docs/architecture.md#按需对比来源) and review changes in success rates and consecutive failures separately for each WARP setting.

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
