//! `ams_spec` loads the rune files, the script registry and the kern glyph file under `glyph_data/` into a resolved spec and writes it as the `ams-spec/1` dump every crate process reads, as `engine/pipeline/spec_load.py`'s `load_spec` and `engine/pipeline/kernel_io.py`'s `spec_bytes` do in Python. On the checkout's store and on every alphabet the switch narrows it to, the dump, the kern payload and the extras are byte for byte Python's, and the loader's own lint, resolution and omission issues keep Python's text, file, path and line (`tests/cases/`).
//!
//! Where the Rust loader reads a store differently from the Python one, on purpose:
//!
//! - **YAML 1.2.** A file is read by the YAML 1.2 core schema ([`yaml`]), not PyYAML's YAML 1.1: `yes`, `no`, `on` and `off` are strings, `1_000`, `1:30` and `2001-12-14` are strings, and a `<<` key is a key named `<<`, not a merge. The schema then reports a scalar of the wrong type as it reports any other.
//! - **YAML errors.** A text the parser refuses (it holds some texts to the YAML 1.2 rules PyYAML relaxes, such as a multi-line quoted scalar whose closing line is indented no deeper than its key, which PyYAML's own emitter writes) is one issue at the line the reader names, in the parser's own words. The reader refuses too, each as one issue in words of its own, a plain integer with a leading zero (`017`, which YAML 1.1 reads as octal), an integer outside the 64-bit range, a tag on any node (`!!int`), a `%` directive, a second document, a key a mapping holds twice (PyYAML keeps the last value, and the issue's path is the mapping's), a document nested past [`yaml::MAX_DEPTH`] levels, aliases that expand past [`yaml::MAX_NODES`] nodes and an alias to a collection that holds it. The load reads the other files on and stops with every issue at the end of the stage; a ligature-omission ledger the reader refuses checks no omission.
//! - **No Python errors.** On a shape the schema has not vouched for (a list as a stance's motion, an integer as an `except:`, a mapping key of a type other than the rest of a ledger record's or a glyph record's), the Python loader can raise a `TypeError` or the like; this loader reports the schema's and the lints' issues instead.
//! - **Order.** Where Python walks a set of strings (the extra keys a jsonschema `additionalProperties` subschema checks, an outgoing declaration's unused exceptions, families with equal sort keys in a suggestion), its order follows the per-process string hash; this loader keeps the document's order.
//! - **Aliases.** An alias is a copy of its anchor's value, so the rewrite of a left condition's `bitmap:` to `stance:` changes only that condition, where Python, whose aliased mappings are one object, rewrites every place the anchor is aliased.
//! - **Quoting.** A message quotes a text in Python's `repr` form, with a backslash escape for each character [`pyvalue::escaped`] names (control, whitespace other than the space, zero-width and bidirectional format, and private-use characters, a Quikscript letter among them), where Python's `repr` escapes every character Unicode does not class as printable.
//! - **Limits.** A `pad_left` wider than `lint::MAX_PAD_LEFT` columns is refused. A schema `pattern` is a [`regex`] pattern, whose `$` matches only at the end of the text.

#![forbid(unsafe_code)]

pub mod dump;
pub mod json;
pub mod kern;
pub mod lines;
pub mod lint;
pub mod load;
pub mod model;
pub mod omissions;
pub mod ordered;
pub mod pyio;
pub mod pyvalue;
pub mod raw;
pub mod resolve;
pub mod schema;
pub mod yaml;
