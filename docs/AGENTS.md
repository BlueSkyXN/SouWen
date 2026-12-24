# docs navigation card

Type: Domain card.
This directory contains user docs, contributor docs, architecture notes, ADRs, API docs and generated source catalog docs.
Read the relevant topic docs, generator and behavior tests before editing generated or behavior-linked docs.
Read this card for docs changes, generated docs, API docs or behavior changes that require docs updates.

## Local invariants

- Commands, config names, API fields and paths must match repository files.
- `docs/data-sources.md` is generated from the ProviderManifest catalog by `tools/gen_docs.py`.
- ADR/internal docs record decisions; tests still verify behavior.
- API docs should stay aligned with `src/souwen/server/schemas/` and route tests.

## Do not

- Do not invent APIs, commands, config fields or deployment features.
- Do not manually edit generated Provider tables to hide manifest catalog drift.
- Do not document secrets, real tokens, cookies or private service URLs.

## Validation

- `python tools/gen_docs.py --check`
- Generated-doc tests: `pytest tests/test_gen_docs.py -v --tb=short`
- Source snapshot: `pytest tests/test_gen_sources_doc.py -q`. Use one verified run for both exits and record its SHA.
- API docs impact: `pytest tests/test_agent_api_v2.py tests/test_server -q`
