// @ts-nocheck — assertion-style test code; the fixtures are the dashboard's.
// jsdom smoke test for the committed PLATFORM bundle — the hosted `abk serve`
// web (web/src/platform/, the redesign).
//
// Loads abkit/serve/assets/platform.js (the COMMITTED artifact) into jsdom,
// boots it against a fake /api/v1, and pins: the boot sequence (me → projects
// → board), the Experiments list at scale (status tabs, tag filter, paging, at
// most three row reads in flight), the §4 markers on the verdict chip, buttons
// gated by role, every write carrying the CSRF header and a JSON body, Unlock
// spending the preview's token, an edit as a proposal against its digest, the
// metric history, the plan as a GET, and server text rendered as text. The
// localhost dashboard's own suite (smoke-dashboard.mjs) pins that door.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import path from 'node:path';
import { afterEach, test } from 'node:test';
import { fileURLToPath } from 'node:url';
import { JSDOM } from 'jsdom';

import {
  makeBootEntry,
  makeDashboardPayload,
  makeJobSnapshot,
  makeRow,
} from './fixtures-dashboard.mjs';

const here = path.dirname(fileURLToPath(import.meta.url));
const BUNDLE = readFileSync(
  path.join(here, '..', '..', 'abkit', 'serve', 'assets', 'platform.js'),
  'utf8',
);
const ORIGIN = 'https://abk.example';
const API = '/api/v1';
const ROLES = {
  reader: [],
  analyst: ['analyst'],
  operator: ['analyst', 'operator'],
  admin: ['analyst', 'operator', 'admin'],
};

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
async function until(predicate, timeoutMs = 2000) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    if (predicate()) return;
    await sleep(5);
  }
  throw new Error('condition never became true');
}

const open = [];
afterEach(() => {
  for (const dom of open.splice(0)) dom.window.close();
});

function me(role = 'admin', overrides = {}) {
  return {
    identity: role === 'anonymous' ? null : `${role}@x.io`,
    roles: ROLES[role] ?? [],
    writes: true,
    config_writes: 'local',
    checkout_refresh: true,
    ...overrides,
  };
}

/** A fake /api/v1: `routes` maps "METHOD path" to a reply (or a function). */
function boot({ role = 'admin', meOverrides = {}, routes = {}, projects = ['demo'], url } = {}) {
  const dom = new JSDOM('<!doctype html><html><head></head><body><div id="m"></div></body></html>', {
    runScripts: 'outside-only',
    pretendToBeVisual: true,
    url: url ?? `${ORIGIN}/`,
  });
  open.push(dom);
  const calls = [];
  const opened = [];
  dom.window.open = (href) => {
    opened.push(href);
    return {};
  };
  dom.window.scrollTo = () => {};
  dom.window.HTMLElement.prototype.scrollIntoView = () => {};
  let inflight = 0;
  let maxRowInflight = 0;
  const defaults = {
    'GET /me': me(role, meOverrides),
    'GET /projects': {
      abkit_version: 'x',
      count: projects.length,
      default_project: null,
      projects: projects.map((name) => ({ name, experiments: 1, metrics: 1, backend: 'fake', tables_ready: true, selectors: ['*'] })),
    },
    'GET /projects/demo/board': makeDashboardPayload({ project: 'demo', experiments: [makeBootEntry('exp')] }),
    'GET /projects/other/board': makeDashboardPayload({ project: 'other', experiments: [makeBootEntry('o1')] }),
    'GET /projects/demo/experiments/exp/row': makeRow('exp'),
    'GET /projects/other/experiments/o1/row': makeRow('o1'),
    'GET /projects/demo/jobs': { jobs: [] },
  };
  dom.window.fetch = (input, init = {}) => {
    const parsed = new URL(input, ORIGIN);
    const method = init.method ?? 'GET';
    const key = `${method} ${parsed.pathname.slice(API.length)}`;
    calls.push({
      key,
      query: Object.fromEntries(parsed.searchParams),
      headers: init.headers ?? {},
      body: init.body ? JSON.parse(init.body) : null,
      credentials: init.credentials,
    });
    let reply = key in routes ? routes[key] : defaults[key];
    if (reply === undefined && / \/projects\/demo\/experiments\/[^/]+\/row$/.test(key)) {
      reply = makeRow(decodeURIComponent(key.split('/')[5]));
    }
    if (typeof reply === 'function') reply = reply(calls[calls.length - 1]);
    const status = reply?.__status ?? (reply === undefined ? 404 : 200);
    const json = reply === undefined ? { error: `no fake for ${key}` } : reply;
    const isRow = key.endsWith('/row');
    if (isRow) maxRowInflight = Math.max(maxRowInflight, ++inflight);
    return new Promise((resolve) =>
      setTimeout(
        () => {
          if (isRow) inflight -= 1;
          resolve({
            ok: status < 300,
            status,
            json: () => Promise.resolve(json),
            text: () => Promise.resolve(JSON.stringify(json)),
          });
        },
        3,
      ),
    );
  };
  dom.window.eval(BUNDLE);
  const mount = dom.window.document.getElementById('m');
  dom.window.__ABK_PLATFORM__.boot({ version: '0.10.x', api: API }, mount);
  return { dom, mount, calls, opened, maxRows: () => maxRowInflight };
}

const buttons = (scope) => [...scope.querySelectorAll('button')].map((b) => b.textContent.trim());
const press = (scope, text) => {
  // a menu item is its label plus a <small> note: match the label alone
  const label = (x) => (x.firstChild?.nodeType === 3 ? x.firstChild.textContent : x.textContent).trim();
  const b = [...scope.querySelectorAll('button')].find((x) => x.textContent.trim() === text || label(x) === text);
  if (!b) throw new Error(`no button ${text}: ${buttons(scope).join(', ')}`);
  b.click();
};
const row = (mount, name = 'exp') => mount.querySelector(`tr[data-abk-experiment="${name}"]`);
const posts = (calls) => calls.filter((c) => c.key.startsWith('POST '));
const tab = (mount, label) =>
  [...mount.querySelectorAll('[role="tab"]')].find((t) => t.textContent.trim().startsWith(label));

async function booted(options) {
  const page = boot(options);
  await until(() => row(page.mount, options?.expect ?? 'exp')?.querySelector('.p-verdict'), 3000);
  await until(() => !row(page.mount, options?.expect ?? 'exp').textContent.includes('Loading…'), 3000);
  return page;
}

async function navigate(page, hash) {
  page.dom.window.location.hash = hash;
  await sleep(20);
}

