"""What the pages of `site/` do when a reader uses them. Each page test runs the page's own scripts in node over the stand-in for the DOM in `test/site_page.mjs`; how a page looks takes a browser."""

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
