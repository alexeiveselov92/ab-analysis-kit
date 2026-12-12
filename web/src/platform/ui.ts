// Shared widgets: tabs, segmented controls, verdict chips, menus, dialogs,
// toasts. Each is a function returning elements; state lives in the view.

import { clear, h, hint, icon, message } from './dom';
import type { Judgement, Tone } from './format';

export interface TabSpec<T extends string> {
  id: T;
  label: string;
  count?: number | string | null;
  countClass?: string;
  hint?: string;
}

/** A tab bar. `onPick` re-renders the owner; the bar itself is stateless. */
export function tabs<T extends string>(
  specs: Array<TabSpec<T>>,
  selected: T,
  onPick: (id: T) => void,
  label: string,
): HTMLElement {
  return h(
    'div',
    { class: 'p-tabs', role: 'tablist', 'aria-label': label },
    specs.map((spec) =>
      h(
        'button',
        {
          type: 'button',
          role: 'tab',
          class: 'p-tab',
          'aria-selected': spec.id === selected ? 'true' : 'false',
          title: spec.hint ?? null,
          onclick: () => onPick(spec.id),
        },
        spec.label,
        spec.count === undefined || spec.count === null
          ? null
          : h('span', { class: `p-count ${spec.countClass ?? ''}` }, String(spec.count)),
      ),
    ),
  );
}

/** A segmented control: a small choice inside a card. */
export function seg<T extends string>(
  options: Array<{ id: T; label: string; title?: string }>,
  selected: T,
  onPick: (id: T) => void,
  label: string,
): HTMLElement {
  return h(
    'div',
    { class: 'p-seg', role: 'group', 'aria-label': label },
    options.map((option) =>
      h(
        'button',
        {
          type: 'button',
          'aria-pressed': option.id === selected ? 'true' : 'false',
          title: option.title ?? null,
          onclick: () => onPick(option.id),
        },
        option.label,
      ),
    ),
  );
}

export function chip(word: string, tone: Tone, marker = '', title = ''): HTMLElement {
  return h('span', { class: `p-verdict p-t-${tone} ${marker}`.trim(), title: title || null }, word);
}

/** The verdict chip for a judgement, its technical detail on hover. */
export function verdictChip(j: Judgement): HTMLElement {
  return chip(j.word, j.tone, j.marker, [j.sentence, j.detail].filter(Boolean).join(' — '));
}

export function tags(list: string[], onTag?: (tag: string) => void): HTMLElement | null {
  if (list.length === 0) return null;
  return h(
    'div',
    { class: 'p-tags' },
    list.map((tag) =>
      onTag
        ? h(
            'button',
            {
              type: 'button',
              class: 'p-tag',
              title: `Show only “${tag}”`,
              onclick: (event: Event) => {
                event.stopPropagation();
                onTag(tag);
              },
            },
            tag,
          )
        : h('span', { class: 'p-tag' }, tag),
    ),
  );
}

export interface MenuItem {
  label: string;
  note?: string;
  danger?: boolean;
  run: () => void;
}

function closeMenus(): void {
  for (const open of document.querySelectorAll('.p-menu.p-open')) open.classList.remove('p-open');
}

// One document listener for every menu: a menu is re-created on each repaint,
// and a listener per instance would outlive it.
let listening = false;
function listenOnce(): void {
  if (listening) return;
  listening = true;
  document.addEventListener('click', closeMenus);
  document.addEventListener('keydown', (event) => {
    if (event.key === 'Escape') closeMenus();
  });
}

/** A "⋯" menu for the actions that are not the page's main one. */
export function menu(items: MenuItem[], label = 'More actions'): HTMLElement | null {
  if (items.length === 0) return null;
  const wrap = h('div', { class: 'p-menu' });
  const close = (): void => wrap.classList.remove('p-open');
  listenOnce();
  const toggle = h(
    'button',
    {
      type: 'button',
      class: 'p-iconbtn',
      'aria-label': label,
      title: label,
      'aria-haspopup': 'menu',
      onclick: (event: Event) => {
        event.stopPropagation();
        const open = !wrap.classList.contains('p-open');
        closeMenus();
        if (open) wrap.classList.add('p-open');
      },
    },
    icon('more'),
  );
  wrap.appendChild(toggle);
  wrap.appendChild(
    h(
      'div',
      { class: 'p-menu-list', role: 'menu' },
      items.map((item) =>
        h(
          'button',
          {
            type: 'button',
            role: 'menuitem',
            class: item.danger ? 'p-menu-danger' : null,
            onclick: () => {
              close();
              item.run();
            },
          },
          item.label,
          item.note ? h('small', null, item.note) : null,
        ),
      ),
    ),
  );
  return wrap;
}

