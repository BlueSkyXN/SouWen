# tools navigation card

Type: Domain card.
This directory contains source catalog and documentation generators.
Before changing generators, read their tests, input contracts and managed output regions.

## Local invariants

- `gen_docs.py` derives Provider docs from the manifest catalog.
- `gen_sources_doc.py` derives point-in-time source results from census data. Preserve the run ID, SHA and exit labels. Keep skipped sources separate from failed probes.
- `source_history.py` imports counts only on explicit request via gh. Keep replay offline. If the probe log format changes, check the importer against `scripts/census.py` and `scripts/ci/census_summary.py`.
- `--check` modes must not write files.
- Output should be UTF-8 and reproducible across local environments.

## Do not

- Do not encode hand-written Provider facts in generators instead of manifests.
- Do not hide generated-doc drift by weakening checks.
- Do not make validators depend on network access.

## Validation

- `python tools/gen_docs.py --check`
- `pytest tests/test_gen_docs.py tests/test_gen_sources_doc.py tests/test_source_history.py -q`