const DECL = {
  name: 'exp',
  description: 'Does the new checkout sell more?',
  owner: 'ana',
  tags: ['growth'],
  status: 'running',
  variants: ['control', 'treatment'],
  control: 'control',
  treatments: ['treatment'],
  expected_split: { control: 0.5, treatment: 0.5 },
  start: '2026-01-01T00:00:00',
  horizon: '2026-01-15T00:00:00',
  timezone: 'UTC',
  unit_key: 'user_id',
  alpha: 0.05,
  correction: 'bonferroni',
  sequential: false,
  comparisons: [
    { metric: 'revenue', role: 'main', method: 't-test', effective_alpha: 0.05, desired_direction: 'increase', min_effect: null },
  ],
};
const SERIES = {
  points: [
    { end_ts: '2026-01-14T00:00:00', effect: 0.1, left_bound: 0.04, right_bound: 0.16, pvalue: 0.01, reject: true, size_1: 1000, size_2: 1010 },
    { end_ts: '2026-01-15T00:00:00', effect: 0.12, left_bound: 0.06, right_bound: 0.18, pvalue: 0.002, reject: true, size_1: 1100, size_2: 1090 },
  ],
  truncated: false,
  total_looks: 2,
};
const LOOK = { looks: 2, end_ts: '2026-01-15T00:00:00', size_1: 1100, size_2: 1090, srm_flag: false, insufficient_data: false, ci_kind: 'fixed', rationale: [], caveats: [] };
const correction = (extra) => ({ scheme: 'bonferroni', raw_alpha: 0.05, alpha: 0.05, read_time: false, corrected: false, family: null, divided_by: null, ...extra });
const RESULTS = {
  experiment: 'exp',
  control: 'control',
  treatments: ['treatment'],
  computed: true,
  srm_flag: false,
  srm_pvalue: 0.5,
  warnings: [],
  comparisons: [
    {
      metric: 'revenue', description: 'Revenue per user', metric_type: 'sample', role: 'main', desired_direction: 'increase',
      test_type: 'relative', method: 't-test', method_params: { test_type: 'relative' }, min_effect: null, correction: correction(),
      pairs: [{ ...LOOK, treatment: 'treatment', effect: 0.12, left_bound: 0.06, right_bound: 0.18, pvalue: 0.002, alpha: 0.05, reject: true, significant: true, value_1: 10, value_2: 11.2, verdict: 'WIN', rationale: ['CI excludes zero'], mde: 0.05, regressed: null }],
    },
    {
      metric: 'refunds', description: null, metric_type: 'fraction', role: 'guardrail', desired_direction: 'decrease',
      test_type: 'relative', method: 'z-test', method_params: {}, min_effect: null, correction: correction({ alpha: 0.025, corrected: true, divided_by: 2 }),
      pairs: [{ ...LOOK, treatment: 'treatment', effect: 0.3, left_bound: 0.1, right_bound: 0.5, pvalue: 0.001, alpha: 0.025, reject: true, significant: true, value_1: 0.02, value_2: 0.026, verdict: null, mde: null, regressed: true }],
    },
    {
      metric: 'sessions', description: null, metric_type: 'sample', role: 'secondary', desired_direction: 'increase',
      test_type: 'relative', method: 't-test', method_params: {}, min_effect: null, correction: correction({ alpha: 0.025, corrected: true, divided_by: 2 }),
      pairs: [{ ...LOOK, treatment: 'treatment', effect: 0.01, left_bound: -0.02, right_bound: 0.04, pvalue: 0.4, alpha: 0.025, reject: false, significant: false, value_1: 3, value_2: 3.03, verdict: null, mde: null, regressed: null }],
    },
  ],
};
test('a safety metric that got worse is named, and the ones that held are not', async () => {
  const comparisons = [
    { metric: 'revenue', is_main_metric: true },
    { metric: 'gross_usd', is_main_metric: false, is_guardrail: true },
    { metric: 'coin_spend_gift', is_main_metric: false, is_guardrail: true },
    { metric: 'retention_d7', is_main_metric: false, is_guardrail: true },
  ];
  const page = boot({
    routes: {
      'GET /projects/demo/board': makeDashboardPayload({
        project: 'demo',
        experiments: [makeBootEntry('ice', { comparisons, horizon_ts: Date.now() + 5 * 86400000 })],
      }),
      'GET /projects/demo/experiments/ice/row': makeRow('ice', {
        verdict: 'INCONCLUSIVE',
        guardrail_regressed: true,
        regressed_guardrails: [{ metric: 'coin_spend_gift', arm: 'treatment' }],
      }),
    },
  });
  await until(() => row(page.mount, 'ice') && /got worse/.test(row(page.mount, 'ice').textContent), 3000);
  const chipEl = [...row(page.mount, 'ice').querySelectorAll('[title],[data-tip]')].find((el) => /got worse/.test(el.textContent));
  const text = `${chipEl.getAttribute('title') ?? ''} ${chipEl.getAttribute('data-tip') ?? ''}`;
  assert.match(text, /coin_spend_gift got worse in treatment/);
  assert.doesNotMatch(text, /gross_usd|retention_d7/);
  assert.match(tab(page.mount, 'Need a fix').textContent, /1/);
});

const EXPERIMENT_ROUTES = {
  'GET /projects/demo/experiments/exp': DECL,
  'GET /projects/demo/experiments/exp/results': RESULTS,
  'GET /projects/demo/experiments/exp/series': SERIES,
  'GET /projects/demo/experiments/exp/calibration': { comparisons: [], caveats: [] },
};

test('bundle exposes the platform global, and an unreachable API says so', async () => {
  const { dom, mount } = boot({ routes: { 'GET /me': { __status: 502, error: 'gateway down' } } });
  assert.equal(typeof dom.window.__ABK_PLATFORM__.boot, 'function');
  await until(() => mount.textContent.includes('could not reach'));
  assert.match(mount.textContent, /gateway down/);
});

test('boot asks who, which projects, then the board — and paints the row', async () => {
  const { mount, calls } = await booted();
  const order = calls.map((c) => c.key).filter((k) => !k.endsWith('/row'));
  assert.deepEqual(order.slice(0, 3).sort(), ['GET /me', 'GET /projects', 'GET /projects/demo/board'].sort());
  assert.ok(order.indexOf('GET /projects/demo/board') > Math.max(order.indexOf('GET /me'), order.indexOf('GET /projects')) - 1);
  const tr = row(mount);
  assert.match(tr.textContent, /Ship treatment/);
  assert.equal(tr.querySelector('a.p-name').getAttribute('href'), '#/e/exp');
  // the four places, in the header
  const places = [...mount.querySelectorAll('.p-nav a')].map((a) => a.textContent);
  assert.deepEqual(places, ['Experiments', 'Metrics', 'Plan', 'Activity']);
});

test('a hundred experiments: tabs count them, the table pages, rows load three at a time', async () => {
  const names = Array.from({ length: 100 }, (_, i) => `e${String(i).padStart(3, '0')}`);
  const page = boot({
    routes: {
      'GET /projects/demo/board': makeDashboardPayload({
        project: 'demo',
        experiments: names.map((n, i) => makeBootEntry(n, { tags: [i % 2 ? 'pricing' : 'checkout'] })),
      }),
    },
  });
  await until(() => row(page.mount, 'e000') !== null, 3000);
  await until(() => page.calls.filter((c) => c.key.endsWith('/row')).length === 100, 15000);
  // the last reply lands after its call is counted: wait for the tab, not a fixed sleep
  await until(() => /100/.test(tab(page.mount, 'To decide').textContent), 5000);
  assert.ok(page.maxRows() <= 3, `at most 3 row reads at once, saw ${page.maxRows()}`);
  assert.equal(page.mount.querySelectorAll('tr[data-abk-experiment]').length, 25);
  assert.match(tab(page.mount, 'To decide').textContent, /100/);
  assert.match(page.mount.querySelector('.p-foot').textContent, /1–25 of 100/);
  press(page.mount, 'Next ›');
  await sleep(10);
  assert.ok(row(page.mount, 'e025'));
  assert.match(page.dom.window.location.hash, /page=1/);
  // a tag narrows the list, and the filter lives in the link
  const chip = [...page.mount.querySelectorAll('button.p-chip')].find((b) => b.textContent.startsWith('pricing'));
  chip.click();
  await sleep(10);
  assert.match(page.dom.window.location.hash, /tag=pricing/);
  assert.match(page.mount.querySelector('.p-foot').textContent, /of 50/);
  assert.equal(row(page.mount, 'e000'), null);
});

test('the §4 markers ride the verdict chip', async () => {
  const page = boot({
    routes: {
      'GET /projects/demo/board': makeDashboardPayload({
        project: 'demo',
        experiments: ['srm', 'thin', 'early'].map((n) => makeBootEntry(n, { horizon_ts: Date.now() + 5 * 86400000 })),
      }),
      'GET /projects/demo/experiments/srm/row': makeRow('srm', { srm_flag: true, srm_pvalue: 0.0001 }),
      'GET /projects/demo/experiments/thin/row': makeRow('thin', { verdict: 'INCONCLUSIVE', insufficient: true }),
      'GET /projects/demo/experiments/early/row': makeRow('early', { verdict: 'INCONCLUSIVE', is_horizon: false }),
    },
    expect: 'srm',
  });
  await until(() => ['srm', 'thin', 'early'].every((n) => row(page.mount, n) && !row(page.mount, n).textContent.includes('Loading…')), 3000);
  assert.ok(row(page.mount, 'srm').querySelector('.abk-srm-fail'));
  assert.match(row(page.mount, 'srm').textContent, /split is off/);
  assert.ok(row(page.mount, 'thin').querySelector('.abk-insufficient'));
  assert.ok(row(page.mount, 'early').querySelector('.abk-prehorizon'));
  assert.match(tab(page.mount, 'Need a fix').textContent, /1/);
});

test('the experiment page: verdict first, tabs below, Update now posts a run with the CSRF header', async () => {
  const page = await booted({
    routes: {
      ...EXPERIMENT_ROUTES,
      'POST /projects/demo/experiments/exp/run': { job_id: 'j1' },
      'GET /projects/demo/jobs/j1/log': makeJobSnapshot({ id: 'j1', status: 'done', lines: ['ok'], next_offset: 1 }),
    },
  });
  await navigate(page, '#/e/exp');
  await until(() => page.mount.querySelector('.p-verdict-word'));
  assert.match(page.mount.querySelector('.p-verdict-word').textContent, /Ship treatment/);
  assert.deepEqual(
    [...page.mount.querySelectorAll('[role="tab"]')].map((t) => t.textContent.trim().replace(/\d+$/, '')),
    ['Results', 'Checks', 'Setup', 'History'],
  );
  await until(() => page.mount.querySelector('.p-res-row'));
  press(page.mount, 'Update now');
  await until(() => posts(page.calls).length === 1);
  const post = posts(page.calls)[0];
  assert.equal(post.key, 'POST /projects/demo/experiments/exp/run');
  assert.equal(post.headers['X-Abk-Request'], '1');
  assert.equal(post.headers['Content-Type'], 'application/json');
  // the job strip's own status word (the header also says a past experiment "finished")
  await until(() => page.mount.querySelector('.p-job-status')?.textContent === 'finished');
});

