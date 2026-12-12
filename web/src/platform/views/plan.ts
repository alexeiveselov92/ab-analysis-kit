// Plan — "how long would this test take?"
//
// Four questions a person planning can answer (the metric, how many versions,
// how long, the smallest change worth catching), and one answer: how many days
// at this project's traffic. The numbers are `plan_draft`'s — `abk plan` for an
// experiment that does not exist yet — and the draft it returns is the YAML a
// new experiment starts from.

import { editConfig } from '../actions';
import type { Session } from '../api';
import { append, clear, h, hint, message } from '../dom';
import { fmtInt } from '../format';
import type { Route } from '../nav';
import type { MetricSummary, PlanReply } from '../types';
import { failed, labelWithHint, loading, seg, toast } from '../ui';

const num = (v: number | string | null | undefined): number | null =>
  typeof v === 'number' && Number.isFinite(v) ? v : v === 'inf' ? Number.POSITIVE_INFINITY : null;

export function renderPlan(session: Session, route: Route, main: HTMLElement): () => void {
  const form = {
    metric: route.query.get('metric') ?? '',
    arms: 2,
    days: 14,
    mde: 5, // percent
    traffic: '' as string,
    start: route.query.get('start') ?? new Date().toISOString().slice(0, 10),
  };
  main.append(
    h('h1', { class: 'p-h1' }, 'Plan an experiment'),
    h('p', { class: 'p-lead' }, 'Answer four questions and see how long the test needs to run. Nothing is created until you say so.'),
  );
  const grid = h('div', { class: 'p-plan', style: 'margin-top:22px' });
  const left = h('div', { class: 'p-card p-card-body' }, loading());
  const right = h('aside', { class: 'p-plan-aside' });
  grid.append(left, right);
  main.append(grid);
  let metrics: MetricSummary[] = [];
  let result: PlanReply | null = null;
  let error: unknown = null;
  let running = false;
  let asked = false;

  function paintForm(): void {
    clear(left);
    const metricSelect = h(
      'select',
      { class: 'p-input', id: 'p-plan-metric' },
      metrics.map((m) => h('option', { value: m.name, selected: m.name === form.metric }, `${m.name}${m.description ? ` — ${m.description}` : ''}`)),
    ) as HTMLSelectElement;
    metricSelect.addEventListener('change', () => {
      form.metric = metricSelect.value;
      changed();
    });
    const days = h('input', { type: 'range', min: 7, max: 56, step: 1, value: form.days, class: 'p-range', 'aria-label': 'How long, days' }) as HTMLInputElement;
    const daysOut = h('b', null, `${form.days} days`);
    days.addEventListener('input', () => {
      form.days = Number(days.value);
      daysOut.textContent = `${form.days} days`;
      changed();
    });
    const mde = h('input', { type: 'range', min: 1, max: 20, step: 0.5, value: form.mde, class: 'p-range', 'aria-label': 'Smallest change worth catching, percent' }) as HTMLInputElement;
    const mdeOut = h('b', null, `${form.mde}%`);
    mde.addEventListener('input', () => {
      form.mde = Number(mde.value);
      mdeOut.textContent = `${form.mde}%`;
      changed();
    });
    const traffic = h('input', { type: 'number', min: 1, class: 'p-input', placeholder: 'from the metric’s history', value: form.traffic, 'aria-label': 'Users per day' }) as HTMLInputElement;
    traffic.addEventListener('input', () => {
      form.traffic = traffic.value.trim();
      changed();
    });
    const start = h('input', { type: 'date', class: 'p-input', value: form.start, 'aria-label': 'Start date' }) as HTMLInputElement;
    start.addEventListener('change', () => {
      form.start = start.value;
      changed();
    });
    const estimate = h('button', { type: 'button', class: 'p-btn p-btn-primary', onclick: () => void run() }, 'Estimate');
    left.append(
      h('div', { class: 'p-field' }, labelWithHint('What should change?', 'The main metric: the one number that decides whether the new version ships.'), metricSelect),
      h(
        'div',
        { class: 'p-field' },
        labelWithHint('How many versions, control included?', 'Every extra version splits the traffic further and needs more time.'),
        h('div', null, seg([2, 3, 4].map((n) => ({ id: String(n), label: n === 2 ? 'A / B' : String(n) })), String(form.arms), (id) => { form.arms = Number(id); paintForm(); changed(); }, 'Versions')),
      ),
      h(
        'div',
        { class: 'p-field' },
        h('span', { class: 'p-label', style: 'justify-content:space-between' }, h('span', null, 'Smallest change worth catching ', hint('Relative to control. Smaller changes need many more users: half the change needs about four times the traffic.')), mdeOut),
        mde,
      ),
      h('div', { class: 'p-field' }, h('span', { class: 'p-label', style: 'justify-content:space-between' }, h('span', null, 'How long can it run?'), daysOut), days),
      h('div', { class: 'p-field' }, labelWithHint('When does it start?', 'Today’s level of the metric is read from the same number of days just before this date.'), start),
      h('div', { class: 'p-field' }, labelWithHint('Users per day, all versions together', 'Leave empty to take it from the metric’s recent history.'), traffic),
      h('div', { style: 'display:flex;gap:10px;align-items:center' }, estimate, h('span', { class: 'p-muted', style: 'font-size:14px' }, 'Reads the metric’s recent history from the warehouse.')),
    );
  }

  let stale = false;
  function changed(): void {
    stale = asked;
    paintResult();
  }

  async function run(): Promise<void> {
    if (!form.metric || running) return;
    running = true;
    asked = true;
    stale = false;
    error = null;
    paintResult();
    const query: Record<string, string> = {
      metric: form.metric,
      arms: String(form.arms),
      days: String(form.days),
      mde: String(form.mde / 100),
    };
    if (form.traffic) query.traffic = form.traffic;
    if (form.start) query.start = form.start;
    try {
      result = await session.api<PlanReply>(`${session.p}/plan`, { query });
    } catch (err) {
      error = err;
      result = null;
    } finally {
      running = false;
      paintResult();
    }
  }

  function paintResult(): void {
    clear(right);
    const card = h('div', { class: 'p-card p-card-body' });
    right.appendChild(card);
    if (running) {
      card.appendChild(loading('Estimating…'));
      return;
    }
    if (error) {
      // The commonest refusal is not a fault: the metric has no recent data
      // to size from (a new metric, or a warehouse that lags). Say what to do.
      const text = message(error);
      if (text.includes('traffic_per_day') && !form.traffic) {
        card.append(
          h('div', { class: 'p-label' }, 'No recent traffic found'),
          h('p', { style: 'margin:6px 0 0' }, `There is no data for ${form.metric} in the ${form.days} days before ${form.start}, so the traffic cannot be read from history. Enter how many users a day you expect, then press Estimate.`),
        );
        const input = left.querySelector<HTMLInputElement>('input[type="number"]');
        input?.classList.add('p-invalid');
        input?.focus();
        return;
      }
      if (text.includes('no baseline') || text.includes('history read')) {
        card.append(
          h('div', { class: 'p-label' }, 'No recent data for this metric'),
          h(
            'p',
            { style: 'margin:6px 0 0' },
            `The estimate needs today’s level of ${form.metric}, read from its last ${form.days} days of data — and there is none. Pick a metric that is collected now, or plan it with \`abk plan --baseline\`.`,
          ),
          h('details', { style: 'margin-top:8px;font-size:13px' }, h('summary', { class: 'p-muted' }, 'What the server said'), h('div', { class: 'p-muted' }, text)),
        );
        return;
      }
      card.appendChild(failed(error));
      return;
    }
    if (!result) {
      card.append(
        h('div', { class: 'p-muted', style: 'font-size:13px;font-weight:600;text-transform:uppercase;letter-spacing:.04em' }, 'Run time'),
        h('p', null, 'Pick the metric and press Estimate.'),
      );
      return;
    }
    const comp = result.comparisons[0];
    if (!comp) {
      card.appendChild(h('p', null, 'The plan came back empty.'));
      return;
    }
    if (comp.refused) {
      card.append(h('div', { class: 'p-error' }, comp.refused));
      return;
    }
    const days = num(comp.runtime?.days_to_required_n);
    const perArm = num(comp.required_n_control);
    const total = num(comp.required_n_total);
    const rate = num(comp.runtime?.rate_control_per_day);
    const reachable = days !== null && Number.isFinite(days);
    const fits = comp.fits_horizon;
    append(card, [
      stale ? h('div', { class: 'p-muted', style: 'font-size:13px;margin-bottom:8px' }, 'Inputs changed — press Estimate to update.') : null,
      h('div', { class: 'p-muted', style: 'font-size:14px' }, reachable ? 'Run it for about' : 'Run time'),
      h(
        'div',
        { style: 'display:flex;align-items:baseline;gap:10px;flex-wrap:wrap' },
        h('span', { class: 'p-big' }, reachable ? runTimeWords(days as number) : days === null ? 'Not known' : 'Out of reach'),
        reachable && fits !== false ? h('span', { class: 'p-muted' }, `until ${untilDate(form.start, days as number)}`) : null,
      ),
      h(
        'p',
        { class: fits === false ? 'p-note p-note-warn' : 'p-muted', style: 'margin:8px 0 0' },
        reachable
          ? fits === false
            ? `Longer than the ${form.days} days you have.`
            : `Fits in the ${form.days} days you have.`
          : days === null
            ? 'There is no traffic estimate — enter users per day.'
            : 'At this baseline the change cannot be detected.',
      ),
      h(
        'dl',
        { class: 'p-dl', style: 'margin-top:14px;border-top:1px solid var(--p-line)' },
        h('div', null, h('dt', null, 'Users per version'), h('dd', { class: 'p-mono' }, fmtInt(perArm))),
        h('div', null, h('dt', null, 'Users in total'), h('dd', { class: 'p-mono' }, fmtInt(total))),
        h('div', null, h('dt', null, 'Users per day per version'), h('dd', { class: 'p-mono' }, rate === null ? '—' : fmtInt(rate))),
        h(
          'div',
          null,
          h('dt', null, 'Today’s level ', hint(comp.baseline ? `From ${comp.baseline.source}.` : 'No baseline was found.')),
          h(
            'dd',
            { class: 'p-mono' },
            comp.baseline?.value === null || comp.baseline?.value === undefined
              ? '—'
              : comp.baseline.kind === 'fraction'
                ? `${+(comp.baseline.value * 100).toPrecision(3)}%`
                : String(+comp.baseline.value.toPrecision(4)),
          ),
        ),
      ),
    ]);
    const tips: HTMLElement[] = [];
    if (fits === false || !reachable) {
      tips.push(
        h('button', { type: 'button', class: 'p-btn p-btn-sm', onclick: () => { form.mde = Math.min(20, form.mde * 1.5); paintForm(); void run(); } }, `Catch ${+(Math.min(20, form.mde * 1.5)).toFixed(1)}% instead`),
      );
      if (form.arms > 2) {
        tips.push(h('button', { type: 'button', class: 'p-btn p-btn-sm', onclick: () => { form.arms -= 1; paintForm(); void run(); } }, `Test ${form.arms - 1} versions`));
      }
      if (reachable && (days as number) <= 56) {
        tips.push(h('button', { type: 'button', class: 'p-btn p-btn-sm', onclick: () => { form.days = Math.ceil(days as number); paintForm(); void run(); } }, `Plan ${Math.ceil(days as number)} days`));
      }
    }
    if (tips.length) card.append(h('div', { class: 'p-label', style: 'margin-top:14px' }, 'To make it shorter'), h('div', { style: 'display:flex;gap:8px;flex-wrap:wrap;margin-top:6px' }, tips));
    const notes = [...comp.notes, ...result.warnings];
    if (notes.length) card.append(h('details', { style: 'margin-top:14px;font-size:14px' }, h('summary', { class: 'p-muted' }, 'Details'), h('ul', null, notes.map((n) => h('li', null, n)))));
    if (session.proposals && result.draft) {
      const yaml = result.draft.yaml;
      card.append(
        h(
          'div',
          { style: 'display:flex;gap:10px;margin-top:16px;flex-wrap:wrap' },
          h('button', { type: 'button', class: 'p-btn p-btn-primary', onclick: () => editConfig(session, { initial: yaml, onSaved: (reply) => { if (reply.name) window.location.hash = `#/e/${encodeURIComponent(reply.name)}`; } }) }, 'Create this experiment'),
          h('button', { type: 'button', class: 'p-btn', onclick: () => void navigator.clipboard?.writeText(yaml).then(() => toast('YAML copied.')) }, 'Copy YAML'),
        ),
      );
    }
  }

  session.api<{ metrics: MetricSummary[] }>(`${session.p}/metrics`).then(
    (reply) => {
      metrics = reply.metrics;
      if (!form.metric || !metrics.some((m) => m.name === form.metric)) {
        const mains = session.board.experiments.map((e) => e.main_metric).filter((m): m is string => !!m);
        const counts = new Map<string, number>();
        for (const m of mains) counts.set(m, (counts.get(m) ?? 0) + 1);
        form.metric = [...counts.entries()].sort((a, b) => b[1] - a[1])[0]?.[0] ?? metrics[0]?.name ?? '';
      }
      paintForm();
      paintResult();
    },
    (err: unknown) => {
      clear(left);
      left.appendChild(failed(err));
    },
  );
  return () => undefined;
}

/** A run time a person reads at a glance: days, then weeks, months, years. */
function runTimeWords(days: number): string {
  const d = Math.max(1, Math.ceil(days));
  if (d <= 31) return `${d} day${d === 1 ? '' : 's'}`;
  if (d <= 90) return `${Math.round(d / 7)} weeks`;
  if (d <= 365) return `${Math.round(d / 30.4)} months`;
  const years = d / 365;
  return years >= 10 ? 'over 10 years' : `${years.toFixed(1).replace(/\.0$/, '')} years`;
}

/** The day the test would end, from the start date in the form. */
function untilDate(start: string, days: number): string {
  const t = Date.parse(`${start}T00:00:00Z`);
  const base = Number.isFinite(t) ? t : Date.now();
  return new Date(base + Math.ceil(days) * 86_400_000).toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: 'numeric', timeZone: 'UTC' });
}
