// A table build with a stand-in for its kernel (`tests/fixtures/table-build/kernel.sh`): a directory that holds the stand-in, the files it serves and the request, and the tables it builds. The command-line tests (`tests/table_build.rs`) and the driver's own (`src/table_build.rs`, which includes this text, so its docs are plain comments) share it, and neither uses all of it.

use std::path::{Path, PathBuf};

use serde_json::{Value, json};
use sha2::Digest as _;

const KERNEL: &str = include_str!("../fixtures/table-build/kernel.sh");
const WINDOW_COLUMNS: &str =
    "input\tleft\tlookahead1\tlookahead2\tlookahead3\tlookahead4\toutcome\n";
const SETTLEMENT_COLUMNS: &str = "input\tbacktrack\tlookahead1\tlookahead2\tlookahead3\tlookahead4\toutcome\tjoint\tprovenance\n";
/// `table.JOIN_COLUMNS` as a line.
const JOIN_COLUMNS: &str = "left\tright\tjunction\textension\n";
pub const SPEC: &str = "the spec dump, which only the kernel reads\n";

pub fn sha256(bytes: &[u8]) -> String {
    sha2::Sha256::digest(bytes)
        .iter()
        .map(|byte| format!("{byte:02x}"))
        .collect()
}

pub struct Stand {
    /// Where the stand-in and what it serves are.
    pub root: PathBuf,
    /// The build's directory.
    pub tables: PathBuf,
    /// The tables it serves, the configurations' and, given last, `every-set`'s, which the request then asks for.
    pub configs: Vec<String>,
}

impl Stand {
    /// A stand-in over `configs` in the empty directory `root`, serving one row each.
    pub fn new(root: &Path, configs: &[&str]) -> Self {
        let stand = Self {
            root: root.to_owned(),
            tables: root.join("tables"),
            configs: configs.iter().map(|config| (*config).to_owned()).collect(),
        };
        stand.write("spec.json", SPEC);
        // Where there is a `dash` it runs the stand-in: `bash`, which macOS has as `sh`, takes descriptor 255 for its script, and a run of 126 parts hands that one over as a pipe.
        let shell = ["/bin/dash", "/bin/sh"]
            .into_iter()
            .find(|shell| Path::new(shell).exists())
            .expect("a shell");
        stand.write(
            "kernel.sh",
            &KERNEL.replacen("#!/bin/sh", &format!("#!{shell}"), 1),
        );
        std::fs::create_dir(root.join("claims")).expect("makeable");
        let mut mode = std::fs::metadata(root.join("kernel.sh"))
            .expect("written")
            .permissions();
        std::os::unix::fs::PermissionsExt::set_mode(&mut mode, 0o755);
        std::fs::set_permissions(root.join("kernel.sh"), mode).expect("runnable");
        stand.serve("stamp-1", &["qsPea\t-\t-\t-\t-\t-\tqsPea\n"], &[]);
        stand
    }

    /// The configurations a request names, and whether it asks for `every-set` as well.
    pub fn asked(&self) -> (&[String], bool) {
        match self.configs.split_last() {
            Some((last, configs)) if last == "every-set" => (configs, true),
            _ => (&self.configs, false),
        }
    }

    pub fn path(&self, name: &str) -> String {
        self.root.join(name).to_str().expect("Unicode").to_owned()
    }

    pub fn write(&self, name: &str, text: &str) {
        std::fs::write(self.root.join(name), text).expect("writable");
    }

    /// Runs `script` in the stand-in's shell at `point`.
    pub fn at(&self, point: &str, script: &str) {
        self.write(&format!("at.{point}"), script);
    }

    pub fn head_line(&self, config: &str, stamp: &str) -> String {
        let line = json!({
            "config": config, "inputs": stamp, "cells": [], "certificates": [["qsPea"]], "rules": [["qsPea", null, null, null, null, null, "qsPea", [], false]],
            "identity_guard_rules": 0, "cited_provenance": [], "deep_classes": [],
        });
        format!("# ams-windows/3\t{line}\n")
    }

    /// Serves payloads stamped `stamp`: a base of `rows`, and a segment of `moved`.
    pub fn serve(&self, stamp: &str, rows: &[&str], moved: &[&str]) {
        for config in &self.configs {
            let head = self.head_line(config, stamp);
            self.write(
                &format!("{config}.base"),
                &format!("{head}{WINDOW_COLUMNS}{}", rows.concat()),
            );
            self.write(
                &format!("{config}.segment"),
                &format!("{head}{}", moved.concat()),
            );
            self.write(
                &format!("{config}.settlement"),
                &format!("# settlement table, config {config}\n{SETTLEMENT_COLUMNS}qsPea\t-\t-\t-\t-\t-\tqsPea\t-\t\n"),
            );
            self.write(
                &format!("{config}.joins"),
                &format!("# join table, config {config}\n{JOIN_COLUMNS}"),
            );
            self.write(
                &format!("{config}.digest"),
                &sha256(format!("{config}{rows:?}").as_bytes()),
            );
        }
    }

