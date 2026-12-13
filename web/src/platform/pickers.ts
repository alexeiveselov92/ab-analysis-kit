// The page's own popups: a dropdown, a date picker, tooltips and a text prompt.
//
// Nothing that opens is left to the browser. A native <select>, date input,
// `title` tooltip or `window.prompt` draws in the operating system's style,
// differently in every browser, and ignores the theme. These replace them.

import { append, clear, h, icon } from './dom';
import { dialog } from './ui';

// ── one listener for every open popup ───────────────────────────────────────

type Closer = { root: HTMLElement; close: () => void };
const openPopups = new Set<Closer>();
let listening = false;
function listen(): void {
  if (listening) return;
  listening = true;
  document.addEventListener(
    'mousedown',
    (e) => {
      for (const p of [...openPopups]) if (!p.root.contains(e.target as Node)) p.close();
    },
    true,
  );
}

/** Opens under the button, or above / right-aligned when the screen is short of room. */
function place(root: HTMLElement, pop: HTMLElement): void {
  pop.classList.remove('p-pop-right', 'p-pop-up');
  const r = root.getBoundingClientRect();
  const w = pop.offsetWidth;
  const hgt = pop.offsetHeight;
  if (r.left + w > window.innerWidth - 8 && r.right - w > 8) pop.classList.add('p-pop-right');
  if (r.bottom + hgt + 8 > window.innerHeight && r.top - hgt - 8 > 0) pop.classList.add('p-pop-up');
}

// ── the dropdown ────────────────────────────────────────────────────────────

export interface DropOption {
  value: string;
  label: string;
  note?: string;
  /** an action, not a choice: never shown as the current value */
  action?: boolean;
  danger?: boolean;
}

export interface DropdownOptions {
  label: string;
  options?: DropOption[];
  value?: string;
  onChange: (value: string) => void;
  /** what the button says instead of the picked option's label */
  text?: (picked: DropOption | undefined) => string;
  /** shown before the value, muted: "Owner" → "Owner: anyone" */
  prefix?: string;
  className?: string;
  /** a search box above the list; by default when there are more than 8 */
  search?: boolean;
}

export class Dropdown {
  readonly el: HTMLElement;
  private options: DropOption[];
  private current: string;
  private readonly button: HTMLElement;
  private readonly pop: HTMLElement;
  private readonly list: HTMLElement;
  private readonly input: HTMLInputElement;
  private active = 0;
  private shown: DropOption[] = [];
  private isOpen = false;
  private readonly closer: Closer;

  constructor(private readonly opts: DropdownOptions) {
    this.options = opts.options ?? [];
    this.current = opts.value ?? '';
    this.button = h('button', { type: 'button', class: 'p-drop-btn', 'aria-haspopup': 'listbox', 'aria-expanded': 'false', 'aria-label': opts.label });
    this.input = h('input', { type: 'search', placeholder: 'Find', 'aria-label': `Find: ${opts.label}`, autocomplete: 'off' }) as HTMLInputElement;
    this.list = h('ul', { class: 'p-drop-list', role: 'listbox', 'aria-label': opts.label });
    this.pop = h('div', { class: 'p-pop p-drop-pop', hidden: true }, h('label', { class: 'p-search p-drop-search' }, icon('search', 16), this.input), this.list);
    this.el = h('div', { class: `p-drop ${opts.className ?? ''}` }, this.button, this.pop);
    this.closer = { root: this.el, close: () => this.close() };
    this.button.addEventListener('click', () => (this.isOpen ? this.close() : this.open()));
    this.button.addEventListener('keydown', (e) => {
      if (!this.isOpen && (e.key === 'ArrowDown' || e.key === 'ArrowUp')) {
        e.preventDefault();
        this.open();
      } else if (this.isOpen) this.key(e);
    });
    this.input.addEventListener('input', () => {
      this.active = 0;
      this.paintList();
    });
    this.input.addEventListener('keydown', (e) => this.key(e));
    this.paintButton();
  }

  get value(): string {
    return this.current;
  }

  set value(v: string) {
    this.current = v;
    this.paintButton();
  }

  setOptions(options: DropOption[], value?: string): void {
    this.options = options;
    if (value !== undefined) this.current = value;
    this.paintButton();
    if (this.isOpen) this.paintList();
  }

  private picked(): DropOption | undefined {
    return this.options.find((o) => !o.action && o.value === this.current);
  }

