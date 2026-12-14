# Reviewed releases

After upload, PyPI readback retries an absent version or incomplete file list up
to 12 times, with 10 seconds between reads and a 30-second request timeout.
Version, filename and SHA256 conflicts fail immediately. Exhausting the bound
still fails publication verification; it never rebuilds, retags or overwrites a
distribution. Use the existing GitHub-only repair procedure after confirming the
original tested artifacts and registry bytes when registry visibility is delayed
beyond this bound.

Python and Rust follow VerdiClip's release-please pattern: conventional commits
update a release pull request, people review the proposed version and changelog,
and merging that PR creates an immutable version tag and draft GitHub release.
The workflow validates the exact merge, builds once, attests and publishes those
artifacts. Only then does it verify assets and make the release public.
Python keeps its universal wheel/sdist and PyPI trusted publishing; Rust keeps its
language-specific packages. GitHub notes and assets are required parts of a release.

## Version and changelog review

`release-please-config.json` pins the Python strategy and
`.release-please-manifest.json` records the reviewed package version. Bootstrap
starts at the published 0.4.1 source, `c76182b`, so installing this process does
not create another version. CI, test, build and documentation changes are hidden
from release notes and do not independently request a release. The changelog
separates shipped 0.4.1 performance and 0.4.0 menu changes from Unreleased.

Dynamic hatch-vcs versioning remains unchanged. Release-please's Python updater
leaves `dynamic = ["version"]` alone; the manifest is the reviewed version record
and immutable tags determine distribution versions. The build sets that version.
`scripts/release_artifacts.py` rejects manifest, changelog, wheel and sdist version
mismatches, then emits the source SHA and package hashes.

Owner pushes to main and a manual `Release` workflow refresh use the same pinned
release-please action as VerdiClip. There is no force-patch publication switch.
Release PRs use `chore: release X.Y.Z` titles and need normal review and CI.
No workflow approves them.

By default the owner merges release PRs by hand. Auto-merge is opt-in. It needs
the repository's auto-merge setting on and repository variable
`RELEASE_AUTO_MERGE` set to `true`. The separate `Release auto-merge` workflow
then runs after each successful Python or Rust release run for a push to main.
It works from the current `main` commit, not the event that started it, so a
queued run that replaced another still decides correctly. It arms squash
auto-merge on one open, App-authored release PR (branch
`release-please--branches--main--components--launchline` or `--rust`, looked
up by exact head, labelled `autorelease: pending` and not a draft), but only when all of
these hold:

- Both release runs for current `main` have succeeded, including their planner
  jobs.
- No release PR is armed already.
- `main` has not moved by the time it arms.

It arms one component at a time. The other is armed after the push that the
first merge creates, so two release merges never race a planner.
`--match-head-commit` checks the head when it arms. A later release-please push
keeps the request, and that newer head merges once it passes the required
`CI passed` check. Arming runs outside the release workflows, so an arming
failure never changes a release run's result.

Known limit: the gates apply when a PR is armed, not when GitHub merges it. If
another push lands on `main` after arming and its planner is still running at
the moment the release PR merges, that planner can tag the release at the wrong
commit. The exact-source check then refuses to publish it. A manual merge during
a planner run has the same race. If it happens, publish the release by hand from
its tag.

To return to manual merges, set `RELEASE_AUTO_MERGE` to anything but `true` (or
turn the repository setting off). Then cancel requests already stored on open
release PRs with `gh pr merge <number> --disable-auto`: changing the variable
alone does not cancel an armed PR.

## CI for bot-created PRs

The release job acts as the owner's release GitHub App, from repository variable
`RELEASE_APP_CLIENT_ID` and secret `RELEASE_APP_PRIVATE_KEY` (in the `main`
environment, limited to the `main` branch). The App is required (workflow env
`RELEASE_IDENTITY: app`), and the release job stops before release-please runs
without it: the App token step fails when the App credentials are missing or
invalid, and the identity gate fails with `release App not configured` if no
token was minted. There is no `GITHUB_TOKEN` or CI-dispatch fallback.
App-opened release PRs start ordinary `pull_request` CI; verify that run on the
release PR's head.

Default token permissions stay read-only; only release-please receives scoped
contents, PR, and issues permissions. No PAT is needed. The App does not
authorize automation to approve reviews or bypass rules.

## Build and publish boundaries

The original actor must be `mikejhill` (actor ID 3606315) or the release App bot
(actor ID 365712306, so its auto-merges still publish). The rerun initiator must be
one of those two. Publication runs only from main. The repair workflow stays
owner-only. The created tag must resolve to that exact merge. Read-only
matrix/build jobs check out its SHA with credential persistence disabled.
Publisher jobs consume the same immutable artifact ID, and never check out or
execute repository code. Third-party actions remain pinned to full SHAs.

