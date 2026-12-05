# Review app design

This holds the review app's design decisions that no module, checker or test states. The `engine/review/` module docstrings say how the app works, and the help overlay (`?`) describes it as a reviewer uses it. Code cites these sections by number, so a section keeps its number when its neighbors go.

## 2. Data model

### 2.2 Encoding: sharded JSON, everything precomputed

Decision: **one `manifest.json` plus one JSON shard per class, with everything computed at build time.** Provenance, junctions, highlight offsets and the explain text are computed at build time. The browser does not compute any of them; it renders and collects verdicts. There is no server-side logic for the corpus and no explain endpoint.

## 3. Page UX

The app is a tool for one person triaging an edit's changes over several hours. Its chrome follows the `site/` style (`light-dark()`, system fonts, Menlo for code), and the samples use the fonts under test. A reviewer should be able to clear a batch from the keyboard alone. The help overlay describes the page as the reviewer uses it, and the modules under `static/` are the authority on how it does so. This section keeps the design decisions that neither states.

### 3.1 Rendering

- **The pair highlight is drawn outside the text**: wrapping part of a run in a span breaks shaping, so the highlight is an absolutely positioned band under the changed pair in each sample, placed from the precomputed font-unit x-ranges (§2.2). Its accent color meets the 3:1 non-text contrast rule in both color schemes.
- **ZWNJ**: emitted as a literal `&#x200C;` inside the run, so the real `uni200C` rules fire; browsers render it invisibly.
- **Checkered background**: `--font-size: 88px` gives 8 px per font pixel (50 units at upem 550), so the 16 px checker in `static/app.css`, with `background-position: 0 5.6px, 8px 13.6px`, has one square per font pixel. If the size changes, change `FONT_SIZE` in `static/app.js` with it and recompute the offsets.

### 3.2 Triage flow

- **Keyboard access**: the verdict keys trigger real `<button>` elements, which have visible focus indicators and are keyboard-accessible per WCAG, and one delegated `keydown` handler on the document runs the same code as a click.
- **Whole-unit verdicts**: there is no per-config verdict, because every config of a unit shows the same change in its one text, and a control that changes nothing visible would mislead.

### 3.3 URL state (and what stays out of it)

View state lives in `location.hash` (`parseHash`, `writeHash`, and `STATE_KEYS` in `state.js`), so every view can be bookmarked and a reload mid-batch returns to the same cursor. **Verdicts are not in the URL, and the only verdicts localStorage holds are the outbox of changes the server has not yet acknowledged** (`outbox.js`).

## 4. Verdicts

The page exports `verdicts.json` (download or copy), the re-importable record of the reviewer's work since the last accept. Nothing is applied to the corpus or the rune files automatically: the just-verdicted-now-what skill reads a review's rejects from the store and the corpus and turns them into rune edits.

Identical means the reviewer cannot see the flagged difference in the highlighted portion; that is feedback for the ink comparator and highlight tooling, not a judgment on either font.

## 5. Testing strategy

### 5.2 JavaScript

Every ES module in `static/` except the two that build the DOM is a pure module with no DOM access at top level, and each has a `*.test.js` under `engine/review/jstests/`. The two are `app.js` and `kern-view.js`. There is no headless-browser test (no Playwright or puppeteer); the HTML sanity check and a manual serve-and-click pass cover integration.

## 7. The engine↔frontend contract

The executable authority is `check_manifest`, `check_unit`, `check_shards`, and `check_output_dir` in `engine/review/build.py`; a change must satisfy them. These rules of the contract are not checked yet.

### 7.1 `manifest.json`

- `classes` holds only the classes that have units, by `section` and then in `diff_units.CLASS_IDS` order, and every reader takes a class's `section` from it instead of re-deriving it. `title`, `summary` and `why` are the copy `diff_units.CLASSES` gives the class.

### 7.2 Unit shard (`units/<class-id>.json`)

- `text_entities` is the rendered run as numeric character references, never raw PUA. The frontend injects it with `innerHTML` into the sample cells only.
- All strings are NFC, and all field names are snake_case.
