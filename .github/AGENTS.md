# .github navigation card

Type: Domain card. Read when changing workflows.

- `ci.yml` checks PRs and pushes to `main` and `agent-first` with Ruff, pytest (3.10/3.11/3.13), Node 22/24/26 and the root image. Linux compares archive contents and tests default and optional installs separately. Public SDK probes require manual dispatch with `sdk_live`. Branch pushes also build `hfs-image` from the public SHA (see `cloud/AGENTS.md`).
- `census.yml` runs on those pushes and weekly. It checks sources, domains, fetch, MCP and live diagnostics on both WARP settings. Both exits must pass for pushes, schedules and releases. Only manual diagnostics may waive availability thresholds. Verification errors always fail. Trends are diagnostic. Never count fallback as WARP.
- `release.yml` — push `v<version>` on the reviewed commit, matching `pyproject.toml`.
  It runs CI and the dual-egress census, checks the base CLI, Skill and optional MCP in the built wheel, then builds and tests five standalone CLIs from that wheel.
  The release includes the wheel, sdist, standalone executables, the tested Node 22 `.tgz` from the same run and `SHA256SUMS`. The annotated tag supplies the release notes. The npm registry stays untouched.
  PRs that change the release flow run the build checks. Alpha, beta and release
  candidate tags publish as prereleases.
- `image.yml` deploys `souwen_ref` to a live Space by manual dispatch. Get explicit deployment authorization. Missing `HFS_TOKEN` or `HFS_SPACE` may leave a green run with no sync. Confirm the Space push in the log, running revision and endpoint checks.

`hfs-image` does not replace `census.yml`: census measures source success rates
against the root image, `hfs-image` proves the Space image builds, boots and answers
on HTTP, MCP (loopback and reverse-proxy Host), auth, browser and WARP. It never
pushes, deploys or restarts anything.
