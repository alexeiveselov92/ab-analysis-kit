// abkit dashboard — the localhost `abk dashboard` entry (M11 DASH-5; m17 APP-8).
//
// The renderer is ./cockpit.ts; this file is the localhost DOOR: the DASH-3/
// DASH-4 routes of abkit/tuning/dashboard_server.py, each request carrying the
// page's `?token=`. Every path, query and body below is the one the renderer
// sent before APP-8 split the two, byte for byte — the localhost cockpit is
// pinned unchanged (web/test/smoke-dashboard.mjs drives exactly these calls).
//
// Bundled (esbuild → IIFE) to abkit/tuning/assets/dashboard.js, which assigns
// `window.__ABK_DASHBOARD__ = { render }`. Nothing is exported for ESM — the
// global is the public surface (AbkDashboardGlobal).

import { type Backend, render } from './cockpit';
import type {
  DashboardPayload,
  DeleteReply,
  ExperimentRow,
  ExploreReply,
  JobSnapshot,
  JobsReply,
  SelectionReply,
  SourceReply,
  SpawnReply,
  WriteReply,
} from './payload';

function localBackend(): Backend {
  // The token is NOT baked into the page (the served HTML is not a credential
  // at rest); it rides in the URL the cockpit printed, and every request —
  // GET and POST alike — carries it.
  const token = new URLSearchParams(window.location.search).get('token') ?? '';
  const enc = encodeURIComponent;

  function url(path: string, query: Record<string, string> = {}): string {
    const params = new URLSearchParams({ ...query, token });
    return `${path}?${params.toString()}`;
  }

  async function failure(response: Response): Promise<Error> {
    // Every server error carries its detail in a text/plain body (never the
    // latin-1 status line), so surface that and fall back to the status.
    let detail = '';
    try {
      detail = (await response.text()).trim();
    } catch {
      detail = '';
    }
    const error = new Error(detail || `HTTP ${response.status}`);
    error.name = `HTTP${response.status}`;
    return error;
  }

  async function getJson<T>(
    path: string,
    query: Record<string, string> = {},
    signal?: AbortSignal,
  ): Promise<T> {
    const response = await fetch(url(path, query), signal ? { signal } : undefined);
    if (!response.ok) throw await failure(response);
    return (await response.json()) as T;
  }

  async function postJson<T>(path: string, body: Record<string, unknown>): Promise<T> {
    const response = await fetch(url(path), {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    });
    if (!response.ok) throw await failure(response);
    return (await response.json()) as T;
  }

  return {
    title: '',
    notice:
      token === ''
        ? '⚠ this page was opened without its ?token= — every request will be refused. ' +
          'Reopen the URL `abk dashboard` printed.'
        : null,
    emptyText:
      'No experiments in this dashboard’s selection — restart with `abk dashboard --select …`.',
    can: {
      run: true,
      unlock: true,
      clean: true,
      edit: true,
      create: true,
      remove: true,
      force: true,
      jobs: true,
    },
    reload: {
      label: 'Reload configs',
      title: 're-read the project’s experiment YAML from disk',
      run: () => postJson<SelectionReply>('/api/reload', {}),
    },
    maintenance: {
      kind: 'direct',
      unlock: (name) => postJson<SpawnReply>('/api/unlock', { select: name }),
      clean: (name) => postJson<SpawnReply>('/api/clean', { select: name }),
    },
    explore: (name) => postJson<ExploreReply>('/api/explore', { select: name }),
    stats: (name, window, signal) =>
      getJson<ExperimentRow>(`/api/stats/${enc(name)}`, { window }, signal),
    jobs: () => getJson<JobsReply>('/api/jobs'),
    jobLog: (id, offset) =>
      getJson<JobSnapshot>(`/api/job/${enc(id)}`, { offset: String(offset) }),
    stopJob: (id) => postJson<{ ok: true }>(`/api/job/${enc(id)}/stop`, {}),
    source: (name) => getJson<SourceReply>(`/api/experiment-source/${enc(name)}`),
    save: (name, text, digest, force) =>
      postJson<WriteReply>('/api/experiment/save', { select: name, text, digest, force }),
    create: (text, folder, force) =>
      postJson<WriteReply>('/api/experiment/create', { text, folder, force }),
    remove: (name, digest) =>
      postJson<DeleteReply>('/api/experiment/delete', { select: name, digest }),
    run: (name, metric) =>
      postJson<SpawnReply>(
        '/api/run',
        metric === undefined ? { select: name } : { select: name, metric },
      ),
    reportHref: (name) => url(`/experiment/${enc(name)}`),
  };
}

function renderLocal(payload: DashboardPayload, mount: HTMLElement): void {
  render(payload, mount, { ...localBackend(), title: `dashboard · ${payload.project}` });
}

// ----------------------------------------------------------------------------
// Global entry (the only public surface — no ESM exports)
// ----------------------------------------------------------------------------

(window as unknown as { __ABK_DASHBOARD__: { render: typeof renderLocal } }).__ABK_DASHBOARD__ = {
  render: renderLocal,
};
