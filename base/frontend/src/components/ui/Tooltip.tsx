import { cloneElement, isValidElement, useCallback, useEffect, useId, useLayoutEffect, useRef, useState, type ReactElement, type ReactNode } from 'react';
import { createPortal } from 'react-dom';

type Pos = { left: number; top: number; place: 'top' | 'bottom' };

/**
 * Tooltip rendered in a portal (position: fixed) so no overflow:hidden card can clip it.
 * Shows on hover and keyboard focus, flips above/below and clamps to the viewport, Escape closes it.
 * The trigger wrapper is focusable only when its child is not already interactive.
 */
export function Tooltip({ text, children, focusable = true }: { text: string; children: ReactNode; focusable?: boolean }) {
  const id = useId();
  const host = useRef<HTMLSpanElement>(null);
  const tip = useRef<HTMLSpanElement>(null);
  const [open, setOpen] = useState(false);
  const [pos, setPos] = useState<Pos | null>(null);

  const place = useCallback(() => {
    const h = host.current, t = tip.current;
    if (!h || !t) return;
    const r = h.getBoundingClientRect();
    const tw = t.offsetWidth, th = t.offsetHeight, m = 8;
    const below = r.bottom + 8 + th <= window.innerHeight - m;
    const top = below ? r.bottom + 8 : Math.max(m, r.top - 8 - th);
    const left = Math.min(Math.max(m, r.left + r.width / 2 - tw / 2), window.innerWidth - tw - m);
    setPos({ left, top, place: below ? 'bottom' : 'top' });
  }, []);

  useLayoutEffect(() => { if (open) place(); else setPos(null); }, [open, place, text]);
  useEffect(() => {
    if (!open) return;
    const close = () => setOpen(false);
    const key = (e: KeyboardEvent) => { if (e.key === 'Escape') setOpen(false); };
    window.addEventListener('scroll', place, true);
    window.addEventListener('resize', place);
    window.addEventListener('keydown', key);
    window.addEventListener('blur', close);
    return () => { window.removeEventListener('scroll', place, true); window.removeEventListener('resize', place); window.removeEventListener('keydown', key); window.removeEventListener('blur', close); };
  }, [open, place]);

  const child = isValidElement(children) ? cloneElement(children as ReactElement<{ 'aria-describedby'?: string }>, { 'aria-describedby': open ? id : undefined }) : children;
  return (
    <span ref={host} className="relative inline-flex [&>*:first-child]:flex-1" tabIndex={focusable ? 0 : undefined}
      onMouseEnter={() => setOpen(true)} onMouseLeave={() => setOpen(false)} onFocus={() => setOpen(true)} onBlur={() => setOpen(false)}>
      {child}
      {open && createPortal(
        <span ref={tip} id={id} role="tooltip" style={{ position: 'fixed', left: pos?.left ?? 0, top: pos?.top ?? 0, visibility: pos ? 'visible' : 'hidden' }}
          className="pointer-events-none z-[1000] w-max max-w-[min(280px,calc(100vw-16px))] rounded-lg bg-ink px-2.5 py-1.5 text-[12px] font-normal leading-snug text-white shadow-lg">{text}</span>,
        document.body)}
    </span>
  );
}
