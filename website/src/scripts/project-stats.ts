// Build-time project numbers for the landing: GitHub stars and PyPI downloads.
//
// Fetched when the site is BUILT, not in the browser: pypistats sends no CORS
// header, so a page cannot ask it. website.yml rebuilds the site daily so the
// numbers do not go stale. A source that is down, slow or answers oddly yields
// null and the number is simply not shown — never a made-up fallback.
//
// Downloads are pypistats' `without_mirrors` series (bandersnatch mirrors
// excluded), summed over the last 30 days it reports. abkit's own CI does not
// inflate it: every CI job installs the local checkout or the built wheel, not
// the package from PyPI.

const REPO_API = 'https://api.github.com/repos/alexeiveselov92/ab-analysis-kit';
const PYPISTATS = 'https://pypistats.org/api/packages/ab-analysis-kit/overall?mirrors=false';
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

/** Sum of the newest WINDOW_DAYS daily counts, or null when fewer are reported. */
export function monthlyDownloads(body: unknown): number | null {
  const data = (body as { data?: unknown } | null)?.data;
  if (!Array.isArray(data)) return null;
  const days = data
    .filter(
      (row): row is { category: string; date: string; downloads: number } =>
        typeof row?.date === 'string' &&
        row.category === 'without_mirrors' &&
        typeof row.downloads === 'number',
    )
    .sort((a, b) => a.date.localeCompare(b.date));
  if (days.length < WINDOW_DAYS) return null;
  return days.slice(-WINDOW_DAYS).reduce((total, row) => total + row.downloads, 0);
}

export async function pypiDownloads(): Promise<number | null> {
  return monthlyDownloads(await getJson(PYPISTATS));
}

/** 1103 → "1.1k", 950 → "950". */
export function compact(n: number): string {
  if (n < 1000) return String(n);
  const k = n / 1000;
  return `${k >= 10 ? Math.round(k) : k.toFixed(1).replace(/\.0$/, '')}k`;
}
