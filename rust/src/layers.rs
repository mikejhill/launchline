//! Configuration layering: read `includes` and merge files into one tree.
//!
//! Files are applied lowest priority first, each at most once, and every value
//! keeps the index of the file it came from. Nothing is written back. The
//! merged tree is validated by [`crate::config::ConfigLoader`].

use std::collections::{BTreeMap, BTreeSet, HashSet};
use std::fs;
use std::io::ErrorKind;
use std::path::{Path, PathBuf};

use toml::Value;

use crate::error::LaunchLineError;
use crate::util::expand_tilde;

type Fields = BTreeMap<String, Node>;
type Result<T> = std::result::Result<T, LaunchLineError>;

/// A configuration value annotated with the files that set it.
#[derive(Debug, Clone)]
enum Node {
    /// A scalar, array or empty table, and the file that set it.
    Leaf(Value, usize),
    /// A TOML table, merged key by key.
    Table(Fields),
    /// An `entries` array, merged entry by entry.
    Entries(Vec<Fields>),
}

/// One configuration file combined with everything it includes.
#[derive(Debug, Default)]
pub struct LayeredConfig {
    /// Files in the order they were applied, lowest priority first.
    pub files: Vec<PathBuf>,
    /// Source text of the active file, the last one applied.
    pub text: String,
    /// Whether hidden entries were removed, so `text` holds unused values.
    pub trimmed: bool,
    root: Fields,
    hidden: Vec<String>,
}

/// Longest allowed chain of files, counting the active one.
const MAX_DEPTH: usize = 16;

fn fail<T>(message: String) -> Result<T> {
    Err(LaunchLineError::Configuration(message))
}

impl LayeredConfig {
    /// Read `path` and its includes, then merge them.
    pub fn read(path: &Path) -> Result<Self> {
        let mut layers = Self::default();
        layers.read_file(path, None, &mut Vec::new(), &mut HashSet::new())?;
        let mut root = std::mem::take(&mut layers.root);
        layers.drop_hidden(&mut root, true)?;
        layers.root = root;
        Ok(layers)
    }

    /// Return the merged configuration as ordinary TOML values.
    pub fn plain(&self) -> Value {
        plain_table(&self.root)
    }

    /// Describe which file each setting and root entry came from. Empty for a
    /// single-file configuration.
    pub fn report(&self) -> String {
        if self.files.len() == 1 {
            return String::new();
        }
        let mut lines = vec!["Files, later ones override earlier ones:".to_string()];
        for (index, path) in self.files.iter().enumerate() {
            lines.push(format!("  [{}] {}", index + 1, path.display()));
        }
        if let Some(Node::Table(settings)) = self.root.get("settings")
            && !settings.is_empty()
        {
            lines.push("Settings:".into());
            for (key, node) in settings {
                lines.push(format!("  {key} {}", marks(&sources(node))));
            }
        }
        if let Some(Node::Table(provider)) = self.root.get("provider") {
            lines.push(format!("Provider: {}", describe(provider)));
        }
        if let Some(Node::Entries(entries)) = self.root.get("entries")
            && !entries.is_empty()
        {
            lines.push("Entries:".into());
            for (index, entry) in entries.iter().enumerate() {
                lines.push(format!(
                    "  {}. {} {}",
                    index + 1,
                    label(entry),
                    describe(entry)
                ));
            }
        }
        if !self.hidden.is_empty() {
            lines.push("Hidden:".into());
            lines.extend(self.hidden.iter().map(|text| format!("  {text}")));
        }
        lines.join("\n")
    }

