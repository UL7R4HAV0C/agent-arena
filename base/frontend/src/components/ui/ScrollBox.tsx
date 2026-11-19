import { useCallback, useEffect, useRef, useState, type HTMLAttributes, type ReactNode } from 'react';
import { cn } from '../../lib/cn';

/** Height-capped scroll area with a soft fade at the bottom edge while there is more to scroll to (no hard-clipped last row). */
export function ScrollBox({ children, className, ...rest }: { children: ReactNode; className?: string } & HTMLAttributes<HTMLDivElement>) {
  const ref = useRef<HTMLDivElement>(null);
  const [end, setEnd] = useState(true);
  const check = useCallback(() => {
    const el = ref.current;
    if (el) setEnd(el.scrollHeight - el.scrollTop - el.clientHeight < 4);
  }, []);
  useEffect(() => {
    check();
    const el = ref.current;
    if (!el || typeof ResizeObserver === 'undefined') return;
    const ro = new ResizeObserver(check);
    ro.observe(el);
    if (el.firstElementChild) ro.observe(el.firstElementChild);
    return () => ro.disconnect();
  }, [check]);
  return <div ref={ref} onScroll={check} className={cn('overflow-y-auto fade-b', end && 'at-end', className)} {...rest}>{children}</div>;
}
