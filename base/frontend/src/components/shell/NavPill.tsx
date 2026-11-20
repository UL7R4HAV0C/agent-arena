import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { NavLink, useLocation } from 'react-router-dom';
import { NAV } from '../../routes';
import { cn } from '../../lib/cn';
import { usePresenter } from '../../features/presenter/store';

/** Primary nav with the sliding accent pill (width + position animate with the spring curve). */
export function NavPill({ dotFor }: { dotFor?: string }) {
  const loc = useLocation();
  const presenter = usePresenter();
  const ref = useRef<HTMLElement>(null);
  const [box, setBox] = useState<{ left: number; width: number } | null>(null);
  const measure = () => {
    const a = ref.current?.querySelector<HTMLElement>('a[aria-current]');
    if (a) setBox({ left: a.offsetLeft, width: a.offsetWidth }); else setBox(null);
  };
  useLayoutEffect(measure, [loc.pathname]);
  useEffect(() => {
    const t = setTimeout(measure, 120); // after the active label expands
    window.addEventListener('resize', measure);
    void document.fonts?.ready.then(measure);
    return () => { clearTimeout(t); window.removeEventListener('resize', measure); };
  }, [loc.pathname]);
  return (
    <nav ref={ref} aria-label="Primary" className="topnav relative flex min-w-0 flex-1 items-center gap-0.5">
      <span aria-hidden className="pointer-events-none absolute left-0 top-0 h-full rounded-full bg-accent-tint transition-[transform,width,opacity] duration-[360ms] ease-spring motion-reduce:transition-none"
        style={{ transform: `translateX(${box?.left ?? 0}px)`, width: box?.width ?? 0, opacity: box ? 1 : 0 }} />
      {NAV.map((n, i) => {
        if (presenter && n.path === '/settings') return null; // secondary chrome
        const Icon = n.icon;
        return (
          <NavLink key={n.path} to={n.path} title={n.label}
            className={cn('relative z-[1] flex items-center gap-[7px] whitespace-nowrap rounded-full px-[11px] py-2 text-[13px] font-semibold text-ink-soft transition duration-150 ease-ease hover:text-ink active:scale-[0.96] aria-[current]:text-accent-ink')}>
            <Icon size={16} aria-hidden />
            <span className="label">{n.label}</span>
            <span className="n font-mono text-[10px] font-medium text-accent-ink opacity-70">{String(i + 1).padStart(2, '0')}</span>
            {dotFor === n.path && <span className="absolute right-1 top-1 h-2 w-2 rounded-full border-2 border-surface bg-amber" aria-label="decision needed" />}
          </NavLink>
        );
      })}
    </nav>
  );
}
