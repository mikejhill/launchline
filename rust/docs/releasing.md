# Reviewed releases to crates.io and GitHub

Every released version must have a public GitHub Release with useful notes and
the exact registry distribution, checksums and signed provenance. A registry
upload or source tag alone is not a complete release. Rust packages publish only
to crates.io; the separate Python implementation uses PyPI. GitHub assets here
are Cargo source distributions, not standalone native binaries.

## Normal process

1. Conventional commits update a release-please PR containing the proposed Cargo
   version, lockfile, changelog and release manifest. The bootstrap is the already
   published 0.2.0. Feature/fix merges propose release PRs; they do not immediately
   publish packages.
2. Review and merge that PR through normal CI and review rules. The pinned action
   creates its immutable tag and a draft GitHub Release. The workflow never
   approves PR reviews. By default the owner merges release PRs. Opt-in
   auto-merge (repository auto-merge on and `RELEASE_AUTO_MERGE=true`) runs in
   the separate `Release auto-merge` workflow. It arms one App-authored release
   PR at a time, and only after both release runs for current `main` succeed. The
   required `CI passed` check gates each merge. See `python/docs/releasing.md`
   for the full rules and the `--disable-auto` opt-out. Release jobs accept
   `mikejhill` (actor ID 3606315) or the release App bot (actor ID 365712306),
   so App merges still publish. The repair workflow stays owner-only.
   Release-please acts as the owner's release
   GitHub App (repository variable `RELEASE_APP_CLIENT_ID`, secret
   `RELEASE_APP_PRIVATE_KEY` in the `main` environment), so App-opened release
   PRs start ordinary PR-context CI. The App is required (workflow env
   `RELEASE_IDENTITY: app`), and the planner stops before release-please runs
   without it: the App token step fails when the App credentials are missing or
   invalid, and the identity gate fails with `release App not configured` if no
   token was minted. There is no `GITHUB_TOKEN`, CI-approval, or CI-dispatch
   fallback.
   All required checks and normal merge rules still apply.
3. Read-only jobs validate the exact source on Windows x64, Linux x64 and macOS
   ARM64. Build the versioned archive once, clean-install its extracted source and
   test real installed CLI/terminal behavior. Retain reviewed release notes inside
   the archive as release-changelog.md.
4. Attest the same-run .crate and publish.json. The isolated registry publisher
   checks source ancestry, tag identity, metadata and checksums before requesting
   an ephemeral crates.io OIDC token. It neither checks out nor executes package
   source. Exact-checksum registry retries succeed; different bytes fail.
5. After verified registry publication and tagging, a separate GitHub writer
   consumes that exact artifact. It checks the original run, embedded source and
   signed provenance, then attaches the .crate, publish.json, SHA256SUMS and
   .crate.intoto.jsonl bundle. Existing asset bytes are compared, missing assets
   are uploaded without clobbering, and downloaded again for hash readback before
   publishing a complete draft. Existing public notes and unrelated assets remain.
   Checksum text is generated with LF on every platform. Legacy CRLF manifests are
   accepted only when every checksum/name record is identical, preserving their
   remote bytes; crate, metadata and provenance comparisons remain byte-exact.

The crates.io trusted publisher is mikejhill/launchline, rust-release.yml, environment
crates-io, restricted to main. Rust release tags are `rust-vX.Y.Z`; bare `vX.Y.Z`
tags belong to the Python package. OIDC, attestation, source-tag and GitHub writer
permissions stay isolated. Default Actions token permission remains read-only.
No Rust PyPI credentials, long-lived publishing token or new trust is required.

## Repair and retry

For uncertain registry uploads, inspect the exact version/checksum before retrying
the failed job. Never bump a version merely to repair a page. After successful
registry publication, run Repair GitHub release assets (repair-github-release.yml)
on main with the published version and original successful release.yml run ID.
This route cannot build, publish packages, create or move tags. It requires the
retained trusted-crate artifact and signed provenance, and rejects different
existing bytes rather than replacing them.

