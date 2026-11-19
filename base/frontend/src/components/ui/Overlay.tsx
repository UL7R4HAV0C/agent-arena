import { useEffect, useRef, type ReactNode } from 'react';
import { createPortal } from 'react-dom';
import { X } from 'lucide-react';
import { cn } from '../../lib/cn';
import { Button, IconButton } from './Button';

function useEscape(open: boolean, onClose: () => void) {
  useEffect(() => {
    if (!open) return;
    const h = (e: KeyboardEvent) => { if (e.key === 'Escape') onClose(); };
    document.addEventListener('keydown', h);
    return () => document.removeEventListener('keydown', h);
  }, [open, onClose]);
}
function useRestoreFocus(open: boolean, target: React.RefObject<HTMLElement | null>) {
  useEffect(() => {
    if (!open) return;
    const prev = document.activeElement as HTMLElement | null;
    const t = setTimeout(() => target.current?.focus({ preventScroll: true }), 60);
    return () => { clearTimeout(t); try { prev?.focus({ preventScroll: true }); } catch { /* element gone */ } };
  }, [open, target]);
}

const FOCUSABLE = 'a[href],button:not([disabled]),textarea:not([disabled]),input:not([disabled]),select:not([disabled]),[tabindex]:not([tabindex="-1"])';
/** Keeps Tab / Shift+Tab inside `box` while a modal surface is open. */
function useFocusTrap(open: boolean, box: React.RefObject<HTMLElement | null>, enabled = true) {
  useEffect(() => {
    if (!open || !enabled) return;
    const h = (e: KeyboardEvent) => {
      if (e.key !== 'Tab' || !box.current) return;
      const items = [...box.current.querySelectorAll<HTMLElement>(FOCUSABLE)].filter((el) => el.offsetParent !== null || el === document.activeElement);
      if (!items.length) { e.preventDefault(); return; }
      const first = items[0], last = items[items.length - 1], cur = document.activeElement as HTMLElement | null;
      if (!box.current.contains(cur)) { e.preventDefault(); first.focus(); }
      else if (e.shiftKey && cur === first) { e.preventDefault(); last.focus(); }
      else if (!e.shiftKey && cur === last) { e.preventDefault(); first.focus(); }
    };
    document.addEventListener('keydown', h);
    return () => document.removeEventListener('keydown', h);
  }, [open, box, enabled]);
}

/** Right-hand slide-over. `modal` adds a scrim (click closes unless `locked`); non-modal = docked panel (node explainer). */
export function Drawer({ open, onClose, title, children, wide, modal = true, locked, footer }: { open: boolean; onClose: () => void; title: ReactNode; children: ReactNode; wide?: boolean; modal?: boolean; locked?: boolean; footer?: ReactNode }) {
  const closeRef = useRef<HTMLButtonElement>(null);
  const boxRef = useRef<HTMLElement>(null);
  useEscape(open, onClose);
  useRestoreFocus(open, closeRef);
  useFocusTrap(open, boxRef, modal);
  // portal: ancestors with a transform (the `rise` entrance) would otherwise become the containing block of position:fixed
  return createPortal(
    <>
      <div onClick={() => { if (!locked) onClose(); }} aria-hidden className={cn('fixed inset-0 z-40 bg-[rgba(20,21,30,0.32)] transition-opacity duration-[240ms] ease-ease', modal && open ? 'opacity-100' : 'pointer-events-none opacity-0')} />
      <aside ref={boxRef} role="dialog" aria-modal={modal} aria-label={typeof title === 'string' ? title : 'Details'} aria-hidden={!open}
        className={cn('fixed inset-y-0 right-0 z-[41] flex flex-col border-l border-line-strong bg-bg shadow-[-24px_0_48px_-24px_var(--shadow-2)] transition-transform duration-[360ms] ease-spring', wide ? 'w-[min(900px,100vw)]' : 'w-[min(420px,100vw)]', open ? 'visible translate-x-0' : 'invisible translate-x-[104%]')}>
        <div className="flex shrink-0 items-center gap-3 border-b border-line bg-surface px-5 py-3.5">
          <h3 className="flex-1 text-base">{title}</h3>
          <IconButton ref={closeRef} label="Close panel" onClick={onClose}><X size={16} /></IconButton>
        </div>
        <div className="flex-1 overflow-y-auto p-5">{children}</div>
        {footer && <div className="shrink-0 border-t border-line bg-surface px-5 py-3">{footer}</div>}
      </aside>
    </>,
    document.body,
  );
}

/** Centered dialog. */
export function Modal({ open, onClose, title, children, footer }: { open: boolean; onClose: () => void; title: ReactNode; children: ReactNode; footer?: ReactNode }) {
  const closeRef = useRef<HTMLButtonElement>(null);
  const boxRef = useRef<HTMLDivElement>(null);
  useEscape(open, onClose);
  useRestoreFocus(open, closeRef);
  useFocusTrap(open, boxRef);
  if (!open) return null;
  return createPortal(
    <div className="fixed inset-0 z-50 flex items-center justify-center p-4">
      <div className="absolute inset-0 bg-[rgba(20,21,30,0.32)]" onClick={onClose} aria-hidden />
      <div ref={boxRef} role="dialog" aria-modal aria-label={typeof title === 'string' ? title : 'Dialog'} className="banner-in relative flex max-h-[85vh] w-[min(560px,100%)] flex-col overflow-hidden rounded-card border border-line-strong bg-surface shadow-card">
        <div className="flex items-center gap-3 border-b border-line bg-surface-2 px-5 py-3.5"><h3 className="flex-1 text-base">{title}</h3><IconButton ref={closeRef} label="Close dialog" onClick={onClose}><X size={16} /></IconButton></div>
        <div className="overflow-y-auto p-5">{children}</div>
        {footer && <div className="flex justify-end gap-2.5 border-t border-line px-5 py-3">{footer}</div>}
      </div>
    </div>,
    document.body,
  );
}

/** Styled replacement for window.confirm. */
export function ConfirmModal({ open, onClose, onConfirm, title, children, confirmLabel, cancelLabel = 'Cancel', danger, loading }: {
  open: boolean; onClose: () => void; onConfirm: () => void; title: string; children: ReactNode; confirmLabel: string; cancelLabel?: string; danger?: boolean; loading?: boolean;
}) {
  return (
    <Modal open={open} onClose={onClose} title={title}
      footer={<><Button size="sm" onClick={onClose}>{cancelLabel}</Button><Button size="sm" variant={danger ? 'danger' : 'primary'} loading={loading} onClick={onConfirm}>{confirmLabel}</Button></>}>
      <div className="text-sm text-ink-soft">{children}</div>
    </Modal>
  );
}
