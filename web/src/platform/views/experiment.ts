// One experiment — the page answers, in order: what should I do (the verdict
// card, always visible), how did each version do (Results), can I trust it
// (Checks), how is it set up (Setup) and what happened to it (History).

import {
  cleanExperiment,
  deleteExperiment,
  editConfig,
  jobStrip,
  runExperiment,
  unlockExperiment,
  validateExperiment,
} from '../actions';
import type { Session } from '../api';
import { linesChart, rangeBar, seriesChart, sharedScale, type LineSeries } from '../charts';
import type { SeriesPoint } from '../types';
import { clear, h, hint, icon } from '../dom';
import {
  type Judgement,
  fmtDate,
  fmtSpan,
  fmtStamp,
  fmtEffect,
  fmtInt,
  fmtP,
  fmtRange,
  fmtWhen,
  isoMs,
  judge,
  isOver,
  pairWord,
  pairWordFor,
  directionMark,
  directionSentence,
  movedWord,
  progress,
  unitWords,
  stepWords,
  cadenceText,
} from '../format';
import { type Route, link } from '../nav';
import type {
  AuditEvent,
  CalibrationComparison,
  CalibrationReply,
  TrafficReply,
  Declaration,
  Entry,
  ExperimentRow,
  JobRecord,
  ResultsComparison,
  ResultsPair,
  ResultsReply,
  SeriesReply,
  TestType,
} from '../types';
import type { Bucket, Tone } from '../format';
import { busy, chip, failed, loading, menu, replace, seg, tabs, tags as tagList, toast } from '../ui';

type Tab = 'results' | 'checks' | 'setup' | 'history';

/** The status beside the title: where the experiment stands, not the verdict. */
const BUCKET_WORD: Record<Bucket, string> = {
  decide: 'Ready to decide',
  fix: 'Needs a fix',
  running: 'Running',
  soon: 'Upcoming',
  done: 'Finished',
};
const BUCKET_TONE: Record<Bucket, Tone> = { decide: 'win', fix: 'lose', running: 'wait', soon: 'muted', done: 'flat' };
const TONE_ICON: Record<Tone, string> = { win: 'okc', lose: 'alert', hold: 'alert', flat: 'minusc', wait: 'clock', muted: 'info' };

/** A metric's own value: a share as a percent, anything else as a number. */
function fmtValue(v: number | null | undefined, type: string | null): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return '—';
  if (type === 'fraction') return `${(100 * v).toFixed(1)}%`;
  const abs = Math.abs(v);
  return v.toLocaleString('en-US', { maximumFractionDigits: abs >= 100 ? 0 : abs >= 1 ? 2 : 4 });
}

interface Check {
  state: 'ok' | 'bad' | 'warn';
  title: string;
  text: string;
  detail?: string;
  action?: HTMLElement | null;
}

const cap = (t: string): string => t.charAt(0).toUpperCase() + t.slice(1);