| Version | Original run | Immutable source |
| --- | --- | --- |
| 0.1.0 | 40013902606 | d5482ad782114ee7cfaa4b211e01c447a038b24a |
| 0.2.0 | 40216338286 | 75260f00a497a8ae3c79ba3eebd912a997cc0012 |

Run artifacts expire after seven days. After expiry, recover exact public crate
and metadata assets from the GitHub Release and verify provenance before repair;
do not rebuild existing versions. Uncertain writes stop without automatic retries:
inspect the specific draft/release and rerun reconciliation to reuse matching
bytes. A failed package publication leaves the GitHub Release draft.

### Stranded release (concurrent push)

release-please reads `main` at its current head, not at the commit that started
the run, and a newer pending run replaces an older pending one in the release
concurrency group. A push landing seconds after a release PR merge can therefore
make an older run draft the release, or cancel the release merge's own run.

The planner step **Resolve the release for this exact commit**
(`scripts/release_plan.py`) keeps the exact-source rule and handles this:

- A release drafted for a later commit is left to that commit's run (notice).
- A run resumes an unpublished draft whose commit is its own commit: no assets,
  version absent from the registry, tag matching the draft's commit, and that
  commit is the merge of the release App's own release PR for this package, in
  this repository, with the draft's version.
- A run fails while any unpublished draft newer than the package's latest
  published release belongs to an earlier commit, including when a later release
  PR has merged since. The error names the commit whose
  **Rust release** run to rerun. Rerun that run; it resumes the draft, takes the notes
  from that commit's changelog, and builds exactly that commit. Once it succeeds,
  rerun the run that failed, so its own release and release auto-merge proceed.

Drafts with assets or versions already on the registry are never resumed; use
the failure and retry steps instead.
A full rerun of a run whose earlier attempt already built the release is refused:
rerun only its failed jobs so publication reuses the attested artifact.
A partial registry upload counts as already on the registry: rerun the original
run's failed publish job rather than the repair workflow.

A draft whose source cannot build blocks later releases until it is marked.
Keep its tag and draft, and rename the draft to include "superseded" (for
example `0.5.3 (unpublished; superseded by 0.5.4)`); the planner then ignores
it, and the reviewed fix ships under the new version.

Only a push run builds a release: a manual dispatch at the release commit
leaves the draft, because the GitHub release writer accepts only the original push run.

GitHub reruns use the workflow file from the run's own commit. A release
stranded on a commit that predates this planner reruns the old planner, which
skips the existing draft. Recover those by hand. First find the release merge's
exact push run and confirm it can still be rerun (it exists and is under 30 days
old); if not, do not touch the draft. Then confirm the draft has no assets,
the tag points at the release merge, and the version is absent from crates.io (if any file of
the version is present, stop: rerun the original run's failed publish job for a
partial upload, and use the repair workflow only for a verified complete upload;
if the lookup fails, stop). Then delete only
the draft (keep the tag),
relabel the release PR from `autorelease: tagged` to `autorelease: pending`,
then rerun the release merge's push run.

## Validation

Run the focused offline tests under pypi/tests, Ruff, Rust format/Clippy/tests and
existing Cargo archive/clean-install CI. Fixtures cover first creation, complete
retry, partial drafts, conflicting assets, uncertain writes, registry/tag/source/
run conflicts and failed attestation. Both workflows inline the same tested
standard-library helper without source checkout under release-write credentials.

Independently verify a crate with gh attestation verify, the repository and exact
source digest; compare SHA256SUMS with crates.io. This follows VerdiClip's reviewed
release-PR and distribution pattern, retaining Rust's registry and failure order.

## Independent mutation campaigns

Mutation execution is asynchronous and is not a PR/release dependency.
All other source, package, provenance and registry checks remain intact.
See [mutation policy and durable alerts](mutation-testing.md).
