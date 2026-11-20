import type { ReactNode } from 'react';
import { cn } from '../../lib/cn';

export type Tone = 'good' | 'flagged' | 'amber' | 'accent' | 'neutral' | 'crit' | 'high' | 'medium' | 'low' | 'red' | 'blue';
const TONE: Record<Tone, string> = {
  good: 'text-good bg-good-tint',
  flagged: 'text-flagged bg-flagged-tint',
  amber: 'text-amber bg-amber-tint',
  red: 'text-team-red bg-team-red-tint',
  blue: 'text-team-blue bg-team-blue-tint',
  accent: 'text-accent-ink bg-accent-tint',
  neutral: 'text-ink-faint bg-surface border border-line',
  crit: 'text-white bg-flagged',
  high: 'text-flagged bg-flagged-tint',
  medium: 'text-amber bg-amber-tint',
  low: 'text-ink-soft bg-surface-2 border border-line',
};

/** Small mono pill ("tag" in the prototype). `live` adds the pulsing dot. */
export function Chip({ tone = 'neutral', dot, live, icon, children, className, title }: { tone?: Tone; dot?: boolean; live?: boolean; icon?: ReactNode; children: ReactNode; className?: string; title?: string }) {
  return (
    <span title={title} className={cn('inline-flex items-center gap-1.5 whitespace-nowrap rounded-full px-2.5 py-1 font-mono text-[11px] font-semibold tracking-[0.02em]', TONE[tone], className)}>
      {icon}
      {(dot || live) && <span aria-hidden className={cn('h-[5px] w-[5px] rounded-full bg-current', live && 'dot-live')} />}
      {children}
    </span>
  );
}

/** Severity -> Chip tone. */
export const severityTone = (s?: string): Tone => (s === 'critical' ? 'crit' : s === 'high' ? 'high' : s === 'medium' ? 'medium' : 'low');

/** Flat bordered card with a tag + mono label header (the editorial look). */
export function Card({ tag, tagTone = 'neutral', label, actions, children, className, bodyClassName, flush, armed }: {
  tag?: ReactNode; tagTone?: Tone; label?: ReactNode; actions?: ReactNode; children?: ReactNode; className?: string; bodyClassName?: string; flush?: boolean; armed?: boolean;
}) {
  const head = tag || label || actions;
  return (
    <section className={cn('overflow-hidden rounded-card border border-line bg-surface shadow-card', armed && 'border-flagged/30', className)}>
      {head && (
        <header className={cn('flex flex-wrap items-center justify-between gap-3 border-b border-line px-[18px] py-[13px]', armed ? 'bg-flagged-tint' : 'bg-surface-2')}>
          <div className="flex items-center gap-2.5">{tag && <Chip tone={tagTone}>{tag}</Chip>}</div>
          <div className="flex items-center gap-3">
            {label && <span className="font-mono text-[11px] text-ink-faint">{label}</span>}
            {actions}
          </div>
        </header>
      )}
      <div className={cn(flush ? 'p-0' : 'px-[22px] pb-[22px] pt-5', bodyClassName)}>{children}</div>
    </section>
  );
}

/** Stat chip: big mono number + label (+ small detail). */
export function Stat({ value, label, detail, tone, className, title }: { value: ReactNode; label: ReactNode; detail?: ReactNode; tone?: 'accent' | 'good' | 'bad'; className?: string; title?: string }) {
  return (
    <div title={title} className={cn('flex flex-wrap items-baseline gap-x-[9px] gap-y-0.5 rounded-chip border border-line bg-surface px-[18px] py-3 shadow-chip transition duration-200 ease-ease hover:-translate-y-0.5 hover:shadow-lift', className)}>
      <span className={cn('font-mono text-[19px] font-semibold tracking-tight', tone === 'accent' && 'text-accent-ink', tone === 'good' && 'text-good', tone === 'bad' && 'text-flagged')}>{value}</span>
      <span className="text-[12.5px] text-ink-soft">{label}</span>
      {detail && <span className="ml-0.5 font-mono text-[11.5px] text-ink-faint">{detail}</span>}
    </div>
  );
}

export const StatRow = ({ children, className }: { children: ReactNode; className?: string }) => <div className={cn('mb-6 grid grid-cols-[repeat(auto-fit,minmax(170px,1fr))] gap-3', className)}>{children}</div>;
