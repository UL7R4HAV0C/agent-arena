import type { ReactNode } from 'react';
import { cn } from '../../lib/cn';

const T = {
  warn: 'bg-[color-mix(in_srgb,var(--amber)_10%,var(--surface))]',
  bad: 'bg-[color-mix(in_srgb,var(--flagged)_10%,var(--surface))]',
  ok: 'bg-[color-mix(in_srgb,var(--good)_10%,var(--surface))]',
  info: 'bg-[color-mix(in_srgb,var(--accent)_9%,var(--surface))]',
};
/** Full-width notice strip with optional icon and action buttons (children of `actions`). */
export function Banner({ tone = 'warn', icon, children, actions, className, flush }: { tone?: keyof typeof T; icon?: ReactNode; children: ReactNode; actions?: ReactNode; className?: string; flush?: boolean }) {
  return (
    <div role={tone === 'bad' ? 'alert' : 'status'} className={cn('banner-in flex flex-wrap items-center gap-3.5 border-b border-line px-7 py-2.5 text-[13.5px] max-[900px]:px-3.5', flush && 'rounded-chip border', T[tone], className)}>
      {icon}
      <span className="min-w-0 flex-1">{children}</span>
      {actions && <span className="flex flex-wrap items-center gap-2">{actions}</span>}
    </div>
  );
}
