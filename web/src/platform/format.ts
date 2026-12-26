// Numbers and verdicts in plain words.
//
// The verdict itself is never decided here: it is `readout.evaluate()`'s word,
// carried on the row (the launcher discipline — a surface computes nothing).
// What this module does is SAY it: "Ship one_page" for a WIN whose leader is
// one_page, "Too early" for an INCONCLUSIVE before the horizon. The technical
// reason (the rationale, the p-value, the SRM test) goes into a hint beside it.

import type { Entry, ExperimentRow, TestType } from './types';

export type Tone = 'win' | 'lose' | 'flat' | 'wait' | 'hold' | 'muted';

/** Where an experiment sits on the Experiments page. */
export type Bucket = 'decide' | 'fix' | 'running' | 'soon' | 'done';

export const BUCKETS: Array<{ id: Bucket; label: string; hint: string }> = [
  { id: 'decide', label: 'To decide', hint: 'A result is in, or the planned end has passed.' },
  { id: 'fix', label: 'Need a fix', hint: 'The traffic split is off, a safety metric got worse, or the update failed.' },
  { id: 'running', label: 'Running', hint: 'Collecting data; no result yet.' },
  { id: 'soon', label: 'Upcoming', hint: 'In design, or the start date is ahead.' },
  { id: 'done', label: 'Finished', hint: 'Marked concluded or archived.' },
];

export interface Judgement {
  bucket: Bucket;
  /** the verdict in plain words — "Ship one_page", "Too early" */
  word: string;
  tone: Tone;
  /** the §4 marker class (data-contract §4) the state carries, or '' */
  marker: string;
  /** one plain sentence: why this word */
  sentence: string;
  /** the technical detail for the hint */
  detail: string;
  /** the arm the headline numbers belong to */
  arm: string | null;
}

const DAY = 86_400_000;

/**
 * What a window is counted in. Progress is calendar time, whatever the cadence; but a
 * window under three days counted in days reads "day 1 of 1" from start to end.
 */
function windowUnit(start: number | null, end: number | null): { ms: number; name: string } {
  return start !== null && end !== null && end - start < 3 * DAY ? { ms: DAY / 24, name: 'hour' } : { ms: DAY, name: 'day' };
}

function treatmentOf(row: ExperimentRow): string | null {
  if (row.leader) return row.leader;
  const first = row.verdicts.find((v) => (v.role ?? 'vs_control') === 'vs_control');
  return first ? first.pair.t : null;
}

/** The safety metrics that got worse and the arms they got worse in. Mirrored by
 * `control.reads.web_state` (what an agent reads). */
export function regressedWords(row: ExperimentRow): { what: string; where: string[] } {
  const list = row.regressed_guardrails ?? [];
  const metrics = [...new Set(list.map((r) => r.metric))];
  const where = [...new Set(list.length ? list.map((r) => r.arm) : row.rollups.flatMap((r) => r.guardrail_regressed))];
  return { what: metrics.length ? metrics.join(', ') : 'A safety metric', where };
}

export function mainTestType(entry: Entry): TestType {
  const main = entry.comparisons.find((c) => c.is_main_metric) ?? entry.comparisons[0];
  return main?.test_type ?? null;
}

