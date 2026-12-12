// Activity — "what ran, what changed, and who did it?"
//
// Running jobs first (with their log), then one timeline of jobs and audited
// actions, filtered by tabs. In `pr` mode the open config proposals are a tab
// of their own: they wait for review on the forge, not here.

import { jobStrip } from '../actions';
import type { Session } from '../api';
import { clear, h, icon } from '../dom';
import { fmtDate, isoMs } from '../format';
import { type Route, link } from '../nav';
import type { AuditEvent, JobRecord, ProposalList } from '../types';
import { failed, loading, tabs } from '../ui';

type Tab = 'all' | 'updates' | 'changes' | 'problems' | 'proposals';

interface Item {
  at: number | null;
  kind: 'update' | 'change' | 'other';
  problem: boolean;
  title: string;
  detail: string;
  who: string | null;
  experiment: string | null;
}

const ACTION_WORDS: Record<string, string> = {
  run: 'Update started',
  validate: 'False-alarm check started',
  preview_unlock: 'Lock release previewed',
  preview_clean: 'Clean-up previewed',
  preview_delete_experiment: 'Deletion previewed',
  preview_job: 'Job previewed',
  propose_experiment_change: 'Config changed',
  propose_experiment_create: 'Experiment created',
  propose_experiment_delete: 'Experiment deleted',
  unlock: 'Lock released',
  clean: 'Stored results cleaned',
  refresh_project: 'Configs pulled',
  checkout_moved: 'Configs moved',
  stop_job: 'Job stopped',
};

const JOB_WORDS: Record<string, string> = { run: 'Update', validate: 'False-alarm check', unlock: 'Lock release', clean: 'Clean-up' };

