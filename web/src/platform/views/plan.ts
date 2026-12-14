// Plan — "how long would this test take, and what does it stand on?"
//
// Left: the test as five folding sections, each with a one-line summary — what
// you measure (every metric with its role, method, the change to catch and the
// aim), the groups, who and how many, how sure, when. Right, kept in view: the
// answer — the run time, which metric sets it and why, the curve of days against
// the change each metric must catch, and a table of every metric.
//
// The numbers are `plan_draft`'s (the server's planner, the one `abk plan`
// runs); the web computes nothing. Every reply carries each metric's run time
// at every `PLAN_CURVE` stop (`curve`), so moving one metric's target reads the
// curve locally and asks nothing; an input that changes the solve (a metric,
// a role, a method, the groups, how sure, who, when) re-plans, debounced. The
// targets and the name reach the server only with Create / Copy YAML, which is
// the one request that needs the draft's YAML.

import { editConfig } from '../actions';
import { ApiError, type Session } from '../api';
import { append, clear, h, hint, icon, message, s } from '../dom';
import { chartWidth } from '../charts';
import { fmtInt, unitWords } from '../format';
import { metricPicker } from '../metricpick';
import { Dropdown, datePicker } from '../pickers';
import type { Route } from '../nav';
import type { AudienceList, AudienceSummary, MetricList, MetricSummary, PlanComparison, PlanCurvePoint, PlanMethodChoice, PlanReply } from '../types';
import { failed, labelWithHint, loading, seg, toast } from '../ui';

const num = (v: number | string | null | undefined): number | null =>
  typeof v === 'number' && Number.isFinite(v) ? v : v === 'inf' ? Number.POSITIVE_INFINITY : null;

/** The target stops before the first reply; the server's `PLAN_CURVE` after. */
const FIRST_STOPS = [0.005, 0.01, 0.015, 0.02, 0.025, 0.03, 0.04, 0.05, 0.06, 0.07, 0.08, 0.1, 0.12, 0.15, 0.2, 0.25, 0.3];
const ARM_NAMES = ['control', 'b', 'c', 'd', 'e'];
const MAX_METRICS = 12;

type Role = 'main' | 'secondary' | 'guardrail';
type Correction = 'none' | 'bonferroni' | 'holm' | 'benjamini_hochberg';
type SectionId = 'measure' | 'groups' | 'who' | 'sure' | 'when';

interface MetricRow {
  metric: string;
  role: Role;
  /** null: the project's default for the metric's type */
  method: string | null;
  mde: number;
  direction: 'increase' | 'decrease';
}

const ROLE_WORDS: Record<Role, string> = { main: 'Main', secondary: 'Also watch', guardrail: 'Must not hurt' };
const ROLE_HELP =
  'Main: the one metric that decides whether the new version ships. Also watch: read beside it, they do not decide. Must not hurt: a safety metric — the test checks it did not get worse by more than the harm you set.';
const CORRECTION_WORDS: Record<Correction, { label: string; help: string }> = {
  none: { label: 'None', help: 'Every metric at the plain level. More metrics, more false alarms.' },
  bonferroni: { label: 'Two-tier', help: 'The main metrics at the plain level split between them; every other metric at a stricter level split between all of them. abkit’s default.' },
  holm: { label: 'Holm', help: 'A step-down rule over all the metrics: never looser than Two-tier, often tighter on the strongest result.' },
  benjamini_hochberg: { label: 'BH', help: 'Controls the share of false discoveries among the metrics that moved, not the chance of any. Looser when many metrics are read.' },
};

