// @ts-nocheck — assertion-style test code; the fixtures are the dashboard's.
// jsdom smoke test for the committed PLATFORM bundle (m17 APP-8).
//
// Loads abkit/serve/assets/platform.js (the COMMITTED artifact) into jsdom,
// boots it against a fake /api/v1, and pins what the hosted door changes about
// the dashboard renderer: the boot sequence (me → projects → board), buttons
// gated by role, every write carrying the CSRF header and a JSON body, Unlock
// and Clean as two steps that SPEND the preview's token, an edit as a
// proposal with its base digest, a delete refused when the file moved between
// opening and previewing, and that nothing can be forced. The localhost
// dashboard's own suite (smoke-dashboard.mjs) pins that door unchanged.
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
    if (typeof reply === 'function') reply = reply(calls[calls.length - 1]);
    const status = reply?.__status ?? (reply === undefined ? 404 : 200);
    const json = reply === undefined ? { error: `no fake for ${key}` } : reply;
    return new Promise((resolve) =>
      setTimeout(
        () =>
          resolve({
            ok: status < 300,
            status,
            json: () => Promise.resolve(json),
            text: () => Promise.resolve(JSON.stringify(json)),
          }),
        3,
      ),
    );
  };
  dom.window.eval(BUNDLE);
  const mount = dom.window.document.getElementById('m');
  dom.window.__ABK_PLATFORM__.boot({ version: '0.10.x', api: API }, mount);
  return { dom, mount, calls, opened };
}

const buttons = (scope) => [...scope.querySelectorAll('button')].map((b) => b.textContent);
const press = (scope, text) => {
  const b = [...scope.querySelectorAll('button')].find((x) => x.textContent === text);
  if (!b) throw new Error(`no button ${text}: ${buttons(scope).join(', ')}`);
  b.click();
};
const row = (mount, name = 'exp') => mount.querySelector(`[data-abk-experiment="${name}"]`);
const posts = (calls) => calls.filter((c) => c.key.startsWith('POST '));

async function booted(options) {
  const page = boot(options);
  await until(() => row(page.mount, options?.expect ?? 'exp') !== null);
  return page;
}

async function expand(mount, name = 'exp') {
  row(mount, name).querySelector('.abk-disclose').click();
  await sleep(5);
}

test('bundle exposes the platform global', async () => {
  const { dom, mount } = boot();
  assert.equal(typeof dom.window.__ABK_PLATFORM__.boot, 'function');
  await until(() => row(mount) !== null); // let the boot finish before the window closes
});

test('boot asks who, which projects, then the board — and paints the row', async () => {
  const { mount, calls } = await booted();
  assert.deepEqual(calls.slice(0, 3).map((c) => c.key).sort(), [
    'GET /me',
    'GET /projects',
    'GET /projects/demo/board',
  ]);
  await until(() => row(mount).querySelector('.abk-chip').textContent !== 'pending');
  assert.equal(mount.querySelector('.abk-title').textContent, 'abkit · demo');
  assert.match(mount.textContent, /admin@x\.io · analyst, operator, admin/);
  const fill = calls.find((c) => c.key === 'GET /projects/demo/experiments/exp/row');
  assert.ok(fill && fill.query.window, 'a row fill names its window');
});

test('the platform never offers Explore, a forced save, or the localhost token warning', async () => {
  const { mount } = await booted();
  assert.ok(!buttons(mount).includes('Explore'));
  assert.ok(!mount.textContent.includes('?token='));
});

for (const [role, expected] of [
  ['reader', { Run: false, Unlock: false, 'Clean…': false, 'Edit YAML': false, 'New experiment': false, Audit: false, 'Delete…': false, 'Pull configs': false }],
  ['analyst', { Run: true, Unlock: false, 'Clean…': false, 'Edit YAML': true, 'New experiment': true, Audit: true, 'Delete…': false, 'Pull configs': true }],
  ['operator', { Run: true, Unlock: true, 'Clean…': false, 'Edit YAML': true, 'New experiment': true, Audit: true, 'Delete…': false, 'Pull configs': true }],
  ['admin', { Run: true, Unlock: true, 'Clean…': true, 'Edit YAML': true, 'New experiment': true, Audit: true, 'Delete…': true, 'Pull configs': true }],
]) {
  test(`a ${role} sees the buttons their role can use`, async () => {
    const { mount } = await booted({ role });
    await expand(mount);
    for (const [label, shown] of Object.entries(expected)) {
      assert.equal(buttons(mount).includes(label), shown, `${role}: ${label}`);
    }
  });
}

