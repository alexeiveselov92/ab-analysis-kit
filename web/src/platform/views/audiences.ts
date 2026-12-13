// Audiences — "who does a change reach, and how many of them come a day?"
//
// The second library beside Metrics: each audience is a small SQL in the
// project's audiences/ folder (who qualified, and when they first did). The
// page lists them with the experiments planned on each, and for the open one
// reads its day-by-day inflow (`query_audience_inflow`, one aggregate query).
// "Plan on this audience" opens the Plan page with it chosen.

import type { Session } from '../api';
import { chartWidth } from '../charts';
import { append, clear, h, icon, s } from '../dom';
import { fmtDate, fmtInt } from '../format';
import { type Route, link, setQuery } from '../nav';
import type { AudienceInflow, AudienceList, AudienceSummary } from '../types';
import { failed, loading, tabs } from '../ui';
import { libraryHeader } from './metrics';

type View = 'inflow' | 'used' | 'def';
const DAYS = 28;

const EXAMPLE = `# audiences/paywall_android.yml
name: paywall_android
description: Opened the paywall in the Android app
owner: growth
tags: [paywall, android]
sql: |
  SELECT user_id AS unit_id, min(event_time) AS entry_ts
  FROM {{ data_database }}.events
  WHERE event = 'paywall_open' AND platform = 'android'
    AND event_time >= '{{ ab_start_ts }}' AND event_time < '{{ ab_end_ts }}'
  GROUP BY user_id`;

