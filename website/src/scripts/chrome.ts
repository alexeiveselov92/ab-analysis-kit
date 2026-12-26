// The landing's chrome: the theme toggle, the demo's sliders, the copy buttons.
//
// The theme is the docs' own (Starlight's `starlight-theme` key), so a switch
// here is the switch on every docs page too. The head script sets it before
// paint; this only flips it. The canvas demo reads its colours off :root at
// draw time, so a resize event repaints it in the new theme.

const KEY = 'starlight-theme';

function setTheme(theme: 'light' | 'dark'): void {
  document.documentElement.dataset.theme = theme;
  try {
    localStorage.setItem(KEY, theme);
  } catch {
    /* private mode: the switch still holds for this page */
  }
  window.dispatchEvent(new Event('resize'));
}

document.getElementById('theme-toggle')?.addEventListener('click', () => {
  setTheme(document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark');
});

// The demo sliders are drawn (see landing.css): WebKit has no progress pseudo,
// so the filled part of the track is a gradient sized by --fill.
for (const el of document.querySelectorAll<HTMLInputElement>('.abk-demo-ctl input[type="range"]')) {
  const paint = (): void => {
    const min = Number(el.min || 0);
    const max = Number(el.max || 100);
    el.style.setProperty('--fill', `${((Number(el.value) - min) / (max - min || 1)) * 100}%`);
  };
  paint();
  el.addEventListener('input', paint);
}

// Commands: a click copies the full text, which can be longer than what is shown.
for (const el of document.querySelectorAll<HTMLButtonElement>('[data-copy]')) {
  const hint = el.querySelector<HTMLElement>('.copy-hint');
  const label = hint?.textContent ?? 'Copy';
  let timer = 0;
  el.addEventListener('click', async () => {
    let text = 'Copied';
    try {
      await navigator.clipboard.writeText(el.dataset.copy ?? '');
    } catch {
      text = 'Select it'; // no clipboard access: leave the command selected instead
      const code = el.querySelector('code') ?? el.closest('.term')?.querySelector('.term-body');
      if (code) getSelection()?.selectAllChildren(code);
    }
    if (hint) hint.textContent = text;
    window.clearTimeout(timer);
    timer = window.setTimeout(() => {
      if (hint) hint.textContent = label;
    }, 1800);
  });
}