  private paintButton(): void {
    clear(this.button);
    const p = this.picked();
    const text = this.opts.text ? this.opts.text(p) : (p?.label ?? this.options.find((o) => !o.action)?.label ?? '');
    append(this.button, [
      this.opts.prefix ? h('span', { class: 'p-drop-prefix' }, `${this.opts.prefix}:`) : null,
      h('span', { class: 'p-drop-value' }, text),
      icon('chevron-down', 16),
    ]);
  }

  private paintList(): void {
    clear(this.list);
    const q = this.input.value.trim().toLowerCase();
    this.shown = this.options.filter((o) => !q || `${o.label} ${o.note ?? ''}`.toLowerCase().includes(q));
    this.active = Math.max(0, Math.min(this.active, this.shown.length - 1));
    if (this.shown.length === 0) this.list.appendChild(h('li', { class: 'p-drop-none' }, 'Nothing matches.'));
    let actions = false;
    this.shown.forEach((o, i) => {
      if (o.action && !actions && i > 0) this.list.appendChild(h('li', { class: 'p-drop-sep', role: 'separator' }));
      actions = actions || !!o.action;
      this.list.appendChild(
        h(
          'li',
          {
            role: 'option',
            class: `p-drop-opt${i === this.active ? ' p-active' : ''}${o.danger ? ' p-drop-danger' : ''}${o.action ? ' p-drop-action' : ''}`,
            'aria-selected': !o.action && o.value === this.current ? 'true' : 'false',
            'data-value': o.value,
            onclick: () => this.choose(o),
            onmousemove: () => {
              if (this.active !== i) {
                this.active = i;
                this.mark();
              }
            },
          },
          h('span', { class: 'p-drop-label' }, o.label, o.note ? h('small', null, o.note) : null),
          !o.action && o.value === this.current ? icon('check', 16) : null,
        ),
      );
    });
  }

  private mark(): void {
    this.list.querySelectorAll('.p-drop-opt').forEach((el, i) => el.classList.toggle('p-active', i === this.active));
    (this.list.querySelectorAll('.p-drop-opt')[this.active] as HTMLElement | undefined)?.scrollIntoView?.({ block: 'nearest' });
  }

  private key(e: KeyboardEvent): void {
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      if (this.shown.length) {
        this.active = (this.active + (e.key === 'ArrowDown' ? 1 : -1) + this.shown.length) % this.shown.length;
        this.mark();
      }
    } else if (e.key === 'Enter') {
      e.preventDefault();
      const o = this.shown[this.active];
      if (o) this.choose(o);
    } else if (e.key === 'Escape' || e.key === 'Tab') {
      if (e.key === 'Escape') e.preventDefault();
      this.close();
      if (e.key === 'Escape') this.button.focus();
    }
  }

  private choose(o: DropOption): void {
    this.close();
    this.button.focus();
    if (!o.action) {
      if (o.value === this.current) return;
      this.current = o.value;
      this.paintButton();
    }
    this.opts.onChange(o.value);
  }

  open(): void {
    listen();
    for (const p of [...openPopups]) p.close();
    this.isOpen = true;
    openPopups.add(this.closer);
    this.input.value = '';
    const searchable = this.opts.search ?? this.options.length > 8;
    (this.input.parentElement as HTMLElement).hidden = !searchable;
    const idx = this.options.findIndex((o) => !o.action && o.value === this.current);
    this.active = idx < 0 ? 0 : idx;
    this.paintList();
    this.pop.hidden = false;
    this.el.classList.add('p-open');
    this.button.setAttribute('aria-expanded', 'true');
    place(this.el, this.pop);
    this.mark();
    if (searchable) this.input.focus();
  }

  close(): void {
    if (!this.isOpen) return;
    this.isOpen = false;
    openPopups.delete(this.closer);
    this.pop.hidden = true;
    this.el.classList.remove('p-open');
    this.button.setAttribute('aria-expanded', 'false');
  }
}

// ── the date picker ─────────────────────────────────────────────────────────

const MONTHS = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'];
const DAYS = ['Mo', 'Tu', 'We', 'Th', 'Fr', 'Sa', 'Su'];

