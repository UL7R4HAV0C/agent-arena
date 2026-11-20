import { Check, TriangleAlert } from 'lucide-react';
import { Link } from 'react-router-dom';
import { cn } from '../lib/cn';

export type StepTone = 'good' | 'bad' | 'warn' | 'accent' | 'neutral';
export interface StepItem { key: string; label: string; subtitle: string; tone: StepTone; to: string }
const SUB: Record<StepTone, string> = { good: 'text-good', bad: 'text-flagged', warn: 'text-amber', accent: 'text-accent-ink', neutral: 'text-ink-faint' };
const MARK: Record<StepTone, string> = { good: 'bg-good text-white', bad: 'bg-flagged text-white', warn: 'bg-amber text-white', accent: 'bg-accent text-white', neutral: 'border border-line-strong bg-surface-2 text-ink-faint' };

/** Compact 5-step strip with a verdict-coloured subtitle per step. `current` is the key of the page that is open. */
export function Stepper({ steps, current, label = 'Run steps' }: { steps: StepItem[]; current?: string; label?: string }) {
  return (
    <nav aria-label={label} className="mb-6">
      <ol className="m-0 grid list-none grid-cols-5 gap-2 p-0 max-[700px]:grid-cols-2 max-[460px]:grid-cols-1">
        {steps.map((s, i) => (
          <li key={s.key} className="min-w-0">
            <Link to={s.to} aria-current={current === s.key ? 'step' : undefined}
              className={cn('flex h-full min-w-0 items-center gap-2.5 rounded-chip border bg-surface px-3 py-2.5 text-ink no-underline shadow-chip transition duration-200 ease-ease hover:border-ink/25', current === s.key ? 'border-accent shadow-[inset_0_-3px_0_var(--accent)]' : 'border-line')}>
              <span className={cn('inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-full font-mono text-[11px] font-semibold', MARK[s.tone])} aria-hidden>
                {s.tone === 'good' ? <Check size={13} strokeWidth={3} /> : s.tone === 'bad' || s.tone === 'warn' ? <TriangleAlert size={12} strokeWidth={2.5} /> : i + 1}
              </span>
              <span className="min-w-0 flex-1">
                <span className="block text-[13px] font-semibold leading-tight">{s.label}</span>
                <span className={cn('block truncate text-[11.5px] leading-tight', SUB[s.tone])} title={s.subtitle}>{s.subtitle}</span>
              </span>
            </Link>
          </li>
        ))}
      </ol>
    </nav>
  );
}
