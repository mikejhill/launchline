"""Layered configuration contract, shared with the Rust implementation."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from launchline.config import ConfigLoader, EntryConfig
from launchline.exceptions import ConfigurationError

_FIXTURES = Path(__file__).parent / "fixtures"
_CASES = json.loads((_FIXTURES / "includes-contract.json").read_text("utf-8"))["cases"]


class TestIncludesContract:
    """Run every shared case through the public loader."""

    @staticmethod
    def _describe(entries: tuple[EntryConfig, ...], prefix: str = "") -> list[str]:
        """Flatten entries into the fixture's one-line notation."""
        lines: list[str] = []
        for entry in entries:
            if entry.menu is not None:
                lines += TestIncludesContract._describe(
                    entry.menu.entries, f"{prefix}{entry.name} > "
                )
                continue
            env = [f"{key}={value}" for key, value in sorted(entry.env.items())]
            words = " ".join([entry.command, *entry.args, *env])
            lines.append(f"{prefix}{entry.name}: {words}")
        return lines

    @pytest.mark.parametrize("case", _CASES, ids=[case["name"] for case in _CASES])
    def test_case(
        self, case: dict, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Merge, order, report and reject exactly as the fixture says."""
        monkeypatch.setenv("HOME", str(tmp_path))
        monkeypatch.setenv("USERPROFILE", str(tmp_path))
        for name, text in case["files"].items():
            path = tmp_path / name
            path.parent.mkdir(exist_ok=True)
            path.write_text(text, encoding="utf-8")
        config = tmp_path / "config.toml"

        def normalize(text: str) -> str:
            return text.replace(str(tmp_path), "{dir}").replace("\\", "/")

        if "error" in case:
            with pytest.raises(ConfigurationError) as caught:
                ConfigLoader.load(config)
            for part in case["error"]:
                assert part in normalize(str(caught.value)), case["name"]
        else:
            loaded = ConfigLoader.load(config)
            assert self._describe(loaded.entries) == case["entries"], case["name"]
            report = normalize(ConfigLoader.check(config)).splitlines()
            assert report == case.get("report", report), case["name"]
        for name, text in case["files"].items():
            assert (tmp_path / name).read_text("utf-8") == text, (
                f"{name} must never be rewritten"
            )

    def test_fixture_matches_rust_copy(self) -> None:
        """Both implementations must consume the same cases."""
        rust = Path(__file__).parents[2] / "rust/tests/fixtures/includes-contract.json"
        if not rust.is_file():
            pytest.skip("monorepo checkout required")
        ours = (_FIXTURES / "includes-contract.json").read_text("utf-8")
        assert rust.read_text("utf-8") == ours, "Copy the fixture to both packages"

    def test_unreadable_include_is_reported(self, tmp_path: Path) -> None:
        """A directory in place of a file fails without a traceback."""
        config = tmp_path / "config.toml"
        config.write_text('includes = ["."]\n', encoding="utf-8")
        with pytest.raises(ConfigurationError, match="Cannot read"):
            ConfigLoader.load(config)
