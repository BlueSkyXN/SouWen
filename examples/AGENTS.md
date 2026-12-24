# examples navigation card

Type: Domain card.
The [Python example](../README.md#python) and [CLI guide](../docs/cli.md) show the supported entry points. Check the target example and [public import tests](../tests/test_import_surface.py) before editing.
Read this card when changing examples or public API usage samples.

## Local invariants

- Examples should use public APIs and clearly state any needed API key or env var.
- Keep examples small and directly runnable from the repository root when possible.
- Live-network examples must not become required offline tests.

## Do not

- Do not commit real tokens, cookies, accounts or private service URLs.
- Do not use private/internal APIs unless the example is explicitly about internals.
- Do not make examples a required deterministic test path if they need live network.

## Validation

- Use root validation commands for ordinary examples.
