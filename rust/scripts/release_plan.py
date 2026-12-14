"""Decide whether this release run builds a release, from release-please's result.

release-please reads ``main`` at its current head, not at the commit that started
the run. A push that lands seconds after a release PR merge can therefore make an
older run draft the release, or cancel the release merge's own pending run. The
draft then exists, so later runs see no new release and nothing publishes.

This planner keeps the exact-source rule: a run builds only when the release
commit is its own commit. It also resumes an unpublished draft (no assets, absent
from the registry) whose commit is this run's commit, so rerunning the release
merge's run finishes a stranded release. A run whose commit is newer than an
unpublished draft fails and names the run to rerun.

Inlined into the release workflows' planner jobs, which run without a checkout.
"""

from __future__ import annotations

import base64
import json
import os
import re
import secrets
import urllib.error
import urllib.request
from collections.abc import Callable
from typing import Any

JSON = Any  # GitHub REST payloads

SHA = re.compile(r"[0-9a-f]{40}")
VERSION = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+")
REGISTRIES = {
    "pypi": "https://pypi.org/pypi/launchline/{version}/json",
    "crates": "https://crates.io/api/v1/crates/launchline/{version}",
}

Api = Callable[[str], JSON]


class StrandedReleaseError(RuntimeError):
    """An unpublished release belongs to an older commit's run."""