export function renderAudiences(session: Session, route: Route, main: HTMLElement): () => void {
  let view: View = (['inflow', 'used', 'def'].includes(route.query.get('view') ?? '') ? route.query.get('view') : 'inflow') as View;
  let disposed = false;
  main.append(
    libraryHeader('audiences'),
    h('p', { class: 'p-lead' }, 'An audience is who a change reaches. Plans read today’s level and daily inflow for exactly this audience — users, clubs or whatever the experiment counts.'),
  );
  const split = h('div', { class: 'p-split', style: 'margin-top:20px' });
  const side = h('aside', { class: 'p-side p-card' }, loading());
  const content = h('section', { class: 'p-content' });
  split.append(side, content);
  main.append(split);

  let library: AudienceList | null = null;
  let filterText = '';
  const selected = (): string | null => route.parts[0] ?? null;

  function paintSide(): void {
    clear(side);
    const audiences = library?.audiences ?? [];
    const input = h('input', { type: 'search', placeholder: 'Find an audience', 'aria-label': 'Find an audience', value: filterText }) as HTMLInputElement;
    const list = h('ul');
    input.addEventListener('input', () => {
      filterText = input.value.trim().toLowerCase();
      paintList();
      input.focus();
    });
    side.append(h('div', { style: 'padding:12px' }, h('label', { class: 'p-search' }, icon('search', 16), input)), list);
    function paintList(): void {
      clear(list);
      const shown = audiences.filter((a) => !filterText || `${a.name} ${a.description ?? ''} ${a.tags.join(' ')}`.toLowerCase().includes(filterText));
      if (shown.length === 0) list.appendChild(h('li', { class: 'p-muted', style: 'padding:8px 10px' }, audiences.length ? 'No audience matches.' : 'No audiences yet.'));
      for (const a of shown) {
        const on = a.name === selected();
        list.appendChild(
          h(
            'li',
            null,
            h(
              'button',
              { type: 'button', 'aria-current': on ? 'true' : 'false', onclick: () => (window.location.hash = link('audiences', a.name)) },
              h(
                'span',
                { style: 'flex:1;min-width:0' },
                h('span', { style: `display:block;font-weight:${on ? 650 : 500}` }, a.description || a.name),
                h('span', { class: 'p-muted p-mono', style: 'display:block;font-size:13px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap' }, a.name),
              ),
              h('span', { class: 'p-count', title: `${a.used_by.length} experiments are planned on it` }, String(a.used_by.length)),
            ),
          ),
        );
      }
    }
    paintList();
    side.appendChild(h('div', { class: 'p-foot', style: 'border-top:1px solid var(--p-line)' }, 'New audiences are written by an analyst (or their agent) and arrive as a change for review.'));
    if (library?.problems.length) {
      side.appendChild(
        h('div', { class: 'p-foot' }, h('b', null, `${library.problems.length} file(s) did not load: `), library.problems.join('; ')),
      );
    }
  }

  function howToAdd(): HTMLElement {
    return h(
      'div',
      { class: 'p-card p-card-body' },
      h('div', { class: 'p-label' }, 'Adding an audience'),
      h(
        'p',
        { class: 'p-muted', style: 'margin:6px 0 10px' },
        'An audience is one SQL file in the project’s audiences/ folder that returns who qualified (unit_id) and when they first did (entry_ts). An analyst adds it with a pull request, or asks their agent to draft one; `abk audience check <name>` shows how many people a day it finds.',
      ),
      h('pre', { class: 'p-log p-mono' }, EXAMPLE),
    );
  }

  function paintContent(): void {
    clear(content);
    const audiences = library?.audiences ?? [];
    const name = selected();
    if (!name) {
      if (!audiences.length) content.appendChild(howToAdd());
      else content.append(h('div', { class: 'p-card p-empty' }, 'Pick an audience on the left.'), h('div', { style: 'margin-top:16px' }, howToAdd()));
      return;
    }
    const audience = audiences.find((a) => a.name === name);
    if (!audience) {
      content.appendChild(h('div', { class: 'p-card p-empty' }, `No audience named “${name}” in this project.`));
      return;
    }
    append(content, [
      h(
        'div',
        { style: 'display:flex;align-items:baseline;gap:12px;flex-wrap:wrap' },
        h('h2', { class: 'p-h1', style: 'font-size:22px' }, audience.description || audience.name),
        h('span', { class: 'p-muted p-mono', style: 'font-size:14px' }, audience.name),
        h('div', { class: 'p-spacer' }),
        h('a', { class: 'p-btn p-btn-primary', href: `#/plan?audience=${encodeURIComponent(audience.name)}` }, 'Plan on this audience'),
      ),
      audience.owner || audience.tags.length
        ? h(
            'p',
            { class: 'p-muted', style: 'margin:4px 0 0;display:flex;gap:6px;align-items:center;flex-wrap:wrap' },
            audience.owner ? ['owner ', h('b', { style: 'color:var(--p-text)' }, audience.owner)] : null,
            audience.tags.map((t) => h('span', { class: 'p-tag' }, t)),
          )
        : null,
    ]);
    const statsHost = h('div', { class: 'p-grid3', style: 'margin-top:14px' });
    const tabsHost = h('div', { style: 'margin-top:18px' });
    const body = h('div', { style: 'margin-top:12px' });
    content.append(statsHost, tabsHost, body);

    let inflow: AudienceInflow | null = null;
    let error: unknown = null;

    const stat = (k: string, v: string, note: string): HTMLElement =>
      h('div', { class: 'p-card p-stat' }, h('div', { class: 'p-stat-k' }, k), h('div', { class: 'p-stat-v p-mono' }, v), h('div', { class: 'p-stat-k' }, note));
    function paintStats(): void {
      clear(statsHost);
      const pending = !inflow && !error ? '…' : '—';
      statsHost.append(
        stat('New a day', inflow ? `~${fmtInt(inflow.new_per_day)}` : pending, 'the last week’s average'),
        stat(`In ${DAYS} days`, inflow ? fmtInt(inflow.units) : pending, 'counted once each · whoever returns counts once, so less than days × a day'),
        stat('Experiments on it', String(audience?.used_by.length ?? 0), audience?.used_by.length ? `latest: ${audience.used_by[audience.used_by.length - 1]}` : 'none yet'),
      );
    }

    const paintTabs = (): void => {
      clear(tabsHost);
      tabsHost.appendChild(
        tabs<View>(
          [
            { id: 'inflow', label: 'Daily inflow' },
            { id: 'used', label: 'Used in', count: audience?.used_by.length || null },
            { id: 'def', label: 'Definition' },
          ],
          view,
          (id) => {
            view = id;
            const q = new URLSearchParams();
            if (id !== 'inflow') q.set('view', id);
            setQuery(q);
            paintTabs();
            paintBody();
          },
          'Audience view',
        ),
      );
    };

    function paintBody(): void {
      clear(body);
      if (!audience) return;
      if (view === 'used') {
        body.appendChild(
          audience.used_by.length
            ? h('div', { class: 'p-card' }, audience.used_by.map((e, i) => usedRow(e, i)))
            : h('div', { class: 'p-card p-empty' }, 'No experiment is planned on it yet.'),
        );
        return;
      }
      if (view === 'def') {
        definition(body, audience);
        return;
      }
      if (error) {
        body.appendChild(failed(error, () => void load()));
        return;
      }
      if (!inflow) {
        body.appendChild(loading(`Counting who entered over the last ${DAYS} days…`));
        return;
      }
      body.appendChild(
        h(
          'div',
          { class: 'p-card p-card-body' },
          h('p', { class: 'p-muted', style: 'margin:0 0 8px;font-size:14px' }, 'People who entered the audience for the first time, by day. Bars: new that day. Line: everyone so far, which is what a test that started on day 1 would have.'),
          inflowChart(inflow),
        ),
      );
    }

    async function load(): Promise<void> {
      error = null;
      paintStats();
      paintBody();
      try {
        const reply = await session.api<AudienceInflow>(`${session.p}/audiences/${encodeURIComponent(name as string)}/inflow`, { query: { days: String(DAYS) } });
        if (disposed) return;
        inflow = reply;
      } catch (err) {
        if (disposed) return;
        error = err;
      }
      paintStats();
      paintBody();
    }

    paintTabs();
    void load();
  }

  /** One experiment planned on the audience: its name, when it started, its status. */
  function usedRow(name: string, i: number): HTMLElement {
    const entry = session.board.experiments.find((x) => x.name === name);
    const start = entry?.start_ts ?? null;
    return h(
      'a',
      { href: link('e', name), style: `display:flex;align-items:center;gap:12px;padding:12px 20px;color:var(--p-text);text-decoration:none;${i ? 'border-top:1px solid var(--p-line)' : ''}` },
      h('span', { style: 'flex:1;min-width:0;font-weight:600' }, name),
      start ? h('span', { class: 'p-muted', style: 'font-size:13px' }, `from ${fmtDate(start)}`) : null,
      entry ? h('span', { class: 'p-tag', style: 'font-size:13px;font-weight:600' }, entry.status) : null,
    );
  }

  function definition(host: HTMLElement, audience: AudienceSummary): void {
    const card = h('div', { class: 'p-card' }, loading());
    host.appendChild(card);
    session.api<AudienceSummary>(`${session.p}/audiences/${encodeURIComponent(audience.name)}`).then(
      (full) => {
        clear(card);
        card.append(
          h('div', { class: 'p-card-body' }, h('div', { class: 'p-muted', style: 'font-size:14px' }, 'Who enters, and when they enter for the first time (unit_id, entry_ts — the earliest row per person counts). Written once, used by every plan.'),
            full.sql !== undefined
              ? h('pre', { class: 'p-log p-mono', style: 'max-height:420px;margin-top:10px' }, full.sql ?? 'could not read the SQL file')
              : h('p', { class: 'p-muted', style: 'margin:10px 0 0' }, 'This server does not show audience SQL.')),
        );
      },
      (err: unknown) => {
        clear(card);
        card.appendChild(failed(err));
      },
    );
  }

  session.api<AudienceList>(`${session.p}/audiences`).then(
    (reply) => {
      if (disposed) return;
      library = reply;
      paintSide();
      paintContent();
    },
    (err: unknown) => {
      clear(side);
      side.appendChild(failed(err));
    },
  );
  return () => {
    disposed = true;
  };
}

