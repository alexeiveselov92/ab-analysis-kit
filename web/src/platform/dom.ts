// A small DOM builder: the web is framework-free (the renderer invariant), so
// every view is plain elements built through `h`.

type Child = Node | string | number | null | undefined | false | Child[];
type Attrs = Record<string, unknown>;

/** `h('div', {class: 'x', onclick: fn}, child, …)` — `on*` keys bind listeners,
 * `style` takes a string, a `false`/`null` attribute is omitted. */
export function h(tag: string, attrs: Attrs | null = null, ...children: Child[]): HTMLElement {
  const node = document.createElement(tag);
  if (attrs) {
    for (const [key, value] of Object.entries(attrs)) {
      if (value === null || value === undefined || value === false) continue;
      if (key.startsWith('on') && typeof value === 'function') {
        node.addEventListener(key.slice(2), value as EventListener);
      } else if (key === 'class') {
        node.className = String(value);
      } else if (key === 'html') {
        node.innerHTML = String(value); // only for the app's own static SVG icons
      } else if (value === true) {
        node.setAttribute(key, '');
      } else {
        node.setAttribute(key, String(value));
      }
    }
  }
  append(node, children);
  return node;
}

export function append(node: Node, children: Child[]): void {
  for (const child of children) {
    if (child === null || child === undefined || child === false) continue;
    if (Array.isArray(child)) append(node, child);
    else node.appendChild(typeof child === 'object' ? child : document.createTextNode(String(child)));
  }
}

export function clear(node: Node): void {
  while (node.firstChild) node.removeChild(node.firstChild);
}

const SVG_NS = 'http://www.w3.org/2000/svg';

/** An SVG element; numbers become attribute strings. */
export function s(tag: string, attrs: Attrs = {}, ...children: Array<Node | string | null>): SVGElement {
  const node = document.createElementNS(SVG_NS, tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (value === null || value === undefined || value === false) continue;
    node.setAttribute(key, String(value));
  }
  for (const child of children) {
    if (child === null) continue;
    node.appendChild(typeof child === 'string' ? document.createTextNode(child) : child);
  }
  return node;
}

/** The app's line icons (24px grid, currentColor). */
const ICONS: Record<string, string> = {
  moon: '<path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z"/>',
  sun: '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  search: '<circle cx="11" cy="11" r="7"/><path d="M20 20l-3.5-3.5"/>',
  info: '<circle cx="12" cy="12" r="9"/><path d="M12 11v5M12 8h.01"/>',
  flask: '<path d="M9 3h6M10 3v6L4.5 18.5A1.7 1.7 0 0 0 6 21h12a1.7 1.7 0 0 0 1.5-2.5L14 9V3"/>',
  chart: '<path d="M4 20V10M10 20V4M16 20v-7M22 20H2"/>',
  ruler: '<path d="M3 17 17 3l4 4L7 21z"/><path d="M7 13l2 2M10 10l2 2M13 7l2 2"/>',
  clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
  check: '<path d="M5 12.5 10 17 19 7"/>',
  okc: '<circle cx="12" cy="12" r="9"/><path d="M8 12.5l2.7 2.7L16.5 9.5"/>',
  minusc: '<circle cx="12" cy="12" r="9"/><path d="M8 12h8"/>',
  alert: '<path d="M12 3 2 20h20z"/><path d="M12 10v4M12 17h.01"/>',
  x: '<path d="M6 6l12 12M18 6 6 18"/>',
  more: '<circle cx="5" cy="12" r="1.3"/><circle cx="12" cy="12" r="1.3"/><circle cx="19" cy="12" r="1.3"/>',
  back: '<path d="M15 5l-7 7 7 7"/>',
  refresh: '<path d="M20 11A8 8 0 1 0 18 17"/><path d="M20 4v7h-7"/>',
  download: '<path d="M12 4v11M7 10l5 5 5-5M5 20h14"/>',
  external: '<path d="M14 4h6v6M20 4l-9 9M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5"/>',
  copy: '<rect x="8" y="8" width="12" height="12" rx="2"/><path d="M16 8V5a1 1 0 0 0-1-1H5a1 1 0 0 0-1 1v10a1 1 0 0 0 1 1h3"/>',
  bookmark: '<path d="M6 3h12v18l-6-4-6 4z"/>',
  'chevron-down': '<path d="M6 9l6 6 6-6"/>',
  calendar: '<rect x="3" y="5" width="18" height="16" rx="2"/><path d="M3 10h18M8 3v4M16 3v4"/>',
};

export function icon(name: keyof typeof ICONS | string, size = 18): HTMLElement {
  const wrap = h('span', { class: 'p-icon', 'aria-hidden': 'true' });
  wrap.innerHTML =
    `<svg width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" ` +
    `stroke-width="2" stroke-linecap="round" stroke-linejoin="round">${ICONS[name] ?? ''}</svg>`;
  return wrap;
}

/** A hint: the ⓘ button whose text is the technical detail a plain sentence
 * left out. `title` for a mouse, `aria-label` for a screen reader, and a tap
 * toggles a popover so a phone can read it too. */
export function hint(text: string): HTMLElement {
  const pop = h('span', { class: 'p-hint-pop', role: 'tooltip' }, text);
  const button = h(
    'button',
    {
      type: 'button',
      class: 'p-hint',
      'aria-label': text,
      onclick: (event: Event) => {
        event.stopPropagation();
        event.preventDefault();
        wrap.classList.toggle('p-open');
      },
    },
    icon('info', 15),
  );
  const wrap = h('span', { class: 'p-hint-wrap' }, button, pop);
  return wrap;
}

/** The Diverge mark (docs/design), drawn on the accent tile. */
export function logo(size = 24): HTMLElement {
  const wrap = h('span', { class: 'p-logo', 'aria-hidden': 'true' });
  wrap.innerHTML =
    `<svg width="${size}" height="${size}" viewBox="0 0 100 100"><rect width="100" height="100" rx="22" ` +
    `fill="currentColor"/><g fill="none" stroke="var(--p-on-accent)" stroke-width="9" ` +
    `stroke-linecap="round" stroke-linejoin="round"><polyline points="16 52 36 52"/>` +
    `<polyline points="36 52 82 30"/><polyline points="36 52 82 64"/></g>` +
    `<circle cx="82" cy="30" r="7" fill="var(--p-on-accent)"/></svg>`;
  return wrap;
}

export function message(err: unknown): string {
  return err instanceof Error ? err.message : String(err);
}
