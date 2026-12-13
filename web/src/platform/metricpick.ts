// The metric picker: one field that opens a searchable, tag-filtered list.
//
// A project collects metrics for years, so a native <select> stops working
// long before the library stops growing: every option is one long line, the
// browser's list cannot be searched or filtered, and it scrolls the whole
// library. Here the field shows the picked metric on two short lines, and the
// list under it has a search box, tag chips and its own fixed-height scroll.

import { clear, h, icon } from './dom';
import { metricKind } from './format';
import type { MetricSummary } from './types';

export interface PickerOptions {
  metrics: MetricSummary[];
  value: string | null;
  /** how many experiments measure each metric: used first, then by name */
  usage?: Map<string, number>;
  onPick: (name: string) => void;
  label?: string;
}

/** The metrics a search and a tag leave, most used first. */
export function filterMetrics(metrics: MetricSummary[], text: string, tag: string | null, usage?: Map<string, number>): MetricSummary[] {
  const q = text.trim().toLowerCase();
  const score = (m: MetricSummary): number => {
    if (!q) return 0;
    const name = m.name.toLowerCase();
    return name === q ? 0 : name.startsWith(q) ? 1 : name.includes(q) ? 2 : 3;
  };
  return metrics
    .filter((m) => (tag === null || m.tags.includes(tag)) && (!q || `${m.name} ${m.description ?? ''} ${m.tags.join(' ')}`.toLowerCase().includes(q)))
    .sort((a, b) => score(a) - score(b) || (usage?.get(b.name) ?? 0) - (usage?.get(a.name) ?? 0) || a.name.localeCompare(b.name));
}

/** Tags by how many metrics carry them. */
export function metricTags(metrics: MetricSummary[]): Array<[string, number]> {
  const count = new Map<string, number>();
  for (const m of metrics) for (const t of m.tags) count.set(t, (count.get(t) ?? 0) + 1);
  return [...count].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]));
}

/** A row of tag chips; `null` is "all". */
export function tagChips(all: Array<[string, number]>, current: string | null, onTag: (tag: string | null) => void): HTMLElement | null {
  if (all.length === 0) return null;
  const row = h('div', { class: 'p-mpick-tags', role: 'group', 'aria-label': 'Filter by tag' });
  const chipFor = (tag: string | null, text: string): HTMLElement =>
    h('button', { type: 'button', class: 'p-mpick-tag', 'aria-pressed': current === tag ? 'true' : 'false', onclick: () => onTag(current === tag ? null : tag) }, text);
  row.append(chipFor(null, 'All'), ...all.map(([t, n]) => chipFor(t, `${t} · ${n}`)));
  return row;
}