export function renderExperiment(session: Session, route: Route, main: HTMLElement): () => void {
  const name = route.parts[0];
  const entry = session.board.experiments.find((e) => e.name === name);
  if (!entry) {
    main.append(
      h('div', { class: 'p-crumbs' }, h('a', { href: '#/' }, 'Experiments')),
      h('h1', { class: 'p-h1' }, name),
      h('div', { class: 'p-card p-empty', style: 'margin-top:16px' }, 'This project has no experiment by that name. It may have been renamed or deleted.'),
    );
    return () => undefined;
  }
  let tab: Tab = ((session.saved ? ['results', 'checks', 'setup'] : ['results', 'checks', 'setup', 'history']).includes(route.parts[1]) ? route.parts[1] : 'results') as Tab;
  let decl: Declaration | null = null;
  /** what this experiment counts (users, clubs, devices…), from its unit key */
  const units = (): { one: string; many: string } => unitWords(decl?.unit_key);
  // the experiment's own look step ("day", "hour", "6 hours", "look" for a schedule)
  const step = (): { one: string; title: string } => stepWords(decl?.cadence);
  /** when a look ends: several a day need the time, or every row of a day reads the same */
  const fmtLook = (ms: number | null): string =>
    (decl?.cadence ?? []).some((c) => c.every_seconds % 86400 !== 0) ? fmtStamp(ms) : fmtDate(ms);
  /** the single noun a point stands for: "day" even under `2d` (a point is still a day's end) */
  const stepNoun = (): string => step().one.replace(/^\d+ /, '').replace(/s$/, '');
  let declError: unknown = null;
  const series = new Map<string, Promise<SeriesReply>>();
  // the Results view: which metric is opened under its row (in the link), which
  // version the overview shows, and whether it lists every metric or the changed
  let openMetric: string | null = route.parts[1] === 'results' && route.parts[2] ? route.parts[2] : null;
  let resArm: string | null = null;
  let chartArm: string | null = null;
  let resFilter: 'all' | 'moved' = 'all';

  const headHost = h('div');
  const jobHost = h('div');
  const cardHost = h('div', { style: 'margin-top:16px' });
  const tabsHost = h('div', { style: 'margin-top:20px' });
  const body = h('div', { style: 'margin-top:16px' });
  main.append(headHost, jobHost, cardHost, tabsHost, body);

  const row = (): ExperimentRow | undefined => session.rows.get(name);
  const over = isOver(entry.status, entry.horizon_ts);
  const testType = (m: string): TestType => entry.comparisons.find((c) => c.metric === m)?.test_type ?? null;
  const declaredOf = (m: string): boolean | undefined => entry.comparisons.find((c) => c.metric === m)?.direction_declared;

  // the false-alarm check (A/A): read once per page; the Checks badge counts the
  // metrics over budget, so it is read on open, not only on the Checks tab
  let calReply: Promise<CalibrationReply> | null = null;
  let calOver = 0;
  function calibration(): Promise<CalibrationReply> {
    calReply ??= session.api<CalibrationReply>(`${session.e(name)}/calibration`).then((reply) => {
      const over = reply.comparisons.filter((c) => c.over_budget).length;
      if (over !== calOver) {
        calOver = over;
        paintTabs();
      }
      return reply;
    });
    return calReply;
  }

  function startJob(jobId: string | null, title: string): void {
    if (!jobId) return;
    clear(jobHost);
    jobHost.appendChild(
      jobStrip(session, jobId, title, (ok) => {
        series.clear();
        session.rows.want([name], true);
        if (ok) toast(`${title}: done.`);
      }),
    );
  }

  // ── heading ──
  function paintHead(j: Judgement): void {
    clear(headHost);
    const prog = progress(entry as Entry);
    const items = [
      session.proposals ? { label: 'Edit config', note: 'Change versions, metrics or dates', run: () => editConfig(session, { name, onSaved: () => window.dispatchEvent(new HashChangeEvent('hashchange')) }) } : null,
      { label: 'Copy summary', note: 'For a chat or a doc', run: () => copySummary(j) },
      session.can('operator')
        ? { label: 'Release the update lock', note: 'Only if an update died mid-way', run: () => void busy(null, async () => startJob(await unlockExperiment(session, name), 'Releasing the lock')) }
        : null,
      session.can('admin')
        ? { label: 'Clean up stored results', note: 'Remove rows the config no longer uses', run: () => void busy(null, async () => startJob(await cleanExperiment(session, name), 'Cleaning up')) }
        : null,
      session.proposals && session.can('admin')
        ? { label: 'Delete experiment', danger: true, run: () => void busy(null, () => deleteExperiment(session, name, () => (window.location.hash = '#/'))) }
        : null,
    ].filter((item): item is NonNullable<typeof item> => item !== null);
    const r = row();
    const ent = entry as Entry;
    // one muted line, like the mockup: question · dates · users · versions · owner · updated
    const meta = [
      ent.description,
      `${fmtSpan(ent.start_ts, ent.horizon_ts)}${prog.over ? ', finished' : prog.text ? `, ${prog.text}` : ''}`,
      decl ? groupsText(decl.control, decl.treatments) : null,
      ent.owner ? `owner ${ent.owner}` : null,
      r?.last_end_ts ? `data up to ${fmtWhen(r.last_end_ts)}` : null,
      ent.status && ent.status !== 'running' ? ent.status : null,
    ].filter((part): part is string => !!part);
    if (!session.saved) headHost.append(h('a', { class: 'p-crumbs', href: '#/' }, '← Experiments'));
    headHost.append(
      h(
        'div',
        { class: 'p-pagehead', style: 'align-items:flex-start' },
        h(
          'div',
          null,
          h(
            'div',
            { style: 'display:flex;gap:12px;align-items:center;flex-wrap:wrap' },
            h('h1', { class: 'p-h1 p-h1-xl' }, name),
            r ? chip(BUCKET_WORD[j.bucket], BUCKET_TONE[j.bucket]) : null,
          ),
        ),
        h(
          'div',
          { style: 'display:flex;gap:8px;align-items:center;flex-wrap:wrap' },
          h('button', { type: 'button', class: 'p-btn p-hide-phone', onclick: () => copySummary(j) }, 'Copy summary'),
          session.saved ? null : downloadButton(),
          session.can('analyst')
            ? h(
                'button',
                {
                  type: 'button',
                  class: 'p-btn p-btn-primary',
                  title: 'Compute the newest results now (an `abk run`)',
                  onclick: (event: Event) =>
                    void busy(event.currentTarget as HTMLElement, async () => startJob(await runExperiment(session, name), 'Updating results')),
                },
                'Update now',
              )
            : null,
          session.saved ? null : menu(items),
        ),
      ),
      // the meta line spans the page, under the title row
      h(
        'div',
        { class: 'p-lead', style: 'margin-top:6px;display:flex;flex-wrap:wrap;gap:4px 8px;align-items:center' },
        h('span', null, meta.join(' · ')),
        tagList(ent.tags, session.saved ? undefined : (tag) => (window.location.hash = `#/?tag=${encodeURIComponent(tag)}`)),
      ),
    );

  }

  /** The saved report of this page: a file that opens the same page offline. */
  function downloadButton(): HTMLElement {
    return h(
      'a',
      {
        class: 'p-btn',
        href: `/report/${encodeURIComponent(session.project)}/${encodeURIComponent(name)}`,
        download: `${name}-report.html`,
        title: 'This page as one HTML file: every tab and metric, readable offline and sendable.',
      },
      icon('download', 14),
      'Download report',
    );
  }

  function metricLink(metric: string): HTMLElement {
    return session.saved ? h('span', null, metric) : h('a', { href: link('metrics', metric) }, metric);
  }

  function copySummary(j: Judgement): void {
    const r = row();
    const text = [
      `${name}: ${j.word}`,
      j.sentence,
      r && r.verdicts.length > 1
        ? r.verdicts
            .filter((v) => (v.role ?? 'vs_control') === 'vs_control')
            .map((v) => `• ${v.pair.t} on ${v.metric}: ${pairWordFor(v.verdict, over, v.effect, declaredOf(v.metric)).word} (${fmtEffect(v.effect, testType(v.metric))})`)
            .join('\n')
        : '',
      session.saved ? `Saved report, ${session.saved.generated_at}` : `${window.location.origin}${window.location.pathname}${window.location.search}${link('e', name)}`,
    ]
      .filter(Boolean)
      .join('\n');
    void navigator.clipboard?.writeText(text).then(
      () => toast('Summary copied.'),
      () => toast('The browser would not copy — select the text instead.'),
    );
  }

  // ── the verdict card ──
  function paintCard(j: Judgement): void {
    clear(cardHost);
    const r = row();
    const ship = (r?.verdicts ?? []).filter(
      (v) => (v.role ?? 'vs_control') === 'vs_control' && v.metric === (entry?.main_metric ?? v.metric),
    );
    cardHost.appendChild(
      h(
        'div',
        { class: 'p-card p-verdict-card' },
        h(
          'div',
          { class: 'p-verdict-main' },
          h(
            'div',
            { class: `p-verdict-word ${j.marker}` },
            h('span', { class: `p-fg-${j.tone}`, style: 'display:inline-flex' }, icon(TONE_ICON[j.tone] ?? 'info', 26)),
            j.word,
            j.detail ? hint(j.detail) : null,
          ),
          j.sentence ? h('p', { class: 'p-verdict-text' }, j.sentence) : null,
          !r && !session.rows.error(name) ? h('p', { class: 'p-muted', style: 'margin:6px 0 0' }, 'Loading the latest result…') : null,
          session.rows.error(name) ? h('p', { class: 'p-error', style: 'margin-top:8px' }, session.rows.error(name) as string) : null,
        ),
        ship.length > 1
          ? h(
              'div',
              { class: 'p-arms', 'aria-label': 'Each version' },
              ship.map((v) => {
                const word = pairWordFor(v.verdict, over, v.effect, declaredOf(v.metric));
                return h(
                  'div',
                  { class: 'p-arm' },
                  h('span', { class: 'p-mono' }, v.pair.t),
                  chip(word.word, word.tone),
                  h('span', { class: `p-mono p-fg-${word.tone}` }, fmtEffect(v.effect, testType(v.metric))),
                  h(
                    'span',
                    { class: 'p-muted p-hide-phone', style: 'font-size:14px' },
                    r?.leader === v.pair.t ? 'the leader' : '',
                  ),
                );
              }),
            )
          : null,
      ),
    );
  }

  // ── tabs ──
  function checks(): Check[] {
    const r = row();
    if (!r) return [];
    const out: Check[] = [];
    if (r.error) out.push({ state: 'bad', title: 'The last update failed', text: 'Results below may be out of date.', detail: r.error });
    out.push(
      r.srm_flag
        ? {
            state: 'bad',
            title: 'Traffic split is off',
            text: `The versions got a different share of ${units().many} than planned. Until that is explained, no result here can be trusted.`,
            detail: `Sample ratio mismatch: chi-square p ${fmtP(r.srm_pvalue)}.`,
          }
        : {
            state: 'ok',
            title: 'Traffic split as planned',
            text: `Each version got the share of ${units().many} it was meant to.`,
            detail: r.srm_pvalue !== null ? `SRM check p ${fmtP(r.srm_pvalue)}.` : undefined,
          },
    );
    out.push(
      r.insufficient
        ? { state: 'warn', title: `Not enough ${units().many} yet`, text: `The latest look has too few ${units().many} per version to compare them.` }
        : { state: 'ok', title: `Enough ${units().many} to compare`, text: `The latest look has enough ${units().many} in every version.` },
    );
    // a rollup's `guardrail_regressed` lists ARMS; the rollup's own metric is
    // the main one, not the safety metric that dropped
    const regressed = [...new Set(r.rollups.flatMap((rollup) => rollup.guardrail_regressed))];
    const guardrails = [...new Set(entry?.comparisons.filter((c) => c.is_guardrail).map((c) => c.metric) ?? [])];
    if (guardrails.length > 0 || r.guardrail_regressed) {
      out.push(
        r.guardrail_regressed
          ? {
              state: 'bad',
              title: 'A safety metric got worse',
              text: regressed.length
                ? `${guardrails.join(', ') || 'A safety metric'} got worse in ${regressed.join(', ')}.`
                : 'One of the metrics that must not drop has dropped.',
              detail: 'Safety metrics are the ones that must not get worse, whatever the main metric does. Open Results and pick the metric to see by how much.',
            }
          : {
              state: 'ok',
              title: 'No safety metric proven worse',
              text: `None got clearly worse (${guardrails.join(', ')}).`,
              detail: 'Not proven worse is not proven safe: Results marks a safety metric that is leaning worse, and says Holds only when its range rules out more harm than its min_effect.',
            },
      );
    }
    if (r.locked) {
      out.push({
        state: 'warn',
        title: 'An update is in progress',
        text: 'Its lock is held. If no update is really running, the lock was left behind and new updates will wait.',
      });
    }
    for (const warning of r.warnings) out.push({ state: 'warn', title: 'Note from the last update', text: warning });
    return out;
  }

  function paintTabs(): void {
    clear(tabsHost);
    const bad = checks().filter((c) => c.state !== 'ok').length + calOver;
    tabsHost.appendChild(
      tabs<Tab>(
        [
          { id: 'results', label: 'Results' },
          { id: 'checks', label: 'Checks', count: bad || null, countClass: 'p-count-bad', hint: 'Can these numbers be trusted?' },
          { id: 'setup', label: 'Setup' },
          ...(session.saved ? [] : [{ id: 'history' as Tab, label: 'History' }]),
        ],
        tab,
        (id) => {
          tab = id;
          history.replaceState(null, '', `${window.location.pathname}${window.location.search}${link('e', name, id)}`);
          paintTabs();
          paintBody();
        },
        'Experiment sections',
      ),
    );
  }

  function paintBody(): void {
    clear(body);
    if (tab === 'results') results();
    else if (tab === 'checks') checksTab();
    else if (tab === 'setup') setup();
    else historyTab();
  }

  function fetchSeries(m: string, control: string, treatment: string): Promise<SeriesReply> {
    const key = `${m}|${treatment}`;
    let found = series.get(key);
    if (!found) {
      found = session.api<SeriesReply>(`${session.e(name)}/series`, {
        query: { metric: m, pair: `${control},${treatment}`, limit: '500' },
      });
      found.catch(() => series.delete(key));
      series.set(key, found);
    }
    return found;
  }

  // the results view: every metric in one reply, read once per page
  let resultsReply: Promise<ResultsReply> | null = null;
  function overview(): Promise<ResultsReply> {
    if (!resultsReply) {
      resultsReply = session.api<ResultsReply>(`${session.e(name)}/results`);
      resultsReply.catch(() => {
        resultsReply = null;
      });
    }
    return resultsReply;
  }

  function results(): void {
    const host = h('div', null, loading());
    body.appendChild(host);
    overview().then(
      (reply) => {
        if (host.isConnected) replace(host, resultsView(reply));
      },
      (err: unknown) => {
        if (host.isConnected) replace(host, failed(err, () => paintBody()));
      },
    );
  }

  /** What a metric's latest look says, in words, by the metric's role. */
  function rowWord(c: ResultsComparison, p: ResultsPair): { word: string; tone: Tone; moved: boolean; tip?: string } {
    if (!p.looks) return { word: 'No data yet', tone: 'muted', moved: false };
    // No declared good way: a clear change is only higher or lower (the default
    // `increase` decided WIN/LOSE and the safety check — neither is a judgement).
    const clear = c.role === 'main' ? p.verdict === 'WIN' || p.verdict === 'LOSE' : (c.role === 'guardrail' && !!p.regressed) || p.significant === true;
    if (c.direction_declared === false && clear) return { ...movedWord(p.effect), moved: true };
    const up = (p.effect ?? 0) > 0;
    const good = up === (c.desired_direction !== 'decrease');
    if (c.role === 'main') {
      const w = pairWord(p.verdict ?? null, over);
      return { ...w, moved: p.verdict === 'WIN' || p.verdict === 'LOSE' };
    }
    if (c.role === 'guardrail' && p.regressed) return { word: 'Got worse', tone: 'lose', moved: true };
    if (c.role === 'guardrail' && p.significant === false && c.direction_declared !== false) return safetyWord(c, p, good);
    if (p.significant === null || p.significant === undefined) return { word: `Too few ${units().many}`, tone: 'wait', moved: false };
    if (p.significant) return good ? { word: 'Better', tone: 'win', moved: true } : { word: 'Worse', tone: 'lose', moved: true };
    return { word: 'No clear change', tone: 'flat', moved: false };
  }

  /**
   * A safety metric whose change is not proven. "Holds" is a claim that harm is
   * ruled out, so it is said only when the interval's bad end stays inside the
   * declared `min_effect`; a not-proven drop is "Leaning worse" — calling a
   * −9% revenue estimate whose interval reaches −27% "Holds" told people it was
   * safe when nothing had been shown.
   */
  function safetyWord(c: ResultsComparison, p: ResultsPair, good: boolean): { word: string; tone: Tone; moved: boolean; tip: string } {
    const range = fmtRange(p.left_bound ?? null, p.right_bound ?? null, c.test_type);
    const worst = c.desired_direction === 'decrease' ? p.right_bound : p.left_bound != null ? -p.left_bound : null;
    if (c.min_effect != null && worst != null && worst <= c.min_effect) {
      return { word: 'Holds', tone: 'flat', moved: false, tip: `Likely ${range}: any harm is smaller than the ${fmtEffect(c.min_effect, c.test_type).replace(/^[+−-]/, '')} you set as meaningful.` };
    }
    if (!good && (p.effect ?? 0) !== 0) {
      return { word: 'Leaning worse', tone: 'wait', moved: false, tip: `Worse so far, not proven: likely ${range}. Wait for more data before calling it safe.` };
    }
    const margin = c.min_effect == null ? ' Set min_effect to say how much harm is acceptable.' : '';
    return { word: 'No harm seen', tone: 'flat', moved: false, tip: `No proven change: likely ${range}, so harm is not ruled out yet.${margin}` };
  }

  const pct = (a: number): string => `${+(a * 100).toFixed(2)}%`;
  const SCHEME: Record<string, string> = { bonferroni: 'Bonferroni', benjamini_hochberg: 'Benjamini-Hochberg', holm: 'Holm', none: 'none' };

  /** How a comparison's level was set, short (the table) and long (the details). */
  function levelText(c: ResultsComparison): { short: string; long: string } {
    const k = c.correction;
    const scheme = SCHEME[k.scheme] ?? k.scheme;
    if (k.opted_out) {
      // Declared, not incidental: a "clear change" here is a 1-in-20 false alarm
      // on its own, and the reader has to know it was left out on purpose.
      const knob = c.role === 'guardrail' ? 'guardrail_correction' : 'secondary_correction';
      return {
        short: `α ${pct(k.alpha)} · no correction`,
        long: `${pct(k.alpha)}, not corrected for the other metrics (${knob}: none) — treat a clear change here as a lead to check, not a result`,
      };
    }
    if (!k.corrected) {
      const why = c.role === 'main' && k.scheme === 'bonferroni' ? ' (the main metric keeps the full level)' : k.scheme === 'none' ? ' (no correction for many metrics)' : '';
      return { short: `α ${pct(k.alpha)}`, long: `${pct(k.alpha)}${why}` };
    }
    if (k.read_time) {
      return {
        short: `${scheme} · ${k.family}`,
        long: `${pct(k.raw_alpha)}, judged with ${scheme} across ${k.family} comparisons — a change must stand out against all of them`,
      };
    }
    return {
      short: `α ${pct(k.alpha)} · ÷${k.divided_by}`,
      long: `${pct(k.alpha)}: ${pct(k.raw_alpha)} divided by ${k.divided_by} (${scheme}), because many metrics are checked at once`,
    };
  }

  /** The groups the experiment splits its units into, for headers and the strip. */
  function groupsText(control: string, treatments: string[]): string {
    return `${treatments.length + 1} groups: ${control} (baseline), ${treatments.join(', ')}`;
  }

  const rangeText = (p: ResultsPair, type: TestType): string =>
    p.left_bound !== null && p.left_bound !== undefined && p.right_bound !== null && p.right_bound !== undefined
      ? `${fmtEffect(p.left_bound, type)} … ${fmtEffect(p.right_bound, type)}`
      : '';

  function resultsView(reply: ResultsReply): HTMLElement {
    const card = h('div', { class: 'p-card' });
    if (!reply.computed) {
      card.appendChild(h('div', { class: 'p-empty' }, 'No results yet. They appear after the first update of this experiment.'));
      return card;
    }
    const treatments = reply.treatments;
    const multi = treatments.length > 1;
    // two groups: the one new version; more: every version unless one is picked
    if (!multi) resArm = treatments[0];
    else if (resArm !== null && !treatments.includes(resArm)) resArm = null;
    const arms = resArm ? [resArm] : treatments;
    const pairOf = (c: ResultsComparison, t: string): ResultsPair => c.pairs.find((p) => p.treatment === t) ?? { treatment: t, looks: 0 };
    const movedMetric = (c: ResultsComparison): boolean => arms.some((t) => rowWord(c, pairOf(c, t)).moved);
    const moved = reply.comparisons.filter(movedMetric).length;
    const latest = reply.comparisons
      .flatMap((c) => c.pairs.map((p) => isoMs(p.end_ts ?? null)))
      .reduce<number | null>((a, b) => (b !== null && (a === null || b > a) ? b : a), null);
    const split = decl?.expected_split ?? {};
    const share = (g: string): string => (split[g] !== undefined ? ` · ${+(split[g] * 100).toFixed(1)}%` : '');

    card.appendChild(
      h(
        'div',
        { class: 'p-card-head' },
        h(
          'div',
          { style: 'flex:1;min-width:220px' },
          h('h2', { class: 'p-h2' }, `Every metric, against ${reply.control}`),
          h('p', { class: 'p-sub' }, `${reply.comparisons.length} metrics, as of ${fmtLook(latest)}. Click a metric for how it moved over time and the details.`),
        ),
        seg(
          [
            { id: 'all', label: `All ${reply.comparisons.length}` },
            { id: 'moved', label: `Changed ${moved}` },
          ],
          resFilter,
          (id) => { resFilter = id as 'all' | 'moved'; paintBody(); },
          'Show',
        ),
      ),
    );
    // the groups, named as in the config; with several new versions they pick
    // which ones the table compares to the baseline
    card.appendChild(
      h(
        'div',
        { class: 'p-res-groups' },
        h('span', { class: 'p-res-groups-label' }, `${treatments.length + 1} groups`, hint(`The groups ${units().many} are split into, by their names in the config. Every change below is a new version against the baseline.`)),
        h('span', { class: 'p-res-arm p-res-arm-base' }, h('b', null, reply.control), ` baseline${share(reply.control)}`),
        multi
          ? seg(
              [{ id: '__all', label: 'All new versions' }, ...treatments.map((t) => ({ id: t, label: `${t}${share(t)}` }))],
              resArm ?? '__all',
              (id) => { resArm = id === '__all' ? null : id; paintBody(); },
              'Compare',
            )
          : h('span', { class: 'p-res-arm' }, h('b', null, treatments[0]), ` new version${share(treatments[0])}`),
      ),
    );

    const groups: Array<{ role: ResultsComparison['role']; title: string; help: string }> = [
      { role: 'main', title: 'Main metric', help: 'Decides the experiment.' },
      { role: 'guardrail', title: 'Safety metrics', help: 'Must not get worse, whatever the main metric does.' },
      { role: 'secondary', title: 'Other metrics', help: 'Context for the decision, not the decision.' },
    ];
    const versionCol = arms.length > 1;
    const COLS = versionCol ? 7 : 6;
    const tbody = h('tbody');
    let shown = 0;
    for (const g of groups) {
      const members = reply.comparisons.filter((c) => c.role === g.role && (resFilter === 'all' || movedMetric(c)));
      if (members.length === 0) continue;
      tbody.appendChild(
        h(
          'tr',
          { class: 'p-res-group' },
          h('td', { colspan: COLS }, h('span', { class: 'p-res-group-title' }, g.title), h('span', { class: 'p-muted' }, ` · ${members.length} · ${g.help}`)),
        ),
      );
      for (const c of members) {
        shown += 1;
        const level = levelText(c);
        const isOpen = openMetric === c.metric;
        const toggle = (): void => {
          openMetric = isOpen ? null : c.metric;
          history.replaceState(
            null,
            '',
            `${window.location.pathname}${window.location.search}${openMetric ? link('e', name, 'results', openMetric) : link('e', name, 'results')}`,
          );
          paintBody();
        };
        const base = c.pairs.find((p) => p.looks);
        arms.forEach((t, i) => {
          const p = pairOf(c, t);
          const w = rowWord(c, p);
          const tone: Tone = c.role === 'main' ? w.tone : w.tone === 'win' || w.tone === 'lose' || w.tone === 'wait' ? w.tone : 'flat';
          const first = i === 0;
          const span = { rowspan: arms.length > 1 ? arms.length : null };
          const tr = h(
            'tr',
            {
              class: `p-res-row${isOpen ? ' p-open' : ''}${first ? '' : ' p-res-more'}`,
              'data-metric': c.metric,
              'data-version': t,
              'aria-expanded': isOpen ? 'true' : 'false',
              onclick: toggle,
            },
            first
              ? h(
                  'td',
                  { ...span, class: 'p-res-namecell' },
                  h('div', { class: 'p-res-name' }, h('span', { class: 'p-res-caret', 'aria-hidden': 'true' }, isOpen ? '▾' : '▸'), c.metric),
                  h(
                    'div',
                    { class: 'p-res-meta', title: `${c.method} · significance level ${level.long}. ${directionMark(c.desired_direction, c.direction_declared).tip}` },
                    `${c.method} · ${level.short} · `,
                    h('span', { class: c.direction_declared === false ? 'p-res-dir p-res-dir-unset' : 'p-res-dir' }, directionMark(c.desired_direction, c.direction_declared).text),
                  ),
                )
              : null,
            first
              ? h('td', { ...span, class: 'p-mono p-num p-hide-phone', 'data-label': reply.control }, base ? fmtValue(base.value_1, c.metric_type) : '—')
              : null,
            versionCol ? h('td', { class: 'p-res-ver', 'data-label': 'Version' }, h('span', { class: 'p-res-arm' }, t)) : null,
            h('td', { class: 'p-mono p-num p-hide-phone', 'data-label': t }, p.looks ? fmtValue(p.value_2, c.metric_type) : '—'),
            h(
              'td',
              { class: 'p-num', 'data-label': 'Change' },
              h('div', { class: `p-mono p-res-change p-fg-${tone}` }, p.looks ? fmtEffect(p.effect ?? null, c.test_type) : '—'),
              p.looks ? h('div', { class: 'p-mono p-res-range' }, rangeText(p, c.test_type)) : null,
            ),
            h(
              'td',
              { class: 'p-res-barcell', 'data-label': 'Likely range', title: p.looks ? `likely ${fmtRange(p.left_bound ?? null, p.right_bound ?? null, c.test_type)}` : '' },
              p.looks ? rangeBar(p.effect ?? null, p.left_bound ?? null, p.right_bound ?? null, null, tone, 150) : null,
            ),
            h('td', { 'data-label': 'Result' }, chip(w.word, w.tone, '', w.tip ?? '')),
          );
          tbody.appendChild(tr);
        });
        if (isOpen) tbody.appendChild(h('tr', { class: 'p-res-detail' }, h('td', { colspan: COLS }, metricDetail(reply, c))));
      }
    }
    if (shown === 0) {
      tbody.appendChild(h('tr', { class: 'p-res-group' }, h('td', { colspan: COLS, class: 'p-muted' }, 'No metric changed clearly yet.')));
    }
    card.appendChild(
      h(
        'div',
        { class: 'p-table-wrap' },
        h(
          'table',
          { class: 'p-table p-res-table' },
          h(
            'thead',
            null,
            h(
              'tr',
              null,
              h('th', null, 'Metric ', hint('The method and the significance level each metric is judged at. With many metrics, the level is corrected (÷ or a family rule) so that some will not look changed by chance.')),
              h('th', { class: 'p-num p-hide-phone' }, reply.control, h('div', { class: 'p-res-th-sub' }, 'baseline')),
              versionCol ? h('th', null, 'Version') : null,
              h('th', { class: 'p-num p-hide-phone' }, versionCol ? 'Value' : arms[0], h('div', { class: 'p-res-th-sub' }, versionCol ? 'new version' : 'new version')),
              h('th', { class: 'p-num' }, 'Change', h('div', { class: 'p-res-th-sub' }, 'likely range')),
              h(
                'th',
                { class: 'p-hide-phone' },
                'Range vs 0 ',
                hint('The dot is the best estimate, the line with caps the likely range, the vertical rule zero. Coloured when the range clears zero; grey when “no difference” is still possible. Each bar is scaled to itself.'),
              ),
              h('th', null, 'Result'),
            ),
          ),
          tbody,
        ),
      ),
    );
    const notes = [...reply.warnings];
    if (reply.srm_flag) notes.unshift('The traffic split is off (see Checks): results are on hold until it is fixed.');
    if (notes.length) card.appendChild(h('div', { class: 'p-foot' }, notes.join(' ')));
    return card;
  }

  /** One metric, opened under its row: every version, day by day, how it is judged. */
  function metricDetail(reply: ResultsReply, c: ResultsComparison): HTMLElement {
    const better = directionSentence(c.desired_direction, c.direction_declared);
    const box = h('div', { class: 'p-res-box' });
    box.appendChild(
      h(
        'p',
        { class: 'p-res-desc' },
        c.description ? `${c.description.replace(/\.$/, '')}. ${better}` : better,
        ' ',
        session.saved ? null : h('a', { class: 'p-link', href: link('metrics', c.metric) }, 'This metric in other experiments →'),
      ),
    );
    // every version against the control (the overview shows one)
    const withData = c.pairs.filter((p) => p.looks);
    const first = withData[0];
    const scale = sharedScale(withData.flatMap((p) => [p.left_bound, p.right_bound, p.effect]));
    box.appendChild(
      h(
        'div',
        { class: 'p-table-wrap' },
        h(
          'table',
          { class: 'p-table p-static p-res-versions' },
          h(
            'thead',
            null,
            h(
              'tr',
              null,
              h('th', null, 'Version'),
              h('th', { class: 'p-num' }, cap(units().many)),
              h('th', { class: 'p-num' }, 'Value'),
              h('th', { class: 'p-num' }, 'Change'),
              h('th', { class: 'p-hide-phone' }, 'Likely range'),
              h('th', null, 'Result'),
            ),
          ),
          h(
            'tbody',
            null,
            first
              ? h(
                  'tr',
                  null,
                  h('td', null, h('span', { class: 'p-mono', style: 'font-weight:600' }, reply.control)),
                  h('td', { class: 'p-mono p-num p-muted' }, fmtInt(first.size_1 ?? null)),
                  h('td', { class: 'p-mono p-num' }, fmtValue(first.value_1, c.metric_type)),
                  h('td', { class: 'p-mono p-num p-muted' }, '—'),
                  h('td', { class: 'p-hide-phone' }, ''),
                  h('td', { class: 'p-muted' }, 'baseline'),
                )
              : null,
            c.pairs.map((p) => {
              if (!p.looks) return h('tr', null, h('td', null, h('span', { class: 'p-mono' }, p.treatment)), h('td', { colspan: 5, class: 'p-muted' }, 'No results yet'));
              const w = rowWord(c, p);
              const tone: Tone = c.role === 'main' ? w.tone : w.tone === 'win' || w.tone === 'lose' || w.tone === 'wait' ? w.tone : 'flat';
              return h(
                'tr',
                null,
                h('td', null, h('span', { class: 'p-mono', style: 'font-weight:600' }, p.treatment)),
                h('td', { class: 'p-mono p-num p-muted' }, fmtInt(p.size_2 ?? null)),
                h('td', { class: 'p-mono p-num' }, fmtValue(p.value_2, c.metric_type)),
                h('td', { class: `p-mono p-num p-fg-${tone}` }, fmtEffect(p.effect ?? null, c.test_type)),
                h(
                  'td',
                  { class: 'p-hide-phone', title: `likely ${fmtRange(p.left_bound ?? null, p.right_bound ?? null, c.test_type)}` },
                  rangeBar(p.effect ?? null, p.left_bound ?? null, p.right_bound ?? null, scale, tone, 180),
                ),
                h('td', null, chip(w.word, w.tone, '', w.tip ?? '')),
              );
            }),
          ),
        ),
      ),
    );
    // day by day, for the version the overview shows
    // the version the table is narrowed to, else the one picked here (the leader first)
    if (resArm) chartArm = resArm;
    if (!chartArm || !reply.treatments.includes(chartArm)) {
      const leader = row()?.leader;
      chartArm = leader && reply.treatments.includes(leader) ? leader : reply.treatments[0];
    }
    const arm = chartArm;
    const pair = c.pairs.find((p) => p.treatment === arm);
    const chartHost = h('div', { class: 'p-res-chart' }, loading());
    box.appendChild(
      h(
        'div',
        { class: 'p-res-sub' },
        h(
          'div',
          { class: 'p-res-subhead' },
          h('h3', { class: 'p-res-h3' }, `${step().title}: ${arm} vs ${reply.control}`),
          reply.treatments.length > 1 && !resArm
            ? seg(reply.treatments.map((t) => ({ id: t, label: t })), arm, (id) => { chartArm = id; paintBody(); }, 'Version on the chart')
            : null,
        ),
        h('p', { class: 'p-sub' }, `Each point uses all data up to that ${stepNoun()}. The band narrows as ${units().many} arrive; once it stays clear of 0, the answer stops changing.`),
        chartHost,
      ),
    );
    if (!pair || !pair.looks) {
      replace(chartHost, h('div', { class: 'p-empty' }, 'No results yet.'));
    } else {
      fetchSeries(c.metric, reply.control, arm).then(
        (s) => {
          if (!chartHost.isConnected) return;
          const pts = s.points.map((q) => ({ x: isoMs(q.end_ts) ?? 0, y: q.effect, lo: q.left_bound, hi: q.right_bound }));
          replace(
            chartHost,
            seriesChart(pts, (v) => fmtEffect(v, c.test_type), {
              marker: entry?.horizon_ts ? { x: entry.horizon_ts, label: 'planned end' } : null,
              height: 220,
            }),
            s.truncated ? h('p', { class: 'p-muted', style: 'margin:6px 0 0;font-size:14px' }, `Showing the latest ${s.points.length} of ${s.total_looks} looks.`) : null,
            emptyStart(pts, units().many),
            moreOverTime(c, s.points, reply.control, arm),
            everyLook(c, s.points, reply.control, arm),
          );
        },
        (err: unknown) => {
          if (chartHost.isConnected) replace(chartHost, failed(err));
        },
      );
    }
    // the method's own notes (a weak CUPED covariate, a zero denominator, …)
    const notes = pair?.warnings ?? [];
    if (notes.length) {
      box.appendChild(
        h(
          'div',
          { class: 'p-res-why' },
          h('h3', { class: 'p-res-h3' }, 'Notes from the method'),
          h('ul', null, notes.map((t) => h('li', null, t))),
        ),
      );
    }
    // how it is judged
    const params = Object.entries(c.method_params ?? {})
      .filter(([k]) => k !== 'seed')
      .map(([k, v]) => `${k}: ${typeof v === 'object' ? JSON.stringify(v) : String(v)}`);
    const level = levelText(c);
    const facts: Array<[string, string, string?]> = [
      ['Method', params.length ? `${c.method} (${params.join(', ')})` : c.method],
      ['Change is measured', c.test_type === 'relative' ? `relative: a share of ${reply.control}’s value` : c.test_type === 'absolute' ? 'absolute: in the metric’s own unit' : '—'],
      ['Significance level', level.long, 'The chance of calling a change when there is none, per metric. Corrected when many metrics are checked at once.'],
      ['p-value', pair?.looks ? fmtP(pair.pvalue) : '—', 'How surprising this change would be if the versions were the same. Below the level ⇒ a clear change.'],
    ];
    if (c.role === 'main') {
      facts.push(['Smallest change it can see now', pair?.mde !== null && pair?.mde !== undefined ? fmtEffect(pair.mde, c.test_type).replace(/^\+/, '±') : '—', 'Changes smaller than this would most likely not show up yet (MDE).']);
      facts.push(['Change worth acting on', c.min_effect !== null ? fmtEffect(c.min_effect, c.test_type).replace(/^\+/, '±') : 'not set', 'min_effect: below it, a settled result reads “no difference” instead of “not clear”.']);
    }
    facts.push(['Looks', pair?.looks ? `${pair.looks}, the latest ${fmtLook(isoMs(pair.end_ts ?? null))}` : '—']);
    if (pair?.ci_kind && pair.ci_kind !== 'fixed') facts.push(['Interval', 'valid at every look (sequential)']);
    box.appendChild(
      h(
        'dl',
        { class: 'p-dl p-res-facts' },
        facts.map(([k, v, help]) => h('div', null, h('dt', null, k, help ? hint(help) : null), h('dd', null, v))),
      ),
    );
    const why = [...(pair?.rationale ?? []), ...(pair?.caveats ?? [])];
    if (why.length) {
      box.appendChild(
        h('div', { class: 'p-res-why' }, h('h3', { class: 'p-res-h3' }, 'Why this verdict'), h('ul', null, why.map((t) => h('li', null, t)))),
      );
    }
    return box;
  }

  /** The details behind the effect chart: what each version measured, the
   *  smallest change it could see, the p-value against the level, how many were
   *  in each group — look by look. Folded: most readers stop at the effect. */
  function moreOverTime(c: ResultsComparison, pts: SeriesPoint[], control: string, arm: string): HTMLElement | null {
    const xs = pts.map((q) => isoMs(q.end_ts) ?? 0);
    const line = (label: string, color: string, get: (q: SeriesPoint) => number | null | undefined, dash = false): LineSeries => ({
      label,
      color,
      dash,
      points: pts.map((q, i) => ({ x: xs[i], y: get(q) ?? null })),
    });
    const has = (get: (q: SeriesPoint) => number | null | undefined): boolean => pts.some((q) => typeof get(q) === 'number' && Number.isFinite(get(q) as number));
    const cards: HTMLElement[] = [];
    const card = (title: string, help: string, chart: SVGElement, legend: Array<[string, string, boolean?]>): void => {
      cards.push(
        h(
          'div',
          { class: 'p-mini' },
          h('div', { class: 'p-mini-head' }, h('span', { class: 'p-mini-title' }, title), hint(help)),
          h(
            'div',
            { class: 'p-mini-legend' },
            legend.map(([label, color, dash]) => h('span', null, h('i', { style: `border-top:2px ${dash ? 'dashed' : 'solid'} ${color}` }), label)),
          ),
          chart,
        ),
      );
    };
    const vfmt = (v: number): string => fmtValue(v, c.metric_type);
    if (has((q) => q.value_1) || has((q) => q.value_2)) {
      const series = [line(control, 'var(--p-flat)', (q) => q.value_1), line(arm, 'var(--p-chart)', (q) => q.value_2)];
      const legend: Array<[string, string, boolean?]> = [[control, 'var(--p-flat)'], [arm, 'var(--p-chart)']];
      // the covariate shares the axis only when it is on the metric's own scale
      // (a 30-day pre-period total beside a daily mean flattens both lines)
      const peak = (get: (q: SeriesPoint) => number | null | undefined): number =>
        Math.max(0, ...pts.map((q) => Math.abs(get(q) ?? 0)).filter(Number.isFinite));
      const scale = Math.max(peak((q) => q.value_1), peak((q) => q.value_2));
      const covScale = Math.max(peak((q) => q.cov_value_1), peak((q) => q.cov_value_2));
      if (has((q) => q.cov_value_1) && scale > 0 && covScale <= 3 * scale && covScale >= scale / 3) {
        series.push(line(`${control}, before the test`, 'var(--p-flat)', (q) => q.cov_value_1, true), line(`${arm}, before the test`, 'var(--p-chart)', (q) => q.cov_value_2, true));
        legend.push(['before the test (CUPED)', 'var(--p-muted)', true]);
      }
      card('What each version measured', `The metric’s value in each group, using all data up to that ${stepNoun()}. Dashed: the same people before the test, which CUPED uses to cancel noise.`, linesChart(series, vfmt, { label: 'Values by version' }), legend);
    }
    if (has((q) => q.mde)) {
      card(
        'Smallest change it could see',
        'The change this many people could reliably detect (MDE). It shrinks as people arrive; a real change smaller than this would most likely read “not clear”.',
        linesChart([line('smallest visible change', 'var(--p-chart)', (q) => q.mde)], (v) => fmtEffect(v, c.test_type).replace(/^\+/, ''), {
          label: 'Smallest visible change',
          ref: c.min_effect !== null && c.min_effect !== undefined ? { y: Math.abs(c.min_effect), label: 'worth acting on' } : null,
        }),
        [['smallest visible change', 'var(--p-chart)']],
      );
    }
    if (has((q) => q.pvalue)) {
      const alpha = pts.map((q) => q.alpha).filter((a): a is number => typeof a === 'number').pop() ?? null;
      card(
        'p-value against the level',
        'Below the dashed line the change is clear at that look. A p-value that dips under it once and comes back is why one look is not the answer.',
        linesChart([line('p-value', 'var(--p-chart)', (q) => q.pvalue)], fmtP, {
          label: 'p-value by look',
          log: true,
          ref: alpha !== null ? { y: alpha, label: `level ${fmtP(alpha)}` } : null,
        }),
        [['p-value', 'var(--p-chart)'], ['significance level', 'var(--p-wait)', true]],
      );
    }
    if (has((q) => q.size_1) || has((q) => q.size_2)) {
      card(
        `${cap(units().many)} in each group`,
        'How many were measured in each group by that day. The groups should grow together in the planned split; a gap that widens is what the split check (SRM) looks for.',
        linesChart([line(control, 'var(--p-flat)', (q) => q.size_1), line(arm, 'var(--p-chart)', (q) => q.size_2)], (v) => fmtInt(Math.round(v)), {
          label: 'Group sizes',
        }),
        [[control, 'var(--p-flat)'], [arm, 'var(--p-chart)']],
      );
    }
    if (!cards.length) return null;
    return h(
      'details',
      { class: 'p-res-more' },
      h('summary', null, 'More over time', h('span', { class: 'p-muted', style: 'font-weight:400' }, ' · values, smallest visible change, p-value, group sizes')),
      h('div', { class: 'p-mini-grid' }, cards),
    );
  }

  /** Every look as a row: the table the old report printed, folded, newest first. */
  function everyLook(c: ResultsComparison, pts: SeriesPoint[], control: string, arm: string): HTMLElement | null {
    if (!pts.length) return null;
    const flag = (v: boolean | number | null | undefined): boolean => v === true || v === 1;
    const rows = pts.slice().reverse();
    return h(
      'details',
      { class: 'p-res-more' },
      h('summary', null, 'Every look', h('span', { class: 'p-muted', style: 'font-weight:400' }, ` · ${pts.length} ${pts.length === 1 ? 'row' : 'rows'}`)),
      h(
        'div',
        { class: 'p-tablewrap p-looks' },
        h(
          'table',
          { class: 'p-table' },
          h(
            'thead',
            null,
            h(
              'tr',
              null,
              h('th', null, 'Up to'),
              h('th', { class: 'p-num' }, control),
              h('th', { class: 'p-num' }, arm),
              h('th', { class: 'p-num' }, 'Change'),
              h('th', { class: 'p-num p-hide-phone' }, 'Likely range'),
              h('th', { class: 'p-num' }, 'p-value'),
              h('th', { class: 'p-num p-hide-phone' }, 'Smallest visible'),
              h('th', { class: 'p-num p-hide-phone' }, `${cap(units().many)}`),
              h('th', null, ''),
            ),
          ),
          h(
            'tbody',
            null,
            rows.map((q) => {
              const clear = flag(q.reject);
              const marks = [
                flag(q.insufficient_data) ? 'too few' : null,
                flag(q.srm_flag) ? 'split off' : null,
              ].filter(Boolean).join(', ');
              return h(
                'tr',
                null,
                h('td', { class: 'p-mono' }, fmtLook(isoMs(q.end_ts))),
                h('td', { class: 'p-mono p-num' }, fmtValue(q.value_1, c.metric_type)),
                h('td', { class: 'p-mono p-num' }, fmtValue(q.value_2, c.metric_type)),
                h('td', { class: 'p-mono p-num', style: clear ? 'font-weight:700' : '' }, fmtEffect(q.effect, c.test_type)),
                h('td', { class: 'p-mono p-num p-hide-phone p-muted' }, fmtRange(q.left_bound, q.right_bound, c.test_type)),
                h('td', { class: 'p-mono p-num' }, fmtP(q.pvalue)),
                h('td', { class: 'p-mono p-num p-hide-phone p-muted' }, typeof q.mde === 'number' ? fmtEffect(q.mde, c.test_type).replace(/^\+/, '±') : '—'),
                h('td', { class: 'p-mono p-num p-hide-phone p-muted' }, `${fmtInt(q.size_1)} / ${fmtInt(q.size_2)}`),
                h('td', { class: 'p-muted', style: 'font-size:13px' }, marks),
              );
            }),
          ),
        ),
      ),
    );
  }

  function checksTab(): void {
    const list = checks();
    if (!row()) {
      body.appendChild(loading());
      return;
    }
    // shown only for an experiment planned on a forecast: did they come?
    const trafficHost = h('li', { hidden: '' });
    session.api<TrafficReply>(`${session.e(name)}/traffic`).then(
      (reply) => paintTraffic(trafficHost, reply),
      () => undefined,
    );
    body.appendChild(
      h(
        'div',
        { class: 'p-card' },
        h(
          'ul',
          { class: 'p-list p-checks' },
          list.map((c) =>
            h(
              'li',
              null,
              icon(c.state === 'ok' ? 'check' : 'alert', 20),
              h(
                'div',
                { style: 'flex:1' },
                h('div', { style: 'font-weight:600' }, h('span', { class: c.state === 'ok' ? 'p-check-ok' : c.state === 'bad' ? 'p-check-bad' : 'p-check-warn' }, c.title), c.detail ? hint(c.detail) : null),
                h('div', { class: 'p-muted', style: 'font-size:14px' }, c.text),
              ),
              c.action ?? null,
            ),
          ),
          trafficHost,
        ),
      ),
    );
    const calHost = h('section', { class: 'p-card p-cal', 'aria-labelledby': 'p-cal-h' }, loading('Reading the false-alarm check…'));
    body.appendChild(calHost);
    calibration().then(
      (reply) => paintCalibration(calHost, reply),
      (err: unknown) => {
        clear(calHost);
        calHost.appendChild(failed(err));
      },
    );
    // color the icons by state
    body.querySelectorAll('.p-checks li').forEach((li, i) => {
      const c = list[i];
      if (c) (li.firstChild as HTMLElement).className = `p-icon ${c.state === 'ok' ? 'p-check-ok' : c.state === 'bad' ? 'p-check-bad' : 'p-check-warn'}`;
    });
  }

  // ── the false-alarm check (A/A calibration) ──
  function paintCalibration(host: HTMLElement, reply: CalibrationReply): void {
    clear(host);
    const pct = (v: number | null | undefined): string => (v === null || v === undefined ? '—' : `${(v * 100).toFixed(1)}%`);
    const rows = reply.comparisons;
    const measured = rows.filter((c) => c.cell !== null);
    const newest = measured
      .map((c) => isoMs(c.checked_at))
      .filter((v): v is number => v !== null)
      .sort((a, b) => b - a)[0];
    const budget = rows.find((c) => c.budget !== null)?.budget ?? null;
    const alpha = rows[0]?.alpha ?? null;
    const iterations = measured.find((c) => c.cell?.iterations)?.cell?.iterations ?? null;
    const canRun = session.can('analyst');
    const run = canRun
      ? h(
          'button',
          {
            type: 'button',
            class: 'p-btn',
            title: `Runs abk validate on this experiment: fake A/A tests on its own ${units().many}. A few minutes; results are not touched.`,
            onclick: (event: Event) =>
              void busy(event.currentTarget as HTMLElement, async () => {
                const job = await validateExperiment(session, name);
                if (!job) return;
                clear(jobHost);
                jobHost.appendChild(
                  jobStrip(session, job, 'Checking false alarms', (ok) => {
                    calReply = null;
                    if (ok) toast('False-alarm check: done.');
                    if (tab === 'checks') paintBody();
                  }),
                );
              }),
          },
          measured.length ? 'Check again' : 'Run the check',
        )
      : null;
    const about =
      `abkit splits this experiment's own ${units().many} into fake groups many times, where there is nothing to find, and counts how often each metric still finds a difference. If it happens too often, a verdict on that metric may be noise.`;
    host.appendChild(
      h(
        'div',
        { class: 'p-card-head' },
        h(
          'div',
          { style: 'flex:1 1 320px;min-width:0' },
          h('h2', { id: 'p-cal-h', class: 'p-h2' }, 'Can these verdicts be trusted?', hint(about)),
          h(
            'div',
            { class: 'p-sub' },
            newest
              ? [
                  `Checked ${fmtDate(newest)}`,
                  iterations ? `${fmtInt(iterations)} fake tests on this experiment's own ${units().many}` : null,
                  alpha !== null ? `at α ${+(alpha * 100).toFixed(2)}%` : null,
                ]
                  .filter(Boolean)
                  .join(' · ')
              : 'False-alarm check (A/A)',
          ),
        ),
        run,
      ),
    );
    if (measured.length === 0) {
      const mismatch = rows.find((c) => c.state === 'alpha_mismatch');
      host.appendChild(
        h(
          'div',
          { class: 'p-cal-empty' },
          h('span', { class: 'p-icon' }, icon('clock', 22)),
          h(
            'div',
            null,
            h('div', { class: 'p-cal-title' }, mismatch ? 'Checked at another error rate' : 'Not checked yet'),
            h(
              'div',
              null,
              mismatch
                ? `The last check ran at α ${pct(mismatch.calibrated_alpha)}; this experiment now tests at α ${pct(mismatch.alpha)}. Run it again for the current setting.`
                : `abkit can run fake tests on this experiment’s own ${units().many}, where there is nothing to find, and count how often each metric still “finds” a difference. If that happens too often, a win on that metric may be noise. It takes a few minutes and does not touch the results.`,
            ),
            canRun ? null : h('div', { class: 'p-muted', style: 'font-size:14px;margin-top:4px' }, session.saved ? 'It had not been run when this report was saved (`abk validate`).' : 'An analyst can start it here, or run `abk validate`.'),
          ),
        ),
      );
      return;
    }

    // one sentence on top: how many metrics can be trusted, and what to do
    const over = rows.filter((c) => c.over_budget);
    const unchecked = rows.filter((c) => c.cell === null);
    const fix = over.find((c) => c.alternatives.some((a) => a.recommended && !a.over_budget));
    const recommended = (c: CalibrationComparison) => c.alternatives.find((a) => a.recommended && !a.over_budget) ?? null;
    let state: 'ok' | 'bad' | 'warn' = over.length ? 'bad' : unchecked.length ? 'warn' : 'ok';
    const trusted = rows.length - over.length - unchecked.length;
    const title = state === 'ok' ? `All ${rows.length === 1 ? 'metrics' : rows.length + ' metrics'} can be trusted` : `${trusted} of ${rows.length} metrics can be trusted`;
    let text: string;
    if (over.length) {
      const c = over[0];
      const better = fix ? recommended(fix) : null;
      text = `${c.metric} “found” a difference in ${pct(c.fpr)} of fake tests, where ${pct(c.budget)} is the limit, so its verdict may be noise.`;
      if (over.length > 1) text += ` Also over the limit: ${over.slice(1).map((x) => x.metric).join(', ')}.`;
      if (better && fix) text += ` ${better.method} passed the same check on ${fix.metric}: consider switching to it.`;
    } else if (unchecked.length) {
      text = `Not checked at this setting yet: ${unchecked.map((c) => c.metric).join(', ')}.`;
    } else {
      text = `In fake tests with nothing to find, each metric raised a false alarm no more often than the ${pct(budget)} limit.`;
    }
    if (state === 'ok' && reply.family?.over_budget) state = 'warn';
    const tone = state === 'ok' ? 'p-check-ok' : state === 'bad' ? 'p-check-bad' : 'p-check-warn';
    host.appendChild(
      h(
        'div',
        { class: 'p-cal-sum' },
        h('span', { class: `p-icon ${tone}` }, icon(state === 'ok' ? 'check' : 'alert', 22)),
        h('div', null, h('div', { class: 'p-cal-title' }, title), h('div', null, text)),
      ),
    );

    // the table: a column only when some row measured it (power and coverage need
    // a check that planted an effect, `abk validate --inject-effect`)
    const cells = rows.map((c) => c.cell).filter((c): c is NonNullable<typeof c> => c !== null);
    const injected = cells.find((c) => c.injected_effect !== null)?.injected_effect ?? null;
    const hasPower = cells.some((c) => c.power !== null);
    const hasCov = cells.some((c) => c.coverage !== null);
    const hasMde = cells.some((c) => c.achieved_mde !== null);
    const lim = budget !== null ? pct(budget) : 'the limit';
    const cols: Array<[string, string, boolean]> = [
      ['Metric · method', 'The metric and the method this experiment uses for it.', false],
      ['False alarms', `How often the metric showed a difference in fake A/A tests, where there is none, looking once at the planned end. Should stay under ${lim} (α × 1.5 unless the project sets its own budget).`, false],
      [`If checked every ${step().one}`, `The same, if you stopped at the first ${stepNoun()} the result looked significant. abkit waits for a stable result, so this is the worst case. Always-valid intervals (sequential) bring it back near α.`, true],
      ...(hasPower ? ([[`Catches a real ${injected !== null ? fmtEffect(injected, 'relative') : 'change'}`, 'How often a real change was found when abkit planted one in the fake tests (power).', true]] as Array<[string, string, boolean]>) : []),
      ...(hasMde ? ([['Smallest change it sees', `The smallest change found 80% of the time with this many ${units().many} (achieved MDE).`, true]] as Array<[string, string, boolean]>) : []),
      ...(hasCov ? ([['Range holds the truth', 'How often the likely range contained the planted change. Should be close to 95%.', true]] as Array<[string, string, boolean]>) : []),
      ['Verdict', 'Trustworthy: false alarms within the limit. Too many false alarms: treat wins and losses on this metric with care.', false],
    ];
    const bar = (v: number | null, limit: number | null, bad: boolean): HTMLElement => {
      const scale = Math.max(0.25, (limit ?? 0.075) * 2, v ?? 0);
      const w = v === null ? 0 : Math.min(100, (v / scale) * 100);
      const mark = limit === null ? null : Math.min(100, (limit / scale) * 100);
      return h(
        'div',
        { class: 'p-cal-bar', role: 'img', 'aria-label': `false alarms ${pct(v)}${limit !== null ? `, limit ${pct(limit)}` : ''}` },
        h('span', { class: bad ? 'p-cal-fill p-cal-fill-bad' : 'p-cal-fill', style: `width:${w.toFixed(1)}%` }),
        mark === null ? null : h('span', { class: 'p-cal-mark', style: `left:${mark.toFixed(1)}%` }),
      );
    };
    const body2 = h('tbody', null);
    for (const c of rows) {
      const cell = c.cell;
      const bad = !!c.over_budget;
      const word =
        c.state === 'alpha_mismatch'
          ? chip('Checked at another α', 'wait', '', `Checked at α ${pct(c.calibrated_alpha)}, now α ${pct(c.alpha)}`)
          : cell === null
            ? chip('Not checked', 'muted')
            : bad
              ? chip('Too many false alarms', 'lose')
              : chip('Trustworthy', 'win');
      const peekOver = cell?.peeking_fpr !== null && cell?.peeking_fpr !== undefined && c.budget !== null && cell.peeking_fpr > c.budget;
      const tds: Array<HTMLElement> = [
        h('td', null, h('div', { style: 'font-weight:600' }, metricLink(c.metric)), h('div', { class: 'p-mono p-muted', style: 'font-size:13px' }, c.method)),
        h(
          'td',
          { class: 'p-cal-fpr' },
          cell === null
            ? h('span', { class: 'p-muted' }, '—')
            : [
                h('div', { class: `p-mono ${bad ? 'p-check-bad' : 'p-check-ok'}`, style: 'font-weight:600' }, pct(cell.fpr)),
                bar(cell.fpr, c.budget, bad),
                c.budget !== null ? h('div', { class: 'p-muted', style: 'font-size:12px' }, `should be ≤ ${pct(c.budget)}`) : null,
              ],
        ),
        h(
          'td',
          { class: 'p-num p-mono' },
          h('div', { class: peekOver ? 'p-check-warn' : '' }, pct(cell?.peeking_fpr)),
          cell?.peeking_fpr_sequential != null ? h('div', { class: 'p-check-ok', style: 'font-size:12px' }, `→ ${pct(cell.peeking_fpr_sequential)} always-valid`) : null,
        ),
      ];
      if (hasPower) tds.push(h('td', { class: 'p-num p-mono' }, pct(cell?.power)));
      if (hasMde) tds.push(h('td', { class: 'p-num p-mono' }, cell?.achieved_mde != null ? `±${fmtEffect(cell.achieved_mde, testType(c.metric)).replace(/^[+−-]/, '')}` : '—'));
      if (hasCov) tds.push(h('td', { class: 'p-num p-mono' }, pct(cell?.coverage)));
      tds.push(h('td', null, word));
      tds.forEach((td, i) => td.setAttribute('data-label', cols[i][0]));
      body2.appendChild(h('tr', null, tds));

      // a failing metric opens the other methods the check scored on it
      if (bad && c.alternatives.length) {
        const better = recommended(c);
        body2.appendChild(
          h(
            'tr',
            { class: 'p-cal-alt-row' },
            h(
              'td',
              { colspan: String(cols.length) },
              h(
                'div',
                { class: 'p-cal-alt' },
                h('div', { style: 'font-weight:600;font-size:14px' }, `Other methods checked for ${c.metric}`),
                c.alternatives.map((a) =>
                  h(
                    'div',
                    { class: 'p-cal-alt-line' },
                    h('span', { class: 'p-mono', style: 'font-weight:600;min-width:150px' }, a.method ?? '?'),
                    h('span', null, 'false alarms ', h('b', { class: `p-mono ${a.over_budget ? 'p-check-bad' : 'p-check-ok'}` }, pct(a.fpr))),
                    a.achieved_mde != null
                      ? h('span', { class: 'p-muted' }, 'sees changes from ', h('span', { class: 'p-mono' }, `±${fmtEffect(a.achieved_mde, testType(c.metric)).replace(/^[+−-]/, '')}`))
                      : null,
                    a.recommended ? chip('Recommended', 'win') : null,
                    a.recommended && a.rationale ? h('span', { class: 'p-muted', style: 'font-size:13px' }, a.rationale) : null,
                  ),
                ),
                better
                  ? h(
                      'div',
                      { style: 'margin-top:8px;display:flex;gap:10px;align-items:center;flex-wrap:wrap' },
                      session.proposals
                        ? h('button', { type: 'button', class: 'p-btn p-btn-sm', onclick: () => editConfig(session, { name, onSaved: () => window.dispatchEvent(new HashChangeEvent('hashchange')) }) }, `Propose switching to ${better.method}`)
                        : null,
                      h(
                        'span',
                        { class: 'p-muted', style: 'font-size:13px' },
                        session.proposals
                          ? `Opens the config; set ${c.metric}’s method to ${better.method}. Results under the new method start a new series.`
                          : `To switch, set ${c.metric}’s method to ${better.method} in the experiment config. Results under the new method start a new series.`,
                      ),
                    )
                  : null,
              ),
            ),
          ),
        );
      }
    }
    host.appendChild(
      h(
        'div',
        { class: 'p-table-wrap' },
        h(
          'table',
          { class: 'p-table p-static p-cal-table' },
          h('thead', null, h('tr', null, cols.map(([label, tip, num]) => h('th', { class: num ? 'p-num' : null }, label, hint(tip))))),
          body2,
        ),
      ),
    );

    const fam = reply.family;
    if (fam && fam.fwer !== null) {
      host.appendChild(
        h(
          'div',
          { class: 'p-cal-fam' },
          h('b', null, 'All metrics together'),
          h(
            'span',
            null,
            'chance that at least one shows a false winner: ',
            h('b', { class: `p-mono ${fam.over_budget ? 'p-check-bad' : 'p-check-ok'}` }, pct(fam.fwer)),
            fam.budget !== null ? h('span', { class: 'p-muted' }, ` (should be ≤ ${pct(fam.budget)}${fam.correction ? `, ${fam.correction.charAt(0).toUpperCase()}${fam.correction.slice(1)} correction` : ''})`) : null,
          ),
          hint(`In the fake tests, how often at least one of the ${fam.n_metrics ?? 'checked'} metrics showed a false winner at the same time. This is what the shared error budget is about.`),
        ),
      );
    }
    if (reply.caveats.length) host.appendChild(h('div', { class: 'p-cal-fam p-muted' }, reply.caveats.join(' ')));
  }

  function paintTraffic(host: HTMLElement, reply: TrafficReply): void {
    const c = reply.check;
    if (!c) return;
    // nothing to compare yet is neither good nor bad: a neutral clock, no colour
    const state = c.status === 'behind' ? 'warn' : c.status === 'ahead' || c.status === 'on_track' ? 'ok' : 'wait';
    const tone = state === 'ok' ? 'p-check-ok' : state === 'warn' ? 'p-check-warn' : '';
    const title =
      c.status === 'behind'
        ? `Fewer ${units().many} came than forecast`
        : c.status === 'ahead'
          ? `More ${units().many} came than forecast`
          : c.status === 'on_track'
            ? 'People came as forecast'
            : 'Traffic forecast: too early to compare';
    const f = c.forecast;
    const shape = f.per_day !== undefined ? `${fmtInt(f.per_day)} a day` : `${fmtInt(f.total ?? 0)} over ${f.days} days`;
    const forecastWords = `Forecast: ${shape}${f.note ? ` (${f.note})` : ''}${c.share < 1 ? `, ${Math.round(c.share * 100)}% see the change` : ''}.`;
    clear(host);
    host.removeAttribute('hidden');
    host.append(
      h('span', { class: `p-icon ${tone}` }, icon(state === 'ok' ? 'check' : state === 'warn' ? 'alert' : 'clock', 20)),
      h(
        'div',
        { style: 'flex:1' },
        h('div', { style: 'font-weight:600' }, h('span', { class: tone }, title), hint(`${forecastWords} The ${units().many} counted are everyone in every version at each look.`)),
        h('div', { class: 'p-muted', style: 'font-size:14px' }, c.words),
        c.ratio !== null && c.came !== null && c.expected !== null
          ? h(
              'div',
              { class: 'p-traffic-bar', title: `${fmtInt(c.came)} of ${fmtInt(c.expected)}` },
              h('span', { class: state === 'ok' ? 'p-traffic-came' : 'p-traffic-came p-traffic-short', style: `width:${Math.min(100, c.ratio * 100).toFixed(1)}%` }),
            )
          : null,
      ),
    );
  }

  function setup(): void {
    if (!decl) {
      body.appendChild(declError ? failed(declError) : loading());
      return;
    }
    const d = decl;
    const split = Object.entries(d.expected_split)
      .map(([k, v]) => `${k} ${Math.round(v * 100)}%`)
      .join(' · ');
    const pair = (k: string, v: Node | string): HTMLElement => h('div', null, h('dt', null, k), h('dd', null, v));
    body.appendChild(
      h(
        'div',
        { class: 'p-card' },
        h(
          'dl',
          { class: 'p-dl' },
          pair('Question', d.description ?? '—'),
          pair('Owner', d.owner ?? '—'),
          ...(d.external_id ? [pair('Launch id', d.external_id)] : []),
          pair('Versions', `${d.variants.join(', ')} — control: ${d.control}`),
          pair('Planned split', split),
          pair('Dates', `${fmtSpan(isoMs(d.start), isoMs(d.horizon))} (${d.timezone})`),
          ...(d.cadence?.length ? [pair('New result', cadenceText(d.cadence))] : []),
          pair('Unit', d.unit_key),
          pair(
            'Metrics',
            h(
              'div',
              null,
              d.comparisons.map((c) =>
                h(
                  'div',
                  null,
                  metricLink(c.metric),
                  h('span', { class: 'p-muted' }, ` · ${c.role === 'guardrail' ? 'safety' : c.role} · ${c.method}`),
                  hint(`Tested at α ${c.effective_alpha ?? '—'}; ${directionSentence(c.desired_direction, c.direction_declared).replace(/\.$/, '').replace(/^./, (x) => x.toLowerCase())}${c.min_effect !== null ? `; smallest change that matters ${c.min_effect}` : ''}.`),
                ),
              ),
            ),
          ),
          pair('Error rate', h('span', null, `α ${d.alpha} · ${d.correction} correction`, hint('The chance of calling a difference that is not there, and how it is split across several metrics and versions.'))),
          pair('Peeking', d.sequential ? 'Safe to read early (always-valid intervals)' : 'Read at the planned end'),
          pair('Tags', d.tags.length ? d.tags.join(', ') : '—'),
        ),
        h(
          'div',
          { class: 'p-foot' },
          session.proposals ? h('button', { type: 'button', class: 'p-btn', onclick: () => editConfig(session, { name }) }, 'Edit config') : null,
          session.saved ? null : downloadButton(),
        ),
      ),
    );
  }

  function historyTab(): void {
    const host = h('div', { class: 'p-card' }, loading());
    body.appendChild(host);
    const jobs = session.api<{ jobs: JobRecord[] }>(`${session.p}/jobs`, { query: { limit: '100' } }).catch(() => ({ jobs: [] as JobRecord[] }));
    const audit = session.can('analyst')
      ? session.api<{ events: AuditEvent[] }>(`${session.p}/audit`, { query: { limit: '200' } }).catch(() => ({ events: [] as AuditEvent[] }))
      : Promise.resolve({ events: [] as AuditEvent[] });
    void Promise.all([jobs, audit]).then(([j, a]) => {
      clear(host);
      type Item = { at: number | null; text: string; who: string | null; tone: 'win' | 'lose' | 'muted' };
      const items: Item[] = [
        ...j.jobs
          .filter((job) => job.experiment === name)
          .map((job) => ({
            at: isoMs(job.started_at),
            text: `${job.kind === 'run' ? 'Update' : job.kind} — ${job.status}${job.outcome ? ` (${job.outcome})` : ''}`,
            who: job.actor,
            tone: (job.status === 'failed' ? 'lose' : job.status === 'done' ? 'win' : 'muted') as Item['tone'],
          })),
        ...a.events
          .filter((event) => event.target === name && !['run', 'validate'].includes(event.action) && !event.action.startsWith('preview_'))
          .map((event) => ({
            at: isoMs(event.at),
            text: `${event.action.replace(/_/g, ' ')} — ${event.outcome}${event.error ? `: ${event.error}` : ''}`,
            who: event.actor,
            tone: (event.outcome === 'ok' ? 'muted' : 'lose') as Item['tone'],
          })),
      ].sort((x, y) => (y.at ?? 0) - (x.at ?? 0));
      if (items.length === 0) {
        host.appendChild(h('div', { class: 'p-empty' }, 'Nothing recorded for this experiment on this server yet.'));
        return;
      }
      host.appendChild(
        h(
          'ul',
          { class: 'p-list' },
          items.map((item) =>
            h(
              'li',
              null,
              h('span', { class: 'p-muted', style: 'min-width:110px;font-size:14px' }, item.at ? `${fmtDate(item.at)} ${fmtWhen(item.at)}` : '—'),
              h('span', { class: `p-fg-${item.tone}`, style: 'flex:1' }, item.text),
              h('span', { class: 'p-muted', style: 'font-size:14px' }, item.who ?? ''),
            ),
          ),
        ),
      );
    });
  }

  function paintAll(): void {
    const j = judge(entry as Entry, row());
    paintHead(j);
    paintCard(j);
    paintTabs();
    paintBody();
  }

  session.api<Declaration>(session.e(name)).then(
    (reply) => {
      decl = reply;
      paintAll();
    },
    (err: unknown) => {
      declError = err;
      paintAll();
    },
  );
  session.rows.want([name]);
  paintAll();
  calibration().catch(() => undefined);
  let lastRow = row();
  return session.rows.subscribe(() => {
    if (row() === lastRow) return;
    lastRow = row();
    const j = judge(entry as Entry, row());
    paintHead(j);
    paintCard(j);
    paintTabs();
    if (tab !== 'results' || !body.firstChild) paintBody();
  });
}

/** The chart starts at the first look with an estimate; say why the days before it are not drawn. */
function emptyStart(pts: Array<{ x: number; y: number | null }>, many: string): HTMLElement | null {
  const first = pts.findIndex((p) => p.y !== null);
  if (first <= 0) return null;
  const d = new Date(pts[first].x);
  const day = `${d.getDate()} ${['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'][d.getMonth()]}`;
  return h(
    'p',
    { class: 'p-muted', style: 'margin:6px 0 0;font-size:14px' },
    `No estimate before ${day}: the first ${first} ${first === 1 ? 'look' : 'looks'} had nothing to measure yet (a metric that needs days to mature, or too few ${many}).`,
  );
}
