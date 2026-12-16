// Small SVG charts. SVG rather than canvas: they are few points, they theme
// through CSS variables, and a hover title is free.

import { s } from './dom';
import type { Tone } from './format';

const toneVar = (tone: Tone): string => `var(--p-${tone === 'muted' ? 'zero' : tone})`;

/**
 * A range bar, read like a forest plot: the likely range as a thin line with end
 * caps, the estimate as a small dot, zero as a solid vertical rule. Coloured only
 * when the range clears zero, so a grey bar reads "could be no difference" at a
 * glance.
 *
 * `scale` is the half-width of a domain SHARED by several bars (one metric across
 * experiments). `null` scales the bar to itself — its range and zero — which is
 * what a table of different metrics needs: the question there is where zero sits,
 * not how two units compare. A range past a shared domain is drawn open-ended.
 */
export function rangeBar(
  effect: number | null,
  lo: number | null,
  hi: number | null,
  scale: number | null,
  tone: Tone,
  width = 120,
  label = '',
): SVGElement {
  const height = 22;
  const mid = height / 2;
  const svg = s('svg', {
    width,
    height,
    viewBox: `0 0 ${width} ${height}`,
    role: label ? 'img' : null,
    'aria-label': label || null,
    'aria-hidden': label ? null : 'true',
    class: 'p-rangebar',
  });
  if (label) svg.appendChild(s('title', {}, label));
  const fin = (v: number | null): v is number => v !== null && Number.isFinite(v);
  let min: number;
  let max: number;
  if (scale !== null && scale > 0) {
    min = -scale;
    max = scale;
  } else {
    const vs = [0, lo, hi, effect].filter(fin);
    min = Math.min(...vs);
    max = Math.max(...vs);
    const pad = (max - min || Math.abs(max) || 1) * 0.12;
    min -= pad;
    max += pad;
  }
  const inner = width - 8;
  const x = (v: number): number => 4 + ((Math.max(min, Math.min(max, v)) - min) / (max - min)) * inner;
  const color = tone === 'win' || tone === 'lose' || tone === 'hold' ? toneVar(tone) : 'var(--p-muted)';
  svg.appendChild(s('line', { x1: x(0), y1: 2, x2: x(0), y2: height - 2, stroke: 'var(--p-zero)', 'stroke-width': 1.5 }));
  if (fin(lo) && fin(hi)) {
    const [a, b] = [x(lo), x(hi)];
    svg.appendChild(s('line', { x1: a, y1: mid, x2: b, y2: mid, stroke: color, 'stroke-width': 2 }));
    if (lo >= min) svg.appendChild(s('line', { x1: a, y1: mid - 4, x2: a, y2: mid + 4, stroke: color, 'stroke-width': 2 }));
    if (hi <= max) svg.appendChild(s('line', { x1: b, y1: mid - 4, x2: b, y2: mid + 4, stroke: color, 'stroke-width': 2 }));
  }
  if (fin(effect)) {
    svg.appendChild(
      s('circle', { cx: x(effect), cy: mid, r: 3.5, fill: color, stroke: 'var(--p-surface)', 'stroke-width': 1.5 }),
    );
  }
  return svg;
}

/**
 * The drawing width in user units: the viewport's, capped. A fixed 900-unit
 * viewBox shrunk onto a phone draws 12-unit labels at ~5px.
 */
export function chartWidth(): number {
  const vw = typeof window !== 'undefined' && window.innerWidth ? window.innerWidth : 1200;
  return Math.round(Math.min(900, Math.max(320, vw - 72)));
}

/** The half-width that fits every interval in a set (a little headroom). */
export function sharedScale(values: Array<number | null | undefined>, floor = 1e-9): number {
  let max = floor;
  for (const v of values) if (v !== null && v !== undefined && Number.isFinite(v)) max = Math.max(max, Math.abs(v));
  return max * 1.1;
}

export interface SeriesDatum {
  x: number; // ms epoch
  y: number | null;
  lo: number | null;
  hi: number | null;
}

/**
 * The day-by-day chart: the cumulative estimate with its interval as a band,
 * zero dashed, and an optional vertical marker (the planned end). `fmt`
 * labels the value axis.
 */