export function renderPlan(session: Session, route: Route, main: HTMLElement): () => void {
  const form = {
    rows: [] as MetricRow[],
    name: '',
    arms: 2,
    // the control's share in %; null = an even split
    controlShare: null as number | null,
    contrasts: 'vs_control' as 'vs_control' | 'all_pairs',
    alpha: 0.05,
    power: 0.8,
    correction: 'bonferroni' as Correction,
    secondaryNone: false,
    sequential: false,
    limit: 28, // the longest it may run, days; also the history window read
    start: route.query.get('start') ?? new Date().toISOString().slice(0, 10),
    // '' = everyone the metric sees (the rough estimate); else an audience name
    audience: route.query.get('audience') ?? '',
    period: 'before' as 'before' | 'until',
    until: '',
    source: 'history' as 'history' | 'forecast',
    shape: 'total' as 'total' | 'day',
    total: '',
    over: 7,
    traffic: '',
    note: '',
    share: 100, // %: the part of the people who come that sees the change
  };
  const open = new Set<SectionId>(['measure']);

  const copyBtn = h('button', { type: 'button', class: 'p-btn', disabled: true, onclick: () => void copyYaml() }, icon('copy', 16), 'Copy YAML');
  const createBtn = session.proposals
    ? h('button', { type: 'button', class: 'p-btn p-btn-primary', disabled: true, onclick: () => void create() }, 'Create experiment')
    : null;
  main.append(
    h(
      'div',
      { class: 'p-pl-head' },
      h(
        'div',
        null,
        h('h1', { class: 'p-h1' }, 'Plan an experiment'),
        h('p', { class: 'p-lead' }, 'Set the test up, and the answer follows every change. Nothing is created until you say so.'),
      ),
      h(
        'div',
        { class: 'p-pl-actions' },
        h('div', { style: 'display:flex;gap:10px;flex-wrap:wrap;justify-content:flex-end' }, copyBtn, createBtn),
        h(
          'div',
          { class: 'p-muted', style: 'font-size:13px;margin-top:6px;text-align:right' },
          !session.proposals
            ? 'This server takes no config changes: copy the YAML into the project.'
            : session.me.config_writes === 'pr'
              ? 'Create opens the config in the editor; saving it opens a pull request.'
              : 'Create opens the config in the editor; nothing runs until its assignment query is set.',
        ),
      ),
    ),
  );
  const grid = h('div', { class: 'p-pl' });
  const left = h('div', { class: 'p-pl-left' }, h('div', { class: 'p-card p-card-body' }, loading()));
  const right = h('aside', { class: 'p-pl-right' });
  // On a phone the answer sits under the form; this bar keeps it in view.
  const bar = h('div', { class: 'p-plan-bar', 'aria-hidden': 'true' });
  grid.append(left, right);
  main.append(grid, bar);

  let metrics: MetricSummary[] = [];
  let methods: Record<string, PlanMethodChoice[]> = {};
  const usage = new Map<string, number>();
  for (const entry of session.board.experiments) {
    for (const m of new Set(entry.comparisons.map((x) => x.metric))) usage.set(m, (usage.get(m) ?? 0) + 1);
  }
  let audiences: AudienceSummary[] = [];
  let result: PlanReply | null = null;
  let error: unknown = null;
  let running = false;
  let throttled = false; // over the server's plans-per-minute cap; a retry is queued
  let seq = 0;
  let timer: ReturnType<typeof setTimeout> | null = null;
  let disposed = false;

  const mainRow = (): MetricRow | undefined => form.rows.find((r) => r.role === 'main') ?? form.rows[0];
  const summaryOf = (name: string): MetricSummary | undefined => metrics.find((m) => m.name === name);
  const unit = (): { one: string; many: string } => unitWords(summaryOf(mainRow()?.metric ?? '')?.unit_key);
  const lineFor = (name: string): PlanComparison | undefined => result?.comparisons.find((c) => c.metric === name);
  const stops = (): number[] => {
    const curve = result?.comparisons.find((c) => c.curve?.length)?.curve;
    return curve?.length ? curve.map((p) => p.mde) : FIRST_STOPS;
  };
  const pointAt = (c: PlanComparison | undefined, mde: number): PlanCurvePoint | null =>
    c?.curve?.find((p) => Math.abs(p.mde - mde) < 1e-9) ?? null;
  const choicesFor = (name: string): PlanMethodChoice[] => methods[summaryOf(name)?.type ?? ''] ?? [];
  const defaultMethod = (name: string): string => choicesFor(name).find((c) => c.default)?.name ?? '';
  const methodOf = (row: MetricRow): string => row.method ?? defaultMethod(row.metric);

  // ── the answer, read off the curves ──────────────────────────────────────
  interface Line {
    row: MetricRow;
    comp: PlanComparison | undefined;
    days: number | null;
    perArm: number | null;
    total: number | null;
    people: number | null;
  }
  function lines(): Line[] {
    return form.rows.map((row) => {
      const comp = lineFor(row.metric);
      const at = comp && !comp.refused ? pointAt(comp, row.mde) : null;
      return {
        row,
        comp,
        days: num(at?.days ?? null),
        perArm: num(at?.required_n_control ?? null),
        total: num(at?.required_n_total ?? null),
        people: num(at?.people_needed ?? null),
      };
    });
  }
  /** The metric that needs the longest: it sets the run time. */
  function binding(all: Line[]): Line | null {
    let best: Line | null = null;
    for (const l of all) if (l.days !== null && (best === null || l.days > (best.days as number))) best = l;
    return best;
  }

  // ── sections ─────────────────────────────────────────────────────────────
  const SECTIONS: Record<SectionId, () => HTMLElement> = {
    measure: () => section('measure', 'ruler', 'What you measure', measureSummary(), measureBody),
    groups: () => section('groups', 'flask', 'Groups', groupsSummary(), groupsBody),
    who: () => section('who', 'chart', 'Who and how many', whoSummary(), whoBody),
    sure: () => section('sure', 'okc', 'How sure', sureSummary(), sureBody),
    when: () => section('when', 'calendar', 'When', `Starts ${shortDate(form.start)} · can run up to ${form.limit} days`, whenBody),
  };

  function paintForm(): void {
    clear(left);
    left.append(...(Object.keys(SECTIONS) as SectionId[]).map((id) => SECTIONS[id]()));
  }

  /** After a reply: the metric cards carry its numbers. A field being typed in
   * keeps its focus, so only the sections without one are repainted. */
  function paintAfterReply(): void {
    const active = document.activeElement;
    const typing = active instanceof HTMLInputElement && left.contains(active) ? active.closest('[data-section]') : null;
    if (!typing) return paintForm();
    for (const id of Object.keys(SECTIONS) as SectionId[]) {
      const node = left.querySelector(`[data-section="${id}"]`);
      if (node && node !== typing) node.replaceWith(SECTIONS[id]());
    }
  }

  function section(id: SectionId, glyph: string, title: string, summary: string, body: () => HTMLElement[]): HTMLElement {
    const isOpen = open.has(id);
    const head = h(
      'button',
      {
        type: 'button',
        class: 'p-pl-sec-head',
        'aria-expanded': isOpen ? 'true' : 'false',
        onclick: () => {
          if (open.has(id)) open.delete(id);
          else open.add(id);
          paintForm();
        },
      },
      h('span', { class: 'p-pl-sec-icon', 'aria-hidden': 'true' }, icon(glyph, 18)),
      h('span', { class: 'p-pl-sec-text' }, h('span', { class: 'p-pl-sec-title' }, title), h('span', { class: 'p-pl-sec-sum' }, summary)),
      h('span', { class: 'p-pl-sec-chev', 'aria-hidden': 'true' }, icon('chevron-down', 18)),
    );
    return h('section', { class: 'p-card p-pl-sec', 'data-open': isOpen ? 'true' : 'false', 'data-section': id }, head, isOpen ? h('div', { class: 'p-pl-sec-body' }, body()) : null);
  }

  function measureSummary(): string {
    const m = mainRow();
    if (!m) return 'Pick a metric';
    const more = form.rows.length - 1;
    return `${m.metric} · catch ${pct(m.mde)}${more ? ` · +${more} more` : ''}`;
  }

  function measureBody(): HTMLElement[] {
    const out: HTMLElement[] = form.rows.map((row, i) => metricCard(row, i));
    if (form.rows.length < MAX_METRICS && metrics.length > form.rows.length) {
      out.push(
        h(
          'button',
          {
            type: 'button',
            class: 'p-btn p-btn-sm p-pl-add',
            onclick: () => {
              const used = new Set(form.rows.map((r) => r.metric));
              const next = [...metrics].sort((a, b) => (usage.get(b.name) ?? 0) - (usage.get(a.name) ?? 0)).find((m) => !used.has(m.name));
              if (!next) return;
              form.rows.push({ metric: next.name, role: 'secondary', method: null, mde: mainRow()?.mde ?? 0.05, direction: 'increase' });
              paintForm();
              ask();
            },
          },
          icon('plus', 16),
          'Add a metric',
        ),
      );
    }
    return out;
  }

  function metricCard(row: MetricRow, index: number): HTMLElement {
    const comp = lineFor(row.metric);
    const isBinding = binding(lines())?.row === row;
    const used = new Set(form.rows.filter((r) => r !== row).map((r) => r.metric));
    const picker = metricPicker({
      metrics: metrics.filter((m) => !used.has(m.name)),
      value: row.metric,
      usage,
      label: `Metric ${index + 1}`,
      onPick: (name: string) => {
        row.metric = name;
        row.method = null;
        paintForm();
        ask();
      },
    });
    const roleSeg = seg(
      (['main', 'secondary', 'guardrail'] as Role[]).map((id) => ({ id, label: ROLE_WORDS[id] })),
      row.role,
      (id) => {
        if (id === row.role) return;
        // one main metric: the old one becomes "also watch"
        if (id === 'main') for (const r of form.rows) if (r.role === 'main') r.role = 'secondary';
        if (row.role === 'main' && !form.rows.some((r) => r !== row && r.role === 'main')) {
          const other = form.rows.find((r) => r !== row);
          if (!other) return; // the only metric stays the main one
          other.role = 'main';
        }
        row.role = id;
        paintForm();
        ask();
      },
      `Role of ${row.metric}`,
    );
    const choices = choicesFor(row.metric);
    const methodDrop = new Dropdown({
      label: `Method for ${row.metric}`,
      prefix: 'Method',
      value: methodOf(row),
      options: choices.map((c) => ({
        value: c.name,
        label: c.name,
        note: c.sizing === 'approx' ? `sized ≈ as ${defaultMethod(row.metric)}` : c.sizing === 'none' ? 'cannot be sized' : c.default ? 'project default' : undefined,
      })),
      onChange: (v) => {
        row.method = v === defaultMethod(row.metric) ? null : v;
        paintForm();
        ask();
      },
    });
    const guard = row.role === 'guardrail';
    const stepper = mdeStepper(row);
    const dirSeg = seg(
      [
        { id: 'increase', label: guard ? '↑ must not fall' : '↑ raise' },
        { id: 'decrease', label: guard ? '↓ must not grow' : '↓ lower' },
      ],
      row.direction,
      (id) => {
        row.direction = id;
        paintForm();
      },
      `Aim for ${row.metric}`,
    );
    const notes: Array<HTMLElement | null> = [];
    if (comp?.refused) notes.push(h('div', { class: 'p-note p-note-warn' }, `Not sized: ${comp.refused}. It is still saved in the config.`));
    else if (comp?.sized_as)
      notes.push(
        h(
          'div',
          { class: 'p-pl-k' },
          `≈ ${comp.method} has no power formula, so its run time is ${comp.sized_as}’s — close on groups this large. `,
          h('span', { class: 'p-mono' }, 'abk validate --inject-effect'),
          ' measures it exactly.',
        ),
      );
    const matures = comp?.runtime?.maturity_days ?? 0;
    if (matures > 0) notes.push(h('div', { class: 'p-pl-k' }, `Matures ${matures} day${matures === 1 ? '' : 's'}: the last ${unit().one} needed must also be measured.`));
    const base = comp?.baseline?.value;
    const step = signedMde(row);
    const today =
      typeof base === 'number' && Number.isFinite(base)
        ? `Today ${fmtLevel(base, comp?.baseline?.kind)} → ${fmtLevel(comp?.test_type === 'absolute' ? base + step : base * (1 + step), comp?.baseline?.kind)}`
        : '';
    return h(
      'div',
      { class: 'p-pl-metric', 'data-binding': isBinding ? 'true' : 'false', 'data-role': row.role },
      h(
        'div',
        { class: 'p-pl-mrow' },
        h('div', { style: 'flex:1 1 220px;min-width:0' }, picker),
        form.rows.length > 1
          ? h(
              'button',
              {
                type: 'button',
                class: 'p-iconbtn',
                'aria-label': `Remove ${row.metric}`,
                title: `Remove ${row.metric}`,
                onclick: () => {
                  form.rows.splice(form.rows.indexOf(row), 1);
                  if (!form.rows.some((r) => r.role === 'main') && form.rows[0]) form.rows[0].role = 'main';
                  paintForm();
                  ask();
                },
              },
              icon('x', 16),
            )
          : null,
      ),
      h('div', { class: 'p-pl-mrow' }, roleSeg, index === 0 ? hint(ROLE_HELP) : null),
      h('div', { class: 'p-pl-mrow' }, methodDrop.el),
      h(
        'div',
        { class: 'p-pl-mrow' },
        h('span', { class: 'p-pl-k' }, guard ? 'Harm that matters' : 'Catch'),
        stepper,
        dirSeg,
        today ? h('span', { class: 'p-pl-k' }, today) : null,
      ),
      notes,
    );
  }

  /** − X% + through the curve's stops: a target the reply already answered. */
  function mdeStepper(row: MetricRow): HTMLElement {
    const list = stops();
    const at = nearest(list, row.mde);
    const move = (d: number): void => {
      const next = list[Math.max(0, Math.min(list.length - 1, nearest(list, row.mde) + d))];
      if (next === undefined || next === row.mde) return;
      row.mde = next;
      paintForm();
      paintResult();
    };
    return h(
      'span',
      { class: 'p-pl-step' },
      h('button', { type: 'button', 'aria-label': `Smaller change for ${row.metric}`, disabled: at === 0, onclick: () => move(-1) }, '−'),
      h('span', { class: 'p-mono', 'aria-label': `Change to catch on ${row.metric}` }, pct(row.mde)),
      h('button', { type: 'button', 'aria-label': `Bigger change for ${row.metric}`, disabled: at === list.length - 1, onclick: () => move(1) }, '+'),
    );
  }

  function armNames(): string[] {
    return ARM_NAMES.slice(0, form.arms);
  }
  function controlPct(): number {
    return form.controlShare ?? Math.round(1000 / form.arms) / 10;
  }

  function groupsSummary(): string {
    const even = form.controlShare === null;
    return `${form.arms === 2 ? 'A / B' : `${form.arms} groups`} · ${even ? 'even split' : `control ${form.controlShare}%`}${form.arms > 2 ? (form.contrasts === 'vs_control' ? ' · each vs control' : ' · every pair') : ''}`;
  }

  function groupsBody(): HTMLElement[] {
    const rest = form.arms > 1 ? (100 - controlPct()) / (form.arms - 1) : 0;
    const chips = armNames().map((name, i) =>
      h(
        'span',
        { class: 'p-pl-arm' },
        h('span', { class: 'p-mono' }, name),
        h('span', { class: 'p-muted' }, `${+(i === 0 ? controlPct() : rest).toFixed(1)}%`),
        i === 0 ? h('span', { class: 'p-tag' }, 'control') : null,
      ),
    );
    const share = h('input', { type: 'number', min: 5, max: 95, class: 'p-input p-mono', value: form.controlShare ?? '', placeholder: String(controlPct()), style: 'width:80px', 'aria-label': 'Control share, percent' }) as HTMLInputElement;
    share.addEventListener('change', () => {
      const v = Number(share.value);
      form.controlShare = share.value.trim() === '' ? null : v >= 5 && v <= 95 ? v : form.controlShare;
      paintForm();
      ask();
    });
    return [
      h(
        'div',
        { class: 'p-pl-arms' },
        chips,
        form.arms < ARM_NAMES.length ? h('button', { type: 'button', class: 'p-btn p-btn-sm', onclick: () => { form.arms += 1; paintForm(); ask(); } }, icon('plus', 16), 'Add a group') : null,
        form.arms > 2 ? h('button', { type: 'button', class: 'p-btn p-btn-sm', onclick: () => { form.arms -= 1; paintForm(); ask(); } }, 'Remove one') : null,
      ),
      h(
        'label',
        { class: 'p-plan-inline', style: 'margin-top:12px' },
        h('span', null, 'The control group gets'),
        share,
        h('span', null, '% — the rest is split evenly'),
        hint('Empty: every group gets the same share. A bigger control shows the new version to fewer people, but the test takes longer.'),
      ),
      form.arms > 2
        ? h(
            'div',
            { class: 'p-pl-grid' },
            labelWithHint('Compare', 'Each against control: the question is which new version beats today’s. Every pair: the new versions are also compared with each other — more comparisons, a stricter level for each.'),
            h('div', null, seg([{ id: 'vs_control', label: 'Each against control' }, { id: 'all_pairs', label: 'Every pair' }], form.contrasts, (id) => { form.contrasts = id; paintForm(); ask(); }, 'Compare')),
          )
        : null,
    ].filter((x): x is HTMLElement => x !== null);
  }

  function whoSummary(): string {
    const who = form.audience ? audienceTitle() : `all ${unit().many} of the metric`;
    const traffic =
      form.source === 'forecast'
        ? form.shape === 'total' && Number(form.total) > 0
          ? `forecast ${fmtInt(Number(form.total))} over ${form.over} days`
          : form.shape === 'day' && Number(form.traffic) > 0
            ? `forecast ${fmtInt(Number(form.traffic))} a day`
            : 'forecast'
        : 'as in history';
    return `${who} · ${traffic}${form.share < 100 ? ` · ${form.share}% see it` : ''}`;
  }

  function whoBody(): HTMLElement[] {
    return [audienceField(), trafficField()];
  }

  function sureSummary(): string {
    const corr = form.correction === 'none' ? 'no correction' : CORRECTION_WORDS[form.correction].label;
    return `false alarm ${pct(form.alpha)} · power ${Math.round(form.power * 100)}% · ${corr}${form.secondaryNone && form.correction !== 'none' ? ' (main + safety)' : ''} · ${form.sequential ? 'look every day' : 'look once'}`;
  }

  function sureBody(): HTMLElement[] {
    const corrOptions = (Object.keys(CORRECTION_WORDS) as Correction[]).map((id) => ({ id, label: CORRECTION_WORDS[id].label, title: CORRECTION_WORDS[id].help }));
    return [
      h(
        'div',
        { class: 'p-pl-grid' },
        labelWithHint('False-alarm risk', 'The chance to call a change when there is none — the significance level, before any correction.'),
        h('div', null, seg([0.01, 0.05, 0.1].map((v) => ({ id: String(v), label: pct(v) })), String(form.alpha), (id) => { form.alpha = Number(id); paintForm(); ask(); }, 'False-alarm risk')),
        labelWithHint('Power', 'If the change is real and at least the size you set, how often the test catches it.'),
        h('div', null, seg([0.8, 0.9].map((v) => ({ id: String(v), label: `${Math.round(v * 100)}%` })), String(form.power), (id) => { form.power = Number(id); paintForm(); ask(); }, 'Power')),
        labelWithHint('Several metrics', `Every extra metric read is another chance of a false alarm. ${CORRECTION_WORDS[form.correction].help}`),
        h('div', null, seg(corrOptions, form.correction, (id) => { form.correction = id; paintForm(); ask(); }, 'Several metrics')),
        form.correction !== 'none' ? labelWithHint('Correct', 'Only main and safety: the metrics you only watch are read at the plain level and do not make the others stricter — a result there is a lead to check, not a conclusion.') : null,
        form.correction !== 'none'
          ? h('div', null, seg([{ id: 'all', label: 'Every metric' }, { id: 'core', label: 'Main + safety only' }], form.secondaryNone ? 'core' : 'all', (id) => { form.secondaryNone = id === 'core'; paintForm(); ask(); }, 'Correct'))
          : null,
        labelWithHint('Peeking', 'Look once: the answer is read at the end. Look every day: an always-valid interval you may stop on any day — it needs more people for the same certainty.'),
        h('div', null, seg([{ id: 'once', label: 'Once, at the end' }, { id: 'daily', label: 'Every day' }], form.sequential ? 'daily' : 'once', (id) => { form.sequential = id === 'daily'; paintForm(); ask(); }, 'Peeking')),
      ),
    ];
  }

  function whenBody(): HTMLElement[] {
    const start = datePicker({
      value: form.start,
      label: 'Start',
      onChange: (v) => {
        form.start = v;
        paintForm();
        ask();
      },
    });
    const limit = h('input', { type: 'number', min: 7, max: 366, class: 'p-input', value: form.limit, style: 'width:90px', 'aria-label': 'Longest it can run, days' }) as HTMLInputElement;
    limit.addEventListener('change', () => {
      const v = Math.round(Number(limit.value));
      if (v >= 7 && v <= 366) {
        form.limit = v;
        paintForm();
        ask();
      }
    });
    const nameInput = h('input', { class: 'p-input p-mono', placeholder: 'paywall_copy', value: form.name, 'aria-label': 'Name', spellcheck: 'false' }) as HTMLInputElement;
    nameInput.addEventListener('input', () => {
      form.name = nameInput.value.trim();
    });
    return [
      h(
        'div',
        { class: 'p-pl-grid' },
        labelWithHint('Starts', 'Unless you pick another period, today’s level and traffic are read from the days just before this date.'),
        h('div', null, start),
        labelWithHint('Longest it can run', 'In days. Also how much history is read for today’s level and traffic.'),
        h('div', { class: 'p-plan-inline' }, limit, h('span', null, 'days')),
        labelWithHint('Name', 'The experiment’s name in the config. You can change it in the editor too.'),
        nameInput,
      ),
    ];
  }

  /** "How many people will come?" — as in history, or a forecast; and the share who see it. */
  function trafficField(): HTMLElement {
    const box = h(
      'div',
      { class: 'p-field p-plan-traffic', style: 'margin-top:16px' },
      labelWithHint(
        `How many ${unit().many} come`,
        `As in history: the daily inflow of these ${unit().many} in the period their numbers come from. Forecast: what you expect instead — a campaign, a launch in a new market, a mailing, a season.`,
      ),
      h('div', null, seg([{ id: 'history', label: 'As in history' }, { id: 'forecast', label: 'Forecast' }], form.source, (id) => { form.source = id; paintForm(); ask(); }, `How many ${unit().many} come`)),
    );
    if (form.source === 'forecast') {
      const field = (attrs: Record<string, string | number>, set: (v: string) => void): HTMLInputElement => {
        const input = h('input', { type: 'number', min: 1, class: 'p-input p-mono', ...attrs }) as HTMLInputElement;
        input.addEventListener('input', () => {
          set(input.value.trim());
          ask();
        });
        return input;
      };
      const shape =
        form.shape === 'total'
          ? h(
              'div',
              { class: 'p-plan-inline' },
              field({ value: form.total, style: 'width:130px', 'aria-label': `${unit().many} in total`, placeholder: '20000' }, (v) => { form.total = v; }),
              h('span', null, `${unit().many} over`),
              field({ value: form.over, max: 366, style: 'width:80px', 'aria-label': 'Over days' }, (v) => { const n = Math.round(Number(v)); if (n >= 1 && n <= 366) form.over = n; }),
              h('span', null, 'days'),
            )
          : h(
              'div',
              { class: 'p-plan-inline' },
              field({ value: form.traffic, style: 'width:130px', 'aria-label': `${unit().many} per day`, placeholder: '2500' }, (v) => { form.traffic = v; }),
              h('span', null, `${unit().many} a day, for as long as it runs`),
            );
      const note = h('input', { class: 'p-input', value: form.note, placeholder: 'Paid campaign, Poland', 'aria-label': 'Why this forecast', style: 'flex:1 1 220px' }) as HTMLInputElement;
      note.addEventListener('input', () => {
        form.note = note.value.trim();
        ask();
      });
      box.appendChild(
        h(
          'div',
          { class: 'p-plan-forecast' },
          h('div', null, seg([{ id: 'total', label: 'In total' }, { id: 'day', label: 'Per day' }], form.shape, (id) => { form.shape = id; paintForm(); ask(); }, 'Forecast shape')),
          shape,
          h('label', { class: 'p-plan-inline' }, h('span', { class: 'p-muted' }, 'Why (optional)'), note),
          h('div', { class: 'p-muted', style: 'font-size:13px' }, 'The forecast is saved with the experiment, so after launch you can compare it with who really came.'),
        ),
      );
    } else {
      box.appendChild(h('div', { class: 'p-muted p-plan-concrete' }, `As these ${unit().many} came in ${periodWords()}.${rateWords()}`));
    }
    const share = h('input', { type: 'number', min: 1, max: 100, class: 'p-input p-mono', value: form.share, style: 'width:80px', 'aria-label': 'Share who will see the change, percent' }) as HTMLInputElement;
    share.addEventListener('input', () => {
      const v = Number(share.value);
      if (v >= 1 && v <= 100) {
        form.share = v;
        ask();
      }
    });
    box.appendChild(
      h('label', { class: 'p-aud-share' }, h('span', null, 'Of them'), share, h('span', null, '% see the change'), hint('For example, only those who reach the paywall. 100% if everyone who comes sees it.')),
    );
    return box;
  }

  function rateWords(): string {
    const all = lines();
    const comp = binding(all)?.comp ?? all[0]?.comp;
    const tail = num(comp?.runtime?.inflow?.tail_rate_control ?? null);
    const rate = tail ?? num(comp?.runtime?.rate_control_per_day ?? null);
    return rate === null ? '' : ` About ${fmtInt(rate / (controlPct() / 100))} a day.`;
  }

  /** "Whose numbers" — an audience, or everyone (rough) × a share. */
  function audienceField(): HTMLElement {
    const options: Array<{ name: string; title: string; sub: string }> = [
      ...audiences.map((a) => ({ name: a.name, title: a.description || a.name, sub: a.description ? a.name : a.tags.join(' · ') })),
      { name: '', title: `All ${unit().many} of the metric`, sub: 'Rough: everyone the metric sees' },
    ];
    const list = h('div', { class: 'p-aud-list', role: 'listbox', 'aria-label': 'Audience' });
    for (const option of options) {
      const on = option.name === form.audience;
      list.appendChild(
        h(
          'button',
          {
            type: 'button',
            role: 'option',
            class: 'p-aud-opt',
            'aria-selected': on ? 'true' : 'false',
            onclick: () => {
              if (form.audience === option.name) return;
              form.audience = option.name;
              paintForm();
              ask();
            },
          },
          h('span', { class: 'p-aud-dot', 'aria-hidden': 'true' }),
          h('span', { class: 'p-aud-text' }, h('span', { class: 'p-aud-title' }, option.title), option.sub ? h('span', { class: 'p-aud-sub' }, option.sub) : null),
        ),
      );
    }
    const until = datePicker({
      value: form.until,
      label: 'Last day of the period',
      max: new Date().toISOString().slice(0, 10),
      onChange: (v) => {
        form.until = v;
        ask();
      },
    });
    return h(
      'div',
      { class: 'p-field', style: 'margin-top:14px' },
      labelWithHint('Whose numbers to plan on', `Today’s level of each metric and how much it varies are read for these ${unit().many}. When the ${unit().many} the test is about do not exist yet, pick ones who behave like them.`),
      list,
      h(
        'div',
        { class: 'p-plan-period' },
        h('span', { class: 'p-muted' }, 'Numbers from'),
        seg(
          [
            { id: 'before', label: 'Days before the start' },
            { id: 'until', label: 'Another period', title: 'For example, a past campaign like this one' },
          ],
          form.period,
          (id) => {
            form.period = id;
            if (id === 'until' && !form.until) form.until = new Date().toISOString().slice(0, 10);
            paintForm();
            ask();
          },
          'Numbers from',
        ),
        form.period === 'until' ? [h('span', null, `the ${form.limit} days before`), until] : null,
      ),
      h('div', { class: 'p-aud-foot' }, h('span', null, ''), h('a', { href: '#/audiences' }, audiences.length ? 'No fitting audience? See how to add one' : 'No audiences yet — how to add one')),
      !form.audience
        ? h('div', { class: 'p-note p-note-warn p-aud-rough', role: 'note' }, h('b', null, 'Rough estimate. '), `This counts every ${unit().one} the metric sees, not only the ${unit().many} the change reaches, so the real test will likely run longer — set below how many of them see the change.`)
        : null,
    );
  }

  /** The window the numbers come from, in words. */
  function periodWords(): string {
    const end = form.period === 'until' && form.until ? form.until : form.start;
    return `the ${form.limit} days before ${shortDate(end)}`;
  }

  function audienceTitle(): string {
    const a = audiences.find((x) => x.name === form.audience);
    return a ? a.description || a.name : form.audience;
  }

  // ── asking the server ─────────────────────────────────────────────────────
  /** Re-plan after an input that changes the solve (debounced). */
  function ask(): void {
    if (timer) clearTimeout(timer);
    timer = setTimeout(() => void run(), 350);
  }

  function query(full: boolean): Record<string, string> {
    const q: Record<string, string> = {
      metrics: JSON.stringify(
        form.rows.map((r) => ({
          metric: r.metric,
          role: r.role,
          ...(r.method ? { method: r.method } : {}),
          direction: r.direction,
          // the targets ride only when the YAML is wanted: the curves answer them
          ...(full ? { mde: r.mde } : {}),
        })),
      ),
      arms: String(form.arms),
      days: String(form.limit),
      alpha: String(form.alpha),
      power: String(form.power),
      correction: form.correction,
    };
    if (full) q.name = form.name || 'draft';
    if (form.controlShare !== null) q.control_share = String(form.controlShare / 100);
    if (form.arms > 2) q.contrasts = form.contrasts;
    if (form.secondaryNone && form.correction !== 'none') q.secondary_correction = 'none';
    if (form.sequential) q.sequential = '1';
    if (form.start) q.start = form.start;
    if (form.audience) q.audience = form.audience;
    if (form.period === 'until' && form.until) q.until = form.until;
    if (form.source === 'forecast') {
      if (form.shape === 'total' && Number(form.total) > 0) {
        q.total = form.total;
        q.over = String(form.over);
      } else if (form.shape === 'day' && Number(form.traffic) > 0) {
        q.traffic = form.traffic;
      }
      if (form.note) q.note = form.note;
    }
    if (form.share < 100) q.share = String(form.share / 100);
    return q;
  }

  async function run(): Promise<void> {
    if (!form.rows.length || disposed) return;
    const mine = ++seq;
    running = true;
    throttled = false;
    error = null;
    paintResult();
    try {
      const reply = await session.api<PlanReply>(`${session.p}/plan`, { query: query(false) });
      if (mine !== seq || disposed) return;
      result = reply;
      paintAfterReply();
    } catch (err) {
      if (mine !== seq || disposed) return;
      // Every plan reads the warehouse, and a server caps plans per minute. Being
      // over the cap is not a failure of the plan: keep the last answer, say why
      // it is not moving, and ask again once the minute has passed.
      if (err instanceof ApiError && err.status === 429) {
        throttled = true;
        if (timer) clearTimeout(timer);
        timer = setTimeout(() => void run(), 20_000);
        return;
      }
      error = err;
      result = null;
    } finally {
      if (mine === seq && !disposed) {
        running = throttled;
        paintResult();
      }
    }
  }

  /** The plan with every target and the name: the request whose YAML is wanted. */
  async function withYaml(): Promise<PlanReply | null> {
    try {
      return await session.api<PlanReply>(`${session.p}/plan`, { query: query(true) });
    } catch (err) {
      toast(message(err));
      return null;
    }
  }

  async function copyYaml(): Promise<void> {
    const r = await withYaml();
    if (r?.draft) await navigator.clipboard?.writeText(r.draft.yaml).then(() => toast('YAML copied.'));
  }

  async function create(): Promise<void> {
    const r = await withYaml();
    if (!r?.draft) return;
    editConfig(session, {
      initial: r.draft.yaml,
      onSaved: (saved) => {
        if (saved.name) window.location.hash = `#/e/${encodeURIComponent(saved.name)}`;
      },
    });
  }

  // ── the answer ────────────────────────────────────────────────────────────
  /** The right column: the answer, the chart, every metric — three cards. On the
   * first read each is a skeleton; on a re-plan the old answer stays, dimmed, under
   * a running bar, so the page never jumps back to empty. */
  function paintResult(): void {
    clear(right);
    clear(bar);
    const ready = !!result && !error;
    (copyBtn as HTMLButtonElement).disabled = !ready;
    if (createBtn) (createBtn as HTMLButtonElement).disabled = !ready;
    const card = h('section', { class: 'p-card p-card-body p-pl-answer', 'aria-live': 'polite' });
    right.appendChild(card);
    const m = mainRow();
    if (!result && !error && (running || !metrics.length || !m)) {
      if (!running && metrics.length && !m) {
        card.appendChild(h('p', { class: 'p-muted' }, 'Pick a metric.'));
        return;
      }
      paintSkeleton(card);
      if (throttled) card.appendChild(throttleNote());
      return;
    }
    if (error) {
      paintError(card);
      return;
    }
    if (!result || !m) return;
    if (running) card.classList.add('p-pl-busy');
    if (throttled) card.appendChild(throttleNote());
    const all = lines();
    const bind = binding(all);
    const sized = all.filter((l) => l.comp && !l.comp.refused);
    if (!sized.length) {
      card.append(h('div', { class: 'p-label' }, 'These metrics cannot be planned here'), h('ul', null, all.map((l) => h('li', null, `${l.row.metric}: ${l.comp?.refused ?? 'no answer'}`))));
      return;
    }
    // A forecast of a fixed number of people: "enough?" comes first.
    const supply = num(bind?.comp?.runtime?.inflow?.supply ?? sized[0]?.comp?.runtime?.inflow?.supply ?? null);
    const short = supply === null ? null : all.filter((l) => l.people !== null && Number.isFinite(l.people) && l.people > supply).sort((a, b) => (b.people as number) - (a.people as number))[0];
    if (supply !== null && short) {
      paintShort(card, short, supply);
      right.appendChild(tableCard(all, short));
      return;
    }
    const days = bind?.days ?? null;
    const reachable = days !== null && Number.isFinite(days);
    const fits = reachable ? (days as number) <= form.limit : null;
    const matures = bind?.comp?.runtime?.maturity_days ?? 0;
    append(bar, [
      h('span', { class: 'p-muted' }, 'Run time:'),
      h('b', null, reachable ? runTimeWords(days as number) : days === null ? 'not known' : 'out of reach'),
      fits === false ? h('span', { class: 'p-note p-note-warn' }, `over ${form.limit} days`) : null,
    ]);
    const tail = num(bind?.comp?.runtime?.inflow?.tail_rate_control ?? null);
    const rate = tail ?? num(bind?.comp?.runtime?.rate_control_per_day ?? null);
    const perDay = rate === null ? null : rate / (controlPct() / 100);
    const why =
      matures > 0
        ? `it needs the most ${unit().many}, then ${matures} more day${matures === 1 ? '' : 's'} for the last of them to mature.`
        : sized.length > 1
          ? `it needs the most ${unit().many} of all the metrics.`
          : 'the only metric planned.';
    append(card, [
      h(
        'div',
        { class: 'p-pl-runtime' },
        h('div', { class: 'p-pl-kicker' }, 'Run time'),
        h(
          'div',
          { class: 'p-pl-runline' },
          h('span', { class: 'p-big' }, reachable ? runTimeWords(days as number) : days === null ? 'Not known' : 'Out of reach'),
          reachable ? h('span', { class: 'p-muted' }, `ends ${untilDate(form.start, days as number)}`) : null,
          fits === true ? h('span', { class: 'p-verdict p-t-win' }, `fits ${form.limit} days`) : fits === false ? h('span', { class: 'p-verdict p-t-wait' }, `over the ${form.limit}-day limit`) : null,
        ),
      ),
      !reachable
        ? h(
            'p',
            { class: 'p-muted', style: 'margin:8px 0 0' },
            days === null
              ? `There is no traffic estimate: under “Who and how many” pick Forecast and say how many ${unit().many} come.`
              : `At today’s level ${bind?.row.metric ?? 'a metric'} cannot tell a change this small from noise.`,
          )
        : h(
            'div',
            { class: 'p-pl-stats' },
            stat('Per group', fmtInt(bind?.perArm ?? null)),
            stat('In the test', fmtInt(bind?.total ?? null)),
            stat(form.share < 100 ? `Come per day · ${form.share}% see it` : 'Come per day', perDay === null ? '—' : fmtInt(perDay)),
          ),
      bind ? h('p', { class: 'p-pl-setby' }, 'Set by ', h('b', null, bind.row.metric), ` — ${why}`, hint(techNote(result, bind.comp))) : null,
    ]);
    const tips = tipButtons(all, bind);
    if (tips.length) card.appendChild(h('div', { class: 'p-plan-tips' }, h('span', { class: 'p-pl-k' }, 'Faster:'), tips));
    if (sized.some((l) => l.comp?.curve?.some((p) => typeof p.days === 'number'))) right.appendChild(chartCard(all, bind));
    right.appendChild(tableCard(all, bind));
  }

  function throttleNote(): HTMLElement {
    return h('p', { class: 'p-note p-note-warn', role: 'status', style: 'margin:0 0 12px' }, 'This server allows only a few plans a minute, and they are used up. The answer updates by itself in about 20 seconds.');
  }

  function stat(label: string, value: string): HTMLElement {
    return h('div', { class: 'p-pl-stat' }, h('span', null, label), h('b', { class: 'p-mono' }, value));
  }

  /** The curve card: one line per metric, a legend that says what each line is
   * and where its own target lands. */
  function chartCard(all: Line[], bind: Line | null): HTMLElement {
    const legend = all
      .filter((l) => l.comp && !l.comp.refused && l.comp.curve?.length)
      .sort((a, b) => Number(b === bind) - Number(a === bind))
      .map((l, i) =>
        h(
          'span',
          { class: 'p-pl-leg', 'data-binding': l === bind ? 'true' : 'false' },
          h('i', { 'data-dash': l === bind ? 'solid' : DASH_NAMES[(i - 1) % DASH_NAMES.length] ?? 'dashed', 'aria-hidden': 'true' }),
          h('span', null, l.row.metric),
          h('span', { class: 'p-muted' }, ` · ${l.row.role === 'guardrail' ? 'harm' : 'catch'} ${pct(l.row.mde)} → ${l.days === null ? '—' : Number.isFinite(l.days) ? runTimeWords(l.days) : 'out of reach'}`),
        ),
      );
    return h(
      'section',
      { class: `p-card p-card-body p-pl-chartcard${running ? ' p-pl-busy' : ''}` },
      h('div', { class: 'p-pl-cardtitle' }, h('h2', null, 'A smaller change takes longer'), h('span', { class: 'p-muted' }, 'days to an answer, by the change each metric must catch')),
      h('div', { class: 'p-pl-legend' }, legend),
      tradeoffChart(all, bind, form.limit),
    );
  }

  function tableCard(all: Line[], bind: Line | null): HTMLElement {
    const notes = [...all.flatMap((l) => (l.comp?.notes ?? []).map((n) => `${l.row.metric}: ${n}`)), ...(result?.warnings ?? []), ...(result?.draft?.notes ?? [])];
    return h(
      'section',
      { class: `p-card p-card-body p-pl-tablecard${running ? ' p-pl-busy' : ''}` },
      h('div', { class: 'p-pl-cardtitle' }, h('h2', null, 'Every metric')),
      metricTable(all, bind),
      notes.length ? h('details', { class: 'p-plan-details' }, h('summary', { class: 'p-muted' }, 'How this is worked out'), h('ul', null, notes.map((n) => h('li', null, n)))) : null,
    );
  }

  /** The first read: the three cards' shapes, so the page does not jump when they fill. */
  function paintSkeleton(card: HTMLElement): void {
    const what = form.rows.length === 1 ? mainRow()?.metric : `${form.rows.length} metrics`;
    card.classList.add('p-pl-busy');
    append(card, [
      h('div', { class: 'p-pl-kicker' }, 'Run time'),
      h('div', { class: 'p-sk', style: 'height:44px;width:46%;margin:8px 0 14px' }),
      h('div', { class: 'p-pl-stats' }, [0, 1, 2].map(() => h('div', { class: 'p-pl-stat' }, h('div', { class: 'p-sk', style: 'height:12px;width:60%' }), h('div', { class: 'p-sk', style: 'height:20px;width:80%;margin-top:8px' })))),
      h(
        'p',
        { class: 'p-muted', style: 'margin:14px 0 0;font-size:13px' },
        what ? (form.audience ? `Reading ${what} for ${audienceTitle()} over the last ${form.limit} days…` : `Reading the last ${form.limit} days of ${what}…`) : 'Loading the metrics…',
      ),
    ]);
    right.append(
      h(
        'section',
        { class: 'p-card p-card-body p-pl-chartcard p-pl-busy' },
        h('div', { class: 'p-pl-cardtitle' }, h('h2', null, 'A smaller change takes longer')),
        h('div', { class: 'p-sk p-pl-chart-sk' }),
      ),
      h('section', { class: 'p-card p-card-body p-pl-tablecard' }, h('div', { class: 'p-pl-cardtitle' }, h('h2', null, 'Every metric')), [0, 1].map(() => h('div', { class: 'p-sk', style: 'height:34px;margin-top:10px' }))),
    );
  }

  function metricTable(all: Line[], bind: Line | null): HTMLElement {
    const rows = all.map((l) => {
      const c = l.comp;
      const base = c?.baseline?.value;
      const method = c?.method ?? methodOf(l.row);
      const matures = c?.runtime?.maturity_days ?? 0;
      const sub = [ROLE_WORDS[l.row.role], `${c?.sized_as ? '≈ ' : ''}${method}`, matures ? `matures ${matures}d` : ''].filter(Boolean).join(' · ');
      return h(
        'tr',
        { 'data-binding': l === bind ? 'true' : 'false' },
        h('td', null, h('div', { style: 'font-weight:600' }, l.row.metric), h('div', { class: 'p-pl-k' }, sub)),
        h('td', { class: 'p-mono' }, typeof base === 'number' && Number.isFinite(base) ? fmtLevel(base, c?.baseline?.kind) : '—'),
        h('td', { class: 'p-mono' }, `${signedMde(l.row) < 0 ? '−' : '+'}${pct(l.row.mde)}`),
        h('td', { class: 'p-mono' }, typeof c?.alpha === 'number' ? pct(c.alpha) : '—'),
        h('td', { class: 'p-mono' }, c?.refused ? '—' : fmtInt(l.perArm)),
        h('td', { class: 'p-mono' }, c?.refused ? h('span', { class: 'p-muted', title: c.refused }, 'not sized') : l.days === null ? '—' : Number.isFinite(l.days) ? String(Math.ceil(l.days)) : '∞'),
      );
    });
    return h(
      'div',
      { class: 'p-table-wrap', style: 'margin-top:8px' },
      h(
        'table',
        { class: 'p-table p-pl-table' },
        h(
          'thead',
          null,
          h(
            'tr',
            null,
            h('th', null, 'Metric'),
            h('th', null, 'Today'),
            h('th', null, 'Catch'),
            h('th', null, 'Tested at', hint('The false-alarm level this metric is tested at, after the correction for several metrics.')),
            h('th', null, 'Per group'),
            h('th', null, 'Days'),
          ),
        ),
        h('tbody', null, rows),
      ),
    );
  }

  /** A forecast that brings too few people: how many more, or a bigger change. */
  function paintShort(card: HTMLElement, line: Line, supply: number): void {
    const people = line.people as number;
    const more = Math.ceil(people - supply);
    append(bar, [h('span', { class: 'p-muted' }, 'Run time:'), h('b', null, `not enough ${unit().many}`)]);
    append(card, [
      h('div', { class: 'p-pl-kicker' }, `Will there be enough ${unit().many}?`),
      h('div', { class: 'p-big' }, 'Not enough'),
      h(
        'p',
        { class: 'p-note p-note-warn', style: 'margin:10px 0 0' },
        `${line.row.metric} needs `,
        h('b', { class: 'p-mono' }, fmtInt(Math.ceil(people))),
        ` ${unit().many} to enter; the forecast brings `,
        h('b', { class: 'p-mono' }, fmtInt(supply)),
        '. About ',
        h('b', { class: 'p-mono' }, fmtInt(more)),
        ' more are needed.',
      ),
    ]);
    const tips: HTMLElement[] = [
      tip(`Bring ${fmtInt(Math.ceil(people))} instead`, () => {
        form.total = String(Math.ceil(people));
        paintForm();
        ask();
      }),
    ];
    const enough = (line.comp?.curve ?? []).find((p) => p.mde > line.row.mde + 1e-9 && (num(p.people_needed ?? null) ?? Infinity) <= supply);
    if (enough)
      tips.push(
        tip(`Catch ${pct(enough.mde)} → enough`, () => {
          line.row.mde = enough.mde;
          paintForm();
          paintResult();
        }),
      );
    card.appendChild(h('div', { class: 'p-plan-tips' }, tips));
  }

  /** At most four ways to shorten the test, each one click. */
  function tipButtons(all: Line[], bind: Line | null): HTMLElement[] {
    const out: HTMLElement[] = [];
    if (!bind || bind.days === null) return out;
    const days = bind.days;
    const curve = (bind.comp?.curve ?? []).filter((p) => typeof p.days === 'number');
    const longestOther = Math.max(0, ...all.filter((l) => l !== bind && l.days !== null && Number.isFinite(l.days)).map((l) => l.days as number));
    const fitting = curve.find((p) => p.mde > bind.row.mde + 1e-9 && (p.days as number) <= form.limit);
    const bigger = fitting ?? curve.find((p) => p.mde > bind.row.mde + 1e-9);
    if (bigger) {
      const after = Math.max(bigger.days as number, longestOther);
      out.push(
        tip(`Catch ${pct(bigger.mde)} on ${bind.row.metric} → ${runTimeWords(after)}`, () => {
          bind.row.mde = bigger.mde;
          paintForm();
          paintResult();
        }),
      );
    }
    if (form.share < 100) out.push(tip('Show it to everyone who comes', () => { form.share = 100; paintForm(); ask(); }));
    if (form.sequential) out.push(tip('Look once at the end', () => { form.sequential = false; paintForm(); ask(); }));
    const method = methodOf(bind.row);
    if (method === 't-test' && choicesFor(bind.row.metric).some((c) => c.name === 'cuped-t-test')) {
      out.push(tip(`Use CUPED on ${bind.row.metric}`, () => { bind.row.method = 'cuped-t-test'; paintForm(); ask(); }));
    }
    if (form.arms > 2) out.push(tip(`Test ${form.arms - 1} groups instead`, () => { form.arms -= 1; paintForm(); ask(); }));
    if (Number.isFinite(days) && days > form.limit && days <= 366) {
      const need = Math.ceil(days);
      out.push(tip(`Let it run ${need} days`, () => { form.limit = need; paintForm(); ask(); }));
    }
    return out.slice(0, 4);
  }

  function paintError(card: HTMLElement): void {
    // A refusal is worded by what it IS: no rows at all, or a read the warehouse
    // refused (its memory or time limit, named by the server in fixed words).
    const text = message(error);
    const what = form.rows.length === 1 ? mainRow()?.metric ?? 'the metric' : 'the metrics';
    const refused = /more memory than the warehouse allows|takes longer than the warehouse allows/.exec(text);
    if (refused && form.source === 'history') {
      card.append(
        h('div', { class: 'p-label' }, 'Too heavy to read'),
        h('p', { style: 'margin:6px 0 0' }, `The warehouse would not read ${what} over ${periodWords()}: ${refused[0]}. abkit already retried on a 10% and a 1% sample of ${unit().many}. Try a shorter “Longest it can run”, or ask whoever runs this server to raise its warehouse limit.`),
      );
      return;
    }
    const empty = /returned no rows|has data for this metric|no trials in the window/.test(text);
    if (text.includes('traffic_per_day') && form.source === 'history' && !empty) {
      card.append(
        h('div', { class: 'p-label' }, 'Could not read the history'),
        h('p', { style: 'margin:6px 0 0' }, `The read of ${what} over ${periodWords()} failed, so the traffic cannot be taken from history. Under “Who and how many” pick Forecast to plan without it.`),
        h('details', { style: 'margin-top:8px;font-size:13px' }, h('summary', { class: 'p-muted' }, 'What the server said'), h('div', { class: 'p-muted' }, text)),
      );
      return;
    }
    if (text.includes('traffic_per_day') && form.source === 'history') {
      card.append(
        h('div', { class: 'p-label' }, 'No recent traffic found'),
        h('p', { style: 'margin:6px 0 0' }, `There is no data for ${what} in ${periodWords()}, so the traffic cannot be read from history. Under “Who and how many” pick Forecast and say how many you expect.`),
      );
      return;
    }
    const cap = /history window is longer than this server's (\d+)-day limit/.exec(text);
    if (cap) {
      card.append(
        h('div', { class: 'p-label' }, 'Too long for this server'),
        h('p', { style: 'margin:6px 0 0' }, `This server reads at most ${cap[1]} days of history to plan a test. Set “Longest it can run” to ${cap[1]} days or less.`),
      );
      return;
    }
    if (text.includes('no baseline') || text.includes('history read')) {
      card.append(
        h('div', { class: 'p-label' }, 'No recent data for a metric'),
        h('p', { style: 'margin:6px 0 0' }, `The estimate needs today’s level of each metric, read from ${periodWords()} — and one of them has none. Pick metrics that are collected now, or another period under “Numbers from”.`),
        h('details', { style: 'margin-top:8px;font-size:13px' }, h('summary', { class: 'p-muted' }, 'What the server said'), h('div', { class: 'p-muted' }, text)),
      );
      return;
    }
    card.appendChild(failed(error, () => void run()));
  }

  // The audience library is a convenience: a project without one still plans.
  Promise.all([
    session.api<MetricList>(`${session.p}/metrics`),
    session.api<AudienceList>(`${session.p}/audiences`).catch(() => null),
  ]).then(
    ([reply, library]) => {
      if (disposed) return;
      metrics = reply.metrics;
      methods = reply.plan_methods ?? {};
      const d = reply.plan_defaults;
      if (d) {
        if ([0.01, 0.05, 0.1].includes(d.alpha)) form.alpha = d.alpha;
        if (d.correction in CORRECTION_WORDS) form.correction = d.correction as Correction;
        form.secondaryNone = d.secondary_correction === 'none';
      }
      audiences = library?.audiences ?? [];
      if (form.audience && !audiences.some((a) => a.name === form.audience)) form.audience = '';
      let first = route.query.get('metric') ?? '';
      if (!metrics.some((m) => m.name === first)) {
        const counts = new Map<string, number>();
        for (const e of session.board.experiments) if (e.main_metric && metrics.some((m) => m.name === e.main_metric)) counts.set(e.main_metric, (counts.get(e.main_metric) ?? 0) + 1);
        first = [...counts.entries()].sort((a, b) => b[1] - a[1])[0]?.[0] ?? metrics[0]?.name ?? '';
      }
      if (first) form.rows = [{ metric: first, role: 'main', method: null, mde: 0.05, direction: 'increase' }];
      paintForm();
      void run();
    },
    (err: unknown) => {
      clear(left);
      left.appendChild(h('div', { class: 'p-card p-card-body' }, failed(err)));
    },
  );
  paintResult();
  return () => {
    disposed = true;
    if (timer) clearTimeout(timer);
  };
}

