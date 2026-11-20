import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { cn } from '../../lib/cn';

interface ToastItem { id: number; message: string; tone: 'info' | 'bad'; action?: { label: string; onClick: () => void } }
interface ToastApi { toast: (message: string, opts?: { tone?: 'info' | 'bad'; action?: ToastItem['action']; ms?: number }) => void }
const Ctx = createContext<ToastApi>({ toast: () => {} });
export const useToast = () => useContext(Ctx);

export function ToastProvider({ children }: { children: ReactNode }) {
  const [items, setItems] = useState<ToastItem[]>([]);
  const seq = useRef(0);
  const timers = useRef(new Set<ReturnType<typeof setTimeout>>());
  useEffect(() => { const t = timers.current; return () => { t.forEach(clearTimeout); t.clear(); }; }, []);
  const toast = useCallback<ToastApi['toast']>((message, opts) => {
    const id = ++seq.current;
    setItems((x) => [...x, { id, message, tone: opts?.tone ?? 'info', action: opts?.action }]);
    const h = setTimeout(() => { timers.current.delete(h); setItems((x) => x.filter((t) => t.id !== id)); }, opts?.ms ?? 5200);
    timers.current.add(h);
  }, []);
  const api = useMemo(() => ({ toast }), [toast]);
  return (
    <Ctx.Provider value={api}>
      {children}
      <div aria-live="polite" className="fixed bottom-5 left-5 z-[60] flex max-w-[min(420px,calc(100vw-40px))] flex-col gap-2">
        {items.map((t) => (
          <div key={t.id} role="status" className={cn('flex items-center gap-2.5 rounded-xl px-3.5 py-[11px] text-[13px] text-white shadow-[0_14px_30px_-14px_rgba(0,0,0,.5)]', t.tone === 'bad' ? 'bg-flagged' : 'bg-ink')} style={{ animation: 'toast-in 320ms var(--ease) both' }}>
            <span>{t.message}</span>
            {t.action && <button type="button" className="cursor-pointer border-none bg-transparent p-0 text-[13px] font-semibold text-[#9cc8ff]" onClick={t.action.onClick}>{t.action.label}</button>}
          </div>
        ))}
      </div>
    </Ctx.Provider>
  );
}