export function seriesChart(
  points: SeriesDatum[],
  fmt: (v: number) => string,
  opts: { marker?: { x: number; label: string } | null; height?: number } = {},
): SVGElement {
  const W = chartWidth();
  const H = opts.height ?? 260;
  const left = 56;
  const right = 12;
  const top = 14;
  const bottom = 28;
  const svg = s('svg', {
    viewBox: `0 0 ${W} ${H}`,
    width: '100%',
    style: 'display:block;max-height:320px',
    role: 'img',
    'aria-label': 'Change against control over time, with the likely range',
    class: 'p-series',
  });
  const usable = points.filter((p) => p.y !== null);
  if (usable.length === 0) return svg;
  // The axis starts at the first look WITH an estimate. Looks before it exist (a day-7 metric has nothing to
  // measure in its first week, a young look may be too small), and starting at them drew an empty stretch.
  points = points.filter((p) => p.x >= usable[0].x);
  let xmin = usable[0].x;
  let xmax = Math.max(...points.map((p) => p.x));
  if (opts.marker) {
    xmin = Math.min(xmin, opts.marker.x);
    xmax = Math.max(xmax, opts.marker.x);
  }
  if (xmax === xmin) xmax = xmin + 86_400_000;
  // The first looks' intervals are enormous (a few users); scaling to them
  // flattens the part a reader came for. The range covers every estimate and
  // the intervals of the later 70% of looks; earlier bands are clipped at the
  // edge, which still reads as "very uncertain early".
  const ys: number[] = [0];
  const settled = Math.floor(points.length * 0.3);
  points.forEach((p, i) => {
    const vs = i >= settled ? [p.y, p.lo, p.hi] : [p.y];
    for (const v of vs) if (v !== null && Number.isFinite(v)) ys.push(v);
  });
  let ymin = Math.min(...ys);
  let ymax = Math.max(...ys);
  const pad = (ymax - ymin || Math.abs(ymax) || 1) * 0.1;
  ymin -= pad;
  ymax += pad;
  const clampY = (y: number): number => Math.min(ymax, Math.max(ymin, y));
  const px = (x: number): number => left + ((x - xmin) / (xmax - xmin)) * (W - left - right);
  const py = (y: number): number => top + (1 - (y - ymin) / (ymax - ymin)) * (H - top - bottom);

  // grid: zero plus two ticks either side
  for (const t of [0, ...ticks(ymin, ymax)]) {
    svg.appendChild(s('line', { x1: left, y1: py(t), x2: W - right, y2: py(t), stroke: 'var(--p-line)' }));
    svg.appendChild(
      s('text', { x: 4, y: py(t) + 4, fill: 'var(--p-muted)', 'font-size': 12, class: 'p-mono' }, fmt(t)),
    );
  }
  svg.appendChild(
    s('line', { x1: left, y1: py(0), x2: W - right, y2: py(0), stroke: 'var(--p-zero)', 'stroke-dasharray': '4 4' }),
  );
  // the band, as one polygon over the points that have both bounds
  const banded = points.filter((p) => p.lo !== null && p.hi !== null);
  if (banded.length > 1) {
    const upper = banded.map((p) => `${px(p.x).toFixed(1)},${py(clampY(p.hi as number)).toFixed(1)}`);
    const lower = banded
      .slice()
      .reverse()
      .map((p) => `${px(p.x).toFixed(1)},${py(clampY(p.lo as number)).toFixed(1)}`);
    svg.appendChild(s('polygon', { points: [...upper, ...lower].join(' '), fill: 'var(--p-band)' }));
  }
  svg.appendChild(
    s('polyline', {
      points: usable.map((p) => `${px(p.x).toFixed(1)},${py(clampY(p.y as number)).toFixed(1)}`).join(' '),
      fill: 'none',
      stroke: 'var(--p-chart)',
      'stroke-width': 2.5,
      'stroke-linejoin': 'round',
    }),
  );
  const last = usable[usable.length - 1];
  svg.appendChild(s('circle', { cx: px(last.x), cy: py(last.y as number), r: 4, fill: 'var(--p-chart)' }));
  if (opts.marker) {
    const mx = px(opts.marker.x);
    svg.appendChild(
      s('line', { x1: mx, y1: top, x2: mx, y2: H - bottom, stroke: 'var(--p-muted)', 'stroke-dasharray': '2 4' }),
    );
    svg.appendChild(
      s(
        'text',
        // left of the line when it sits near the right edge
        mx > W - 110
          ? { x: mx - 6, y: top + 10, fill: 'var(--p-muted)', 'font-size': 12, 'text-anchor': 'end' }
          : { x: mx + 6, y: top + 10, fill: 'var(--p-muted)', 'font-size': 12 },
        opts.marker.label,
      ),
    );
  }
  // x labels: first, middle, last
  // A sub-day cadence can put every look inside two or three days; then the date alone
  // repeats on all three labels, so the time joins it.
  const withTime = xmax - xmin < 3 * 86400000;
  for (const x of [xmin, (xmin + xmax) / 2, xmax]) {
    const d = new Date(x);
    const day = `${d.getDate()} ${['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'][d.getMonth()]}`;
    const label = withTime ? `${day} ${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}` : day;
    const anchor = x === xmin ? 'start' : x === xmax ? 'end' : 'middle';
    svg.appendChild(
      s('text', { x: px(x), y: H - 8, fill: 'var(--p-muted)', 'font-size': 12, 'text-anchor': anchor }, label),
    );
  }
  return svg;
}