test('Results lists every metric at once, says how each is corrected, and opens one in place', async () => {
  const page = await booted({ routes: EXPERIMENT_ROUTES });
  await navigate(page, '#/e/exp');
  await until(() => page.mount.querySelectorAll('.p-res-row').length === 3);
  const rows = [...page.mount.querySelectorAll('.p-res-row')];
  assert.deepEqual(rows.map((r) => r.dataset.metric), ['revenue', 'refunds', 'sessions']);
  const groups = [...page.mount.querySelectorAll('.p-res-group-title')].map((g) => g.textContent);
  assert.deepEqual(groups, ['Main metric', 'Safety metrics', 'Other metrics']);
  // each metric says its own result and the level it is judged at
  assert.match(rows[0].textContent, /Better/);
  assert.match(rows[1].textContent, /Got worse/);
  assert.match(rows[2].textContent, /No clear change/);
  assert.match(rows[0].querySelector('.p-res-meta').textContent, /t-test · α 5% · aim ↑$/);
  assert.match(rows[1].querySelector('.p-res-meta').textContent, /aim ↓$/);
  assert.match(rows[1].querySelector('.p-res-meta').textContent, /α 2\.5% · ÷2/);
  // the groups by their config names, and a range bar per metric (no sparkline)
  assert.match(page.mount.querySelector('.p-res-groups').textContent, /2 groups.*control baseline.*treatment new version/);
  assert.equal(page.mount.querySelectorAll('.p-res-row svg.p-rangebar').length, 3);
  assert.equal(page.mount.querySelectorAll('svg.p-spark').length, 0);
  assert.match(rows[0].textContent, /\+6\.0% … \+18%/);
  // one series read only when a metric is opened, and the link names it
  assert.ok(!page.calls.some((c) => c.key.endsWith('/series')));
  rows[1].click();
  await until(() => page.mount.querySelector('.p-res-box svg.p-series'));
  const series = page.calls.filter((c) => c.key.endsWith('/series'));
  assert.deepEqual(series.map((c) => [c.query.metric, c.query.pair]), [['refunds', 'control,treatment']]);
  assert.equal(page.dom.window.location.hash, '#/e/exp/results/refunds');
  assert.match(page.mount.querySelector('.p-res-box').textContent, /2\.5%: 5% divided by 2 \(Bonferroni\)/);
  assert.match(page.mount.querySelector('.p-res-box').textContent, /aims to lower it/);
  // "Changed" hides what did not move
  press(page.mount, 'Changed 2');
  await until(() => page.mount.querySelectorAll('.p-res-row').length === 2);
  assert.ok(!page.mount.querySelector('.p-res-row[data-metric="sessions"]'));
});

test('the chart and the peeking column speak the experiment\u2019s own cadence, not "day"', async () => {
  // no cadence in the reply (an older server) keeps "day"; 1h says hour; a schedule says look
  for (const [cadence, title, noun] of [
    [undefined, /^Day by day: /, 'day'],
    [[{ every_seconds: 3600, until_seconds: null }], /^Hour by hour: /, 'hour'],
    [[{ every_seconds: 21600, until_seconds: 259200 }, { every_seconds: 86400, until_seconds: null }], /^Look by look: /, 'look'],
  ]) {
    const decl = cadence === undefined ? DECL : { ...DECL, cadence };
    const page = await booted({ routes: { ...EXPERIMENT_ROUTES, 'GET /projects/demo/experiments/exp': decl } });
    await navigate(page, '#/e/exp');
    await until(() => page.mount.querySelectorAll('.p-res-row').length === 3);
    assert.doesNotMatch(page.mount.querySelector('.p-sub').textContent, /day-by-day/);
    page.mount.querySelectorAll('.p-res-row')[0].click();
    await until(() => page.mount.querySelector('.p-res-box svg.p-series'));
    const box = page.mount.querySelector('.p-res-box');
    assert.match(box.querySelector('.p-res-h3').textContent, title);
    assert.match(box.textContent, new RegExp(`all data up to that ${noun}\\.`));
  }
});

test('an hourly test two days long: hours of progress, and every look carries its time', async () => {
  const HOUR = 3600000;
  const start = Date.now() - 4.5 * HOUR;
  const board = makeDashboardPayload({ project: 'demo', experiments: [makeBootEntry('exp', { start_ts: start, horizon_ts: start + 36 * HOUR })] });
  const cadence = [{ every_seconds: 3600, until_seconds: 86400 }, { every_seconds: 21600, until_seconds: null }];
  const points = [1, 2].map((n) => ({ ...SERIES.points[0], value_1: 1, value_2: 1.1, end_ts: new Date(start + n * HOUR).toISOString() }));
  const page = await booted({
    routes: {
      ...EXPERIMENT_ROUTES,
      'GET /projects/demo/board': board,
      'GET /projects/demo/experiments/exp': { ...DECL, cadence },
      'GET /projects/demo/experiments/exp/series': { ...SERIES, points },
    },
  });
  assert.match(row(page.mount, 'exp').textContent, /hour 5 of 36/);
  await navigate(page, '#/e/exp');
  await until(() => page.mount.querySelectorAll('.p-res-row').length === 3);
  page.mount.querySelectorAll('.p-res-row')[0].click();
  await until(() => page.mount.querySelector('.p-res-box .p-looks'));
  const box = page.mount.querySelector('.p-res-box');
  const upTo = [...box.querySelectorAll('.p-looks tbody tr')].map((tr) => tr.cells[0].textContent);
  assert.equal(upTo.length, 2);
  for (const cell of upTo) assert.match(cell, / \d\d:\d\d$/);
  assert.notEqual(upTo[0], upTo[1]);
  // every chart in the box, not only the first one
  const charts = [...box.querySelectorAll('svg.p-series')];
  assert.ok(charts.length > 1);
  for (const svg of charts) assert.match(svg.textContent, /\d\d:\d\d.*\d\d:\d\d/);
  assert.doesNotMatch(box.textContent, /up to that day/);
  press(page.mount, 'Setup');
  await until(() => /every hour until 1 day in, then every 6 hours/.test(page.mount.textContent));
});

test('a metric with no declared good way says higher or lower — in the table, the headline and the metric page', async () => {
  // the default `increase` decided WIN for revenue, but the config never said a rise is good
  const unset = { ...RESULTS, comparisons: RESULTS.comparisons.map((c) => ({ ...c, direction_declared: c.metric !== 'revenue' })) };
  const board = makeDashboardPayload({
    project: 'demo',
    experiments: [makeBootEntry('exp', { comparisons: [
      { metric: 'revenue', is_main_metric: true, desired_direction: 'increase', direction_declared: false },
      { metric: 'refunds', is_main_metric: false, desired_direction: 'decrease', direction_declared: true },
    ] })],
  });
  const page = await booted({ routes: { ...EXPERIMENT_ROUTES, 'GET /projects/demo/board': board, 'GET /projects/demo/experiments/exp/results': unset } });
  // the list's headline names the direction, not a ship decision
  assert.match(row(page.mount).textContent, /treatment is higher/);
  assert.doesNotMatch(row(page.mount).textContent, /Ship treatment/);
  await navigate(page, '#/e/exp');
  await until(() => page.mount.querySelectorAll('.p-res-row').length === 3);
  assert.match(page.mount.querySelector('.p-verdict-text').textContent, /Which way is good is not set for revenue/);
  const rows = [...page.mount.querySelectorAll('.p-res-row')];
  assert.match(rows[0].textContent, /Higher/);
  assert.doesNotMatch(rows[0].textContent, /Better/);
  assert.match(rows[0].querySelector('.p-res-meta').textContent, /no aim set$/);
  assert.ok(rows[0].querySelector('.p-res-dir-unset'));
  // a declared safety metric is still judged, and the unoriented move still counts as a change
  assert.match(rows[1].textContent, /Got worse/);
  press(page.mount, 'Changed 2');
  await until(() => page.mount.querySelectorAll('.p-res-row').length === 2);
  assert.ok(page.mount.querySelector('.p-res-row[data-metric="revenue"]'));
});

