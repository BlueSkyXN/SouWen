# src/souwen/config navigation card

Type: Domain card.
This directory owns runtime configuration models, templates, loaders and validators.
Before editing, read `models.py`, `loader.py`, `validators.py`, `template.py`, the [YAML](../../../souwen.example.yaml) and [environment](../../../.env.example) examples, the [configuration guide](../../../docs/cli.md#配置与诊断) and the affected tests.
Read this card for config fields, auth config, environment parsing, YAML/.env merge behavior or source credential changes.

## Local invariants

- CLI options override process environment, then the selected YAML, the current directory's `.env` and defaults. Without an explicit path, load the first available YAML from `./souwen.yaml` or `~/.config/souwen/config.yaml`.
- Provider credentials must line up with the ProviderManifest/spec credential declaration.
- Retired auth fields must continue to fail clearly instead of being accepted silently.
- Loader tests must remain independent of the user's real HOME and local config files.

## Do not

- Do not re-enable `api_password` or `visitor_password`.
- SouWen 3.x removed admin endpoints. Do not restore or expose them through retired configuration switches.
- Do not hard-code private credentials, cookies or service URLs into defaults/templates.

## Validation

- `pytest tests/test_config.py tests/test_config_loader.py -v --tb=short`
- Provider credential impact: run the affected Provider v2 runtime/conformance tests.