function ticks(min: number, max: number): number[] {
  const span = max - min;
  if (!(span > 0)) return [];
  const raw = span / 4;
  const mag = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((v) => v >= raw) ?? raw;
  const out: number[] = [];
  for (let t = Math.ceil(min / step) * step; t <= max; t += step) {
    if (Math.abs(t) > step / 1e6) out.push(t);
  }
  return out;
}

/**
 * Effects over time across experiments: one whisker per experiment × arm at
 * the date of its latest look, coloured by its verdict.
 */
export function timelineChart(
  items: Array<{ x: number; y: number; lo: number | null; hi: number | null; tone: Tone; label: string }>,
  fmt: (v: number) => string,
): SVGElement {
  const W = chartWidth();
  const H = 280;
  const left = 56;
  const right = 16;
  const top = 14;
  const bottom = 28;
  const svg = s('svg', {
    viewBox: `0 0 ${W} ${H}`,
    width: '100%',
    style: 'display:block;max-height:320px',
    role: 'img',
    'aria-label': 'Each experiment’s change on this metric, by the date of its latest result',
  });
  if (items.length === 0) return svg;
  let xmin = Math.min(...items.map((i) => i.x));
  let xmax = Math.max(...items.map((i) => i.x));
  const xpad = Math.max((xmax - xmin) * 0.04, 3 * 86_400_000);
  xmin -= xpad;
  xmax += xpad;
  const ys: number[] = [0];
  for (const i of items) for (const v of [i.y, i.lo, i.hi]) if (v !== null && Number.isFinite(v)) ys.push(v);
  let ymin = Math.min(...ys);
  let ymax = Math.max(...ys);
  const pad = (ymax - ymin || 1) * 0.1;
  ymin -= pad;
  ymax += pad;
  const px = (x: number): number => left + ((x - xmin) / (xmax - xmin)) * (W - left - right);
  const py = (y: number): number => top + (1 - (y - ymin) / (ymax - ymin)) * (H - top - bottom);
  for (const t of [0, ...ticks(ymin, ymax)]) {
    svg.appendChild(s('line', { x1: left, y1: py(t), x2: W - right, y2: py(t), stroke: 'var(--p-line)' }));
    svg.appendChild(s('text', { x: 4, y: py(t) + 4, fill: 'var(--p-muted)', 'font-size': 12 }, fmt(t)));
  }
  svg.appendChild(
    s('line', { x1: left, y1: py(0), x2: W - right, y2: py(0), stroke: 'var(--p-zero)', 'stroke-dasharray': '4 4' }),
  );
  for (const item of items) {
    const g = s('g', {}, s('title', {}, item.label));
    const color = toneVar(item.tone);
    if (item.lo !== null && item.hi !== null) {
      g.appendChild(
        s('line', {
          x1: px(item.x),
          y1: py(item.lo),
          x2: px(item.x),
          y2: py(item.hi),
          stroke: color,
          'stroke-width': 6,
          'stroke-linecap': 'round',
          'stroke-opacity': 0.35,
        }),
      );
    }
    g.appendChild(s('circle', { cx: px(item.x), cy: py(item.y), r: 5.5, fill: color }));
    svg.appendChild(g);
  }
  const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
  // a short span is labelled by day, a long one by month
  const short = xmax - xmin - 2 * xpad < 120 * 86_400_000;
  const ends = xmax - xpad > xmin + xpad ? [xmin + xpad, xmax - xpad] : [xmin + xpad];
  for (const x of ends) {
    const d = new Date(x);
    svg.appendChild(
      s(
        'text',
        {
          x: px(x),
          y: H - 8,
          fill: 'var(--p-muted)',
          'font-size': 12,
          'text-anchor': x === xmin + xpad ? 'start' : 'end',
        },
        short ? `${d.getDate()} ${MONTHS[d.getMonth()]} ${d.getFullYear()}` : `${MONTHS[d.getMonth()]} ${d.getFullYear()}`,
      ),
    );
  }
  return svg;
}

export interface LineSeries {
  label: string;
  points: Array<{ x: number; y: number | null }>;
  /** a CSS colour, normally a `var(--p-…)` */
  color: string;
  dash?: boolean;
}

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

