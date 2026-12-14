"""Release planner: exact-source builds, resumed drafts and stranded releases.

Scenarios follow the 2026-12-14 incident: a Dependabot merge (A) landed two
seconds before the release merge (R), whose pending run was then replaced by the
next push (N). A's run drafted R's release; nothing published.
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
TAG = PREFIX + "0.5.1"
A, R, N = "a" * 40, "b" * 40, "c" * 40
ORDER = [A, R, N]


def api_for(
    *,
    tag_sha: str | None = R,
    draft: dict[str, Any] | None = None,
    manifest: str = "0.5.1",
    older: int = 1,
) -> tuple[Callable[[str], Any], list[str]]:
    """A fake GitHub API over the linear history A -> R -> N."""
    calls: list[str] = []

    def api(path: str) -> Any:  # noqa: ANN401
        calls.append(path)
        if path == f"commits/{TAG}":
            assert tag_sha is not None
            return {"sha": tag_sha}
        if path.startswith("compare/"):
            base, head = path.removeprefix("compare/").split("...")
            if base not in ORDER or head not in ORDER:
                return {"status": "diverged"}
            delta = ORDER.index(head) - ORDER.index(base)
            return {"status": "ahead" if delta > 0 else "behind"}
        if path.startswith(f"contents/{PACKAGE}/.release-please-manifest.json?ref="):
            content = json.dumps({PACKAGE: manifest}).encode()
            return {"content": base64.b64encode(content).decode()}
        if path.startswith("releases?per_page=100&page="):
            page = int(path.rsplit("=", 1)[1])
            published = {"tag_name": PREFIX + "0.4.0", "draft": False, "assets": [1]}
            listing = [published] * older + ([draft] if draft else [])
            return listing[(page - 1) * 100 : page * 100]
        raise AssertionError(path)

    return api, calls


def env(head: str, *, created: bool) -> dict[str, str]:
    """Planner environment for a run at ``head``."""
    return {
        "GITHUB_SHA": head,
        "PACKAGE": PACKAGE,
        "TAG_PREFIX": PREFIX,
        "REGISTRY": "pypi" if PACKAGE == "python" else "crates",
        "WORKFLOW": "Release",
        "CREATED": "true" if created else "false",
        "VERSION": "0.5.1" if created else "",
        "SOURCE": R if created else "",
        "GITHUB_EVENT_NAME": "push",
        "BODY": "notes",
    }


def draft(target: str = R, *, assets: list[Any] | None = None) -> dict[str, Any]:
    """The draft release-please created for R."""
    return {
        "tag_name": TAG,
        "draft": True,
        "assets": assets or [],
        "target_commitish": target,
        "body": "## 0.5.1\n\n* fix",
    }


def absent(_registry: str, _version: str) -> bool:
    """Registry without the version."""
    return False


def test_created_release_for_this_commit_builds_it() -> None:
    """R's own run builds the release it created."""
    api, _ = api_for()
    assert plan(env(R, created=True), api, absent) == {
        "release_created": "true",
        "version": "0.5.1",
        "tag_name": TAG,
        "sha": R,
        "body": "notes",
    }


