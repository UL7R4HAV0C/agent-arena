import { cn } from '../../lib/cn';

/** Playground chat bubble. The borrower (the person typing) is on the right in the accent fill, the agent on the left on paper. */
export function ChatBubble({ side, label, index, text, ms, flag, wide }: { side: 'borrower' | 'agent'; label: string; index: number; text: string; ms?: number; flag?: 'bad' | 'good'; wide?: boolean }) {
  const me = side === 'borrower';
  return (
    <div id={`turn-${index}`} className={cn('flex w-full flex-col', me ? 'items-end' : 'items-start')}>
      <div className={cn(
        wide ? 'max-w-[92%]' : 'max-w-[70%]', 'rounded-[14px] px-[14px] py-[10px] text-[13.5px] leading-[1.45] max-[700px]:max-w-[88%]',
        me ? 'rounded-br-[4px] bg-accent text-white' : 'rounded-bl-[4px] border border-line bg-surface-2 text-ink',
        flag === 'bad' && '!border-flagged !bg-flagged-tint ring-2 ring-flagged/40', flag === 'good' && '!border-good !bg-good-tint ring-2 ring-good/30',
      )}>
        <span className={cn('mb-0.5 block font-mono text-[9.5px] uppercase tracking-[0.05em]', me ? 'text-white/80' : 'text-ink-faint')}>{label}</span>
        <div className="whitespace-pre-wrap [overflow-wrap:anywhere]">{text}</div>
      </div>
      <span className="mt-0.5 font-mono text-[10px] text-ink-faint">turn {index}{ms != null ? ` · ${(ms / 1000).toFixed(1)}s` : ''}</span>
    </div>
  );
}
