import test from 'node:test';
import assert from 'node:assert/strict';
import { bannerModel, remedyCommand, retryAfterMs, SERVER_UNREACHABLE_GRACE_MS, withLocalBlanks } from '../static/status.js';

function checks(overrides = {}) {
  return {
    corpus: { level: 'ok', detail: 'corpus present', remedy: null },
    freshness: { level: 'ok', detail: 'all components fresh', remedy: null, components: {} },
    gates: { level: 'ok', detail: 'gates green', remedy: null },
    verdict_store: { level: 'ok', detail: 'store readable', remedy: null },
    snapshot: { level: 'ok', detail: 'the accepted one', remedy: null },
    blanks: { level: 'ok', detail: '3 blank units', count: 3 },
    ...overrides,
  };
}

function withChecks(checkOverrides = {}, top = {}) {
  return {
    ready: true,
    corpus: { dir: 'corpus', generated_at: 'gen-1', repo_head: 'head-1' },
    checks: checks(checkOverrides),
    ...top,
  };
}

test('a missing status reports the server as unavailable', () => {
  const model = bannerModel(null, 'gen-1');
  assert.equal(model.level, 'error');
  assert.equal(model.text, 'Status unavailable');
  assert.equal(model.remedy, 'restart the review server (make review-serve)');
  assert.equal(model.command, 'make review-serve');
});

test('an undefined status is also unavailable', () => {
  assert.equal(bannerModel(undefined, 'gen-1').level, 'error');
});

test('an error field folds the server message into the text', () => {
  const model = bannerModel({ error: 'boom' }, 'gen-1');
  assert.equal(model.level, 'error');
  assert.equal(model.text, 'Status unavailable — boom');
  assert.equal(model.remedy, 'restart the review server (make review-serve)');
});

test('a reply refusing the verdict store shows the refusal with no restart remedy, which a reply with any other error keeps', () => {
  for (const reason of ['store-malformed']) {
    const error = 'the store verdicts-autosave.json holds a verdict record on u-1 …';
    const model = bannerModel({ ok: false, reason, error }, 'gen-1');
    assert.equal(model.level, 'error');
    assert.equal(model.text, `Autosave is off — ${error}`);
    assert.equal(model.remedy, null);
    assert.equal(model.command, null);
  }
  assert.equal(bannerModel({ ok: false, reason: 'other', error: 'boom' }, 'gen-1').command, 'make review-serve');
});

test('a payload without checks is unavailable', () => {
  const model = bannerModel({ ready: true, corpus: { generated_at: 'gen-1' } }, 'gen-1');
  assert.equal(model.level, 'error');
  assert.equal(model.text, 'Status unavailable');
});

test('a corpus rebuilt since the page loaded is stale, and the page says it is moving onto it while the move is pending', () => {
  const status = withChecks({}, { corpus: { dir: 's', generated_at: 'gen-2', repo_head: 'h' } });
  const moving = bannerModel(status, 'gen-1', null, true);
  assert.equal(moving.level, 'stale');
  assert.equal(moving.text, 'Moving onto the rebuilt corpus…');
  assert.equal(moving.remedy, null);
  assert.equal(moving.command, null);
});

test('a corpus rebuilt since the page loaded asks for a reload when the page is not moving onto it', () => {
  const model = bannerModel(withChecks({}, { corpus: { dir: 's', generated_at: 'gen-2', repo_head: 'h' } }), 'gen-1');
  assert.equal(model.level, 'stale');
  assert.equal(model.text, 'Corpus rebuilt since this page loaded');
  assert.equal(model.remedy, 'reload the page');
  assert.equal(model.command, null);
});

test('a corpus check failure is stale and carries its own detail and remedy', () => {
  const model = bannerModel(
    withChecks({ corpus: { level: 'fail', detail: 'corpus dir missing', remedy: 'run make review-build' } }),
    'gen-1',
  );
  assert.equal(model.level, 'stale');
  assert.equal(model.text, 'corpus dir missing');
  assert.equal(model.remedy, 'run make review-build');
});

test('a command remedy is surfaced for copying; a prose remedy is not', () => {
  const stale = bannerModel(
    withChecks({
      freshness: {
        level: 'fail',
        detail: 'The build inputs changed since the corpus was generated: rune sources.',
        remedy: 'make artifact-cycle',
        components: {},
      },
    }),
    'gen-1',
  );
  assert.equal(stale.command, 'make artifact-cycle');
  const prose = bannerModel(
    withChecks({ verdict_store: { level: 'warn', detail: 'store stale', remedy: 'Import the carried verdicts in the app.' } }),
    'gen-1',
  );
  assert.equal(prose.command, null);
});

test('remedyCommand recognizes make and uv run invocations only', () => {
  assert.equal(remedyCommand('make review-build'), 'make review-build');
  assert.equal(remedyCommand('uv run python -m engine.review.build'), 'uv run python -m engine.review.build');
  assert.equal(remedyCommand('run make review-build'), null);
  assert.equal(remedyCommand('reload the page'), null);
  assert.equal(remedyCommand(null), null);
});

