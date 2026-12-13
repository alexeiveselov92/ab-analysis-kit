// Build-time project numbers for the landing: GitHub stars and PyPI downloads.
//
// Fetched when the site is BUILT, not in the browser: pypistats sends no CORS
// header, so a page cannot ask it. website.yml rebuilds the site daily so the
// numbers do not go stale. A source that is down, slow or answers oddly yields
// null and the number is simply not shown — never a made-up fallback.
//
// Installs, not downloads. PyPI's raw count is mostly robots: in December 2026
// 998 of abkit's 1103 monthly downloads (90%) carried no operating system and
// no Python version. pip and uv always send both; scanners, mirrors and
// scrapers do not. So the number is pypistats' per-OS series with the `null`
// row dropped, summed over the last 30 days. Someone's CI installing abkit
// still counts (that is a pipeline using it); abkit's own CI never does — it
// installs the checkout or the built wheel, never the package from PyPI.

const REPO_API = 'https://api.github.com/repos/alexeiveselov92/ab-analysis-kit';
const PYPISTATS = 'https://pypistats.org/api/packages/ab-analysis-kit/system';
const TIMEOUT_MS = 8000;
const WINDOW_DAYS = 30;

async function getJson(url: string): Promise<unknown> {
  try {
    const reply = await fetch(url, {
      headers: { Accept: 'application/json', 'User-Agent': 'abkit-website-build' },
      signal: AbortSignal.timeout(TIMEOUT_MS),
    });
    return reply.ok ? await reply.json() : null;
  } catch {
    return null;
  }
}

export async function githubStars(): Promise<number | null> {
  const body = (await getJson(REPO_API)) as { stargazers_count?: unknown } | null;
  const n = body?.stargazers_count;
  return typeof n === 'number' && Number.isFinite(n) && n >= 0 ? n : null;
}

/** Installs that reported an OS over the newest WINDOW_DAYS days, or null
 *  when fewer days are reported. */
export function monthlyInstalls(body: unknown): number | null {
  const data = (body as { data?: unknown } | null)?.data;
  if (!Array.isArray(data)) return null;
  const rows = data.filter(
    (row): row is { category: string; date: string; downloads: number } =>
      typeof row?.date === 'string' && typeof row?.category === 'string' && typeof row?.downloads === 'number',
  );
  const days = [...new Set(rows.map((row) => row.date))].sort();
  if (days.length < WINDOW_DAYS) return null;
  const window = new Set(days.slice(-WINDOW_DAYS));
  return rows
    .filter((row) => window.has(row.date) && row.category !== 'null')
    .reduce((total, row) => total + row.downloads, 0);
}

export async function pypiInstalls(): Promise<number | null> {
  return monthlyInstalls(await getJson(PYPISTATS));
}

/** 1103 → "1.1k", 950 → "950". */
export function compact(n: number): string {
  if (n < 1000) return String(n);
  const k = n / 1000;
  return `${k >= 10 ? Math.round(k) : k.toFixed(1).replace(/\.0$/, '')}k`;
}
