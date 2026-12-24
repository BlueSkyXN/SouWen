# Node.js SDK

Read this card, `README.md`, `compatibility.md` and `package.json` before editing the SDK, its tests or packaging. The package runs inside the host process on Node.js 22+.

- `src/providers/index.ts` defines source coverage. Keep it aligned with capabilities, the compatibility table and both parity suites. For shared behavior, test CJS and ESM consumers of the installed archive.
- Keep fixed search endpoints separate from arbitrary public page reads. Fetch requires explicit opt-in. Validate all DNS answers on every hop, pin sockets to a validated address and retain TLS host checks. Honor cancellation and one deadline across redirects, reads and extraction.
- Keep optional peers behind `souwen/optional`. Check any new runtime dependency against the default consumer in `../.github/workflows/ci.yml`.
- Use the root Node validation commands. `npm test` rebuilds generated output. `npm run test:pack` installs the local archive into a disposable consumer. Set `SOUWEN_PACK_OUTPUT` to a fresh directory if the archive needs to be retained.
- Public probes in `scripts/check-live.mjs` use fixed samples and require explicit network access. Record the test environment and per-source failures separately from offline results. Keep the package private on npm.
