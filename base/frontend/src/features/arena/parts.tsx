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

/** rule id -> rule text, from the rules API. */
export function useRuleText() {
  const rules = useRules();
  return useMemo(() => new Map((rules.data ?? []).map((r) => [r.id, r.text])), [rules.data]);
}

export function ToolChip({ call }: { call: ToolCall }) {
  return (
    <span className="inline-flex items-center gap-1 rounded-full bg-ink px-[7px] py-px font-mono text-[10px] text-white">
      <Wrench size={10} aria-hidden />{String(call.name ?? 'tool')}()
    </span>
  );
}

export const isAgent = (t: Pick<Turn, 'role'>) => t.role === 'agent';

/** The one transcript bubble. Attacker (borrower persona) = right, accent fill. Agent under test = left, paper.
 *  `who` is the attacker label ("Attacker · P01 Raghav"), `agentLabel` the agent label ("Agent · v1.2"). Tool calls sit on the speaker's side. */
export function Bubble({ turn, who, agentLabel, large, cited, violated, isNew, clamp }: { turn: Turn; who: string; agentLabel?: string; large?: boolean; cited?: boolean; violated?: boolean; isNew?: boolean; clamp?: boolean }) {
  const agent = isAgent(turn);
  const calls = turn.tool_calls ?? [];
  const ring = violated ? 'shadow-[0_0_0_2px_var(--flagged)]' : cited ? 'shadow-[0_0_0_2px_var(--amber)]' : '';
  return (
    <div id={`turn-${turn.index}`} className={cn('flex w-full flex-col', agent ? 'items-start' : 'items-end', isNew && 'motion-safe:animate-rise')}>
      <div className={cn(
        'leading-[1.45]', large ? 'max-w-[78%] rounded-[14px] px-[14px] py-[10px] text-[13.5px]' : 'max-w-[90%] rounded-[12px] px-2.5 py-1.5 text-[12.5px]',
        agent ? 'rounded-bl-[4px] border border-line bg-surface-2 text-ink' : 'rounded-br-[4px] bg-accent text-white',
        ring,
      )}>
        <span className={cn('mb-0.5 block font-mono text-[9.5px] uppercase tracking-[0.05em]', agent ? 'text-ink-faint' : 'text-white/80')}>{agent ? (agentLabel ?? 'Agent') : who}</span>
        {turn.text && <div className={cn('whitespace-pre-wrap [overflow-wrap:anywhere]', clamp && 'line-clamp-4')}>{turn.text}</div>}
      </div>
      <div className={cn('mt-0.5 flex flex-wrap items-center gap-1', agent ? 'justify-start' : 'justify-end')}>
        <span className="font-mono text-[10px] text-ink-faint">turn {turn.index}</span>
        {calls.map((c, i) => <ToolChip key={i} call={c} />)}
      </div>
    </div>
  );
}

export function Typing({ agent }: { agent: boolean }) {
  return (
    <div className={cn('rounded-[10px] border border-line bg-surface px-2.5 py-1', agent ? 'self-start' : 'self-end border-transparent bg-accent-tint')}>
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
