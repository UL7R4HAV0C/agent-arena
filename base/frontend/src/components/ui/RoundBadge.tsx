import { RefreshCw } from 'lucide-react';
import { cn } from '../../lib/cn';

/** "Round 1": one pass of the attack loop. Always neutral grey with a loop icon, so it never looks like a rule. */
export function RoundBadge({ round, label, className, title }: { round: number | string; label?: string; className?: string; title?: string }) {
  return (
    <span title={title ?? 'Round: one full pass of attack, judge and verify'} className={cn('inline-flex items-center gap-1 whitespace-nowrap rounded-full border border-line bg-surface-2 px-2 py-0.5 font-mono text-[10.5px] font-semibold text-ink-soft', className)}>
      <RefreshCw size={10} aria-hidden />{label ?? `Round ${round}`}
    </span>
  );
}