/** New people a day as bars, everyone so far as a line on its own scale. */
function inflowChart(inflow: AudienceInflow): SVGElement {
  const W = chartWidth();
  const H = 240;
  const base = 200;
  const top = 18;
  const days = inflow.days;
  const n = Math.max(days.length, 1);
  const band = W / n;
  const barW = Math.max(2, Math.min(24, band * 0.75));
  const maxNew = Math.max(1, ...days.map((d) => d.new));
  const maxCum = Math.max(1, ...days.map((d) => d.cumulative));
  const plotH = base - top;
  const svg = s('svg', { viewBox: `0 0 ${W} ${H}`, width: '100%', role: 'img', 'aria-label': 'People entering the audience each day', style: 'display:block' });
  svg.appendChild(s('line', { x1: 0, y1: base, x2: W, y2: base, stroke: 'var(--p-line)' }));
  const mid = (i: number): number => i * band + band / 2;
  days.forEach((d, i) => {
    const bh = (d.new / maxNew) * plotH;
    svg.appendChild(
      s(
        'rect',
        { x: (mid(i) - barW / 2).toFixed(1), y: (base - bh).toFixed(1), width: barW.toFixed(1), height: Math.max(bh, d.new ? 1 : 0).toFixed(1), rx: 3, fill: 'var(--p-chart)', 'fill-opacity': 0.35 },
        s('title', {}, `${dayLabel(d.day)}: +${fmtInt(d.new)} new · ${fmtInt(d.cumulative)} so far`),
      ),
    );
  });
  const y = (c: number): number => base - (c / maxCum) * plotH;
  svg.appendChild(s('polyline', { points: days.map((d, i) => `${mid(i).toFixed(1)},${y(d.cumulative).toFixed(1)}`).join(' '), fill: 'none', stroke: 'var(--p-chart)', 'stroke-width': 2.5, 'stroke-linejoin': 'round' }));
  const label = (x: number, anchor: string, text: string): SVGElement =>
    s('text', { x, y: 226, 'text-anchor': anchor, fill: 'var(--p-muted)', 'font-size': 12, 'font-family': 'JetBrains Mono' }, text);
  if (days.length) {
    svg.append(label(0, 'start', dayLabel(days[0].day)), label(W, 'end', dayLabel(days[days.length - 1].day)));
    if (days.length > 4 && W >= 480) svg.appendChild(label(mid(Math.floor(days.length / 2)), 'middle', dayLabel(days[Math.floor(days.length / 2)].day)));
    const last = days[days.length - 1];
    svg.appendChild(s('text', { x: W - 4, y: Math.max(14, y(last.cumulative) - 8), 'text-anchor': 'end', fill: 'var(--p-text)', 'font-size': 13, 'font-family': 'JetBrains Mono' }, `${fmtInt(last.cumulative)} so far`));
  }
  return svg;
}

/** "2025-06-11" → "11 Jun" (the day is a calendar day: read it as text, never through a time zone). */
function dayLabel(day: string): string {
  const [y, m, d] = day.split('-').map(Number);
  const months = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
  return y && m && d ? `${d} ${months[m - 1]}` : day;
}