let toastHost: HTMLElement | null = null;

export function toast(text: string, ms = 5000): void {
  if (!toastHost || !toastHost.isConnected) {
    toastHost = h('div', { class: 'p-toasts', role: 'status', 'aria-live': 'polite' });
    (document.querySelector('.p-app') ?? document.body).appendChild(toastHost);
  }
  const node = h('div', { class: 'p-toast' }, text);
  toastHost.appendChild(node);
  window.setTimeout(() => node.remove(), ms);
}

export interface Dialog {
  root: HTMLElement;
  body: HTMLElement;
  foot: HTMLElement;
  close(): void;
}

/** A modal dialog. Escape and the backdrop close it. */
export function dialog(title: string, opts: { wide?: boolean } = {}): Dialog {
  const body = h('div', { class: 'p-dialog-body' });
  const foot = h('div', { class: 'p-dialog-foot' });
  const box = h(
    'div',
    {
      class: 'p-dialog',
      role: 'dialog',
      'aria-modal': 'true',
      'aria-label': title,
      style: opts.wide ? 'width:min(980px,100%)' : null,
    },
    h(
      'div',
      { class: 'p-dialog-head' },
      h('h2', { class: 'p-h2', style: 'flex:1' }, title),
      h('button', { type: 'button', class: 'p-iconbtn', 'aria-label': 'Close', onclick: () => close() }, icon('x')),
    ),
    body,
    foot,
  );
  const root = h('div', { class: 'p-overlay' }, box);
  const onKey = (event: KeyboardEvent): void => {
    if (event.key === 'Escape') close();
  };
  function close(): void {
    root.remove();
    document.removeEventListener('keydown', onKey);
  }
  root.addEventListener('click', (event) => {
    if (event.target === root) close();
  });
  document.addEventListener('keydown', onKey);
  (document.querySelector('.p-app') ?? document.body).appendChild(root);
  return { root, body, foot, close };
}

/** A two-button confirmation; resolves to whether the person confirmed. */
export function confirmBox(
  title: string,
  text: Array<string | HTMLElement>,
  action: string,
  danger = false,
): Promise<boolean> {
  return new Promise((resolve) => {
    const d = dialog(title);
    for (const part of text) d.body.appendChild(typeof part === 'string' ? h('p', null, part) : part);
    let done = false;
    const finish = (value: boolean): void => {
      if (done) return;
      done = true;
      d.close();
      resolve(value);
    };
    d.foot.appendChild(h('button', { type: 'button', class: 'p-btn', onclick: () => finish(false) }, 'Cancel'));
    d.foot.appendChild(
      h(
        'button',
        { type: 'button', class: `p-btn ${danger ? 'p-btn-danger' : 'p-btn-primary'}`, onclick: () => finish(true) },
        action,
      ),
    );
    const observer = new MutationObserver(() => {
      if (!d.root.isConnected) {
        observer.disconnect();
        finish(false);
      }
    });
    observer.observe(d.root.parentNode ?? document.body, { childList: true });
  });
}

/** Run an async action behind a button: disabled while it runs, errors toasted. */
export async function busy<T>(button: HTMLElement | null, work: () => Promise<T>): Promise<T | undefined> {
  if (button) button.setAttribute('disabled', '');
  try {
    return await work();
  } catch (err) {
    toast(message(err), 8000);
    return undefined;
  } finally {
    if (button) button.removeAttribute('disabled');
  }
}

export function loading(text = 'Loading…'): HTMLElement {
  return h('div', { class: 'p-empty p-skel' }, text);
}

export function failed(err: unknown, retry?: () => void): HTMLElement {
  return h(
    'div',
    { class: 'p-empty' },
    h('div', { class: 'p-error', style: 'display:inline-block;text-align:left' }, message(err)),
    retry
      ? h('div', { style: 'margin-top:10px' }, h('button', { type: 'button', class: 'p-btn', onclick: retry }, 'Try again'))
      : null,
  );
}

export function labelWithHint(text: string, help?: string): HTMLElement {
  return h('span', { class: 'p-label' }, text, help ? hint(help) : null);
}

export function replace(node: HTMLElement, ...children: Array<Node | null>): void {
  clear(node);
  for (const child of children) if (child) node.appendChild(child);
}
