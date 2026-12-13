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
import { rangeBar, seriesChart, sharedScale } from '../charts';
import { clear, h, hint, icon, message } from '../dom';
import {
  type Judgement,
  fmtDate,
  fmtEffect,
  fmtInt,
  fmtP,
  fmtRange,
  fmtWhen,
  isoMs,
  judge,
  isOver,
  pairWord,
  progress,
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
  MetricSummary,
  SeriesReply,
  TestType,
} from '../types';
import type { Bucket, Tone } from '../format';
import { busy, chip, failed, loading, menu, seg, tabs, tags as tagList, toast } from '../ui';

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
  let tab: Tab = (['results', 'checks', 'setup', 'history'].includes(route.parts[1]) ? route.parts[1] : 'results') as Tab;
  let decl: Declaration | null = null;
  let declError: unknown = null;
  const series = new Map<string, Promise<SeriesReply>>();
  let metric = entry.main_metric ?? entry.comparisons[0]?.metric ?? '';
  let arm: string | null = null;

  const headHost = h('div');
  const jobHost = h('div');
  const cardHost = h('div', { style: 'margin-top:16px' });
  const tabsHost = h('div', { style: 'margin-top:20px' });
  const body = h('div', { style: 'margin-top:16px' });
  main.append(headHost, jobHost, cardHost, tabsHost, body);

  const row = (): ExperimentRow | undefined => session.rows.get(name);
  let metricList: Promise<MetricSummary[]> | null = null;
  const metricInfo = (m: string): Promise<MetricSummary | undefined> => {
    metricList ??= session.api<{ metrics: MetricSummary[] }>(`${session.p}/metrics`).then(
      (reply) => reply.metrics,
      () => [],
    );
    return metricList.then((list) => list.find((x) => x.name === m));
  };
  const over = isOver(entry.status, entry.horizon_ts);
  const testType = (m: string): TestType => entry.comparisons.find((c) => c.metric === m)?.test_type ?? null;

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
      `${fmtDate(ent.start_ts)} → ${fmtDate(ent.horizon_ts)}${prog.over ? ', finished' : prog.text ? `, ${prog.text}` : ''}`,
      decl ? `${decl.control} + ${decl.treatments.length} new version${decl.treatments.length === 1 ? '' : 's'}` : null,
      ent.owner ? `owner ${ent.owner}` : null,
      r?.last_end_ts ? `data up to ${fmtWhen(r.last_end_ts)}` : null,
      ent.status && ent.status !== 'running' ? ent.status : null,
    ].filter((part): part is string => !!part);
    headHost.append(
      h('a', { class: 'p-crumbs', href: '#/' }, '← Experiments'),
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
          h('a', { class: 'p-btn', href: `/report/${encodeURIComponent(session.project)}/${encodeURIComponent(name)}`, target: '_blank', rel: 'noopener' }, 'Full report', icon('external', 14)),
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
          menu(items),
        ),
      ),
      // the meta line spans the page, under the title row
      h(
        'div',
        { class: 'p-lead', style: 'margin-top:6px;display:flex;flex-wrap:wrap;gap:4px 8px;align-items:center' },
        h('span', null, meta.join(' · ')),
        tagList(ent.tags, (tag) => (window.location.hash = `#/?tag=${encodeURIComponent(tag)}`)),
      ),
    );

  }

  function copySummary(j: Judgement): void {
    const r = row();
    const text = [
      `${name}: ${j.word}`,
      j.sentence,
      r && r.verdicts.length > 1
        ? r.verdicts
            .filter((v) => (v.role ?? 'vs_control') === 'vs_control')
            .map((v) => `• ${v.pair.t} on ${v.metric}: ${pairWord(v.verdict, over).word} (${fmtEffect(v.effect, testType(v.metric))})`)
            .join('\n')
        : '',
      `${window.location.origin}${window.location.pathname}${window.location.search}${link('e', name)}`,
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
                const word = pairWord(v.verdict, over);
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
            text: 'The versions got a different share of users than planned. Until that is explained, no result here can be trusted.',
            detail: `Sample ratio mismatch: chi-square p ${fmtP(r.srm_pvalue)}.`,
          }
        : {
            state: 'ok',
            title: 'Traffic split as planned',
            text: 'Each version got the share of users it was meant to.',
            detail: r.srm_pvalue !== null ? `SRM check p ${fmtP(r.srm_pvalue)}.` : undefined,
          },
    );
    out.push(
      r.insufficient
        ? { state: 'warn', title: 'Not enough users yet', text: 'The latest look has too few users per version to compare them.' }
        : { state: 'ok', title: 'Enough users to compare', text: 'The latest look has enough users in every version.' },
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
          : { state: 'ok', title: 'Safety metrics hold', text: `None got worse (${guardrails.join(', ')}).` },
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
          { id: 'history', label: 'History' },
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

  function fetchSeries(m: string, treatment: string): Promise<SeriesReply> {
    const key = `${m}|${treatment}`;
    let found = series.get(key);
    if (!found) {
      const control = decl?.control ?? '';
      found = session.api<SeriesReply>(`${session.e(name)}/series`, {
        query: { metric: m, pair: `${control},${treatment}`, limit: '500' },
      });
      found.catch(() => series.delete(key));
      series.set(key, found);
    }
    return found;
  }

  function results(): void {
    if (!decl) {
      body.appendChild(declError ? failed(declError) : loading());
      return;
    }
    const d = decl;
    const comps = d.comparisons.slice().sort((a, b) => (a.role === 'main' ? -1 : b.role === 'main' ? 1 : 0));
    if (!comps.some((c) => c.metric === metric)) metric = comps[0]?.metric ?? '';
    const roleLabel = (role: string): string => (role === 'main' ? ' · main' : role === 'guardrail' ? ' · safety' : '');
    const versions = h('div', { class: 'p-card' });
    const daily = h('div', { class: 'p-card', style: 'margin-top:16px' });
    body.append(versions, daily);

    const metricSeg = seg(
      comps.map((c) => ({ id: c.metric, label: `${c.metric}${roleLabel(c.role)}` })),
      metric,
      (id) => {
        metric = id;
        paintBody();
      },
      'Metric',
    );
    const subtitle = h('p', { class: 'p-sub' }, '');
    const compNow = comps.find((c) => c.metric === metric);
    const better = compNow?.desired_direction === 'decrease' ? 'Lower is better.' : 'Higher is better.';
    subtitle.textContent = better;
    void metricInfo(metric).then((info) => {
      if (info?.description) subtitle.textContent = `${info.description}. ${better}`.replace('.. ', '. ');
    });
    versions.append(
      h('div', { class: 'p-card-head' }, h('div', { style: 'flex:1;min-width:200px' }, h('h2', { class: 'p-h2' }, 'Each version vs control'), subtitle), metricSeg),
    );
    const tableHost = h('div', null, loading());
    versions.appendChild(tableHost);
    const type = testType(metric);
    const comp = comps.find((c) => c.metric === metric);
    void Promise.all([Promise.allSettled(d.treatments.map((t) => fetchSeries(metric, t))), metricInfo(metric)]).then(([settled, found]) => {
      if (!tableHost.isConnected) return;
      const info = { type: found?.type ?? null };
      clear(tableHost);
      const latest = settled.map((s) => (s.status === 'fulfilled' ? s.value.points[s.value.points.length - 1] : undefined));
      const scale = sharedScale(latest.flatMap((p) => (p ? [p.left_bound, p.right_bound, p.effect] : [])));
      const verdictFor = (t: string): string | null =>
        row()?.verdicts.find((v) => v.metric === metric && v.pair.t === t && (v.role ?? 'vs_control') === 'vs_control')?.verdict ?? null;
      tableHost.appendChild(
        h(
          'div',
          { class: 'p-table-wrap' },
          h(
            'table',
            { class: 'p-table', style: 'min-width:560px' },
            h(
              'thead',
              null,
              h(
                'tr',
                null,
                h('th', null, 'Version'),
                h('th', { class: 'p-num p-hide-phone' }, 'Users'),
                h('th', { class: 'p-num p-hide-phone' }, 'Value'),
                h('th', { class: 'p-num' }, 'Change'),
                h('th', { style: 'width:300px' }, 'Likely range ', hint(`Where the true change most likely is (a ${comp?.effective_alpha ? `${(100 * (1 - comp.effective_alpha)).toFixed(1)}%` : ''} confidence interval). If it crosses the dashed zero line, no difference is ruled out.`)),
                comp?.role === 'main' ? h('th', null, 'Verdict') : null,
              ),
            ),
            h(
              'tbody',
              null,
              (() => {
                // the baseline row: control's own users and value
                const first = latest.find((p) => p !== undefined);
                return first
                  ? h(
                      'tr',
                      { style: 'cursor:default' },
                      h('td', null, h('span', { class: 'p-mono', style: 'font-weight:600' }, d.control)),
                      h('td', { class: 'p-mono p-num p-hide-phone p-muted' }, fmtInt(first.size_1)),
                      h('td', { class: 'p-mono p-num p-hide-phone' }, fmtValue(first.value_1, info.type)),
                      h('td', { class: 'p-mono p-num p-muted' }, '—'),
                      h('td', null, ''),
                      comp?.role === 'main' ? h('td', { class: 'p-muted', style: 'font-size:14px' }, 'baseline') : null,
                    )
                  : null;
              })(),
              d.treatments.map((t, i) => {
                const s = settled[i];
                const point = latest[i];
                if (s.status === 'rejected') {
                  return h('tr', null, h('td', null, h('span', { class: 'p-mono' }, t)), h('td', { colspan: 5, class: 'p-fg-lose' }, message(s.reason)));
                }
                if (!point) {
                  return h('tr', null, h('td', null, h('span', { class: 'p-mono' }, t)), h('td', { colspan: 5, class: 'p-muted' }, 'No results yet'));
                }
                const v = verdictFor(t);
                const word = pairWord(v, over);
                const tone = comp?.role === 'main' ? word.tone : point.reject ? (point.effect !== null && point.effect > 0 === (comp?.desired_direction !== 'decrease') ? 'win' : 'lose') : 'flat';
                return h(
                  'tr',
                  { onclick: () => { arm = t; paintDaily(); daily.scrollIntoView({ behavior: 'smooth', block: 'nearest' }); } },
                  h('td', null, h('span', { class: 'p-mono', style: 'font-weight:600' }, t)),
                  h('td', { class: 'p-mono p-num p-hide-phone p-muted' }, fmtInt(point.size_2)),
                  h('td', { class: 'p-mono p-num p-hide-phone' }, fmtValue(point.value_2, info.type)),
                  h('td', { class: `p-mono p-num p-fg-${tone}` }, fmtEffect(point.effect, type)),
                  h(
                    'td',
                    { title: `likely ${fmtRange(point.left_bound, point.right_bound, type)}` },
                    rangeBar(point.effect, point.left_bound, point.right_bound, scale, tone, 200, `${t}: ${fmtEffect(point.effect, type)}, likely ${fmtRange(point.left_bound, point.right_bound, type)}`),
                  ),
                  comp?.role === 'main' ? h('td', null, chip(word.word, word.tone)) : null,
                );
              }),
            ),
          ),
        ),
      );
    });

    function paintDaily(): void {
      clear(daily);
      if (!arm || !d.treatments.includes(arm)) arm = row()?.leader && d.treatments.includes(row()?.leader as string) ? (row()?.leader as string) : d.treatments[0];
      daily.append(
        h(
          'div',
          { class: 'p-card-head' },
          h(
            'div',
            { style: 'flex:1;min-width:200px' },
            h('h2', { class: 'p-h2' }, 'Day by day'),
            h('p', { class: 'p-sub' }, 'Each point uses all data up to that day. The band narrows as users arrive; once it stays clear of 0, the answer stops changing.'),
          ),
          d.treatments.length > 1 ? seg(d.treatments.map((t) => ({ id: t, label: t })), arm, (id) => { arm = id; paintDaily(); }, 'Version') : null,
        ),
      );
      const chartHost = h('div', { class: 'p-card-body' }, loading());
      daily.appendChild(chartHost);
      fetchSeries(metric, arm).then(
        (reply) => {
          clear(chartHost);
          if (reply.points.length === 0) {
            chartHost.appendChild(h('div', { class: 'p-empty' }, 'No results yet.'));
            return;
          }
          const pts = reply.points.map((p) => ({ x: isoMs(p.end_ts) ?? 0, y: p.effect, lo: p.left_bound, hi: p.right_bound }));
          chartHost.appendChild(
            seriesChart(pts, (v) => fmtEffect(v, type), {
              marker: entry?.horizon_ts ? { x: entry.horizon_ts, label: 'planned end' } : null,
            }),
          );
          const last = reply.points[reply.points.length - 1];
          chartHost.appendChild(
            h(
              'p',
              { class: 'p-muted', style: 'margin:8px 0 0;font-size:14px' },
              `${arm} vs ${d.control} on ${metric}: ${fmtEffect(last.effect, type)} (likely ${fmtRange(last.left_bound, last.right_bound, type)}) as of ${fmtDate(isoMs(last.end_ts))}.`,
              reply.truncated ? ` Showing the latest ${reply.points.length} of ${reply.total_looks} looks.` : '',
            ),
          );
        },
        (err: unknown) => {
          clear(chartHost);
          chartHost.appendChild(failed(err));
        },
      );
    }
    paintDaily();
  }

  function checksTab(): void {
    const list = checks();
    if (!row()) {
      body.appendChild(loading());
      return;
    }
    // shown only for an experiment planned on a forecast: did the people come?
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
            title: 'Runs `abk validate` on this experiment: fake A/A tests on its own users. A few minutes; results are not touched.',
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
      "abkit splits this experiment's own users into fake groups many times, where there is nothing to find, and counts how often each metric still finds a difference. If it happens too often, a verdict on that metric may be noise.";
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
                  iterations ? `${fmtInt(iterations)} fake tests on this experiment's own users` : null,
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
                : 'abkit can run fake tests on this experiment’s own users, where there is nothing to find, and count how often each metric still “finds” a difference. If that happens too often, a win on that metric may be noise. It takes a few minutes and does not touch the results.',
            ),
            canRun ? null : h('div', { class: 'p-muted', style: 'font-size:14px;margin-top:4px' }, 'An analyst can start it here, or run `abk validate`.'),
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
      ['If checked daily', 'The same, if you stopped the first day the result looked significant. abkit waits for a stable result, so this is the worst case. Always-valid intervals (sequential) bring it back near α.', true],
      ...(hasPower ? ([[`Catches a real ${injected !== null ? fmtEffect(injected, 'relative') : 'change'}`, 'How often a real change was found when abkit planted one in the fake tests (power).', true]] as Array<[string, string, boolean]>) : []),
      ...(hasMde ? ([['Smallest change it sees', 'The smallest change found 80% of the time with this many users (achieved MDE).', true]] as Array<[string, string, boolean]>) : []),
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
        h('td', null, h('div', { style: 'font-weight:600' }, h('a', { href: link('metrics', c.metric) }, c.metric)), h('div', { class: 'p-mono p-muted', style: 'font-size:13px' }, c.method)),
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
        ? 'Fewer people came than forecast'
        : c.status === 'ahead'
          ? 'More people came than forecast'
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
        h('div', { style: 'font-weight:600' }, h('span', { class: tone }, title), hint(`${forecastWords} The people counted are everyone in every version at each look.`)),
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
          pair('Versions', `${d.variants.join(', ')} — control: ${d.control}`),
          pair('Planned split', split),
          pair('Dates', `${fmtDate(isoMs(d.start))} → ${fmtDate(isoMs(d.horizon))} (${d.timezone})`),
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
                  h('a', { href: link('metrics', c.metric) }, c.metric),
                  h('span', { class: 'p-muted' }, ` · ${c.role === 'guardrail' ? 'safety' : c.role} · ${c.method}`),
                  hint(`Tested at α ${c.effective_alpha ?? '—'}; ${c.desired_direction === 'decrease' ? 'lower is better' : 'higher is better'}${c.min_effect !== null ? `; smallest change that matters ${c.min_effect}` : ''}.`),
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
          h('a', { class: 'p-btn', href: `/report/${encodeURIComponent(session.project)}/${encodeURIComponent(name)}`, target: '_blank', rel: 'noopener' }, 'Full report', icon('external', 14)),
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
