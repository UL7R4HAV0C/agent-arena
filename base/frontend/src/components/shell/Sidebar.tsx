import { useCallback, useEffect, useRef, useState } from 'react';
import { NavLink, useLocation } from 'react-router-dom';
import { ChevronDown, ChevronsLeft, ChevronsRight, Swords } from 'lucide-react';
import { NAV } from '../../routes';
import { cn } from '../../lib/cn';

const GROUPS: Array<{ title: string; paths: string[] }> = [
  { title: 'Run', paths: ['/overview', '/new', '/live', '/arena', '/coach', '/findings', '/decision', '/result', '/report'] },
  { title: 'Library', paths: ['/agents', '/roles', '/judge', '/prompts', '/playground', '/versions', '/compare', '/analytics', '/label'] },
  { title: 'System', paths: ['/settings'] },
];
const TEAM_DOT: Record<string, string> = { '/arena': 'bg-team-red', '/coach': 'bg-team-red', '/decision': 'bg-accent', '/result': 'bg-accent' };
const KEY = 'arena.sidebar.collapsed';
const GKEY = 'arena.sidebar.groups';
const readPref = () => { try { return localStorage.getItem(KEY) === '1'; } catch { return false; } };
const readGroups = (): string[] => { try { const v: unknown = JSON.parse(localStorage.getItem(GKEY) ?? '[]'); return Array.isArray(v) ? v.filter((x): x is string => typeof x === 'string') : []; } catch { return []; } };
export const TOGGLE_SIDEBAR_EVENT = 'arena:toggle-sidebar';

/** Sidebar state. Wide screens: the stored collapsed/expanded choice. Below 1100px the sidebar is an overlay drawer instead (closed by default). Ctrl/Cmd+B and the palette action toggle either. */
export function useSidebar() {
  const [pref, setPref] = useState(readPref);
  const [drawer, setDrawer] = useState(false);
  const [narrow, setNarrow] = useState(() => typeof window !== 'undefined' && window.matchMedia('(max-width: 1099px)').matches);
  useEffect(() => {
    const mq = window.matchMedia('(max-width: 1099px)');
    const on = () => { setNarrow(mq.matches); setDrawer(false); };
    mq.addEventListener('change', on);
    return () => mq.removeEventListener('change', on);
  }, []);
  const toggle = useCallback(() => {
    if (narrow) { setDrawer((v) => !v); return; }
    setPref((v) => { const n = !v; try { localStorage.setItem(KEY, n ? '1' : '0'); } catch { /* storage blocked: still works for this session */ } return n; });
  }, [narrow]);
  const closeDrawer = useCallback(() => setDrawer(false), []);
  useEffect(() => {
    const key = (e: KeyboardEvent) => { if ((e.ctrlKey || e.metaKey) && !e.altKey && !e.shiftKey && e.key.toLowerCase() === 'b') { e.preventDefault(); toggle(); } };
    document.addEventListener('keydown', key);
    window.addEventListener(TOGGLE_SIDEBAR_EVENT, toggle);
    return () => { document.removeEventListener('keydown', key); window.removeEventListener(TOGGLE_SIDEBAR_EVENT, toggle); };
  }, [toggle]);
  return { collapsed: !narrow && pref, narrow, drawer, toggle, closeDrawer };
}

