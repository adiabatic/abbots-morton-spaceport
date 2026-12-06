//! This crate's `Cargo.lock` against the kernel crate's: every package the two lock files both list is locked at the same versions with the same sources and checksums, so `ams-build` links the kernel and its dependencies as `ams-kernel` is built from them. The two crates keep separate locks because the kernel's lock is in the tables' stamp, so a lock change in the kernel crate is matched here by hand, which this test asks for.

use std::collections::BTreeMap;
use std::path::Path;

/// Each package a lock file lists, by name, with the version, source and checksum of each of its entries in file order; a field the entry does not give is empty.
fn packages(path: &Path) -> BTreeMap<String, Vec<[String; 3]>> {
    let text =
        std::fs::read_to_string(path).unwrap_or_else(|error| panic!("{}: {error}", path.display()));
    let mut packages: BTreeMap<String, Vec<[String; 3]>> = BTreeMap::new();
    for entry in text.split("[[package]]").skip(1) {
        let field = |key: &str| {
            entry
                .lines()
                .find_map(|line| line.strip_prefix(&format!("{key} = \"")))
                .and_then(|rest| rest.strip_suffix('"'))
                .unwrap_or_default()
                .to_owned()
        };
        let name = field("name");
        assert!(
            !name.is_empty(),
            "{}: a package with no name",
            path.display()
        );
        packages.entry(name).or_default().push([
            field("version"),
            field("source"),
            field("checksum"),
        ]);
    }
    packages
}

#[test]
fn the_packages_both_locks_list_are_locked_alike() {
    let engine = Path::new(env!("CARGO_MANIFEST_DIR"))
        .parent()
        .expect("the crate sits under engine/");
    let build = packages(&engine.join("build-rs/Cargo.lock"));
    let kernel = packages(&engine.join("kernel-rs/Cargo.lock"));
    let shared: Vec<&String> = build
        .keys()
        .filter(|name| kernel.contains_key(*name))
        .collect();
    assert!(
        shared.iter().any(|name| *name == "serde_json")
            && shared.iter().any(|name| *name == "ams-kernel"),
        "the locks share the kernel and its dependencies: {shared:?}"
    );
    for name in shared {
        assert_eq!(build[name], kernel[name], "{name}");
    }
}