/**
 * Days against the change to catch, one curve per metric (the stops evenly
 * spaced, as the steppers move). The binding metric is bold in the accent, the
 * others muted and dashed; each metric's own target is a dot, the limit a
 * dashed line. Hover a stop for its days.
 */
const DASH_NAMES = ['dashed', 'dotted', 'dashdot'];
const DASH_ARRAYS: Record<string, string> = { dashed: '7 5', dotted: '2 4', dashdot: '10 4 2 4' };

function tradeoffChart(all: Array<{ row: MetricRow; comp: PlanComparison | undefined; days: number | null }>, bind: { row: MetricRow } | null, limit: number): SVGElement {
  // The box follows the viewport (a phone's labels stay legible); the names are
  // in the legend above, so the plot takes the whole width.
  const W = Math.max(300, Math.min(680, chartWidth() - 40));
  const H = W < 420 ? 210 : 280;
  const left = 38; // the day ticks
  const right = 14;
  const top = 14;
  const bottom = 34;
  const plotH = H - top - bottom;
  const plotRight = W - right;
  const curves = all.filter((l) => l.comp && !l.comp.refused && l.comp.curve?.length);
  const stops = curves[0]?.comp?.curve?.map((p) => p.mde) ?? [];
  const n = stops.length;
  const X = (i: number): number => left + (n <= 1 ? 0 : (i * (plotRight - left)) / (n - 1));
  // Days span three orders of magnitude between a 0.5% and a 30% change, so the
  // axis is logarithmic: a linear one flattened every curve into its last stops.
  const chosen = Math.max(1, ...all.map((l) => (l.days !== null && Number.isFinite(l.days) ? l.days : 0)));
  const yMax = Math.min(3650, Math.max(limit * 3, chosen * 2, 14));
  const Y = (d: number): number => top + plotH - (Math.log(Math.min(Math.max(d, 1), yMax)) / Math.log(yMax)) * plotH;
  const svg = s('svg', { viewBox: `0 0 ${W} ${H}`, width: '100%', class: 'p-plan-chart', role: 'img', 'aria-label': 'Days needed for each change to catch, one line per metric' });
  for (const t of [1, 7, 30, 90, 365, 1825].filter((d) => d <= yMax)) {
    svg.append(
      s('line', { x1: left, y1: Y(t), x2: plotRight, y2: Y(t), stroke: 'var(--p-line)', 'stroke-width': 1 }),
      s('text', { x: left - 6, y: Y(t) + 4, 'text-anchor': 'end', fill: 'var(--p-muted)', 'font-size': 12, class: 'p-mono' }, t >= 365 ? `${t / 365}y` : `${t}d`),
    );
  }
  stops.forEach((v, i) => {
    if (![0.01, 0.02, 0.05, 0.1, 0.2, 0.3].some((t) => Math.abs(t - v) < 1e-9)) return;
    svg.append(
      s('line', { x1: X(i), y1: top + plotH, x2: X(i), y2: top + plotH + 4, stroke: 'var(--p-muted)' }),
      s('text', { x: X(i), y: top + plotH + 17, 'text-anchor': 'middle', fill: 'var(--p-muted)', 'font-size': 12, class: 'p-mono' }, pct(v)),
    );
  });
  svg.append(
    s('line', { x1: left, y1: top + plotH, x2: plotRight, y2: top + plotH, stroke: 'var(--p-muted)', 'stroke-width': 1 }),
    s('line', { x1: left, y1: Y(limit), x2: plotRight, y2: Y(limit), stroke: 'var(--p-wait)', 'stroke-dasharray': '4 4', 'stroke-width': 1.3 }),
    s('text', { x: left + 6, y: Y(limit) - 6, fill: 'var(--p-wait)', 'font-size': 12, 'font-weight': 600 }, `can run ${limit} days`),
    // A line along the top edge is a run time PAST the chart, not a flat one.
    s('text', { x: left - 6, y: top + 4, 'text-anchor': 'end', fill: 'var(--p-muted)', 'font-size': 12 }, 'more'),
    s('text', { x: (left + plotRight) / 2, y: H - 2, 'text-anchor': 'middle', fill: 'var(--p-muted)', 'font-size': 12 }, 'change to catch → bigger is faster'),
  );
  let other = 0;
  // the binding line last, so it draws on top
  const order = [...curves].sort((a, b) => Number(a.row === bind?.row) - Number(b.row === bind?.row));
  for (const l of order) {
    const isBind = l.row === bind?.row;
    const curve = l.comp?.curve ?? [];
    const pts = curve.map((p, i) => (typeof p.days === 'number' ? `${X(i).toFixed(1)},${Y(p.days).toFixed(1)}` : null)).filter((p): p is string => p !== null);
    if (!pts.length) continue;
    const dash = isBind ? null : DASH_ARRAYS[DASH_NAMES[other++ % DASH_NAMES.length] ?? 'dashed'] ?? null;
    const colour = isBind ? 'var(--p-accent)' : 'var(--p-muted)';
    svg.append(s('polyline', { points: pts.join(' '), fill: 'none', stroke: colour, 'stroke-width': isBind ? 3 : 1.8, 'stroke-dasharray': dash, 'stroke-linejoin': 'round' }));
    curve.forEach((p, i) => {
      if (typeof p.days !== 'number') return;
      svg.append(s('circle', { cx: X(i), cy: Y(p.days), r: 9, fill: 'transparent' }, s('title', {}, `${l.row.metric}: catch ${pct(p.mde)} → ${runTimeWords(p.days)}`)));
    });
    const at = curve.findIndex((p) => Math.abs(p.mde - l.row.mde) < 1e-9);
    const point = curve[at];
    if (point && typeof point.days === 'number') {
      if (isBind) svg.append(s('line', { x1: X(at), y1: Y(point.days), x2: X(at), y2: top + plotH, stroke: 'var(--p-accent)', 'stroke-dasharray': '2 3', 'stroke-width': 1 }));
      svg.append(s('circle', { cx: X(at), cy: Y(point.days), r: isBind ? 6.5 : 4.5, fill: colour, stroke: 'var(--p-surface)', 'stroke-width': 2 }));
    }
  }
  return svg;
}

