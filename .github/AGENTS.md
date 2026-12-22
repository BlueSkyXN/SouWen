# .github navigation card

Type: Domain card. Read when changing workflows.

- `ci.yml` runs Ruff, pytest (3.10/3.11/3.13), Node 22/24/26 package checks and a root image smoke test on PRs and pushes to `main` and `agent-first`. The Linux consumer compares archive contents and tests default and optional installs separately. Public SDK probes require manual dispatch with `sdk_live`. The `hfs-image` check runs on branch pushes because the Space Dockerfile fetches the source by SHA from the public repo (see `cloud/AGENTS.md`).
- `census.yml` — authoritative census on `main` and `agent-first` pushes and weekly on the default branch (build image, WARP on/off
  legs, sources/domains/fetch + `/mcp` probe + `doctor --live`; report artifacts).
  A push, schedule or release requires both exits to pass. Only manual diagnostic
  runs can opt out of the availability threshold. Verification errors always fail.
- `release.yml` — push `v<version>` on the reviewed commit, matching `pyproject.toml`.
  It runs CI and the dual-egress census, checks the base CLI, Skill and optional MCP in the built wheel, then builds and tests five standalone CLIs from that wheel.
  The release includes the wheel, sdist, standalone executables, the tested Node 22 `.tgz` from the same run and `SHA256SUMS`. The annotated tag supplies the release notes. The npm registry stays untouched.
  PRs that change the release flow run the build checks. Alpha, beta and release
  candidate tags publish as prereleases.
- `image.yml` — manual Space deployment (`workflow_dispatch`; requires the
  `HFS_TOKEN` secret and `HFS_SPACE` variable). First real runs happened 2026-11-17
  (details in the local runbook); every dispatch is a live deployment of the given
  `souwen_ref` — never trigger it casually. Without the secret/variable it silently
  skips the sync step and exits green, so a green run alone is not evidence of
  deployment; check the log for the Space push line.

`hfs-image` does not replace `census.yml`: census measures source success rates
against the root image, `hfs-image` proves the Space image builds, boots and answers
on HTTP, MCP (loopback and reverse-proxy Host), auth, browser and WARP. It never
pushes, deploys or restarts anything.
