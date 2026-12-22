//! The request of `ams-build run` ([`parse`]), which [`crate::run_build`] describes: the requests of the four subcommands the run does the work of, each parsed and held to its form by that subcommand's own parser, and then held to one another, so that no two parts of a run work on different kernels, sources, tables or files.

use std::path::Path;
use std::time::Duration;

use serde_json::Value;

use super::OUTPUTS;
use crate::markers::EVERY_SET;
use crate::settle::Modes;
use crate::table_build::request::{Build, document, object, seconds};
use crate::tables::TablePaths;
use crate::{after_tables, outgoing, table_build, table_gates};

pub const FORMAT: &str = "ams-run-build-request/1";
const FIELDS: &[&str] = &[
    "format",
    "outgoing",
    "tables",
    "gates",
    "after_tables",
    "seconds",
];

/// One parsed request.
pub struct Request {
    pub outgoing: Option<outgoing::Request>,
    pub tables: Build,
    pub gates: table_gates::request::Request,
    pub after: after_tables::Request,
    /// How the glyph chain's inventory settles: the flags the kernels are given.
    pub modes: Modes,
    /// How long the glyph chain may take once every head is committed.
    pub chain: Duration,
}

/// Parses one request.
pub fn parse(input: &[u8]) -> Result<Request, String> {
    let top = document(input, FORMAT, FIELDS)?;
    let section = |field: &str| top[field].to_string();
    let within = |field: &'static str| move |error: String| format!("{field}: {error}");
    let outgoing = match &top["outgoing"] {
        Value::Null => None,
        asked => Some(outgoing::parse(asked.to_string().as_bytes()).map_err(within("outgoing"))?),
    };
    let tables = table_build::request::parse_build(section("tables").as_bytes())
        .map_err(within("tables"))?;
    let gates =
        table_gates::request::parse(section("gates").as_bytes()).map_err(within("gates"))?;
    let after =
        after_tables::parse_handing(&section("after_tables")).map_err(within("after_tables"))?;
    let limits = object(&top["seconds"], "seconds", &["chain"])?;
    let chain = seconds(&limits["chain"], "seconds.chain")?;
    let modes = Modes {
        simulated_prospect: !gates
            .modes
            .iter()
            .any(|mode| mode == "--candidacy-prospect"),
        follower_prefer_slots: !gates
            .modes
            .iter()
            .any(|mode| mode == "--follower-prefer-slots-off"),
    };
    let request = Request {
        outgoing,
        tables,
        gates,
        after,
        modes,
        chain,
    };
    request.agrees()?;
    request.outputs_are_the_build_s()?;
    Ok(request)
}

impl Request {
    /// Holds what two sections both say to be one thing.
    fn agrees(&self) -> Result<(), String> {
        let (tables, gates, chain) = (&self.tables, &self.gates, &self.after.chain);
        let Some(inputs) = &tables.inputs else {
            return Err("tables.inputs is null, and the gates and the glyph chain read the heads by their stamp".to_owned());
        };
        if gates.shipped.is_some() {
            return Err(
                "gates.shipped names a path, where the run hands the shipped order over itself"
                    .to_owned(),
            );
        }
        // The kernel's own modes hold one that settles nothing, which the other sections leave out.
        let settling: Vec<&str> = tables
            .modes
            .iter()
            .map(String::as_str)
            .filter(|mode| *mode != "--deep-classes-off")
            .collect();
        let spelled = |modes: &[String]| modes.join(" ");
        let limits = |relink: Duration, grace: Duration| format!("{relink:?} and {grace:?}");
        let listed = |configs: &[String]| configs.join(",");
        let mut said = vec![
            ("gates", "kernel", gates.kernel.clone(), &tables.kernel),
            (
                "gates",
                "relink_lock",
                gates.relink_lock.clone(),
                &tables.relink_lock,
            ),
            ("gates", "spec", gates.spec.clone(), &tables.spec),
            (
                "gates",
                "directory",
                gates.directory.clone(),
                &tables.directory,
            ),
            ("gates", "inputs", gates.inputs.clone(), inputs),
            ("after_tables", "chain.inputs", chain.inputs.clone(), inputs),
        ];
        let configs = listed(&tables.configs);
        let settlement = listed(&tables.settlement_configs);
        said.push(("gates", "configs", listed(&gates.configs), &configs));
        said.push(("tables", "settlement_configs", settlement, &configs));
        let modes = settling.join(" ");
        said.push(("gates", "modes", spelled(&gates.modes), &modes));
        let waits = limits(tables.limits.relink, tables.limits.grace);
        let gates_waits = limits(gates.seconds.relink, gates.seconds.grace);
        said.push((
            "gates",
            "seconds.relink and seconds.grace",
            gates_waits,
            &waits,
        ));
        if let Some(outgoing) = &self.outgoing {
            let own = outgoing.limits;
            said.extend([
                (
                    "outgoing",
                    "kernel",
                    outgoing.kernel.clone(),
                    &tables.kernel,
                ),
                (
                    "outgoing",
                    "relink_lock",
                    outgoing.relink_lock.clone(),
                    &tables.relink_lock,
                ),
                ("outgoing", "spec", outgoing.spec.clone(), &tables.spec),
                ("outgoing", "modes", spelled(&outgoing.modes), &modes),
                (
                    "outgoing",
                    "seconds.relink and seconds.grace",
                    limits(own.relink, own.grace),
                    &waits,
                ),
            ]);
        }
        for (section, field, value, held) in said {
            if value != *held {
                return Err(format!(
                    "{section}.{field} is {value:?}, where the table build's is {held:?}"
                ));
            }
        }
        if let Some(asked) = &self.outgoing {
            let mut unchecked = tables.configs.iter();
            if let Some(config) = unchecked.find(|config| !asked.configs.contains(config)) {
                return Err(format!(
                    "outgoing.configs leaves out {config}, a configuration the run builds tables for"
                ));
            }
        }
        let every_set = tables.every_set();
        for (field, asked) in [
            ("gates.every_set", gates.every_set()),
            (
                "after_tables.chain.emit.ships",
                chain.emit.as_ref().is_some_and(|emit| emit.every_set),
            ),
        ] {
            if asked != every_set {
                let asks = |asks: bool| if asks { "asks" } else { "does not ask" };
                return Err(format!(
                    "{field} {} for the table {EVERY_SET}, where the table build {} for it",
                    asks(asked),
                    asks(every_set)
                ));
            }
        }
        let directory = Path::new(&tables.directory);
        let paths: Vec<TablePaths> = tables
            .tables
            .iter()
            .map(|config| table_gates::table_paths(directory, config))
            .collect();
        if chain.tables != paths {
            return Err(format!(
                "after_tables.chain.tables names other tables than the ones the run builds, {}'s in {} in that order",
                tables.tables.join(", "),
                tables.directory
            ));
        }
        Ok(())
    }

