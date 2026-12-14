// Plan — "how long would this test take?"
//
// The questions a person planning can answer (the metric, whose numbers to
// plan on and from which period, how many people will come — as in history
// or a forecast — how many versions, the smallest change worth catching, a
// name, when it starts, how long it may run) and one answer that follows every
// change: how many days, or, for a forecast of a fixed number of people,
// whether they are enough, with the trade-off drawn as a curve. The numbers are
// `plan_draft`'s — `abk plan` for an experiment that does not exist yet — and
// the reply carries the run time at every slider stop (`curve`), so moving the
// slider asks the server nothing. The draft it returns is the YAML a new
// experiment starts from.

import { editConfig } from '../actions';
import type { Session } from '../api';
import { append, clear, h, hint, message, s } from '../dom';
import { fmtInt, unitWords } from '../format';
import { metricPicker } from '../metricpick';
import { datePicker } from '../pickers';
import type { Route } from '../nav';
import type { AudienceList, AudienceSummary, MetricSummary, PlanComparison, PlanCurvePoint, PlanReply } from '../types';
import { failed, labelWithHint, loading, seg, toast } from '../ui';

const num = (v: number | string | null | undefined): number | null =>
  typeof v === 'number' && Number.isFinite(v) ? v : v === 'inf' ? Number.POSITIVE_INFINITY : null;

/** The slider's stops before the first reply; the server's `PLAN_CURVE` after. */
const FIRST_STOPS = [0.005, 0.01, 0.015, 0.02, 0.025, 0.03, 0.04, 0.05, 0.06, 0.07, 0.08, 0.1, 0.12, 0.15, 0.2, 0.25, 0.3];

