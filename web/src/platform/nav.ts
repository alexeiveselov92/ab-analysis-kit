// The hash router. The server serves one page at `/`, so every place lives
// after the `#` and a link can be shared or bookmarked.

export type Place = 'experiments' | 'metrics' | 'audiences' | 'plan' | 'activity';

export interface Route {
  place: Place;
  /** the path segments after the place, decoded */
  parts: string[];
  /** the hash's own query (`#/metrics/x?tab=time`) */
  query: URLSearchParams;
}

export function parseRoute(hash: string): Route {
  const raw = hash.replace(/^#\/?/, '');
  const [path, qs = ''] = raw.split('?');
  const parts = path.split('/').filter(Boolean).map((part) => decodeURIComponent(part));
  const query = new URLSearchParams(qs);
  const head = parts[0];
  if (head === 'e') return { place: 'experiments', parts: parts.slice(1), query };
  if (head === 'metrics' || head === 'audiences' || head === 'plan' || head === 'activity') {
    return { place: head, parts: parts.slice(1), query };
  }
  return { place: 'experiments', parts: [], query };
}

/** A hash link: `link('e', name)` → `#/e/<name>`. */
export function link(...parts: string[]): string {
  return `#/${parts.map((part) => encodeURIComponent(part)).join('/')}`;
}

export function go(href: string): void {
  if (window.location.hash === href) window.dispatchEvent(new HashChangeEvent('hashchange'));
  else window.location.hash = href;
}

/** Replace the hash's query without a history entry (filters, tabs). */
export function setQuery(query: URLSearchParams): void {
  const [path] = window.location.hash.split('?');
  const qs = query.toString();
  history.replaceState(null, '', `${window.location.pathname}${window.location.search}${path || '#/'}${qs ? `?${qs}` : ''}`);
}

