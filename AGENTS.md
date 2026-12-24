# SouWen agent instructions

## Purpose

SouWen gives AI agents two actions, `search` and `fetch`. The Python 3.10+ implementation powers the local CLI, Skill, MCP and HTTP. The native Node.js 22+ SDK implements a documented subset in-process. The Python census measures public sources weekly. Maintainers review failures before changing the catalog.

## Agent startup behavior

- Codex normally starts at the repository root. Launching in a subdirectory also loads cards along that path. Claude Code sessions with direct AGENTS.md support can read the same cards. Use the directory map for any cards missing from context.
- This root `AGENTS.md` is the startup router and must stay small enough to load
  automatically.
- Subdirectory `AGENTS.md` files are navigation cards. They are not assumed to be
  in context during root-launched sessions.
- Before editing any path that has a local `AGENTS.md`, read that card first.
- If multiple nested cards exist on the path to a target file, read them from
  shallow to deep before editing.
- If a future `AGENTS.override.md` appears, stop and ask how to handle it before
  changing the ordinary `AGENTS.md` in the same directory.
- The five planning documents in `local/20261111-项目瘦身/` (gitignored) govern the 3.x redefinition and supersede older plans. When available, use `local/STATUS.md` to locate newer decisions, unresolved work and verification records. Check current source, runs and release metadata before reporting status.

## Directory map

| Path | Responsibility | Local AGENTS.md | Read when |
|---|---|---:|---|
| `src/souwen/` | Python package, shared entry points and layer boundaries | yes | Before editing Python runtime files |
| `src/souwen/agent.py` | Facade: `search` / `fetch` / `sources` shared by every entry | no | Changing the agent-facing result shapes |
| `src/souwen/runtime.py` | Shared provider and service wiring | no | Changing runtime composition |
| `src/souwen/cli*.py` | Parser, local commands, JSON and optional services | no | Changing CLI behavior |
| `src/souwen/stats.py` | Source counts, freshness and cache | no | Changing count semantics |
| `src/souwen/skill.py`, `src/souwen/skills/souwen/` | Bundled Skill and opt-in installer | no | Changing Agent guidance or installation |
| `src/souwen/modules/` | Search orchestration/fallback/projection; fetch reader chain | no | Changing search or fetch orchestration |
| `src/souwen/common_runtime/` | Transport, egress ladder, pinning proxy, SSRF, rate limiting | no | Changing transport/security/resilience infrastructure |
| `src/souwen/config/` | `SouWenConfig`, template, loading, validators | yes | Changing config fields or auth config |
| `src/souwen/providers/` | One package per source: a single `source.py` (declaration + client + provider + registration) + shared runtime helpers | no | Adding/removing sources or changing adapters |
| `src/souwen/platform/` | Provider SPI, spec, manifest registry, manager | no | Changing provider lifecycle or catalog semantics |
| `src/souwen/server/` | FastAPI app, auth, limiter, MCP server, doctor, compatibility imports | yes | Changing API surface, auth, or runtime wiring |
| `src/souwen/server/schemas/` | Endpoint schemas | yes | Changing HTTP request or response fields |
| `typescript/` | Native Node SDK, public API, consumers, optional adapters | yes | Changing Node behavior, source coverage or packaging |
| `tests/` | Deterministic pytest suite | yes | Adding/changing tests |
| `scripts/` | Functional probes, census client and frozen queries | yes | Changing probes, inputs or report semantics |
| `scripts/ci/` | CI gates, profiles, release and census verification | yes | Changing checks, publication or reporting |
| `tools/` | Documentation generators and on-demand source history | yes | Changing generated docs or comparing census runs |
| `docs/` | `architecture.md`, `data-sources.md`, generated `sources.md` | yes | Changing docs |
| `.github/` | `ci.yml`, `census.yml`, `release.yml`, `image.yml` | yes | Changing CI, census, release or deployment |
| `cloud/` | Space image and startup | yes | Changing HF deployment or image verification |
| `examples/` | Sample clients | yes | Changing examples |
| `Dockerfile`, `entrypoint.sh` | Runtime image with WARP + Chromium | no | Changing image/runtime |
| `pyproject.toml` | Metadata, extras (`server`, `mcp`, `browser`, ...), console script | no | Changing packaging or dependencies |
| `local/` | Gitignored planning/review notes (P0–P4 documents live here) | no | Never commit; read for context |
| `dist/`, `__pycache__/`, caches | Generated output | no | Do not edit |

## On-demand cat protocol

Before editing files under a directory that has a local `AGENTS.md`, read that
file first (shallow to deep for nested paths). Do not assume a card has been
read because it exists in the repository.

## Confirmed commands

