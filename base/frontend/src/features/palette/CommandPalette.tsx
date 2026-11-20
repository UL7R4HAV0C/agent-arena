/** Ctrl/Cmd+K palette: pages, recent runs (GET /runs), agent versions (GET /agents), quick actions. ARIA combobox + listbox, focus held in the input. */
import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { createPortal } from 'react-dom';
import { useNavigate } from 'react-router-dom';
import { Bell, BellOff, BookMarked, CirclePlus, FlaskConical, LogOut, Keyboard, OctagonX, PanelLeft, Search, Swords } from 'lucide-react';
import { NAV } from '../../routes';
import { useAdminStatus, useAgents, useRuns } from '../../api/hooks';
import { setActiveRunId } from '../../state/activeRun';
import { TOGGLE_SIDEBAR_EVENT } from '../../components/shell/Sidebar';
import { STATUS_LABEL } from '../../components/shell/status';
import { useToast } from '../../components/ui';
import { cn } from '../../lib/cn';
import { shortDate } from './util';
import { enterDemo, exitDemo, isDemo } from '../demo/store';
import { disableDesktop, enableDesktop, useDesktopState } from '../notify/store';

interface Cmd { id: string; group: 'Actions' | 'Pages' | 'Runs' | 'Agent versions'; label: string; hint?: string; icon: ReactNode; keywords?: string; run: () => void }

/** every query word must match somewhere; label hits and prefix hits rank higher */
function score(c: Cmd, q: string): number {
  if (!q) return 1;
  const label = c.label.toLowerCase(), hay = `${label} ${c.hint ?? ''} ${c.keywords ?? ''}`.toLowerCase();
  let s = 0;
  for (const w of q.toLowerCase().split(/\s+/).filter(Boolean)) {
    if (label.startsWith(w)) s += 4; else if (label.includes(w)) s += 3; else if (hay.includes(w)) s += 1; else return 0;
  }
  return s;
}

