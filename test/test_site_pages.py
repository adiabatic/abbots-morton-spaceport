"""What the pages of `site/` do when a reader uses them. Each page test runs the page's own scripts in node over the stand-in for the DOM in `test/site_page.mjs`; how a page looks takes a browser."""

import asyncio
import importlib.util
import json
import os
import re
import subprocess
import unicodedata
from pathlib import Path

from tornado.httpclient import AsyncHTTPClient
from tornado.httpserver import HTTPServer
from tornado.testing import bind_unused_port
from tornado.web import Application

ROOT = Path(__file__).resolve().parent.parent
SITE = ROOT / "site"
PRELUDE = """
import assert from 'node:assert/strict';
import { makeStorage, openTab, settle } from './test/site_page.mjs';
"""


# What the Overview shows: its buttons, the text typed into the preview, and the stylistic sets that are on there.
SHOWN = """
const shown = async (tab) => {
  await settle();
  await settle();
  return [tab.$('#font-toggle').textContent, tab.$('#level-toggle').textContent, tab.$('#weight-toggle').textContent, tab.$('#type-preview-input').value, tab.$('#type-preview-render').style.fontFeatureSettings];
};
"""


def run_in_node(script: str) -> None:
    done = subprocess.run(
        ["node", "--input-type=module", "-e", PRELUDE + script],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, done.stderr


def test_wipe_settings_leaves_other_sites_storage_alone():
    """Every project page of the account shares one origin's localStorage, so The Manual's button clears the site's own keys and no other."""
    run_in_node("""
        const storage = makeStorage({ 'ams-highlights': '["0-0-0"]', 'ams-joins-highlights': '["Pea-0-0"]', 'another-site.settings': 'kept' });
        openTab('the-manual.html', { storage }).$('#wipe-settings').click();
        assert.deepEqual([...storage.values], [['another-site.settings', 'kept']]);
    """)


def test_only_the_shared_module_touches_the_browsers_storage():
    """`STORAGE_KEYS` in site/shared.js names every key the site keeps, which is what Wipe settings clears, so no other file reads or writes localStorage by itself."""
    users = {
        path.name
        for path in SITE.iterdir()
        if path.suffix in {".html", ".js"} and "localStorage" in path.read_text()
    }
    assert users == {"shared.js"}


def test_every_stylistic_set_a_page_names_is_one_its_css_turns_on():
    """The pin checker turns on the sets a `data-stylistic-set` names by reading the attribute, and a browser only by the page's CSS, so a set without its rules is pinned and never shown. The rules cover the README's sets, no more and no fewer, so a set added or dropped there changes them."""
    readme = (ROOT / "README.md").read_text().split("## Stylistic sets", 1)[1].split("\n## ", 1)[0]
    known = re.findall(r"^- `ss(\d\d)`:", readme, re.MULTILINE)
    users = 0
    for page in sorted(SITE.glob("*.html")):
        text = page.read_text()
        css = "".join(re.findall(r"<style>(.*?)</style>", text, re.DOTALL))
        values = re.findall(r'<[^>]*\sdata-stylistic-set="([^"]*)"', text)
        named = {number for value in values for number in value.split()}
        if not named:
            continue
        users += 1
        assert named <= set(known), page.name
        switches = re.findall(r'\[data-stylistic-set~="(\d+)"\] \{\s*--ss(\d+): 1;\s*\}', css)
        assert switches == [(number, number) for number in known], page.name
        applied = re.search(r"\[data-stylistic-set\] \{\s*font-feature-settings:([^;]*);", css)
        assert applied is not None, page.name
        assert re.findall(r'"ss(\d+)" var\(--ss(\d+), 0\)', applied[1]) == switches, page.name
    assert users


def test_the_manuals_weight_button_covers_all_its_quikscript_and_none_of_its_prose():
    """The page gives `.quikscript` the weight the button sets. Every Quikscript letter sits in it, no letter of another script does, and marking the letters changes no text."""
    css = (SITE / "the-manual.html").read_text()
    assert re.search(r"\.quikscript \{\s*font-weight: var\(--font-weight, 400\);\s*\}", css)
    run_in_node("""
        const { document, $ } = openTab('the-manual.html');
        let marked = 0;
        const walk = (node, inside) => {
          if (node.nodeType === 3) {
            const [quikscript, other] = [/[\\uE650-\\uE67F]/u, /\\p{L}/u].map((letter) => letter.test(node.textContent));
            assert.ok(!quikscript || inside, `outside the class: ${node.textContent}`);
            assert.ok(!other || !inside, `prose in the class: ${node.textContent}`);
            marked += quikscript;
          } else for (const child of node.childNodes) walk(child, inside || node.classList.contains('quikscript'));
        };
        walk(document.body, false);
        assert.ok(marked > 100);
        $('#weight-toggle').click();
        assert.equal(document.documentElement.style['--font-weight'], '700');
    """)


def test_marking_quikscript_keeps_the_text_and_the_marks_that_touch_it():
    run_in_node("""
        const { markQuikscript } = await import('./site/shared.js');
        const { document } = openTab('exotics.html');
        globalThis.document = document;
        const p = document.createElement('p');
        const text = 'We write \u2018\ue650\ufe00 \u00b7\ue651\u2019, or 3 \ue652.';
        p.textContent = text;
        markQuikscript(p);
        assert.equal(p.textContent, text);
        assert.deepEqual(p.children.map((span) => span.textContent), ['\u2018\ue650\ufe00 \u00b7\ue651\u2019,', '\ue652.']);
    """)


def test_two_tabs_keep_each_others_highlights():
    """Each tab adds its mark to what the others have kept, draws theirs as they come, and forgets one that another tab takes off."""
    run_in_node("""
        const cells = {
          'the-manual.html': ['.pairings td', '.word-list dt', '.passage span[data-expect]'],
          'tables.html': ['.matrix td', '.matrix tr td'],
        };
        for (const [page, selectors] of Object.entries(cells)) {
          const storage = makeStorage();
          const [one, two] = [openTab(page, { storage }), openTab(page, { storage })];
          const at = (tab, i) => tab.all(selectors[i % selectors.length])[i];
          const on = (tab) => tab.all('.highlighted').length;
          at(one, 0).click();
          at(two, 1).click();
          at(two, 2).click();
          await settle();
          assert.deepEqual([on(one), on(two)], [3, 3], page);
          assert.equal(JSON.parse([...storage.values.values()][0]).length, 3, page);
          at(two, 0).click();
          await settle();
          assert.ok(!at(one, 0).classList.contains('highlighted'), page);
          assert.equal(on(openTab(page, { storage })), 2, page);
          one.document.fire('keydown', { key: 'Escape' });
          await settle();
          assert.deepEqual([on(one), on(two)], [0, 0], page);
        }
    """)


def test_highlights_can_be_made_and_cleared_where_storage_is_blocked():
    """The page cannot keep the marks, and its handlers throw as they try, but each mark shows, and clearing takes them all off and out of the URL."""
    run_in_node("""
        const { blockedStorage } = await import('./test/site_page.mjs');
        const marks = {
          'the-manual.html': ['.pairings td', '.word-list dt', '.passage span[data-expect]'],
          'tables.html': ['.matrix td'],
        };
        const press = (act) => assert.throws(act, { name: 'SecurityError' });
        for (const [page, selectors] of Object.entries(marks)) {
          const tab = openTab(page, { storage: blockedStorage(), hash: page === 'tables.html' ? '#letter=Bay&col=Tea' : '' });
          const clearings = [() => tab.document.fire('keydown', { key: 'Escape' })];
          if (page === 'tables.html') clearings.push(() => tab.$('#clear-highlights').click());
          for (const clear of clearings) {
            for (const [i, selector] of selectors.entries()) {
              press(() => tab.$(selector).click());
              assert.ok(tab.$(selector).classList.contains('highlighted'), `${page}: ${selector}`);
              assert.equal(tab.all('.highlighted').length, i + 1, page);
            }
            press(clear);
            await settle();
            assert.equal(tab.all('.highlighted').length, 0, page);
            assert.equal(tab.location.hash, page === 'tables.html' ? '#letter=Bay' : '', page);
          }
        }
    """)


def test_the_overviews_link_opens_what_the_reader_saw():
    run_in_node(SHOWN + """
        const tab = openTab('index.html', { hash: '#type=%C2%B7Pea&ss=ss03' });
        assert.deepEqual(await shown(tab), ['Sans', 'Senior', 'Regular', '·Pea', '"ss03" 1'], 'a link that names no font');
        tab.$('#level-toggle').click();
        tab.$('#weight-toggle').click();
        assert.equal(tab.location.hash, '#type=%C2%B7Pea&ss=ss03&level=junior&weight=bold');
        assert.deepEqual(await shown(openTab('index.html', { hash: tab.location.hash })), ['Sans', 'Junior', 'Bold', '·Pea', 'normal']);
        tab.$('#font-toggle').click();
        await settle();
        const box = tab.$('#type-preview-sets .undescribed input');
        box.checked = true;
        box.fire('change');
        const link = tab.location.hash;
        const saw = await shown(tab);
        assert.deepEqual(saw, ['Mono', 'Junior', 'Bold', '·Pea', '"ss01" 1']);
        assert.deepEqual(await shown(openTab('index.html', { hash: link })), saw);
        for (const button of ['#font-toggle', '#level-toggle', '#weight-toggle']) tab.$(button).click();
        assert.equal(tab.location.hash, '#type=%C2%B7Pea&ss=ss01&ss=ss03', 'the fonts a page opens in are left out');
    """)


def test_a_link_pasted_into_an_open_overview_tab_takes_effect():
    run_in_node(SHOWN + """
        const tab = openTab('index.html', { hash: '#type=%C2%B7Pea' });
        tab.location.hash = '#type=%C2%B7Bay&ss=ss01&font=mono';
        assert.deepEqual(await shown(tab), ['Mono', 'Senior', 'Regular', '·Bay', '"ss01" 1']);
        assert.equal(tab.$('#type-preview-render').textContent, '\\uE651');
        assert.equal(tab.location.hash, '#type=%C2%B7Bay&ss=ss01&font=mono');
        tab.back();
        assert.deepEqual(await shown(tab), ['Sans', 'Senior', 'Regular', '·Pea', 'normal']);
    """)


def test_the_tables_link_holds_the_font_beside_the_place():
    run_in_node("""
        const shown = (tab) => [tab.$('#letter-select').value, tab.$('#font-toggle').textContent, tab.$('#level-toggle').textContent, tab.$('#weight-toggle').textContent, tab.$('#preview-strip').hidden];
        const tab = openTab('tables.html', { hash: '#letter=Bay&col=Tea' });
        assert.deepEqual(shown(tab), ['1', 'Sans', 'Senior', 'Regular', false]);
        tab.$('#level-toggle').click();
        assert.equal(tab.location.hash, '#letter=Bay&col=Tea&level=junior');
        tab.$('#letter-select').value = '2';
        tab.$('#letter-select').fire('change');
        await settle();
        assert.equal(tab.location.hash, '#letter=Tea&col=Tea&level=junior');
        assert.deepEqual(shown(tab), ['2', 'Sans', 'Junior', 'Regular', false]);
        assert.deepEqual(shown(openTab('tables.html', { hash: tab.location.hash })), shown(tab));
        tab.location.hash = '#letter=Pea&weight=bold';
        await settle();
        assert.deepEqual(shown(tab), ['0', 'Sans', 'Senior', 'Bold', true]);
    """)


def test_every_button_of_a_page_does_something():
    """A button a script never looks up by its id, or finds inside something it looks up, is one a reader presses for nothing."""
    run_in_node("""
        const { readdirSync } = await import('node:fs');
        for (const page of readdirSync('site').filter((name) => name.endsWith('.html'))) {
          for (const button of openTab(page).all('button')) {
            const heard = [button, button.parentNode].some((element) => element.heard('click').length > 0);
            assert.ok(heard, `${page}: ${button.textContent.trim()}`);
          }
        }
    """)


def test_the_overview_offers_each_fonts_stylistic_sets():
    """The page keeps the lists itself, so a set added to a font or dropped from one changes them."""
    from fontTools.ttLib import TTFont

    page = (SITE / "index.html").read_text()
    kept = re.search(r"const setsByFont = \{\n(.*?)\n    \};", page, re.DOTALL)
    assert kept is not None
    lists = {
        name: re.findall(r"'(ss\d\d)'", tags)
        for name, tags in re.findall(r"^\s*'([^']+)': \[(.*)\],$", kept[1], re.MULTILINE)
    }
    assert len(lists) == 3
    for name, tags in lists.items():
        for style in ("Regular", "Bold"):
            font = TTFont(SITE / f"{name.replace(' ', '')}-{style}.otf")
            records = font[
                "GSUB"
            ].table.FeatureList.FeatureRecord  # pyright: ignore[reportAttributeAccessIssue]
            found = {record.FeatureTag for record in records if record.FeatureTag.startswith("ss")}
            assert tags == sorted(found), (name, style)


def test_the_overview_fetches_no_font_file():
    """The page's CSS asks for the WOFF2, so a script that fetches the OTF too makes the reader download the font twice, the larger file the second time."""
    run_in_node(SHOWN + """
        for (const hash of ['', '#font=mono', '#level=junior']) {
          const tab = openTab('index.html', { hash });
          await shown(tab);
          tab.$('#font-toggle').click();
          await shown(tab);
          assert.deepEqual(tab.fetched, []);
          assert.ok(tab.all('#type-preview-sets label').some((row) => !row.hidden));
        }
    """)


def test_the_overview_names_monos_stylistic_sets_as_the_font_does():
    """Mono takes its sets and their names from Departure Mono."""
    from fontTools.ttLib import TTFont

    font = TTFont(ROOT / "reference" / "DepartureMono-Regular.otf")
    names = {
        record.FeatureTag: font["name"].getDebugName(
            record.Feature.FeatureParams.UINameID
        )  # pyright: ignore[reportAttributeAccessIssue]
        for record in font[
            "GSUB"
        ].table.FeatureList.FeatureRecord  # pyright: ignore[reportAttributeAccessIssue]
        if record.FeatureTag.startswith("ss")
    }
    rows = [f"{tag} {name}" for tag, name in sorted(names.items())]
    run_in_node(SHOWN + f"""
        const tab = openTab('index.html', {{ hash: '#font=mono' }});
        await shown(tab);
        assert.deepEqual(tab.all('#type-preview-sets .undescribed').map((row) => row.textContent), {json.dumps(rows)});
    """)


def test_the_manuals_open_control_panel_has_no_height_of_its_own():
    """The stand-in has no layout, so this holds what lets the browser size the panel: the script opens and closes it by its class alone, writing no size on it, and the page's CSS limits only the controls as a whole, to the window, with the panel scrolling past that. Closed, it is not displayed, so the Tab key passes it by."""
    css = (SITE / "the-manual.html").read_text()
    rules = {
        selector: body
        for selector, body in re.findall(
            r"^      (\.toggle-buttons[\w.-]*) \{\n(.*?)^      \}", css, re.DOTALL | re.MULTILINE
        )
    }
    assert "max-height: calc(100dvh - 1rem);" in rules[".toggle-buttons"]
    assert "max-width: calc(100% - 1rem);" in rules[".toggle-buttons"]
    assert "overflow-y: auto;" in rules[".toggle-buttons__panel"]
    assert "height" not in rules[".toggle-buttons__panel"]
    assert "display: none;" in rules[".toggle-buttons__panel.collapsed"]
    run_in_node("""
        const { $ } = openTab('the-manual.html');
        const [gear, panel] = [$('.toggle-buttons__gear'), $('.toggle-buttons__panel')];
        const untouched = Object.keys(panel.style);
        const isOpen = () => {
          assert.deepEqual(Object.keys(panel.style), untouched);
          return !panel.classList.contains('collapsed');
        };
        assert.ok(!isOpen());
        gear.click();
        assert.ok(isOpen());
        gear.click();
        assert.ok(!isOpen());
        $('.toggle-buttons').fire('mouseenter');
        await new Promise((resolve) => setTimeout(resolve, 450));
        assert.ok(isOpen());
        gear.click();
        assert.ok(isOpen(), 'a click on the gear of a panel that hovering opened leaves it open');
    """)


def test_clearing_the_tables_highlights_lets_go_of_the_cell_a_link_named():
    """A link to one cell flashes and marks it, so the URL must let go of the cell when the marks are cleared, or a reload marks it again."""
    run_in_node("""
        const storage = makeStorage();
        const tab = openTab('tables.html', { storage, hash: '#letter=Bay&row=Tea&col=Pea' });
        const cell = tab.$('.matrix td.flashing');
        assert.equal(cell.title, '·Pea·Bay·Tea');
        tab.$('#clear-highlights').click();
        await settle();
        assert.ok(!cell.classList.contains('flashing'));
        assert.equal(tab.location.hash, '#letter=Bay');
        assert.equal(openTab('tables.html', { storage, hash: tab.location.hash }).all('.flashing, .highlighted').length, 0);
    """)


def test_clearing_in_one_tab_unmarks_the_cell_still_flashing_in_another():
    run_in_node("""
        for (const cleared of [false, true]) {
          const storage = makeStorage();
          const [flashing, other] = [openTab('tables.html', { storage, hash: '#letter=Bay&row=Tea&col=Pea' }), openTab('tables.html', { storage })];
          const cell = flashing.$('.matrix td.flashing');
          cell.fire('animationstart');
          await settle();
          other.$(cleared ? '#clear-highlights' : '.matrix td').click();
          await settle();
          cell.fire('animationend');
          assert.ok(!cell.classList.contains('flashing'));
          assert.equal(cell.classList.contains('highlighted'), !cleared);
          assert.equal(JSON.parse([...storage.values.values()][0]).length, cleared ? 0 : 2);
        }
    """)


def test_the_local_server_leaves_out_a_woff2_of_an_earlier_build(tmp_path):
    """The page then takes the OTF, which every build writes."""
    spec = importlib.util.spec_from_file_location("serve", ROOT / "tools" / "serve.py")
    assert spec is not None and spec.loader is not None
    serve = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(serve)
    otf, woff2 = tmp_path / "A.otf", tmp_path / "A.woff2"
    woff2.write_bytes(b"woff2")

    async def answers() -> dict[str, int]:
        """The status each file is answered with."""
        handler = (r"/(.*)", serve.NoCacheStaticHandler, {"path": str(tmp_path)})
        server = HTTPServer(Application([handler]))
        socket, port = bind_unused_port()
        server.add_sockets([socket])
        out = {}
        for path in tmp_path.iterdir():
            response = await AsyncHTTPClient().fetch(
                f"http://127.0.0.1:{port}/{path.name}", raise_error=False
            )
            out[path.name] = response.code
            if response.code == 200:
                assert response.body == path.read_bytes()
                assert response.headers["Cache-Control"] == "no-store"
        server.stop()
        return out

    assert asyncio.run(answers()) == {"A.woff2": 200}
    otf.write_bytes(b"otf")
    for otf_time, woff2_time, code in ((2, 1, 404), (1, 2, 200), (1, 1, 200)):
        os.utime(otf, (otf_time, otf_time))
        os.utime(woff2, (woff2_time, woff2_time))
        assert asyncio.run(answers()) == {"A.otf": 200, "A.woff2": code}


def test_every_font_is_asked_for_as_woff2_first_and_then_as_otf():
    """Only `make woff2` writes the WOFF2 files, so without the OTF a page served from a checkout shows none of the fonts."""
    blocks = re.findall(r"@font-face \{\n(.*?)\n\}", (SITE / "shared.css").read_text(), re.DOTALL)
    faces: list[tuple[str | None, ...]] = []
    for block in blocks:
        face = re.fullmatch(
            r'\s*font-family: "([^"]+)";\s*src:\s*url\("([^"]+)\.woff2"\) format\("woff2"\),\s*url\("([^"]+)\.otf"\) format\("opentype"\);(?:\s*font-weight: (\d+);)?',
            block,
        )
        assert face is not None, block
        faces.append(face.groups())
    expected: list[tuple[str | None, ...]] = [
        ("Departure Mono", "DepartureMono-Regular", "DepartureMono-Regular", None)
    ]
    for family in ("Mono", "Sans Junior", "Sans Senior"):
        for style, weight in (("Regular", "400"), ("Bold", "700")):
            stem = f"AbbotsMortonSpaceport{family.replace(' ', '')}-{style}"
            expected.append((f"Abbots Morton Spaceport {family}", stem, stem, weight))
    assert sorted(faces, key=str) == sorted(expected, key=str)


def test_a_link_to_mono_bold_opens_in_mono_bold():
    """Every page that names Mono turns the emboldening off where the script says to, since Mono has a Bold of its own."""
    css = (SITE / "shared.css").read_text()
    assert "font-synthesis-weight: var(--font-synthesis-weight, auto);" in css
    run_in_node("""
        for (const page of ['index.html', 'tables.html']) {
          const tab = openTab(page, { hash: '#font=mono&weight=bold' });
          const [root, weight] = [tab.document.documentElement, tab.$('#weight-toggle')];
          assert.deepEqual([tab.$('#font-toggle').textContent, weight.textContent, weight.hidden], ['Mono', 'Bold', false], page);
          assert.equal(root.style['--font-weight'], '700', page);
          assert.equal(root.style['--font-synthesis-weight'], 'none', page);
          weight.click();
          assert.equal(tab.location.hash.includes('weight'), false, page);
          assert.equal(root.style['--font-weight'], '400', page);
        }
        const { document, $ } = openTab('the-manual.html');
        $('#font-toggle').click();
        $('#weight-toggle').click();
        assert.equal($('#weight-toggle').hidden, false);
        assert.equal(document.documentElement.style['--font-weight'], '700');
    """)


def test_the_exotics_page_gives_each_character_its_unicode_name():
    rows = re.findall(
        r"<td>&#x(\w+);(?:&#xFE0E;)?</td>\s*<td>U\+(\w+)</td>\s*<td>([^<]*)</td>",
        (SITE / "exotics.html").read_text(),
    )
    assert len(rows) == (SITE / "exotics.html").read_text().count("<td>U+")
    for shown, code, name in rows:
        assert shown == code
        assert name.upper() == unicodedata.name(chr(int(code, 16)))