test('without --enable-writes the page is read only, and polls no jobs', async () => {
  const { mount, calls } = await booted({ meOverrides: { writes: false, config_writes: null, checkout_refresh: false } });
  await expand(mount);
  for (const label of ['Run', 'Unlock', 'Clean…', 'Edit YAML', 'New experiment', 'Pull configs', 'Audit']) {
    assert.ok(!buttons(mount).includes(label), label);
  }
  assert.equal(mount.querySelector('.abk-chip-job'), null);
  await sleep(30);
  assert.ok(!calls.some((c) => c.key.includes('/jobs')));
});

test('an anonymous caller on a writing server is told the page only reads', async () => {
  const { mount } = await booted({ role: 'anonymous' });
  assert.match(mount.querySelector('.abk-warning').textContent, /sent no identity/);
});

test('every write carries the CSRF header and a JSON body', async () => {
  const { mount, calls } = await booted({
    routes: { 'POST /projects/demo/experiments/exp/run': { job_id: 'j1' }, 'GET /projects/demo/jobs/j1/log': makeJobSnapshot({ id: 'j1', status: 'done' }) },
  });
  press(row(mount), 'Run');
  await until(() => posts(calls).length === 1);
  const [run] = posts(calls);
  assert.equal(run.key, 'POST /projects/demo/experiments/exp/run');
  assert.equal(run.headers['X-Abk-Request'], '1');
  assert.equal(run.headers['Content-Type'], 'application/json');
  assert.deepEqual(run.body, {});
  assert.equal(run.credentials, 'same-origin');
  await expand(mount);
  press(row(mount), 'Run revenue');
  await until(() => posts(calls).length === 2);
  assert.deepEqual(posts(calls)[1].body, { metric: 'revenue' });
});

test('Unlock previews, shows who holds the lock, and spends THAT token', async () => {
  const { mount, calls } = await booted({
    role: 'operator',
    routes: {
      'POST /projects/demo/experiments/exp/unlock/preview': {
        experiment: 'exp',
        locks: { run: { locked_by: 'host:42', started_at: '2026-01-01T00:00:00Z' }, validate: null },
        confirm_token: 'tok-u',
        note: 'releasing a live run is harmful',
      },
      'POST /projects/demo/experiments/exp/unlock': { job_id: 'ju' },
      'GET /projects/demo/jobs/ju/log': makeJobSnapshot({ id: 'ju', status: 'done' }),
    },
  });
  await expand(mount);
  press(row(mount), 'Unlock');
  await until(() => row(mount).querySelector('.abk-confirm').style.display === '');
  const text = row(mount).querySelector('.abk-confirm-text').textContent;
  assert.match(text, /run: held by host:42/);
  assert.match(text, /releasing a live run is harmful/);
  assert.equal(posts(calls).length, 1, 'a preview only — nothing unlocked yet');
  press(row(mount), 'Unlock anyway');
  await until(() => posts(calls).length === 2);
  assert.equal(posts(calls)[1].key, 'POST /projects/demo/experiments/exp/unlock');
  assert.deepEqual(posts(calls)[1].body, { confirm_token: 'tok-u' });
});