/** The change a row is about, signed: the aim for a metric that should move,
 * the harm (the opposite way) for a safety metric. */
function signedMde(row: MetricRow): number {
  const up = row.direction === 'increase' ? 1 : -1;
  return (row.role === 'guardrail' ? -up : up) * row.mde;
}

function tip(label: string, onclick: () => void): HTMLElement {
  return h('button', { type: 'button', class: 'p-btn p-btn-sm p-pill', onclick }, label);
}

/** What stands behind the number, for the analyst behind the ⓘ. */
function techNote(reply: PlanReply, comp: PlanComparison | undefined): string {
  const power = typeof reply.power === 'number' ? Math.round(reply.power * 100) : 80;
  const parts = [
    `Power ${power}%: if the change is real and at least this big, the test catches it ${Math.round(power / 10)} times out of 10.`,
    typeof comp?.alpha === 'number' ? `${comp.metric} is tested at ${pct(comp.alpha)}${reply.variants.length > 2 ? `, over ${reply.variants.length - 1}+ comparisons` : ''}.` : '',
    comp?.baseline ? `Today’s level from ${comp.baseline.source}.` : '',
    comp?.runtime?.rate_source ? `Traffic: ${comp.runtime.rate_source}.` : '',
  ];
  return parts.filter(Boolean).join(' ');
}

