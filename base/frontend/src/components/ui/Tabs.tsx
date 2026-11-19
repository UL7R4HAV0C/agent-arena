import type { ReactNode } from 'react';
import { cn } from '../../lib/cn';

export interface TabItem<K extends string = string> { key: K; label: ReactNode; disabled?: boolean }

/** Segmented switch: small pill group, one value selected. (aria-pressed buttons) */
export function Segmented<K extends string>({ items, value, onChange, label, className }: { items: TabItem<K>[]; value: K; onChange: (k: K) => void; label?: string; className?: string }) {
  return (
    <div role="group" aria-label={label} className={cn('inline-flex flex-wrap gap-0.5 rounded-btn border border-line bg-surface-2 p-[3px]', className)}>
      {items.map((it) => (
        <button key={it.key} type="button" disabled={it.disabled} aria-pressed={it.key === value} onClick={() => onChange(it.key)}
          className={cn('cursor-pointer rounded-[7px] px-3 py-1.5 font-mono text-[12.5px] font-semibold transition duration-150 disabled:cursor-not-allowed disabled:opacity-40', it.key === value ? 'bg-surface text-accent-ink shadow-[0_1px_2px_var(--shadow-2)]' : 'text-ink-soft hover:text-ink')}>
          {it.label}
        </button>
      ))}
    </div>
  );
}

/** Tab strip with role=tablist. Render the panel yourself based on `value`. */
export function Tabs<K extends string>({ items, value, onChange, className }: { items: TabItem<K>[]; value: K; onChange: (k: K) => void; className?: string }) {
  return (
    <div role="tablist" className={cn('flex gap-1 border-b border-line', className)}>
      {items.map((it) => (
        <button key={it.key} role="tab" type="button" aria-selected={it.key === value} disabled={it.disabled} onClick={() => onChange(it.key)}
          className={cn('-mb-px cursor-pointer border-b-2 px-3.5 py-2.5 text-[13.5px] font-semibold transition disabled:opacity-40', it.key === value ? 'border-accent text-accent-ink' : 'border-transparent text-ink-soft hover:text-ink')}>
          {it.label}
        </button>
      ))}
    </div>
  );
}

/** On/off switch (the prototype's .flip). */
export function Switch({ on, onChange, label, danger, disabled }: { on: boolean; onChange: (v: boolean) => void; label: string; danger?: boolean; disabled?: boolean }) {
  return (
    <button type="button" role="switch" aria-checked={on} aria-label={label} disabled={disabled} onClick={() => onChange(!on)}
      className={cn('relative h-[26px] w-[46px] shrink-0 cursor-pointer rounded-full border border-line p-0 transition duration-200 ease-ease active:scale-95 disabled:opacity-40', on ? (danger ? 'bg-flagged' : 'bg-accent') : 'bg-surface-2')}>
      <span className={cn('absolute left-0.5 top-0.5 h-5 w-5 rounded-full bg-white shadow-[0_1px_3px_rgba(0,0,0,0.22)] transition-transform duration-[240ms] ease-spring', on && 'translate-x-5')} />
    </button>
  );
}
