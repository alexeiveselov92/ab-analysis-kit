// The /api/v1 client, and the row loader every place shares.
//
// Every write carries `X-Abk-Request` and a JSON content type: the server
// refuses a POST without them (m17 D3's CSRF defence), and a cross-site page
// cannot add the header without a preflight this server never approves.

import type { Board, Entry, ExperimentRow, Me, ProjectsReply } from './types';

export interface Request {
  method?: 'GET' | 'POST';
  query?: Record<string, string>;
  body?: Record<string, unknown>;
  signal?: AbortSignal;
}

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
  ) {
    super(message);
    this.name = `HTTP${status}`;
  }
}

export type Api = <T>(path: string, request?: Request) => Promise<T>;

export function apiClient(base: string): Api {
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
      throw new ApiError(detail.trim() || `HTTP ${response.status}`, response.status);
    }
    return (await response.json()) as T;
  };
}

/** The key a saved report stores a reply under (`abkit.control.snapshot.snapshot_key`). */
export function snapshotKey(path: string, query?: Record<string, string>): string {
  if (!query || Object.keys(query).length === 0) return path;
  const sorted = Object.entries(query).sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0));
  return `${path}?${new URLSearchParams(sorted).toString()}`;
}

/** A saved report's API: the replies baked into the file, nothing over the network. */
export function snapshotClient(replies: Record<string, unknown>): Api {
  return async <T>(path: string, request: Request = {}): Promise<T> => {
    if (request.method === 'POST') throw new ApiError('A saved report cannot change anything.', 405);
    const key = snapshotKey(path, request.query);
    if (!(key in replies)) throw new ApiError('Not in this saved report — open the experiment in abkit for it.', 404);
    const reply = replies[key] as { __abk_error__?: string; status?: number } | null;
    if (reply && typeof reply === 'object' && typeof reply.__abk_error__ === 'string') {
      throw new ApiError(reply.__abk_error__, reply.status ?? 500);
    }
    return reply as T;
  };
}

const enc = encodeURIComponent;

/** Everything a place needs to know about the session. */
export interface Session {
  api: Api;
  me: Me;
  projects: ProjectsReply;
  project: string;
  board: Board;
  rows: RowStore;
  /** `/projects/<p>` */
  p: string;
  /** `/projects/<p>/experiments/<e>` */
  e(name: string): string;
  can(role: 'analyst' | 'operator' | 'admin'): boolean;
  /** may propose a config change (`--config-writes` + analyst) */
  proposals: boolean;
  /** re-read the board (after an edit or a refresh) */
  reloadBoard(): Promise<void>;
  /** a saved report (a file): one experiment, read-only, no other place to go */
  saved: { experiment: string; generated_at: string } | null;
}

export function sessionPaths(project: string): { p: string; e(name: string): string } {
  const p = `/projects/${enc(project)}`;
  return { p, e: (name: string) => `${p}/experiments/${enc(name)}` };
}

/**
 * The row loader. The Experiments page needs every experiment's verdict to
 * count its tabs, and each row is one `readout.evaluate()` on the server — so
 * rows are fetched a few at a time (the hosted pool answers "busy" at once
 * rather than queueing, D12), retried on a 503, cached for the session, and
 * the rows a person is LOOKING at jump the queue.
 */
export class RowStore {
  private rows = new Map<string, ExperimentRow>();
  private failed = new Map<string, string>();
  private queue: string[] = [];
  private inflight = new Set<string>();
  private listeners = new Set<() => void>();
  private timer: number | null = null;
  constructor(
    private api: Api,
    private path: (name: string) => string,
    private window: string,
    private concurrency = 3,
  ) {}

  get(name: string): ExperimentRow | undefined {
    return this.rows.get(name);
  }

  error(name: string): string | undefined {
    return this.failed.get(name);
  }

  loaded(): number {
    return this.rows.size;
  }

  subscribe(fn: () => void): () => void {
    this.listeners.add(fn);
    return () => this.listeners.delete(fn);
  }

  /** Ask for these rows, AHEAD of anything already queued. */
  want(names: string[], force = false): void {
    const fresh = names.filter(
      (name) => (force || !this.rows.has(name)) && !this.inflight.has(name),
    );
    if (force) for (const name of fresh) this.failed.delete(name);
    this.queue = [...fresh, ...this.queue.filter((name) => !fresh.includes(name))];
    this.pump();
  }

  /** Forget everything and load again (the Refresh button, a finished run). */
  refresh(names: string[]): void {
    this.rows.clear();
    this.failed.clear();
    this.queue = [];
    this.want(names, true);
    this.emit();
  }

  private emit(): void {
    if (this.timer !== null) return;
    // Coalesce a burst of arrivals into one repaint.
    this.timer = window.setTimeout(() => {
      this.timer = null;
      for (const fn of this.listeners) fn();
    }, 60);
  }

  private pump(): void {
    while (this.inflight.size < this.concurrency && this.queue.length > 0) {
      const name = this.queue.shift() as string;
      if (this.inflight.has(name)) continue;
      this.inflight.add(name);
      void this.fetch(name, 0);
    }
  }

  private async fetch(name: string, attempt: number): Promise<void> {
    try {
      const row = await this.api<ExperimentRow>(`${this.path(name)}/row`, {
        query: { window: this.window },
      });
      this.rows.set(name, row);
      this.failed.delete(name);
    } catch (err) {
      const status = err instanceof ApiError ? err.status : 0;
      if ((status === 503 || status === 429) && attempt < 6) {
        await new Promise((resolve) => setTimeout(resolve, 400 * 2 ** attempt));
        return this.fetch(name, attempt + 1);
      }
      this.failed.set(name, err instanceof Error ? err.message : String(err));
    }
    this.inflight.delete(name);
    this.emit();
    this.pump();
  }
}

export async function loadBoard(api: Api, project: string): Promise<Board> {
  return api<Board>(`/projects/${enc(project)}/board`);
}

export function entriesByName(board: Board): Map<string, Entry> {
  return new Map(board.experiments.map((entry) => [entry.name, entry]));
}

export type { Me, ProjectsReply };