/** Judge one experiment from its board entry and (when loaded) its row. */
export function judge(entry: Entry, row: ExperimentRow | undefined, now = Date.now()): Judgement {
  const status = entry.status ?? 'running';
  const base = { marker: '', detail: '', arm: null as string | null };
  const done = status === 'concluded' || status === 'archived';
  const future = entry.start_ts !== null && entry.start_ts > now;
  if (!done && (status === 'design' || future)) {
    const when = entry.start_ts !== null ? `Starts ${fmtDate(entry.start_ts)}` : 'In design';
    return { ...base, bucket: 'soon', word: when, tone: 'muted', sentence: 'Not collecting data yet.' };
  }
  if (row === undefined) {
    return { ...base, bucket: done ? 'done' : 'running', word: 'Loading…', tone: 'muted', sentence: '' };
  }
  const bucketOf = (b: Bucket): Bucket => (done ? 'done' : b);
  if (row.error !== null) {
    return {
      ...base,
      bucket: bucketOf('fix'),
      word: "Couldn't compute",
      tone: 'hold',
      sentence: 'The last update failed — open it to see why.',
      detail: row.error,
    };
  }
  if (row.verdict === null) {
    return {
      ...base,
      bucket: bucketOf('running'),
      word: 'No data yet',
      tone: 'muted',
      sentence: 'Nothing has been computed for it yet.',
    };
  }
  const arm = treatmentOf(row);
  const metric = entry.main_metric ?? 'the main metric';
  const range = fmtRange(row.ci[0], row.ci[1], mainTestType(entry));
  const detail = [...row.rationale, ...row.caveats].join(' · ');
  if (row.srm_flag) {
    return {
      ...base,
      arm,
      bucket: bucketOf('fix'),
      word: 'On hold: split is off',
      tone: 'hold',
      marker: 'abk-srm-fail',
      sentence: 'Versions got a different share of the traffic than planned, so the numbers can’t be trusted.',
      detail: `SRM check failed (p ${fmtP(row.srm_pvalue)}). ${detail}`,
    };
  }
  if (row.guardrail_regressed) {
    // Name the safety metrics that got worse, not every safety metric: the
    // first build listed all four on winter_sale where one had dropped.
    const { what, where } = regressedWords(row);
    return {
      ...base,
      arm,
      bucket: bucketOf('fix'),
      word: 'Safety metric got worse',
      tone: 'lose',
      sentence: `${what} got worse${where.length ? ` in ${where.join(', ')}` : ''} — look at it before shipping${
        row.verdict === 'WIN' && arm ? `, even though ${arm} won on ${metric}` : ''
      }.`,
      detail,
    };
  }
  const effect = fmtEffect(row.effect, mainTestType(entry));
  // Nobody said which way is good for the main metric: the default `increase`
  // decided WIN/LOSE, so the headline names the direction and asks for it.
  const mainComparison = entry.comparisons.find((c) => c.metric === entry.main_metric);
  if (mainComparison?.direction_declared === false && (row.verdict === 'WIN' || row.verdict === 'LOSE')) {
    const up = (row.effect ?? 0) >= 0;
    return {
      ...base,
      arm,
      bucket: bucketOf('decide'),
      word: arm ? `${arm} is ${up ? 'higher' : 'lower'}` : up ? 'Higher' : 'Lower',
      tone: 'flat',
      sentence: `${metric} ${effect} vs control${range ? `, likely ${range}` : ''}. Which way is good is not set for ${metric}, so abkit does not call it better or worse — set desired_direction in the experiment.`,
      detail,
    };
  }
  if (row.verdict === 'WIN') {
    return {
      ...base,
      arm,
      bucket: bucketOf('decide'),
      word: arm ? `Ship ${arm}` : 'Better',
      tone: 'win',
      sentence: `${metric} ${effect} vs control${range ? `, likely ${range}` : ''}.`,
      detail,
    };
  }
  if (row.verdict === 'LOSE') {
    return {
      ...base,
      arm,
      bucket: bucketOf('decide'),
      word: 'Worse — roll back',
      tone: 'lose',
      sentence: `${metric} ${effect} vs control${range ? `, likely ${range}` : ''}.`,
      detail,
    };
  }
  if (row.verdict === 'FLAT') {
    return {
      ...base,
      arm,
      bucket: bucketOf('decide'),
      word: 'No difference',
      tone: 'flat',
      sentence: `No change worth acting on in ${metric}.`,
      detail,
    };
  }
  // INCONCLUSIVE: say WHY no decision was taken from these numbers.
  if (row.insufficient) {
    return {
      ...base,
      arm,
      bucket: bucketOf('running'),
      word: 'Not enough data',
      tone: 'wait',
      marker: 'abk-insufficient',
      sentence: 'Too little data so far to compare the versions.',
      detail,
    };
  }
  if (!row.is_horizon) {
    const unit = windowUnit(entry.start_ts, entry.horizon_ts);
    const left =
      entry.horizon_ts !== null ? Math.max(0, Math.ceil((entry.horizon_ts - now) / unit.ms)) : null;
    return {
      ...base,
      arm,
      bucket: bucketOf('running'),
      word: 'Too early',
      tone: 'wait',
      marker: 'abk-prehorizon',
      sentence:
        left === null
          ? 'No clear result yet.'
          : `No clear result yet — ${left} ${unit.name}${left === 1 ? '' : 's'} to the planned end.`,
      detail,
    };
  }
  return {
    ...base,
    arm,
    bucket: bucketOf('decide'),
    word: 'No clear winner',
    tone: 'flat',
    sentence: `The planned end has passed and ${metric} did not separate.`,
    detail,
  };
}

