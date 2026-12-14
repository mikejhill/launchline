"""Release planner: exact-source builds, resumed drafts and stranded releases.

Scenarios follow the 2026-12-14 incident: a Dependabot merge (A) landed two
seconds before the release merge (R), whose pending run was then replaced by the
next push (N). A's run drafted R's release; nothing published. S is a later
release merge.
"""

from __future__ import annotations

import base64
import json
import runpy
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = next(
    p for p in Path(__file__).parents if (p / "scripts/release_plan.py").is_file()
)
PACKAGE = ROOT.name
MODULE = runpy.run_path(str(ROOT / "scripts/release_plan.py"))
plan = MODULE["plan"]
StrandedReleaseError = MODULE["StrandedReleaseError"]
PREFIX = {"python": "v", "rust": "rust-v"}[PACKAGE]
OTHER = {"python": "rust-v", "rust": "v"}[PACKAGE]
BRANCH = "release-please--branches--main--components--" + (
    "launchline" if PACKAGE == "python" else "rust"
)
TAG, LATER = PREFIX + "0.5.1", PREFIX + "0.5.2"
A, R, N, S = "a" * 40, "b" * 40, "c" * 40, "d" * 40
ORDER = [A, R, N, S]
NOTES = "## [0.5.1](https://example.invalid) (2026-12-14)\n\n### Bug Fixes\n\n* fix\n"
CHANGELOG = (
    f"# Changelog\n\n## [0.5.2](x) (2026-12-15)\n\n* later\n\n{NOTES}\n## 0.5.0\n"
)


def release(
    tag: str = TAG,
    target: str = R,
    *,
    draft: bool = True,
    assets: list[Any] | None = None,
) -> dict[str, Any]:
    """A GitHub release entry."""
    return {
        "tag_name": tag,
        "draft": draft,
        "assets": assets or [],
        "target_commitish": target,
        "name": tag,
        "body": "edited after review",
    }


PUBLISHED = release(PREFIX + "0.5.0", A, draft=False, assets=[1])


def api_for(
    *drafts: dict[str, Any],
    tags: dict[str, str] | None = None,
    older: int = 0,
    reviewed: dict[str, str] | None = None,
    merges: tuple[str, ...] = (R, S),
    built_attempts: tuple[int, ...] = (),
) -> tuple[Callable[[str], Any], list[str]]:
    """A fake GitHub API over the linear history A -> R -> N -> S."""
    calls: list[str] = []
    tag_shas = {d["tag_name"]: d["target_commitish"] for d in drafts}
    tag_shas.update(tags or {})
    listing = (
        [release(OTHER + "9.9.9", N)]
        + [release(PREFIX + "0.1.0", A, draft=False, assets=[1])] * older
        + [PUBLISHED, release(PREFIX + "0.4.2", A), *drafts]
    )

    def api(path: str) -> Any:  # noqa: ANN401
        calls.append(path)
        if path.startswith("commits/") and path.endswith("/pulls"):
            sha = path.split("/")[1]
            if sha not in merges:
                return []
            return [
                {
                    "merge_commit_sha": sha,
                    "merged_at": "2026-12-14T03:19:02Z",
                    "base": {"ref": "main"},
                    "head": {"ref": BRANCH, "repo": {"full_name": "owner/launchline"}},
                    "user": {"id": 365712306},
                }
            ]
        if path.startswith("commits/"):
            return {"sha": tag_shas[path.removeprefix("commits/")]}
        if path.startswith("compare/"):
            base, head = path.removeprefix("compare/").split("...")
            if base not in ORDER or head not in ORDER:
                return {"status": "diverged"}
            delta = ORDER.index(head) - ORDER.index(base)
            return {"status": "ahead" if delta > 0 else "behind"}
        if path.startswith(f"contents/{PACKAGE}/.release-please-manifest.json?ref="):
            sha = path.rsplit("=", 1)[1]
            versions = {A: "0.5.0", R: "0.5.1", N: "0.5.1", S: "0.5.2"}
            versions.update(reviewed or {})
            content = json.dumps({PACKAGE: versions[sha]}).encode()
            return {"content": base64.b64encode(content).decode()}
        if path.startswith(f"contents/{PACKAGE}/CHANGELOG.md?ref="):
            return {"content": base64.b64encode(CHANGELOG.encode()).decode()}
        if path.startswith("actions/runs/77/attempts/"):
            attempt = int(path.split("/")[4])
            conclusion = "success" if attempt in built_attempts else "cancelled"
            return {"jobs": [{"name": "Build", "conclusion": conclusion}]}
        if path.startswith("releases?per_page=100&page="):
            page = int(path.rsplit("=", 1)[1])
            return listing[(page - 1) * 100 : page * 100]
        raise AssertionError(path)

    return api, calls


