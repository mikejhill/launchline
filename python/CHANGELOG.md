# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.7.0](https://github.com/mikejhill/launchline/compare/v0.6.0...v0.7.0) (2027-01-01)


### Added

* add includes to share configuration between files ([#55](https://github.com/mikejhill/launchline/issues/55)) ([8d70d4e](https://github.com/mikejhill/launchline/commit/8d70d4e1db2617eb7ad7196ac0c09673081fb478))

## [0.6.0](https://github.com/mikejhill/launchline/compare/v0.5.3...v0.6.0) (2026-12-29)


### Added

* add page keys and mouse support to the menu ([#53](https://github.com/mikejhill/launchline/issues/53)) ([8d9cb18](https://github.com/mikejhill/launchline/commit/8d9cb18c3d304d81544d092d385542a3ad753c92))

## [0.5.3](https://github.com/mikejhill/launchline/compare/v0.5.2...v0.5.3) (2026-12-14)


### Fixed

* **release:** resume releases stranded by a concurrent push to main ([#36](https://github.com/mikejhill/launchline/issues/36)) ([a19e247](https://github.com/mikejhill/launchline/commit/a19e2478e1024fc49886fa7bd61e2914dbff8f35))

## [0.5.2](https://github.com/mikejhill/launchline/compare/v0.5.1...v0.5.2) (2026-12-14)


### Fixed

* **release:** ignore PyPI attestation sidecars in registry readback ([#34](https://github.com/mikejhill/launchline/issues/34)) ([a05cff5](https://github.com/mikejhill/launchline/commit/a05cff50cdd668b91660dc2b480039ebce8dd764))

## [0.5.1](https://github.com/mikejhill/launchline/compare/v0.5.0...v0.5.1) (2026-12-09)


### Fixed

* address Codex review of the monorepo migration ([d4059f8](https://github.com/mikejhill/launchline/commit/d4059f8c68e048541eebb13c89fd4e6c8cabc08c))
* **ci:** stop the terminal-test reaping race and gate the Rust release matrix ([#30](https://github.com/mikejhill/launchline/issues/30)) ([5e875ef](https://github.com/mikejhill/launchline/commit/5e875ef589b697e23e4e111fe92cb290bdab1b6e))

## [0.5.0](https://github.com/mikejhill/launchline/compare/v0.4.4...v0.5.0) (2026-12-06)


### Added

* add a configurable header banner ([#20](https://github.com/mikejhill/launchline/issues/20)) ([9bc4b48](https://github.com/mikejhill/launchline/commit/9bc4b489ceed7e7d66fb8671003b2bd84049fc3b))

## [0.4.4](https://github.com/mikejhill/launchline/compare/v0.4.3...v0.4.4) (2026-10-29)


### Fixed

* reserve zero for Back in every submenu ([#14](https://github.com/mikejhill/launchline/issues/14)) ([0ec1656](https://github.com/mikejhill/launchline/commit/0ec1656eb12b161a52ccac4a0a9b3c209acf7e56))

## [0.4.3](https://github.com/mikejhill/launchline/compare/v0.4.2...v0.4.3) (2026-10-29)


### Fixed

* validate uv build sidecars before release ([#9](https://github.com/mikejhill/launchline/issues/9)) ([7bf6845](https://github.com/mikejhill/launchline/commit/7bf68458d607a7b8f8d558674cdd2c5f5cfcc125))

## [0.4.2](https://github.com/mikejhill/launchline/compare/v0.4.1...v0.4.2) (2026-10-29)

Unpublished release attempt: the build stopped before registry upload because
uv's generated `.gitignore` was rejected. The provider fix below is included in
the subsequent patch release. The original source tag is preserved.

### Fixed

* retry transient Darwin provider group cleanup ([#7](https://github.com/mikejhill/launchline/issues/7)) ([0b6f4db](https://github.com/mikejhill/launchline/commit/0b6f4db4c4b1166aecbe504bb1796b901049032a))

## [Unreleased]

## [0.4.1] - 2026-10-25

### Changed

- Cache filtered menu rows and immutable alignment widths to avoid full-menu
  traversal on warm rendering and navigation.
- Add deterministic scaling checks, large-menu terminal coverage, bounded
  mutations, and separate fast and full release validation commands.
- Document timing distributions, construction tradeoffs, and concurrent-load
  limitations in [performance validation](docs/performance.md).

## [0.4.0] - 2026-10-23

### Added

- Add nested menus with Back navigation, lazy JSON providers, explicit refresh/retry,
  configurable parent refresh, and stable selection restoration.
- Bound generated output, provider timeouts and process cleanup; cache up to 128 menu
  snapshots with inactive least-recently-used eviction. Existing static configs remain valid.
- Add shared declaration fixtures, actual provider/terminal tests and seeded menu mutations.
  See [menu lifecycle and provider contract](docs/menus.md) for examples and limits.

## [0.3.0] - 2026-10-23

### Changed

- Align configuration, search scoring, keyboard handling, and child exit behavior
  with the Rust implementation; add cross-platform compatibility fixtures.
- Add strict typing, branch coverage, real-terminal and installed-package tests,
  bounded mutation checks, and measured search/startup validation.
- Isolate trusted release publication from read-only tests and builds, pin release
  tools and actions, protect source tags, and attest tested distributions.

## [0.2.1] - 2026-03-30

### Removed

- Reverted array syntax for `command` config key; `command` is string-only,
  use `args` for arguments

### Changed

- Improved test naming to follow `[unit]_[scenario]_[expectedResult]` pattern
- Added diagnostic failure messages to all test assertions
- Release workflow now supports `force-patch` input for non-bumping commits

## [0.2.0] - 2026-03-30

### Added

- `--config-path` CLI flag to print the active configuration file path

### Fixed

- PyPI package page now renders README images correctly (paths are rewritten
  to absolute URLs during the release build)
- Release artifacts no longer accidentally include non-distribution files
- Release workflow now produces correct version numbers (fixed dirty-tree
  version detection via `SETUPTOOLS_SCM_PRETEND_VERSION`)

## [0.1.0] - 2026-03-30

### Added

- Interactive TUI launcher with numbered shortcuts and fuzzy search
- TOML configuration with `[settings]` and `[[entries]]` tables
- Per-entry environment variables and working directory support
- Configurable on-exit behavior: restart loop or exit
- Auto-generated starter config on first run
- Configurable `show_exit` setting to show/hide Exit entry
- Windows Terminal integration support
- Kitty keyboard protocol support
- `ghost_text` feature flag for autocomplete hints on the prompt line
- `numeric_trigger` feature flag for immediate digit-key launching
- Bundled icon accessible via `launchline --icon-path` for Windows Terminal profiles
- Cross-platform support (Windows, macOS, Linux)
- LaunchLine icon (SVG, ICO, PNG) in `assets/`
- PyPI publishing via GitHub Actions with OIDC trusted publishers
