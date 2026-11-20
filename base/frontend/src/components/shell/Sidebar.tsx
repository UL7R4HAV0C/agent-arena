import { useEffect, useState } from 'react';
import { NavLink } from 'react-router-dom';
import { ChevronsLeft, ChevronsRight, Swords } from 'lucide-react';
import { NAV } from '../../routes';
import { cn } from '../../lib/cn';

const GROUPS: Array<{ title: string; paths: string[] }> = [
  { title: 'Run', paths: ['/overview', '/new', '/live', '/arena', '/findings', '/decision', '/result', '/report'] },
  { title: 'Library', paths: ['/agents', '/prompts', '/playground', '/versions', '/compare', '/analytics', '/label'] },
  { title: 'System', paths: ['/settings'] },
];
const KEY = 'arena.sidebar.collapsed';
const readPref = () => { try { return localStorage.getItem(KEY) === '1'; } catch { return false; } };

/** Collapsed state: the user's stored choice, forced on below 1100px. Shared with the shell so it can size the layout. */
export function useSidebar() {
  const [pref, setPref] = useState(readPref);
  const [narrow, setNarrow] = useState(() => typeof window !== 'undefined' && window.matchMedia('(max-width: 1099px)').matches);
  useEffect(() => {
    const mq = window.matchMedia('(max-width: 1099px)');
    const on = () => setNarrow(mq.matches);
    mq.addEventListener('change', on);
    return () => mq.removeEventListener('change', on);
  }, []);
  const toggle = () => setPref((v) => { const n = !v; try { localStorage.setItem(KEY, n ? '1' : '0'); } catch { /* storage blocked: still works for this session */ } return n; });
  return { collapsed: narrow || pref, narrow, toggle };
}

export function Sidebar({ collapsed, narrow, onToggle, dotFor }: { collapsed: boolean; narrow: boolean; onToggle: () => void; dotFor?: string }) {
  return (
    <aside aria-label="Sidebar" className={cn('sticky top-0 z-[13] flex h-screen shrink-0 flex-col border-r border-line bg-surface transition-[width] duration-200 ease-ease motion-reduce:transition-none', collapsed ? 'w-[68px]' : 'w-[232px]')}>
      <div className={cn('flex h-16 shrink-0 items-center border-b border-line', collapsed ? 'justify-center' : 'px-5')}>
        <NavLink to="/overview" aria-label="Agent Arena home" className="flex items-center gap-2.5 text-ink no-underline">
          <div aria-hidden className="flex h-[28px] w-[28px] shrink-0 items-center justify-center rounded-lg bg-accent text-white"><Swords size={16} /></div>
          {!collapsed && <div className="whitespace-nowrap font-display text-[16.5px] font-bold tracking-tight">Agent Arena</div>}
        </NavLink>
      </div>
      <nav aria-label="Primary" className="min-h-0 flex-1 overflow-y-auto overflow-x-hidden px-3 py-3">
        {GROUPS.map((g) => (
          <div key={g.title} className="mb-3">
            {collapsed ? <div aria-hidden className="mx-2 mb-1.5 mt-1 border-t border-line first:hidden" /> : <div className="mb-1 px-2.5 font-mono text-[10.5px] font-medium uppercase tracking-[0.08em] text-ink-faint">{g.title}</div>}
            <ul className="m-0 list-none space-y-0.5 p-0">
              {g.paths.map((p) => {
                const n = NAV.find((x) => x.path === p);
                if (!n) return null;
                const Icon = n.icon;
                return (
                  <li key={n.path}>
                    <NavLink to={n.path} title={collapsed ? n.label : undefined} aria-label={collapsed ? n.label : undefined}
                      className={cn('relative flex items-center gap-3 whitespace-nowrap rounded-lg py-2 text-[13.5px] font-semibold text-ink-soft no-underline transition duration-150 ease-ease hover:bg-surface-2 hover:text-ink active:scale-[0.98] aria-[current]:bg-accent-tint aria-[current]:text-accent-ink', collapsed ? 'justify-center px-0' : 'px-2.5')}>
                      <Icon size={17} aria-hidden className="shrink-0" />
                      {!collapsed && <span>{n.label}</span>}
                      {dotFor === n.path && <span className={cn('absolute h-2 w-2 rounded-full border-2 border-surface bg-amber', collapsed ? 'right-2 top-1.5' : 'right-2.5 top-1/2 -translate-y-1/2')} aria-label="decision needed" />}
                    </NavLink>
                  </li>
                );
              })}
            </ul>
          </div>
        ))}
      </nav>
      {!narrow && (
        <div className="shrink-0 border-t border-line p-3">
          <button type="button" onClick={onToggle} aria-expanded={!collapsed} aria-label={collapsed ? 'Expand sidebar' : 'Collapse sidebar'} title={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
            className={cn('flex w-full cursor-pointer items-center gap-3 rounded-lg border-0 bg-transparent py-2 text-[13px] font-semibold text-ink-soft transition hover:bg-surface-2 hover:text-ink', collapsed ? 'justify-center px-0' : 'px-2.5')}>
            {collapsed ? <ChevronsRight size={17} aria-hidden /> : <><ChevronsLeft size={17} aria-hidden /><span>Collapse</span></>}
          </button>
        </div>
      )}
    </aside>
  );
}