| Command | Purpose | Sandbox notes |
|---|---|---|
| `ruff check src tests scripts tools` | Python lint | Deterministic |
| `ruff format --check src tests scripts tools` | Format check | Deterministic |
| `python3 -m pytest tests/ -q` | Full deterministic suite | No real internet, secrets, or HOME config |
| `python3 tools/gen_docs.py --check` / `--write` | Managed docs regions | Writes on `--write` |
| `python3 tools/gen_sources_doc.py --census <on.json> --census <off.json> --run-id <id> --source-sha <sha> --write docs/sources.md` | Regenerate the source snapshot | Use both verified exits from the same run |
| `python3 tools/source_history.py --latest` or `--run-id <id>` | Import census counts into `local/source-history/` | Network and authenticated gh. Omit both flags to replay offline |
| `python3 tools/gen_sources_doc.py --snapshot <run.json> --write docs/sources.md` | Publish both exit counts in the local source table | Offline, use the exact release snapshot |
| `python3 scripts/ci/check_typescript.py` | Check version and SDK package metadata | Python 3.11+ or tomli |
| `cd typescript && npm ci --ignore-scripts` | Install locked SDK dependencies | Registry or npm cache |
| `cd typescript && npm run typecheck && npm test && npm run test:pack` | Types, offline behavior, installed archive | Node 22+, installed dependencies and npm cache or registry |
| `python3 scripts/ci/run_profile.py --list-profiles` | List CI smoke profiles | Deterministic |
| `pip install -e ".[dev,server,tls,web,robots,scraper]"` | Profile runtime dev install | Before `--profile server-contract` |
| `python3 scripts/ci/run_profile.py --profile server-contract` | Server target-contract smoke | Needs the install above |
| `python3 scripts/ci/check_no_legacy_terms.py` | Legacy-term gate | Deterministic |
| `python3 scripts/ci/check_architecture_dependencies.py` | Layering gate | Deterministic |
| `python3 -m souwen.cli doctor --live --level all` | In-process per-egress census | Network |
| Push to `main` or `agent-first`, weekly schedule | Triggers `census.yml` | GitHub Actions, Docker and network. Do not push just to test |

## Global rules

- Default communication with the user is Chinese; keep code, paths, commands and
  API names in English.
- Check `git status --short` before edits. Preserve unrelated user changes.
- Each source package owns exactly one `source.py` holding MANIFEST, SPEC,
  PROVIDER_TYPE and `build_provider`, plus optional hooks (`resolve_configuration`,
  `site_handler_matches`, `FALLBACK_ORDER`, `FALLBACK_REQUIRES_OPT_IN`,
  `READINESS_REQUIRED`, `SELF_HOSTED_CONFIG_FIELD`, `SOURCE_METRICS`, `enabled_by_default`).
  `runtime.py` registers everything discovered by `providers/catalog.py` and holds
  no source-id branches. Keep Python adapter logic inside its package. Update the frozen probe plan, fixtures, docs and SDK coverage classification when the catalog changes.
- For shared behavior, start from the Python contract and check the Node implementation against the same cases in `tests/fixtures/parity/`. Record intentional differences in `typescript/compatibility.md`. Keep Node independent of Python at runtime.
- Use `pyproject.toml` as the version source. Keep package.json and its lockfile in sync. Check the changelog for both implementations, the tag SHA, live census, installation tests and release assets. Track deployment and host acceptance separately.
- When a local status table exists, reconcile it after an issue investigation or release. Record the environment, impact, fix status and evidence. Keep it under ignored `local/`.
- Keep pytest deterministic: no real internet, browser runtime, production
  secrets, or HOME config dependency. Live checks belong to `census.py` /
  `doctor --live` / Actions.
- The SSRF validator (`common_runtime/security/fetch_target.py`) and the
  user-credential auth semantics must never be loosened.
- Browser egress must keep connection-level SSRF pinning
  (`common_runtime/provider_support/browser_pinning_proxy.py`).

## Do not

- Do not reintroduce retired surfaces: `/api/v1/*`, the frozen OpenAPI, generated
  SDKs, the React Panel, Admin/guest roles, LLM Search, `api_password`,
  `visitor_password`.
- Do not print or commit real secrets, tokens, cookies, passwords, or private
  service URLs.
- Do not run destructive git commands or include unrelated worktree changes in
  commits.

## Validation

1. Read every relevant local `AGENTS.md` before editing.
2. Run targeted pytest plus `ruff check` for Python changes.
3. For provider changes: affected provider tests, `python3 tools/gen_docs.py
   --check`, `python3 scripts/ci/check_no_legacy_terms.py`.
4. For server/API changes: affected `tests/test_agent_api_v2.py` and runtime
   tests.
5. For shared or SDK changes, run the Node checks above and `python3 -m pytest tests/test_typescript_parity.py tests/test_typescript_release.py -q`. For census changes, run `python3 -m pytest tests/test_census_summary.py tests/test_source_history.py tests/test_gen_sources_doc.py -q` plus affected tests.
6. If validation cannot run because dependencies, network, Docker, or secrets
   are unavailable, state that clearly in the final response.

## Done means

- Only the requested scope was changed; unrelated worktree files were preserved.
- Generated docs were regenerated only through their source commands.
- Relevant targeted validation was run, or the reason it was not run is stated.
- Final notes include changed files, validation, residual risk, and any commands
  requiring network, Docker, secrets, or manual follow-up.
