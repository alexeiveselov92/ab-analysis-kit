// The writes, each behind the server's own checks: Update (an `abk run`
// job), Edit / Create / Delete (a config PROPOSAL — applied at once in
// `local` mode, a pull request in `pr` mode, never forced past a level-2
// refusal), and the two-step Unlock and Clean (a preview issues a confirm
// token, the confirmation spends it — the same tokens the MCP door uses).

import type { Session } from './api';
import { clear, h, message } from './dom';
import type {
  CleanPreview,
  JobSnapshot,
  PlatformSource,
  ProposalReply,
  SpawnReply,
  UnlockPreview,
} from './types';
import { busy, confirmBox, dialog, toast } from './ui';

const enc = encodeURIComponent;

const post = <T>(session: Session, path: string, body: Record<string, unknown> = {}): Promise<T> =>
  session.api<T>(path, { method: 'POST', body });

/** Follow a job until it ends; `onLine` gets each new log line. */
export function watchJob(
  session: Session,
  jobId: string,
  onUpdate: (snap: JobSnapshot) => void,
): () => void {
  let offset = 0;
  let stopped = false;
  const lines: string[] = [];
  const tick = async (): Promise<void> => {
    if (stopped) return;
    try {
      const snap = await session.api<JobSnapshot>(`${session.p}/jobs/${enc(jobId)}/log`, {
        query: { offset: String(offset) },
      });
      lines.push(...snap.lines);
      offset = snap.next_offset;
      onUpdate({ ...snap, lines: lines.slice(-400) });
      if (snap.status === 'running') window.setTimeout(() => void tick(), 1500);
    } catch (err) {
      onUpdate({
        id: jobId,
        kind: 'run',
        label: '',
        experiment: null,
        status: 'failed',
        returncode: null,
        url: null,
        next_offset: offset,
        dropped: 0,
        truncated: false,
        lines: [...lines, `could not follow the job: ${message(err)}`],
      });
    }
  };
  void tick();
  return () => {
    stopped = true;
  };
}

/** A strip that follows a job: what runs, a Log toggle, Stop. */
export function jobStrip(session: Session, jobId: string, title: string, onDone: (ok: boolean) => void): HTMLElement {
  const status = h('span', { class: 'p-muted p-job-status' }, 'starting…');
  const log = h('pre', { class: 'p-log p-mono', hidden: true });
  const toggle = h(
    'button',
    { type: 'button', class: 'p-btn p-btn-sm', onclick: () => (log.hidden = !log.hidden) },
    'Log',
  );
  const stop = h(
    'button',
    {
      type: 'button',
      class: 'p-btn p-btn-sm',
      onclick: (event: Event) =>
        void busy(event.currentTarget as HTMLElement, async () => {
          await post(session, `${session.p}/jobs/${enc(jobId)}/stop`);
          toast('Asked the job to stop.');
        }),
    },
    'Stop',
  );
  const bar = h('div', { class: 'p-bar', style: 'margin-top:8px' }, h('div', { style: 'width:30%' }));
  const strip = h(
    'div',
    { class: 'p-card', role: 'status', style: 'padding:12px 16px;margin-top:14px' },
    h('div', { style: 'display:flex;gap:10px;align-items:center;flex-wrap:wrap' }, h('b', null, title), status, h('div', { class: 'p-spacer' }), toggle, stop),
    bar,
    log,
  );
  let ended = false;
  watchJob(session, jobId, (snap) => {
    log.textContent = snap.lines.join('\n');
    log.scrollTop = log.scrollHeight;
    const last = [...snap.lines].reverse().find((line) => line.trim()) ?? '';
    status.textContent = snap.status === 'running' ? last.slice(0, 120) || 'running…' : snap.status;
    if (snap.status !== 'running' && !ended) {
      ended = true;
      stop.remove();
      const ok = snap.status === 'done';
      clear(bar);
      bar.appendChild(h('div', { style: `width:100%;background:var(--p-${ok ? 'win' : 'lose'})` }));
      status.textContent = ok ? 'finished' : `ended: ${snap.status}${snap.returncode !== null ? ` (exit ${snap.returncode})` : ''}`;
      if (!ok) log.hidden = false;
      onDone(ok);
    }
  });
  return strip;
}

export async function runExperiment(session: Session, name: string, metric?: string): Promise<string | null> {
  const reply = await post<SpawnReply>(session, `${session.e(name)}/run`, metric ? { metric } : {});
  return reply.job_id ?? null;
}

/** `abk validate` on the experiment: the false-alarm check, a job like Update. */
export async function validateExperiment(session: Session, name: string): Promise<string | null> {
  const reply = await post<SpawnReply>(session, `${session.e(name)}/validate`, {});
  return reply.job_id ?? null;
}

