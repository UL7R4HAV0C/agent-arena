import type { ReactNode } from 'react';
import { Hammer } from 'lucide-react';
import { Card } from './Card';
import { Chip } from './Card';
import { Empty } from './States';
import { cn } from '../../lib/cn';

/** Page wrapper: runs the staggered `rise` entrance on mount. Put `rise` on a container whose children should stagger. */
export function Page({ children, className }: { children: ReactNode; className?: string }) {
  return <div className={cn('page-enter', className)}>{children}</div>;
}

export function PageHead({ kicker, title, children, actions, hero }: { kicker?: ReactNode; title: ReactNode; children?: ReactNode; actions?: ReactNode; hero?: boolean }) {
  return (
    <div className="page-head mb-7 flex flex-wrap items-end gap-x-8 gap-y-4">
      <div className="min-w-0 flex-1">
        {kicker && <div className="mb-2.5 flex flex-wrap items-center gap-2 text-xs font-semibold uppercase tracking-[0.08em] text-accent-ink">{kicker}</div>}
        <h1 className={cn('mb-2 font-display leading-[1.15]', hero ? 'max-w-[20ch] text-[38px] max-[900px]:text-[26px]' : 'text-[32px] max-[900px]:text-[26px]')}>{title}</h1>
        {children && <p className="max-w-[62ch] text-[15px] text-ink-soft">{children}</p>}
      </div>
      {actions && <div className="ml-auto flex max-w-full shrink-0 flex-wrap justify-end gap-2.5">{actions}</div>}
    </div>
  );
}

/** Placeholder body for pages that are still being built by another agent. */
export function BeingBuilt({ name, children }: { name: string; children?: ReactNode }) {
  return (
    <Card tag={<span>being built</span>} tagTone="amber" label={name} className="rise-item">
      <Empty icon={<Hammer size={20} />} title={`${name} is being built`}>
        {children ?? 'This screen is not wired up yet. It will render live data from the API once it ships.'}
      </Empty>
      <div className="flex justify-center"><Chip tone="neutral">placeholder</Chip></div>
    </Card>
  );
}