/**
 * Which way is good for a metric, as the experiment declared it. `declared`
 * false (or a missing desired_direction) means the default `increase` decided
 * the verdict, and nobody said a rise is good — so the surfaces say only
 * higher/lower. An absent flag (an older server) reads as declared.
 */
export function directionMark(dir: string | undefined, declared: boolean | undefined): { text: string; tip: string } {
  // "↑ good" read as abkit's opinion of the metric — a product manager took it as
  // "this is good". It is the experiment's declared aim and nothing more.
  if (declared === false) {
    return {
      text: 'no aim set',
      tip: 'The experiment does not say which way it wants this metric to move (desired_direction), so a change is shown only as higher or lower. abkit assumes up until it is set.',
    };
  }
  return dir === 'decrease'
    ? { text: 'aim ↓', tip: 'The experiment wants this metric to go down (desired_direction: decrease). Better and worse here are read against that aim, not against revenue.' }
    : { text: 'aim ↑', tip: 'The experiment wants this metric to go up (desired_direction: increase). Better and worse here are read against that aim, not against revenue.' };
}

/** The sentence form of `directionMark`, for the details. */
export function directionSentence(dir: string | undefined, declared: boolean | undefined): string {
  if (declared === false) return 'The experiment sets no aim for it (desired_direction), so a change is shown only as higher or lower.';
  return dir === 'decrease' ? 'The experiment aims to lower it.' : 'The experiment aims to raise it.';
}

/** A clear change on a metric with no declared good way: the direction, never better/worse. */
export function movedWord(effect: number | null | undefined): { word: string; tone: Tone } {
  return { word: (effect ?? 0) < 0 ? 'Lower' : 'Higher', tone: 'flat' };
}

/** `pairWord`, honest about direction: a WIN/LOSE nobody oriented is only higher/lower. */
export function pairWordFor(
  verdict: string | null,
  ended: boolean,
  effect: number | null | undefined,
  declared: boolean | undefined,
): { word: string; tone: Tone } {
  if (declared === false && (verdict === 'WIN' || verdict === 'LOSE')) return movedWord(effect);
  return pairWord(verdict, ended);
}

/**
 * A pair verdict word (per arm, per metric) in plain words. `ended`: the
 * experiment is past its planned end, where an INCONCLUSIVE is no longer
 * "not clear yet" — the time to separate has run out.
 */
export function pairWord(verdict: string | null, ended = false): { word: string; tone: Tone } {
  switch (verdict) {
    case 'WIN':
      return { word: 'Better', tone: 'win' };
    case 'LOSE':
      return { word: 'Worse', tone: 'lose' };
    case 'FLAT':
      return { word: 'No difference', tone: 'flat' };
    case 'INCONCLUSIVE':
      return ended ? { word: 'No clear difference', tone: 'flat' } : { word: 'Not clear yet', tone: 'wait' };
    default:
      return { word: '—', tone: 'muted' };
  }
}

