"""What the pages of `site/` do when a reader uses them. Each page test runs the page's own scripts in node over the stand-in for the DOM in `test/site_page.mjs`; how a page looks takes a browser."""

import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SITE = ROOT / "site"
PRELUDE = """
import assert from 'node:assert/strict';
import { makeStorage, openTab, settle } from './test/site_page.mjs';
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
