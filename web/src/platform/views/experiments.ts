// Experiments — "what is going on, and what needs me?"
//
// Built for a hundred experiments, not eight: the status tabs say how many
// are in each state, the filters (search, tag, owner, metric) narrow the
// table, a view (filters + tab) can be saved, and the table pages. Every
// filter lives in the URL, so a filtered list is a link someone can send.

import type { Session } from '../api';
import { rangeBar } from '../charts';
import { append, clear, h, hint, icon } from '../dom';
import {
  BUCKETS,
  type Bucket,
  type Judgement,
  type Tone,
  fmtEffect,
  fmtWhen,
  judge,
  mainTestType,
  progress,
} from '../format';
import { type Route, link, setQuery } from '../nav';
import type { Entry, ExperimentRow } from '../types';
import { pullConfigs } from '../actions';
import { busy, tabs, tags as tagList, toast, verdictChip } from '../ui';

/**
 * The colour of the main metric's change is ITS verdict's, not the whole
 * experiment's: a +23% that won is green even when a safety metric put the
 * experiment on hold — the chip beside it says why.
 */
function effectTone(row: ExperimentRow): Tone {
  if (row.srm_flag) return 'hold';
  return row.verdict === 'WIN' ? 'win' : row.verdict === 'LOSE' ? 'lose' : 'flat';
}

const PAGE = 25;
type TabId = Bucket | 'all';
type SortId = 'attention' | 'updated' | 'newest' | 'name';

const SORTS: Array<{ id: SortId; label: string }> = [
  { id: 'attention', label: 'Sort: needs attention' },
  { id: 'updated', label: 'Sort: recently updated' },
  { id: 'newest', label: 'Sort: newest' },
  { id: 'name', label: 'Sort: name A–Z' },
];
const ORDER: Record<Bucket, number> = {
  fix: 0,
  decide: 1,
  running: 2,
  soon: 3,
  done: 4,
};

interface SavedView {
  name: string;
  query: string;
}

function viewsKey(session: Session): string {
  return `abk-views:${session.project}`;
}

function loadViews(session: Session): SavedView[] {
  try {
    const parsed = JSON.parse(localStorage.getItem(viewsKey(session)) ?? '[]') as unknown;
    return Array.isArray(parsed) ? (parsed as SavedView[]).filter((v) => v && typeof v.name === 'string') : [];
  } catch {
    return [];
  }
}

function storeViews(session: Session, views: SavedView[]): void {
  try {
    localStorage.setItem(viewsKey(session), JSON.stringify(views));
  } catch {
    toast('This browser would not save the view.');
  }
}