// ── numbers ─────────────────────────────────────────────────────────────────

const signed = (text: string, v: number): string => (v > 0 ? `+${text}` : v < 0 ? `−${text}` : text);

function sig(v: number): string {
  const a = Math.abs(v);
  if (a === 0) return '0';
  if (a >= 100) return a.toFixed(0);
  if (a >= 10) return a.toFixed(1);
  if (a >= 1) return a.toFixed(2);
  return a.toPrecision(2);
}

/** An effect: a relative one as a percent of the control, an absolute one in
 * the metric's unit. */
export function fmtEffect(v: number | null | undefined, type: TestType): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return '—';
  if (type === 'relative') {
    const pct = v * 100;
    const a = Math.abs(pct);
    return signed(`${a >= 10 ? a.toFixed(0) : a.toFixed(1)}%`, pct);
  }
  return signed(sig(v), v);
}

export function fmtRange(lo: number | null, hi: number | null, type: TestType): string {
  if (lo === null || hi === null || !Number.isFinite(lo) || !Number.isFinite(hi)) return '';
  return `${fmtEffect(lo, type)} to ${fmtEffect(hi, type)}`;
}

export function fmtP(p: number | null | undefined): string {
  if (p === null || p === undefined || !Number.isFinite(p)) return '—';
  if (p < 0.0001) return '<0.0001';
  return p < 0.01 ? p.toFixed(4) : p.toFixed(3);
}

export function fmtInt(v: number | string | null | undefined): string {
  if (v === null || v === undefined) return '—';
  if (typeof v === 'string') return v === 'inf' ? '∞' : v;
  if (!Number.isFinite(v)) return '∞';
  return Math.round(v).toLocaleString('en-US');
}

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

export function fmtDate(ms: number | null | undefined): string {
  if (ms === null || ms === undefined) return '—';
  const d = new Date(ms);
  const now = new Date();
  const base = `${d.getDate()} ${MONTHS[d.getMonth()]}`;
  return d.getFullYear() === now.getFullYear() ? base : `${base} ${d.getFullYear()}`;
}

/** "16 Dec 06:00": a moment whose time of day matters. */
export function fmtStamp(ms: number | null | undefined): string {
  if (ms === null || ms === undefined) return '—';
  const d = new Date(ms);
  return `${fmtDate(ms)} ${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`;
}

/** The two ends of a run: dates, with the time when the run is under three days. */
export function fmtSpan(start: number | null, end: number | null): string {
  const fmt = windowUnit(start, end).name === 'hour' ? fmtStamp : fmtDate;
  return `${fmt(start)} → ${fmt(end)}`;
}

/** "06:10", "yesterday", "3 Nov" — how long ago, at a glance. */
export function fmtWhen(ms: number | null | undefined, now = Date.now()): string {
  if (ms === null || ms === undefined) return '—';
  const d = new Date(ms);
  const today = new Date(now);
  if (d.toDateString() === today.toDateString()) {
    return `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`;
  }
  const yesterday = new Date(now - DAY);
  if (d.toDateString() === yesterday.toDateString()) return 'yesterday';
  return fmtDate(ms);
}

export const isoMs = (iso: string | null | undefined): number | null => {
  if (!iso) return null;
  const parsed = Date.parse(iso);
  return Number.isNaN(parsed) ? null : parsed;
};

/** Day N of M (hour N of M on a short window), from the entry's resolved window. */
export interface Progress {
  /** the full words, e.g. "ended 29 Jul 2024" */
  text: string;
  /** what a row has room for: "done", "day 3 of 14", "not started" */
  short: string;
  /** the dates behind `short`, for a tooltip */
  title: string | null;
  pct: number;
  over: boolean;
}

