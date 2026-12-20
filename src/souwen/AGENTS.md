# src/souwen navigation card

Type: Domain card. This is the main Python package.
Read this card when changing package-level APIs, imports, shared models or cross-layer behavior.

## Layout (3.x)

- `agent.py` — the facade every entry point shares; `__init__.py` re-exports `search`/`fetch`.
- `modules/search|fetch` — orchestration; `modules/search/data/census_order.py` holds the
  census-derived candidate order.
- `common_runtime/` — transport, egress ladder, SSRF, resilience.
- `providers/` — one package per source; each package's single `source.py` holds the
  manifest declaration, transport client, provider and registration.
- `platform/` — SPI/spec/registry/manager (consumed by `source.py`, not a second
  source declaration).
- `runtime.py` — shared service composition from the catalog in `providers/catalog.py`.
- `cli.py`, `cli_commands.py`, `cli_output.py` — local CLI and optional service commands.
- `stats.py` — corpus and query counts declared by sources with `SOURCE_METRICS`.
- `skill.py` and `skills/souwen/` — installer and bundled Agent Skill.
- `server/` — FastAPI app, MCP server, doctor, compatibility imports.

## Local invariants

- Package imports stay light; optional provider dependencies load lazily.
- `browser_pinning_proxy.py` keeps connection-level SSRF pinning for browser egress.
- `fetch_target.py` SSRF logic must not change; its tests move with it unchanged.

## Do not

- Do not bypass `ProviderManager` or create a second selection registry.
- Do not reintroduce `/api/v1/*`, frozen OpenAPI, generated SDKs, Panel, Admin, or LLM Search.