export function renderPlan(session: Session, route: Route, main: HTMLElement): () => void {
  const form = {
    metric: route.query.get('metric') ?? '',
    name: '',
    arms: 2,
    mde: 0.05,
    limit: 28, // the longest it may run, days; also the history window read
    start: route.query.get('start') ?? new Date().toISOString().slice(0, 10),
    // '' = everyone the metric sees (the rough estimate); else an audience name
    audience: route.query.get('audience') ?? '',
    // "Numbers from": the days before the start, or the days before another day
    period: 'before' as 'before' | 'until',
    until: '',
    // "How many people will come?": as in history, or a forecast
    source: 'history' as 'history' | 'forecast',
    shape: 'total' as 'total' | 'day',
    total: '',
    over: 7,
    traffic: '' as string, // a forecast per day
    note: '',
    share: 100, // %: the part of the people who come that sees the change
  };
  main.append(
    h('h1', { class: 'p-h1' }, 'Plan an experiment'),
    h('p', { class: 'p-lead' }, 'Describe the test and see right away how long it has to run. Nothing is created until you say so.'),
  );
  const grid = h('div', { class: 'p-plan', style: 'margin-top:22px' });
  const left = h('div', { class: 'p-card p-card-body p-plan-form' }, loading());
  const right = h('aside', { class: 'p-plan-aside' });
  // On a phone the answer sits under the form; this bar keeps it in view
  // while the slider moves (shown by CSS only there).
  const bar = h('div', { class: 'p-plan-bar', 'aria-hidden': 'true' });
  grid.append(left, right);
  main.append(grid, bar);
  let metrics: MetricSummary[] = [];
  // how many experiments measure each metric: the picker lists those first
  const usage = new Map<string, number>();
  for (const entry of session.board.experiments) {
    for (const m of new Set(entry.comparisons.map((x) => x.metric))) usage.set(m, (usage.get(m) ?? 0) + 1);
  }
  let audiences: AudienceSummary[] = [];
  let result: PlanReply | null = null;
  let error: unknown = null;
  let running = false;
  let seq = 0;
  let timer: ReturnType<typeof setTimeout> | null = null;
  let disposed = false;

  const comparison = (): PlanComparison | null => result?.comparisons[0] ?? null;
  const stops = (): number[] => {
    const curve = comparison()?.curve;
    return curve && curve.length ? curve.map((p) => p.mde) : FIRST_STOPS;
  };
  const point = (mde: number): PlanCurvePoint | null =>
    comparison()?.curve?.find((p) => Math.abs(p.mde - mde) < 1e-9) ?? null;

  // ── the form ──────────────────────────────────────────────────────────────
  const mdeOut = h('span', { class: 'p-mono p-plan-mde' });
  const mdeConcrete = h('div', { class: 'p-muted p-plan-concrete' });
  const today = h('div', { class: 'p-muted p-plan-concrete' });

  function paintMde(): void {
    const comp = comparison();
    const relative = !comp || comp.test_type !== 'absolute';
    mdeOut.textContent = relative ? pct(form.mde) : fmtLevel(form.mde, comp?.baseline?.kind);
    const base = comp?.baseline?.value;
    if (typeof base === 'number' && Number.isFinite(base) && comp?.metric === form.metric) {
      const target = relative ? base * (1 + form.mde) : base + form.mde;
      mdeConcrete.textContent = `${fmtLevel(base, comp.baseline?.kind)} now → ${fmtLevel(target, comp.baseline?.kind)} in the new version`;
    } else {
      mdeConcrete.textContent = 'Relative to control: +5% turns 20% into 21%.';
    }
  }

  function paintToday(): void {
    const comp = comparison();
    const base = comp?.baseline?.value;
    today.textContent =
      typeof base === 'number' && Number.isFinite(base) && comp?.metric === form.metric
        ? `Today: ${fmtLevel(base, comp.baseline?.kind)}${form.audience ? ` for ${audienceTitle()}` : ""}, over ${periodWords()}`
        : '';
  }

  /** What the picked metric counts: users, clubs, devices… — never assumed to be people. */
  const unit = (): { one: string; many: string } => unitWords(metrics.find((m) => m.name === form.metric)?.unit_key);

  /** The window the numbers come from, in words. */
  function periodWords(): string {
    const end = form.period === 'until' && form.until ? form.until : form.start;
    return `the ${form.limit} days before ${shortDate(end)}`;
  }

  function paintForm(): void {
    clear(left);
    const metricSelect = metricPicker({
      metrics,
      value: form.metric || null,
      usage,
      onPick: (name: string) => {
        form.metric = name;
        // the unit may change with the metric (users, clubs…), and the words with it
        paintForm();
        ask();
      },
    });
    const list = stops();
    const slider = h('input', {
      type: 'range',
      min: 0,
      max: list.length - 1,
      step: 1,
      value: nearest(list, form.mde),
      class: 'p-range',
      'aria-label': 'Smallest change worth catching',
    }) as HTMLInputElement;
    // the filled part of the track (Firefox draws it itself)
    const fill = (): void => slider.style.setProperty('--fill', `${(Number(slider.value) / Math.max(1, list.length - 1)) * 100}%`);
    fill();
    slider.addEventListener('input', () => {
      fill();
      form.mde = stops()[Number(slider.value)] ?? form.mde;
      paintMde();
      paintResult();
    });
    const nameInput = h('input', { class: 'p-input p-mono', placeholder: 'paywall_copy', value: form.name, 'aria-label': 'Name', spellcheck: 'false' }) as HTMLInputElement;
    nameInput.addEventListener('input', () => {
      form.name = nameInput.value.trim();
    });
    const start = datePicker({
      value: form.start,
      label: 'Start',
      onChange: (v) => {
        form.start = v;
        ask();
      },
    });
    const limit = h('input', { type: 'number', min: 7, max: 366, class: 'p-input', value: form.limit, 'aria-label': 'Longest it can run, days' }) as HTMLInputElement;
    limit.addEventListener('input', () => {
      const v = Math.round(Number(limit.value));
      if (v >= 7 && v <= 366) {
        form.limit = v;
        ask();
      }
    });
    paintMde();
    paintToday();
    left.append(
      h('div', { class: 'p-field' }, labelWithHint('Metric', 'The main metric: the one number that decides whether the new version ships.'), metricSelect, today),
      audienceField(),
      trafficField(),
      h(
        'div',
        { class: 'p-field' },
        labelWithHint('Versions', 'Control included. Every extra version splits the traffic further and needs more time.'),
        h('div', null, seg([2, 3, 4].map((n) => ({ id: String(n), label: n === 2 ? 'A / B' : `${n} versions` })), String(form.arms), (id) => { form.arms = Number(id); paintForm(); ask(); }, 'Versions')),
      ),
      h(
        'div',
        { class: 'p-field' },
        h('span', { class: 'p-label' }, 'Smallest change worth catching:', mdeOut, hint(`A smaller change needs more ${unit().many} and more days to tell apart from noise: half the change needs about four times the ${unit().many}.`)),
        slider,
        h('div', { class: 'p-range-ends' }, h('span', null, `${pct(list[0] ?? 0)} · slow`), h('span', null, `${pct(list[list.length - 1] ?? 0)} · fast`)),
        mdeConcrete,
      ),
      h(
        'div',
        { class: 'p-plan-row' },
        h('div', { class: 'p-field' }, labelWithHint('Name', 'The experiment’s name in the config. You can change it in the editor too.'), nameInput),
        h('div', { class: 'p-field' }, labelWithHint('Start', 'Unless you pick another period, today’s level and traffic are read from the days just before this date.'), start),
        h('div', { class: 'p-field' }, labelWithHint('Longest it can run', 'In days. Also how much history is read for today’s level and traffic.'), limit),
      ),
    );
  }

  /** "How many people will come?" — as in history, or a forecast; and the share who see it. */
  function trafficField(): HTMLElement {
    const box = h(
      'div',
      { class: 'p-field p-plan-traffic' },
      labelWithHint(
        `How many ${unit().many} will enter the test?`,
        `As in history: the daily inflow of these ${unit().many} in the period their numbers come from. Forecast: what you expect instead — a campaign, a launch in a new market, a mailing, a season.`,
      ),
      h('div', null, seg([{ id: 'history', label: 'As in history' }, { id: 'forecast', label: 'Forecast' }], form.source, (id) => { form.source = id; paintForm(); ask(); }, `How many ${unit().many} will enter`)),
    );
    if (form.source === 'forecast') {
      const field = (attrs: Record<string, string | number>, set: (v: string) => void): HTMLInputElement => {
        const input = h('input', { type: 'number', min: 1, class: 'p-input p-mono', ...attrs }) as HTMLInputElement;
        input.addEventListener('input', () => {
          input.classList.remove('p-invalid');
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
      box.appendChild(h('div', { class: 'p-muted p-plan-concrete' }, `As these ${unit().many} came in ${periodWords()}.`));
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
      h('label', { class: 'p-aud-share' }, h('span', null, 'Of them'), share, h('span', null, '% will see the change'), hint('For example, only those who reach the paywall. 100% if everyone who comes sees it.')),
    );
    return box;
  }

  /** "Who does the change reach?" — an audience, or everyone (rough) × a share. */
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
    const rough = !form.audience;
    return h(
      'div',
      { class: 'p-field' },
      labelWithHint('Whose numbers to plan on', `Today’s level of the metric and how much it varies are read for these ${unit().many}. When the ${unit().many} the test is about do not exist yet, pick ones who behave like them.`),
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
      rough
        ? h('div', { class: 'p-note p-note-warn p-aud-rough', role: 'note' }, h('b', null, 'Rough estimate. '), `This counts every ${unit().one} the metric sees, not only the ${unit().many} the change reaches, so the real test will likely run longer — set below how many of them will see the change.`)
        : null,
    );
  }

  // ── asking the server ─────────────────────────────────────────────────────
  /** Re-plan after an input that changes the numbers (debounced). */
  function ask(): void {
    if (timer) clearTimeout(timer);
    timer = setTimeout(() => void run(), 350);
  }

  async function run(name?: string): Promise<PlanReply | null> {
    if (!form.metric || disposed) return null;
    const mine = ++seq;
    running = true;
    error = null;
    paintResult();
    const query: Record<string, string> = {
      metric: form.metric,
      arms: String(form.arms),
      days: String(form.limit),
      mde: String(form.mde),
    };
    if (name) query.name = name;
    if (form.start) query.start = form.start;
    if (form.audience) query.audience = form.audience;
    if (form.period === 'until' && form.until) query.until = form.until;
    if (form.source === 'forecast') {
      if (form.shape === 'total' && Number(form.total) > 0) {
        query.total = form.total;
        query.over = String(form.over);
      } else if (form.shape === 'day' && Number(form.traffic) > 0) {
        query.traffic = form.traffic;
      }
      if (form.note) query.note = form.note;
    }
    if (form.share < 100) query.share = String(form.share / 100);
    try {
      const reply = await session.api<PlanReply>(`${session.p}/plan`, { query });
      if (mine !== seq || disposed) return null;
      const hadCurve = !!comparison()?.curve?.length;
      result = reply;
      // The first reply replaces the slider's stops with the server's own.
      if (!hadCurve) paintForm();
      else {
        paintMde();
        paintToday();
      }
      return reply;
    } catch (err) {
      if (mine !== seq || disposed) return null;
      error = err;
      result = null;
      return null;
    } finally {
      if (mine === seq && !disposed) {
        running = false;
        paintResult();
      }
    }
  }

  // ── the answer ────────────────────────────────────────────────────────────
  function paintResult(): void {
    clear(right);
    clear(bar);
    const card = h('div', { class: 'p-card p-card-body' });
    right.appendChild(card);
    if (running && !result) {
      card.appendChild(loading(form.audience ? `Reading ${form.metric} for ${audienceTitle()} over the last ${form.limit} days…` : `Reading ${form.metric}’s last ${form.limit} days…`));
      return;
    }
    if (error) {
      paintError(card);
      return;
    }
    const comp = comparison();
    if (!result || !comp) {
      card.appendChild(h('p', { class: 'p-muted' }, metrics.length ? 'Pick a metric.' : 'Loading the metrics…'));
      return;
    }
    if (running) card.classList.add('p-stale');
    if (comp.refused) {
      card.append(h('div', { class: 'p-label' }, 'This metric cannot be planned here'), h('p', { class: 'p-muted', style: 'margin:6px 0 0' }, comp.refused));
      return;
    }
    const at = point(form.mde);
    const days = num(at?.days ?? null);
    const perArm = num(at?.required_n_control ?? null);
    const rate = num(comp.runtime?.rate_control_per_day);
    const reachable = days !== null && Number.isFinite(days);
    const matures = comp.runtime?.maturity_days ?? 0;
    const fits = reachable ? (days as number) <= form.limit : null;
    // A forecast of a fixed number of people: the question is "enough?" first.
    const supply = num(comp.runtime?.inflow?.supply ?? null);
    const people = num(at?.people_needed ?? null);
    if (supply !== null && people !== null && Number.isFinite(people) && people > supply) {
      paintShort(card, comp, people, supply);
      return;
    }
    // An audience's mean rate includes day one's stock of regulars; "new a day" is
    // the curve's tail (both per control arm, so × the versions on an even split).
    const tail = num(comp.runtime?.inflow?.tail_rate_control ?? null);
    const perDay = tail ?? rate;
    const dailyTotal = perDay === null ? null : perDay * form.arms;
    append(bar, [
      h('span', { class: 'p-muted' }, `Catch ${pct(form.mde)}:`),
      h('b', null, reachable ? runTimeWords(days as number) : days === null ? 'not known' : 'out of reach'),
      fits === false ? h('span', { class: 'p-note p-note-warn' }, `over ${form.limit} days`) : null,
    ]);
    append(card, [
      h('div', { class: 'p-muted', style: 'font-size:14px' }, reachable ? (supply !== null ? `Enough ${unit().many}. Run it for about` : 'Run it for about') : 'Run time'),
      h(
        'div',
        { style: 'display:flex;align-items:baseline;gap:10px;flex-wrap:wrap' },
        h('span', { class: 'p-big' }, reachable ? runTimeWords(days as number) : days === null ? 'Not known' : 'Out of reach'),
        reachable ? h('span', { class: 'p-muted' }, `until ${untilDate(form.start, days as number)}`) : null,
      ),
      reachable && matures > 0
        ? h(
            'p',
            { class: 'p-muted', style: 'margin:4px 0 0;font-size:14px' },
            `Includes ${matures} day${matures === 1 ? '' : 's'} for ${comp.metric} to mature: the last person needed must also be measured.`,
          )
        : null,
      fits === false ? h('p', { class: 'p-note p-note-warn', style: 'margin:8px 0 0' }, `Longer than the ${form.limit} days it can run.`) : null,
      !reachable
        ? h(
            'p',
            { class: 'p-muted', style: 'margin:8px 0 0' },
            days === null ? `There is no traffic estimate: under “How many ${unit().many} will enter the test?” pick Forecast and say how many.` : 'At today’s level a change this small cannot be told apart from noise.',
          )
        : h(
            'p',
            { class: 'p-muted', style: 'margin:6px 0 0;font-size:14px' },
            h('span', { class: 'p-mono' }, fmtInt(perArm)),
            ' who see it, per version · numbers of ',
            h('b', null, form.audience ? audienceTitle() : 'everyone the metric sees'),
            ' · ',
            trafficWords(dailyTotal),
            hint(techNote(result, comp)),
          ),
    ]);
    const curve = comp.curve ?? [];
    if (rate !== null && curve.some((p) => typeof p.days === 'number')) card.appendChild(tradeoffChart(curve, form.mde, form.limit, (mde) => pick(mde)));
    const tips = tipButtons(curve, reachable ? (days as number) : null);
    if (tips.length) card.appendChild(h('div', { class: 'p-plan-tips' }, tips));
    const notes = [...comp.notes, ...result.warnings, ...(result.draft?.notes ?? [])];
    if (notes.length) card.append(h('details', { class: 'p-plan-details' }, h('summary', { class: 'p-muted' }, 'How this is worked out'), h('ul', null, notes.map((n) => h('li', null, n)))));
    if (result.draft) card.appendChild(actions());
  }

  /** The traffic the answer stands on, in words. */
  function trafficWords(dailyTotal: number | null): Array<Node | string> {
    const seen = form.share < 100 ? `, ${form.share}% see it` : '';
    if (form.source === 'forecast' && form.shape === 'total' && Number(form.total) > 0) {
      return [h('b', null, `${fmtInt(Number(form.total))} over ${form.over} days`), seen];
    }
    if (form.source === 'forecast' && form.shape === 'day' && Number(form.traffic) > 0) {
      return [h('b', null, `${fmtInt(Number(form.traffic))} a day`), seen];
    }
    return dailyTotal === null ? [] : ['about ', h('span', { class: 'p-mono' }, fmtInt(dailyTotal)), ' new a day with data'];
  }

  /** A forecast that brings too few people: how many more, or a bigger change. */
  function paintShort(card: HTMLElement, comp: PlanComparison, people: number, supply: number): void {
    const more = Math.ceil(people - supply);
    append(bar, [h('span', { class: 'p-muted' }, `Catch ${pct(form.mde)}:`), h('b', null, `not enough ${unit().many}`)]);
    append(card, [
      h('div', { class: 'p-muted', style: 'font-size:14px' }, `Will there be enough ${unit().many}?`),
      h('div', { class: 'p-big' }, 'Not enough'),
      h(
        'p',
        { class: 'p-note p-note-warn', style: 'margin:10px 0 0' },
        'The test needs ',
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
    const enough = (comp.curve ?? []).find((p) => p.mde > form.mde + 1e-9 && (num(p.people_needed ?? null) ?? Infinity) <= supply);
    if (enough) tips.push(tip(`Catch ${pct(enough.mde)} → enough`, () => pick(enough.mde)));
    card.appendChild(h('div', { class: 'p-plan-tips' }, tips));
    const notes = [...comp.notes, ...(result?.warnings ?? []), ...(result?.draft?.notes ?? [])];
    if (notes.length) card.append(h('details', { class: 'p-plan-details' }, h('summary', { class: 'p-muted' }, 'How this is worked out'), h('ul', null, notes.map((n) => h('li', null, n)))));
    if (result?.draft) card.appendChild(actions());
  }

  function audienceTitle(): string {
    const a = audiences.find((x) => x.name === form.audience);
    return a ? a.description || a.name : form.audience;
  }

  function pick(mde: number): void {
    form.mde = mde;
    const slider = left.querySelector<HTMLInputElement>('input[type="range"]');
    if (slider) slider.value = String(nearest(stops(), mde));
    paintMde();
    paintResult();
  }

  /** At most three ways to shorten (or confirm) the test, each one click. */
  function tipButtons(curve: PlanCurvePoint[], days: number | null): HTMLElement[] {
    const out: HTMLElement[] = [];
    const list = curve.filter((p) => typeof p.days === 'number');
    const fitting = list.find((p) => (p.days as number) <= form.limit);
    if (days !== null && days > form.limit && fitting) {
      out.push(tip(`Fits ${form.limit} days: catch ${pct(fitting.mde)}`, () => pick(fitting.mde)));
    } else {
      const bigger = list.find((p) => p.mde > form.mde + 1e-9);
      if (bigger) out.push(tip(`Catch ${pct(bigger.mde)} → ${runTimeWords(bigger.days as number)}`, () => pick(bigger.mde)));
    }
    if (form.arms > 2) out.push(tip(`Test ${form.arms - 1} versions instead`, () => { form.arms -= 1; paintForm(); void run(); }));
    if (days !== null && days > form.limit && days <= 366) {
      const need = Math.ceil(days);
      out.push(tip(`Let it run ${need} days`, () => { form.limit = need; paintForm(); void run(); }));
    }
    return out;
  }

  function actions(): HTMLElement {
    const copy = h(
      'button',
      {
        type: 'button',
        class: 'p-btn',
        title: 'Copy the config file',
        onclick: () => void withName().then((r) => r?.draft && navigator.clipboard?.writeText(r.draft.yaml).then(() => toast('Config copied.'))),
      },
      'Copy config',
    );
    const box = h('div', { class: 'p-plan-actions' });
    if (session.proposals) {
      const create = h(
        'button',
        {
          type: 'button',
          class: 'p-btn p-btn-primary',
          onclick: () =>
            void withName().then((r) => {
              if (!r?.draft) return;
              editConfig(session, {
                initial: r.draft.yaml,
                onSaved: (saved) => {
                  if (saved.name) window.location.hash = `#/e/${encodeURIComponent(saved.name)}`;
                },
              });
            }),
        },
        'Create this experiment',
      );
      box.append(
        h('div', { style: 'display:flex;gap:10px;flex-wrap:wrap' }, create, copy),
        h(
          'p',
          { class: 'p-muted', style: 'margin:8px 0 0;font-size:13px' },
          session.me.config_writes === 'pr'
            ? 'Opens the config in the editor. Saving it opens a pull request for review.'
            : 'Opens the config in the editor. Nothing starts until it is saved and its assignment query is set.',
        ),
      );
    } else {
      box.append(copy, h('p', { class: 'p-muted', style: 'margin:8px 0 0;font-size:13px' }, 'This server does not take config changes: copy the config into the project.'));
    }
    return box;
  }

  /** The reply with the form's name in its draft (one more request if it changed). */
  async function withName(): Promise<PlanReply | null> {
    const name = form.name || 'draft';
    if (result && result.experiment === name) return result;
    return run(name);
  }

  function paintError(card: HTMLElement): void {
    // A refusal is worded by what it IS: no rows at all (a new metric, a
    // warehouse that lags), or a read the warehouse refused (its memory or time
    // limit, named by the server in fixed words). The first build called every
    // failed read "no data" — in prod that hid a memory limit.
    const text = message(error);
    const refused = /more memory than the warehouse allows|takes longer than the warehouse allows/.exec(text);
    if (refused && form.source === 'history') {
      card.append(
        h('div', { class: 'p-label' }, 'Too heavy to read'),
        h('p', { style: 'margin:6px 0 0' }, `The warehouse would not read ${form.metric} over ${periodWords()}: ${refused[0]}. abkit already retried on a 10% and a 1% sample of ${unit().many}. Try a shorter “Longest it can run”, or ask whoever runs this server to raise its warehouse limit.`),
      );
      return;
    }
    const empty = /returned no rows|has data for this metric|no trials in the window/.test(text);
    if (text.includes('traffic_per_day') && form.source === 'history' && !empty) {
      card.append(
        h('div', { class: 'p-label' }, 'Could not read the history'),
        h('p', { style: 'margin:6px 0 0' }, `The read of ${form.metric} over ${periodWords()} failed, so the traffic cannot be taken from history. Under “How many ${unit().many} will enter the test?” pick Forecast to plan without it.`),
        h('details', { style: 'margin-top:8px;font-size:13px' }, h('summary', { class: 'p-muted' }, 'What the server said'), h('div', { class: 'p-muted' }, text)),
      );
      return;
    }
    if (text.includes('traffic_per_day') && form.source === 'history') {
      card.append(
        h('div', { class: 'p-label' }, 'No recent traffic found'),
        h('p', { style: 'margin:6px 0 0' }, `There is no data for ${form.metric} in ${periodWords()}, so the traffic cannot be read from history. Under “How many ${unit().many} will enter the test?” pick Forecast and say how many you expect.`),
      );
      return;
    }
    const cap = /history window is longer than this server's (\d+)-day limit/.exec(text);
    if (cap) {
      card.append(
        h('div', { class: 'p-label' }, 'Too long for this server'),
        h('p', { style: 'margin:6px 0 0' }, `This server reads at most ${cap[1]} days of history to plan a test. Set “Longest it can run” to ${cap[1]} days or less, or catch a bigger change.`),
      );
      return;
    }
    if (text.includes('no baseline') || text.includes('history read')) {
      card.append(
        h('div', { class: 'p-label' }, 'No recent data for this metric'),
        h('p', { style: 'margin:6px 0 0' }, `The estimate needs today’s level of ${form.metric}, read from ${periodWords()} — and there is none. Pick a metric that is collected now, or another period under “Numbers from”.`),
        h('details', { style: 'margin-top:8px;font-size:13px' }, h('summary', { class: 'p-muted' }, 'What the server said'), h('div', { class: 'p-muted' }, text)),
      );
      return;
    }
    card.appendChild(failed(error, () => void run()));
  }

  // The audience library is a convenience: a server or a project without one
  // still plans (on everyone), so a failure here only empties the list.
  Promise.all([
    session.api<{ metrics: MetricSummary[] }>(`${session.p}/metrics`),
    session.api<AudienceList>(`${session.p}/audiences`).catch(() => null),
  ]).then(
    ([reply, library]) => {
      if (disposed) return;
      metrics = reply.metrics;
      audiences = library?.audiences ?? [];
      if (form.audience && !audiences.some((a) => a.name === form.audience)) form.audience = '';
      if (!form.metric || !metrics.some((m) => m.name === form.metric)) {
        const mains = session.board.experiments.map((e) => e.main_metric).filter((m): m is string => !!m);
        const counts = new Map<string, number>();
        for (const m of mains) counts.set(m, (counts.get(m) ?? 0) + 1);
        form.metric = [...counts.entries()].sort((a, b) => b[1] - a[1])[0]?.[0] ?? metrics[0]?.name ?? '';
      }
      paintForm();
      void run();
    },
    (err: unknown) => {
      clear(left);
      left.appendChild(failed(err));
    },
  );
  paintResult();
  return () => {
    disposed = true;
    if (timer) clearTimeout(timer);
  };
}

/**
 * Days against the smallest change, one point per slider stop (even spacing,
 * so the slider and the curve line up). The chosen stop is marked, the limit
 * is a dashed line, and a click picks the nearest stop.
 */
function tradeoffChart(curve: PlanCurvePoint[], chosen: number, limit: number, onPick: (mde: number) => void): SVGElement {
  const W = 400;
  const H = 170;
  const left = 8;
  const right = 8;
  const top = 18;
  const bottom = 26;
  const plotH = H - top - bottom;
  const n = curve.length;
  const X = (i: number): number => left + (n <= 1 ? 0 : (i * (W - left - right)) / (n - 1));
  const at = curve.findIndex((p) => Math.abs(p.mde - chosen) < 1e-9);
  const chosenPoint = at >= 0 ? curve[at] : undefined;
  const chosenDays = typeof chosenPoint?.days === 'number' ? chosenPoint.days : limit;
  const ymax = Math.max(7, limit * 1.5, chosenDays * 1.6);
  const Y = (d: number): number => top + plotH - (d / ymax) * plotH;
  const pts = curve
    .map((p, i) => (typeof p.days === 'number' ? `${X(i).toFixed(1)},${Y(p.days).toFixed(1)}` : null))
    .filter((p): p is string => p !== null)
    .join(' ');
  const svg = s('svg', {
    viewBox: `0 0 ${W} ${H}`,
    width: '100%',
    class: 'p-plan-chart',
    role: 'img',
    'aria-label': 'Days needed for each smallest change; your choice is marked',
  });
  const clip = `p-plan-clip-${Math.random().toString(36).slice(2, 8)}`;
  svg.append(
    s('defs', {}, s('clipPath', { id: clip }, s('rect', { x: 0, y: top - 8, width: W, height: plotH + 8 }))),
    s('line', { x1: left, y1: top + plotH, x2: W - right, y2: top + plotH, stroke: 'var(--p-line)' }),
  );
  if (limit < ymax) {
    svg.append(
      s('line', { x1: left, y1: Y(limit), x2: W - right, y2: Y(limit), stroke: 'var(--p-muted)', 'stroke-dasharray': '4 4', 'stroke-width': 1 }),
      s('text', { x: W - right, y: Y(limit) - 5, 'text-anchor': 'end', fill: 'var(--p-muted)', 'font-size': 12 }, `can run ${limit} days`),
    );
  }
  svg.append(s('polyline', { points: pts, fill: 'none', stroke: 'var(--p-accent)', 'stroke-width': 2.5, 'stroke-linejoin': 'round', 'clip-path': `url(#${clip})` }));
  // Each stop answers on hover: the analyst's way to read the curve.
  curve.forEach((p, i) => {
    if (typeof p.days !== 'number') return;
    svg.append(s('circle', { cx: X(i), cy: Math.max(top - 6, Y(p.days)), r: 9, fill: 'transparent' }, s('title', {}, `${pct(p.mde)} → ${runTimeWords(p.days)}`)));
  });
  if (chosenPoint && typeof chosenPoint.days === 'number') {
    const cy = Math.max(top - 6, Y(chosenPoint.days));
    svg.append(
      s('line', { x1: X(at), y1: cy, x2: X(at), y2: top + plotH, stroke: 'var(--p-accent)', 'stroke-dasharray': '3 3' }),
      s('circle', { cx: X(at), cy, r: 6, fill: 'var(--p-accent)' }),
    );
  }
  const first = curve[0];
  const last = curve[n - 1];
  if (first && last) {
    svg.append(
      s('text', { x: left, y: H - 6, fill: 'var(--p-muted)', 'font-size': 12, class: 'p-mono' }, pct(first.mde)),
      s('text', { x: W / 2, y: H - 6, 'text-anchor': 'middle', fill: 'var(--p-muted)', 'font-size': 12 }, 'smaller change → longer test'),
      s('text', { x: W - right, y: H - 6, 'text-anchor': 'end', fill: 'var(--p-muted)', 'font-size': 12, class: 'p-mono' }, pct(last.mde)),
    );
  }
  svg.addEventListener('click', (event) => {
    const box = svg.getBoundingClientRect();
    if (!box.width) return;
    const x = ((event.clientX - box.left) / box.width) * W;
    const i = Math.max(0, Math.min(n - 1, Math.round(((x - left) / (W - left - right)) * (n - 1))));
    const p = curve[i];
    if (p) onPick(p.mde);
  });
  return svg;
}

function tip(label: string, onclick: () => void): HTMLElement {
  return h('button', { type: 'button', class: 'p-btn p-btn-sm p-pill', onclick }, label);
}

/** What stands behind the number, for the analyst behind the ⓘ. */
function techNote(reply: PlanReply, comp: PlanComparison): string {
  const power = typeof reply.power === 'number' ? Math.round(reply.power * 100) : 80;
  const alpha = reply.alpha?.main ?? reply.alpha?.raw ?? null;
  const parts = [
    `Power ${power}%: if the change is real and at least this big, the test catches it ${Math.round(power / 10)} times out of 10.`,
    alpha !== null ? `Significance ${+(alpha * 100).toPrecision(3)}%${reply.variants.length > 2 ? `, split over ${reply.variants.length - 1} comparisons` : ''}.` : '',
    comp.baseline ? `Today’s level from ${comp.baseline.source}.` : '',
    comp.runtime?.rate_source ? `Traffic: ${comp.runtime.rate_source}.` : '',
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
  return years >= 10 ? 'over 10 years' : `${years.toFixed(1).replace(/\.0$/, '')} years`;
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