test('Results with several new versions: a line per version, or one version picked', async () => {
  const both = (c) => ({ ...c, pairs: [c.pairs[0], { ...c.pairs[0], treatment: 'b', effect: -0.05, left_bound: -0.09, right_bound: -0.01, verdict: c.role === 'main' ? 'LOSE' : null }] });
  const three = { ...RESULTS, treatments: ['treatment', 'b'], comparisons: RESULTS.comparisons.map(both) };
  const decl3 = { ...DECL, variants: ['control', 'treatment', 'b'], treatments: ['treatment', 'b'], expected_split: { control: 0.4, treatment: 0.3, b: 0.3 } };
  const page = await booted({ routes: { ...EXPERIMENT_ROUTES, 'GET /projects/demo/experiments/exp': decl3, 'GET /projects/demo/experiments/exp/results': three } });
  await navigate(page, '#/e/exp');
  await until(() => page.mount.querySelectorAll('.p-res-row').length === 6);
  assert.match(page.mount.textContent, /3 groups: control \(baseline\), treatment, b/);
  const revenue = [...page.mount.querySelectorAll('.p-res-row[data-metric="revenue"]')];
  assert.deepEqual(revenue.map((r) => r.dataset.version), ['treatment', 'b']);
  assert.match(revenue[1].textContent, /Worse/);
  // the strip narrows the table to one version, named by its config name
  press(page.mount, 'b · 30%');
  await until(() => page.mount.querySelectorAll('.p-res-row').length === 3);
  assert.ok([...page.mount.querySelectorAll('.p-res-row')].every((r) => r.dataset.version === 'b'));
});

test('a reader sees no write buttons, and a server without writes offers none', async () => {
  for (const options of [{ role: 'reader' }, { meOverrides: { writes: false } }]) {
    const page = await booted({ ...options, routes: EXPERIMENT_ROUTES });
    assert.ok(!page.mount.textContent.includes('New experiment'));
    await navigate(page, '#/e/exp');
    await until(() => page.mount.querySelector('.p-verdict-word'));
    assert.ok(!buttons(page.mount).includes('Update now'));
    const menu = page.mount.querySelector('.p-menu')?.textContent ?? '';
    for (const write of ['Edit config', 'Release the update lock', 'Clean up', 'Delete']) {
      assert.ok(!menu.includes(write), `${write} offered to ${JSON.stringify(options)}`);
    }
  }
});

test('Release the lock previews, then spends THAT token', async () => {
  const page = await booted({
    routes: {
      ...EXPERIMENT_ROUTES,
      'POST /projects/demo/experiments/exp/unlock/preview': {
        confirm_token: 'tok-1',
        locks: { pipeline: { started_at: '2026-01-15T00:00:00', owner: 'x' } },
        blocking_jobs: [],
      },
      'POST /projects/demo/experiments/exp/unlock': { job_id: 'j2' },
      'GET /projects/demo/jobs/j2/log': makeJobSnapshot({ id: 'j2', status: 'done', next_offset: 0 }),
    },
  });
  await navigate(page, '#/e/exp');
  await until(() => page.mount.querySelector('.p-menu button'));
  page.mount.querySelector('.p-menu button').click();
  await sleep(5);
  press(page.dom.window.document.body, 'Release the update lock');
  await until(() => page.dom.window.document.querySelector('.p-dialog'));
  assert.match(page.dom.window.document.querySelector('.p-dialog').textContent, /pipeline/);
  press(page.dom.window.document.querySelector('.p-dialog'), 'Release lock');
  await until(() => posts(page.calls).length === 2);
  assert.deepEqual(posts(page.calls)[1].body, { confirm_token: 'tok-1' });
});

test('an edit is a proposal against the digest it opened, and is never forced', async () => {
  const page = await booted({
    routes: {
      ...EXPERIMENT_ROUTES,
      'GET /projects/demo/experiments/exp/source': { yaml: 'name: exp\n', digest: 'd-1', editable: true },
      'POST /projects/demo/experiments/exp/change': { applied: true, summary: 'ok', warnings: [] },
    },
  });
  await navigate(page, '#/e/exp/setup');
  await until(() => buttons(page.mount).includes('Edit config'));
  press(page.mount, 'Edit config');
  const dialog = () => page.dom.window.document.querySelector('.p-dialog');
  await until(() => dialog()?.querySelector('textarea')?.value === 'name: exp\n');
  dialog().querySelector('textarea').value = 'name: exp\n# edited\n';
  press(dialog(), 'Save');
  await until(() => posts(page.calls).length === 1);
  assert.deepEqual(posts(page.calls)[0].body, { yaml: 'name: exp\n# edited\n', base_digest: 'd-1' });
  assert.ok(!('force' in posts(page.calls)[0].body));
});

test('Metrics shows one metric across every experiment that measured it', async () => {
  const page = await booted({
    routes: {
      'GET /projects/demo/metrics': {
        metrics: [{ name: 'revenue', type: 'mean', description: 'Revenue per user', tags: [], columns: {}, unit_key: null }],
      },
      'GET /projects/demo/metrics/revenue/history': {
        metric: { name: 'revenue' },
        count: 1,
        note: '',
        experiments: [
          {
            experiment: 'exp', description: null, owner: null, tags: ['growth'], status: 'concluded',
            start: null, horizon: null, control: 'control', role: 'main', desired_direction: 'increase', test_type: 'relative',
            pairs: [{ treatment: 'treatment', end_ts: '2026-01-15T00:00:00', effect: 0.12, left_bound: 0.06, right_bound: 0.18, pvalue: 0.002, reject: true, insufficient_data: false, srm_flag: false, verdict: 'WIN' }],
          },
        ],
      },
    },
  });
  await navigate(page, '#/metrics/revenue');
  await until(() => page.mount.querySelector('.p-content .p-table tbody tr'));
  const line = page.mount.querySelector('.p-content .p-table tbody tr');
  assert.match(line.textContent, /exp/);
  assert.match(line.textContent, /\+12(\.0)?%/);
  assert.equal(line.querySelector('a').getAttribute('href'), '#/e/exp');
});

/** The plan route's reply: one line per metric the page sent, each on its own curve. */
function planReply(call, lineFor) {
  const rows = JSON.parse(call.query.metrics);
  return {
    experiment: call.query.name ?? 'draft',
    power: Number(call.query.power ?? 0.8),
    variants: ['control', 'b', 'c', 'd', 'e'].slice(0, Number(call.query.arms ?? 2)),
    comparisons: rows.map((r) => ({
      metric: r.metric, method: r.method ?? 't-test', role: r.role, alpha: 0.05, refused: null, test_type: 'relative',
      required_n_control: null, required_n_total: null, fits_horizon: null,
      runtime: { days_to_required_n: null, rate_control_per_day: 650 }, baseline: { kind: 'sample', value: 3.2, source: 'history' }, notes: [],
      ...lineFor(r, call),
    })),
    warnings: [],
    draft: { yaml: `name: ${call.query.name ?? 'draft'}\n`, notes: [] },
  };
}
const sent = (call) => JSON.parse(call.query.metrics);
const openSection = (page, id) => page.mount.querySelector(`[data-section="${id}"] .p-pl-sec-head`).click();

test('Plan answers at once; a target moves along the curve without asking; Create sends the targets and the name', async () => {
  const curve = [
    { mde: 0.02, required_n_control: 30000, required_n_total: 60000, days: 50 },
    { mde: 0.05, required_n_control: 6000, required_n_total: 12000, days: 9.2 },
    { mde: 0.1, required_n_control: 1500, required_n_total: 3000, days: 2.5 },
  ];
  const page = await booted({
    routes: {
      'GET /projects/demo/metrics': { metrics: [{ name: 'revenue', type: 'mean', description: null, tags: [], columns: {}, unit_key: 'user_id' }] },
      'GET /projects/demo/plan': (call) => planReply(call, () => ({ curve })),
    },
  });
  await navigate(page, '#/plan');
  await until(() => page.mount.querySelector('.p-big'));
  const plans = () => page.calls.filter((c) => c.key === 'GET /projects/demo/plan');
  assert.equal(plans().length, 1);
  assert.deepEqual(sent(plans()[0]), [{ metric: 'revenue', role: 'main', direction: 'increase' }], 'a target is not sent: the curve answers it');
  assert.equal(plans()[0].query.mde, undefined);
  assert.match(page.mount.querySelector('.p-big').textContent, /^10 days$/);
  assert.match(page.mount.textContent, /Today 3\.2 → 3\.36/);
  page.mount.querySelector('button[aria-label="Bigger change for revenue"]').click();
  assert.match(page.mount.querySelector('.p-big').textContent, /^3 days$/);
  assert.equal(plans().length, 1, 'the stepper reads the curve, it does not re-plan');
  openSection(page, 'when');
  const name = page.mount.querySelector('input[aria-label="Name"]');
  name.value = 'paywall_copy';
  name.dispatchEvent(new page.dom.window.Event('input'));
  press(page.mount.parentElement ?? page.mount, 'Create experiment');
  await until(() => plans().length === 2);
  assert.equal(plans()[1].query.name, 'paywall_copy');
  assert.equal(sent(plans()[1])[0].mde, 0.1, 'Create carries each metric’s target into the YAML');
  await until(() => [...page.dom.window.document.querySelectorAll('textarea')].some((t) => t.value.includes('name: paywall_copy')));
});

