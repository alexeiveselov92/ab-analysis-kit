// abkit platform — the hosted `abk serve` web.
//
// Four places, each one question:
//   Experiments — what is going on, and what needs me?  (#/)
//   Metrics     — what did our experiments do to this metric?  (#/metrics/<m>)
//   Plan        — how long would this test take?  (#/plan)
//   Activity    — what ran, what changed, who did it?  (#/activity)
// plus one page per experiment (#/e/<name>/<tab>).
//
// The shell (abkit/serve/web.py) bakes only `{version, api}`; this entry asks
// the server who the caller is (`GET /api/v1/me`), which projects exist and
// the chosen project's board. Buttons follow the caller's roles, but that is
// a convenience: every route checks the role again and refuses with a 403.
//
// Bundled (esbuild → IIFE) to abkit/serve/assets/platform.js, which assigns
// `window.__ABK_PLATFORM__ = { boot }`.

import { RowStore, apiClient, loadBoard, sessionPaths, snapshotClient, type Session } from './api';
import { clear, h, icon, logo, message } from './dom';
import { type Place, parseRoute } from './nav';
import { Dropdown, installTooltips } from './pickers';
import { CSS } from './style';
import type { Me, PlatformConfig, ProjectsReply } from './types';
import { renderActivity } from './views/activity';
import { renderExperiment } from './views/experiment';
import { renderExperiments } from './views/experiments';
import { renderAudiences } from './views/audiences';
import { renderMetrics } from './views/metrics';
import { renderPlan } from './views/plan';

const PLACES: Array<{ id: Place; label: string; href: string; icon: string }> = [
  { id: 'experiments', label: 'Experiments', href: '#/', icon: 'flask' },
  { id: 'metrics', label: 'Metrics', href: '#/metrics', icon: 'chart' },
  { id: 'plan', label: 'Plan', href: '#/plan', icon: 'ruler' },
  { id: 'activity', label: 'Activity', href: '#/activity', icon: 'clock' },
];

function theme(): 'light' | 'dark' {
  return document.documentElement.getAttribute('data-theme') === 'dark' ? 'dark' : 'light';
}

function setTheme(next: 'light' | 'dark'): void {
  document.documentElement.setAttribute('data-theme', next);
  try {
    localStorage.setItem('abk-theme', next);
  } catch {
    /* private mode: the choice lasts this page */
  }
}

function injectStyle(fonts?: Record<string, string>): void {
  if (document.getElementById('p-style')) return;
  const style = document.createElement('style');
  style.id = 'p-style';
  // A saved report is a file: its fonts ride in it as data URIs.
  style.textContent = fonts
    ? CSS.replace(/url\(fonts\/([a-z0-9-]+\.woff2)\)/g, (whole, file: string) => (fonts[file] ? `url(${fonts[file]})` : whole))
    : CSS;
  document.head.appendChild(style);
}

function shell(
  session: Session,
  notice: string | null,
  mount: HTMLElement,
): { main: HTMLElement; mark(place: Place): void } {
  const navLinks = new Map<Place, HTMLElement[]>();
  const navItem = (place: (typeof PLACES)[number], withIcon: boolean): HTMLElement => {
    const a = h('a', { href: place.href }, withIcon ? icon(place.icon, 22) : null, place.label);
    navLinks.set(place.id, [...(navLinks.get(place.id) ?? []), a]);
    return a;
  };
  const themeButton = h('button', {
    type: 'button',
    class: 'p-iconbtn',
    'aria-label': 'Switch between light and dark',
    title: 'Switch between light and dark',
  });
  const paintTheme = (): void => {
    clear(themeButton);
    themeButton.appendChild(icon(theme() === 'dark' ? 'sun' : 'moon'));
  };
  themeButton.addEventListener('click', () => {
    setTheme(theme() === 'dark' ? 'light' : 'dark');
    paintTheme();
  });
  paintTheme();

  const { me, projects } = session;
  let project: HTMLElement;
  if (projects.projects.length > 1) {
    const select = new Dropdown({
      label: 'Project',
      className: 'p-project-drop',
      options: projects.projects.map((listed) => ({ value: listed.name, label: listed.name })),
      value: session.project,
      onChange: (v) => {
        const params = new URLSearchParams(window.location.search);
        params.set('project', v);
        window.location.href = `${window.location.pathname}?${params.toString()}#/`;
      },
    });
    project = select.el;
  } else {
    project = h('span', { class: 'p-project p-mono' }, session.project);
  }
  // who is signed in: initials in a dot, the identity and roles on hover
  const whoTitle =
    me.identity === null
      ? 'No sign-in identity: this page can only read.'
      : `${me.identity} · ${me.roles.length ? me.roles.join(', ') : 'reader'}${me.writes ? '' : ' · this server only reads'}`;
  const initials =
    me.identity === null
      ? '–'
      : (me.identity.split('@')[0].match(/[a-z0-9]+/gi) ?? ['?'])
          .slice(0, 2)
          .map((part) => part[0].toUpperCase())
          .join('');

  const saved = session.saved;
  const header = saved
    ? h(
        'header',
        { class: 'p-header' },
        h(
          'div',
          { class: 'p-header-in' },
          h('span', { class: 'p-brand' }, logo(26), h('span', { class: 'p-brand-name' }, 'abkit')),
          h('span', { class: 'p-project p-mono' }, session.project),
          h('span', { class: 'p-saved-note', title: 'A copy of the experiment page as it was when it was saved. Nothing here updates.' }, `Saved report · ${savedWhen(saved.generated_at)}`),
          h('div', { class: 'p-spacer' }),
          themeButton,
        ),
      )
    : h(
    'header',
    { class: 'p-header' },
    h(
      'div',
      { class: 'p-header-in' },
      h('a', { href: '#/', class: 'p-brand', 'aria-label': 'abkit home' }, logo(26), h('span', { class: 'p-brand-name' }, 'abkit')),
      project,
      h('nav', { class: 'p-nav', 'aria-label': 'Places' }, PLACES.map((place) => navItem(place, false))),
      h('div', { class: 'p-spacer' }),
      h('span', { class: 'p-who p-hide-phone', title: whoTitle, 'aria-label': whoTitle, role: 'img' }, initials),
      themeButton,
      session.can('analyst') && session.proposals
        ? h('a', { href: '#/plan', class: 'p-btn p-btn-primary p-hide-phone' }, icon('plus', 16), 'New experiment')
        : null,
    ),
  );
  const main = h('main', { class: 'p-main', id: 'p-main', tabindex: '-1' });
  const dock = saved ? null : h('nav', { class: 'p-dock', 'aria-label': 'Places' }, PLACES.map((place) => navItem(place, true)));
  const app = h(
    'div',
    { class: 'p-app' },
    header,
    notice ? h('div', { class: 'p-notice', role: 'status' }, h('div', null, notice)) : null,
    main,
    dock,
  );
  clear(mount);
  mount.appendChild(app);
  installTooltips(app);
  return {
    main,
    mark(place: Place): void {
      for (const [id, links] of navLinks) {
        for (const a of links) {
          if (id === place) a.setAttribute('aria-current', 'page');
          else a.removeAttribute('aria-current');
        }
      }
    },
  };
}

