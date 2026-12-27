from pathlib import Path
import subprocess
import textwrap

ROOT = Path(__file__).resolve().parent.parent


def test_mono_takes_the_weight_the_sans_fonts_take():
    """The weight button shows and works in Mono, and only there does Bold turn off the browser's own emboldening, which would thicken the text Departure Mono draws."""
    script = textwrap.dedent("""
        import assert from 'node:assert/strict';
        import { initToggles } from './site/shared.js';

        function createElement() {
          return {
            textContent: '',
            hidden: false,
            listeners: new Map(),
            addEventListener(type, listener) {
              this.listeners.set(type, listener);
            },
            click() {
              this.listeners.get('click')?.();
            },
            querySelector() {
              return null;
            },
          };
        }

        const style = new Map();
        const elements = new Map();

        function register(id) {
          const element = createElement();
          elements.set(id, element);
          return element;
        }

        const fontToggle = register('font-toggle');
        const levelToggle = register('level-toggle');
        const weightToggle = register('weight-toggle');
        const title = createElement();

        globalThis.document = {
          getElementById(id) {
            return elements.get(id) ?? null;
          },
          querySelector(selector) {
            if (selector === 'h1') {
              return title;
            }
            return null;
          },
          documentElement: {
            style: {
              setProperty(name, value) {
                style.set(name, value);
              },
            },
          },
        };

        const toggles = initToggles({
          fontToggle: 'font-toggle',
          levelToggle: 'level-toggle',
          weightToggle: 'weight-toggle',
          titleEl: 'h1',
        });

        assert.equal(style.get('--font-weight'), '400');
        assert.equal(weightToggle.textContent, 'Regular');

        weightToggle.click();
        assert.equal(style.get('--font-weight'), '700');
        assert.equal(weightToggle.textContent, 'Bold');
        assert.equal(toggles.getState().weightIndex, 1);

        assert.equal(style.get('--font-synthesis-weight'), 'auto');

        fontToggle.click();
        assert.equal(style.get('--font-weight'), '700');
        assert.equal(weightToggle.textContent, 'Bold');
        assert.equal(weightToggle.hidden, false);
        assert.equal(levelToggle.hidden, true);
        assert.equal(style.get('--font-synthesis-weight'), 'none');

        weightToggle.click();
        assert.equal(style.get('--font-weight'), '400');
        assert.equal(style.get('--font-synthesis-weight'), 'auto');

        fontToggle.click();
        assert.equal(style.get('--font-weight'), '400');
        assert.equal(weightToggle.textContent, 'Regular');
        """)

    subprocess.run(
        ["node", "--input-type=module", "-e", script],
        check=True,
        cwd=ROOT,
    )


def test_site_type_preview_module_is_the_review_apps():
    """The site cannot import from `engine/`, so `site/type-preview.js` is a copy of the review app's `preview.js`, whose tests are `engine/review/jstests/preview.test.js`. Edit the review app's file and copy it over."""
    site_copy = ROOT / "site" / "type-preview.js"
    review_module = ROOT / "engine" / "review" / "static" / "preview.js"
    assert site_copy.read_bytes() == review_module.read_bytes()


def test_overview_page_describes_the_readmes_stylistic_sets():
    """The Overview page's preview box describes each stylistic set by hand, in shorter wording than README's "Stylistic sets" section, so only the list of sets is compared. Adding or removing a set in the README fails this test until the page's rows change with it."""
    import re

    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    section = readme.split("## Stylistic sets", 1)[1].split("\n## ", 1)[0]
    readme_sets = re.findall(r"^- `(ss\d+)`:", section, re.MULTILINE)
    assert readme_sets, "no `ssNN` bullets found under README's Stylistic sets heading"
    page = (ROOT / "site" / "index.html").read_text(encoding="utf-8")
    page_sets = re.findall(r'<label><input type="checkbox" value="(ss\d+)">', page)
    assert page_sets == readme_sets


def test_readme_lists_the_stylistic_sets_the_font_declares():
    """The font's stylistic sets are the `ssNN` keys of `features:` in glyph_data/script.yaml, and README's "Stylistic sets" section lists them, in the same order. The other checks of the sets (the Overview page's checkboxes, the site CSS, the review app's glosses and colors) compare against README, so this test is what ties them to the font. The `interactions:` key under `features:` names no set and is left out."""
    import re

    import yaml

    registry = yaml.safe_load((ROOT / "glyph_data" / "script.yaml").read_text(encoding="utf-8"))
    declared = [key for key in registry["features"] if re.fullmatch(r"ss\d+", key)]
    assert declared, "no `ssNN` keys found under `features:` in glyph_data/script.yaml"
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    section = readme.split("## Stylistic sets", 1)[1].split("\n## ", 1)[0]
    readme_sets = re.findall(r"^- `(ss\d+)`:", section, re.MULTILINE)
    assert readme_sets == declared


def test_the_sans_fonts_name_their_stylistic_sets_as_the_registry_does():
    """An app shows a set by the name its feature's parameters refer to, which is the set's `label` in glyph_data/script.yaml. Junior draws only two of the sets."""
    import yaml
    from fontTools.ttLib import TTFont

    registry = yaml.safe_load((ROOT / "glyph_data" / "script.yaml").read_text(encoding="utf-8"))
    labels = {tag: info["label"] for tag, info in registry["features"].items() if tag != "interactions"}
    assert set(labels) == {"ss03", "ss04", "ss05", "ss06", "ss07", "ss10"}
    for level, sets in (("Senior", set(labels)), ("Junior", {"ss06", "ss10"})):
        for style in ("Regular", "Bold"):
            font = TTFont(ROOT / "site" / f"AbbotsMortonSpaceportSans{level}-{style}.otf")
            records = font[
                "GSUB"
            ].table.FeatureList.FeatureRecord  # pyright: ignore[reportAttributeAccessIssue]
            named = set()
            for record in records:
                if record.FeatureTag.startswith("ss"):
                    name = font["name"].getName(
                        record.Feature.FeatureParams.UINameID, 3, 1, 0x409
                    )  # pyright: ignore[reportAttributeAccessIssue]
                    named.add((record.FeatureTag, str(name)))
            assert named == {(tag, labels[tag]) for tag in sets}, (level, style)


def test_mono_alone_says_it_is_monospaced():
    """In `post`, and in the `CFF ` table, which is the one macOS reads."""
    from fontTools.ttLib import TTFont

    paths = sorted((ROOT / "site").glob("AbbotsMortonSpaceport*.otf"))
    assert len(paths) == 6
    for path in paths:
        with TTFont(path) as font:
            pitch = font["post"].isFixedPitch  # pyright: ignore[reportAttributeAccessIssue]
            said = (font["CFF "].cff.topDictIndex[0].isFixedPitch, pitch)
        assert said == ((1, 1) if "Mono" in path.stem else (0, 0)), path.stem