The build retains wheel, sdist, reviewed notes, `release-manifest.json` and
`SHA256SUMS`. The manifest records the source SHA, version and package hashes.
Provenance covers distributions, manifest and checksums. The GitHub release keeps
release-please's changelog notes and receives the tested distributions, manifest
and checksums. PyPI consumes only `dist/` after build/provenance verification, using
the existing `pypi` reviewer gate and OIDC trusted publisher (workflow
`python-release.yml`). Python release tags stay `vX.Y.Z`. Environment, branch
and immutable-tag protections remain in place.

The shared Python/Rust contract stages a draft during the build and registry
publication. Asset byte readback and a final tag check precede making it public.
A failed/pending publish run leaves the draft incomplete. Require the complete
successful workflow and matching registry bytes as the completion signal.

## Failure and retry

Rerun **failed jobs of the original release run**. Completed version/build outputs
preserve its version, SHA and immutable artifact ID. Do not rerun all jobs as a
recovery shortcut: release-please can correctly report no new release after
creating the tag. Investigate failed version/tag jobs before retrying. Never
manufacture a patch bump, move a tag or rebuild different source under that
version to repair publication.

A source or build-tooling defect requires a reviewed fix and a new version.
Preserve the failed immutable tag/draft rather than publishing changed source
under it. This differs from a transport retry of the original tested bytes.

GitHub publication accepts a tag only at the expected commit. It checks all
existing asset hashes before uploading missing files, downloads legacy assets
whose API digest is absent, and rejects different bytes. It never uses
`--clobber`. PyPI preflight accepts a missing version or matching existing hashes,
rejects unknown/different distributions, and fails closed on network/server
errors. Trusted publishing may then skip identical files. Concurrent creation
fails rather than overwriting another upload.

For a package already published to PyPI, run **Repair GitHub release assets** with
its version and original release run ID. `verify-only` defaults to true. The
read-only job downloads `trusted-release` from that run and requires its full
matrix/build/attestation success, matching source tag and main ancestry, package
metadata, PyPI hashes and original signed provenance. It emits a verified repair
artifact. With verification-only disabled, a separate GitHub-only publisher
reuses those bytes, compares existing assets, and completes the draft. It has no
package publishing identity, builds nothing, and never creates or moves tags.
Missing/expired original artifacts or unverifiable provenance are blockers;
do not substitute rebuilt packages. Existing notes are preserved.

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
  **Python release** run to rerun. Rerun that run; it resumes the draft, takes the notes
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
the tag points at the release merge, and the version is absent from PyPI (if any file of
the version is present, stop: rerun the original run's failed publish job for a
partial upload, and use the repair workflow only for a verified complete upload;
if the lookup fails, stop). Then delete only
the draft (keep the tag),
relabel the release PR from `autorelease: tagged` to `autorelease: pending`,
then rerun the release merge's push run.

## Validation and existing releases

Run `uv run poe check-fast`, then `uv run poe check` and the existing release gate.
CI also runs `scripts/release_artifacts.py --check-build` on the real uv output.
Only the wheel, sdist and uv's known `*`-only `.gitignore` sidecar are accepted;
the sidecar is excluded from release hashes. Unknown files, malformed markers,
directories, symlinks and mismatched package metadata still fail closed.
Offline tests execute the actual publisher shell with intercepted GitHub calls
and real jq queries: ancestry/tag conflicts, complete/partial retry, asset hash
conflicts and legacy download failures. Other tests cover reviewed versions,
changelog sections, archive metadata, source SHA, checksums and PyPI HTTP errors.

The October 25 audit found GitHub distributions for every Python release v0.1.0
through v0.4.1. No backfill, retagging or republication is needed. v0.4.1 matches
PyPI bytes and `c76182b`, has verified attestations, and passed 17 installed-wheel
terminal workflows. Older releases are preserved, including v0.1.0's extra asset.

Old go-semantic-release fixture scripts remain historical tools; production no
longer calls them.

References: [token event behavior](https://github.com/googleapis/release-please-action#other-actions-on-release-please-prs),
[manifest bootstrap](https://github.com/googleapis/release-please/blob/main/docs/manifest-releaser.md#bootstrapping),
[dynamic Python updater](https://github.com/googleapis/release-please/blob/main/src/updaters/python/pyproject-toml.ts).

## Independent mutation campaigns

Mutation execution is asynchronous and is not a PR/release dependency.
All other source, package, provenance and registry checks remain intact.
See [mutation policy and durable alerts](mutation-testing.md).
