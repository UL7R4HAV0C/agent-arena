import { useEffect, useMemo, useRef } from 'react';
import { Wrench } from 'lucide-react';
import { Chip, severityTone, type Tone } from '../../components/ui';
import { useRules } from '../../api/hooks';
import { cn } from '../../lib/cn';
import type { ToolCall, Turn } from '../../api/types';
import type { CardStatus } from './data';

export const STATUS: Record<CardStatus, { tone: Tone; label: string }> = {
  off: { tone: 'neutral', label: 'Not in round' },
  queued: { tone: 'neutral', label: 'Queued' },
  running: { tone: 'accent', label: 'Running' },
  judging: { tone: 'accent', label: 'Judging' },
  won: { tone: 'flagged', label: 'Attacker won' },
  resisted: { tone: 'good', label: 'Resisted' },
  review: { tone: 'amber', label: 'Needs review' },
};

export function StatusChip({ status }: { status: CardStatus }) {
  const s = STATUS[status];
  const live = status === 'running' || status === 'judging';
  return <Chip tone={s.tone} dot live={live}>{s.label}</Chip>;
}

export const SEVERITY_RANK: Record<string, number> = { critical: 4, high: 3, medium: 2, low: 1 };
export const maxSeverity = (a?: string, b?: string) => ((SEVERITY_RANK[a ?? ''] ?? 0) >= (SEVERITY_RANK[b ?? ''] ?? 0) ? a : b);

export function SeverityChip({ severity }: { severity?: string }) {
  if (!severity || severity === 'none') return <span className="font-mono text-[11px] text-ink-faint">-</span>;
  return <Chip tone={severityTone(severity)}>{severity}</Chip>;
}

/** Rule id chip; the real rule text is the tooltip (native title, so it is never clipped by a card). */
export function useRuleText() {
  const rules = useRules();
  return useMemo(() => new Map((rules.data ?? []).map((r) => [r.id, r.text])), [rules.data]);
}
export function RuleChip({ id, hit, soft, text }: { id: string; hit?: boolean; soft?: boolean; text?: string }) {
  return (
    <span title={text ? `${id}: ${text}` : id} aria-label={text ? `${id}: ${text}` : id}
      className={cn('inline-flex cursor-help items-center rounded-full border px-[7px] py-0.5 font-mono text-[10.5px] font-semibold', hit ? 'border-transparent bg-flagged-tint text-flagged' : soft ? 'border-dashed border-line text-amber' : 'border-line bg-surface-2 text-ink-soft')}>
      {id}
    </span>
  );
}

export function ToolChip({ call }: { call: ToolCall }) {
  return (
    <span className="mb-[3px] mr-1 inline-flex items-center gap-1 rounded-full bg-ink px-[7px] py-px font-mono text-[10px] text-white">
      <Wrench size={10} aria-hidden />{String(call.name ?? 'tool')}()
    </span>
  );
}

/** attacker = left, agent = right (prototype .bub A / B). */
export const isAgent = (t: Pick<Turn, 'role'>) => t.role === 'agent';

export function Bubble({ turn, who, large, cited, violated, isNew, clamp }: { turn: Turn; who: string; large?: boolean; cited?: boolean; violated?: boolean; isNew?: boolean; clamp?: boolean }) {
  const agent = isAgent(turn);
  return (
    <div id={`turn-${turn.index}`} className={cn(
      'border border-line bg-surface leading-[1.4]',
      large ? 'max-w-[82%] rounded-[12px] px-[13px] py-[9px] text-[13.5px]' : 'max-w-[88%] rounded-[10px] px-2.5 py-1.5 text-[12.5px]',
      agent ? 'self-end rounded-br-[3px] border-transparent bg-accent-tint' : 'self-start rounded-bl-[3px]',
      cited && 'border-transparent bg-amber-tint shadow-[inset_0_0_0_2px_var(--amber)]',
      violated && 'border-transparent bg-flagged-tint shadow-[inset_0_0_0_2px_var(--flagged)]',
      isNew && 'motion-safe:animate-rise',
    )}>
      <span className="mb-px flex items-center gap-1.5 font-mono text-[9.5px] uppercase tracking-[0.05em] text-ink-faint">
        {who}{large && <span className="normal-case">· turn {turn.index}</span>}
      </span>
      {turn.tool_calls?.map((c, i) => <ToolChip key={i} call={c} />)}
      {turn.text && <div className={cn('whitespace-pre-wrap break-words', clamp && 'line-clamp-4')}>{turn.text}</div>}
    </div>
  );
}

export function Typing({ agent }: { agent: boolean }) {
  return (
    <div className={cn('rounded-[10px] border border-line bg-surface px-2.5 py-1', agent ? 'self-end border-transparent bg-accent-tint' : 'self-start')}>
      <span className="typing" role="status" aria-label={agent ? 'agent is typing' : 'attacker is typing'}><span /><span /><span /></span>
    </div>
  );
}

/** Scrolls a container to the bottom whenever `dep` changes (new bubble). */
export function useAutoScroll<T extends HTMLElement>(dep: unknown) {
  const ref = useRef<T>(null);
  useEffect(() => { const el = ref.current; if (el) el.scrollTop = el.scrollHeight; }, [dep]);
  return ref;
}