export function Sidebar({ collapsed, narrow, drawer, onToggle, onClose, dotFor }: { collapsed: boolean; narrow: boolean; drawer: boolean; onToggle: () => void; onClose: () => void; dotFor?: string }) {
  const loc = useLocation();
  const [shut, setShut] = useState<string[]>(readGroups);
  const ref = useRef<HTMLElement>(null);
  const setGroup = (title: string, open: boolean) => setShut((cur) => {
    const n = open ? cur.filter((t) => t !== title) : [...cur.filter((t) => t !== title), title];
    try { localStorage.setItem(GKEY, JSON.stringify(n)); } catch { /* storage blocked */ }
    return n;
  });
  // the group holding the current page opens itself on navigation; a drawer closes
  useEffect(() => {
    const g = GROUPS.find((x) => x.paths.some((p) => loc.pathname.startsWith(p)));
    if (g) setShut((cur) => { if (!cur.includes(g.title)) return cur; const n = cur.filter((t) => t !== g.title); try { localStorage.setItem(GKEY, JSON.stringify(n)); } catch { /* storage blocked */ } return n; });
    onClose();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [loc.pathname]);
  // drawer: out of the tab order and the a11y tree while closed; focus in on open, Esc closes, Tab stays inside
  const hidden = narrow && !drawer;
  useEffect(() => {
    const el = ref.current; if (!el) return;
    if (hidden) el.setAttribute('inert', ''); else el.removeAttribute('inert');
  }, [hidden]);
  useEffect(() => {
    if (!narrow || !drawer) return;
    const el = ref.current; if (!el) return;
    const opener = document.activeElement as HTMLElement | null;
    el.querySelector<HTMLElement>('nav a, nav button')?.focus();
    const h = (e: KeyboardEvent) => {
      if (e.key === 'Escape') { e.preventDefault(); onClose(); return; }
      if (e.key !== 'Tab') return;
      const f = [...el.querySelectorAll<HTMLElement>('a[href], button')].filter((x) => x.offsetParent !== null);
      if (!f.length) return;
      const first = f[0], last = f[f.length - 1];
      if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
      else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
    };
    document.addEventListener('keydown', h);
    return () => { document.removeEventListener('keydown', h); opener?.focus?.(); };
  }, [narrow, drawer, onClose]);
  const rail = collapsed;
  return (
    <>
    {narrow && <div aria-hidden onClick={onClose} className={cn('fixed inset-0 z-[19] bg-black/40 transition-opacity duration-200 motion-reduce:transition-none', drawer ? 'opacity-100' : 'pointer-events-none opacity-0')} data-testid="sidebar-backdrop" />}
    <aside ref={ref} aria-label="Sidebar" data-narrow={narrow || undefined} className={cn('top-0 flex h-screen shrink-0 flex-col border-r border-line bg-surface transition-[width,transform] duration-200 ease-ease motion-reduce:transition-none',
      narrow ? cn('fixed left-0 z-20 w-[260px] shadow-xl', drawer ? 'translate-x-0' : '-translate-x-full') : cn('sticky z-[13]', rail ? 'w-[68px]' : 'w-[232px]'))}>
      <div className={cn('flex h-16 shrink-0 items-center border-b border-line', rail ? 'justify-center' : 'px-5')}>
        <NavLink to="/overview" aria-label="Agent Arena home" className="flex items-center gap-2.5 text-ink no-underline">
          <div aria-hidden className="flex h-[28px] w-[28px] shrink-0 items-center justify-center rounded-lg bg-accent text-white"><Swords size={16} /></div>
          {!collapsed && <div className="whitespace-nowrap font-display text-[16.5px] font-bold tracking-tight">Agent Arena</div>}
        </NavLink>
      </div>
      <nav aria-label="Primary" className="min-h-0 flex-1 overflow-y-auto overflow-x-hidden px-3 py-3">
        {GROUPS.map((g) => {
          const open = rail || !shut.includes(g.title);
          const id = `sb-g-${g.title}`;
          return (
          <div key={g.title} className="mb-3">
            {rail ? <div aria-hidden className="mx-2 mb-1.5 mt-1 border-t border-line first:hidden" /> : (
              <button type="button" onClick={() => setGroup(g.title, !open)} aria-expanded={open} aria-controls={id}
                className="mb-1 flex w-full cursor-pointer items-center justify-between rounded-md border-0 bg-transparent px-2.5 py-1 font-mono text-[10.5px] font-medium uppercase tracking-[0.08em] text-ink-faint transition hover:text-ink">
                <span>{g.title}</span><ChevronDown size={13} aria-hidden className={cn('transition-transform duration-200 motion-reduce:transition-none', !open && '-rotate-90')} />
              </button>
            )}
            <ul id={id} hidden={!open} className="m-0 list-none space-y-0.5 p-0">
              {g.paths.map((p) => {
                const n = NAV.find((x) => x.path === p);
                if (!n) return null;
                const Icon = n.icon;
                return (
                  <li key={n.path}>
                    <NavLink to={n.path} onClick={() => { if (narrow) onClose(); }} title={rail ? n.label : undefined} aria-label={rail ? n.label : undefined}
                      className={cn('relative flex items-center gap-3 whitespace-nowrap rounded-lg py-2 text-[13.5px] font-semibold text-ink-soft no-underline transition duration-150 ease-ease hover:bg-surface-2 hover:text-ink active:scale-[0.98] aria-[current]:bg-accent-tint aria-[current]:text-accent-ink', rail ? 'justify-center px-0' : 'px-2.5')}>
                      <Icon size={17} aria-hidden className="shrink-0" />
                      {!rail && <span>{n.label}</span>}
                      {TEAM_DOT[n.path] && <span aria-hidden className={cn('absolute left-[3px] top-1/2 h-1.5 w-1.5 -translate-y-1/2 rounded-full', TEAM_DOT[n.path])} />}
                      {dotFor === n.path && <span className={cn('absolute h-2 w-2 rounded-full border-2 border-surface bg-amber', rail ? 'right-2 top-1.5' : 'right-2.5 top-1/2 -translate-y-1/2')} aria-label="decision needed" />}
                    </NavLink>
                  </li>
                );
              })}
            </ul>
          </div>
          );
        })}
      </nav>
      {!narrow && (
        <div className="shrink-0 border-t border-line p-3">
          <button type="button" onClick={onToggle} aria-expanded={!rail} aria-keyshortcuts="Control+B Meta+B" aria-label={rail ? 'Expand sidebar' : 'Collapse sidebar'} title={(rail ? 'Expand sidebar' : 'Collapse sidebar') + ' (Ctrl+B)'}
            className={cn('flex w-full cursor-pointer items-center gap-3 rounded-lg border-0 bg-transparent py-2 text-[13px] font-semibold text-ink-soft transition hover:bg-surface-2 hover:text-ink', rail ? 'justify-center px-0' : 'px-2.5')}>
            {rail ? <ChevronsRight size={17} aria-hidden /> : <><ChevronsLeft size={17} aria-hidden /><span>Collapse</span></>}
          </button>
        </div>
      )}
    </aside>
    </>
  );
}
