// Every internal link of the built site must land on a page, a file or an anchor
// that exists. Run after `astro build`: `npm run check:links`.
import { promises as fs } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const DIST = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', 'dist');
const files = new Set();
for (const f of await fs.readdir(DIST, { recursive: true, withFileTypes: true })) {
  if (f.isFile()) files.add('/' + path.relative(DIST, path.join(f.parentPath, f.name)).split(path.sep).join('/'));
}

const pages = new Map(); // served route -> { html, ids }
for (const f of files) {
  if (!f.endsWith('.html')) continue;
  const html = await fs.readFile(path.join(DIST, f), 'utf8');
  pages.set(f.replace(/index\.html$/, ''), { html, ids: new Set([...html.matchAll(/\bid="([^"]+)"/g)].map((m) => m[1])) });
}

const bad = [];
let checked = 0;
for (const [route, { html }] of pages) {
  for (const [, raw] of html.matchAll(/<a\s[^>]*?href="([^"]*)"/g)) {
    if (/^(https?:|mailto:)/.test(raw)) continue;
    checked++;
    const url = new URL(raw.replaceAll('&amp;', '&'), 'http://site' + route);
    const to = decodeURIComponent(url.pathname);
    const anchor = decodeURIComponent(url.hash.slice(1));
    if (!pages.has(to) && !files.has(to)) bad.push(`${route}: ${raw} (no such page)`);
    else if (anchor && pages.has(to) && !pages.get(to).ids.has(anchor)) bad.push(`${route}: ${raw} (no such anchor)`);
  }
}
for (const b of new Set(bad)) console.error('  ! ' + b);
console.log(`check-links: ${pages.size} pages, ${checked} internal links, ${new Set(bad).size} broken`);
process.exit(bad.length ? 1 : 0);
