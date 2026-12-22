//! The `ams-kernel` library: every module the binary is built from. `main.rs` describes what the binary does and which Python modules define its interface.
//!
//! `parse::parse_spec` reads an `ams-spec/1` dump into the interned model, and `emit` writes the model back out in canonical form. Outside tests, `parse`, `kern_input` and `outgoing_request` hold the crate's only `serde_json::Value`s, and each drops its value before it returns its model: `parse_spec` the spec's, `kern_input::parse_request` the kern request's, `kern_input::parse_settle_answers` a canned-answer document's, `outgoing_request::parse_request` the ligature outgoing request's, `outgoing_request::parse_answers` its canned-answer document's and `outgoing_request::case_outcome` one canned refusal's. `emit` and `kern_input::emit_request` therefore have only the model to write from, so a byte-identical `spec-echo` or `kern-echo` shows the parse lost nothing.

#![forbid(unsafe_code)]

pub mod artifacts;
pub mod cases;
pub mod certificate;
pub mod crossconfig;
pub mod deep_slots;
pub mod emit;
pub mod engine;
pub mod error;
pub mod every_set;
pub mod fanout;
pub mod fiber;
pub mod fixpoint;
pub mod fold;
pub mod guard;
pub mod hash;
pub mod index;
pub mod kern_breaks;
pub mod kern_document;
pub mod kern_input;
pub mod kern_ladder;
pub mod kern_pairs;
pub mod kern_records;
pub mod kern_sides;
pub mod ligature_outgoing;
pub mod liveness;
pub mod memo;
pub mod model;
pub mod options;
pub mod outgoing_request;
pub mod parse;
pub mod replay;
pub mod row_merge;
pub mod rulefold;
pub(crate) mod sha256;
pub mod shipped_order;
pub mod specificity;
pub mod stream;
pub mod texts;
pub mod token;
pub(crate) mod trace_table;
pub mod types;
pub mod walk;
pub mod witness;

/// The value of every dump's `format` key. `parse::parse_spec` rejects a dump with any other value, as `kernel_io.spec_of` does.
pub const SPEC_FORMAT: &str = "ams-spec/1";
