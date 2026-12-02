// abkit platform — the hosted `abk serve` web (m17 APP-8).
//
// The dashboard renderer (./cockpit.ts) behind the hosted door: /api/v1 for
// every read and write, several projects, and the person the sign-in proxy
// names. The shell (abkit/serve/web.py) bakes only `{version, api}`; this entry
// asks the server who the caller is (`GET /api/v1/me`), which projects exist,
// and the chosen project's board, then hands the renderer a Backend.
//
// What differs from the localhost dashboard, and why:
//   * no Explore — `abk explore` is not hosted (m17 D11);
//   * Unlock and Clean are TWO steps: a preview issues a confirm token (Clean's
//     preview is a dry-run job whose log lists what would go), and the confirm
//     box spends it — the same tokens the MCP door uses;
//   * an edit is a PROPOSAL (`--config-writes`): in `local` mode it is applied
//     at once, and it can never be forced past a level-2 refusal;
//   * buttons follow the caller's roles. Hiding one is a convenience — every
//     route checks the role again, and refuses with a 403 the page shows.
//
// Every write carries `X-Abk-Request` and a JSON content type: the server
// refuses a POST without them (m17 D3's CSRF defence), and a cross-site page
// cannot add the header without a preflight this server never approves.
//
// Bundled (esbuild → IIFE) to abkit/serve/assets/platform.js, which assigns
// `window.__ABK_PLATFORM__ = { boot }`.

import { type Backend, type PageHooks, button, el, message, render } from './cockpit';
import type {
  AuditEvent,
  CleanPreview,
  DashboardPayload,
  DeleteReply,
  ExperimentRow,
  JobRecord,
  JobSnapshot,
  JobStatus,
  JobsReply,
  Me,
  PlatformConfig,
  PlatformSource,
  ProjectsReply,
  ProposalReply,
  SelectionReply,
  SourceReply,
  SpawnReply,
  UnlockPreview,
  WriteReply,
} from './payload';

const PIPELINE_KINDS = new Set(['run', 'validate', 'unlock', 'clean']);
const AUDIT_ROWS = 50;

interface Request {
  method?: 'GET' | 'POST';
  query?: Record<string, string>;
  body?: Record<string, unknown>;
  signal?: AbortSignal;
}

/** The /api/v1 client: one JSON shape in, `{error}` out on failure. */
function apiClient(base: string): <T>(path: string, request?: Request) => Promise<T> {
  return async <T>(path: string, request: Request = {}): Promise<T> => {
    const query = request.query ? `?${new URLSearchParams(request.query).toString()}` : '';
    const init: RequestInit = { credentials: 'same-origin' };
    if (request.signal) init.signal = request.signal;
    if (request.method === 'POST') {
      init.method = 'POST';
      init.headers = { 'Content-Type': 'application/json', 'X-Abk-Request': '1' };
      init.body = JSON.stringify(request.body ?? {});
    }
    const response = await fetch(`${base}${path}${query}`, init);
    if (!response.ok) {
      let detail = '';
      try {
        const text = await response.text();
        try {
          const parsed = JSON.parse(text) as { error?: unknown };
          detail = typeof parsed.error === 'string' ? parsed.error : text;
        } catch {
          detail = text;
        }
      } catch {
        detail = '';
      }
      const error = new Error(detail.trim() || `HTTP ${response.status}`);
      error.name = `HTTP${response.status}`;
      throw error;
    }
    return (await response.json()) as T;
  };
}

const ms = (iso: string | null): number | null => {
  if (iso === null) return null;
  const parsed = Date.parse(iso);
  return Number.isNaN(parsed) ? null : parsed;
};

/** A job record as the renderer's chip/drawer summary. */
function jobsReply(records: JobRecord[]): JobsReply {
  return {
    jobs: records.map((r) => ({
      id: r.job_id,
      kind: r.kind,
      label: r.actor ? `${r.label} · ${r.actor}` : r.label,
      experiment: r.experiment,
      status: r.status as JobStatus,
      returncode: r.returncode,
      url: null,
      started_at: ms(r.started_at) ?? 0,
      finished_at: ms(r.finished_at),
    })),
    // Advisory only (the chip's busy look), and NOT the localhost rule: on the
    // platform Run is refused while maintenance runs, which the route says.
    pipeline_active: records.some((r) => r.status === 'running' && PIPELINE_KINDS.has(r.kind)),
  };
}

/** `POST …/refresh` (`CheckoutRefresher.refresh`). */
interface RefreshReply {
  moved: boolean;
  before: string | null;
  after: string | null;
  warnings: Record<string, string[]>;
  reload_failed: string[];
}

const abandonBody = (abandon: string[]): Record<string, unknown> =>
  abandon.length === 0 ? {} : { abandon_jobs: abandon };

