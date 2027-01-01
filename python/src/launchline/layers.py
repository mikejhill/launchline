"""Configuration layering: read ``includes`` and merge files into one tree.

Files are applied lowest priority first, each at most once, and every
value keeps the index of the file it came from. Nothing is written back.
The merged tree is validated by :class:`launchline.config.ConfigLoader`.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from launchline.exceptions import ConfigurationError


@dataclass(slots=True)
class Leaf:
    """A scalar, array or empty table, and the file that set it."""

    value: object
    source: int


@dataclass(slots=True)
class Table:
    """A TOML table, merged key by key."""

    fields: dict[str, Node] = field(default_factory=dict)

    def text(self, key: str) -> str:
        """Return a string field, or an empty string when absent or mistyped."""
        node = self.fields.get(key)
        if isinstance(node, Leaf) and isinstance(node.value, str):
            return node.value
        return ""


@dataclass(slots=True)
class EntryList:
    """An ``entries`` array, merged entry by entry."""

    items: list[Table] = field(default_factory=list)


type Node = Leaf | Table | EntryList


class LayeredConfig:
    """One configuration file combined with everything it includes."""

    MAX_DEPTH = 16
    """Longest allowed chain of files, counting the active one."""

    def __init__(self, path: Path) -> None:
        """Read *path* and its includes, then merge them.

        Args:
            path: The active configuration file.

        Raises:
            ConfigurationError: If a file is missing or malformed, includes
                loop, or an override cannot be applied.
        """
        self.files: list[Path] = []
        self.root = Table()
        self._hidden: list[str] = []
        self._read(path, None, [], set())
        self._drop_hidden(self.root, top=True)

    def plain(self) -> dict[str, object]:
        """Return the merged configuration as ordinary TOML values."""
        return self._plain_table(self.root)

    def report(self) -> str:
        """Describe which file each setting and root entry came from.

        Returns:
            Display text, or an empty string for a single-file configuration.
        """
        if len(self.files) == 1:
            return ""
        lines = ["Files, later ones override earlier ones:"]
        lines += [f"  [{index}] {path}" for index, path in enumerate(self.files, 1)]
        settings = self.root.fields.get("settings")
        if isinstance(settings, Table) and settings.fields:
            lines.append("Settings:")
            lines += [
                f"  {key} {self._marks(node)}"
                for key, node in sorted(settings.fields.items())
            ]
        provider = self.root.fields.get("provider")
        if isinstance(provider, Table):
            lines.append(f"Provider: {self._describe(provider)}")
        entries = self.root.fields.get("entries")
        if isinstance(entries, EntryList) and entries.items:
            lines.append("Entries:")
            lines += [
                f"  {index}. {self._label(entry)} {self._describe(entry)}"
                for index, entry in enumerate(entries.items, 1)
            ]
        if self._hidden:
            lines.append("Hidden:")
            lines += [f"  {text}" for text in self._hidden]
        return "\n".join(lines)

    def fragments(self) -> list[tuple[dict[str, object], str]]:
        """Split the configuration into parts that can be validated alone.

        Returns:
            Each part with a description of the files it came from, so that a
            validation failure can name them.
        """
        valid = {"entries": [{"name": "x", "command": "x"}]}
        parts: list[tuple[dict[str, object], str]] = []
        for key, node in sorted(self.root.fields.items()):
            if key == "settings" and isinstance(node, Table):
                for name, value in sorted(node.fields.items()):
                    parts.append(
                        (
                            {"settings": {name: self._plain(value)}, **valid},
                            f"'{name}' in {self._paths(value)}",
                        )
                    )
            elif key == "settings":
                parts.append(({key: self._plain(node), **valid}, self._paths(node)))
            elif key == "entries" and isinstance(node, EntryList):
                for entry in node.items:
                    parts.append(
                        (
                            {key: [self._plain_table(entry)]},
                            f"entry '{self._label(entry)}' in {self._paths(entry)}",
                        )
                    )
            elif key in ("entries", "provider"):
                parts.append(
                    ({key: self._plain(node)}, f"{key} in {self._paths(node)}")
                )
        return parts

    # -- Reading ----------------------------------------------------------

    def _read(
        self, path: Path, parent: Path | None, active: list[Path], done: set[Path]
    ) -> None:
        """Merge the includes of *path* depth first, then *path* itself."""
        try:
            identity = path.resolve(strict=True)
            if identity in active:
                chain = [*active[active.index(identity) :], identity]
                raise ConfigurationError(
                    "Include loop: " + " -> ".join(str(item) for item in chain)
                )
            if identity in done:
                return
            if len(active) >= self.MAX_DEPTH:
                raise ConfigurationError(
                    f"Includes may be nested at most {self.MAX_DEPTH} files deep; "
                    f"{path} is deeper."
                )
            with path.open("rb") as stream:
                raw: dict[str, object] = dict(tomllib.load(stream))
        except (tomllib.TOMLDecodeError, UnicodeDecodeError) as exc:
            raise ConfigurationError(f"Invalid TOML in {path}: {exc}") from exc
        except FileNotFoundError as exc:
            if parent is None:
                raise
            raise ConfigurationError(
                f"Included file not found: {path} (included by {parent})"
            ) from exc
        except (OSError, RuntimeError) as exc:
            raise ConfigurationError(f"Cannot read {path}: {exc}") from exc

        includes = raw.pop("includes", [])
        self._reject_misplaced(raw, path)
        if not isinstance(includes, list) or not all(
            isinstance(item, str) and item and "\0" not in item for item in includes
        ):
            raise ConfigurationError(f"'includes' must be a list of paths in {path}.")
        for item in includes:
            target = path.parent / self._expand_home(str(item), path)
            self._read(target, path, [*active, identity], done)
        done.add(identity)
        self.files.append(path)
        self._merge_table(self.root, self._parse_table(raw, len(self.files)), path)

    @staticmethod
    def _expand_home(text: str, path: Path) -> Path:
        """Expand ``~`` alone; ``~name`` stays literal, as in Rust."""
        if text != "~" and not text.startswith(("~/", "~\\")):
            return Path(text)
        try:
            return Path.home() / text[2:]
        except RuntimeError as exc:
            raise ConfigurationError(
                f"Cannot find the home directory for '{text}' in {path}."
            ) from exc

    @classmethod
    def _reject_misplaced(cls, table: dict[str, object], path: Path) -> None:
        """Reject ``includes`` captured by a table header above it."""
        for key, value in table.items():
            if key == "env":
                continue
            for child in value if isinstance(value, list) else [value]:
                if not isinstance(child, dict):
                    continue
                if "includes" in child:
                    raise ConfigurationError(
                        f"'includes' must be at the top of {path}, "
                        "before the first [table]."
                    )
                cls._reject_misplaced(child, path)

    @classmethod
    def _parse_table(cls, raw: dict[str, object], source: int) -> Table:
        """Annotate every value in a file with that file's index."""
        return Table(
            {key: cls._parse(key, value, source) for key, value in raw.items()}
        )

    @classmethod
    def _parse(cls, key: str, value: object, source: int) -> Node:
        """Annotate one value; malformed shapes stay leaves for validation."""
        if isinstance(value, dict) and value:
            return cls._parse_table({str(k): v for k, v in value.items()}, source)
        if (
            key == "entries"
            and isinstance(value, list)
            and all(isinstance(item, dict) for item in value)
        ):
            return EntryList([cls._parse_table(dict(item), source) for item in value])
        return Leaf(value, source)

    # -- Merging ----------------------------------------------------------

    def _merge_table(self, base: Table, new: Table, path: Path) -> None:
        """Apply *new* over *base* in place."""
        for key, node in new.fields.items():
            old = base.fields.get(key)
            if isinstance(node, Table):
                target = old if isinstance(old, Table) else Table()
                self._merge_table(target, node, path)
                base.fields[key] = target
            elif isinstance(node, EntryList):
                entries = old if isinstance(old, EntryList) else EntryList()
                self._merge_entries(entries, node, path)
                base.fields[key] = entries
            elif isinstance(old, Table) and node.value == {}:
                continue
            elif not (
                isinstance(old, Leaf)
                and type(old.value) is type(node.value)
                and old.value == node.value
            ):
                base.fields[key] = node

    def _merge_entries(self, base: EntryList, new: EntryList, path: Path) -> None:
        """Override matching entries in place and add the rest in file order."""
        slots = base.items
        order = list(range(len(slots)))
        known = [(entry.text("id"), entry.text("name")) for entry in slots]
        claimed: set[int] = set()
        for item in new.items:
            label = self._label(item)
            anchor = self._take_anchor(item, path)
            slot = self._match(known, item, path)
            if slot is None:
                slot = len(slots)
                slots.append(Table())
                order.append(slot)
            elif slot in claimed:
                raise ConfigurationError(
                    f"Two entries override the same included entry '{label}' in {path}."
                )
            claimed.add(slot)
            self._merge_table(slots[slot], item, path)
            if anchor is not None:
                key, reference = anchor
                order.remove(slot)
                position = self._locate(
                    [slots[index] for index in order], reference, key, label, path
                )
                order.insert(position + (key == "after"), slot)
        base.items = [slots[index] for index in order]

    @classmethod
    def _take_anchor(cls, entry: Table, path: Path) -> tuple[str, str] | None:
        """Remove and return an entry's ``before`` or ``after`` placement."""
        anchors = [
            (key, entry.fields.pop(key))
            for key in ("before", "after")
            if key in entry.fields
        ]
        if not anchors:
            return None
        label = cls._label(entry)
        if len(anchors) > 1:
            raise ConfigurationError(
                f"Entry '{label}' must set 'before' or 'after', not both, in {path}."
            )
        key, node = anchors[0]
        if not isinstance(node, Leaf) or not isinstance(node.value, str):
            raise ConfigurationError(
                f"Entry '{label}': '{key}' must be an entry id or name in {path}."
            )
        return key, node.value

    @classmethod
    def _match(
        cls, known: list[tuple[str, str]], entry: Table, path: Path
    ) -> int | None:
        """Find the included entry that *entry* overrides, by id then name."""
        identity, name = entry.text("id"), entry.text("name")
        matches = [
            index
            for index, (known_id, _) in enumerate(known)
            if identity and known_id == identity
        ] or [
            index
            for index, (known_id, known_name) in enumerate(known)
            if name and known_name == name and not (identity and known_id)
        ]
        if len(matches) > 1:
            raise ConfigurationError(
                f"Entry '{cls._label(entry)}' in {path} matches more than one "
                "included entry; give them unique ids."
            )
        return matches[0] if matches else None

    @staticmethod
    def _locate(
        entries: list[Table], reference: str, key: str, label: str, path: Path
    ) -> int:
        """Resolve a placement reference by id, then by name."""
        for attribute in ("id", "name"):
            matches = [
                index
                for index, entry in enumerate(entries)
                if reference and entry.text(attribute) == reference
            ]
            if len(matches) == 1:
                return matches[0]
            if matches:
                raise ConfigurationError(
                    f"Entry '{label}' in {path}: {key} = '{reference}' matches "
                    "more than one entry."
                )
        raise ConfigurationError(
            f"Entry '{label}' in {path}: {key} = '{reference}' matches no "
            "included entry and no entry above it."
        )

    def _drop_hidden(self, menu: Table, *, top: bool = False) -> None:
        """Remove hidden entries once every file has been applied."""
        entries = menu.fields.get("entries")
        if not isinstance(entries, EntryList):
            return
        visible: list[Table] = []
        for entry in entries.items:
            hidden = entry.fields.pop("hidden", None)
            child = entry.fields.get("menu")
            if isinstance(child, Table):
                self._drop_hidden(child)
            if hidden is None:
                visible.append(entry)
                continue
            label = self._label(entry)
            if not isinstance(hidden, Leaf) or not isinstance(hidden.value, bool):
                raise ConfigurationError(
                    f"Entry '{label}': 'hidden' must be a bool in "
                    f"{self._paths(hidden)}."
                )
            if not hidden.value:
                visible.append(entry)
                continue
            if "command" not in entry.fields and child is None:
                raise ConfigurationError(
                    f"Hidden entry '{label}' in {self._paths(hidden)} "
                    "matches no included entry."
                )
            if top:
                self._hidden.append(f"{label} {self._marks(hidden)}")
        entries.items = visible

    # -- Plain values and provenance --------------------------------------

    @classmethod
    def _plain_table(cls, table: Table) -> dict[str, object]:
        """Strip provenance from a table."""
        return {key: cls._plain(node) for key, node in table.fields.items()}

    @classmethod
    def _plain(cls, node: Node) -> object:
        """Strip provenance from any node."""
        if isinstance(node, Leaf):
            return node.value
        if isinstance(node, Table):
            return cls._plain_table(node)
        return [cls._plain_table(entry) for entry in node.items]

    @classmethod
    def _label(cls, entry: Table) -> str:
        """Return an entry's name or id without control characters."""
        return cls._printable(entry.text("name") or entry.text("id") or "unnamed")

    @staticmethod
    def _printable(text: str) -> str:
        """Replace control characters for terminal output."""
        return "".join(
            "?" if ord(char) < 32 or 127 <= ord(char) <= 159 else char for char in text
        )

    @classmethod
    def _sources(cls, node: Node) -> set[int]:
        """Collect the index of every file that contributed to a node."""
        if isinstance(node, Leaf):
            return {node.source}
        children: list[Node] = (
            list(node.fields.values()) if isinstance(node, Table) else [*node.items]
        )
        return set[int]().union(*(cls._sources(child) for child in children))

    @classmethod
    def _marks(cls, node: Node) -> str:
        """Format a node's files as report references."""
        return "[" + ", ".join(str(index) for index in sorted(cls._sources(node))) + "]"

    @classmethod
    def _describe(cls, table: Table) -> str:
        """Show a table's first file, then the fields set by later ones."""
        first = min(cls._sources(table), default=1)
        changes = cls._changes(table, "", first)
        return "; ".join([f"[{first}]", *changes])

    @classmethod
    def _changes(cls, table: Table, prefix: str, first: int) -> list[str]:
        """List the dotted paths inside a table that later files set."""
        lines: list[str] = []
        for key, node in sorted(table.fields.items()):
            if isinstance(node, EntryList):
                children = [(cls._label(entry), entry) for entry in node.items]
            else:
                children = [(cls._printable(key), node)]
            for name, child in children:
                sources = cls._sources(child)
                if isinstance(child, Table) and len(sources) > 1:
                    lines += cls._changes(child, f"{prefix}{name}.", first)
                elif sources - {first}:
                    lines.append(f"{prefix}{name} {cls._marks(child)}")
        return lines

    def _paths(self, node: Node) -> str:
        """Name every file that contributed to a node."""
        return ", ".join(
            str(self.files[index - 1]) for index in sorted(self._sources(node))
        )