export function metricPicker(opts: PickerOptions): HTMLElement {
  const root = h('div', { class: 'p-mpick' });
  let open = false;
  let text = '';
  let tag: string | null = null;
  let active = 0;
  let shown: MetricSummary[] = [];
  const allTags = metricTags(opts.metrics);

  const current = (): MetricSummary | undefined => opts.metrics.find((m) => m.name === opts.value);
  const button = h('button', {
    type: 'button',
    class: 'p-mpick-btn',
    id: 'p-plan-metric',
    'aria-haspopup': 'listbox',
    'aria-expanded': 'false',
    'aria-label': opts.label ?? 'Metric',
  });
  const pop = h('div', { class: 'p-mpick-pop', hidden: true });
  root.append(button, pop);

  function paintButton(): void {
    clear(button);
    const m = current();
    button.append(
      h(
        'span',
        { class: 'p-mpick-main' },
        h('span', { class: 'p-mpick-name' }, m ? m.name : 'Pick a metric'),
        m ? h('span', { class: 'p-mpick-desc' }, m.description || metricKind(m.type, m.unit_key)) : null,
      ),
      icon('chevron-down', 16),
    );
  }

  const input = h('input', { type: 'search', placeholder: `Find among ${opts.metrics.length} metrics`, 'aria-label': 'Find a metric', autocomplete: 'off' }) as HTMLInputElement;
  const tagsHost = h('div');
  const list = h('ul', { class: 'p-mpick-list', role: 'listbox', 'aria-label': 'Metrics' });
  const foot = h('div', { class: 'p-mpick-foot' });
  pop.append(h('label', { class: 'p-search' }, icon('search', 16), input), tagsHost, list, foot);

  function pick(name: string): void {
    close();
    if (name !== opts.value) {
      opts.value = name;
      paintButton();
      opts.onPick(name);
    }
    button.focus();
  }

  function paintTags(): void {
    clear(tagsHost);
    const chips = tagChips(allTags, tag, (t) => {
      tag = t;
      active = 0;
      paintTags();
      paintList();
      input.focus();
    });
    if (chips) tagsHost.appendChild(chips);
  }

  function paintList(): void {
    clear(list);
    shown = filterMetrics(opts.metrics, text, tag, opts.usage);
    active = Math.max(0, Math.min(active, shown.length - 1));
    if (shown.length === 0) list.appendChild(h('li', { class: 'p-mpick-none' }, 'No metric matches. Try another word or tag.'));
    shown.forEach((m, i) => {
      const used = opts.usage?.get(m.name) ?? 0;
      const li = h(
        'li',
        {
          role: 'option',
          class: `p-mpick-opt${i === active ? ' p-active' : ''}`,
          'aria-selected': m.name === opts.value ? 'true' : 'false',
          'data-metric': m.name,
          title: m.description ?? '',
          onclick: () => pick(m.name),
          onmousemove: () => {
            if (active !== i) {
              active = i;
              mark();
            }
          },
        },
        h('span', { class: 'p-mpick-main' }, h('span', { class: 'p-mpick-name' }, m.name), h('span', { class: 'p-mpick-desc' }, m.description || '')),
        h('span', { class: 'p-mpick-meta' }, metricKind(m.type, m.unit_key), used ? h('span', { class: 'p-count', title: `${used} experiments measure it` }, String(used)) : null),
      );
      list.appendChild(li);
    });
    foot.textContent =
      shown.length === opts.metrics.length ? `${opts.metrics.length} metrics · ↑↓ to move, Enter to pick` : `${shown.length} of ${opts.metrics.length} metrics`;
  }

  function mark(): void {
    list.querySelectorAll('.p-mpick-opt').forEach((el, i) => el.classList.toggle('p-active', i === active));
    (list.children[active] as HTMLElement | undefined)?.scrollIntoView?.({ block: 'nearest' });
  }

  function onOutside(e: Event): void {
    if (!root.contains(e.target as Node)) close();
  }

  function openPop(): void {
    open = true;
    pop.hidden = false;
    button.setAttribute('aria-expanded', 'true');
    root.classList.add('p-open');
    text = '';
    input.value = '';
    const idx = filterMetrics(opts.metrics, '', tag, opts.usage).findIndex((m) => m.name === opts.value);
    active = idx < 0 ? 0 : idx;
    paintTags();
    paintList();
    mark();
    input.focus();
    document.addEventListener('mousedown', onOutside, true);
  }

  function close(): void {
    if (!open) return;
    open = false;
    pop.hidden = true;
    button.setAttribute('aria-expanded', 'false');
    root.classList.remove('p-open');
    document.removeEventListener('mousedown', onOutside, true);
  }

  button.addEventListener('click', () => (open ? close() : openPop()));
  input.addEventListener('input', () => {
    text = input.value;
    active = 0;
    paintList();
  });
  input.addEventListener('keydown', (e) => {
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      if (shown.length) {
        active = (active + (e.key === 'ArrowDown' ? 1 : -1) + shown.length) % shown.length;
        mark();
      }
    } else if (e.key === 'Enter') {
      e.preventDefault();
      const m = shown[active];
      if (m) pick(m.name);
    } else if (e.key === 'Escape') {
      e.preventDefault();
      close();
      button.focus();
    }
  });
  paintButton();
  return root;
}