function nearest(list: number[], value: number): number {
  let best = 0;
  list.forEach((v, i) => {
    if (Math.abs(v - value) < Math.abs((list[best] ?? 0) - value)) best = i;
  });
  return best;
}

function pct(v: number): string {
  return `${+(v * 100).toPrecision(3)}%`;
}

/** A metric's level as a person reads it: a share in %, a mean as a number. */
function fmtLevel(v: number, kind: string | undefined): string {
  if (kind === 'fraction') return `${+(v * 100).toPrecision(3)}%`;
  const abs = Math.abs(v);
  return abs >= 1000 ? fmtInt(v) : String(+v.toPrecision(abs >= 10 ? 4 : 3));
}

/** A run time a person reads at a glance: days, then weeks, months, years. */
function runTimeWords(days: number): string {
  const d = Math.max(1, Math.ceil(days));
  if (d <= 31) return `${d} day${d === 1 ? '' : 's'}`;
  if (d <= 90) return `${Math.round(d / 7)} weeks`;
  if (d <= 365) return `${Math.round(d / 30.4)} months`;
  const years = d / 365;
  if (years >= 10) return 'over 10 years';
  const y = years.toFixed(1).replace(/\.0$/, '');
  return `${y} year${y === '1' ? '' : 's'}`;
}

/** The day the test would end, from the start date in the form. */
function untilDate(start: string, days: number): string {
  const t = Date.parse(`${start}T00:00:00Z`);
  const base = Number.isFinite(t) ? t : Date.now();
  return new Date(base + Math.ceil(days) * 86_400_000).toLocaleDateString('en-GB', { weekday: 'short', day: 'numeric', month: 'short', timeZone: 'UTC' });
}

function shortDate(start: string): string {
  const t = Date.parse(`${start}T00:00:00Z`);
  return Number.isFinite(t) ? new Date(t).toLocaleDateString('en-GB', { day: 'numeric', month: 'short', timeZone: 'UTC' }) : start;
}