test('a job whose replica died can be abandoned, but only by a second explicit press', async () => {
  const blocking = [{ job_id: 'dead1', kind: 'run', experiment: 'exp', actor: 'a@x.io', replica: 'gone:1', started_at: '2026-01-01T00:00:00Z' }];
  const { mount, calls } = await booted({
    role: 'operator',
    routes: {
      'POST /projects/demo/experiments/exp/unlock/preview': (call) => ({
        experiment: 'exp',
        locks: { run: null, validate: null },
        confirm_token: call.body.abandon_jobs ? 'tok-ab' : 'tok-1',
        note: 'n',
        blocking_jobs: call.body.abandon_jobs ? [] : blocking,
        stale_jobs: [],
        abandon_jobs: call.body.abandon_jobs ?? [],
        expires_in_seconds: 600,
      }),
      'POST /projects/demo/experiments/exp/unlock': { job_id: 'ju' },
      'GET /projects/demo/jobs/ju/log': makeJobSnapshot({ id: 'ju', status: 'done' }),
    },
  });
  await expand(mount);
  press(row(mount), 'Unlock');
  await until(() => row(mount).querySelector('.abk-confirm-text').textContent.includes('dead1 on gone:1'));
  assert.deepEqual(posts(calls)[0].body, {}, 'the first preview abandons nothing');
  const abandon = () =>
    [...row(mount).querySelectorAll('button')].find((x) => x.textContent === 'Abandon them and preview again');
  assert.equal(abandon().style.display, '', 'offered while a job blocks');
  press(row(mount), 'Abandon them and preview again');
  await until(() => posts(calls).length === 2);
  assert.deepEqual(posts(calls)[1].body, { abandon_jobs: ['dead1'] });
  await until(() => !row(mount).querySelector('.abk-confirm-text').textContent.includes('dead1'));
  assert.equal(abandon().style.display, 'none', 'nothing left to abandon');
  press(row(mount), 'Unlock anyway');
  await until(() => posts(calls).length === 3);
  assert.deepEqual(posts(calls)[2].body, { confirm_token: 'tok-ab' });
});

test('Clean follows the dry run in the drawer, then spends its token', async () => {
  const { mount, calls } = await booted({
    routes: {
      'POST /projects/demo/experiments/exp/clean/preview': { job_id: 'dry', confirm_token: 'tok-c', note: '' },
      'GET /projects/demo/jobs/dry/log': makeJobSnapshot({ id: 'dry', status: 'done', lines: ['would delete 3 rows'] }),
      'POST /projects/demo/experiments/exp/clean': { job_id: 'jc' },
      'GET /projects/demo/jobs/jc/log': makeJobSnapshot({ id: 'jc', status: 'done' }),
    },
  });
  await expand(mount);
  press(row(mount), 'Clean…');
  await until(() => mount.querySelector('.abk-drawer-log').textContent.includes('would delete 3 rows'));
  assert.equal(posts(calls).length, 1);
  press(row(mount), 'Clean anyway');
  await until(() => posts(calls).length === 2);
  assert.equal(posts(calls)[1].key, 'POST /projects/demo/experiments/exp/clean');
  assert.deepEqual(posts(calls)[1].body, { confirm_token: 'tok-c' });
});

test('a refused confirm keeps the token: a running dry run costs a wait, not a new one', async () => {
  let attempts = 0;
  const { mount, calls } = await booted({
    routes: {
      'POST /projects/demo/experiments/exp/clean/preview': { job_id: 'dry', confirm_token: 'tok-c', note: '', blocking_jobs: [] },
      'GET /projects/demo/jobs/dry/log': makeJobSnapshot({ id: 'dry', status: 'running' }),
      'POST /projects/demo/experiments/exp/clean': () =>
        attempts++ === 0 ? { __status: 400, error: 'a pipeline job is already running' } : { job_id: 'jc' },
      'GET /projects/demo/jobs/jc/log': makeJobSnapshot({ id: 'jc', status: 'done' }),
    },
  });
  await expand(mount);
  press(row(mount), 'Clean…');
  await until(() => row(mount).querySelector('.abk-confirm').style.display === '');
  press(row(mount), 'Clean anyway');
  await until(() => row(mount).querySelector('.abk-row-msg').textContent.includes('already running'));
  assert.equal(row(mount).querySelector('.abk-confirm').style.display, '', 'the box stays');
  press(row(mount), 'Clean anyway');
  await until(() => posts(calls).filter((c) => c.key.endsWith('/clean')).length === 2);
  const cleans = posts(calls).filter((c) => c.key.endsWith('/clean'));
  assert.deepEqual(cleans[1].body, { confirm_token: 'tok-c' });
  assert.equal(posts(calls).filter((c) => c.key.endsWith('/clean/preview')).length, 1);
});

