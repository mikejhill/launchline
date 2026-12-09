"""Tests for TOML configuration loading and validation."""

from __future__ import annotations

import dataclasses
import re
from pathlib import Path

import pytest

from launchline.config import (
    ConfigLoader,
    EntryConfig,
    LaunchLineConfig,
)
from launchline.exceptions import ConfigurationError

_README = Path(__file__).resolve().parent.parent / "README.md"


class TestLoadConfig:
    """Tests for ConfigLoader.load."""

    def test_valid_toml_loads_all_entry_fields(self, sample_toml: Path) -> None:
        config = ConfigLoader.load(sample_toml)
        assert isinstance(config, LaunchLineConfig), (
            f"Expected LaunchLineConfig, got {type(config).__name__}"
        )
        assert len(config.entries) == 2, (
            f"Expected 2 entries, got {len(config.entries)}"
        )

    def test_missing_settings_use_defaults(self, tmp_path: Path) -> None:
        cfg = tmp_path / "config.toml"
        cfg.write_text('[[entries]]\nname = "X"\ncommand = "x"\n', encoding="utf-8")
        config = ConfigLoader.load(cfg)
        assert config.on_exit == "restart", (
            f"Default on_exit should be 'restart', got {config.on_exit!r}"
        )
        assert config.title == "LaunchLine", (
            f"Default title should be 'LaunchLine', got {config.title!r}"
        )
        assert config.clear_on_launch is True, "Default clear_on_launch should be True"
        assert config.ghost_text is True, "Default ghost_text should be True"
        assert config.numeric_trigger is True, "Default numeric_trigger should be True"

    def test_custom_settings_override_defaults(self, tmp_path: Path) -> None:
        cfg = tmp_path / "config.toml"
        cfg.write_text(
            '[settings]\non_exit = "exit"\ntitle = "My Launcher"\n'
            "clear_on_launch = false\n"
            "ghost_text = false\n"
            "numeric_trigger = false\n\n"
            '[[entries]]\nname = "X"\ncommand = "x"\n',
            encoding="utf-8",
        )
        config = ConfigLoader.load(cfg)
        assert config.on_exit == "exit", (
            f"Custom on_exit should be 'exit', got {config.on_exit!r}"
        )
        assert config.title == "My Launcher", (
            f"Custom title should be 'My Launcher', got {config.title!r}"
        )
        assert config.clear_on_launch is False, "Custom clear_on_launch should be False"
        assert config.ghost_text is False, "Custom ghost_text should be False"
        assert config.numeric_trigger is False, "Custom numeric_trigger should be False"

    def test_entry_args_parsed(self, tmp_path: Path) -> None:
        cfg = tmp_path / "config.toml"
        cfg.write_text(
            '[[entries]]\nname = "X"\ncommand = "x"\nargs = ["--flag", "val"]\n',
            encoding="utf-8",
        )
        config = ConfigLoader.load(cfg)
        assert config.entries[0].args == ("--flag", "val"), (
            f"Expected args ('--flag', 'val'), got {config.entries[0].args!r}"
        )

    def test_entry_env_parsed(self, tmp_path: Path) -> None:
        cfg = tmp_path / "config.toml"
        cfg.write_text(
            '[[entries]]\nname = "X"\ncommand = "x"\n[entries.env]\nFOO = "bar"\n',
            encoding="utf-8",
        )
        config = ConfigLoader.load(cfg)
        assert config.entries[0].env == {"FOO": "bar"}, (
            f"Expected env {{'FOO': 'bar'}}, got {config.entries[0].env!r}"
        )

    def test_rejects_empty_entries(self, tmp_path: Path) -> None:
        cfg = tmp_path / "config.toml"
        cfg.write_text("[settings]\n", encoding="utf-8")
        with pytest.raises(ConfigurationError, match="No entries configured"):
            ConfigLoader.load(cfg)

    def test_missing_name_raises_configuration_error(self, tmp_path: Path) -> None:
        cfg = tmp_path / "config.toml"
        cfg.write_text('[[entries]]\ncommand = "x"\n', encoding="utf-8")
        with pytest.raises(ConfigurationError, match="'name' and 'command'"):
            ConfigLoader.load(cfg)

    def test_missing_command_raises_configuration_error(self, tmp_path: Path) -> None:
        cfg = tmp_path / "config.toml"
        cfg.write_text('[[entries]]\nname = "X"\n', encoding="utf-8")
        with pytest.raises(ConfigurationError, match="'name' and 'command'"):
            ConfigLoader.load(cfg)

    def test_invalid_on_exit_raises_configuration_error(self, tmp_path: Path) -> None:
        cfg = tmp_path / "config.toml"
        cfg.write_text(
            '[settings]\non_exit = "crash"\n\n[[entries]]\nname = "X"\ncommand = "x"\n',
            encoding="utf-8",
        )
        with pytest.raises(ConfigurationError, match="Invalid on_exit"):
            ConfigLoader.load(cfg)

    def test_malformed_toml_raises_configuration_error(self, tmp_path: Path) -> None:
        cfg = tmp_path / "config.toml"
        cfg.write_text("this is not valid toml [[[", encoding="utf-8")
        with pytest.raises(ConfigurationError, match="Invalid TOML"):
            ConfigLoader.load(cfg)

    def test_working_directory_expanded(self, tmp_path: Path) -> None:
        wd = tmp_path / "work"
        wd.mkdir()
        cfg = tmp_path / "config.toml"
        cfg.write_text(
            f'[[entries]]\nname = "X"\ncommand = "x"\n'
            f'working_directory = "{wd.as_posix()}"\n',
            encoding="utf-8",
        )
        config = ConfigLoader.load(cfg)
        assert config.entries[0].working_directory == wd, (
            f"Expected working_directory={wd}, "
            f"got {config.entries[0].working_directory}"
        )

    def test_missing_working_directory_becomes_none(self, tmp_path: Path) -> None:
        cfg = tmp_path / "config.toml"
        cfg.write_text(
            '[[entries]]\nname = "X"\ncommand = "x"\n'
            'working_directory = "/nonexistent/path"\n',
            encoding="utf-8",
        )
        config = ConfigLoader.load(cfg)
        assert config.entries[0].working_directory is None, (
            "Non-existent working_directory should resolve to None"
        )

    def test_invalid_args_type_raises_configuration_error(self, tmp_path: Path) -> None:
        cfg = tmp_path / "config.toml"
        cfg.write_text(
            '[[entries]]\nname = "X"\ncommand = "x"\nargs = "not-a-list"\n',
            encoding="utf-8",
        )
        with pytest.raises(ConfigurationError, match="'args' must be a list"):
            ConfigLoader.load(cfg)

    def test_invalid_env_type_raises_configuration_error(self, tmp_path: Path) -> None:
        cfg = tmp_path / "config.toml"
        cfg.write_text(
            '[[entries]]\nname = "X"\ncommand = "x"\nenv = "not-a-table"\n',
            encoding="utf-8",
        )
        with pytest.raises(ConfigurationError, match="'env' must be a table"):
            ConfigLoader.load(cfg)