    /// Split the configuration into parts that can be validated alone, each
    /// with a description of the files it came from.
    pub fn fragments(&self) -> Vec<(Value, String)> {
        let single = |key: &str, value: Value| {
            let mut table = toml::Table::from_iter([(key.to_string(), value)]);
            if key == "settings" {
                let entry = toml::Table::from_iter([
                    ("name".to_string(), Value::from("x")),
                    ("command".to_string(), Value::from("x")),
                ]);
                table.insert("entries".into(), Value::Array(vec![entry.into()]));
            }
            Value::Table(table)
        };
        let mut parts = Vec::new();
        for (key, node) in &self.root {
            match (key.as_str(), node) {
                ("settings", Node::Table(settings)) => {
                    for (name, value) in settings {
                        let setting = toml::Table::from_iter([(name.clone(), plain(value))]);
                        parts.push((
                            single(key, setting.into()),
                            format!("'{name}' in {}", self.paths(&sources(value))),
                        ));
                    }
                }
                ("entries", Node::Entries(entries)) => {
                    for entry in entries {
                        parts.push((
                            single(key, Value::Array(vec![plain_table(entry)])),
                            format!(
                                "entry '{}' in {}",
                                label(entry),
                                self.paths(&table_sources(entry))
                            ),
                        ));
                    }
                }
                ("settings" | "entries" | "provider", _) => parts.push((
                    single(key, plain(node)),
                    format!("{key} in {}", self.paths(&sources(node))),
                )),
                _ => {}
            }
        }
        parts
    }

    // -- Reading -----------------------------------------------------------

    fn read_file(
        &mut self,
        path: &Path,
        parent: Option<&Path>,
        active: &mut Vec<PathBuf>,
        done: &mut HashSet<PathBuf>,
    ) -> Result<()> {
        let unreadable = |error: std::io::Error| {
            LaunchLineError::Configuration(match parent {
                Some(parent) if error.kind() == ErrorKind::NotFound => format!(
                    "Included file not found: {} (included by {})",
                    path.display(),
                    parent.display()
                ),
                _ => format!("Cannot read {}: {error}", path.display()),
            })
        };
        let identity = fs::canonicalize(path).map_err(unreadable)?;
        if let Some(start) = active.iter().position(|item| *item == identity) {
            let chain: Vec<_> = active[start..]
                .iter()
                .chain([&identity])
                .map(|item| readable(item))
                .collect();
            return fail(format!("Include loop: {}", chain.join(" -> ")));
        }
        if done.contains(&identity) {
            return Ok(());
        }
        if active.len() >= MAX_DEPTH {
            return fail(format!(
                "Includes may be nested at most {MAX_DEPTH} files deep; {} is deeper.",
                path.display()
            ));
        }
        let text = fs::read_to_string(path).map_err(unreadable)?;
        let mut raw: toml::Table = toml::from_str(&text).map_err(|error| {
            LaunchLineError::Configuration(format!("Invalid TOML in {}: {error}", path.display()))
        })?;

        let includes = raw.remove("includes");
        reject_misplaced(&raw, path)?;
        active.push(identity.clone());
        for item in include_paths(includes, path)? {
            let target = path
                .parent()
                .unwrap_or(Path::new(""))
                .join(expand_tilde(Path::new(&item)));
            // Rebuilding from components gives one separator style on Windows.
            let target: PathBuf = target.components().collect();
            self.read_file(&target, Some(path), active, done)?;
        }
        active.pop();
        done.insert(identity);
        self.files.push(path.to_path_buf());
        self.text = text;
        merge_table(&mut self.root, parse_table(raw, self.files.len()), path)
    }

    // -- Hidden entries ----------------------------------------------------

