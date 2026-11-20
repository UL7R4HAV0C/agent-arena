import { cloneElement, useCallback, useEffect, useId, useRef, useState, type ReactElement } from 'react';
import { createPortal } from 'react-dom';

/** Hover/focus tooltip rendered in a portal on document.body, so no card or scroll box can clip it. The child must accept ref-less DOM props. */
export function PortalTip({ text, children }: { text?: ReactElement | string | null; children: ReactElement<Record<string, unknown>> }) {
  const id = useId();
  const [pos, setPos] = useState<{ x: number; y: number; below: boolean } | null>(null);
  const el = useRef<Element | null>(null);
  const show = useCallback((target: Element) => {
    el.current = target;
    const r = target.getBoundingClientRect();
    const below = r.top < 90;
    setPos({ x: Math.min(Math.max(r.left + r.width / 2, 140), window.innerWidth - 140), y: below ? r.bottom + 8 : r.top - 8, below });
  }, []);
  const hide = useCallback(() => setPos(null), []);
  useEffect(() => {
    if (!pos) return;
    const h = (e: KeyboardEvent) => { if (e.key === 'Escape') setPos(null); };
    window.addEventListener('scroll', hide, true);
    document.addEventListener('keydown', h);
    return () => { window.removeEventListener('scroll', hide, true); document.removeEventListener('keydown', h); };
  }, [pos, hide]);
  if (!text) return children;
  const p = children.props as { onMouseEnter?: (e: React.MouseEvent) => void; onMouseLeave?: (e: React.MouseEvent) => void; onFocus?: (e: React.FocusEvent) => void; onBlur?: (e: React.FocusEvent) => void };
  return (
    <>
      {cloneElement(children, {
        'aria-describedby': pos ? id : undefined,
        onMouseEnter: (e: React.MouseEvent) => { p.onMouseEnter?.(e); show(e.currentTarget); },
        onMouseLeave: (e: React.MouseEvent) => { p.onMouseLeave?.(e); hide(); },
        onFocus: (e: React.FocusEvent) => { p.onFocus?.(e); show(e.currentTarget); },
        onBlur: (e: React.FocusEvent) => { p.onBlur?.(e); hide(); },
      })}
      {pos && createPortal(
        <div id={id} role="tooltip" style={{ left: pos.x, top: pos.y, transform: `translate(-50%, ${pos.below ? '0' : '-100%'})` }}
          className="pointer-events-none fixed z-[10000] w-max max-w-[280px] rounded-lg bg-ink px-2.5 py-1.5 text-[12px] font-normal leading-snug text-white shadow-lg">{text}</div>,
        document.body,
      )}
    </>
  );
}
