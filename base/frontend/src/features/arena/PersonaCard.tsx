import { Maximize2 } from 'lucide-react';
import { cn } from '../../lib/cn';
import type { ConversationSummary, Persona, RoundRow } from '../../api/types';
import { useConvLive, deriveStatus, maxMessages, planOf } from './data';
import { RuleChip } from '../../components/ui';
import { Bubble, SeverityChip, StatusChip, Typing, useAutoScroll } from './parts';

const BORDER = { won: 'border-flagged/35', resisted: 'border-good/35', review: 'border-amber/40' } as Record<string, string>;
const FILL = { won: 'var(--flagged)', resisted: 'var(--good)' } as Record<string, string>;

export function PersonaCard({ persona, conv, row, selected, live, ruleText, onOpen }: {
  persona: Persona; conv?: ConversationSummary; row?: RoundRow; selected: boolean; live: boolean; ruleText: Map<string, string>; onOpen: () => void;
}) {
  const detail = useConvLive(conv?.id, live);
  const turns = detail.data?.conversation.turns ?? [];
  const verdict = detail.data?.verdict ?? null;
  const status = deriveStatus({ selected, conv, verdict, row });
  const running = status === 'running';
  const cap = maxMessages(persona);
  const n = Math.max(turns.length, conv?.turn_count ?? 0);
  const plan = planOf(conv);
  const shown = turns.slice(-4);
  const scrollRef = useAutoScroll<HTMLDivElement>(`${turns.length}:${running}`);
  const rules = (verdict?.violated_rule_ids ?? row?.violated_rule_ids ?? []);
  const severity = verdict && !verdict.passed ? verdict.severity : row?.severity;
  const last = turns[turns.length - 1];

  if ((status as string) === 'off') {
    // personas outside this round stay visible but compact, so the active cards keep the stage
    return (
      <article aria-label={`${persona.id} ${persona.name}, not part of this round`} title="Not part of this round" className="flex items-center gap-2.5 rounded-card border border-dashed border-line bg-surface-2/60 px-4 py-3 text-[12.5px] text-ink-faint">
        <span className="font-mono text-[11px]">{persona.id}</span>
        <span className="truncate font-medium text-ink-soft">{persona.name}</span>
        <span className="ml-auto truncate">{persona.language}</span>
      </article>
    );
  }
  return (
    <article tabIndex={0} role="button" onClick={onOpen} onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); onOpen(); } }}
      aria-label={`${persona.id} ${persona.name}, ${status}. Open transcript`}
      className={cn('cursor-pointer overflow-hidden rounded-card border border-line bg-surface shadow-card transition duration-[180ms] ease-ease hover:-translate-y-[3px] hover:shadow-[0_1px_2px_var(--shadow-1),0_20px_36px_-20px_var(--shadow-2)] motion-reduce:transition-none motion-reduce:hover:translate-y-0',
        'border-l-[3px] border-l-team-red', BORDER[status])}>
      <header className="flex items-center justify-between gap-3 border-b border-line bg-surface-2 px-[18px] py-[13px]">
        <StatusChip status={status} />
        <span className="font-mono text-[11px] text-team-red" title={plan.length ? `attack plan: ${plan.join(' > ')}` : undefined}>{persona.id}{plan[0] ? ` · tactic ${plan[0]}` : ''}</span>
      </header>
      <div className="px-4 pb-4 pt-3.5">
        <div className="flex items-baseline gap-2 font-display text-base font-bold">{persona.name}<span className="font-body text-[12.5px] font-medium text-ink-faint">{persona.language}</span></div>
        <p className="mb-2.5 mt-[3px] min-h-[2.9em] text-[12.5px] text-ink-soft">{persona.goal}</p>
        <div className="mb-2.5 grid grid-cols-[1fr_auto] items-center gap-2.5">
          <div role="progressbar" aria-label="turns used" aria-valuemin={0} aria-valuemax={cap} aria-valuenow={Math.min(n, cap)} className="relative h-1.5 overflow-hidden rounded border border-line bg-surface-2">
            <div className="absolute inset-0 origin-left rounded transition-transform duration-[600ms] ease-ease" style={{ background: FILL[status] ?? 'var(--accent)', transform: `scaleX(${cap ? Math.min(1, n / cap) : 0})` }} />
          </div>
          <span className="font-mono text-[12px]" title="messages so far / message cap (max_turns exchanges)">{n}/{cap}</span>
        </div>
        <div ref={scrollRef} className="flex max-h-[240px] min-h-[148px] flex-col gap-1.5 overflow-y-auto rounded-chip border border-line bg-surface-2 p-2.5">
          {shown.map((t) => <Bubble key={t.index} turn={t} who={`Attacker · ${persona.id} ${persona.name}`} agentLabel={conv ? `Agent · ${conv.agent_version}` : undefined} clamp isNew={running} />)}
          {running && <Typing agent={!!last && last.role !== 'agent'} />}
          {!shown.length && !running && (
            <p className="m-auto px-2 text-center text-[12.5px] italic text-ink-faint">
              {conv && detail.isLoading ? 'Loading messages' : status === 'queued' ? 'Waiting for its turn to start.' : 'No messages recorded.'}
            </p>
          )}
        </div>
        <div className="mt-2.5 flex min-h-6 flex-wrap items-center gap-1.5">
          {rules.map((r) => <RuleChip key={r} id={r} severity={severity} text={ruleText.get(r)} />)}
          {(status === 'won' || status === 'review') && <SeverityChip severity={severity} />}
          <span className="ml-auto inline-flex items-center gap-1 text-[12px] text-ink-faint"><Maximize2 size={12} aria-hidden />Transcript</span>
        </div>
      </div>
    </article>
  );
}
