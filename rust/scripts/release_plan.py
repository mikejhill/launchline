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
            "publish it; it resumes the existing draft."
        )

    if env["CREATED"] == "true":
        version = env["VERSION"]
        tag = prefix + version
        source = env["SOURCE"]
        if not SHA.fullmatch(source):
            raise ValueError("release-please reported no exact release commit")
        if api(f"commits/{tag}")["sha"] != source:
            raise ValueError(f"Tag {tag} does not match release-please's commit")
        if source == head:
            return owned(version, source, env.get("BODY", ""))
        if relation(api, source, head) == "ancestor":
            raise stranded(tag, source)
        print(
            f"::notice::Drafted {tag} for later commit {source}; that commit's "
            "run builds and publishes it."
        )
        # A rerun of an earlier release commit may still own its own draft.

    manifest = api(f"contents/{package}/.release-please-manifest.json?ref={head}")
    version = json.loads(base64.b64decode(manifest["content"]))[package]
    tag = prefix + version
    drafts = [
        release
        for release in releases(api)
        if release["tag_name"] == tag and release["draft"]
    ]
    if len(drafts) != 1:
        return skip
    draft = drafts[0]
    if draft["assets"]:
        print(
            f"::notice::Draft {tag} already has assets; follow the release "
            "doc's failure and retry steps instead of resuming."
        )
        return skip
    if registry_has(env["REGISTRY"], version):
        print(f"::notice::{tag} is already on the registry; use the repair workflow.")
        return skip
    source = draft["target_commitish"]
    if not SHA.fullmatch(source):
        raise ValueError(f"Draft {tag} has no exact target commit")
    if api(f"commits/{tag}")["sha"] != source:
        raise ValueError(f"Tag {tag} does not match its draft's commit")
    if source == head:
        if env["GITHUB_EVENT_NAME"] != "push":
            print(
                f"::notice::Draft {tag} is unpublished; rerun the original push "
                f"run of '{workflow}' for {source} to publish it."
            )
            return skip
        print(f"::notice::Resuming unpublished draft {tag} for this commit.")
        return owned(version, source, draft.get("body") or "")
    if relation(api, source, head) == "ancestor":
        raise stranded(tag, source)
    return skip


def main() -> None:
    """Write planner outputs, or fail with the run to rerun."""
    try:
        outputs = plan(dict(os.environ), github, published)
    except StrandedReleaseError as error:
        print(f"::error::{error}")
        raise SystemExit(1) from None
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
        for key, value in outputs.items():
            if "RELEASE_PLAN_EOF" in value:
                raise ValueError("Release notes contain the output delimiter")
            if "\n" in value:
                output.write(f"{key}<<RELEASE_PLAN_EOF\n{value}\nRELEASE_PLAN_EOF\n")
            else:
                output.write(f"{key}={value}\n")


if __name__ == "__main__":
    main()
