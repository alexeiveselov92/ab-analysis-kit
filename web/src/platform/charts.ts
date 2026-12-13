// Small SVG charts. SVG rather than canvas: they are few points, they theme
// through CSS variables, and a hover title is free.

import { s } from './dom';
import type { Tone } from './format';

const toneVar = (tone: Tone): string => `var(--p-${tone === 'muted' ? 'zero' : tone})`;

/**
 * A range bar: the likely range as a thick translucent line, the estimate as a
 * dot, zero as a dashed tick. `scale` is the half-width of the shared domain,
 * so several bars in one table read against one axis.
 */
export function rangeBar(
  effect: number | null,
  lo: number | null,
  hi: number | null,
  scale: number,
  tone: Tone,
  width = 120,
  label = '',
): SVGElement {
  const height = 20;
  const mid = width / 2;
  const x = (v: number): number => Math.max(4, Math.min(width - 4, mid + (v / scale) * (mid - 6)));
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
  svg.appendChild(
    s('line', { x1: mid, y1: 2, x2: mid, y2: height - 2, stroke: 'var(--p-zero)', 'stroke-dasharray': '3 3' }),
  );
  const color = toneVar(tone);
  if (lo !== null && hi !== null && Number.isFinite(lo) && Number.isFinite(hi)) {
    svg.appendChild(
      s('line', {
        x1: x(lo),
        y1: height / 2,
        x2: x(hi),
        y2: height / 2,
        stroke: color,
        'stroke-width': 6,
        'stroke-linecap': 'round',
        'stroke-opacity': 0.35,
      }),
    );
  }
  if (effect !== null && Number.isFinite(effect)) {
    svg.appendChild(s('circle', { cx: x(effect), cy: height / 2, r: 5, fill: color }));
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
  let xmin = Math.min(...points.map((p) => p.x));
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
  for (const x of [xmin, (xmin + xmax) / 2, xmax]) {
    const d = new Date(x);
    const label = `${d.getDate()} ${['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'][d.getMonth()]}`;
    const anchor = x === xmin ? 'start' : x === xmax ? 'end' : 'middle';
    svg.appendChild(
      s('text', { x: px(x), y: H - 8, fill: 'var(--p-muted)', 'font-size': 12, 'text-anchor': anchor }, label),
    );
  }
  return svg;
}

/**
 * A sparkline: the cumulative estimate over the looks (evenly spaced — the shape,
 * not the dates), its likely range as a faint band, zero dashed, the latest look
 * as a dot. Scaled like the day-by-day chart: every estimate, and the intervals
 * of the later 70% of looks, so the first wide looks do not flatten the line.
 */
export function sparkline(
  points: Array<[unknown, number | null, number | null, number | null]>,
  tone: Tone,
  width = 96,
  height = 28,
  label = '',
): SVGElement {
  const svg = s('svg', {
    width,
    height,
    viewBox: `0 0 ${width} ${height}`,
    role: label ? 'img' : null,
    'aria-label': label || null,
    'aria-hidden': label ? null : 'true',
    class: 'p-spark',
  });
  if (label) svg.appendChild(s('title', {}, label));
  const usable = points.map(([, y, lo, hi], i) => ({ i, y, lo, hi })).filter((p) => p.y !== null && Number.isFinite(p.y));
  if (usable.length === 0) return svg;
  const ys: number[] = [0];
  const settled = Math.floor(points.length * 0.3);
  for (const p of usable) {
    ys.push(p.y as number);
    if (p.i >= settled) for (const v of [p.lo, p.hi]) if (v !== null && Number.isFinite(v)) ys.push(v);
  }
  let ymin = Math.min(...ys);
  let ymax = Math.max(...ys);
  const pad = (ymax - ymin || Math.abs(ymax) || 1) * 0.08;
  ymin -= pad;
  ymax += pad;
  const n = Math.max(points.length - 1, 1);
  const px = (i: number): number => 3 + (i / n) * (width - 6);
  const py = (y: number): number => 3 + (1 - (Math.min(ymax, Math.max(ymin, y)) - ymin) / (ymax - ymin)) * (height - 6);
  const banded = usable.filter((p) => p.lo !== null && p.hi !== null && Number.isFinite(p.lo) && Number.isFinite(p.hi));
  if (banded.length > 1) {
    const upper = banded.map((p) => `${px(p.i).toFixed(1)},${py(p.hi as number).toFixed(1)}`);
    const lower = banded
      .slice()
      .reverse()
      .map((p) => `${px(p.i).toFixed(1)},${py(p.lo as number).toFixed(1)}`);
    svg.appendChild(s('polygon', { points: [...upper, ...lower].join(' '), fill: 'var(--p-band)' }));
  }
  svg.appendChild(
    s('line', { x1: 2, y1: py(0), x2: width - 2, y2: py(0), stroke: 'var(--p-zero)', 'stroke-dasharray': '3 3' }),
  );
  const color = toneVar(tone === 'flat' || tone === 'wait' ? 'muted' : tone);
  const line = tone === 'flat' || tone === 'wait' || tone === 'muted' ? 'var(--p-chart)' : color;
  if (usable.length > 1) {
    svg.appendChild(
      s('polyline', {
        points: usable.map((p) => `${px(p.i).toFixed(1)},${py(p.y as number).toFixed(1)}`).join(' '),
        fill: 'none',
        stroke: line,
        'stroke-width': 1.75,
        'stroke-linejoin': 'round',
      }),
    );
  }
  const last = usable[usable.length - 1];
  svg.appendChild(s('circle', { cx: px(last.i), cy: py(last.y as number), r: 2.75, fill: line }));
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