def github(path: str) -> JSON:
    """GET a GitHub REST path for this repository."""
    request = urllib.request.Request(
        f"https://api.github.com/repos/{os.environ['GITHUB_REPOSITORY']}/{path}",
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {os.environ['GH_TOKEN']}",
            "User-Agent": "launchline-release-plan",
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.load(response)


def published(registry: str, version: str) -> bool:
    """Whether the registry has this version; any error other than 404 fails."""
    request = urllib.request.Request(
        REGISTRIES[registry].format(version=version),
        headers={"User-Agent": "launchline-release-plan"},
    )
    try:
        with urllib.request.urlopen(request, timeout=30):
            return True
    except urllib.error.HTTPError as error:
        if error.code == 404:
            return False
        raise


def relation(api: Api, source: str, head: str) -> str:
    """'ancestor' if source precedes head on its history, 'descendant' if after."""
    status = api(f"compare/{source}...{head}")["status"]
    if status == "ahead":
        return "ancestor"
    if status == "behind":
        return "descendant"
    raise ValueError(f"Release commit {source} has diverged from {head}")


def releases(api: Api) -> list[dict[str, Any]]:
    """Every release of the repository, both packages, across all pages."""
    found: list[dict[str, Any]] = []
    page = 1
    while True:
        batch = api(f"releases?per_page=100&page={page}")
        found.extend(batch)
        if len(batch) < 100:
            return found
        page += 1


def plan(
    env: dict[str, str],
    api: Api,
    registry_has: Callable[[str, str], bool],
) -> dict[str, str]:
    """Return the planner outputs; raise when a rerun is required."""
    head = env["GITHUB_SHA"]
    package, prefix, workflow = env["PACKAGE"], env["TAG_PREFIX"], env["WORKFLOW"]
    if not SHA.fullmatch(head):
        raise ValueError("Invalid run commit")
    skip = {"release_created": "false"}

    def owned(version: str, source: str, body: str) -> dict[str, str]:
        if not VERSION.fullmatch(version):
            raise ValueError("Invalid reviewed release version")
        return {
            "release_created": "true",
            "version": version,
            "tag_name": prefix + version,
            "sha": source,
            "body": body,
        }

    def stranded(tag: str, source: str) -> StrandedReleaseError:
        return StrandedReleaseError(
            f"Release {tag} is unpublished and belongs to commit {source}, before "
            f"this run's commit. Rerun the '{workflow}' run for {source} to "
            "publish it; it resumes the existing draft (if that commit predates "
            "this planner, follow the release runbook's legacy recovery instead). "
            "Once the version is on the registry and its GitHub release is "
            "public, not merely after a green run, rerun this run too."
        )

    push = env["GITHUB_EVENT_NAME"] == "push"

    def dispatched(tag: str, source: str) -> dict[str, str]:
        print(
            f"::notice::Draft {tag} is unpublished; rerun the original push "
            f"run of '{workflow}' for {source} to publish it."
        )
        return skip

    built: dict[str, str] | None = None
    created_tag = None
    if env["CREATED"] == "true":
        version = env["VERSION"]
        created_tag = prefix + version
        source = env["SOURCE"]
        if not SHA.fullmatch(source):
            raise ValueError("release-please reported no exact release commit")
        if api(f"commits/{created_tag}")["sha"] != source:
            raise ValueError(
                f"Tag {created_tag} does not match release-please's commit"
            )
        if source == head:
            if push:
                built = owned(version, source, env.get("BODY", ""))
            else:
                dispatched(created_tag, source)
        elif relation(api, source, head) == "ancestor":
            raise stranded(created_tag, source)
        else:
            print(
                f"::notice::Drafted {created_tag} for later commit {source}; that "
                "commit's run builds and publishes it."
            )

    tagged = re.compile(re.escape(prefix) + r"([0-9]+\.[0-9]+\.[0-9]+)")
    listed = [
        (release, key(match.group(1)))
        for release in releases(api)
        if (match := tagged.fullmatch(release["tag_name"]))
    ]
    published_keys = [k for release, k in listed if not release["draft"]]
    floor = max(published_keys, default=(-1, -1, -1))
    candidates = sorted(
        (
            (k, release)
            for release, k in listed
            if release["draft"]
            and k > floor
            and release["tag_name"] != created_tag
            and not superseded(release)
        ),
        key=lambda item: item[0],
    )
    for _, draft in candidates:
        tag = draft["tag_name"]
        version = tag.removeprefix(prefix)
        if draft["assets"]:
            print(
                f"::notice::Draft {tag} already has assets; follow the release "
                "doc's failure and retry steps instead of resuming."
            )
            continue
        if registry_has(env["REGISTRY"], version):
            print(
                f"::notice::{tag} is already on the registry. Rerun the original "
                "run's failed publish job if the upload may be partial; use the "
                "repair workflow only once every distribution is published."
            )
            continue
        source = draft["target_commitish"]
        if not SHA.fullmatch(source):
            raise ValueError(f"Draft {tag} has no exact target commit")
        if api(f"commits/{tag}")["sha"] != source:
            raise ValueError(f"Tag {tag} does not match its draft's commit")
        if source == head:
            if built is not None:
                raise ValueError(f"Commit {head} owns two unpublished releases")
            if not push:
                dispatched(tag, source)
                continue
            merged = [
                pull
                for pull in api(f"commits/{source}/pulls")
                if pull["merge_commit_sha"] == source
                and pull["base"]["ref"] == "main"
                and pull["head"]["ref"] == env["RELEASE_BRANCH"]
                and (pull["head"].get("repo") or {}).get("full_name")
                == env["GITHUB_REPOSITORY"]
                and str(pull["user"]["id"]) == env["RELEASE_APP_ID"]
                and pull.get("merged_at")
            ]
            if len(merged) != 1:
                raise ValueError(f"Commit {source} is not a {package} release PR merge")
            manifest = api(
                f"contents/{package}/.release-please-manifest.json?ref={source}"
            )
            if json.loads(base64.b64decode(manifest["content"]))[package] != version:
                raise ValueError(f"Commit {source} was not reviewed as {version}")
            built_before(api, env, tag)
            print(f"::notice::Resuming unpublished draft {tag} for this commit.")
            built = owned(version, source, changelog(api, package, source, version))
        elif relation(api, source, head) == "ancestor":
            raise stranded(tag, source)
    return built or skip


def built_before(api: Api, env: dict[str, str], tag: str) -> None:
    """Refuse a full rerun after an earlier attempt of this run already built."""
    for attempt in range(1, int(env["GITHUB_RUN_ATTEMPT"])):
        jobs = api(
            f"actions/runs/{env['GITHUB_RUN_ID']}/attempts/{attempt}/jobs?per_page=100"
        )["jobs"]
        if any(
            job["name"] == env["BUILD_JOB"] and job["conclusion"] == "success"
            for job in jobs
        ):
            raise StrandedReleaseError(
                f"Attempt {attempt} of this run already built and attested {tag}. "
                "Rerun only the failed jobs of this run so publication reuses that "
                "artifact; do not rerun all jobs."
            )


def superseded(release: dict[str, Any]) -> bool:
    """A failed draft a reviewed fix replaced; its name records that by hand."""
    return "superseded" in (release.get("name") or "").lower()


def key(version: str) -> tuple[int, int, int]:
    """Numeric sort key for an X.Y.Z version."""
    major, minor, patch = (int(part) for part in version.split("."))
    return major, minor, patch


def changelog(api: Api, package: str, source: str, version: str) -> str:
    """The reviewed changelog entry for ``version`` at the tagged commit."""
    content = api(f"contents/{package}/CHANGELOG.md?ref={source}")["content"]
    lines = base64.b64decode(content).decode("utf-8").splitlines()
    heading = re.compile(r"## \[?" + re.escape(version) + r"[\]( ]")
    start = next((i for i, line in enumerate(lines) if heading.match(line)), None)
    if start is None:
        raise ValueError(f"No reviewed changelog entry for {version} at {source}")
    end = next(
        (i for i in range(start + 1, len(lines)) if lines[i].startswith("## ")),
        len(lines),
    )
    return "\n".join(lines[start:end]).strip() + "\n"


def main() -> None:
    """Write planner outputs, or fail with the run to rerun."""
    try:
        outputs = plan(dict(os.environ), github, published)
    except StrandedReleaseError as error:
        print(f"::error::{error}")
        raise SystemExit(1) from None
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
        for name, value in outputs.items():
            if "\n" not in value:
                output.write(f"{name}={value}\n")
                continue
            delimiter = f"RELEASE_PLAN_{secrets.token_hex(16)}"
            while delimiter in value:
                delimiter = f"RELEASE_PLAN_{secrets.token_hex(16)}"
            output.write(f"{name}<<{delimiter}\n{value}\n{delimiter}\n")


if __name__ == "__main__":
    main()