test('Plan takes several metrics with roles and methods, names the one that sets the time, and sends how sure', async () => {
  const metrics = [
    { name: 'revenue', type: 'sample', description: null, tags: [], columns: {}, unit_key: 'user_id' },
    { name: 'retention', type: 'fraction', description: null, tags: [], columns: {}, unit_key: 'user_id' },
  ];
  const plan_methods = {
    sample: [{ name: 't-test', sizing: 'exact', default: true }, { name: 'cuped-t-test', sizing: 'exact', default: false }, { name: 'bootstrap', sizing: 'approx', default: false }],
    fraction: [{ name: 'z-test', sizing: 'exact', default: true }],
  };
  const page = await booted({
    routes: {
      'GET /projects/demo/metrics': { metrics, plan_methods, plan_defaults: { alpha: 0.05, correction: 'bonferroni', secondary_correction: 'inherit' } },
      'GET /projects/demo/audiences': { count: 0, problems: [], audiences: [] },
      'GET /projects/demo/plan': (call) =>
        planReply(call, (r) => ({
          ...(r.method === 'bootstrap' ? { method: 'bootstrap', sized_as: 't-test' } : {}),
          curve: [
            { mde: 0.05, required_n_control: r.metric === 'retention' ? 20000 : 6000, required_n_total: 1, days: r.metric === 'retention' ? 30 : 9.2 },
            { mde: 0.1, required_n_control: 1500, required_n_total: 1, days: r.metric === 'retention' ? 8 : 2.5 },
          ],
        })),
    },
  });
  await navigate(page, '#/plan?metric=revenue');
  await until(() => page.mount.querySelector('.p-big'));
  const plans = () => page.calls.filter((c) => c.key === 'GET /projects/demo/plan');
  press(page.mount, 'Add a metric');
  await until(() => plans().length === 2);
  assert.deepEqual(sent(plans()[1]).map((r) => [r.metric, r.role]), [['revenue', 'main'], ['retention', 'secondary']]);
  await until(() => page.mount.querySelector('.p-big').textContent === '30 days');
  assert.match(page.mount.textContent, /Set by retention — it needs the most users of all the metrics/);
  assert.equal(page.mount.querySelector('.p-pl-table tr[data-binding="true"] td').textContent.startsWith('retention'), true);
  assert.equal(page.mount.querySelectorAll('.p-plan-chart polyline').length, 2, 'one curve per metric');
  // the second metric becomes a safety metric; the first stays main
  const cards = () => [...page.mount.querySelectorAll('.p-pl-metric')];
  [...cards()[1].querySelectorAll('.p-seg button')].find((b) => b.textContent === 'Must not hurt').click();
  await until(() => plans().length === 3);
  assert.deepEqual(sent(plans()[2]).map((r) => r.role), ['main', 'guardrail']);
  // a bootstrap method is offered as sized ≈ and comes back marked
  cards()[0].querySelector('.p-drop-btn').click();
  const boot = [...page.mount.querySelectorAll('.p-drop-opt')].find((o) => o.textContent.startsWith('bootstrap'));
  assert.match(boot.textContent, /sized ≈ as t-test/);
  boot.click();
  await until(() => plans().length === 4);
  assert.equal(sent(plans()[3])[0].method, 'bootstrap');
  await until(() => page.mount.textContent.includes('≈ bootstrap has no power formula'));
  // how sure: the correction and "only main and safety" reach the draft
  openSection(page, 'sure');
  [...page.mount.querySelectorAll('.p-seg button')].find((b) => b.textContent === 'Holm').click();
  [...page.mount.querySelectorAll('.p-seg button')].find((b) => b.textContent === 'Main + safety only').click();
  [...page.mount.querySelectorAll('.p-seg button')].find((b) => b.textContent === '90%').click();
  await until(() => plans().some((c) => c.query.secondary_correction === 'none'));
  const last = plans().at(-1);
  assert.equal(last.query.correction, 'holm');
  assert.equal(last.query.power, '0.9');
  // the binding metric's tip is one click to a shorter test, with no request
  const before = plans().length;
  const tipBtn = [...page.mount.querySelectorAll('.p-plan-tips button')].find((b) => b.textContent.startsWith('Catch 10% on retention'));
  // retention drops to 8 days, so revenue (9.2) sets the time now
  assert.match(tipBtn.textContent, /→ 10 days$/);
  tipBtn.click();
  assert.match(page.mount.querySelector('.p-big').textContent, /^10 days$/);
  assert.match(page.mount.textContent, /Set by revenue/);
  await new Promise((r) => setTimeout(r, 450));
  assert.equal(plans().length, before);
});

test('Plan over the server’s plans-per-minute cap keeps the answer and says it will retry', async () => {
  let calls = 0;
  const page = await booted({
    routes: {
      'GET /projects/demo/metrics': { metrics: [{ name: 'revenue', type: 'mean', description: null, tags: [], columns: {}, unit_key: 'user_id' }] },
      'GET /projects/demo/plan': (call) => (++calls === 1 ? planReply(call, () => ({ curve: [{ mde: 0.05, required_n_control: 6000, required_n_total: 12000, days: 9.2 }] })) : { __status: 429, error: 'plan_draft: the warehouse budget for anonymous callers is spent' }),
    },
  });
  await navigate(page, '#/plan');
  await until(() => page.mount.querySelector('.p-big'));
  openSection(page, 'sure');
  [...page.mount.querySelectorAll('.p-seg button')].find((b) => b.textContent === '90%').click();
  await until(() => page.mount.textContent.includes('allows only a few plans a minute'));
  assert.equal(page.mount.querySelector('.p-big').textContent, '10 days', 'the last answer stays');
  assert.ok(!page.mount.textContent.includes('warehouse budget for anonymous'), 'the raw refusal is not shown');
});

test('Plan asks whose numbers, how many people come and how many see it', async () => {
  const page = await booted({
    routes: {
      'GET /projects/demo/metrics': { metrics: [{ name: 'revenue', type: 'mean', description: null, tags: [], columns: {}, unit_key: 'user_id' }] },
      'GET /projects/demo/audiences': { count: 1, problems: [], audiences: [{ name: 'paywall_viewers', description: 'Saw the paywall', owner: null, tags: [], used_by: [] }] },
      'GET /projects/demo/plan': (call) => planReply(call, () => ({ baseline: { kind: 'sample', value: 3.2, source: call.query.audience ? `audience ${call.query.audience}` : 'history' }, curve: [{ mde: 0.05, required_n_control: 6000, required_n_total: 12000, days: 9.2 }] })),
    },
  });
  await navigate(page, '#/plan?audience=paywall_viewers');
  await until(() => page.mount.querySelector('.p-big'));
  const plans = () => page.calls.filter((c) => c.key === 'GET /projects/demo/plan');
  assert.equal(plans()[0].query.audience, 'paywall_viewers');
  assert.equal(plans()[0].query.share, undefined, 'everyone who comes sees it by default');
  assert.match(page.mount.querySelector('[data-section="who"] .p-pl-sec-sum').textContent, /^Saw the paywall · as in history$/);
  openSection(page, 'who');
  assert.equal(page.mount.querySelector('.p-aud-rough'), null);
  const share = page.mount.querySelector('input[aria-label^="Share who will see"]');
  share.focus();
  share.value = '30';
  share.dispatchEvent(new page.dom.window.Event('input'));
  await until(() => plans().length === 2);
  assert.equal(plans()[1].query.share, '0.3', 'a share scales whatever traffic the plan stands on');
  await new Promise((r) => setTimeout(r, 50));
  assert.equal(page.dom.window.document.activeElement, share, 'a reply does not steal the field being typed in');
  const everyone = [...page.mount.querySelectorAll('.p-aud-opt')].find((b) => b.textContent.includes('All users of the metric'));
  everyone.click();
  await until(() => plans().length === 3);
  assert.equal(plans()[2].query.audience, undefined);
  assert.equal(plans()[2].query.share, '0.3');
  assert.match(page.mount.querySelector('.p-aud-rough').textContent, /Rough estimate/);
  // let the debounce window pass: one pick is one plan, never a second
  await new Promise((resolve) => setTimeout(resolve, 500));
  assert.equal(plans().length, 3);
});