def env(
    head: str, *, created: str | None = None, event: str = "push"
) -> dict[str, str]:
    """Planner environment for a run at ``head``; ``created`` is the new version."""
    sources = {"0.5.1": R, "0.5.2": S}
    return {
        "GITHUB_SHA": head,
        "GITHUB_EVENT_NAME": event,
        "PACKAGE": PACKAGE,
        "TAG_PREFIX": PREFIX,
        "REGISTRY": "pypi" if PACKAGE == "python" else "crates",
        "WORKFLOW": "Release",
        "RELEASE_BRANCH": BRANCH,
        "RELEASE_APP_ID": "365712306",
        "GITHUB_RUN_ID": "77",
        "GITHUB_RUN_ATTEMPT": "1",
        "BUILD_JOB": "Build",
        "GITHUB_REPOSITORY": "owner/launchline",
        "CREATED": "true" if created else "false",
        "VERSION": created or "",
        "SOURCE": sources[created] if created else "",
        "BODY": "release-please notes",
    }


def absent(_registry: str, _version: str) -> bool:
    """Registry without the version."""
    return False


def built(version: str, source: str, body: str) -> dict[str, str]:
    """Expected outputs for a buildable release."""
    return {
        "release_created": "true",
        "version": version,
        "tag_name": PREFIX + version,
        "sha": source,
        "body": body,
    }


def test_created_release_for_this_commit_builds_it() -> None:
    """R's own run builds the release it created."""
    api, _ = api_for(release())
    assert plan(env(R, created="0.5.1"), api, absent) == built(
        "0.5.1", R, "release-please notes"
    )


