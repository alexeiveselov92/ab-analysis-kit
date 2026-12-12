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
  CalibrationReply,
  Declaration,
  Entry,
  ExperimentRow,
  JobRecord,
  SeriesReply,
  TestType,
} from '../types';
import { busy, chip, failed, loading, menu, seg, tabs, tags as tagList, toast } from '../ui';

type Tab = 'results' | 'checks' | 'setup' | 'history';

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
  const over = isOver(entry.status, entry.horizon_ts);
  const testType = (m: string): TestType => entry.comparisons.find((c) => c.metric === m)?.test_type ?? null;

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
    headHost.append(
      h('div', { class: 'p-crumbs' }, h('a', { href: '#/' }, 'Experiments'), '›', h('span', null, name)),
      h(
        'div',
        { class: 'p-pagehead' },
        h(
          'div',
          null,
          h('h1', { class: 'p-h1', style: 'display:flex;gap:12px;align-items:center;flex-wrap:wrap' }, name),
          entry?.description ? h('p', { class: 'p-lead' }, entry.description) : null,
        ),
        h(
          'div',
          { style: 'display:flex;gap:8px;align-items:center;flex-wrap:wrap' },
          session.can('analyst')
            ? h(
                'button',
                {
                  type: 'button',
                  class: 'p-btn',
                  title: 'Compute the newest results now (an `abk run`)',
                  onclick: (event: Event) =>
                    void busy(event.currentTarget as HTMLElement, async () => startJob(await runExperiment(session, name), 'Updating results')),
                },
                icon('refresh', 16),
                'Update now',
              )
            : null,
          h('a', { class: 'p-btn', href: `/report/${encodeURIComponent(session.project)}/${encodeURIComponent(name)}`, target: '_blank', rel: 'noopener' }, 'Full report', icon('external', 14)),
          menu(items),
        ),
      ),
      h(
        'div',
        { class: 'p-meta' },
        entry?.owner ? h('span', null, `Owner ${entry.owner}`) : null,
        entry ? h('span', null, `${fmtDate(entry.start_ts)} → ${fmtDate(entry.horizon_ts)}`) : null,
        prog.text && !prog.over && !prog.text.startsWith('ended') ? h('span', null, prog.text) : null,
        decl ? h('span', null, `${decl.variants.length} versions, control: ${decl.control}`) : null,
        row()?.last_end_ts ? h('span', null, `Data up to ${fmtWhen(row()?.last_end_ts ?? null)}`) : null,
        entry?.status && entry.status !== 'running' ? h('span', null, `Status: ${entry.status}`) : null,
      ),
      tagList(entry?.tags ?? [], (tag) => (window.location.hash = `#/?tag=${encodeURIComponent(tag)}`)) ?? '',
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
          h('div', { class: 'p-muted', style: 'font-size:13px;font-weight:600;text-transform:uppercase;letter-spacing:.04em' }, 'What to do'),
          h('div', { class: `p-verdict-word p-fg-${j.tone} ${j.marker}` }, j.word, j.detail ? hint(j.detail) : null),
          j.sentence ? h('p', { style: 'margin:6px 0 0' }, j.sentence) : null,
          !r && !session.rows.error(name) ? h('p', { class: 'p-muted', style: 'margin:6px 0 0' }, 'Loading the latest result…') : null,
          session.rows.error(name) ? h('p', { class: 'p-error', style: 'margin-top:8px' }, session.rows.error(name) as string) : null,
        ),
        ship.length > 1
          ? h(
              'div',
              { class: 'p-arms', 'aria-label': 'Each version' },
              h('div', { class: 'p-muted', style: 'font-size:13px;font-weight:600' }, `Each version on ${entry?.main_metric ?? 'the main metric'}`),
              ship.map((v) => {
                const word = pairWord(v.verdict, over);
                return h(
                  'div',
                  { class: 'p-arm' },
                  h('span', { class: 'p-mono' }, v.pair.t),
                  chip(word.word, word.tone),
                  h('span', { class: `p-mono p-fg-${word.tone}` }, fmtEffect(v.effect, testType(v.metric))),
                  r?.leader === v.pair.t ? h('span', { class: 'p-muted p-hide-phone', style: 'font-size:13px' }, 'leader') : null,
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
    const bad = checks().filter((c) => c.state !== 'ok').length;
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
    versions.append(
      h('div', { class: 'p-card-head' }, h('h2', { class: 'p-h2', style: 'flex:1' }, 'Each version vs control'), metricSeg),
    );
    const tableHost = h('div', null, loading());
    versions.appendChild(tableHost);
    const type = testType(metric);
    const comp = comps.find((c) => c.metric === metric);
    void Promise.allSettled(d.treatments.map((t) => fetchSeries(metric, t))).then((settled) => {
      if (!tableHost.isConnected) return;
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
                h('th', null, 'Change'),
                h('th', { style: 'width:340px' }, 'Likely range ', hint(`Where the true change most likely is (a ${comp?.effective_alpha ? `${(100 * (1 - comp.effective_alpha)).toFixed(1)}%` : ''} confidence interval). If it crosses the dashed zero line, no difference is ruled out.`)),
                comp?.role === 'main' ? h('th', null, 'Result') : null,
                h('th', { class: 'p-hide-phone' }, 'Users ', hint('Users counted in the version, and in control, at the latest look.')),
              ),
            ),
            h(
              'tbody',
              null,
              d.treatments.map((t, i) => {
                const s = settled[i];
                const point = latest[i];
                if (s.status === 'rejected') {
                  return h('tr', null, h('td', null, h('span', { class: 'p-mono' }, t)), h('td', { colspan: 4, class: 'p-fg-lose' }, message(s.reason)));
                }
                if (!point) {
                  return h('tr', null, h('td', null, h('span', { class: 'p-mono' }, t)), h('td', { colspan: 4, class: 'p-muted' }, 'No results yet'));
                }
                const v = verdictFor(t);
                const word = pairWord(v, over);
                const tone = comp?.role === 'main' ? word.tone : point.reject ? (point.effect !== null && point.effect > 0 === (comp?.desired_direction !== 'decrease') ? 'win' : 'lose') : 'flat';
                return h(
                  'tr',
                  { onclick: () => { arm = t; paintDaily(); daily.scrollIntoView({ behavior: 'smooth', block: 'nearest' }); } },
                  h('td', null, h('span', { class: 'p-mono', style: 'font-weight:600' }, t)),
                  h('td', { class: `p-mono p-fg-${tone}`, style: 'font-weight:600' }, fmtEffect(point.effect, type)),
                  h(
                    'td',
                    null,
                    h(
                      'div',
                      { style: 'display:flex;align-items:center;gap:10px' },
                      rangeBar(point.effect, point.left_bound, point.right_bound, scale, tone, 160, `${t}: ${fmtEffect(point.effect, type)}`),
                      h('span', { class: 'p-muted', style: 'font-size:13px;white-space:nowrap' }, fmtRange(point.left_bound, point.right_bound, type)),
                    ),
                  ),
                  comp?.role === 'main' ? h('td', null, chip(word.word, word.tone)) : null,
                  h('td', { class: 'p-mono p-hide-phone', style: 'font-size:13px' }, `${fmtInt(point.size_2)} / ${fmtInt(point.size_1)}`),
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
          h('h2', { class: 'p-h2', style: 'flex:1' }, 'Day by day', hint('Each point is the result with all data up to that day. Early points swing; a result is trustworthy once the line settles and the planned end is reached.')),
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
    const calHost = h('li', null, h('span', { class: 'p-muted' }, 'Checking the false-alarm rate…'));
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
          calHost,
        ),
      ),
    );
    // color the icons by state
    body.querySelectorAll('.p-checks li').forEach((li, i) => {
      const c = list[i];
      if (c) (li.firstChild as HTMLElement).className = `p-icon ${c.state === 'ok' ? 'p-check-ok' : c.state === 'bad' ? 'p-check-bad' : 'p-check-warn'}`;
    });
    session.api<CalibrationReply>(`${session.e(name)}/calibration`).then(
      (cal) => {
        clear(calHost);
        const missing = cal.comparisons.filter((c) => c.state !== 'calibrated');
        const over = cal.comparisons.filter((c) => c.over_budget);
        const state = over.length ? 'bad' : missing.length ? 'warn' : 'ok';
        calHost.append(
          h('span', { class: `p-icon ${state === 'ok' ? 'p-check-ok' : state === 'bad' ? 'p-check-bad' : 'p-check-warn'}` }, icon(state === 'ok' ? 'check' : 'alert', 20)),
          h(
            'div',
            { style: 'flex:1' },
            h(
              'div',
              { style: 'font-weight:600' },
              state === 'ok' ? 'False-alarm rate checked' : state === 'bad' ? 'False-alarm rate too high' : 'False-alarm rate not checked',
              hint(cal.comparisons.map((c) => `${c.metric}: ${c.headline || c.state}`).join(' · ') + (cal.caveats.length ? ` · ${cal.caveats.join(' ')}` : '')),
            ),
            h(
              'div',
              { class: 'p-muted', style: 'font-size:14px' },
              state === 'ok'
                ? 'Fake A/A tests on these metrics raised false alarms no more often than they should.'
                : state === 'bad'
                  ? `On ${over.map((c) => c.metric).join(', ')}, fake A/A tests found differences too often — treat wins with care.`
                  : `No A/A run covers ${missing.map((c) => c.metric).join(', ')} at this setting yet (\`abk validate\`).`,
            ),
          ),
        );
      },
      () => {
        clear(calHost);
        calHost.append(h('span', { class: 'p-muted' }, 'Could not read the false-alarm check.'));
      },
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