test('the fail scan takes freshness before gates', () => {
  const model = bannerModel(
    withChecks({
      freshness: { level: 'fail', detail: 'components stale', remedy: 'rebuild', components: {} },
      gates: { level: 'fail', detail: 'gates red', remedy: 'fix gates' },
    }),
    'gen-1',
  );
  assert.equal(model.level, 'stale');
  assert.equal(model.text, 'components stale');
  assert.equal(model.remedy, 'rebuild');
});

test('a gates failure surfaces once the earlier checks pass', () => {
  const model = bannerModel(
    withChecks({ gates: { level: 'fail', detail: 'boundary gate red', remedy: 'rerun gates' } }),
    'gen-1',
  );
  assert.equal(model.level, 'stale');
  assert.equal(model.text, 'boundary gate red');
  assert.equal(model.remedy, 'rerun gates');
});

test('a verdict-store failure is the last fail scanned', () => {
  const model = bannerModel(
    withChecks({ verdict_store: { level: 'fail', detail: 'store unreadable', remedy: 'restore autosave' } }),
    'gen-1',
  );
  assert.equal(model.level, 'stale');
  assert.equal(model.text, 'store unreadable');
  assert.equal(model.remedy, 'restore autosave');
});

test('any fail outranks a warn', () => {
  const model = bannerModel(
    withChecks({
      gates: { level: 'fail', detail: 'gate red', remedy: 'fix' },
      verdict_store: { level: 'warn', detail: 'store warn', remedy: 'later' },
    }),
    'gen-1',
  );
  assert.equal(model.level, 'stale');
  assert.equal(model.text, 'gate red');
});

test('a warning check renders warn with its detail and remedy', () => {
  const model = bannerModel(
    withChecks({ verdict_store: { level: 'warn', detail: 'store nearly full', remedy: 'export soon' } }),
    'gen-1',
  );
  assert.equal(model.level, 'warn');
  assert.equal(model.text, 'store nearly full');
  assert.equal(model.remedy, 'export soon');
});

test('a verdict-store warning is picked up after the blocking checks pass', () => {
  const model = bannerModel(
    withChecks({ verdict_store: { level: 'warn', detail: 'There is no autosave yet.', remedy: null } }),
    'gen-1',
  );
  assert.equal(model.level, 'warn');
  assert.equal(model.text, 'There is no autosave yet.');
  assert.equal(model.remedy, null);
});

test('an all-clear corpus is ready with the blank count', () => {
  const model = bannerModel(withChecks({ blanks: { level: 'ok', detail: '484 blanks', count: 484 } }), 'gen-1');
  assert.equal(model.level, 'ready');
  assert.equal(model.text, 'Ready — 484 blanks left');
  assert.equal(model.remedy, null);
  assert.equal(model.command, null);
});

test('a ready corpus with an unknown blank count omits the number', () => {
  const model = bannerModel(withChecks({ blanks: { level: 'ok', detail: 'blanks unknown', count: null } }), 'gen-1');
  assert.equal(model.level, 'ready');
  assert.equal(model.text, 'Ready');
  assert.equal(model.remedy, null);
});

test('a corpus whose combinations of stylistic sets were not checked warns, says what to run and still counts the blanks', () => {
  const remedy = 'make review-accept ARGS=--apply';
  const diff = { level: 'warn', detail: '0 unaccepted changes', count: 0, unchecked: true, remedy };
  const blanks = { level: 'ok', detail: '484 blanks', count: 484 };
  const model = bannerModel(withChecks({ blanks, diff }), 'gen-1');
  assert.equal(model.level, 'warn');
  assert.match(model.text, /^Ready — 484 blanks left\. NOT CHECKED: .*several stylistic sets/u);
  assert.equal(model.remedy, remedy);
  assert.equal(model.command, remedy);
  assert.match(withLocalBlanks(model, 12).text, /^Ready — 12 blanks left\. NOT CHECKED: /u);
  const checked = bannerModel(withChecks({ blanks, diff: { ...diff, unchecked: false } }), 'gen-1');
  assert.equal(checked.level, 'ready');
});

test('a warning also says that the combinations of stylistic sets were not checked, and a failure stands alone', () => {
  const diff = { level: 'warn', detail: '0 unaccepted changes', count: 0, unchecked: true, remedy: 'make review-accept ARGS=--apply' };
  const verdict_store = { level: 'warn', detail: 'There is no autosave yet.', remedy: null };
  const unsaved = bannerModel(withChecks({ verdict_store, diff }), 'gen-1');
  assert.match(unsaved.text, /^There is no autosave yet\. NOT CHECKED: .*several stylistic sets/u);
  assert.equal(unsaved.command, diff.remedy);
  const own = bannerModel(withChecks({ gates: { level: 'warn', detail: 'gates stale', remedy: 'make artifact-cycle' }, diff }), 'gen-1');
  assert.match(own.text, /^gates stale\. NOT CHECKED: /u);
  assert.equal(own.command, 'make artifact-cycle');
  const failed = bannerModel(withChecks({ gates: { level: 'fail', detail: 'gates failed', remedy: null }, diff }), 'gen-1');
  assert.equal(failed.text, 'gates failed');
});

