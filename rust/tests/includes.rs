//! Layered configuration contract, shared with the Python implementation.
//!
//! Cases run through the compiled binary where the home directory matters and
//! through the public loader otherwise.
use launchline::config::{ConfigLoader, EntryConfig};
use std::{fs, path::Path, process::Command};

fn describe(entries: &[EntryConfig], prefix: &str) -> Vec<String> {
    let mut lines = Vec::new();
    for entry in entries {
        if let Some(menu) = &entry.menu {
            lines.extend(describe(
                &menu.entries,
                &format!("{prefix}{} > ", entry.name),
            ));
            continue;
        }
        let mut env: Vec<_> = entry.env.iter().map(|(k, v)| format!("{k}={v}")).collect();
        env.sort();
        let words: Vec<_> = [entry.command.clone()]
            .into_iter()
            .chain(entry.args.iter().cloned())
            .chain(env)
            .collect();
        lines.push(format!("{prefix}{}: {}", entry.name, words.join(" ")));
    }
    lines
}

fn strings(value: &serde_json::Value) -> Vec<String> {
    value
        .as_array()
        .unwrap()
        .iter()
        .map(|item| item.as_str().unwrap().to_string())
        .collect()
}

fn check_config(directory: &Path) -> (bool, String) {
    let output = Command::new(env!("CARGO_BIN_EXE_launchline"))
        .arg("--check-config")
        .arg("--config")
        .arg(directory.join("config.toml"))
        .env("HOME", directory)
        .env("USERPROFILE", directory)
        .output()
        .unwrap();
    let bytes = [output.stdout, output.stderr].concat();
    let text = String::from_utf8(bytes)
        .unwrap()
        .replace(&directory.display().to_string(), "{dir}")
        .replace('\\', "/");
    (output.status.success(), text)
}

#[test]
fn shared_includes_contract_matches_python() {
    let data: serde_json::Value =
        serde_json::from_str(include_str!("fixtures/includes-contract.json")).unwrap();
    let root = std::env::temp_dir().join(format!("launchline-includes-{}", std::process::id()));
    for case in data["cases"].as_array().unwrap() {
        let name = case["name"].as_str().unwrap();
        let directory = root.join(name);
        let files = case["files"].as_object().unwrap();
        for (file, text) in files {
            let path = directory.join(file);
            fs::create_dir_all(path.parent().unwrap()).unwrap();
            fs::write(path, text.as_str().unwrap()).unwrap();
        }
        let (success, text) = check_config(&directory);
        if let Some(error) = case.get("error") {
            assert!(!success, "{name} must be rejected: {text}");
            for part in strings(error) {
                assert!(text.contains(&part), "{name}: {part:?} missing from {text}");
            }
        } else {
            assert!(success, "{name} must be accepted: {text}");
            // The loader runs in this process, whose home is not the fixture.
            if name != "home-path" {
                let config = ConfigLoader::load(&directory.join("config.toml")).unwrap();
                assert_eq!(
                    describe(&config.entries, ""),
                    strings(&case["entries"]),
                    "{name}"
                );
            }
            if let Some(report) = case.get("report") {
                let lines: Vec<_> = text.lines().map(String::from).collect();
                assert_eq!(lines, strings(report), "{name}");
            }
        }
        for (file, text) in files {
            assert_eq!(
                fs::read_to_string(directory.join(file)).unwrap(),
                text.as_str().unwrap(),
                "{name}: {file} must never be rewritten"
            );
        }
    }
    fs::remove_dir_all(root).unwrap();
}

#[test]
fn type_errors_report_the_line_in_the_included_file() {
    let root = std::env::temp_dir().join(format!("launchline-lines-{}", std::process::id()));
    fs::create_dir_all(&root).unwrap();
    fs::write(root.join("config.toml"), "includes = ['shared.toml']\n").unwrap();
    fs::write(root.join("shared.toml"), "[settings]\ntitle = 12\n").unwrap();
    let error = ConfigLoader::load(&root.join("config.toml"))
        .unwrap_err()
        .to_string();
    fs::remove_dir_all(&root).unwrap();
    assert!(error.contains("shared.toml"), "{error}");
    assert!(error.contains("line 2"), "{error}");
}