export function renderActivity(session: Session, route: Route, main: HTMLElement): () => void {
  let tab: Tab = (['all', 'updates', 'changes', 'problems', 'proposals'].includes(route.query.get('tab') ?? '') ? route.query.get('tab') : 'all') as Tab;
  main.append(
    h('h1', { class: 'p-h1' }, 'Activity'),
    h('p', { class: 'p-lead' }, 'What ran, what changed in the configs, and who did it.'),
  );
  const runningHost = h('div');
  const tabsHost = h('div', { style: 'margin-top:18px' });
  const body = h('div', { style: 'margin-top:14px' }, loading());
  main.append(runningHost, tabsHost, body);
  if (!session.can('analyst')) {
    clear(body);
    body.appendChild(h('div', { class: 'p-card p-empty' }, session.me.writes ? 'Activity is visible to analysts.' : 'This server keeps no activity log (it was started without --enable-writes).'));
    return () => undefined;
  }
  let items: Item[] = [];
  let proposals: ProposalList | null = null;
  let timer: number | null = null;
  let alive = true;
  const following = new Set<string>();

  async function load(): Promise<void> {
    try {
      const [jobs, audit, props] = await Promise.all([
        session.api<{ jobs: JobRecord[] }>(`${session.p}/jobs`, { query: { limit: '100' } }),
        session.api<{ events: AuditEvent[] }>(`${session.p}/audit`, { query: { limit: '200' } }),
        session.proposals
          ? session.api<ProposalList>(`${session.p}/proposals`, { query: { limit: '50' } }).catch(() => null)
          : Promise.resolve(null),
      ]);
      proposals = props;
      const running = jobs.jobs.filter((job) => job.status === 'running');
      for (const job of running) {
        if (following.has(job.job_id)) continue;
        following.add(job.job_id);
        runningHost.appendChild(
          jobStrip(session, job.job_id, `${JOB_WORDS[job.kind] ?? job.kind}${job.experiment ? ` · ${job.experiment}` : ''}${job.actor ? ` · ${job.actor}` : ''}`, () => {
            schedule(1500);
          }),
        );
      }
      items = [
        ...jobs.jobs.map((job) => ({
          at: isoMs(job.finished_at ?? job.started_at),
          kind: (job.kind === 'run' ? 'update' : 'other') as Item['kind'],
          problem: job.status === 'failed' || job.outcome === 'failed',
          title: `${JOB_WORDS[job.kind] ?? job.kind} ${job.status === 'running' ? 'running' : job.status === 'done' ? 'finished' : job.status}`,
          detail: job.outcome && job.outcome !== 'completed' ? job.outcome : '',
          who: job.actor,
          experiment: job.experiment,
        })),
        ...audit.events
          // a job's start is its own job row, and a preview changed nothing
          .filter(
            (event) =>
              event.outcome !== 'ok' || !(['run', 'validate'].includes(event.action) || event.action.startsWith('preview_')),
          )
          .map((event) => ({
            at: isoMs(event.at),
            kind: (event.action.startsWith('propose_') || event.action === 'refresh_project' || event.action === 'checkout_moved' ? 'change' : 'other') as Item['kind'],
            problem: event.outcome !== 'ok',
            title: `${ACTION_WORDS[event.action] ?? event.action.replace(/_/g, ' ')}${event.outcome !== 'ok' ? ` — ${event.outcome}` : ''}`,
            detail: event.error ?? '',
            who: event.actor,
            experiment: event.target,
          })),
      ].sort((a, b) => (b.at ?? 0) - (a.at ?? 0));
      paint();
      if (alive) schedule();
    } catch (err) {
      clear(body);
      body.appendChild(failed(err, () => void load()));
    }
  }

  /** the time of day inside a day group, "06:10" */
  function clock(at: number | null): string {
    return at ? new Date(at).toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' }) : '—';
  }

  function schedule(ms = 15000): void {
    if (timer !== null) window.clearTimeout(timer);
    timer = window.setTimeout(() => void load(), ms);
  }

  function paint(): void {
    const counts = {
      all: items.length,
      updates: items.filter((i) => i.kind === 'update').length,
      changes: items.filter((i) => i.kind === 'change').length,
      problems: items.filter((i) => i.problem).length,
      proposals: proposals?.proposals.length ?? 0,
    };
    clear(tabsHost);
    tabsHost.appendChild(
      tabs<Tab>(
        [
          { id: 'all', label: 'All' },
          ...(proposals && proposals.mode === 'pr' ? [{ id: 'proposals' as Tab, label: 'Waiting for review', count: counts.proposals || null, countClass: 'p-count-good' }] : []),
          { id: 'updates', label: 'Updates', count: counts.updates || null },
          { id: 'changes', label: 'Config changes', count: counts.changes || null },
          { id: 'problems', label: 'Problems', count: counts.problems || null, countClass: counts.problems ? 'p-count-bad' : '' },
        ],
        tab,
        (id) => {
          tab = id;
          history.replaceState(null, '', `${window.location.pathname}${window.location.search}#/activity${id === 'all' ? '' : `?tab=${id}`}`);
          paint();
        },
        'Activity',
      ),
    );
    clear(body);
    if (tab === 'proposals') {
      const list = proposals?.proposals ?? [];
      body.appendChild(
        h(
          'div',
          { class: 'p-card' },
          list.length === 0
            ? h('div', { class: 'p-empty' }, 'No config change is waiting for review.')
            : h(
                'ul',
                { class: 'p-list' },
                list.map((p) =>
                  h(
                    'li',
                    null,
                    h('span', { class: 'p-muted', style: 'min-width:110px;font-size:14px' }, fmtDate(isoMs(p.created_at))),
                    h('span', { style: 'flex:1' }, p.title ?? p.branch ?? `#${p.number}`, p.draft ? h('span', { class: 'p-muted' }, ' · draft') : null),
                    p.url ? h('a', { class: 'p-btn p-btn-sm', href: p.url, target: '_blank', rel: 'noopener' }, 'Review', icon('external', 14)) : null,
                  ),
                ),
              ),
        ),
      );
      return;
    }
    const shown = items.filter(
      (i) => tab === 'all' || (tab === 'updates' && i.kind === 'update') || (tab === 'changes' && i.kind === 'change') || (tab === 'problems' && i.problem),
    );
    if (shown.length === 0) {
      body.appendChild(h('div', { class: 'p-card p-empty' }, tab === 'problems' ? 'No problems recorded. 🎉' : 'Nothing recorded yet.'));
      return;
    }
    // grouped by day
    const groups = new Map<string, Item[]>();
    for (const item of shown) {
      const key = item.at ? new Date(item.at).toDateString() : '—';
      groups.set(key, [...(groups.get(key) ?? []), item]);
    }
    for (const [key, group] of groups) {
      const first = group[0].at;
      const today = new Date().toDateString();
      const day = first ? new Date(first).toLocaleDateString('en-GB', { weekday: 'short', day: 'numeric', month: 'short' }) : '—';
      const label = key === today ? `Today, ${day}` : key === new Date(Date.now() - 86_400_000).toDateString() ? `Yesterday, ${day}` : day;
      body.append(
        h('h2', { style: 'font-size:13px;font-weight:600;margin:20px 0 8px' }, label),
        h(
          'div',
          { class: 'p-card' },
          h(
            'ul',
            { class: 'p-list' },
            group.map((item) =>
              h(
                'li',
                null,
                h('span', { class: 'p-muted p-mono', style: 'min-width:48px;font-size:14px', title: item.at ? new Date(item.at).toLocaleString() : null }, clock(item.at)),
                h('span', { class: `p-dot p-dot-${item.problem ? 'bad' : item.kind}`, 'aria-hidden': 'true' }),
                h(
                  'div',
                  { style: 'flex:1;min-width:0' },
                  h(
                    'div',
                    { style: 'font-weight:600' },
                    item.title,
                    item.experiment ? h('span', null, ' · ', h('a', { href: link('e', item.experiment) }, item.experiment)) : null,
                  ),
                  item.detail ? h('div', { class: 'p-muted', style: 'font-size:14px;overflow-wrap:anywhere' }, item.detail) : null,
                ),
                h('span', { class: 'p-muted', style: 'font-size:14px;white-space:nowrap' }, item.who ?? ''),
              ),
            ),
          ),
        ),
      );
    }
  }

  void load();
  return () => {
    alive = false;
    if (timer !== null) window.clearTimeout(timer);
    timer = null;
  };
}