export function CommandPalette({ open, onClose, onHelp }: { open: boolean; onClose: () => void; onHelp: () => void }) {
  const nav = useNavigate();
  const { toast } = useToast();
  const runs = useRuns({ enabled: open });
  const agents = useAgents();
  const admin = useAdminStatus();
  const desktop = useDesktopState();
  const [q, setQ] = useState('');
  const [idx, setIdx] = useState(0);
  const input = useRef<HTMLInputElement>(null);
  const list = useRef<HTMLUListElement>(null);

  useEffect(() => {
    if (!open) return;
    setQ(''); setIdx(0);
    const prev = document.activeElement as HTMLElement | null;
    const t = setTimeout(() => input.current?.focus(), 30);
    return () => { clearTimeout(t); try { prev?.focus({ preventScroll: true }); } catch { /* gone */ } };
  }, [open]);

  const cmds = useMemo<Cmd[]>(() => {
    const go = (p: string) => () => nav(p);
    const out: Cmd[] = [
      { id: 'a-new', group: 'Actions', label: 'New run', hint: 'start a red + blue team run', icon: <CirclePlus size={16} />, run: go('/new') },
      { id: 'a-kill', group: 'Actions', label: admin.data ? `Kill switch: ${admin.data.killed ? 'ENGAGED' : 'off, LLM calls enabled'}` : 'Kill switch status', hint: 'open settings', keywords: 'kill switch halt', icon: <OctagonX size={16} />, run: go('/settings') },
      { id: 'a-sidebar', group: 'Actions', label: 'Toggle sidebar', hint: 'Ctrl B', keywords: 'navigation menu collapse expand', icon: <PanelLeft size={16} />, run: () => { window.dispatchEvent(new Event(TOGGLE_SIDEBAR_EVENT)); } },
      { id: 'a-help', group: 'Actions', label: 'Keyboard shortcuts', hint: '?', icon: <Keyboard size={16} />, run: onHelp },
    ];
    out.unshift(isDemo()
      ? { id: 'a-demo-exit', group: 'Actions', label: 'Exit demo', hint: 'back to live data', keywords: 'demo recorded leave', icon: <LogOut size={16} />, run: exitDemo }
      : { id: 'a-demo', group: 'Actions', label: 'Watch the demo run', hint: 'recorded run, no API keys', keywords: 'demo recorded offline sample', icon: <FlaskConical size={16} />, run: () => enterDemo() });
    if (desktop === 'off') out.push({ id: 'a-notif', group: 'Actions', label: 'Enable desktop notifications', hint: 'asks the browser for permission', icon: <Bell size={16} />, run: () => { void enableDesktop().then((s) => toast(s === 'on' ? 'Desktop notifications on' : s === 'denied' ? 'The browser blocked notifications' : 'Notifications not enabled', { tone: s === 'on' ? 'info' : 'bad' })); } });
    if (desktop === 'on') out.push({ id: 'a-notif-off', group: 'Actions', label: 'Disable desktop notifications', icon: <BellOff size={16} />, run: () => { disableDesktop(); toast('Desktop notifications off'); } });
    for (const n of NAV) out.push({ id: `p-${n.path}`, group: 'Pages', label: n.label, hint: n.path.slice(1), icon: <n.icon size={16} />, run: go(n.path) });
    for (const r of (runs.data ?? []).slice(0, 8)) {
      out.push({ id: `r-${r.id}`, group: 'Runs', label: `${r.current_version} · ${STATUS_LABEL[r.status]}`, hint: `${r.id.slice(0, 8)} · ${shortDate(r.started_at)}`, keywords: `run ${r.id} ${r.start_version}`, icon: <Swords size={16} />, run: () => { setActiveRunId(r.id); nav('/live'); } });
    }
    for (const a of agents.data ?? []) out.push({ id: `v-${a.id}`, group: 'Agent versions', label: a.id, hint: `${a.words} words · ${a.status}`, keywords: 'version agent prompt', icon: <BookMarked size={16} />, run: go('/prompts') });
    return out;
  }, [nav, admin.data, desktop, runs.data, agents.data, onHelp, toast]);

  const shown = useMemo(() => cmds.map((c) => ({ c, s: score(c, q) })).filter((x) => x.s > 0).sort((a, b) => (q ? b.s - a.s : 0)).map((x) => x.c), [cmds, q]);
  const pos = Math.min(idx, Math.max(0, shown.length - 1));
  useEffect(() => { list.current?.querySelector('[aria-selected="true"]')?.scrollIntoView({ block: 'nearest' }); }, [pos, shown]);

  if (!open) return null;
  const choose = (c?: Cmd) => { if (!c) return; onClose(); setTimeout(c.run, 0); };
  const onKey = (e: React.KeyboardEvent) => {
    if (e.key === 'ArrowDown') { e.preventDefault(); setIdx((pos + 1) % Math.max(1, shown.length)); }
    else if (e.key === 'ArrowUp') { e.preventDefault(); setIdx((pos - 1 + shown.length) % Math.max(1, shown.length)); }
    else if (e.key === 'Home') { e.preventDefault(); setIdx(0); }
    else if (e.key === 'End') { e.preventDefault(); setIdx(shown.length - 1); }
    else if (e.key === 'Enter') { e.preventDefault(); choose(shown[pos]); }
    else if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); onClose(); }
    else if (e.key === 'Tab') e.preventDefault(); // focus trap: the input is the only stop
  };
  let lastGroup = '';
  return createPortal(
    <div className="fixed inset-0 z-[70] flex items-start justify-center p-4 pt-[12vh]" onKeyDown={onKey}>
      <div className="absolute inset-0 bg-[rgba(20,21,30,0.38)]" onClick={onClose} aria-hidden />
      <div role="dialog" aria-modal aria-label="Command palette" className="banner-in relative flex max-h-[min(520px,76vh)] w-[min(600px,100%)] flex-col overflow-hidden rounded-card border border-line-strong bg-surface shadow-card">
        <div className="flex items-center gap-3 border-b border-line px-4 py-3">
          <Search size={17} aria-hidden className="text-ink-faint" />
          <input ref={input} value={q} onChange={(e) => { setQ(e.target.value); setIdx(0); }} role="combobox" aria-expanded aria-controls="pal-list" aria-autocomplete="list" aria-activedescendant={shown[pos] ? `pal-${shown[pos].id}` : undefined}
            aria-label="Search pages, runs, agent versions and actions" placeholder="Jump to a page, run, agent version or action" autoComplete="off" spellCheck={false}
            className="min-w-0 flex-1 border-none bg-transparent text-[15px] text-ink outline-none placeholder:text-ink-faint" />
          <kbd className="rounded-md border border-line-strong bg-surface-2 px-1.5 py-0.5 font-mono text-[11px] text-ink-soft">Esc</kbd>
        </div>
        <ul ref={list} id="pal-list" role="listbox" aria-label="Results" className="m-0 min-h-[60px] flex-1 list-none overflow-y-auto p-2">
          {shown.length === 0 && <li role="presentation" className="px-3 py-8 text-center text-[13.5px] text-ink-soft">Nothing matches "{q}".</li>}
          {shown.map((c, i) => {
            const head = c.group !== lastGroup ? c.group : null;
            lastGroup = c.group;
            return (
              <li key={c.id} role="presentation">
                {head && !q && <div className="px-3 pb-1 pt-2.5 text-[11px] font-semibold uppercase tracking-[0.08em] text-ink-faint">{head}</div>}
                <div id={`pal-${c.id}`} role="option" aria-selected={i === pos} onMouseMove={() => setIdx(i)} onClick={() => choose(c)}
                  className={cn('flex cursor-pointer items-center gap-3 rounded-lg px-3 py-2 text-[13.5px]', i === pos ? 'bg-accent-tint text-accent-ink' : 'text-ink')}>
                  <span aria-hidden className="text-ink-soft">{c.icon}</span>
                  <span className="min-w-0 flex-1 truncate font-medium">{c.label}</span>
                  {q && <span className="shrink-0 text-[11px] uppercase tracking-wide text-ink-faint">{c.group}</span>}
                  {c.hint && <span className="max-w-[40%] shrink-0 truncate font-mono text-[11.5px] text-ink-faint">{c.hint}</span>}
                </div>
              </li>
            );
          })}
        </ul>
        <div className="flex items-center gap-4 border-t border-line bg-surface-2 px-4 py-2 text-[11.5px] text-ink-faint" aria-hidden>
          <span>Up / Down move</span><span>Enter open</span><span>Esc close</span><span className="ml-auto">? shortcuts</span>
        </div>
      </div>
    </div>,
    document.body,
  );
}
