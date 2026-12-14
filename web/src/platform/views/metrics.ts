// Metrics — "what did our experiments do to this metric?"
//
// The library on the left (with how many experiments measure each metric),
// one metric on the right: every experiment that moved it on one shared scale,
// the same results laid out over time, and the definition. The numbers are
// `query_metric_history`'s: each pair's latest look, and the readout's verdict
// where the metric is a main one.

import type { Session } from '../api';
import { rangeBar, sharedScale, timelineChart } from '../charts';
import { append, clear, h, hint, icon } from '../dom';
import { type Tone, fmtDate, fmtEffect, fmtRange, isOver, isoMs, metricKind, pairWord } from '../format';
import { filterMetrics, metricTags, tagChips } from '../metricpick';
import { Dropdown } from '../pickers';
import { type Route, link, setQuery } from '../nav';
import type { HistoryEntry, HistoryPair, MetricHistory, MetricSummary } from '../types';
import { chip, failed, loading, tabs } from '../ui';

type View = 'across' | 'time' | 'def';
// 'moved': a clear change in an experiment that never said which way is good
type Outcome = 'all' | 'better' | 'worse' | 'moved' | 'none' | 'open';

interface Line {
  entry: HistoryEntry;
  pair: HistoryPair;
  tone: Tone;
  word: string;
  outcome: Outcome;
}

/** The outcome of one pair, in the metric's desired direction. */
function outcomeOf(entry: HistoryEntry, pair: HistoryPair): { tone: Tone; word: string; outcome: Outcome } {
  const over = isOver(entry.status, isoMs(entry.horizon));
  const clear = pair.verdict ? pair.verdict === 'WIN' || pair.verdict === 'LOSE' : !!pair.reject && pair.effect !== null;
  if (entry.direction_declared === false && clear) {
    const up = (pair.effect ?? 0) >= 0;
    return { tone: 'flat', word: up ? 'Went up' : 'Went down', outcome: 'moved' };
  }
  if (pair.verdict) {
    const w = pairWord(pair.verdict, over);
    const outcome: Outcome =
      pair.verdict === 'WIN'
        ? 'better'
        : pair.verdict === 'LOSE'
          ? 'worse'
          : pair.verdict === 'FLAT' || over
            ? 'none'
            : 'open';
    return { ...w, outcome };
  }
  // A secondary or safety metric has no verdict of its own: say what its
  // interval says, against the direction the experiment wanted.
  if (!pair.reject || pair.effect === null) {
    return over ? { tone: 'flat', word: 'No clear change', outcome: 'none' } : { tone: 'wait', word: 'Not clear yet', outcome: 'open' };
  }
  const up = pair.effect > 0;
  const good = entry.desired_direction === 'decrease' ? !up : up;
  return good ? { tone: 'win', word: 'Moved the right way', outcome: 'better' } : { tone: 'lose', word: 'Moved the wrong way', outcome: 'worse' };
}

