/** Mounted once in the shell: global keys, command palette, help dialog, notifier. `HeaderTools` are the two header buttons. */
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { useNavigate } from 'react-router-dom';
import { Clapperboard, Command, LogOut } from 'lucide-react';
import { enterDemo, exitDemo, isDemo } from '../demo/store';
import { CommandPalette } from './CommandPalette';
import { HelpDialog } from './HelpDialog';
import { GO_KEYS, isTyping } from './shortcuts';
import { Notifier } from '../notify/Notifier';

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

/** Header buttons: palette launcher. */
export function HeaderTools() {
  const { openPalette } = useContext(Ctx);
  const btn = 'flex h-9 shrink-0 cursor-pointer items-center gap-2 rounded-full border border-line bg-surface-2 px-3 text-[12.5px] font-semibold text-ink-soft transition hover:border-ink/20 hover:text-ink active:scale-[0.96]';
  const demo = isDemo();
  return (
    <>
      <button
        type="button"
        onClick={() => (demo ? exitDemo() : enterDemo('/overview'))}
        aria-label={demo ? 'Exit demo and return to the live app' : 'Open the recorded demo run (use this if something breaks)'}
        title={demo ? 'Exit demo: back to the live app' : 'Recorded demo run: works offline, no API keys. Use it if something breaks.'}
        data-testid="demo-icon-button"
        className="flex h-9 w-9 shrink-0 cursor-pointer items-center justify-center rounded-full border border-line bg-surface-2 text-ink-soft transition hover:border-ink/20 hover:text-ink focus-visible:outline-2"
      >
        {demo ? <LogOut size={15} aria-hidden /> : <Clapperboard size={15} aria-hidden />}
      </button>
      <button type="button" onClick={openPalette} aria-label="Open command palette" aria-keyshortcuts="Control+K Meta+K" className={btn}>
        <Command size={14} aria-hidden /><span className="max-[1180px]:hidden">Search</span><kbd className="font-mono text-[10.5px] text-ink-faint max-[1180px]:hidden">Ctrl K</kbd>
      </button>
    </>
  );
}