function savedWhen(iso: string): string {
  const at = new Date(iso);
  if (Number.isNaN(at.getTime())) return iso;
  return at.toLocaleString(undefined, { day: 'numeric', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit' });
}

async function boot(config: PlatformConfig, mount: HTMLElement): Promise<void> {
  injectStyle(config.fonts);
  const snap = config.snapshot ?? null;
  const api = snap ? snapshotClient(snap.replies) : apiClient(config.api);
  if (snap) {
    // a saved report opens on its experiment, whatever the file's name or hash
    const own = `#/e/${encodeURIComponent(snap.experiment)}`;
    if (!window.location.hash.startsWith(own)) history.replaceState(null, '', own);
  }
  mount.textContent = 'Loading…';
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
  const asked = snap ? snap.project : new URLSearchParams(window.location.search).get('project');
  const known = projects.projects.map((listed) => listed.name);
  const project = asked !== null && known.includes(asked) ? asked : (projects.default_project ?? known[0]);
  let notice: string | null =
    asked !== null && !known.includes(asked)
      ? `This server has no project named “${asked}” — showing ${project}.`
      : null;
  if (!notice && me.writes && me.identity === null) {
    notice = 'The sign-in proxy sent no identity, so this page can only read.';
  }
  let board;
  try {
    board = await loadBoard(api, project);
  } catch (err) {
    mount.textContent = `Could not load project ${project}: ${message(err)}`;
    return;
  }
  const paths = sessionPaths(project);
  // a role grants an action only where the server writes: a read-only server
  // names the role, and every action route would refuse it anyway
  const has = (role: 'analyst' | 'operator' | 'admin'): boolean =>
    me.writes && me.identity !== null && me.roles.includes(role);
  const session: Session = {
    api,
    me,
    projects,
    project,
    board,
    rows: new RowStore(api, paths.e, board.initial_window),
    p: paths.p,
    e: paths.e,
    can: (role) => me.writes && has(role),
    proposals: me.writes && me.config_writes !== null && has('analyst'),
    reloadBoard: async () => {
      session.board = await loadBoard(api, project);
    },
    saved: snap ? { experiment: snap.experiment, generated_at: snap.generated_at } : null,
  };

  const frame = shell(session, notice, mount);
  let current: (() => void) | null = null;
  const render = (): void => {
    let route = parseRoute(window.location.hash);
    if (snap && (route.place !== 'experiments' || route.parts[0] !== snap.experiment)) {
      // a link inside a saved report leads nowhere else: stay on its experiment
      history.replaceState(null, '', `#/e/${encodeURIComponent(snap.experiment)}`);
      route = parseRoute(window.location.hash);
    }
    // Audiences live under Metrics (a toggle on that page), not in the nav.
    frame.mark(route.place === 'audiences' ? 'metrics' : route.place);
    // each place reads at the width its mockup drew
    const width =
      route.place === 'plan'
        ? 'p-w-plan'
        : route.place === 'activity'
          ? 'p-w-activity'
          : route.place === 'experiments' && route.parts.length > 0
            ? 'p-w-experiment'
            : '';
    frame.main.className = `p-main ${width}`.trim();
    if (current) current();
    current = null;
    clear(frame.main);
    const view =
      route.place === 'metrics'
        ? renderMetrics
        : route.place === 'audiences'
          ? renderAudiences
          : route.place === 'plan'
          ? renderPlan
          : route.place === 'activity'
            ? renderActivity
            : route.parts.length > 0
              ? renderExperiment
              : renderExperiments;
    const cleanup = view(session, route, frame.main);
    current = typeof cleanup === 'function' ? cleanup : null;
  };
  let lastPath = '';
  window.addEventListener('hashchange', () => {
    const path = window.location.hash.split('?')[0];
    render();
    if (path !== lastPath) window.scrollTo(0, 0);
    lastPath = path;
  });
  lastPath = window.location.hash.split('?')[0];
  render();
}

(window as unknown as { __ABK_PLATFORM__: { boot: typeof boot } }).__ABK_PLATFORM__ = { boot };
