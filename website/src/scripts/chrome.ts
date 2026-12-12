// The landing's chrome: the theme toggle and the GitHub star count.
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

// Stars: one unauthenticated GitHub call per tab session (60/hour per IP is
// plenty), cached in sessionStorage; on any failure the count simply stays hidden.
const stars = document.getElementById('gh-stars');
if (stars) {
  const CACHE = 'abk-gh-stars';
  const show = (n: number): void => {
    stars.textContent = n >= 1000 ? `★ ${(n / 1000).toFixed(1)}k` : `★ ${n}`;
    stars.hidden = false;
  };
  const cached = Number(sessionStorage.getItem(CACHE));
  if (cached > 0) show(cached);
  else
    fetch('https://api.github.com/repos/alexeiveselov92/ab-analysis-kit', { headers: { Accept: 'application/vnd.github+json' } })
      .then((r) => (r.ok ? r.json() : null))
      .then((j: { stargazers_count?: number } | null) => {
        const n = j?.stargazers_count;
        if (typeof n === 'number' && n > 0) {
          sessionStorage.setItem(CACHE, String(n));
          show(n);
        }
      })
      .catch(() => undefined);
}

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