const iso = (d: Date): string =>
  `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
const parse = (s: string): Date | null => {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(s);
  return m ? new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3])) : null;
};
/** "Tue 15 Dec 2026" */
export function dateWords(s: string): string {
  const d = parse(s);
  if (!d) return 'Pick a date';
  return `${['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'][d.getDay()]} ${d.getDate()} ${MONTHS[d.getMonth()].slice(0, 3)} ${d.getFullYear()}`;
}

export interface DatePickerOptions {
  value: string;
  label: string;
  min?: string;
  max?: string;
  onChange: (value: string) => void;
}

export function datePicker(opts: DatePickerOptions): HTMLElement {
  let value = opts.value;
  let isOpen = false;
  let month = parse(value) ?? new Date();
  let focus = parse(value) ?? new Date();
  const button = h('button', { type: 'button', class: 'p-drop-btn p-date-btn', 'aria-haspopup': 'dialog', 'aria-expanded': 'false', 'aria-label': opts.label });
  const pop = h('div', { class: 'p-pop p-date-pop', hidden: true, role: 'dialog', 'aria-label': opts.label });
  const root = h('div', { class: 'p-drop p-date' }, button, pop);
  const closer: Closer = { root, close: () => close() };
  const allowed = (s: string): boolean => (!opts.min || s >= opts.min) && (!opts.max || s <= opts.max);

  function paintButton(): void {
    clear(button);
    button.append(icon('calendar', 16), h('span', { class: 'p-drop-value' }, dateWords(value)), icon('chevron-down', 16));
  }

  function paintCal(): void {
    clear(pop);
    const first = new Date(month.getFullYear(), month.getMonth(), 1);
    const lead = (first.getDay() + 6) % 7;
    const step = (n: number): void => {
      month = new Date(month.getFullYear(), month.getMonth() + n, 1);
      focus = new Date(month);
      paintCal();
    };
    const grid = h('div', { class: 'p-cal-grid', role: 'grid' }, DAYS.map((d) => h('span', { class: 'p-cal-dow' }, d)));
    const today = iso(new Date());
    for (let i = 0; i < 42; i += 1) {
      const d = new Date(month.getFullYear(), month.getMonth(), 1 - lead + i);
      const s = iso(d);
      const out = d.getMonth() !== month.getMonth();
      if (i === 35 && out && d > first) break;
      const ok = allowed(s);
      grid.appendChild(
        h(
          'button',
          {
            type: 'button',
            class: `p-cal-day${out ? ' p-cal-out' : ''}${s === today ? ' p-cal-today' : ''}${s === value ? ' p-cal-on' : ''}${s === iso(focus) ? ' p-cal-focus' : ''}`,
            disabled: !ok,
            'data-date': s,
            'aria-label': dateWords(s),
            'aria-pressed': s === value ? 'true' : 'false',
            tabindex: s === iso(focus) ? 0 : -1,
            onclick: () => pick(s),
          },
          String(d.getDate()),
        ),
      );
    }
    pop.append(
      h(
        'div',
        { class: 'p-cal-head' },
        h('button', { type: 'button', class: 'p-iconbtn p-cal-nav', 'aria-label': 'Previous month', onclick: () => step(-1) }, icon('back', 16)),
        h('b', null, `${MONTHS[month.getMonth()]} ${month.getFullYear()}`),
        h('button', { type: 'button', class: 'p-iconbtn p-cal-nav p-cal-next', 'aria-label': 'Next month', onclick: () => step(1) }, icon('back', 16)),
      ),
      grid,
      h(
        'div',
        { class: 'p-cal-foot' },
        allowed(today) ? h('button', { type: 'button', class: 'p-btn p-btn-sm', onclick: () => pick(today) }, 'Today') : null,
      ),
    );
  }

  function pick(s: string): void {
    close();
    button.focus();
    if (s === value) return;
    value = s;
    paintButton();
    opts.onChange(s);
  }

  function open(): void {
    listen();
    for (const p of [...openPopups]) p.close();
    isOpen = true;
    openPopups.add(closer);
    month = parse(value) ?? new Date();
    focus = parse(value) ?? new Date();
    paintCal();
    pop.hidden = false;
    root.classList.add('p-open');
    button.setAttribute('aria-expanded', 'true');
    place(root, pop);
    (pop.querySelector('.p-cal-focus') as HTMLElement | null)?.focus();
  }

  function close(): void {
    if (!isOpen) return;
    isOpen = false;
    openPopups.delete(closer);
    pop.hidden = true;
    root.classList.remove('p-open');
    button.setAttribute('aria-expanded', 'false');
  }

  pop.addEventListener('keydown', (e) => {
    const moves: Record<string, number> = { ArrowLeft: -1, ArrowRight: 1, ArrowUp: -7, ArrowDown: 7 };
    if (e.key in moves) {
      e.preventDefault();
      focus = new Date(focus.getFullYear(), focus.getMonth(), focus.getDate() + moves[e.key]);
      if (focus.getMonth() !== month.getMonth() || focus.getFullYear() !== month.getFullYear()) month = new Date(focus.getFullYear(), focus.getMonth(), 1);
      paintCal();
      (pop.querySelector('.p-cal-focus') as HTMLElement | null)?.focus();
    } else if (e.key === 'Escape') {
      e.preventDefault();
      close();
      button.focus();
    }
  });
  button.addEventListener('click', () => (isOpen ? close() : open()));
  paintButton();
  return root;
}

// ── tooltips ────────────────────────────────────────────────────────────────

let tip: HTMLElement | null = null;
let tipFor: Element | null = null;

function hideTip(): void {
  tipFor = null;
  if (tip) tip.hidden = true;
}

/** Turns every `title` (HTML attribute or SVG <title>) into the page's tooltip. */
export function installTooltips(host: HTMLElement): void {
  host.addEventListener('pointerover', (e) => {
    if ((e as PointerEvent).pointerType === 'touch') return;
    let el = e.target as Element | null;
    while (el && el !== host) {
      // an SVG <title> child, or a title attribute: moved to data-tip so the
      // browser's own tooltip never appears
      const svgTitle = Array.from(el.children).find((c) => c.tagName.toLowerCase() === 'title');
      if (svgTitle) {
        el.setAttribute('data-tip', svgTitle.textContent ?? '');
        svgTitle.remove();
      }
      const attr = el.getAttribute('title');
      if (attr !== null) {
        if (attr) el.setAttribute('data-tip', attr);
        el.removeAttribute('title');
      }
      if (el.hasAttribute('data-tip')) break;
      el = el.parentElement;
    }
    if (!el || el === host || !el.getAttribute('data-tip')) {
      hideTip();
      return;
    }
    if (tipFor === el) return;
    tipFor = el;
    if (!tip || !tip.isConnected) {
      tip = h('div', { class: 'p-tip', role: 'tooltip', hidden: true });
      host.appendChild(tip);
    }
    tip.textContent = el.getAttribute('data-tip');
    tip.hidden = false;
    const r = el.getBoundingClientRect();
    const w = tip.offsetWidth;
    const left = Math.max(8, Math.min(window.innerWidth - w - 8, r.left + r.width / 2 - w / 2));
    const below = r.bottom + 8 + tip.offsetHeight < window.innerHeight;
    tip.style.left = `${left}px`;
    tip.style.top = `${below ? r.bottom + 8 : r.top - tip.offsetHeight - 8}px`;
  });
  host.addEventListener('pointerout', (e) => {
    const to = (e as PointerEvent).relatedTarget as Node | null;
    if (tipFor && to && tipFor.contains(to)) return;
    hideTip();
  });
  window.addEventListener('scroll', hideTip, true);
  host.addEventListener('mousedown', hideTip);
}

// ── a text prompt ───────────────────────────────────────────────────────────

/** The page's `window.prompt`: resolves to the text, or null when cancelled. */
export function promptBox(title: string, label: string, action: string, value = ''): Promise<string | null> {
  return new Promise((resolve) => {
    const d = dialog(title);
    const input = h('input', { class: 'p-input', value, 'aria-label': label, style: 'width:100%' }) as HTMLInputElement;
    let done = false;
    const finish = (v: string | null): void => {
      if (done) return;
      done = true;
      d.close();
      resolve(v);
    };
    const ok = h('button', { type: 'button', class: 'p-btn p-btn-primary', onclick: () => input.value.trim() && finish(input.value.trim()) }, action);
    input.addEventListener('keydown', (e) => {
      if (e.key === 'Enter' && input.value.trim()) finish(input.value.trim());
    });
    d.body.append(h('label', { class: 'p-field' }, h('span', { class: 'p-label' }, label), input));
    d.foot.append(h('button', { type: 'button', class: 'p-btn', onclick: () => finish(null) }, 'Cancel'), ok);
    const observer = new MutationObserver(() => {
      if (!d.root.isConnected) {
        observer.disconnect();
        finish(null);
      }
    });
    observer.observe(d.root.parentElement ?? document.body, { childList: true });
    input.focus();
  });
}