test("another replica's job shows its record, and no Stop", async () => {
  const { mount } = await booted({
    routes: {
      'POST /projects/demo/experiments/exp/run': { job_id: 'jr' },
      'GET /projects/demo/jobs/jr/log': { ...makeJobSnapshot({ id: 'jr', status: 'running', truncated: false }), remote: true },
    },
  });
  press(row(mount), 'Run');
  await until(() => mount.querySelector('.abk-drawer-status').textContent.includes('another replica'));
  const stop = [...mount.querySelectorAll('.abk-drawer button')].find((b) => b.textContent === 'Stop');
  assert.equal(stop.style.display, 'none');
  assert.ok(!mount.querySelector('.abk-drawer-status').textContent.includes('discarded'));
});

test('an edit is a proposal against the digest it opened, and is never forced', async () => {
  const { mount, calls } = await booted({
    routes: {
      'GET /projects/demo/experiments/exp/source': { experiment: 'exp', path: 'experiments/exp.yml', yaml: 'name: exp\n', digest: 'd0', editable: true },
      'POST /projects/demo/experiments/exp/change': { __status: 400, error: 'experiments/exp.yml is not valid for this project: bad' },
    },
  });
  await expand(mount);
  press(row(mount), 'Edit YAML');
  await until(() => row(mount).querySelector('.abk-yaml').value === 'name: exp\n');
  row(mount).querySelector('.abk-yaml').value = 'name: exp\n# edit\n';
  press(row(mount), 'Save');
  await until(() => posts(calls).length === 1);
  assert.deepEqual(posts(calls)[0].body, { yaml: 'name: exp\n# edit\n', base_digest: 'd0' });
  await until(() => row(mount).querySelector('.abk-editor-msg').textContent.includes('not valid'));
  assert.ok(!buttons(mount).includes('Save anyway'), 'the platform never forces level 2');
});

test('a delete is refused when the file moved between opening and previewing', async () => {
  const { mount, calls } = await booted({
    routes: {
      'GET /projects/demo/experiments/exp/source': { experiment: 'exp', path: 'experiments/exp.yml', yaml: 'name: exp\n', digest: 'd0', editable: true },
      'POST /projects/demo/experiments/exp/delete/preview': { confirm_token: 'tok-d', digest: 'd1' },
    },
  });
  await expand(mount);
  press(row(mount), 'Edit YAML');
  await until(() => row(mount).querySelector('.abk-yaml').value !== '');
  press(row(mount), 'Delete…');
  press(row(mount), 'Delete anyway');
  await until(() => row(mount).querySelector('.abk-editor-msg').textContent.includes('changed since you opened it'));
  assert.ok(!posts(calls).some((c) => c.key === 'POST /projects/demo/experiments/exp/delete'));
});

test('an editor whose file never loaded cannot delete it', async () => {
  const { mount, calls } = await booted({
    routes: {
      'GET /projects/demo/experiments/exp/source': { __status: 500, error: 'boom' },
      'POST /projects/demo/experiments/exp/delete/preview': { confirm_token: 'tok-d', digest: 'd0' },
    },
  });
  await expand(mount);
  press(row(mount), 'Edit YAML');
  await until(() => row(mount).querySelector('.abk-editor-msg').textContent.includes('could not read'));
  press(row(mount), 'Delete…');
  press(row(mount), 'Delete anyway');
  await until(() => row(mount).querySelector('.abk-editor-msg').textContent.includes('never shown'));
  assert.equal(posts(calls).length, 0);
});