function platformBackend(
  api: ReturnType<typeof apiClient>,
  project: string,
  me: Me,
  projects: ProjectsReply,
  notice: string | null,
): Backend {
  const enc = encodeURIComponent;
  const p = `/projects/${enc(project)}`;
  const e = (name: string): string => `${p}/experiments/${enc(name)}`;
  const has = (role: 'analyst' | 'operator' | 'admin'): boolean =>
    me.identity !== null && me.roles.includes(role);
  const proposals = me.writes && me.config_writes !== null;

  async function selection(warnings: string[] = []): Promise<SelectionReply> {
    const board = await api<DashboardPayload & { warnings?: string[] }>(`${p}/board`);
    return {
      experiments: board.experiments,
      generated_at: board.generated_at,
      warnings: [...warnings, ...(board.warnings ?? [])],
    };
  }

  /** What a proposal reply says beyond "applied": pr mode, warnings. */
  function proposalWarnings(reply: ProposalReply): string[] {
    const notes = [...(reply.warnings ?? [])];
    if (!reply.applied) notes.unshift(`proposed, not applied yet: ${reply.url ?? reply.summary}`);
    return notes;
  }

  async function written(reply: ProposalReply, fallbackName: string): Promise<WriteReply> {
    const listed = await selection();
    return {
      name: reply.name ?? fallbackName,
      path: reply.path ?? '',
      archived: reply.archived ?? null,
      digest: reply.digest ?? '',
      renamed_from: reply.renamed_from ?? null,
      in_selection: reply.in_selection ?? true,
      warnings: proposalWarnings(reply),
      experiments: listed.experiments,
    };
  }

  const post = <T>(path: string, body: Record<string, unknown> = {}): Promise<T> =>
    api<T>(path, { method: 'POST', body });

  return {
    title: `abkit · ${project}`,
    notice:
      notice ??
      (me.writes && me.identity === null
        ? '⚠ the sign-in proxy sent no identity — this page can only read.'
        : null),
    emptyText: 'No experiments in this project.',
    can: {
      run: me.writes && has('analyst'),
      unlock: me.writes && has('operator'),
      clean: me.writes && has('admin'),
      edit: proposals && has('analyst'),
      create: proposals && has('analyst'),
      remove: proposals && has('admin'),
      force: false,
      jobs: me.writes && has('analyst'),
    },
    reload:
      me.checkout_refresh && has('analyst')
        ? {
            label: 'Pull configs',
            title: 'fast-forward the checkout to its upstream, then re-read the project',
            run: async () => {
              const result = await post<RefreshReply>(`${p}/refresh`);
              // A pull whose YAML does not load is a 200: git succeeded, and the
              // PREVIOUS config stays served. The board cannot say so (its
              // selection is the old one), so the refresh reply's own words go
              // into the banner.
              const notes: string[] = [];
              if (result.reload_failed.length > 0) {
                notes.push(
                  `the pulled config does not load (${result.reload_failed.join(', ')}) — ` +
                    'the previous one stays served',
                );
              }
              for (const [name, lines] of Object.entries(result.warnings)) {
                for (const line of lines) notes.push(`${name}: ${line}`);
              }
              if (!result.moved && notes.length === 0) {
                notes.push('the checkout was already up to date');
              }
              return selection(notes);
            },
          }
        : null,
    maintenance: {
      kind: 'confirmed',
      previewUnlock: (name, abandon) =>
        post<UnlockPreview>(`${e(name)}/unlock/preview`, abandonBody(abandon)),
      unlock: (name, token) => post<SpawnReply>(`${e(name)}/unlock`, { confirm_token: token }),
      previewClean: (name, abandon) =>
        post<CleanPreview>(`${e(name)}/clean/preview`, abandonBody(abandon)),
      clean: (name, token) => post<SpawnReply>(`${e(name)}/clean`, { confirm_token: token }),
    },
    explore: null,
    stats: (name, window, signal) =>
      api<ExperimentRow>(`${e(name)}/row`, { query: { window }, signal }),
    jobs: async () => jobsReply((await api<{ jobs: JobRecord[] }>(`${p}/jobs`)).jobs),
    jobLog: (id, offset) =>
      api<JobSnapshot>(`${p}/jobs/${enc(id)}/log`, { query: { offset: String(offset) } }),
    stopJob: (id) => post(`${p}/jobs/${enc(id)}/stop`),
    source: async (name): Promise<SourceReply> => {
      const source = await api<PlatformSource>(`${e(name)}/source`);
      return {
        name: source.experiment,
        path: source.path,
        yaml_text: source.yaml ?? '',
        truncated: !source.editable,
        digest: source.digest,
        editable: source.editable,
      };
    },
    save: async (name, text, digest) => {
      if (digest === null) throw new Error('reopen the editor: this file has no digest');
      const reply = await post<ProposalReply>(`${e(name)}/change`, {
        yaml: text,
        base_digest: digest,
      });
      return written(reply, name);
    },
    create: async (text, folder) => {
      const reply = await post<ProposalReply>(`${p}/experiments`, {
        yaml: text,
        folder,
      });
      return written(reply, '');
    },
    remove: async (name, digest): Promise<DeleteReply> => {
      // The delete removes the file AS PREVIEWED; only a file this page has
      // SHOWN may be deleted, so an editor whose load failed cannot delete.
      if (digest === null) throw new Error('reopen the editor: the file was never shown here');
      const preview = await post<{ confirm_token: string; digest: string }>(
        `${e(name)}/delete/preview`,
      );
      // The token deletes the file AS PREVIEWED; this page asked about the file
      // AS OPENED. If the two differ, someone changed it in between.
      if (preview.digest !== digest) {
        throw new Error('the file changed since you opened it — reopen the editor first');
      }
      const reply = await post<ProposalReply>(`${e(name)}/delete`, {
        confirm_token: preview.confirm_token,
      });
      const listed = await selection();
      return {
        name: reply.name ?? name,
        path: reply.path ?? '',
        archived: reply.archived ?? '',
        warnings: proposalWarnings(reply),
        experiments: listed.experiments,
      };
    },
    run: (name, metric) =>
      post<SpawnReply>(`${e(name)}/run`, metric === undefined ? {} : { metric }),
    reportHref: (name) => `/report/${enc(project)}/${enc(name)}`,
    decorate: (page) => decorate(page, api, project, me, projects),
  };
}