def test_release_drafted_for_a_later_commit_is_left_to_that_run(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A's run must not fail or build; R's run (or its rerun) publishes."""
    api, _ = api_for(release())
    assert plan(env(A, created="0.5.1"), api, absent) == {"release_created": "false"}
    assert "that commit's run builds and publishes it" in capsys.readouterr().out


def test_release_created_for_an_earlier_commit_names_the_run_to_rerun() -> None:
    """N created R's release after R's run was replaced: rerun R's run."""
    api, _ = api_for(release())
    with pytest.raises(StrandedReleaseError, match=f"Rerun the 'Release' run for {R}"):
        plan(env(N, created="0.5.1"), api, absent)


def test_rerun_resumes_its_draft_with_the_reviewed_changelog() -> None:
    """Rerunning R's run resumes the draft at exact source, notes from R."""
    api, calls = api_for(release())
    assert plan(env(R), api, absent) == built("0.5.1", R, NOTES)
    assert f"contents/{PACKAGE}/CHANGELOG.md?ref={R}" in calls


def test_rerun_after_cancelled_attempt_resumes() -> None:
    """Attempt 1 never built (cancelled while pending): attempt 2 builds."""
    api, _ = api_for(release())
    run_env = env(R)
    run_env["GITHUB_RUN_ATTEMPT"] = "2"
    assert plan(run_env, api, absent)["release_created"] == "true"


def test_full_rerun_after_an_attempt_built_is_refused() -> None:
    """Publication failed before upload: reuse the attested artifact instead."""
    api, _ = api_for(release(), built_attempts=(1,))
    run_env = env(R)
    run_env["GITHUB_RUN_ATTEMPT"] = "2"
    with pytest.raises(StrandedReleaseError, match="Rerun only the failed jobs"):
        plan(run_env, api, absent)


def test_resume_finds_a_draft_beyond_the_first_page() -> None:
    """Both packages share the releases list, so search every page."""
    api, calls = api_for(release(), older=150)
    assert plan(env(R), api, absent)["release_created"] == "true"
    assert "releases?per_page=100&page=2" in calls


@pytest.mark.parametrize("created", [None, "0.5.1"])
def test_manual_dispatch_never_builds(
    created: str | None, capsys: pytest.CaptureFixture[str]
) -> None:
    """Only the push run passes the release writer's provenance check."""
    api, _ = api_for(release())
    run_env = env(R, created=created, event="workflow_dispatch")
    assert plan(run_env, api, absent) == {"release_created": "false"}
    assert "rerun the original push run" in capsys.readouterr().out


def test_rerun_resumes_its_own_draft_after_a_later_release_is_created() -> None:
    """R's rerun creating S's release still resumes R's own draft."""
    api, _ = api_for(release(), release(LATER, S))
    assert plan(env(R, created="0.5.2"), api, absent) == built("0.5.1", R, NOTES)


def test_later_commit_fails_on_an_earlier_unpublished_draft() -> None:
    """N's run after R's pending run was replaced: loud, with the run to rerun."""
    api, _ = api_for(release())
    with pytest.raises(StrandedReleaseError, match=R):
        plan(env(N), api, absent)


def test_new_release_does_not_hide_an_older_stranded_draft() -> None:
    """S's own release must not build while R's 0.5.1 is still stranded."""
    api, _ = api_for(release(), release(LATER, S))
    with pytest.raises(StrandedReleaseError, match=TAG):
        plan(env(S, created="0.5.2"), api, absent)
    with pytest.raises(StrandedReleaseError, match=TAG):
        plan(env(S), api, absent)


@pytest.mark.parametrize(
    ("drafts", "registry_has"),
    [
        ((), False),
        ((release(assets=[{"name": "partial"}]),), False),
        ((release(),), True),
        ((release(target=N),), False),
    ],
    ids=["no-draft", "partial-assets", "already-published", "later-draft"],
)
def test_nothing_to_resume(
    drafts: tuple[dict[str, Any], ...], registry_has: bool
) -> None:
    """Missing, partial, published or later drafts are not resumed."""
    api, _ = api_for(*drafts)
    outputs = plan(env(R), api, lambda *_: registry_has)
    assert outputs == {"release_created": "false"}


def test_a_draft_marked_superseded_does_not_block_the_fix_release() -> None:
    """A source-defect draft, renamed superseded, lets the fix release build."""
    failed = release()
    failed["name"] = f"{TAG} (unpublished; superseded by {LATER})"
    api, _ = api_for(failed, release(LATER, S))
    assert plan(env(S, created="0.5.2"), api, absent) == built(
        "0.5.2", S, "release-please notes"
    )


def test_drafts_older_than_the_latest_publication_are_ignored() -> None:
    """Superseded drafts (0.4.2 here) never block or resume."""
    api, calls = api_for()
    assert plan(env(N), api, absent) == {"release_created": "false"}
    assert not any(call.startswith(("compare/", "commits/")) for call in calls)


@pytest.mark.parametrize(
    ("case", "message"),
    [
        ("tag-moved", "does not match its draft"),
        ("diverged", "diverged"),
        ("short-target", "no exact target"),
        ("bad-version", "Invalid reviewed release version"),
        ("bad-head", "Invalid run commit"),
        ("source-mismatch", "does not match release-please's commit"),
        ("no-changelog", "No reviewed changelog entry"),
        ("unreviewed-version", "was not reviewed as 0.5.1"),
        ("not-release-merge", "is not a"),
        ("fork-release-branch", "is not a"),
        ("human-release-branch", "is not a"),
    ],
)
def test_inconsistent_state_fails_closed(case: str, message: str) -> None:
    """Moved tags, diverged history and malformed values stop the planner."""
    drafts = [release()]
    tags: dict[str, str] = {}
    run_env = env(R)
    if case == "tag-moved":
        tags[TAG] = N
    if case == "diverged":
        drafts = [release(target="e" * 40)]
        run_env = env(N)
    if case == "short-target":
        drafts = [release(target="main")]
    if case == "bad-version":
        tags[PREFIX + "0.5"] = R
        run_env = env(R, created="0.5.1")
        run_env["VERSION"] = "0.5"
    if case == "bad-head":
        run_env["GITHUB_SHA"] = "HEAD"
    if case == "source-mismatch":
        run_env = env(R, created="0.5.1")
        run_env["SOURCE"] = A
    reviewed: dict[str, str] = {}
    if case == "no-changelog":
        drafts = [release(PREFIX + "0.5.3", R)]
        reviewed[R] = "0.5.3"
    if case == "unreviewed-version":
        reviewed[R] = "0.5.2"
    merges = (R, S)
    if case == "not-release-merge":
        # Tag, draft and run agree on N, which inherited R's manifest.
        drafts = [release(target=N)]
        run_env = env(N)
        merges = (R,)
    api, _ = api_for(*drafts, tags=tags, reviewed=reviewed, merges=merges)
    if case in {"fork-release-branch", "human-release-branch"}:
        # Same branch name and commit, but not the release App's own PR.
        inner = api

        def api(path: str, inner: Callable[[str], Any] = inner) -> Any:  # noqa: ANN401
            result = inner(path)
            if path.endswith("/pulls"):
                for pull in result:
                    if case == "fork-release-branch":
                        pull["head"]["repo"] = {"full_name": "fork/launchline"}
                    else:
                        pull["user"] = {"id": 3606315}
            return result

    with pytest.raises(ValueError, match=message):
        plan(run_env, api, absent)


def test_main_writes_multiline_outputs_and_fails_when_stranded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Notes survive a delimiter-like line; a stranded release fails the step."""
    output = tmp_path / "output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    api, _ = api_for(release())
    main = MODULE["main"]
    monkeypatch.setitem(main.__globals__, "github", api)
    monkeypatch.setitem(main.__globals__, "published", absent)
    run_env = env(R, created="0.5.1")
    run_env["BODY"] = "line\nRELEASE_PLAN_EOF\nmore"
    for name, value in run_env.items():
        monkeypatch.setenv(name, value)
    main()
    written = output.read_text()
    assert "release_created=true\n" in written
    opener = next(line for line in written.splitlines() if line.startswith("body<<"))
    delimiter = opener.removeprefix("body<<")
    assert delimiter not in run_env["BODY"]
    assert f"{opener}\n{run_env['BODY']}\n{delimiter}\n" in written
    monkeypatch.setenv("GITHUB_SHA", N)
    monkeypatch.setenv("CREATED", "false")
    with pytest.raises(SystemExit) as stopped:
        main()
    assert stopped.value.code == 1
    assert f"::error::Release {TAG} is unpublished" in capsys.readouterr().out


def test_workflow_planner_inlines_this_script_after_release_please() -> None:
    """The planner job runs exactly this file and exports only its outputs."""
    workflow = yaml.safe_load(
        (ROOT.parent / f".github/workflows/{PACKAGE}-release.yml").read_text(
            encoding="utf-8"
        )
    )
    planner = workflow["jobs"]["release-please"]
    ids = [step.get("id") for step in planner["steps"]]
    assert ids[-2:] == ["release", "plan"]
    step = planner["steps"][-1]
    assert step["run"] == (
        "python3 - <<'PY'\n"
        + (ROOT / "scripts/release_plan.py").read_text(encoding="utf-8")
        + "\nPY\n"
    )
    outputs = f"steps.release.outputs['{PACKAGE}--"
    assert step["env"]["PACKAGE"] == PACKAGE
    assert step["env"]["TAG_PREFIX"] == PREFIX
    assert step["env"]["WORKFLOW"] == workflow["name"]
    assert step["env"]["GH_TOKEN"] == "${{ github.token }}"
    assert step["env"]["CREATED"] == "${{ " + outputs + "release_created'] }}"
    assert step["env"]["SOURCE"] == "${{ " + outputs + "sha'] }}"
    assert step["env"]["RELEASE_BRANCH"] == BRANCH
    assert step["env"]["RELEASE_APP_ID"] == "365712306"
    build = workflow["jobs"]["build"]["name"]
    assert step["env"]["BUILD_JOB"] == build
    assert planner["outputs"]["release_created"] == (
        "${{ steps.plan.outputs.release_created }}"
    )
    assert planner["outputs"]["version"] == "${{ steps.plan.outputs.version }}"
    assert "steps.release.outputs" not in str(planner["outputs"])