export function renderMetrics(session: Session, route: Route, main: HTMLElement): () => void {
  let view: View = (['across', 'time', 'def'].includes(route.query.get('view') ?? '') ? route.query.get('view') : 'across') as View;
  let outcome: Outcome = 'all';
  let tagFilter: string | null = null;
  const usage = new Map<string, number>();
  for (const entry of session.board.experiments) {
    for (const c of new Set(entry.comparisons.map((x) => x.metric))) usage.set(c, (usage.get(c) ?? 0) + 1);
  }

  main.append(
    libraryHeader('metrics'),
    h('p', { class: 'p-lead' }, 'Pick a metric to see every experiment that measured it — what moved it, by how much, and when.'),
  );
  const split = h('div', { class: 'p-split', style: 'margin-top:20px' });
  const side = h('aside', { class: 'p-side p-card' }, loading());
  const content = h('section', { class: 'p-content' });
  split.append(side, content);
  main.append(split);

  let metrics: MetricSummary[] = [];
  let filterText = '';
  const selected = (): string | null => route.parts[0] ?? null;

  // The library grows for years: the list keeps its own scroll inside a panel
  // that stays on screen, narrowed by a search and a tag, never by paging.
  let sideTag: string | null = null;
  function paintSide(): void {
    clear(side);
    const input = h('input', { type: 'search', placeholder: `Find among ${metrics.length} metrics`, 'aria-label': 'Find a metric', value: filterText }) as HTMLInputElement;
    const tagsHost = h('div', { class: 'p-side-tags' });
    const count = h('div', { class: 'p-side-count' });
    const list = h('ul', { class: 'p-side-list' });
    input.addEventListener('input', () => {
      filterText = input.value.trim().toLowerCase();
      paintList();
    });
    side.append(h('div', { class: 'p-side-head' }, h('label', { class: 'p-search' }, icon('search', 16), input), tagsHost, count), list);
    const allTags = metricTags(metrics);
    function paintTags(): void {
      clear(tagsHost);
      const chips = tagChips(allTags, sideTag, (t) => {
        sideTag = t;
        paintTags();
        paintList();
      });
      if (chips) tagsHost.appendChild(chips);
    }
    function paintList(): void {
      clear(list);
      const shown = filterMetrics(metrics, filterText, sideTag, usage);
      count.textContent = shown.length === metrics.length ? `${metrics.length} metrics, most measured first` : `${shown.length} of ${metrics.length} metrics`;
      if (shown.length === 0) list.appendChild(h('li', { class: 'p-muted', style: 'padding:8px 10px' }, 'No metric matches. Try another word or tag.'));
      for (const m of shown) {
        const on = m.name === selected();
        const used = usage.get(m.name) ?? 0;
        list.appendChild(
          h(
            'li',
            null,
            h(
              'button',
              { type: 'button', 'aria-current': on ? 'true' : 'false', 'data-metric': m.name, onclick: () => (window.location.hash = link('metrics', m.name)) },
              h(
                'span',
                { style: 'flex:1;min-width:0' },
                h('span', { style: `display:block;font-weight:${on ? 650 : 500};overflow:hidden;text-overflow:ellipsis;white-space:nowrap` }, m.name),
                h('span', { class: 'p-muted', style: 'display:block;font-size:13px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap' }, m.description || metricKind(m.type, m.unit_key)),
              ),
              h('span', { class: 'p-count', title: `${used} experiment${used === 1 ? '' : 's'} measure it` }, String(used)),
            ),
          ),
        );
      }
      (list.querySelector('[aria-current="true"]') as HTMLElement | null)?.scrollIntoView?.({ block: 'nearest' });
    }
    paintTags();
    paintList();
  }


  function paintContent(): void {
    clear(content);
    const name = selected();
    if (!name) {
      content.appendChild(h('div', { class: 'p-card p-empty' }, metrics.length ? 'Pick a metric on the left.' : 'This project has no metrics yet.'));
      return;
    }
    const summary = metrics.find((m) => m.name === name);
    if (!summary) {
      content.appendChild(h('div', { class: 'p-card p-empty' }, `No metric named “${name}” in this project.`));
      return;
    }
    append(content, [
      h(
        'div',
        { style: 'display:flex;align-items:baseline;gap:12px;flex-wrap:wrap' },
        h('h2', { class: 'p-h1', style: 'font-size:22px' }, summary.name),
        h('span', { class: 'p-muted', style: 'font-size:14px' }, metricKind(summary.type, summary.unit_key)),
        h('div', { class: 'p-spacer' }),
        session.proposals ? h('a', { class: 'p-btn p-btn-sm', href: `#/plan?metric=${encodeURIComponent(summary.name)}` }, 'Plan a test on it') : null,
      ),
      summary.description ? h('p', { class: 'p-lead' }, summary.description) : null,
    ]);
    const statsHost = h('div', { class: 'p-grid3', style: 'margin-top:14px' });
    const tabsHost = h('div', { style: 'margin-top:18px' });
    const body = h('div', { style: 'margin-top:12px' }, loading());
    content.append(statsHost, tabsHost, body);

    const paintTabs = (): void => {
      clear(tabsHost);
      tabsHost.appendChild(
        tabs<View>(
          [
            { id: 'across', label: 'Across experiments' },
            { id: 'time', label: 'Over time' },
            { id: 'def', label: 'Definition' },
          ],
          view,
          (id) => {
            view = id;
            const q = new URLSearchParams();
            if (id !== 'across') q.set('view', id);
            setQuery(q);
            paintTabs();
            paintBody();
          },
          'Metric view',
        ),
      );
    };
    paintTabs();

    let history: MetricHistory | null = null;
    let error: unknown = null;
    function lines(): Line[] {
      if (!history) return [];
      return history.experiments
        .flatMap((entry) => entry.pairs.map((pair) => ({ entry, pair, ...outcomeOf(entry, pair) })))
        .sort((a, b) => (isoMs(b.pair.end_ts) ?? 0) - (isoMs(a.pair.end_ts) ?? 0));
    }

    function paintStats(): void {
      clear(statsHost);
      const all = lines();
      const measured = history?.experiments.length ?? 0;
      const better = all.filter((l) => l.outcome === 'better');
      const worse = all.filter((l) => l.outcome === 'worse');
      const stat = (k: string, v: string, note: string, tone = ''): HTMLElement =>
        h('div', { class: 'p-card p-stat' }, h('div', { class: 'p-stat-k' }, k), h('div', { class: `p-stat-v ${tone}` }, v), h('div', { class: 'p-stat-k' }, note));
      statsHost.append(
        stat('Experiments on it', String(measured), `${history?.experiments.filter((e) => e.role === 'main').length ?? 0} as the main metric`),
        stat('Moved it the right way', String(better.length), better.length ? `latest: ${better[0].entry.experiment}` : 'none so far', 'p-fg-win'),
        stat('Moved it the wrong way', String(worse.length), worse.length ? `latest: ${worse[0].entry.experiment}` : 'none so far', 'p-fg-lose'),
      );
    }

    function paintBody(): void {
      clear(body);
      if (view === 'def') {
        definition(body, summary as MetricSummary);
        return;
      }
      if (error) {
        body.appendChild(failed(error, load));
        return;
      }
      if (!history) {
        body.appendChild(loading('Reading every experiment that measured it…'));
        return;
      }
      const all = lines();
      const tagsHere = [...new Set(history.experiments.flatMap((e) => e.tags))].sort();
      if (tagFilter && !tagsHere.includes(tagFilter)) tagFilter = null;
      const shown = all.filter(
        (l) => (outcome === 'all' || l.outcome === outcome) && (!tagFilter || l.entry.tags.includes(tagFilter)),
      );
      const chips: Array<[Outcome, string]> = [
        ['all', 'All'],
        ['better', 'Right way'],
        ['worse', 'Wrong way'],
        ...(all.some((l) => l.outcome === 'moved') ? ([['moved', 'Moved, good way not set']] as Array<[Outcome, string]>) : []),
        ['none', 'No change'],
        ['open', 'Still running'],
      ];
      const tagSelect = new Dropdown({
        label: 'Tag',
        prefix: 'Tag',
        options: [{ value: '', label: 'any' }, ...tagsHere.map((t) => ({ value: t, label: t }))],
        value: tagFilter ?? '',
        onChange: (v) => {
          tagFilter = v || null;
          paintBody();
        },
      });
      body.appendChild(
        h(
          'div',
          { style: 'display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin-bottom:10px' },
          chips.map(([id, label]) =>
            h('button', { type: 'button', class: 'p-chip', 'aria-pressed': id === outcome ? 'true' : 'false', onclick: () => { outcome = id; paintBody(); } }, label),
          ),
          h('div', { class: 'p-spacer' }),
          tagsHere.length ? tagSelect.el : null,
        ),
      );
      if (all.length === 0) {
        body.appendChild(
          h('div', { class: 'p-card p-empty' }, history.experiments.length ? 'The experiments that measure it have no results yet.' : 'No experiment measures this metric yet.'),
        );
        return;
      }
      // Effects of different scales are not comparable: chart the dominant one.
      const relative = shown.filter((l) => l.entry.test_type === 'relative');
      const absolute = shown.filter((l) => l.entry.test_type !== 'relative');
      if (view === 'time') {
        const plotted = relative.length >= absolute.length ? relative : absolute;
        const type = plotted === relative ? 'relative' : 'absolute';
        body.appendChild(
          h(
            'div',
            { class: 'p-card p-card-body' },
            h('p', { class: 'p-muted', style: 'margin:0 0 8px;font-size:14px' }, 'Each mark is one version’s change against its control, placed at the date of its latest result. Hover a mark for the experiment.'),
            timelineChart(
              plotted
                .filter((l) => l.pair.effect !== null)
                .map((l) => ({
                  x: isoMs(l.pair.end_ts) ?? 0,
                  y: l.pair.effect as number,
                  lo: l.pair.left_bound,
                  hi: l.pair.right_bound,
                  tone: l.tone,
                  label: `${l.entry.experiment} · ${l.pair.treatment}: ${fmtEffect(l.pair.effect, type)} (${l.word})`,
                })),
              (v) => fmtEffect(v, type),
            ),
            plotted.length < shown.length
              ? h('p', { class: 'p-muted', style: 'margin:8px 0 0;font-size:13px' }, `${shown.length - plotted.length} result(s) on a different scale are left out of the chart.`)
              : null,
          ),
        );
        return;
      }
      const scale = sharedScale(relative.flatMap((l) => [l.pair.left_bound, l.pair.right_bound, l.pair.effect]), 0.01);
      const card = h('div', { class: 'p-card' });
      card.appendChild(
        h(
          'div',
          { class: 'p-table-wrap' },
          h(
            'table',
            { class: 'p-table', style: 'min-width:820px' },
            h(
              'thead',
              null,
              h(
                'tr',
                null,
                h('th', null, 'Latest result'),
                h('th', null, 'Experiment · version'),
                h('th', null, 'Outcome'),
                h('th', { style: 'width:240px' }, 'Change vs control ', hint('Percent changes share one scale, so bars can be compared across experiments.')),
                h('th', { style: 'text-align:right' }, 'Change'),
              ),
            ),
            h(
              'tbody',
              null,
              shown.map((l) => {
                const type = l.entry.test_type;
                return h(
                  'tr',
                  { onclick: (event: MouseEvent) => { if (!(event.target as HTMLElement).closest('a,button')) window.location.hash = link('e', l.entry.experiment); } },
                  h('td', { class: 'p-muted', style: 'font-size:14px;white-space:nowrap' }, fmtDate(isoMs(l.pair.end_ts))),
                  h(
                    'td',
                    null,
                    h('a', { href: link('e', l.entry.experiment), class: 'p-name', title: [l.entry.description, l.entry.tags.length ? `tags: ${l.entry.tags.join(', ')}` : ''].filter(Boolean).join(' · ') || null }, l.entry.experiment),
                    h('span', { class: 'p-mono p-muted', style: 'font-size:13px' }, ` · ${l.pair.treatment}`),
                    l.entry.role !== 'main' ? h('span', { class: 'p-muted', style: 'font-size:13px' }, l.entry.role === 'guardrail' ? ' · safety' : ' · secondary') : null,
                  ),
                  h('td', null, chip(l.word, l.tone)),
                  h(
                    'td',
                    null,
                    rangeBar(
                      l.pair.effect,
                      l.pair.left_bound,
                      l.pair.right_bound,
                      type === 'relative' ? scale : sharedScale([l.pair.left_bound, l.pair.right_bound, l.pair.effect]),
                      l.tone,
                      220,
                      `${fmtEffect(l.pair.effect, type)}, likely ${fmtRange(l.pair.left_bound, l.pair.right_bound, type)}`,
                    ),
                  ),
                  h('td', { class: `p-mono p-fg-${l.tone}`, style: 'text-align:right;font-weight:600' }, fmtEffect(l.pair.effect, type)),
                );
              }),
            ),
          ),
        ),
      );
      if (shown.length === 0) card.appendChild(h('div', { class: 'p-empty' }, 'Nothing matches this filter.'));
      body.appendChild(card);
    }

    function load(): void {
      error = null;
      history = null;
      paintBody();
      session.api<MetricHistory>(`${session.p}/metrics/${encodeURIComponent(name as string)}/history`).then(
        (reply) => {
          history = reply;
          paintStats();
          paintBody();
        },
        (err: unknown) => {
          error = err;
          paintBody();
        },
      );
    }
    paintStats();
    load();
  }

  function definition(host: HTMLElement, summary: MetricSummary): void {
    const card = h('div', { class: 'p-card' }, loading());
    host.appendChild(card);
    session.api<MetricSummary>(`${session.p}/metrics/${encodeURIComponent(summary.name)}`).then(
      (full) => {
        clear(card);
        const pair = (k: string, v: Node | string): HTMLElement => h('div', null, h('dt', null, k), h('dd', null, v));
        card.append(
          h(
            'dl',
            { class: 'p-dl' },
            pair('Kind', metricKind(full.type, full.unit_key)),
            pair('Counted per', full.unit_key ?? 'the experiment’s unit'),
            pair('Columns', Object.entries(full.columns).map(([role, col]) => `${role}: ${col}`).join(' · ') || '—'),
            pair('Tags', full.tags.length ? full.tags.join(', ') : '—'),
          ),
          full.sql !== undefined
            ? h('div', { class: 'p-card-body', style: 'border-top:1px solid var(--p-line)' }, h('div', { class: 'p-label' }, 'SQL'), h('pre', { class: 'p-log p-mono', style: 'max-height:420px' }, full.sql ?? 'could not read the SQL file'))
            : h('div', { class: 'p-foot' }, 'This server does not show metric SQL.'),
        );
      },
      (err: unknown) => {
        clear(card);
        card.appendChild(failed(err));
      },
    );
  }

  session.api<{ metrics: MetricSummary[] }>(`${session.p}/metrics`).then(
    (reply) => {
      metrics = reply.metrics;
      if (!selected() && metrics.length) {
        const top = metrics.slice().sort((a, b) => (usage.get(b.name) ?? 0) - (usage.get(a.name) ?? 0))[0];
        history.replaceState(null, '', `${window.location.pathname}${window.location.search}${link('metrics', top.name)}`);
        route.parts = [top.name];
      }
      paintSide();
      paintContent();
    },
    (err: unknown) => {
      clear(side);
      side.appendChild(failed(err));
    },
  );
  return () => undefined;
}

export { fmtDate };

/** The page title with the Metrics | Audiences toggle: two libraries, one place. */
export function libraryHeader(on: 'metrics' | 'audiences'): HTMLElement {
  const tab = (id: 'metrics' | 'audiences', label: string): HTMLElement =>
    h('a', { href: `#/${id}`, role: 'tab', 'aria-selected': id === on ? 'true' : 'false', class: 'p-lib-tab' }, label);
  return h(
    'div',
    { style: 'display:flex;align-items:center;gap:16px;flex-wrap:wrap' },
    h('h1', { class: 'p-h1' }, 'Metrics'),
    h('div', { class: 'p-seg p-lib', role: 'tablist', 'aria-label': 'What to browse' }, tab('metrics', 'Metrics'), tab('audiences', 'Audiences')),
  );
}