test('Plan takes a forecast and another period, and says when the people are not enough', async () => {
  const reply = (call) => {
    const batch = call.query.total !== undefined;
    return planReply(call, () => ({
      people_needed: batch ? 30000 : null,
      runtime: { days_to_required_n: batch ? 'inf' : 9.2, rate_control_per_day: 650, inflow: batch ? { cumulative_control: [], tail_rate_control: 0, supply: 20000, source: 'forecast' } : null },
      curve: [
        { mde: 0.05, required_n_control: 6000, required_n_total: 12000, days: batch ? 'inf' : 9.2, people_needed: batch ? 30000 : undefined },
        { mde: 0.08, required_n_control: 2400, required_n_total: 4800, days: 4, people_needed: batch ? 12000 : undefined },
      ],
    }));
  };
  const page = await booted({
    routes: {
      'GET /projects/demo/metrics': { metrics: [{ name: 'revenue', type: 'mean', description: null, tags: [], columns: {}, unit_key: 'user_id' }] },
      'GET /projects/demo/audiences': { count: 0, problems: [], audiences: [] },
      'GET /projects/demo/plan': reply,
    },
  });
  await navigate(page, '#/plan');
  await until(() => page.mount.querySelector('.p-big'));
  const plans = () => page.calls.filter((c) => c.key === 'GET /projects/demo/plan');
  const pressed = (label) => [...page.mount.querySelectorAll('.p-seg button')].find((b) => b.textContent === label);
  openSection(page, 'who');
  pressed('Another period').click();
  await until(() => plans().some((c) => c.query.until));
  assert.match(plans().at(-1).query.until, /^\d{4}-\d{2}-\d{2}$/);
  pressed('Forecast').click();
  const total = page.mount.querySelector('input[aria-label="users in total"]');
  assert.ok(total, 'a forecast asks how many people in total');
  total.value = '20000';
  total.dispatchEvent(new page.dom.window.Event('input'));
  await until(() => plans().some((c) => c.query.total === '20000'));
  const asked = plans().find((c) => c.query.total === '20000');
  assert.equal(asked.query.over, '7');
  assert.equal(asked.query.traffic, undefined);
  await until(() => page.mount.textContent.includes('Not enough'));
  assert.match(page.mount.textContent, /revenue needs 30,000 users to enter; the forecast brings 20,000\. About 10,000 more are needed/);
  const bring = [...page.mount.querySelectorAll('.p-plan-tips button')].find((b) => b.textContent.startsWith('Bring'));
  assert.equal(bring.textContent, 'Bring 30,000 instead');
  const bigger = [...page.mount.querySelectorAll('.p-plan-tips button')].find((b) => b.textContent.startsWith('Catch'));
  assert.equal(bigger.textContent, 'Catch 8% → enough');
  bigger.click();
  await until(() => page.mount.querySelector('.p-big').textContent === '4 days');
});

test('Audiences: the library, a day-by-day inflow, and a way into Plan', async () => {
  const page = await booted({
    routes: {
      'GET /projects/demo/audiences': { count: 1, problems: [], audiences: [{ name: 'paywall_viewers', description: 'Saw the paywall', owner: 'growth', tags: ['paywall'], used_by: ['exp'] }] },
      'GET /projects/demo/audiences/paywall_viewers/inflow': {
        audience: 'paywall_viewers', timezone: 'UTC', start_day: '2026-01-01', end_day: '2026-01-03', units: 1300, new_per_day: 150,
        days: [{ day: '2026-01-01', new: 1000, cumulative: 1000 }, { day: '2026-01-02', new: 150, cumulative: 1150 }, { day: '2026-01-03', new: 150, cumulative: 1300 }], note: '',
      },
    },
  });
  await navigate(page, '#/audiences/paywall_viewers');
  await until(() => page.mount.textContent.includes('~150'));
  assert.match(page.mount.textContent, /1,300/);
  assert.equal(page.mount.querySelectorAll('svg[aria-label="People entering the audience each day"] rect').length, 3);
  const plan = [...page.mount.querySelectorAll('a')].find((a) => a.textContent === 'Plan on this audience');
  assert.equal(plan.getAttribute('href'), '#/plan?audience=paywall_viewers');
  // Audiences sit under Metrics: the nav marks Metrics
  assert.equal(page.mount.querySelector('.p-nav a[aria-current="page"]').textContent, 'Metrics');
});

test('Activity renders server text as text', async () => {
  const page = await booted({
    routes: {
      'GET /projects/demo/jobs': { jobs: [] },
      'GET /projects/demo/audit': {
        events: [{ at: '2026-01-15T10:00:00', actor: '<b>x</b>', action: 'unlock', target: 'exp', outcome: 'error', error: '<img src=x onerror=alert(1)>' }],
      },
    },
  });
  await navigate(page, '#/activity');
  await until(() => page.mount.textContent.includes('Lock released'));
  assert.equal(page.mount.querySelector('main img'), null);
  assert.match(page.mount.textContent, /<img src=x onerror=alert\(1\)>/);
});

test('a ?project= picks the project; an unknown one says so', async () => {
  const picked = await booted({ projects: ['demo', 'other'], url: `${ORIGIN}/?project=other`, expect: 'o1' });
  assert.equal(picked.mount.querySelector('.p-project-drop .p-drop-value').textContent, 'other');
  const unknown = await booted({ projects: ['demo'], url: `${ORIGIN}/?project=nope` });
  assert.match(unknown.mount.querySelector('.p-notice').textContent, /no project named “nope”/);
});

test('the theme toggle flips the page and remembers it', async () => {
  const page = await booted();
  const html = page.dom.window.document.documentElement;
  const before = html.getAttribute('data-theme') === 'dark' ? 'dark' : 'light';
  page.mount.querySelector('button[aria-label="Switch between light and dark"]').click();
  const after = html.getAttribute('data-theme');
  assert.notEqual(after, before);
  assert.equal(page.dom.window.localStorage.getItem('abk-theme'), after);
});

test('Pull configs refreshes the checkout, then re-reads the board', async () => {
  const page = await booted({
    meOverrides: { checkout_refresh: true },
    routes: { 'POST /projects/demo/refresh': { moved: true, warnings: {}, reload_failed: ['demo'] } },
  });
  const boards = () => page.calls.filter((c) => c.key === 'GET /projects/demo/board').length;
  const before = boards();
  press(page.mount, 'Pull configs');
  await until(() => boards() > before);
  assert.equal(posts(page.calls)[0].key, 'POST /projects/demo/refresh');
  // a pulled YAML that does not load is said out loud
  await until(() => page.dom.window.document.querySelector('.p-toasts')?.textContent.includes('does not load'));
});

test('a job on a dead replica blocks Unlock until it is abandoned, by a second press', async () => {
  const brief = { job_id: 'dead1', kind: 'run', experiment: 'exp', actor: 'ana', replica: 'r2', started_at: null };
  const page = await booted({
    routes: {
      ...EXPERIMENT_ROUTES,
      'POST /projects/demo/experiments/exp/unlock/preview': (call) =>
        call.body.abandon_jobs
          ? { confirm_token: 'tok-2', locks: {}, blocking_jobs: [], abandon_jobs: ['dead1'] }
          : { confirm_token: 'tok-1', locks: {}, blocking_jobs: [brief], abandon_jobs: [] },
      'POST /projects/demo/experiments/exp/unlock': { job_id: 'j3' },
      'GET /projects/demo/jobs/j3/log': makeJobSnapshot({ id: 'j3', status: 'done', next_offset: 0 }),
    },
  });
  await navigate(page, '#/e/exp');
  await until(() => page.mount.querySelector('.p-menu button'));
  page.mount.querySelector('.p-menu button').click();
  press(page.dom.window.document.body, 'Release the update lock');
  const dialog = () => page.dom.window.document.querySelector('.p-dialog');
  await until(() => dialog()?.textContent.includes('still running'));
  assert.match(dialog().textContent, /on r2/);
  press(dialog(), 'Abandon it and continue');
  await until(() => posts(page.calls).length === 2);
  assert.deepEqual(posts(page.calls)[1].body, { abandon_jobs: ['dead1'] });
  await until(() => dialog()?.textContent.includes('Release the lock'));
  press(dialog(), 'Release lock');
  await until(() => posts(page.calls).length === 3);
  assert.deepEqual(posts(page.calls)[2].body, { confirm_token: 'tok-2' });
});

test('a forecast is checked after launch, and a maturing metric says so under the run time', async () => {
  const page = await booted({
    routes: {
      ...EXPERIMENT_ROUTES,
      'GET /projects/demo/experiments/exp/traffic': {
        experiment: 'exp',
        check: {
          forecast: { total: 20000, days: 5, note: 'a campaign' },
          share: 0.5,
          status: 'behind',
          words: 'By day 2: 2,800 came of the 4,000 forecast (70%). At this pace the 10,000 people forecast arrive in about 7.1 days instead of 5.',
          day: 2,
          expected: 4000,
          came: 2800,
          ratio: 0.7,
        },
      },
      'GET /projects/demo/metrics': { metrics: [{ name: 'd7', type: 'mean', description: null, tags: [], columns: {}, unit_key: null }] },
      'GET /projects/demo/plan': () => ({
        experiment: 'draft',
        power: 0.8,
        variants: ['control', 'b'],
        comparisons: [{ metric: 'd7', refused: null, test_type: 'relative', required_n_control: 6000, required_n_total: 12000, fits_horizon: true, runtime: { days_to_required_n: 16.2, rate_control_per_day: 650, maturity_days: 7 }, baseline: { kind: 'fraction', value: 0.3, source: 'history' }, notes: [], curve: [{ mde: 0.05, required_n_control: 6000, required_n_total: 12000, days: 16.2 }] }],
        warnings: [],
        draft: { yaml: 'name: draft\n', notes: [] },
      }),
    },
  });
  await navigate(page, '#/e/exp/checks');
  await until(() => page.mount.textContent.includes('Fewer users came than forecast'));
  assert.match(page.mount.textContent, /2,800 came of the 4,000 forecast/);
  assert.equal(page.mount.querySelector('.p-traffic-came').style.width, '70%');
  await navigate(page, '#/plan');
  await until(() => page.mount.querySelector('.p-big'));
  assert.match(page.mount.textContent, /then 7 more days for the last of them to mature/);
  assert.match(page.mount.textContent, /Matures 7 days/);
});