    /// Remove hidden entries once every file has been applied.
    fn drop_hidden(&mut self, menu: &mut Fields, top: bool) -> Result<()> {
        let Some(Node::Entries(entries)) = menu.get_mut("entries") else {
            return Ok(());
        };
        let mut visible = Vec::with_capacity(entries.len());
        for mut entry in std::mem::take(entries) {
            let hidden = entry.remove("hidden");
            if let Some(Node::Table(child)) = entry.get_mut("menu") {
                self.drop_hidden(child, false)?;
            }
            let Some(node) = hidden else {
                visible.push(entry);
                continue;
            };
            let Node::Leaf(Value::Boolean(hide), _) = node else {
                return fail(format!(
                    "Entry '{}': 'hidden' must be a bool in {}.",
                    label(&entry),
                    self.paths(&sources(&node))
                ));
            };
            if !hide {
                visible.push(entry);
                continue;
            }
            if !entry.contains_key("command") && !entry.contains_key("menu") {
                return fail(format!(
                    "Hidden entry '{}' in {} matches no included entry.",
                    label(&entry),
                    self.paths(&sources(&node))
                ));
            }
            self.trimmed = true;
            if top {
                self.hidden
                    .push(format!("{} {}", label(&entry), marks(&sources(&node))));
            }
        }
        *entries = visible;
        Ok(())
    }

    /// Name every file in a set of sources.
    fn paths(&self, sources: &BTreeSet<usize>) -> String {
        let names: Vec<_> = sources
            .iter()
            .map(|index| self.files[index - 1].display().to_string())
            .collect();
        names.join(", ")
    }
}

/// Show a canonical path without the Windows verbatim prefix.
fn readable(path: &Path) -> String {
    let text = path.display().to_string();
    match text.strip_prefix(r"\\?\") {
        Some(rest) if !rest.starts_with("UNC") => rest.to_string(),
        _ => text,
    }
}

fn include_paths(value: Option<Value>, path: &Path) -> Result<Vec<String>> {
    let items = match value {
        None => Some(Vec::new()),
        Some(Value::Array(items)) => items
            .into_iter()
            .map(|item| match item {
                Value::String(text) if !text.is_empty() && !text.contains('\0') => Some(text),
                _ => None,
            })
            .collect(),
        Some(_) => None,
    };
    match items {
        Some(items) => Ok(items),
        None => fail(format!(
            "'includes' must be a list of paths in {}.",
            path.display()
        )),
    }
}

/// Reject `includes` captured by a table header above it.
fn reject_misplaced(table: &toml::Table, path: &Path) -> Result<()> {
    for (key, value) in table {
        if key == "env" {
            continue;
        }
        let children = match value {
            Value::Array(items) => items.as_slice(),
            other => std::slice::from_ref(other),
        };
        for child in children.iter().filter_map(Value::as_table) {
            if child.contains_key("includes") {
                return fail(format!(
                    "'includes' must be at the top of {}, before the first [table].",
                    path.display()
                ));
            }
            reject_misplaced(child, path)?;
        }
    }
    Ok(())
}

/// Annotate every value in a file with that file's index.
fn parse_table(raw: toml::Table, source: usize) -> Fields {
    raw.into_iter()
        .map(|(key, value)| {
            let node = parse(&key, value, source);
            (key, node)
        })
        .collect()
}

/// Annotate one value; malformed shapes stay leaves for validation.
fn parse(key: &str, value: Value, source: usize) -> Node {
    match value {
        Value::Table(table) if !table.is_empty() => Node::Table(parse_table(table, source)),
        Value::Array(items) if key == "entries" && items.iter().all(Value::is_table) => {
            Node::Entries(
                items
                    .into_iter()
                    .filter_map(|item| match item {
                        Value::Table(table) => Some(parse_table(table, source)),
                        _ => None,
                    })
                    .collect(),
            )
        }
        other => Node::Leaf(other, source),
    }
}

// -- Merging ---------------------------------------------------------------