test('a delete spends the preview token when the digests agree', async () => {
  let boards = 0;
  const { mount, calls } = await booted({
    routes: {
      'GET /projects/demo/experiments/exp/source': { experiment: 'exp', path: 'experiments/exp.yml', yaml: 'name: exp\n', digest: 'd0', editable: true },
      'POST /projects/demo/experiments/exp/delete/preview': { confirm_token: 'tok-d', digest: 'd0' },
      'POST /projects/demo/experiments/exp/delete': { mode: 'local', applied: true, summary: 'delete', name: 'exp', path: 'experiments/exp.yml', archived: '.history/x', warnings: [] },
      // the boot read lists it; the re-read after the delete does not
      'GET /projects/demo/board': () =>
        boards++ === 0
          ? makeDashboardPayload({ project: 'demo', experiments: [makeBootEntry('exp')] })
          : makeDashboardPayload({ project: 'demo', experiments: [] }),
    },
  });
  await expand(mount);
  press(row(mount), 'Edit YAML');
  await until(() => row(mount).querySelector('.abk-yaml').value !== '');
  press(row(mount), 'Delete…');
  press(row(mount), 'Delete anyway');
  await until(() => posts(calls).some((c) => c.key === 'POST /projects/demo/experiments/exp/delete'));
  const del = posts(calls).find((c) => c.key === 'POST /projects/demo/experiments/exp/delete');
  assert.deepEqual(del.body, { confirm_token: 'tok-d' });
  await until(() => mount.textContent.includes('No experiments in this project.'));
});

test('Pull configs refreshes the checkout, then re-reads the board', async () => {
  const { mount, calls } = await booted({
    routes: { 'POST /projects/demo/refresh': { moved: false, before: 'a', after: 'a', warnings: {}, reload_failed: [] } },
  });
  press(mount, 'Pull configs');
  await until(() => mount.querySelector('.abk-banner').textContent.includes('already up to date'));
  const keys = calls.map((c) => c.key);
  assert.ok(keys.lastIndexOf('GET /projects/demo/board') > keys.indexOf('POST /projects/demo/refresh'));
});

test('a pulled config that does not load is said out loud', async () => {
  const { mount } = await booted({
    routes: {
      'POST /projects/demo/refresh': {
        moved: true,
        before: 'a',
        after: 'b',
        warnings: { demo: ['experiments/x.yml: bad YAML'] },
        reload_failed: ['demo'],
      },
    },
  });
  press(mount, 'Pull configs');
  await until(() => mount.querySelector('.abk-banner').textContent.includes('does not load'));
  assert.match(mount.querySelector('.abk-banner').textContent, /previous one stays served/);
  assert.match(mount.querySelector('.abk-banner').textContent, /demo: experiments\/x\.yml: bad YAML/);
});

test('the report link is the hosted report page', async () => {
  const { mount, opened } = await booted();
  press(row(mount), 'Open');
  assert.deepEqual(opened, ['/report/demo/exp']);
});

test('a ?project= picks the project, and a switcher lists every one', async () => {
  const { mount, calls } = await booted({
    projects: ['demo', 'other'],
    url: `${ORIGIN}/?project=other`,
    expect: 'o1',
  });
  assert.equal(mount.querySelector('.abk-title').textContent, 'abkit · other');
  assert.ok(calls.some((c) => c.key === 'GET /projects/other/board'));
  const options = [...mount.querySelectorAll('.abk-project-select option')].map((o) => o.value);
  assert.deepEqual(options, ['demo', 'other']);
});

test('an unknown ?project= says so instead of silently showing another', async () => {
  const { mount } = await booted({ url: `${ORIGIN}/?project=nope` });
  assert.match(mount.querySelector('.abk-warning').textContent, /no project named “nope” — showing demo/);
});

test('the audit view renders server text as text', async () => {
  const hostile = '<img src=x onerror="window.__pwned=1">';
  const { mount, dom } = await booted({
    routes: {
      'GET /projects/demo/audit': {
        events: [{ at: '2026-01-01T00:00:00Z', actor: hostile, via: 'web', action: 'run', target: 'exp', outcome: 'refused', error: hostile }],
      },
    },
  });
  press(mount, 'Audit');
  await until(() => mount.querySelector('.abk-audit').textContent.includes('refused'));
  assert.equal(mount.querySelector('.abk-audit img'), null);
  assert.equal(dom.window.__pwned, undefined);
});

test('an API that cannot be reached says so instead of an empty page', async () => {
  const { mount } = boot({ routes: { 'GET /me': { __status: 401, error: 'unauthorized' } } });
  await until(() => mount.textContent.includes('could not reach its API'));
  assert.match(mount.textContent, /unauthorized/);
});