function proposalNote(reply: ProposalReply): string {
  if (!reply.applied) return reply.url ? `Proposed for review: ${reply.url}` : `Proposed: ${reply.summary}`;
  const extra = (reply.warnings ?? []).join(' ');
  return `Saved.${extra ? ` ${extra}` : ''}`;
}

/** The YAML editor, for a change or a new experiment. */
export function editConfig(
  session: Session,
  opts: { name?: string; initial?: string; onSaved?: (reply: ProposalReply) => void },
): void {
  const creating = !opts.name;
  const d = dialog(creating ? 'New experiment' : `Edit ${opts.name}`, { wide: true });
  const area = h('textarea', { class: 'p-code', spellcheck: 'false', 'aria-label': 'Experiment YAML' }) as HTMLTextAreaElement;
  const assignment = h('textarea', {
    class: 'p-code',
    style: 'min-height:120px',
    spellcheck: 'false',
    placeholder: 'SELECT user_id, variant, exposure_ts FROM …',
    'aria-label': 'Assignment SQL',
  }) as HTMLTextAreaElement;
  const err = h('div', { class: 'p-error', hidden: true });
  const mode = session.me.config_writes === 'pr' ? 'opens a pull request for review' : 'is applied to the project right away';
  d.body.append(
    h('p', { class: 'p-muted', style: 'margin-top:0' }, `Saving ${mode}. The server checks the file the same way \`abk run\` does and refuses it if it would not run.`),
    area,
  );
  if (creating) {
    d.body.append(
      h('div', { class: 'p-label', style: 'margin-top:14px' }, 'Who is in which version (assignment SQL)'),
      h('p', { class: 'p-muted', style: 'margin:4px 0 8px;font-size:14px' }, 'One row per user: the unit, the version, and when they were first exposed. Leave it empty if the YAML already has it.'),
      assignment,
    );
  }
  d.body.append(err);
  let digest: string | null = null;
  if (creating) {
    area.value = opts.initial ?? '';
  } else {
    area.value = 'Loading…';
    area.disabled = true;
    session
      .api<PlatformSource>(`${session.e(opts.name as string)}/source`)
      .then((source) => {
        area.value = source.yaml ?? '';
        digest = source.digest;
        area.disabled = !source.editable;
        if (!source.editable) {
          err.hidden = false;
          err.textContent = 'This file is too large to edit here.';
        }
      })
      .catch((e: unknown) => {
        area.value = '';
        err.hidden = false;
        err.textContent = message(e);
      });
  }
  const save = h('button', { type: 'button', class: 'p-btn p-btn-primary' }, session.me.config_writes === 'pr' ? 'Propose' : 'Save');
  save.addEventListener('click', () => {
    err.hidden = true;
    void (async () => {
      save.setAttribute('disabled', '');
      try {
        let reply: ProposalReply;
        if (creating) {
          const body: Record<string, unknown> = { yaml: area.value };
          if (assignment.value.trim()) body.assignment_query = assignment.value;
          reply = await post<ProposalReply>(session, `${session.p}/experiments`, body);
        } else {
          if (digest === null) throw new Error('Reopen the editor: the file was not loaded.');
          reply = await post<ProposalReply>(session, `${session.e(opts.name as string)}/change`, {
            yaml: area.value,
            base_digest: digest,
          });
        }
        d.close();
        toast(proposalNote(reply), 9000);
        await session.reloadBoard().catch(() => undefined);
        opts.onSaved?.(reply);
      } catch (e) {
        err.hidden = false;
        err.textContent = message(e);
      } finally {
        save.removeAttribute('disabled');
      }
    })();
  });
  d.foot.append(h('button', { type: 'button', class: 'p-btn', onclick: () => d.close() }, 'Cancel'), save);
  area.focus();
}

export async function deleteExperiment(session: Session, name: string, onDone: () => void): Promise<void> {
  const preview = await post<{ confirm_token: string; digest: string }>(session, `${session.e(name)}/delete/preview`);
  const ok = await confirmBox(
    `Delete ${name}?`,
    [
      'This removes the experiment’s config file. Results already in the warehouse stay until someone runs a clean-up.',
      session.me.config_writes === 'pr' ? 'In this project the deletion is proposed as a pull request.' : '',
    ].filter(Boolean),
    'Delete',
    true,
  );
  if (!ok) return;
  const reply = await post<ProposalReply>(session, `${session.e(name)}/delete`, { confirm_token: preview.confirm_token });
  toast(proposalNote(reply), 9000);
  await session.reloadBoard().catch(() => undefined);
  onDone();
}

type Brief = { job_id: string; kind: string; actor: string | null; replica: string | null };

