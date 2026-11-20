/** Mounted once in the shell: global keys, command palette, help dialog, notifier. `HeaderTools` are the two header buttons. */
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { useNavigate } from 'react-router-dom';
import { Command, MonitorPlay } from 'lucide-react';
import { CommandPalette } from './CommandPalette';
import { HelpDialog } from './HelpDialog';
import { GO_KEYS, isTyping } from './shortcuts';
import { Notifier } from '../notify/Notifier';
import { togglePresenter, usePresenter } from '../presenter/store';
import { cn } from '../../lib/cn';

const Ctx = createContext<{ openPalette: () => void }>({ openPalette: () => {} });

export function GlobalUiProvider({ children }: { children: ReactNode }) {
  const nav = useNavigate();
  const [pal, setPal] = useState(false);
  const [help, setHelp] = useState(false);
  const goAt = useRef(0);
  const modalOpen = pal || help;

  useEffect(() => {
    const h = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && !e.altKey && e.key.toLowerCase() === 'k') { e.preventDefault(); setHelp(false); setPal((v) => !v); return; }
      if (e.ctrlKey || e.metaKey || e.altKey || e.defaultPrevented || isTyping(e.target) || pal) return;
      if (document.querySelector('[role="dialog"][aria-modal="true"]') && !help) return; // another modal owns the keyboard
      const k = e.key;
      if (k === '?') { e.preventDefault(); setHelp((v) => !v); return; }
      if (help) return;
      if (k === 'p' || k === 'P') { togglePresenter(); return; }
      if (k === 'g' || k === 'G') { goAt.current = Date.now(); return; }
      if (Date.now() - goAt.current < 1200) {
        const t = GO_KEYS.find((x) => x.key === k.toLowerCase());
        goAt.current = 0;
        if (t) { e.preventDefault(); nav(t.path); }
      }
    };
    document.addEventListener('keydown', h);
    return () => document.removeEventListener('keydown', h);
  }, [nav, pal, help]);

  const openPalette = useCallback(() => setPal(true), []);
  const closePal = useCallback(() => setPal(false), []);
  const openHelp = useCallback(() => setHelp(true), []);
  const closeHelp = useCallback(() => setHelp(false), []);
  const api = useMemo(() => ({ openPalette }), [openPalette]);
  return (
    <Ctx.Provider value={api}>
      {children}
      <CommandPalette open={pal} onClose={closePal} onHelp={openHelp} />
      <HelpDialog open={help} onClose={closeHelp} />
      <Notifier />
      <span hidden data-modal-open={modalOpen} />
    </Ctx.Provider>
  );
}

/** Header buttons: palette launcher and presenter toggle. */
export function HeaderTools() {
  const { openPalette } = useContext(Ctx);
  const on = usePresenter();
  const btn = 'flex h-9 shrink-0 cursor-pointer items-center gap-2 rounded-full border border-line bg-surface-2 px-3 text-[12.5px] font-semibold text-ink-soft transition hover:border-ink/20 hover:text-ink active:scale-[0.96]';
  return (
    <>
      <button type="button" onClick={openPalette} aria-label="Open command palette" aria-keyshortcuts="Control+K Meta+K" className={btn}>
        <Command size={14} aria-hidden /><span className="max-[1180px]:hidden">Search</span><kbd className="font-mono text-[10.5px] text-ink-faint max-[1180px]:hidden">Ctrl K</kbd>
      </button>
      <button type="button" onClick={togglePresenter} aria-pressed={on} aria-label="Presenter mode" aria-keyshortcuts="P" title="Presenter mode (P)"
        className={cn(btn, on && 'border-accent/40 bg-accent-tint text-accent-ink')}>
        <MonitorPlay size={14} aria-hidden /><span className="max-[1280px]:hidden">Present</span>
      </button>
    </>
  );
}