    /// The build's key, as `run_build.table_reuse_lines` gives it.
    pub fn lines(&self) -> Value {
        json!({
            "format": "ams-table-reuse/1",
            "spec": sha256(&std::fs::read(self.root.join("spec.json")).expect("there")),
            "binary": sha256(&std::fs::read(self.root.join("kernel.sh")).expect("there")),
            "structure": "5".repeat(64),
            "driver": "d".repeat(64),
            "configs": self.asked().0.join(","),
            "modes": "",
        })
    }

    /// The request of a stamped build with a key, stamped `stamp`.
    pub fn request(&self, stamp: &str) -> Value {
        let (configs, every_set) = self.asked();
        let mut request = json!({
            "format": "ams-table-build-request/1",
            "kernel": self.path("kernel.sh"),
            "relink_lock": self.path("relink.lock"),
            "spec": self.path("spec.json"),
            "directory": self.tables.to_str().expect("Unicode"),
            "claims": self.path("claims"),
            "configs": configs,
            "settlement_configs": configs,
            "inputs": stamp,
            "threads": 2,
            "scratch_beside_default": 0,
            "modes": [],
            "seconds": {"kernel": 60, "relink": 10, "grace": 20},
            "record": {"structure": "5".repeat(64), "code": "c0de", "width": 2, "runes": 7},
            "reuse": {"force": false, "lines": self.lines()},
        });
        if every_set {
            request["every_set"] = json!(true);
        }
        request
    }

    /// Every file in the build's directory by name, with its bytes.
    pub fn files(&self) -> std::collections::BTreeMap<String, Vec<u8>> {
        let Ok(entries) = std::fs::read_dir(&self.tables) else {
            return std::collections::BTreeMap::new();
        };
        entries
            .map(|entry| {
                let entry = entry.expect("lists");
                let name = entry.file_name().into_string().expect("Unicode");
                (name, std::fs::read(entry.path()).unwrap_or_default())
            })
            .collect()
    }

    /// The text a gzip file of the build's directory unpacks to.
    pub fn unpacked(&self, name: &str) -> String {
        let member = std::fs::read(self.tables.join(name)).expect("there");
        let mut at = 10;
        if member[3] & 8 != 0 {
            at += member[at..]
                .iter()
                .position(|byte| *byte == 0)
                .expect("a name's end")
                + 1;
        }
        let bytes = miniz_oxide::inflate::decompress_to_vec(&member[at..member.len() - 8])
            .expect("a gzip member");
        String::from_utf8(bytes).expect("UTF-8")
    }

    /// The document of a configuration's windows head.
    pub fn head(&self, config: &str) -> Value {
        let path = self.tables.join(format!("windows-{config}.tsv.gz.head"));
        serde_json::from_slice(&std::fs::read(path).expect("a head")).expect("JSON")
    }

    /// The stamp each configuration's windows head records, `None` where there is no head.
    pub fn stamps(&self) -> Vec<Option<String>> {
        self.configs
            .iter()
            .map(|config| {
                let path = self.tables.join(format!("windows-{config}.tsv.gz.head"));
                let head: Value = serde_json::from_slice(&std::fs::read(path).ok()?).expect("JSON");
                Some(
                    head["stamps"]["inputs"]
                        .as_str()
                        .expect("a stamp")
                        .to_owned(),
                )
            })
            .collect()
    }

    /// Whether the last stand-in to start is still a process, a zombie included.
    pub fn alive(&self) -> bool {
        let Ok(pid) = std::fs::read_to_string(self.root.join("pid")) else {
            return false;
        };
        std::process::Command::new("kill")
            .args(["-0", pid.trim()])
            .stderr(std::process::Stdio::null())
            .status()
            .expect("kill runs")
            .success()
    }
}

/// Whether this process was started ignoring the signal, as `nohup` and a shell's background job start one, which every process it starts then does.
pub fn ignored(name: &str) -> bool {
    std::process::Command::new("sh")
        .args(["-c", &format!("kill -{name} $$; exit 0")])
        .status()
        .expect("runs")
        .success()
}
