import { storeRefusalOf } from './outbox.js';
import { formatCount } from './render.js';

const FAIL_SCAN = ['corpus', 'freshness', 'gates', 'snapshot', 'verdict_store'];
export const SERVER_UNREACHABLE_GRACE_MS = 60_000;
const RETRY_AFTER_DEFAULT_MS = 1000;

// The wait a 503's `Retry-After` header asks for, in milliseconds, or a second when it names none.
export function retryAfterMs(header) {
  const seconds = Number.parseFloat(header ?? '');
  return Number.isFinite(seconds) && seconds >= 0 ? seconds * 1000 : RETRY_AFTER_DEFAULT_MS;
}
const WARN_SCAN = ['corpus', 'freshness', 'gates', 'snapshot', 'verdict_store'];

// A remedy is copyable only when the whole string is a shell command. Every command remedy the readiness check emits (the rows of `ams sweep review-status`, `engine/sweep-blood/review_status.blood`, and the not-checked rows of `engine/review/status.py`) starts with `make` or `uv run`; the prose remedies ("reload the page", "Replace the store with a readable one, …") do not.
export function remedyCommand(remedy) {
  return remedy && /^(make|uv run) /u.test(remedy) ? remedy : null;
}

// The saves the verdict store kept aside since `pageLoadedAt` (an ISO time): conflicts and orphans the server recorded in its orphan documents, counted from each kind's `recent` list of [recorded_at, count] pairs that /status returns. `recorded_at` has whole seconds, so the page's load time is taken to the second. Null when none was kept since then.
export function keptAsideLine(status, pageLoadedAt) {
  const loaded = Date.parse(pageLoadedAt ?? '');
  if (Number.isNaN(loaded)) return null;
  const since = Math.floor(loaded / 1000) * 1000;
  const parts = [];
  let file = null;
  for (const [key, label] of [
    ['conflicts', 'conflicted'],
    ['orphans', 'orphaned'],
  ]) {
    const entry = status?.[key];
    let count = 0;
    for (const [at, n] of Array.isArray(entry?.recent) ? entry.recent : []) {
      if (Date.parse(at) >= since) count += n;
    }
    if (count === 0) continue;
    parts.push(`${formatCount(count)} ${label}`);
    file ??= entry.file ?? null;
  }
  if (parts.length === 0) return null;
  return { text: `Saves kept aside by the server: ${parts.join(', ')}`, file };
}

// The line of the /status diff row that counts the changes that follow from the units' changes and have no unit of their own (`followed_line` in engine/sweep-blood/review_status.blood), or null where the row has none.
export function followedLine(status) {
  const line = status?.checks?.diff?.followed;
  return typeof line === 'string' && line !== '' ? line : null;
}

// `moving` says whether the page is moving onto the corpus /status names (app.js requestMove); a page that is not, because a reload for that move already failed to reach it, is told to reload. `unreachableForMs` is how long /status has gone unanswered (a null `status`): the cycle restarts the server on new code by itself, so the banner says it is retrying and names the restart command only once the server has been gone for SERVER_UNREACHABLE_GRACE_MS. A reply in which the server refuses its store (`storeRefusalOf`) shows that refusal with no remedy: it names the file and what to do with it, and a restarted server stops at boot with the same refusal.
export function bannerModel(status, pageGeneratedAt, pageLoadedAt = null, moving = false, unreachableForMs = Infinity) {
  if (!status && unreachableForMs < SERVER_UNREACHABLE_GRACE_MS) {
    return { level: 'warn', text: 'Review server unreachable — retrying…', remedy: null, command: null };
  }
  const refusal = storeRefusalOf(status);
  if (refusal) return { level: 'error', text: `Autosave is off — ${refusal}`, remedy: null, command: null };
  if (!status || status.error || !status.checks) {
    const text = status && status.error ? `Status unavailable — ${status.error}` : 'Status unavailable';
    return { level: 'error', text, remedy: 'restart the review server (make review-serve)', command: 'make review-serve' };
  }
  const corpusStamp = status.corpus?.generated_at;
  if (corpusStamp && pageGeneratedAt && corpusStamp !== pageGeneratedAt) {
    if (moving) return { level: 'stale', text: 'Moving onto the rebuilt corpus…', remedy: null, command: null };
    return { level: 'stale', text: 'Corpus rebuilt since this page loaded', remedy: 'reload the page', command: null };
  }
  const checks = status.checks;
  for (const name of FAIL_SCAN) {
    const check = checks[name];
    if (check && check.level === 'fail') {
      return { level: 'stale', text: check.detail, remedy: check.remedy, command: remedyCommand(check.remedy) };
    }
  }
  const keptAside = keptAsideLine(status, pageLoadedAt);
  if (keptAside) {
    return { level: 'warn', text: keptAside.text, remedy: keptAside.file ? `see ${keptAside.file}` : null, command: null };
  }
  for (const name of WARN_SCAN) {
    const check = checks[name];
    if (check && check.level === 'warn') {
      return { level: 'warn', text: check.detail, remedy: check.remedy, command: remedyCommand(check.remedy) };
    }
  }
  const blanks = checks.blanks?.count ?? null;
  return { level: 'ready', text: readyText(blanks), remedy: null, command: null, blanks };
}

function readyText(blanks) {
  return blanks === null ? 'Ready' : `Ready — ${formatCount(blanks)} blanks left`;
}

// The ready banner, counting `blanks` from this page's store, which moves with every verdict as the sidebar's tallies do, instead of the count /status read from the saved store, which lags a verdict by its autosave and the server's status cache. Any other model, a count /status could not give (no autosave aligned with this corpus), and a null `blanks` (the index has not loaded) leave the model as it is.
export function withLocalBlanks(model, blanks) {
  if ((model.blanks ?? null) === null || blanks === null) return model;
  return { ...model, text: readyText(blanks), blanks };
}