class TestResolveConfigPath:
    """Tests for ConfigLoader.resolve_path."""

    def test_cli_path_takes_priority_over_env_var(self, sample_toml: Path) -> None:
        result = ConfigLoader.resolve_path(sample_toml)
        assert result == sample_toml, f"Expected CLI path {sample_toml}, got {result}"

    def test_cli_path_missing_raises(self, tmp_path: Path) -> None:
        missing = tmp_path / "nope.toml"
        with pytest.raises(ConfigurationError, match="not found"):
            ConfigLoader.resolve_path(missing)

    def test_env_var_resolves_config_path(
        self, sample_toml: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv(ConfigLoader.ENV_VAR_NAME, str(sample_toml))
        result = ConfigLoader.resolve_path(None)
        assert result == sample_toml, (
            f"Expected env var path {sample_toml}, got {result}"
        )

    def test_env_var_missing_file_raises(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv(ConfigLoader.ENV_VAR_NAME, str(tmp_path / "nope.toml"))
        with pytest.raises(ConfigurationError, match=ConfigLoader.ENV_VAR_NAME):
            ConfigLoader.resolve_path(None)

    def test_missing_config_creates_default_file(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv(ConfigLoader.ENV_VAR_NAME, raising=False)
        default_path = tmp_path / "launchline" / "config.toml"
        monkeypatch.setattr(
            "launchline.config.ConfigLoader.DEFAULT_PATH",
            default_path,
        )
        result = ConfigLoader.resolve_path(None)
        assert result == default_path, (
            f"Expected default path {default_path}, got {result}"
        )
        assert default_path.exists(), "Default config file should have been created"
        assert default_path.read_text(encoding="utf-8") == (
            ConfigLoader.STARTER_CONFIG
        ), "Default config should contain STARTER_CONFIG"

    def test_created_config_is_loadable(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv(ConfigLoader.ENV_VAR_NAME, raising=False)
        default_path = tmp_path / "launchline" / "config.toml"
        monkeypatch.setattr(
            "launchline.config.ConfigLoader.DEFAULT_PATH",
            default_path,
        )
        config_path = ConfigLoader.resolve_path(None)
        config = ConfigLoader.load(config_path)
        assert len(config.entries) >= 1, (
            "Auto-created config should have at least 1 entry"
        )


class TestConfigReferenceSync:
    """Verify the README config reference matches the actual code."""

    @staticmethod
    def _readme_table_keys(heading: str) -> set[str]:
        """Extract the first-column keys from a markdown table under *heading*."""
        text = _README.read_text(encoding="utf-8")
        escaped = re.escape(heading)
        pattern = (
            rf"### {escaped}\s*\n(?:.*\n)*?"
            r"\|.*\|.*\|\n\|[-\s|:]+\|\n((?:\|.*\|\n)*)"
        )
        m = re.search(pattern, text)
        assert m, f"Table under '{heading}' not found in README"
        keys: set[str] = set()
        for line in m.group(1).strip().splitlines():
            cells = [c.strip() for c in line.split("|")]
            # cells[0] is empty (before first |), cells[1] is the key
            key = cells[1].strip("`").strip()
            if key:
                keys.add(key)
        return keys

    def test_settings_fields_match_readme(self) -> None:
        code_fields = {f.name for f in dataclasses.fields(LaunchLineConfig)} - {
            "entries",
            "provider",
        }
        readme_fields = self._readme_table_keys("`[settings]`")
        assert readme_fields == code_fields, (
            f"Expected settings fields {code_fields}, got {readme_fields}"
        )

    def test_entry_fields_match_readme(self) -> None:
        code_fields = {f.name for f in dataclasses.fields(EntryConfig)}
        readme_fields = self._readme_table_keys("`[[entries]]`")
        assert readme_fields == code_fields, (
            f"Expected entry fields {code_fields}, got {readme_fields}"
        )

    def test_valid_on_exit_values_in_readme(self) -> None:
        text = _README.read_text(encoding="utf-8")
        for value in ConfigLoader.VALID_ON_EXIT:
            assert f"`{value}`" in text or f'`"{value}"`' in text, (
                f"on_exit value '{value}' not documented in README"
            )


class TestProviderReferenceSync:
    """Keep the root provider declaration distinct from launcher settings."""

    def test_provider_fields_match_readme(self) -> None:
        """The README must document every provider executable field and timeout."""
        fields = {field.name for field in dataclasses.fields(EntryConfig)} - {
            "name",
            "description",
            "id",
            "menu",
        }
        assert TestConfigReferenceSync._readme_table_keys("`[provider]`") == fields | {
            "timeout_seconds"
        }, "Provider reference must match the executable contract"


class TestBannerSettings:
    """Tests for the optional header banner settings."""

    @staticmethod
    def _load(tmp_path: Path, settings: str) -> LaunchLineConfig:
        cfg = tmp_path / "config.toml"
        cfg.write_text(
            f'[settings]\n{settings}\n[[entries]]\nname = "X"\ncommand = "x"\n',
            encoding="utf-8",
        )
        return ConfigLoader.load(cfg)

    def test_banner_defaults_to_empty_cyan(self, tmp_path: Path) -> None:
        config = self._load(tmp_path, "")
        assert config.banner == "", (
            f"Default banner should be empty, got {config.banner!r}"
        )
        assert config.banner_color == "cyan", (
            f"Default banner_color should be 'cyan', got {config.banner_color!r}"
        )

    def test_banner_and_color_are_loaded(self, tmp_path: Path) -> None:
        config = self._load(tmp_path, 'banner = "MHILL-X1"\nbanner_color = "yellow"')
        actual = (config.banner, config.banner_color)
        assert actual == ("MHILL-X1", "yellow"), f"Unexpected banner {actual!r}"

    @pytest.mark.parametrize(
        ("settings", "message"),
        [
            ('banner_color = "orange"', "Invalid banner_color value: 'orange'"),
            ('banner_color = "Cyan"', "Invalid banner_color value: 'Cyan'"),
            ("banner = 12", "'banner' must be a str"),
            ("banner_color = 3", "'banner_color' must be a str"),
            (
                'banner = "host\\u001b]0;x"',
                "'banner' must not contain control characters",
            ),
        ],
    )
    def test_invalid_banner_settings_raise(
        self, tmp_path: Path, settings: str, message: str
    ) -> None:
        with pytest.raises(ConfigurationError, match=re.escape(message)):
            self._load(tmp_path, settings)

    def test_banner_colors_in_readme(self) -> None:
        text = _README.read_text(encoding="utf-8")
        for value in ConfigLoader.BANNER_COLORS:
            assert f"`{value}`" in text, (
                f"banner_color '{value}' not documented in README"
            )