const CAL_CELL = {
  metric: 'revenue', method: 't-test', method_config_id: 'm1', fpr: 0.184, peeking_fpr: 0.24,
  power: null, achieved_mde: 0.041, coverage: null, alpha: 0.05, budget: 0.075, over_budget: true,
  recommended: false, rationale: null, iterations: 2000, injected_effect: null, peeking_fpr_sequential: null,
};

test('the false-alarm check: a metric over budget is named, counted on the tab, and offered a passing method', async () => {
  const page = await booted({
    routes: {
      ...EXPERIMENT_ROUTES,
      'GET /projects/demo/experiments/exp/calibration': {
        experiment: 'exp',
        comparisons: [
          {
            metric: 'revenue', state: 'calibrated', alpha: 0.05, calibrated_alpha: null, fpr: 0.184, peeking_fpr: 0.24,
            peeking_fpr_sequential: null, budget: 0.075, over_budget: true, runs: 1, headline: 'x', method: 't-test',
            method_config_id: 'm1', checked_at: '2026-01-12T10:00:00Z', cell: CAL_CELL,
            alternatives: [{ ...CAL_CELL, method: 'bootstrap', method_config_id: 'm2', fpr: 0.05, over_budget: false, recommended: true, rationale: 'highest power among methods with FPR within budget' }],
          },
        ],
        family: null,
        caveats: [],
      },
      'POST /projects/demo/experiments/exp/validate': { job_id: 'v1' },
      'GET /projects/demo/jobs/v1/log': makeJobSnapshot({ id: 'v1', status: 'done', lines: ['ok'], next_offset: 1 }),
    },
  });
  await navigate(page, '#/e/exp/checks');
  await until(() => page.mount.querySelector('.p-cal-table'));
  const text = page.mount.querySelector('.p-cal').textContent;
  assert.match(text, /0 of 1 metrics can be trusted/);
  assert.match(text, /revenue “found” a difference in 18\.4% of fake tests, where 7\.5% is the limit/);
  assert.match(text, /bootstrap passed the same check on revenue/);
  assert.match(text, /Too many false alarms/);
  assert.match(text, /Other methods checked for revenue/);
  assert.match(text, /Recommended/);
  // power and coverage were not measured (no planted effect): no column for them
  const heads = [...page.mount.querySelectorAll('.p-cal-table th')].map((th) => th.textContent);
  assert.ok(!heads.some((t) => t.startsWith('Catches')) && !heads.some((t) => t.startsWith('Range holds')), heads.join('|'));
  assert.ok(heads.some((t) => t.startsWith('Smallest change it sees')));
  // the over-budget metric counts on the Checks tab's badge
  await until(() => /Checks\s*\d/.test(tab(page.mount, 'Checks').textContent));
  // Check again starts `abk validate` as a job
  press(page.mount, 'Check again');
  await until(() => posts(page.calls).some((p) => p.key === 'POST /projects/demo/experiments/exp/validate'));
  // when the job finishes, the panel reads the check again
  await until(() => page.mount.querySelector('.p-job-status')?.textContent === 'finished');
  await until(() => page.calls.filter((c) => c.key === 'GET /projects/demo/experiments/exp/calibration').length === 2);
  await until(() => page.mount.querySelector('.p-cal-table'));
});

test('the false-alarm check, never run, says what it is and offers to run it', async () => {
  const page = await booted({
    routes: {
      ...EXPERIMENT_ROUTES,
      'GET /projects/demo/experiments/exp/calibration': {
        experiment: 'exp',
        comparisons: [
          {
            metric: 'revenue', state: 'uncalibrated', alpha: 0.05, calibrated_alpha: null, fpr: null, peeking_fpr: null,
            peeking_fpr_sequential: null, budget: 0.075, over_budget: null, runs: 0, headline: '', method: 't-test',
            method_config_id: 'm1', checked_at: null, cell: null, alternatives: [],
          },
        ],
        family: null,
        caveats: [],
      },
    },
  });
  await navigate(page, '#/e/exp/checks');
  await until(() => page.mount.querySelector('.p-cal-empty'));
  assert.match(page.mount.querySelector('.p-cal').textContent, /Not checked yet/);
  assert.ok([...page.mount.querySelectorAll('.p-cal button')].some((b) => b.textContent === 'Run the check'));
  assert.equal(page.mount.querySelector('.p-cal-table'), null);
});