/// Apply `new` over `base` in place.
fn merge_table(base: &mut Fields, new: Fields, path: &Path) -> Result<()> {
    for (key, node) in new {
        let old = base.remove(&key);
        let merged = match (old, node) {
            (old, Node::Table(fields)) => {
                let mut target = match old {
                    Some(Node::Table(existing)) => existing,
                    _ => Fields::new(),
                };
                merge_table(&mut target, fields, path)?;
                Node::Table(target)
            }
            (old, Node::Entries(entries)) => {
                let existing = match old {
                    Some(Node::Entries(existing)) => existing,
                    _ => Vec::new(),
                };
                Node::Entries(merge_entries(existing, entries, path)?)
            }
            (Some(Node::Table(existing)), Node::Leaf(Value::Table(_), _)) => Node::Table(existing),
            (Some(Node::Leaf(existing, source)), Node::Leaf(value, _)) if existing == value => {
                Node::Leaf(existing, source)
            }
            (_, node) => node,
        };
        base.insert(key, merged);
    }
    Ok(())
}

/// Override matching entries in place and add the rest in file order.
fn merge_entries(mut slots: Vec<Fields>, new: Vec<Fields>, path: &Path) -> Result<Vec<Fields>> {
    let mut order: Vec<usize> = (0..slots.len()).collect();
    let known: Vec<(String, String)> = slots
        .iter()
        .map(|entry| (text(entry, "id").into(), text(entry, "name").into()))
        .collect();
    let mut claimed = HashSet::new();
    for mut item in new {
        let name = label(&item);
        let anchor = take_anchor(&mut item, path)?;
        let slot = match match_entry(&known, &item, path)? {
            Some(slot) => slot,
            None => {
                slots.push(Fields::new());
                order.push(slots.len() - 1);
                slots.len() - 1
            }
        };
        if !claimed.insert(slot) {
            return fail(format!(
                "Two entries override the same included entry '{name}' in {}.",
                path.display()
            ));
        }
        merge_table(&mut slots[slot], item, path)?;
        if let Some((key, reference)) = anchor {
            order.retain(|index| *index != slot);
            let others: Vec<_> = order.iter().map(|index| &slots[*index]).collect();
            let position = locate(&others, &reference, key, &name, path)?;
            order.insert(position + usize::from(key == "after"), slot);
        }
    }
    Ok(order
        .into_iter()
        .map(|index| std::mem::take(&mut slots[index]))
        .collect())
}

/// Remove and return an entry's `before` or `after` placement.
fn take_anchor(entry: &mut Fields, path: &Path) -> Result<Option<(&'static str, String)>> {
    let (key, node) = match (entry.remove("before"), entry.remove("after")) {
        (None, None) => return Ok(None),
        (Some(_), Some(_)) => {
            return fail(format!(
                "Entry '{}' must set 'before' or 'after', not both, in {}.",
                label(entry),
                path.display()
            ));
        }
        (Some(node), None) => ("before", node),
        (None, Some(node)) => ("after", node),
    };
    match node {
        Node::Leaf(Value::String(reference), _) => Ok(Some((key, reference))),
        _ => fail(format!(
            "Entry '{}': '{key}' must be an entry id or name in {}.",
            label(entry),
            path.display()
        )),
    }
}

/// Find the included entry that `entry` overrides, by id then name.
fn match_entry(known: &[(String, String)], entry: &Fields, path: &Path) -> Result<Option<usize>> {
    let (id, name) = (text(entry, "id"), text(entry, "name"));
    let same_id = !id.is_empty() && known.iter().any(|(known_id, _)| known_id == id);
    let mut matches = known
        .iter()
        .enumerate()
        .filter(|(_, (known_id, known_name))| {
            if same_id {
                known_id == id
            } else {
                !name.is_empty() && known_name == name && (id.is_empty() || known_id.is_empty())
            }
        });
    let first = matches.next().map(|(index, _)| index);
    if matches.next().is_some() {
        return fail(format!(
            "Entry '{}' in {} matches more than one included entry; give them unique ids.",
            label(entry),
            path.display()
        ));
    }
    Ok(first)
}

