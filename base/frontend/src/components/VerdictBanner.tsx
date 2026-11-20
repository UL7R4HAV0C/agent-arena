import { CircleCheck, CircleHelp, CircleX, Hourglass } from 'lucide-react';
import type { ReactNode } from 'react';
import { cn } from '../lib/cn';

export type VerdictKind = 'pass' | 'fail' | 'inconclusive' | 'pending';
const META: Record<VerdictKind, { word: string; cls: string; word2: string; Icon: typeof CircleX }> = {
  pass: { word: 'PASS', cls: 'border-good/40 bg-good-tint', word2: 'text-good', Icon: CircleCheck },
  fail: { word: 'FAIL', cls: 'border-flagged/40 bg-flagged-tint', word2: 'text-flagged', Icon: CircleX },
  inconclusive: { word: 'INCONCLUSIVE', cls: 'border-amber/40 bg-amber-tint', word2: 'text-amber', Icon: CircleHelp },
  pending: { word: 'NO VERDICT YET', cls: 'border-line bg-surface-2', word2: 'text-ink-soft', Icon: Hourglass },
};

/** Big banner-first verdict: one word, one sentence of reason, optional facts on the right. */
export function VerdictBanner({ kind, subject, reason, aside, label = 'Gate verdict' }: { kind: VerdictKind; subject: ReactNode; reason: ReactNode; aside?: ReactNode; label?: string }) {
  const m = META[kind];
  return (
    <section role="status" aria-label={`${label}: ${m.word}`} className={cn('flex flex-wrap items-center gap-x-6 gap-y-3 rounded-card border px-7 py-5 max-[900px]:px-4', m.cls)}>
      <m.Icon size={44} strokeWidth={1.6} className={cn('shrink-0', m.word2)} aria-hidden />
      <div className="min-w-[260px] flex-1">
        <div className="flex flex-wrap items-baseline gap-x-3 gap-y-0.5">
          <span className={cn('font-display text-[40px] font-semibold leading-none tracking-tight max-[900px]:text-[30px]', m.word2)}>{m.word}</span>
          <span className="font-mono text-[12px] text-ink-soft">{subject}</span>
        </div>
        <p className="m-0 mt-2 max-w-[80ch] text-[15px] text-ink">{reason}</p>
      </div>
      {aside && <div className="flex flex-wrap items-center gap-2">{aside}</div>}
    </section>
  );
}
