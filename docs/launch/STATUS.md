# Launch status

Four workstreams, one pull request each, all against `main`. Nothing has been
merged, published, deployed or posted. Every PR ran the full test suite
(`python -m pytest`), which passed. No detection code changed in any PR, so
`python -m hider eval` was not re-run and the README figures stand as committed.

| # | Workstream | Branch | PR |
|---|---|---|---|
| 1 | Packaging: `pip install hider-gateway`, gateway Dockerfile, tag-only release workflow | `launch-packaging` | https://github.com/NeverTheSame/Hider/pull/2 |
| 2 | Deploy: Fly.io public demo gateway, offline tiers, no key | `launch-deploy` | https://github.com/NeverTheSame/Hider/pull/3 |
| 3 | Docs: quickstart, landing page, README top section | `launch-docs` | https://github.com/NeverTheSame/Hider/pull/4 |
| 4 | Launch drafts (this directory) and this status page | `launch-marketing` | https://github.com/NeverTheSame/Hider/pull/5 |

## What the owner does next, in order

1. **Review and merge #2 (packaging) first.** The other three do not depend on
   it, but the quickstart and landing page mention `pip install hider-gateway`
   as coming once a release is published.
2. **PyPI, one-time setup.** On pypi.org, add a pending trusted publisher:
   - project `hider-gateway`;
   - repository `NeverTheSame/Hider`;
   - workflow `release.yml`;
   - environment `pypi`.

   Then create a `pypi` environment in the GitHub repository settings.
3. **Release (one command):** `git tag v0.2.0 && git push origin v0.2.0`. The
   workflow tests, builds, checks the tag against `hider.__version__`,
   publishes to PyPI and pushes `ghcr.io/neverthesame/hider-gateway`.
4. **Demo (one command after #3 merges):** `fly auth login && fly apps create hider-demo && fly deploy`.
   Details are in `deploy/fly/README.md`.
5. **Landing page:** after #3 merges, turn on GitHub Pages: Settings → Pages,
   source `main`, folder `/docs`. The page is `docs/index.html`.
6. **Posting:** the drafts in this directory are ready to edit and post by
   hand, in the order in `where-to-submit.md`. Re-read `positioning.md`
   ("claims we must not make") first.

## Open questions for the owner

- **Package name.** `hider` on PyPI belongs to an unrelated 2021 steganography
  project, so the distribution is `hider-gateway` (`hider-redact` and
  `hider-logs` are also free). The command and import stay `hider`.
  Everything that names the package needs a one-word change if you pick
  another: `pyproject.toml`, the workflow, the quickstart and this page.
- **Dependency floors.** An audit of the manifests suggests raising
  `scikit-learn>=1.5` (CVE-2024-5206, medium, fixed in 1.5.0) and
  `pytest>=9.0.3` (CVE-2025-71176). No critical or high findings. Not
  applied in any PR: it is a dependency decision.
- **Demo exposure.** The public demo accepts text from anyone and keeps
  nothing, but a visitor cannot verify that. The demo README says so; decide
  whether the landing page should link to it at all.
- **Fly region and cold start.** Region is `fra`, and the demo stops when
  idle, so the first request after idle waits about 10 to 20 seconds. Set
  `min_machines_running = 1` for instant answers, at always-on cost.
- **Live Elasticsearch bridge from a wheel.** `es-login` / `es-research`
  start subprocesses with the package's parent directory as `cwd`. That
  works from a wheel because both run `python -m hider`, but no live Kibana
  session has been run from an installed wheel.
- **Image size.** The gateway image is 973 MB, mostly presidio and
  scikit-learn. Fine for a demo; trimming it is a later change.
- **The spaCy figure.** The README marks its spaCy number (86.82%) as stale.
  No draft quotes it; keep it that way until it is re-measured.