/// Resolve a placement reference by id, then by name.
fn locate(
    entries: &[&Fields],
    reference: &str,
    key: &str,
    label: &str,
    path: &Path,
) -> Result<usize> {
    for attribute in ["id", "name"] {
        let mut matches = entries
            .iter()
            .enumerate()
            .filter(|(_, entry)| !reference.is_empty() && text(entry, attribute) == reference);
        if let Some((index, _)) = matches.next() {
            if matches.next().is_some() {
                return fail(format!(
                    "Entry '{label}' in {}: {key} = '{reference}' matches more than one entry.",
                    path.display()
                ));
            }
            return Ok(index);
        }
    }
    fail(format!(
        "Entry '{label}' in {}: {key} = '{reference}' matches no included entry and no entry above it.",
        path.display()
    ))
}

// -- Plain values and provenance -------------------------------------------

fn plain_table(table: &Fields) -> Value {
    Value::Table(
        table
            .iter()
            .map(|(key, node)| (key.clone(), plain(node)))
            .collect(),
    )
}

fn plain(node: &Node) -> Value {
    match node {
        Node::Leaf(value, _) => value.clone(),
        Node::Table(table) => plain_table(table),
        Node::Entries(entries) => Value::Array(entries.iter().map(plain_table).collect()),
    }
}

/// Return a string field, or an empty string when absent or mistyped.
fn text<'a>(entry: &'a Fields, key: &str) -> &'a str {
    match entry.get(key) {
        Some(Node::Leaf(Value::String(value), _)) => value,
        _ => "",
    }
}

/// Return an entry's name or id without control characters.
fn label(entry: &Fields) -> String {
    let value = [text(entry, "name"), text(entry, "id"), "unnamed"]
        .into_iter()
        .find(|value| !value.is_empty())
        .unwrap_or_default();
    printable(value)
}

/// Replace control characters for terminal output.
fn printable(text: &str) -> String {
    text.replace(char::is_control, "?")
}

fn table_sources(table: &Fields) -> BTreeSet<usize> {
    table.values().flat_map(sources).collect()
}

/// Collect the index of every file that contributed to a node.
fn sources(node: &Node) -> BTreeSet<usize> {
    match node {
        Node::Leaf(_, source) => BTreeSet::from([*source]),
        Node::Table(table) => table_sources(table),
        Node::Entries(entries) => entries.iter().flat_map(table_sources).collect(),
    }
}

/// Format a set of files as report references.
fn marks(sources: &BTreeSet<usize>) -> String {
    let indexes: Vec<_> = sources.iter().map(usize::to_string).collect();
    format!("[{}]", indexes.join(", "))
}

/// Show a table's first file, then the fields set by later ones.
fn describe(table: &Fields) -> String {
    let first = table_sources(table).first().copied().unwrap_or(1);
    let mut parts = vec![format!("[{first}]")];
    add_changes(table, "", first, &mut parts);
    parts.join("; ")
}

/// List the dotted paths inside a table that later files set.
fn add_changes(table: &Fields, prefix: &str, first: usize, parts: &mut Vec<String>) {
    for (key, node) in table {
        match node {
            Node::Entries(entries) => {
                for entry in entries {
                    add_change(&label(entry), Some(entry), node, prefix, first, parts);
                }
            }
            Node::Table(fields) => {
                add_change(&printable(key), Some(fields), node, prefix, first, parts);
            }
            Node::Leaf(..) => add_change(&printable(key), None, node, prefix, first, parts),
        }
    }
}

fn add_change(
    name: &str,
    fields: Option<&Fields>,
    node: &Node,
    prefix: &str,
    first: usize,
    parts: &mut Vec<String>,
) {
    let sources = fields.map_or_else(|| sources(node), table_sources);
    match fields {
        Some(fields) if sources.len() > 1 => {
            add_changes(fields, &format!("{prefix}{name}."), first, parts);
        }
        _ if sources.iter().any(|source| *source != first) => {
            parts.push(format!("{prefix}{name} {}", marks(&sources)));
        }
        _ => {}
    }
}