/** The width of one chart in a two-up row (the metric panel's small charts). */
export function smallChartWidth(): number {
  return Math.max(280, Math.min(560, Math.round((chartWidth() - 48) / 2)));
}

/**
 * A small chart of a few lines over the same looks: the values of each version,
 * the smallest visible change, the p-value against the level, the group sizes.
 * `log` draws the value axis in powers of ten (a p-value against a level of
 * 0.3% otherwise hugs the floor); `ref` is a dashed horizontal rule.
 */
export function linesChart(
  series: LineSeries[],
  fmt: (v: number) => string,
  opts: { label: string; height?: number; log?: boolean; ref?: { y: number; label: string } | null } = { label: '' },
): SVGElement {
  const W = smallChartWidth();
  const H = opts.height ?? 170;
  const left = 58;
  const right = 10;
  const top = 12;
  const bottom = 26;
  const svg = s('svg', { viewBox: `0 0 ${W} ${H}`, width: '100%', style: 'display:block', role: 'img', 'aria-label': opts.label, class: 'p-series' });
  const ok = (v: number | null): v is number => v !== null && Number.isFinite(v) && (!opts.log || v > 0);
  const all = series.flatMap((line) => line.points.filter((p) => ok(p.y)));
  if (all.length === 0) return svg;
  const xs = all.map((p) => p.x);
  let xmin = Math.min(...xs);
  let xmax = Math.max(...xs);
  if (xmax === xmin) xmax = xmin + 86_400_000;
  const ys = all.map((p) => p.y as number);
  if (opts.ref && ok(opts.ref.y)) ys.push(opts.ref.y);
  const tf = (v: number): number => (opts.log ? Math.log10(v) : v);
  let ymin = Math.min(...ys.map(tf));
  let ymax = Math.max(...ys.map(tf));
  if (opts.log) {
    ymin = Math.floor(ymin);
    ymax = Math.max(Math.ceil(ymax), ymin + 1);
  } else {
    const pad = (ymax - ymin || Math.abs(ymax) || 1) * 0.08;
    ymin -= pad;
    ymax += pad;
  }
  const px = (x: number): number => left + ((x - xmin) / (xmax - xmin)) * (W - left - right);
  const py = (v: number): number => top + (1 - (tf(v) - ymin) / (ymax - ymin)) * (H - top - bottom);
  const tickValues = opts.log
    ? Array.from({ length: ymax - ymin + 1 }, (_, i) => 10 ** (ymin + i)).filter((_, i, arr) => arr.length <= 5 || i % 2 === 0)
    : [...(ymin < 0 && ymax > 0 ? [0] : []), ...ticks(ymin, ymax)].sort((x, y) => x - y);
  for (const t of tickValues) {
    svg.appendChild(s('line', { x1: left, y1: py(t), x2: W - right, y2: py(t), stroke: 'var(--p-line)' }));
    svg.appendChild(s('text', { x: left - 6, y: py(t) + 4, 'text-anchor': 'end', fill: 'var(--p-muted)', 'font-size': 12, class: 'p-mono' }, fmt(t)));
  }
  if (opts.ref && ok(opts.ref.y)) {
    const y = py(opts.ref.y);
    svg.appendChild(s('line', { x1: left, y1: y, x2: W - right, y2: y, stroke: 'var(--p-wait)', 'stroke-dasharray': '5 4', 'stroke-width': 1.5 }));
    svg.appendChild(s('text', { x: W - right, y: y - 5, 'text-anchor': 'end', fill: 'var(--p-wait)', 'font-size': 12, 'font-weight': 600 }, opts.ref.label));
  }
  for (const line of series) {
    const pts = line.points.filter((p) => ok(p.y));
    if (pts.length === 0) continue;
    const poly = s('polyline', {
      points: pts.map((p) => `${px(p.x).toFixed(1)},${py(p.y as number).toFixed(1)}`).join(' '),
      fill: 'none',
      stroke: line.color,
      'stroke-width': line.dash ? 1.5 : 2.25,
      'stroke-linejoin': 'round',
      ...(line.dash ? { 'stroke-dasharray': '5 4' } : {}),
    });
    poly.appendChild(s('title', {}, line.label));
    svg.appendChild(poly);
  }
  for (const x of [xmin, xmax]) {
    const d = new Date(x);
    svg.appendChild(
      s('text', { x: px(x), y: H - 7, fill: 'var(--p-muted)', 'font-size': 12, 'text-anchor': x === xmin ? 'start' : 'end' }, `${d.getDate()} ${MONTHS[d.getMonth()]}`),
    );
  }
  return svg;
}