export function progress(entry: Entry, now = Date.now()): Progress {
  const { start_ts: start, horizon_ts: end } = entry;
  if (start === null || end === null || end <= start) return { text: '', short: '', title: null, pct: 0, over: false };
  const unit = windowUnit(start, end);
  const fmt = unit.name === 'hour' ? fmtStamp : fmtDate;
  const total = Math.max(1, Math.round((end - start) / unit.ms));
  const span = fmtSpan(start, end);
  if (now < start)
    return { text: `starts ${fmt(start)}`, short: 'not started', title: `starts ${fmt(start)}`, pct: 0, over: false };
  const at = `${unit.name} ${Math.min(total, Math.floor((now - start) / unit.ms) + 1)} of ${total}`;
  const over = now >= end;
  return {
    text: over ? `ended ${fmt(end)}` : at,
    short: over ? 'done' : at,
    title: span,
    pct: Math.min(100, (100 * (now - start)) / (end - start)),
    over,
  };
}

/** Past the planned end, or marked concluded/archived. */
export function isOver(status: string | null | undefined, horizonMs: number | null, now = Date.now()): boolean {
  return status === 'concluded' || status === 'archived' || (horizonMs !== null && horizonMs <= now);
}

/**
 * How often an experiment takes a look, in words: its `cadence` is `1d` by default but
 * may be hours, weeks or a schedule (`6h` for the first days, then `1d`), so nothing on
 * the page may say "day by day" without asking. A schedule reads as "look".
 */
export function stepWords(
  cadence: Array<{ every_seconds: number; until_seconds: number | null }> | null | undefined,
): { one: string; title: string } {
  if (!cadence || cadence.length !== 1) {
    return cadence && cadence.length > 1 ? { one: 'look', title: 'Look by look' } : { one: 'day', title: 'Day by day' };
  }
  const s = cadence[0].every_seconds;
  const units: Array<[number, string]> = [[604800, 'week'], [86400, 'day'], [3600, 'hour'], [60, 'minute']];
  for (const [size, name] of units) {
    if (s % size === 0) {
      const n = s / size;
      if (n === 1) return { one: name, title: `${name[0].toUpperCase()}${name.slice(1)} by ${name}` };
      return { one: `${n} ${name}s`, title: `Every ${n} ${name}s` };
    }
  }
  return { one: 'look', title: 'Look by look' };
}

/** The whole look schedule: "every day", or "every 6 hours until 3 days in, then every day". */
export function cadenceText(cadence: Array<{ every_seconds: number; until_seconds: number | null }>): string {
  const words = (seconds: number): string => stepWords([{ every_seconds: seconds, until_seconds: null }]).one;
  const length = (seconds: number): string => (/^\d/.test(words(seconds)) ? words(seconds) : `1 ${words(seconds)}`);
  return cadence
    .map((c) => `every ${words(c.every_seconds)}${c.until_seconds === null ? '' : ` until ${length(c.until_seconds)} in`}`)
    .join(', then ');
}

/**
 * What one experiment unit is called, from its unit key: `user_id` → users,
 * `club_id` → clubs, `device_id` → devices. Experiments are not always on
 * people, so the page never assumes they are; an unreadable key is "units".
 */
export function unitWords(key: string | null | undefined): { one: string; many: string } {
  const base = (key ?? '')
    .toLowerCase()
    .replace(/(_id|_key|_uuid|id)$/, '')
    .replace(/_/g, ' ')
    .trim();
  if (base.length < 2) return { one: 'unit', many: 'units' };
  const many = /s$/.test(base) ? base : /[^aeiou]y$/.test(base) ? `${base.slice(0, -1)}ies` : `${base}s`;
  return { one: base, many };
}

/** "Share of users", "Average per club": a metric's kind in its unit's words. */
export function metricKind(type: string, unitKey: string | null | undefined): string {
  const u = unitWords(unitKey);
  return type === 'fraction' ? `Share of ${u.many}` : type === 'ratio' ? 'Ratio' : `Average per ${u.one}`;
}