/**
 * A running job blocks Unlock and Clean (the server refuses the confirm). If
 * its server is gone it never finishes, so the box offers to preview AGAIN
 * abandoning it — the token then carries the abandoned ids (APP-5). Returns
 * the preview to confirm, or null when the person backed out.
 */
async function clearBlockers<T extends { blocking_jobs: Brief[] }>(
  preview: T,
  again: (abandon: string[]) => Promise<T>,
  what: string,
): Promise<T | null> {
  if (preview.blocking_jobs.length === 0) return preview;
  const listed = preview.blocking_jobs
    .map((j) => `${JOB_WORD[j.kind] ?? j.kind} by ${j.actor ?? 'someone'}${j.replica ? ` on ${j.replica}` : ''}`)
    .join(', ');
  const ok = await confirmBox(
    'A job is still running',
    [
      `Still running: ${listed}. ${what} waits until it ends.`,
      'If the server that ran it is gone, the job will never end — then abandon it and continue.',
    ],
    'Abandon it and continue',
    true,
  );
  if (!ok) return null;
  return again(preview.blocking_jobs.map((j) => j.job_id));
}

const JOB_WORD: Record<string, string> = { run: 'an update', validate: 'a false-alarm check', unlock: 'a lock release', clean: 'a clean-up' };
const abandonBody = (abandon: string[]): Record<string, unknown> => (abandon.length ? { abandon_jobs: abandon } : {});

/** `POST …/refresh`: fast-forward the config checkout, then re-read it. */
interface RefreshReply {
  moved: boolean;
  warnings: Record<string, string[]>;
  reload_failed: string[];
}

export async function pullConfigs(session: Session): Promise<void> {
  const result = await post<RefreshReply>(session, `${session.p}/refresh`);
  // A pull whose YAML does not load is a 200: git succeeded and the PREVIOUS
  // config stays served — the reply's own words are the only place that says so.
  const notes: string[] = [];
  if (result.reload_failed.length > 0) {
    notes.push(`The pulled config does not load (${result.reload_failed.join(', ')}) — the previous one stays served.`);
  }
  for (const [name, lines] of Object.entries(result.warnings)) for (const line of lines) notes.push(`${name}: ${line}`);
  if (notes.length === 0) notes.push(result.moved ? 'Configs pulled.' : 'Already up to date.');
  await session.reloadBoard().catch(() => undefined);
  toast(notes.join(' '), 9000);
}

export async function unlockExperiment(session: Session, name: string): Promise<string | null> {
  const preview = await clearBlockers(
    await post<UnlockPreview>(session, `${session.e(name)}/unlock/preview`),
    (abandon) => post<UnlockPreview>(session, `${session.e(name)}/unlock/preview`, abandonBody(abandon)),
    'Releasing the lock',
  );
  if (!preview) return null;
  const held = Object.entries(preview.locks)
    .filter(([, lock]) => lock !== null)
    .map(([kind, lock]) => `${kind} (since ${lock?.started_at ?? '?'})`);
  const ok = await confirmBox(
    `Release the lock on ${name}?`,
    [
      held.length
        ? `Held: ${held.join(', ')}. Release it only if that update is really gone — two updates at once write over each other.`
        : 'No lock is held right now.',
    ],
    'Release lock',
    true,
  );
  if (!ok) return null;
  const reply = await post<SpawnReply>(session, `${session.e(name)}/unlock`, { confirm_token: preview.confirm_token });
  return reply.job_id ?? null;
}

export async function cleanExperiment(session: Session, name: string): Promise<string | null> {
  const preview = await clearBlockers(
    await post<CleanPreview>(session, `${session.e(name)}/clean/preview`),
    (abandon) => post<CleanPreview>(session, `${session.e(name)}/clean/preview`, abandonBody(abandon)),
    'The clean-up',
  );
  if (!preview) return null;
  // The preview is a dry-run job; its log lists what would go.
  const log = h('pre', { class: 'p-log p-mono' }, 'Listing what would be removed…');
  let ended = false;
  const stopWatching = watchJob(session, preview.job_id, (snap) => {
    log.textContent = snap.lines.join('\n') || (snap.status === 'running' ? 'Listing…' : 'Nothing to remove.');
    ended = snap.status !== 'running';
  });
  const ok = await confirmBox(
    `Clean up ${name}?`,
    [
      'Removes stored results that no longer match the experiment’s config. The list below is what would go.',
      log,
    ],
    'Remove',
    true,
  );
  stopWatching();
  if (!ok) return null;
  if (!ended) toast('The list was still loading — confirming anyway.');
  const reply = await post<SpawnReply>(session, `${session.e(name)}/clean`, { confirm_token: preview.confirm_token });
  return reply.job_id ?? null;
}

export { busy };
