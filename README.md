# LaunchLine

[![CI](https://github.com/mikejhill/launchline/actions/workflows/ci.yml/badge.svg)](https://github.com/mikejhill/launchline/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/launchline)](https://pypi.org/project/launchline/)
[![crates.io](https://img.shields.io/crates/v/launchline)](https://crates.io/crates/launchline)

A lightweight terminal launcher for interactive CLI tools. Define your frequently
used commands in a TOML config file, then pick them from a fuzzy-searchable menu.

LaunchLine ships as two implementations with the same configuration format, CLI
and keyboard behavior:

| Implementation | Install | Runtime | Docs |
| --- | --- | --- | --- |
| Python | `uv tool install launchline` or `pip install launchline` | CPython 3.12+, no dependencies | [python/](python/README.md) |
| Rust | `cargo install launchline --locked` | Native binary | [rust/](rust/README.md) |

Configuration, menus and dynamic providers are documented once in
[python/README.md](python/README.md#configuration-reference) and
[menu lifecycle and provider contract](python/docs/menus.md); both
implementations follow it.

## Repository layout

| Path | Contents |
| --- | --- |
| `python/` | Python package, tests, release tooling (PyPI `launchline`, tags `vX.Y.Z`) |
| `rust/` | Rust crate, tests, release tooling (crates.io `launchline`, tags `rust-vX.Y.Z`) |
| `.github/workflows/` | `ci.yml` runs both suites plus the parity job; `python-*` and `rust-*` workflows release each package |

## Parity

Every pull request runs the `Parity` job in [CI](.github/workflows/ci.yml): it
builds the Rust binary and runs the Python implementation's differential
configuration checks (`python/scripts/parity_check.py`) and terminal workflow
suite against both runtimes. A change that alters behavior in one
implementation must land in the other in the same pull request. The required
checks are **CI passed** and **security / pass**.

## Development

```sh
# Python
cd python
uv sync --locked --group dev
uv run poe check

# Rust
cd rust
cargo test --locked
cargo clippy --locked --all-targets -- -D warnings
```

## License

[MIT](LICENSE)