    /// Holds the glyph chain's section to a build's files: it names every one of [`OUTPUTS`], each at its own name in the directory. One left null would not be written, and an earlier build's would stand beside this one's font.
    fn outputs_are_the_build_s(&self) -> Result<(), String> {
        let after = &self.after;
        let compile = after.chain.compile.as_ref();
        let emitted = after.chain.emit.as_ref();
        let emitted = |name: &str| {
            let mut outputs = emitted.iter().flat_map(|emit| emit.outputs.iter());
            outputs.find_map(|(field, path)| path.as_deref().filter(|_| *field == name))
        };
        let mut unnamed = after.chain.emit.iter().flat_map(|emit| emit.outputs.iter());
        if let Some((field, Some(path))) =
            unnamed.find(|(field, path)| *field != "behavior_classes" && path.is_some())
        {
            return Err(format!(
                "after_tables.chain.emit.outputs.{field} names {path}, which no build writes"
            ));
        }
        let [
            behavior,
            regular,
            bold,
            fea,
            tsv,
            readback,
            classes,
            facts,
            summary,
            leftover,
            inventory,
        ] = OUTPUTS;
        let outputs = &after.outputs;
        let named = [
            (behavior, emitted("behavior_classes")),
            (regular, compile.map(|held| held.regular.as_str())),
            (bold, compile.and_then(|held| held.bold.as_deref())),
            (fea, compile.and_then(|held| held.fea.as_deref())),
            (tsv, Some(outputs.kern_tsv.as_str())),
            (readback, Some(outputs.readback_summary.as_str())),
            (classes, Some(outputs.kern_classes.as_str())),
            (facts, Some(outputs.glyph_facts.as_str())),
            (summary, Some(outputs.pipeline_summary.as_str())),
            (leftover, after.leftover.as_deref()),
            (
                inventory,
                after.inventory.as_ref().map(|held| held.target.as_str()),
            ),
        ];
        for (name, path) in named {
            let own = Path::new(&self.tables.directory).join(name);
            match path {
                Some(path) if Path::new(path) == own => {}
                Some(path) => {
                    return Err(format!(
                        "after_tables names {path}, where a build's {name} is {}",
                        own.display()
                    ));
                }
                None => {
                    return Err(format!(
                        "after_tables names no path for a build's {name}, which is {}",
                        own.display()
                    ));
                }
            }
        }
        Ok(())
    }

    /// Every path the run reads or the caller holds but the tables, each with what names it, the request's at `request_name` and the counts file among them.
    pub fn reads(&self, request_name: &str) -> Vec<(&'static str, String)> {
        let tables = &self.tables;
        let mut read = vec![
            ("the request", request_name.to_owned()),
            ("spec", tables.spec.clone()),
            ("kernel", tables.kernel.clone()),
            ("relink_lock", tables.relink_lock.clone()),
            ("claims", tables.claims.clone()),
        ];
        read.extend(table_build::counts_file().map(|(path, _)| ("the counts file", path)));
        read.extend(
            self.outgoing
                .iter()
                .map(|asked| ("outgoing.runes", asked.runes.clone())),
        );
        if let Some(compile) = &self.after.chain.compile {
            let files = compile.glyph_files.iter().flatten();
            read.extend(files.map(|path| ("a glyph file", path.clone())));
            read.push(("glyph_names", compile.glyph_names.clone()));
        }
        if let Some(inventory) = &self.after.inventory {
            let pages = inventory.pages.iter();
            read.extend(pages.map(|(_, path)| ("an inventory page", path.clone())));
            read.push(("inventory.glyph_names", inventory.glyph_names.clone()));
        }
        read
    }
}
