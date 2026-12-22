"""The kern inventory, `kern-inventory.json`: what the review app's kerning view (`#view=kern`) draws. The view shapes nothing, since the browser's shaping cannot serve it: a span or a margin inside a run breaks the contextual substitutions, and the browser cannot say which glyphs it drew. It draws each witness as squares at the pen positions the inventory gives, and a kern value is a whole-pixel shift of everything after its junction, which the view applies itself. So the inventory holds no kern value: everything in it follows from the tables and the drawings, a `kern:` edit changes none of it, and the view takes the values from the review server's `GET /kern` (`engine/review/kern_routes.py`).

**The build crate writes it**, last in the after-tables run of a build and of a `--kern-only` pass (`ams-build after-tables`, through `engine/pipeline/after_tables_exec.py`), over the cells that run's glyph chain minted. `engine/build-rs/src/kern_inventory.rs` specifies the run: it gives every facing pair and every joined group a witness, a real text whose settlement puts one of its member cell pairs side by side, settling each candidate text through the kernel, so no text is in the inventory that the kernel has not settled to the cells it shows. `engine/kernel-rs/src/kern_ladder.rs` specifies the witness search (**Witnesses.** gives its steps, **Kern glyphs.** how a text holds a punctuation mark), `engine/kernel-rs/src/kern_document.rs` the document (**Positions.** and **The document.**), and `engine/build-rs/src/kern_inventory/inventory_shape.rs` is the authority on its shape. The crate reads the Manual's words from the pages itself (`engine/build-rs/src/kern_inventory/manual_words.rs`, which refuses a character reference it does not read, naming the page, the line and what to write instead) and types each kern glyph with the code point the glyph-name map gives it.

**When it is written.** The file is stamped with the tables' stamp (`run_build.tables_inputs`, which hashes the rune files without their `kern` blocks and the pipeline's code, the build crate included) and the digest of its other sources, the Manual pages its words come from (`MANUAL_PAGES`) and the glyph-name map (`GLYPH_NAMES`), under the stamp's `manual` key (`sources_digest`). A run keeps a file that carries exactly this stamp, holds the inventory's shape and lists the facing pairs the run's own kern stage resolved, in its order (`Sources::kept` in kern_inventory.rs); any other file it replaces by a rename, so the review server, which reads it from this directory, never reads a torn one. `artifact_cycle.BUILD_ARTIFACT_NAMES` lists it, so a build directory without it is no build a cycle skips. The glyph-name map is a font-data line of the run_build key (`font_sources.font_data_paths`), which hashes the map's data and not its bytes, so an edit to a name or a code point plans a `--kern-only` pass, which replaces the inventory. The stamp hashes the map's bytes, so an edit to its comments or formatting alone changes the stamp and plans no pass. The Manual pages are in no build key at all. So a comment in the map, like any edit to a page, reaches the inventory with the next build or `--kern-only` pass made for another reason, and until then the review server reports the inventory as stale (`kern_routes`).

**The position check** is a gate over what a run wrote, not a step of the run: a build and a `--gates-only` pass after the Manual-pin gate, and a `--kern-only` pass before it publishes, shape every text of the inventory with HarfBuzz over the compiled font with `kern` off and hold each glyph's name and pen position to it (`run_build_gates.kern_inventory_check_failure`, through the sweep binary's `check-inventory`, `engine/tools/check_inventory_exec.py`).
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
KERN_INVENTORY_JSON = "kern-inventory.json"
INVENTORY_FORMAT = "ams-kern-inventory/1"
# The pages whose Quikscript words the inventory settles: The Manual, and the site's front page, which quotes it.
MANUAL_PAGES = ("site/the-manual.html", "site/index.html")
# The glyph-name map the font compile reads, which types each kern glyph.
GLYPH_NAMES = REPO_ROOT / "postscript_glyph_names.yaml"
# The name the glyph-name map's line carries in `sources_digest`, whatever path the map is read from.
GLYPH_NAMES_LABEL = GLYPH_NAMES.name


class KernInventoryError(Exception):
    """The inventory cannot be built: a kern glyph has no code point to type it with, the crate refuses a witness it settled (a text that breaks between two cells no facing pair holds, or joins two no joined group holds, or holds a boundary other than a ZWNJ) or a rune no code point types, or the document breaks its shape. It is an answer of the binary's, not a failure of it, so a build records it red with its class and message (`run_build.failure_text`)."""


class KernInventoryRefusal(Exception):
    """The inventory's input is refused, with a one-line message: a Manual page reference the crate does not read, a formation question the guard cannot answer, a page, a map or an inventory path that cannot be read or written. It is no failure of the binary, so a build records it red with its class and message (`run_build.failure_text`), with no traceback."""


def read_manual_pages(repo_root: Path = REPO_ROOT) -> dict[str, bytes | None]:
    """Return each of `MANUAL_PAGES`' bytes by its repo-relative name, or None for a page that does not exist."""
    pages: dict[str, bytes | None] = {}
    for name in MANUAL_PAGES:
        try:
            pages[name] = (Path(repo_root) / name).read_bytes()
        except FileNotFoundError:
            pages[name] = None
    return pages


def read_glyph_name_map(path: Path = GLYPH_NAMES) -> bytes | None:
    """Return the bytes of the glyph-name map at `path`, or None when it does not exist."""
    try:
        return Path(path).read_bytes()
    except FileNotFoundError:
        return None


def sources_digest(pages: Mapping[str, bytes | None], glyph_names: bytes | None) -> str:
    """Return the digest of the inventory's sources besides the tables, which its stamp carries under `manual`: one line for each of `MANUAL_PAGES` (`pages`, as `read_manual_pages` reads them) and then one for the glyph-name map (`glyph_names`, as `read_glyph_name_map` reads it) under `GLYPH_NAMES_LABEL`, each the name and the file's sha256, or `missing`. The build crate computes the same digest from the files it reads (`sources_digest` in engine/build-rs/src/kern_inventory.rs); engine/test_kern_inventory.py holds the two equal."""
    held = [(name, pages.get(name)) for name in MANUAL_PAGES] + [(GLYPH_NAMES_LABEL, glyph_names)]
    lines = [
        f"{name}\t{'missing' if data is None else hashlib.sha256(data).hexdigest()}" for name, data in held
    ]
    return hashlib.sha256("\n".join(lines).encode()).hexdigest()