def test_release_drafted_for_a_later_commit_is_left_to_that_run(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A's run must not fail or build; R's run (or its rerun) publishes."""
    api, _ = api_for()
    assert plan(env(A, created=True), api, absent) == {"release_created": "false"}
    assert "that commit's run builds and publishes it" in capsys.readouterr().out


def test_release_created_for_an_earlier_commit_names_the_run_to_rerun() -> None:
    """N created R's release after R's run was replaced: rerun R's run."""
    api, _ = api_for()
    with pytest.raises(StrandedReleaseError, match=f"Rerun the 'Release' run for {R}"):
        plan(env(N, created=True), api, absent)


def test_rerun_of_the_release_commit_resumes_its_unpublished_draft() -> None:
    """Rerunning R's run resumes the draft A's run created, at exact source."""
    api, _ = api_for(draft=draft())
    assert plan(env(R, created=False), api, absent) == {
        "release_created": "true",
        "version": "0.5.1",
        "tag_name": TAG,
        "sha": R,
        "body": "## 0.5.1\n\n* fix",
    }


def test_resume_finds_a_draft_beyond_the_first_page() -> None:
    """Both packages share the releases list, so search every page."""
    api, calls = api_for(draft=draft(), older=150)
    assert plan(env(R, created=False), api, absent)["release_created"] == "true"
    assert "releases?per_page=100&page=2" in calls


def test_manual_dispatch_never_resumes_a_draft(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Only the push run passes the release writer's provenance check."""
    api, _ = api_for(draft=draft())
    run_env = env(R, created=False)
    run_env["GITHUB_EVENT_NAME"] = "workflow_dispatch"
    assert plan(run_env, api, absent) == {"release_created": "false"}
    assert "rerun the original push run" in capsys.readouterr().out


def test_rerun_resumes_its_own_draft_after_a_later_release_is_created() -> None:
    """R's rerun creating N's release still resumes R's own draft."""
    later = PREFIX + "0.5.2"

    def api(path: str) -> Any:  # noqa: ANN401
        if path == f"commits/{later}":
            return {"sha": N}
        return inner(path)

    inner, _ = api_for(draft=draft())
    run_env = env(R, created=True)
    run_env.update(VERSION="0.5.2", SOURCE=N)
    outputs = plan(run_env, api, absent)
    assert outputs["release_created"] == "true"
    assert outputs["tag_name"] == TAG
    assert outputs["sha"] == R


def test_later_commit_fails_on_an_earlier_unpublished_draft() -> None:
    """N's run after R's pending run was replaced: loud, with the run to rerun."""
    api, _ = api_for(draft=draft())
    with pytest.raises(StrandedReleaseError, match=R):
        plan(env(N, created=False), api, absent)


@pytest.mark.parametrize(
    ("release", "registry_has"),
    [
        (None, False),
        (draft(assets=[{"name": "partial"}]), False),
        (draft(), True),
        (draft(target=N), False),
    ],
    ids=["no-draft", "partial-assets", "already-published", "later-draft"],
)
def test_nothing_to_resume(release: dict[str, Any] | None, registry_has: bool) -> None:
    """Missing, partial, published or later drafts are not resumed."""
    tag_sha = release["target_commitish"] if release else None
    api, _ = api_for(draft=release, tag_sha=tag_sha)
    outputs = plan(env(R, created=False), api, lambda *_: registry_has)
    assert outputs == {"release_created": "false"}


def test_published_release_needs_no_registry_or_compare_reads() -> None:
    """Ordinary runs after a published release only read the manifest."""
    api, calls = api_for(manifest="0.5.0")
    assert plan(env(N, created=False), api, absent) == {"release_created": "false"}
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
    ],
)
def test_inconsistent_state_fails_closed(case: str, message: str) -> None:
    """Moved tags, diverged history and malformed values stop the planner."""
    release = draft()
    run_env = env(R, created=False)
    tag_sha = R
    if case == "tag-moved":
        tag_sha = N
    if case == "diverged":
        release, tag_sha = draft(target="d" * 40), "d" * 40
        run_env = env(N, created=False)
    if case == "short-target":
        release = draft(target="main")
    if case == "bad-version":
        run_env = env(R, created=True)
        run_env["VERSION"] = "0.5"
    if case == "bad-head":
        run_env["GITHUB_SHA"] = "HEAD"
    if case == "source-mismatch":
        run_env = env(R, created=True)
        run_env["SOURCE"] = A
    api, _ = api_for(draft=release, tag_sha=tag_sha)
    if case == "bad-version":
        api, _ = api_for(tag_sha=R)

        def tagged(path: str, inner: Callable[[str], Any] = api) -> Any:  # noqa: ANN401
            return {"sha": R} if path.startswith("commits/") else inner(path)

        api = tagged
    with pytest.raises(ValueError, match=message):
        plan(run_env, api, absent)


def test_main_writes_multiline_outputs_and_fails_when_stranded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Outputs carry multiline notes; a stranded release fails the step."""
    output = tmp_path / "output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    api, _ = api_for(draft=draft())
    main = MODULE["main"]
    globals_ = main.__globals__
    monkeypatch.setitem(globals_, "github", api)
    monkeypatch.setitem(globals_, "published", absent)
    for key, value in env(R, created=False).items():
        monkeypatch.setenv(key, value)
    main()
    assert "body<<RELEASE_PLAN_EOF\n## 0.5.1\n\n* fix\nRELEASE_PLAN_EOF\n" in (
        output.read_text()
    )
    assert "release_created=true\n" in output.read_text()
    monkeypatch.setenv("GITHUB_SHA", N)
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
    assert step["env"]["PACKAGE"] == PACKAGE
    assert step["env"]["TAG_PREFIX"] == PREFIX
    assert step["env"]["WORKFLOW"] == workflow["name"]
    assert step["env"]["GH_TOKEN"] == "${{ github.token }}"
    assert step["env"]["CREATED"] == (
        f"${{{{ steps.release.outputs['{PACKAGE}--release_created'] }}}}"
    )
    assert (
        step["env"]["SOURCE"] == f"${{{{ steps.release.outputs['{PACKAGE}--sha'] }}}}"
    )
    assert planner["outputs"]["release_created"] == (
        "${{ steps.plan.outputs.release_created }}"
    )
    assert planner["outputs"]["version"] == "${{ steps.plan.outputs.version }}"
    assert "steps.release.outputs" not in json.dumps(planner["outputs"])
