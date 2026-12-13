// The page's own tooltip for the baked renderers (report, explore, dashboard).
//
// A `title` attribute is drawn by the browser — its font, its colours, its
// delay, deaf to the theme. This turns every `title` under a root into a
// tooltip drawn in the page's tokens, and the browser never shows its own.
// Framework-free, no hex: the colours are the host page's --abk-* tokens.

const STYLE_ID = 'abk-tip-style';
const CSS =
  '.abk-tip{position:fixed;z-index:2147483000;pointer-events:none;max-width:300px;' +
  'background:var(--abk-ink);color:var(--abk-card);font:13px/1.45 var(--abk-sans,system-ui,sans-serif);' +
  'padding:7px 10px;border-radius:8px;box-shadow:0 8px 24px rgba(0,0,0,.18);white-space:pre-line;}';

export function installTooltips(root: HTMLElement): void {
  if (!document.getElementById(STYLE_ID)) {
    const style = document.createElement('style');
    style.id = STYLE_ID;
    style.textContent = CSS;
    document.head.appendChild(style);
  }
  let tip: HTMLElement | null = null;
  let current: Element | null = null;
  const hide = (): void => {
    current = null;
    if (tip) tip.hidden = true;
  };
  root.addEventListener('pointerover', (event) => {
    if ((event as PointerEvent).pointerType === 'touch') return;
    let el = event.target as Element | null;
    while (el && el !== root.parentElement) {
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
      if (el.getAttribute('data-tip')) break;
      el = el.parentElement;
    }
    if (!el || el === root.parentElement || !el.getAttribute('data-tip')) {
      hide();
      return;
    }
    if (current === el) return;
    current = el;
    if (!tip || !tip.isConnected) {
      tip = document.createElement('div');
      tip.className = 'abk-tip';
      tip.setAttribute('role', 'tooltip');
      document.body.appendChild(tip);
    }
    tip.textContent = el.getAttribute('data-tip');
    tip.hidden = false;
    const r = el.getBoundingClientRect();
    const w = tip.offsetWidth;
    tip.style.left = `${Math.max(8, Math.min(window.innerWidth - w - 8, r.left + r.width / 2 - w / 2))}px`;
    const below = r.bottom + 8 + tip.offsetHeight < window.innerHeight;
    tip.style.top = `${below ? r.bottom + 8 : r.top - tip.offsetHeight - 8}px`;
  });
  root.addEventListener('pointerout', (event) => {
    const to = (event as PointerEvent).relatedTarget as Node | null;
    if (current && to && current.contains(to)) return;
    hide();
  });
  root.addEventListener('mousedown', hide);
  window.addEventListener('scroll', hide, true);
}