test('nothing that opens is drawn by the browser: no native select, date input or dialog in the web', () => {
  const dir = path.join(here, '..', 'src', 'platform');
  const files = ['main.ts', 'ui.ts', 'pickers.ts', 'metricpick.ts', 'actions.ts', 'charts.ts', ...['experiments', 'experiment', 'metrics', 'plan', 'activity', 'audiences'].map((v) => `views/${v}.ts`)];
  for (const f of files) {
    const src = readFileSync(path.join(dir, f), 'utf8');
    assert.doesNotMatch(src, /h\(\s*'select'/, `${f} builds a native <select>`);
    assert.doesNotMatch(src, /type: '(date|datetime-local|time|month|week|color)'/, `${f} uses a native picker`);
    assert.doesNotMatch(src, /window\.(prompt|confirm|alert)\(/, `${f} opens a browser dialog`);
  }
});

test('the metric picker searches, filters by tag and picks; the calendar picks a day', async () => {
  const metrics = [
    { name: 'revenue', type: 'mean', description: 'Revenue per player', tags: ['money'], columns: {}, unit_key: 'user_id' },
    { name: 'club_retention_d7', type: 'fraction', description: 'Clubs active on day 7', tags: ['club'], columns: {}, unit_key: 'club_id' },
    { name: 'gift_sent', type: 'fraction', description: 'Sent a gift', tags: ['money', 'social'], columns: {}, unit_key: 'user_id' },
  ];
  const reply = () => ({ experiment: 'draft', power: 0.8, variants: ['control', 'b'], comparisons: [{ metric: 'revenue', refused: null, test_type: 'relative', required_n_control: 6000, required_n_total: 12000, fits_horizon: true, runtime: { days_to_required_n: 9.2, rate_control_per_day: 650 }, baseline: { kind: 'sample', value: 3.2, source: 'history' }, notes: [], curve: [{ mde: 0.05, required_n_control: 6000, required_n_total: 12000, days: 9.2 }] }], warnings: [], draft: { yaml: 'name: draft\n', notes: [] } });
  const page = await booted({ routes: { 'GET /projects/demo/metrics': { metrics }, 'GET /projects/demo/audiences': { count: 0, problems: [], audiences: [] }, 'GET /projects/demo/plan': reply } });
  await navigate(page, '#/plan?metric=revenue');
  await until(() => page.mount.querySelector('.p-mpick-btn'));
  assert.equal(page.mount.querySelector('select'), null);
  assert.match(page.mount.querySelector('.p-mpick-btn').textContent, /revenueRevenue per player/);
  page.mount.querySelector('.p-mpick-btn').click();
  const opts = () => [...page.mount.querySelectorAll('.p-mpick-opt')].map((o) => o.dataset.metric);
  assert.equal(opts().length, 3);
  const input = page.mount.querySelector('.p-mpick-pop input');
  input.value = 'club';
  input.dispatchEvent(new page.dom.window.Event('input'));
  assert.deepEqual(opts(), ['club_retention_d7']);
  input.value = '';
  input.dispatchEvent(new page.dom.window.Event('input'));
  [...page.mount.querySelectorAll('.p-mpick-tag')].find((b) => b.textContent.startsWith('social')).click();
  assert.deepEqual(opts(), ['gift_sent']);
  [...page.mount.querySelectorAll('.p-mpick-tag')].find((b) => b.textContent === 'All').click();
  page.mount.querySelector('.p-mpick-opt[data-metric="club_retention_d7"]').click();
  await until(() => page.calls.some((c) => c.key === 'GET /projects/demo/plan' && JSON.parse(c.query.metrics)[0].metric === 'club_retention_d7'));
  // the words follow the metric's unit: a club metric counts clubs, not people
  await until(() => page.mount.querySelector('[data-section="who"] .p-pl-sec-sum').textContent.includes('all clubs of the metric'));
  // the start date is our calendar
  page.mount.querySelector('[data-section="when"] .p-pl-sec-head').click();
  const dateBtn = page.mount.querySelector('.p-date-btn');
  dateBtn.click();
  const days = [...page.mount.querySelectorAll('.p-cal-day:not(.p-cal-out)')];
  const before = page.calls.filter((c) => c.key === 'GET /projects/demo/plan').length;
  days.find((d) => d.textContent === '3').click();
  await until(() => page.calls.filter((c) => c.key === 'GET /projects/demo/plan').length > before);
  assert.match(page.calls.filter((c) => c.key === 'GET /projects/demo/plan').at(-1).query.start, /-03$/);
  assert.ok(page.mount.querySelector('.p-date-pop').hidden, 'the calendar closes on a pick');
  // let the last debounced plan land before the page is torn down
  await new Promise((resolve) => setTimeout(resolve, 600));
});

test('a history read the warehouse refused is named, not called "no data"', async () => {
  const metrics = [{ name: 'room_entered_5', type: 'fraction', description: null, tags: [], columns: {}, unit_key: 'user_id' }];
  const refusal = (reason) => () => ({ __status: 400, error: `no traffic: the history read of 'room_entered_5' failed (${reason}) — pass traffic_per_day` });
  let reply = refusal('the query needs more memory than the warehouse allows this server');
  const page = await booted({
    routes: {
      'GET /projects/demo/metrics': { metrics },
      'GET /projects/demo/audiences': { count: 0, problems: [], audiences: [] },
      'GET /projects/demo/plan': () => reply(),
    },
  });
  await navigate(page, '#/plan?metric=room_entered_5');
  await until(() => page.mount.textContent.includes('Too heavy to read'));
  assert.ok(!page.mount.textContent.includes('No recent traffic found'));
  assert.match(page.mount.textContent, /retried on a 10% and a 1% sample of users/);

  // an unnamed failure is a failure, with the server's words behind a fold
  reply = refusal('ServerException (details withheld by this server)');
  await navigate(page, '#/plan?metric=room_entered_5&days=21');
  await until(() => page.mount.textContent.includes('Could not read the history'));
  assert.ok(!page.mount.textContent.includes('No recent traffic found'));

  // and only an empty window is "no data"
  reply = refusal('the history window returned no rows');
  await navigate(page, '#/plan?metric=room_entered_5&days=14');
  await until(() => page.mount.textContent.includes('No recent traffic found'));
  await new Promise((r) => setTimeout(r, 400));
});

test('a safety metric not proven worse is never called safe unless its range rules harm out', async () => {
  const guard = (extra, pair) => ({
    metric: 'gross', description: null, metric_type: 'sample', role: 'guardrail', desired_direction: 'increase',
    test_type: 'relative', method: 't-test', method_params: {}, min_effect: null, correction: correction(), ...extra,
    pairs: [{ ...LOOK, treatment: 'treatment', pvalue: 0.3, alpha: 0.05, reject: false, significant: false, value_1: 1, value_2: 0.9, verdict: null, mde: null, regressed: false, ...pair }],
  });
  const word = async (comparison) => {
    const routes = { ...EXPERIMENT_ROUTES, 'GET /projects/demo/experiments/exp/results': { ...RESULTS, comparisons: [RESULTS.comparisons[0], comparison] } };
    const page = await booted({ routes });
    await navigate(page, '#/e/exp');
    await until(() => page.mount.querySelectorAll('.p-res-row').length === 2);
    const chip = page.mount.querySelectorAll('.p-res-row')[1].querySelector('.p-verdict');
    return [chip.textContent, chip.className];
  };
  // −8.8% revenue, the range reaching −27%: leaning worse, not "Holds"
  const [lean, leanCls] = await word(guard({}, { effect: -0.088, left_bound: -0.27, right_bound: 0.099 }));
  assert.equal(lean, 'Leaning worse');
  assert.match(leanCls, /p-t-wait/);
  // up, but the range still allows harm and no margin is set: no claim of safety
  assert.equal((await word(guard({}, { effect: 0.02, left_bound: -0.2, right_bound: 0.25 })))[0], 'No harm seen');
  // the worst plausible harm is inside min_effect: now it holds
  assert.equal((await word(guard({ min_effect: 0.05 }, { effect: 0.01, left_bound: -0.03, right_bound: 0.05 })))[0], 'Holds');
  // a decrease-is-good metric reads its harm off the upper end
  assert.equal((await word(guard({ desired_direction: 'decrease', min_effect: 0.05 }, { effect: 0.01, left_bound: -0.04, right_bound: 0.08 })))[0], 'Leaning worse');
});

test('a saved report boots from its baked replies: no network, no writes, no way out', async () => {
  const dom = new JSDOM('<!doctype html><html><head></head><body><div id="m"></div></body></html>', {
    runScripts: 'outside-only',
    pretendToBeVisual: true,
    url: 'http://localhost/exp-report.html#/plan',
  });
  open.push(dom);
  dom.window.scrollTo = () => {};
  dom.window.HTMLElement.prototype.scrollIntoView = () => {};
  const fetched = [];
  dom.window.fetch = (input) => {
    fetched.push(String(input));
    return Promise.reject(new Error('a saved report must not fetch'));
  };
  const E = '/projects/demo/experiments/exp';
  const board = makeDashboardPayload({ project: 'demo', experiments: [makeBootEntry('exp')] });
  const series = {
    ...SERIES,
    points: SERIES.points.map((p, i) => ({ ...p, value_1: 10 + i, value_2: 11 + i, mde: 0.06 - i * 0.01, alpha: 0.05 })),
  };
  const results = {
    ...RESULTS,
    comparisons: RESULTS.comparisons.map((c, i) => (i === 0 ? { ...c, pairs: [{ ...c.pairs[0], warnings: ['covariate correlation is weak (0.02)'] }] } : c)),
  };
  const replies = {
    '/me': { identity: null, roles: [], writes: false, config_writes: null, checkout_refresh: false },
    '/projects': { abkit_version: 'x', count: 1, default_project: 'demo', projects: [{ name: 'demo', experiments: 1, metrics: 3 }] },
    '/projects/demo/board': board,
    [`${E}/row?window=${board.initial_window}`]: makeRow('exp'),
    [E]: DECL,
    [`${E}/results`]: results,
    [`${E}/calibration`]: { __abk_error__: 'could not be read when this report was saved (RuntimeError)', status: 500 },
    [`${E}/traffic`]: { checked: false },
  };
  for (const c of RESULTS.comparisons) {
    replies[`${E}/series?limit=500&metric=${c.metric}&pair=control%2Ctreatment`] = series;
  }
  dom.window.eval(BUNDLE);
  const mount = dom.window.document.getElementById('m');
  dom.window.__ABK_PLATFORM__.boot(
    { version: 'x', api: '', snapshot: { version: 'x', project: 'demo', experiment: 'exp', generated_at: '2026-01-16T09:00:00Z', replies }, fonts: {} },
    mount,
  );
  // it opens on its experiment whatever the hash said, and stays there
  await until(() => mount.querySelectorAll('.p-res-row').length === 3, 3000);
  assert.match(dom.window.location.hash, /^#\/e\/exp/);
  assert.match(mount.querySelector('.p-header').textContent, /Saved report/);
  assert.equal(mount.querySelector('.p-dock'), null);
  assert.deepEqual([...mount.querySelectorAll('[role="tab"]')].map((t) => t.textContent.trim().replace(/\d+$/, '')), ['Results', 'Checks', 'Setup']);
  // nothing here changes anything or leads anywhere else
  assert.ok(!buttons(mount).some((b) => /Update now|Download report/.test(b)), buttons(mount).join(', '));
  assert.equal(mount.querySelectorAll('a[href^="#/metrics"], a[href="#/"]').length, 0);
  // an opened metric reads its baked series, and carries what only the old report had
  mount.querySelector('.p-res-row').click();
  await until(() => mount.querySelector('.p-res-box svg.p-series'), 3000);
  const box = mount.querySelector('.p-res-box');
  assert.match(box.textContent, /More over time/);
  assert.match(box.textContent, /Every look · 2 rows/);
  assert.equal(box.querySelectorAll('.p-looks tbody tr').length, 2);
  assert.match(box.textContent, /Notes from the method.*covariate correlation is weak/s);
  assert.equal(box.querySelectorAll('.p-mini').length, 4, 'values, smallest visible change, p-value, group sizes');
  // a section that failed when the report was saved shows its own error, nothing more
  tab(mount, 'Checks').click();
  await until(() => /RuntimeError/.test(mount.textContent), 3000);
  assert.deepEqual(fetched, []);
});