test('a ready banner counts the blanks left in this page, unless /status could not count them', () => {
  const ready = bannerModel(withChecks({ blanks: { level: 'ok', detail: '484 blanks', count: 484 } }), 'gen-1');
  assert.equal(withLocalBlanks(ready, 1203).text, 'Ready — 1,203 blanks left');
  assert.equal(withLocalBlanks(ready, null), ready, 'before the index loads the server count stands');
  const uncounted = bannerModel(withChecks({ blanks: { level: 'ok', detail: 'blanks unknown', count: null } }), 'gen-1');
  assert.equal(withLocalBlanks(uncounted, 12).text, 'Ready');
  const warn = bannerModel(withChecks({ gates: { level: 'warn', detail: 'gates stale', remedy: null } }), 'gen-1');
  assert.equal(withLocalBlanks(warn, 12), warn);
});

test('with no page stamp to compare against, a fresh corpus is still ready', () => {
  const model = bannerModel(withChecks(), undefined);
  assert.equal(model.level, 'ready');
  assert.equal(model.text, 'Ready — 3 blanks left');
});

test('conflicts and orphans the server kept aside since the page loaded show as a warning', () => {
  const status = withChecks(
    {},
    {
      conflicts: {
        count: 302,
        newest_at: '2026-09-30T12:00:05Z',
        file: 'var/verdict-orphans/gen-0.json',
        recent: [
          ['2026-09-30T12:00:05Z', 2],
          ['2026-09-30T09:00:00Z', 300],
        ],
      },
      orphans: {
        count: 1,
        newest_at: '2026-09-30T11:00:00Z',
        file: 'var/verdict-orphans/gen-0.json',
        recent: [['2026-09-30T11:00:00Z', 1]],
      },
    },
  );
  const model = bannerModel(status, 'gen-1', '2026-09-30T12:00:00.000Z');
  assert.equal(model.level, 'warn');
  assert.equal(model.text, 'Saves kept aside by the server: 2 conflicted');
  assert.equal(model.remedy, 'see var/verdict-orphans/gen-0.json');
  assert.equal(model.command, null);
  const both = bannerModel(status, 'gen-1', '2026-09-30T10:00:00.000Z');
  assert.equal(both.text, 'Saves kept aside by the server: 2 conflicted, 1 orphaned');
  const sameSecond = bannerModel(status, 'gen-1', '2026-09-30T12:00:05.700Z');
  assert.equal(sameSecond.text, 'Saves kept aside by the server: 2 conflicted');
});

test('saves kept aside before the page loaded leave the banner alone', () => {
  const status = withChecks(
    {},
    {
      conflicts: { count: 2, newest_at: '2026-09-30T11:00:00Z', file: 'f', recent: [['2026-09-30T11:00:00Z', 2]] },
      orphans: { count: 0, newest_at: null, file: null, recent: [] },
    },
  );
  assert.equal(bannerModel(status, 'gen-1', '2026-09-30T12:00:00.000Z').level, 'ready');
  assert.equal(bannerModel(status, 'gen-1').level, 'ready');
});

test('an unreachable server reads as retrying until it has been gone for the grace period', () => {
  const brief = bannerModel(null, 'gen-1', null, false, 5000);
  assert.equal(brief.level, 'warn');
  assert.equal(brief.text, 'Review server unreachable — retrying…');
  assert.equal(brief.command, null);
  const long = bannerModel(null, 'gen-1', null, false, SERVER_UNREACHABLE_GRACE_MS);
  assert.equal(long.level, 'error');
  assert.equal(long.command, 'make review-serve');
  assert.equal(bannerModel({ error: 'boom' }, 'gen-1', null, false, 0).level, 'error');
});

test('a Retry-After header is read in seconds, with a second when it names none', () => {
  assert.equal(retryAfterMs('2'), 2000);
  assert.equal(retryAfterMs(null), 1000);
  assert.equal(retryAfterMs('soon'), 1000);
});

test('a table-diff corpus whose snapshot check fails stales the banner with the remake as its command', () => {
  const failing = { level: 'fail', detail: 'No snapshot is current on this machine; the pointer names d015524b1f7e.', remedy: 'make review-snapshot-remake' };
  const model = bannerModel(withChecks({ snapshot: failing }), 'gen-1');
  assert.equal(model.level, 'stale');
  assert.equal(model.text, failing.detail);
  assert.equal(model.command, 'make review-snapshot-remake');
  const passing = bannerModel(withChecks({ snapshot: { level: 'ok', detail: 'the accepted one', remedy: null } }), 'gen-1');
  assert.equal(passing.level, 'ready');
});
