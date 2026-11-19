import { cn } from '../../lib/cn';

const T = { Deleted: 'text-flagged bg-flagged-tint', Rewrote: 'text-amber bg-amber-tint', Added: 'text-good bg-good-tint', Edited: 'text-accent-ink bg-accent-tint' };
export function OpChip({ op }: { op: keyof typeof T }) {
  return <span className={cn('inline-block min-w-[62px] rounded-md px-2 py-0.5 text-center font-mono text-[10.5px] font-semibold', T[op])}>{op}</span>;
}