/** The platform's header additions: who you are, which project, the audit. */
function decorate(
  page: PageHooks,
  api: ReturnType<typeof apiClient>,
  project: string,
  me: Me,
  projects: ProjectsReply,
): void {
  const who =
    me.identity === null
      ? 'anonymous (read only)'
      : `${me.identity} · ${me.roles.length === 0 ? 'reader' : me.roles.join(', ')}`;
  page.titleRow.appendChild(el('span', 'abk-badge-page', who));

  if (projects.projects.length > 1) {
    const select = document.createElement('select');
    select.className = 'abk-text abk-project-select';
    for (const listed of projects.projects) {
      const option = document.createElement('option');
      option.value = listed.name;
      option.textContent = listed.name;
      option.selected = listed.name === project;
      select.appendChild(option);
    }
    select.addEventListener('change', () => {
      const params = new URLSearchParams(window.location.search);
      params.set('project', select.value);
      window.location.search = params.toString();
    });
    page.titleRow.appendChild(select);
  }

  if (!(me.writes && me.identity !== null && me.roles.includes('analyst'))) return;
  const auditBtn = button('abk-btn abk-btn-ghost', 'Audit', 'who did what in this project');
  page.controls.appendChild(auditBtn);
  const pane = el('div', 'abk-block abk-audit');
  pane.style.display = 'none';
  page.controls.insertAdjacentElement('afterend', pane);

  function paint(events: AuditEvent[]): void {
    pane.textContent = '';
    pane.appendChild(el('div', 'abk-block-title', `audit · the last ${AUDIT_ROWS} actions`));
    if (events.length === 0) {
      pane.appendChild(el('div', 'abk-log-line', 'nothing recorded yet'));
      return;
    }
    for (const event of events) {
      const line = el('div', 'abk-job-row');
      line.appendChild(el('span', `abk-audit-${event.outcome}`, event.outcome));
      line.appendChild(
        el(
          'span',
          'abk-job-label',
          [
            event.at ?? '',
            `${event.actor ?? 'anonymous'} via ${event.via}`,
            event.target === null ? event.action : `${event.action} ${event.target}`,
          ].join(' · '),
        ),
      );
      if (event.error) line.appendChild(el('div', 'abk-caveat', event.error));
      pane.appendChild(line);
    }
  }

  auditBtn.addEventListener('click', () => {
    if (pane.style.display === '') {
      pane.style.display = 'none';
      return;
    }
    pane.style.display = '';
    pane.textContent = 'loading…';
    void api<{ events: AuditEvent[] }>(`/projects/${encodeURIComponent(project)}/audit`, {
      query: { limit: String(AUDIT_ROWS) },
    })
      .then((reply) => paint(reply.events))
      .catch((err: unknown) => {
        pane.textContent = `could not read the audit log: ${message(err)}`;
      });
  });
}

async function boot(config: PlatformConfig, mount: HTMLElement): Promise<void> {
  const api = apiClient(config.api);
  mount.textContent = 'loading…';
  let me: Me;
  let projects: ProjectsReply;
  try {
    [me, projects] = await Promise.all([api<Me>('/me'), api<ProjectsReply>('/projects')]);
  } catch (err) {
    mount.textContent = `abkit could not reach its API: ${message(err)}`;
    return;
  }
  if (projects.projects.length === 0) {
    mount.textContent = 'This server serves no projects.';
    return;
  }
  const asked = new URLSearchParams(window.location.search).get('project');
  const known = projects.projects.map((listed) => listed.name);
  const project = asked !== null && known.includes(asked) ? asked : known[0];
  const notice =
    asked !== null && !known.includes(asked)
      ? `⚠ this server serves no project named “${asked}” — showing ${project}.`
      : null;
  let board: DashboardPayload;
  try {
    board = await api<DashboardPayload>(`/projects/${encodeURIComponent(project)}/board`);
  } catch (err) {
    mount.textContent = `could not load project ${project}: ${message(err)}`;
    return;
  }
  mount.textContent = '';
  render(board, mount, platformBackend(api, project, me, projects, notice));
}

(window as unknown as { __ABK_PLATFORM__: { boot: typeof boot } }).__ABK_PLATFORM__ = { boot };