export function renderExperiments(session: Session, route: Route, main: HTMLElement): () => void {
  const q = route.query;
  const state = {
    tab: (q.get('tab') as TabId) || 'all',
    text: q.get('q') ?? '',
    tag: q.get('tag'),
    owner: q.get('owner'),
    metric: q.get('metric'),
    sort: (q.get('sort') as SortId) || 'attention',
    page: Math.max(0, Number(q.get('page') ?? '0') || 0),
  };
  if (!['all', ...BUCKETS.map((b) => b.id)].includes(state.tab)) state.tab = 'all';
  if (!SORTS.some((s) => s.id === state.sort)) state.sort = 'attention';

  const persist = (): void => {
    const next = new URLSearchParams();
    if (state.tab !== 'all') next.set('tab', state.tab);
    if (state.text) next.set('q', state.text);
    if (state.tag) next.set('tag', state.tag);
    if (state.owner) next.set('owner', state.owner);
    if (state.metric) next.set('metric', state.metric);
    if (state.sort !== 'attention') next.set('sort', state.sort);
    if (state.page > 0) next.set('page', String(state.page));
    setQuery(next);
  };

  // ── static parts: heading, view picker, filter bar ──
  const viewSelect = h('select', {
    class: 'p-input',
    'aria-label': 'Saved view',
  }) as HTMLSelectElement;
  const head = h(
    'div',
    { class: 'p-pagehead' },
    h(
      'div',
      null,
      h('h1', { class: 'p-h1' }, 'Experiments'),
      h('p', { class: 'p-lead' }, 'Every experiment in this project. Narrow it by status, tag, owner or metric.'),
    ),
    h(
      'div',
      { class: 'p-tools p-list-tools' },
      h(
        'label',
        {
          class: 'p-muted',
          style: 'display:flex;align-items:center;gap:8px;font-size:14px',
        },
        h('span', { class: 'p-hide-phone' }, 'View'),
        viewSelect,
      ),
      session.me.checkout_refresh && session.can('analyst')
        ? h(
            'button',
            {
              type: 'button',
              class: 'p-btn',
              title: 'Fast-forward the config checkout to its upstream (merged proposals), then re-read the project',
              onclick: (event: Event) =>
                void busy(event.currentTarget as HTMLElement, async () => {
                  await pullConfigs(session);
                  window.dispatchEvent(new HashChangeEvent('hashchange'));
                }),
            },
            'Pull configs',
          )
        : null,
      h(
        'button',
        {
          type: 'button',
          class: 'p-iconbtn',
          title: 'Load the latest results again',
          'aria-label': 'Refresh results',
          onclick: () => session.rows.refresh(session.board.experiments.map((e) => e.name)),
        },
        icon('refresh'),
      ),
    ),
  );
  const tabsHost = h('div', { class: 'p-status-tabs', style: 'margin-top:18px' });
  const search = h('input', {
    type: 'search',
    placeholder: 'Find by name, question, tag or owner',
    'aria-label': 'Find an experiment',
    value: state.text,
  }) as HTMLInputElement;
  const tagHost = h('div', { class: 'p-taghost' });
  const ownerSelect = h('select', {
    class: 'p-input p-select-compact',
    'aria-label': 'Owner',
  }) as HTMLSelectElement;
  const metricSelect = h('select', {
    class: 'p-input p-select-compact',
    'aria-label': 'Metric',
  }) as HTMLSelectElement;
  const sortSelect = h(
    'select',
    { class: 'p-input p-select-compact', 'aria-label': 'Sort' },
    SORTS.map((s) => h('option', { value: s.id, selected: s.id === state.sort }, s.label)),
  ) as HTMLSelectElement;
  // On a phone the owner/metric/sort selects and the tags fold behind one
  // "Filters" button (with a count of what is set), so the list starts on the
  // first screen; on a desktop the wrapper is `display: contents`.
  const filterCount = h('span', { class: 'p-count' });
  const filters = h('div', { class: 'p-filters', style: 'margin-top:16px' });
  const toggleFilters = h(
    'button',
    {
      type: 'button',
      class: 'p-btn p-phone-only',
      'aria-expanded': 'false',
      onclick: () => {
        const open = filters.classList.toggle('p-open');
        toggleFilters.setAttribute('aria-expanded', open ? 'true' : 'false');
      },
    },
    'Filters',
    filterCount,
  );
  // on a phone the tags sit behind Filters with the selects, as in the mockup
  tagHost.classList.add('p-tagrow');
  filters.append(
    h(
      'div',
      { class: 'p-filter-row' },
      h('label', { class: 'p-search p-filter-search' }, icon('search', 16), search),
      toggleFilters,
      tagHost,
      h('span', { class: 'p-filter-extra' }, ownerSelect, metricSelect, sortSelect),
    ),
  );
  const tableHost = h('div', { style: 'margin-top:14px' });
  main.append(head, tabsHost, filters, tableHost);

  // ── options that depend on the board ──
  const entries = (): Entry[] => session.board.experiments;
  function fillSelects(): void {
    const owners = [
      ...new Set(
        entries()
          .map((e) => e.owner)
          .filter((o): o is string => !!o),
      ),
    ].sort();
    clear(ownerSelect);
    append(ownerSelect, [
      h('option', { value: '' }, 'Owner: anyone'),
      session.me.identity ? h('option', { value: '@me', selected: state.owner === '@me' }, 'Owner: me') : null,
      ...owners.map((o) => h('option', { value: o, selected: state.owner === o }, `Owner: ${o}`)),
    ]);
    ownerSelect.style.display = owners.length || session.me.identity ? '' : 'none';
    const metrics = [...new Set(entries().flatMap((e) => e.comparisons.map((c) => c.metric)))].sort();
    clear(metricSelect);
    metricSelect.append(
      h('option', { value: '' }, 'Metric: any'),
      ...metrics.map((m) => h('option', { value: m, selected: state.metric === m }, `Metric: ${m}`)),
    );
  }
  function fillViews(): void {
    const saved = loadViews(session);
    const current = new URLSearchParams(window.location.hash.split('?')[1] ?? '').toString();
    clear(viewSelect);
    append(viewSelect, [
      h('option', { value: '', selected: current === '' }, 'All experiments'),
      session.me.identity ? h('option', { value: 'owner=%40me', selected: current === 'owner=%40me' }, 'Mine') : null,
      ...saved.map((v) => h('option', { value: v.query, selected: v.query === current }, v.name)),
      h('option', { value: '__save' }, 'Save this view…'),
      saved.length ? h('option', { value: '__delete' }, 'Delete a saved view…') : null,
    ]);
  }
  viewSelect.addEventListener('change', () => {
    const value = viewSelect.value;
    if (value === '__save') {
      const name = window.prompt('Name this view (it is saved in this browser):');
      if (name && name.trim()) {
        const query = new URLSearchParams(window.location.hash.split('?')[1] ?? '');
        query.delete('page');
        const views = loadViews(session).filter((v) => v.name !== name.trim());
        views.push({ name: name.trim(), query: query.toString() });
        storeViews(session, views);
        toast(`Saved “${name.trim()}”.`);
      }
      fillViews();
      return;
    }
    if (value === '__delete') {
      const views = loadViews(session);
      const name = window.prompt(`Delete which view? (${views.map((v) => v.name).join(', ')})`);
      if (name)
        storeViews(
          session,
          views.filter((v) => v.name !== name.trim()),
        );
      fillViews();
      return;
    }
    window.location.hash = value ? `#/?${value}` : '#/';
  });
  search.addEventListener('input', () => {
    state.text = search.value.trim();
    state.page = 0;
    persist();
    paint();
  });
  for (const [select, key] of [
    [ownerSelect, 'owner'],
    [metricSelect, 'metric'],
  ] as const) {
    select.addEventListener('change', () => {
      state[key] = select.value || null;
      state.page = 0;
      persist();
      paint();
    });
  }
  sortSelect.addEventListener('change', () => {
    state.sort = sortSelect.value as SortId;
    persist();
    paint();
  });

  // ── the filtered, judged list ──
  function matches(entry: Entry): boolean {
    if (state.tag && !entry.tags.includes(state.tag)) return false;
    if (state.owner) {
      const owner = state.owner === '@me' ? session.me.identity : state.owner;
      if ((entry.owner ?? '').toLowerCase() !== (owner ?? '').toLowerCase()) return false;
    }
    if (state.metric && !entry.comparisons.some((c) => c.metric === state.metric)) return false;
    if (state.text) {
      const hay = [entry.name, entry.description ?? '', entry.owner ?? '', ...entry.tags].join(' ').toLowerCase();
      if (
        !state.text
          .toLowerCase()
          .split(/\s+/)
          .every((word) => hay.includes(word))
      )
        return false;
    }
    return true;
  }

  function paintTags(): void {
    clear(tagHost);
    const counts = new Map<string, number>();
    for (const entry of entries()) for (const tag of entry.tags) counts.set(tag, (counts.get(tag) ?? 0) + 1);
    if (counts.size === 0) {
      tagHost.append(
        h('span', { class: 'p-muted', style: 'font-size:14px' }, 'No tags yet'),
        hint('Add `tags: [checkout, pricing]` to an experiment’s YAML to group and filter experiments here.'),
      );
      return;
    }
    const top = [...counts.entries()].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]));
    const shown = top.slice(0, 4).map(([tag]) => tag);
    if (state.tag && !shown.includes(state.tag)) shown.push(state.tag);
    tagHost.append(h('span', { class: 'p-muted', style: 'font-size:14px' }, 'Tags'));
    for (const tag of shown) {
      const on = state.tag === tag;
      tagHost.append(
        h(
          'button',
          {
            type: 'button',
            class: 'p-chip',
            'aria-pressed': on ? 'true' : 'false',
            title: on ? 'Show every tag again' : `Show only “${tag}” (${counts.get(tag)})`,
            onclick: () => {
              state.tag = on ? null : tag;
              state.page = 0;
              persist();
              paint();
            },
          },
          tag,
          on ? icon('x', 14) : null,
        ),
      );
    }
    if (top.length > shown.length) {
      const more = h(
        'select',
        { class: 'p-input p-select-compact', 'aria-label': 'More tags', style: 'height:36px' },
        h('option', { value: '' }, `+${top.length - shown.length} more`),
        ...top.filter(([tag]) => !shown.includes(tag)).map(([tag, n]) => h('option', { value: tag }, `${tag} (${n})`)),
      ) as HTMLSelectElement;
      more.addEventListener('change', () => {
        state.tag = more.value || null;
        state.page = 0;
        persist();
        paint();
      });
      tagHost.append(more);
    }
  }

  function paint(): void {
    paintTags();
    const set = [state.owner, state.metric].filter(Boolean).length + (state.sort !== 'attention' ? 1 : 0);
    filterCount.textContent = set ? String(set) : '';
    filterCount.hidden = set === 0;
    const now = Date.now();
    const filtered = entries().filter(matches);
    const judged = filtered.map((entry) => ({
      entry,
      j: judge(entry, session.rows.get(entry.name), now),
    }));
    const counts: Record<TabId, number> = {
      all: judged.length,
      decide: 0,
      fix: 0,
      running: 0,
      soon: 0,
      done: 0,
    };
    for (const { j } of judged) counts[j.bucket] += 1;
    const pending = judged.filter(
      ({ entry }) => !session.rows.get(entry.name) && !session.rows.error(entry.name),
    ).length;

    clear(tabsHost);
    tabsHost.appendChild(
      tabs<TabId>(
        [
          ...BUCKETS.map((b) => ({
            id: b.id as TabId,
            label: b.label,
            hint: b.hint,
            count: counts[b.id],
            countClass:
              b.id === 'fix' && counts.fix > 0
                ? 'p-count-bad'
                : b.id === 'decide' && counts.decide > 0
                  ? 'p-count-good'
                  : '',
          })),
          { id: 'all', label: 'All', count: counts.all },
        ],
        state.tab,
        (id) => {
          state.tab = id;
          state.page = 0;
          persist();
          paint();
        },
        'Status',
      ),
    );

    let list = judged.filter(({ j }) => state.tab === 'all' || j.bucket === state.tab);
    const updated = (name: string): number => session.rows.get(name)?.last_end_ts ?? 0;
    list = list.slice().sort((a, b) => {
      if (state.sort === 'name') return a.entry.name.localeCompare(b.entry.name);
      if (state.sort === 'newest') return (b.entry.start_ts ?? 0) - (a.entry.start_ts ?? 0);
      if (state.sort === 'updated') return updated(b.entry.name) - updated(a.entry.name);
      return ORDER[a.j.bucket] - ORDER[b.j.bucket] || updated(b.entry.name) - updated(a.entry.name);
    });
    const pages = Math.max(1, Math.ceil(list.length / PAGE));
    if (state.page >= pages) state.page = pages - 1;
    const shown = list.slice(state.page * PAGE, state.page * PAGE + PAGE);
    // what a person looks at loads first; the rest follows for the counts
    session.rows.want(shown.map(({ entry }) => entry.name));

    clear(tableHost);
    if (entries().length === 0) {
      tableHost.appendChild(
        h(
          'div',
          { class: 'p-card p-empty' },
          'No experiments in this project yet.',
          session.proposals
            ? h(
                'div',
                { style: 'margin-top:10px' },
                h('a', { class: 'p-btn p-btn-primary', href: '#/plan' }, 'Plan the first one'),
              )
            : null,
        ),
      );
      return;
    }
    const card = h('div', { class: 'p-card p-list-card' });
    if (shown.length === 0) {
      card.appendChild(
        h(
          'div',
          { class: 'p-empty' },
          'Nothing matches these filters. ',
          h(
            'button',
            {
              type: 'button',
              class: 'p-link',
              onclick: () => {
                window.location.hash = '#/';
              },
            },
            'Clear filters',
          ),
        ),
      );
    } else {
      card.appendChild(table(session, shown));
      card.appendChild(cards(session, shown));
    }
    const from = list.length === 0 ? 0 : state.page * PAGE + 1;
    const to = Math.min(list.length, (state.page + 1) * PAGE);
    const pager = (delta: number, text: string, disabled: boolean): HTMLElement =>
      h(
        'button',
        {
          type: 'button',
          class: 'p-btn p-btn-sm',
          disabled,
          onclick: () => {
            state.page += delta;
            persist();
            paint();
            tableHost.scrollIntoView({ block: 'start' });
          },
        },
        text,
      );
    card.appendChild(
      h(
        'div',
        { class: 'p-foot' },
        h('span', null, list.length ? `Showing ${from}–${to} of ${list.length}` : 'Nothing to show'),
        pending > 0 ? h('span', null, `· loading results for ${pending}…`) : null,
        h('div', { class: 'p-spacer' }),
        pages > 1 ? pager(-1, '‹ Previous', state.page === 0) : null,
        pages > 1 ? pager(1, 'Next ›', state.page >= pages - 1) : null,
      ),
    );
    tableHost.appendChild(card);
  }

  function table(sessionArg: Session, shown: Array<{ entry: Entry; j: Judgement }>): HTMLElement {
    const onTag = (tag: string): void => {
      state.tag = tag;
      state.page = 0;
      persist();
      paint();
    };
    return h(
      'div',
      { class: 'p-table-wrap p-desktop-only' },
      h(
        'table',
        { class: 'p-table', style: 'min-width:1040px' },
        h(
          'thead',
          null,
          h(
            'tr',
            null,
            h('th', null, 'Experiment'),
            h('th', null, 'Result'),
            h('th', null, 'Main metric'),
            h(
              'th',
              { style: 'width:190px' },
              'Change vs control ',
              hint(
                'The main metric. The dot is the best estimate, the line with caps the likely range, the vertical rule zero; coloured when the range clears zero. Each bar is scaled to itself: the metrics differ.',
              ),
            ),
            h('th', { style: 'width:150px' }, 'Progress'),
            h('th', null, 'Owner'),
            h('th', null, 'Updated'),
          ),
        ),
        h(
          'tbody',
          null,
          shown.map(({ entry, j }) => {
            const row = sessionArg.rows.get(entry.name);
            const type = mainTestType(entry);
            const prog = progress(entry);
            const href = link('e', entry.name);
            const tr = h(
              'tr',
              {
                'data-abk-experiment': entry.name,
                onclick: (event: MouseEvent) => {
                  if ((event.target as HTMLElement).closest('a,button')) return;
                  window.location.hash = href;
                },
              },
              h(
                'td',
                { style: 'max-width:360px' },
                h('a', { href, class: 'p-name', title: entry.description ?? null }, entry.name),
                tagList(entry.tags, onTag),
              ),
              h(
                'td',
                null,
                verdictChip(j),
                sessionArg.rows.error(entry.name) ? h('div', { class: 'p-desc p-fg-lose' }, 'could not load') : null,
              ),
              h(
                'td',
                { style: 'font-size:14px' },
                entry.main_metric ?? '—',
                entry.control && entry.treatments?.length
                  ? h(
                      'div',
                      { class: 'p-desc p-mono', title: `${entry.treatments.length + 1} groups, by their config names` },
                      `${entry.treatments.length + 1} groups · ${entry.control} vs ${entry.treatments.join(', ')}`,
                    )
                  : null,
              ),
              h(
                'td',
                null,
                h(
                  'div',
                  { style: 'display:flex;align-items:center;gap:8px' },
                  row && row.effect !== null
                    ? rangeBar(
                        row.effect,
                        row.ci[0],
                        row.ci[1],
                        null,
                        effectTone(row),
                        110,
                        `${entry.main_metric ?? ''} ${fmtEffect(row.effect, type)}`,
                      )
                    : h('span', { style: 'width:96px;display:inline-block' }),
                  h(
                    'span',
                    {
                      class: `p-mono p-effect p-fg-${row && row.effect !== null ? effectTone(row) : 'muted'}`,
                      // which version the number belongs to, when there are several
                      title: j.arm ? `${j.arm} vs control` : null,
                    },
                    row ? fmtEffect(row.effect, type) || '—' : '',
                    // which version the number belongs to, when there are several
                    j.arm && (entry.treatments?.length ?? 0) > 1 ? h('div', { class: 'p-desc' }, j.arm) : null,
                  ),
                ),
              ),
              h(
                'td',
                null,
                h('div', { style: 'font-size:13px', class: 'p-muted', title: prog.title }, prog.short),
                prog.text
                  ? h(
                      'div',
                      { class: `p-bar ${prog.over ? 'p-over' : ''}` },
                      h('div', { style: `width:${prog.pct.toFixed(0)}%` }),
                    )
                  : null,
              ),
              h(
                'td',
                { style: 'font-size:14px;white-space:nowrap' },
                entry.owner ?? h('span', { class: 'p-muted' }, '—'),
              ),
              h(
                'td',
                {
                  class: 'p-muted',
                  style: 'font-size:14px;white-space:nowrap',
                },
                fmtWhen(row?.last_end_ts ?? null),
              ),
            );
            return tr;
          }),
        ),
      ),
    );
  }

  function cards(sessionArg: Session, shown: Array<{ entry: Entry; j: Judgement }>): HTMLElement {
    return h(
      'div',
      { class: 'p-cards' },
      shown.map(({ entry, j }) => {
        const prog = progress(entry);
        const row = sessionArg.rows.get(entry.name);
        return h(
          'a',
          { class: 'p-mcard', href: link('e', entry.name) },
          h(
            'div',
            { class: 'p-mcard-top', style: 'display:flex;align-items:center;gap:6px 8px' },
            h('span', { class: 'p-name', style: 'flex:1 1 auto' }, entry.name),
            verdictChip(j),
          ),
          h(
            'div',
            { class: 'p-muted', style: 'margin-top:4px;font-size:14px' },
            row && row.effect !== null
              ? `${entry.main_metric ?? ''} ${fmtEffect(row.effect, mainTestType(entry))}`
              : (entry.description ?? entry.main_metric ?? ''),
          ),
          prog.text
            ? h(
                'div',
                { style: 'margin-top:8px;display:flex;align-items:center;gap:8px' },
                h(
                  'div',
                  { class: `p-bar ${prog.over ? 'p-over' : ''}`, style: 'flex:1;margin-top:0;min-width:0' },
                  h('div', { style: `width:${prog.pct.toFixed(0)}%` }),
                ),
                h('span', { class: 'p-muted', style: 'font-size:12px;white-space:nowrap' }, prog.short),
              )
            : null,
        );
      }),
    );
  }

  fillSelects();
  fillViews();
  paint();
  // every row, for the tab counts — after the visible ones
  session.rows.want(session.board.experiments.map((e) => e.name).filter((name) => !session.rows.get(name)));
  const visible = entries()
    .filter(matches)
    .map((e) => e.name);
  session.rows.want(visible.slice(0, PAGE));
  const unsubscribe = session.rows.subscribe(paint);
  return unsubscribe;
}
