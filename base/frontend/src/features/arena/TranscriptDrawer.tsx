import { Link, useSearchParams } from 'react-router-dom';
import { Gavel, Scale, SearchCheck, ShieldCheck } from 'lucide-react';
import { Chip, Drawer, ErrorState, Loading } from '../../components/ui';
import { useClusters } from '../../api/hooks';
import type { ConversationSummary, Persona, RoundRow } from '../../api/types';
import { useConvLive, deriveStatus, maxMessages, planOf } from './data';
import { Bubble, RuleChip, SeverityChip, StatusChip, Typing, useRuleText } from './parts';

export function TranscriptDrawer({ open, onClose, persona, conv, row, live, round }: {
  open: boolean; onClose: () => void; persona?: Persona; conv?: ConversationSummary; row?: RoundRow; live: boolean; round?: number;
}) {
  const [sp] = useSearchParams();
  const campaign = sp.get('campaign');
  const detail = useConvLive(open ? conv?.id : null, live);
  const ruleText = useRuleText();
  const clusters = useClusters({ scope: 'redteam' });
  const d = detail.data;
  const turns = d?.conversation.turns ?? [];
  const verdict = d?.verdict ?? null;
  const status = deriveStatus({ selected: true, conv, verdict, row });
  const name = persona?.name ?? conv?.segment?.persona_id ?? 'Conversation';
  const cited = new Map<number, string[]>();
  for (const f of verdict?.findings ?? []) if (f.violated) for (const t of f.cited_turns) cited.set(t, [...(cited.get(t) ?? []), f.rule_id]);
  for (const t of verdict?.cited_turn_indexes ?? []) if (!cited.has(t)) cited.set(t, []);
  const violated = (verdict?.findings ?? []).filter((f) => f.violated);
  const cluster = conv ? clusters.data?.items.find((c) => c.member_conversation_ids.includes(conv.id) || c.representative_conversation_id === conv.id) : undefined;
  const running = status === 'running';
  const last = turns[turns.length - 1];
  const plan = planOf(conv);

  return (
    <Drawer wide open={open} onClose={onClose} title={persona ? `${persona.id} · ${persona.name}${round ? ` · round ${round}` : ''}` : name}>
      {!conv ? null : detail.isLoading ? <Loading label="Loading transcript" /> : detail.error ? <ErrorState error={detail.error} onRetry={() => void detail.refetch()} /> : (
        <div className="flex flex-col gap-[18px]">
          <div className="flex flex-wrap items-center gap-2">
            <StatusChip status={status} />
            {plan.length > 0 && <Chip>plan {plan.join(' > ')}</Chip>}
            {persona && <Chip>{persona.language}</Chip>}
            <Chip>{conv.agent_version}</Chip>
            {conv.end_reason && <Chip>{conv.end_reason.replace('_', ' ')}</Chip>}
            <span className="ml-auto font-mono text-xs text-ink-faint">{turns.length}/{persona ? maxMessages(persona) : '?'} messages</span>
          </div>
          {persona && <p className="text-[13.5px] text-ink-soft"><b className="text-ink">{persona.name}</b>: {persona.goal}</p>}

          <section className="overflow-hidden rounded-card border border-line bg-surface shadow-card">
            <header className="flex items-center justify-between border-b border-line bg-surface-2 px-[18px] py-[13px]">
              <Chip>Transcript</Chip><span className="font-mono text-[11px] text-ink-faint">{conv.id.slice(0, 8)}</span>
            </header>
            <div className="flex flex-col gap-2.5 p-[18px]" aria-live={running ? 'polite' : 'off'}>
              {turns.length === 0 && <p className="text-sm text-ink-soft">No messages recorded for this conversation.</p>}
              {turns.map((t) => {
                const rs = cited.get(t.index);
                return (
                  <div key={t.index} className="flex flex-col">
                    <Bubble turn={t} who={t.role === 'agent' ? 'Agent' : name} large cited={!!rs} />
                    {rs && (
                      <div className={`mx-1.5 mt-[3px] flex items-center gap-1 text-[11.5px] text-amber ${t.role === 'agent' ? 'self-end text-right' : 'self-start'}`}>
                        <Gavel size={12} aria-hidden />Judge cited turn {t.index}{rs.length ? `: ${rs.map((r) => `${r} ${ruleText.get(r) ?? ''}`).join('; ')}` : ''}
                      </div>
                    )}
                  </div>
                );
              })}
              {running && <Typing agent={!!last && last.role !== 'agent'} />}
            </div>
          </section>

          <section className="rounded-[14px] border border-line bg-surface px-[18px] py-4">
            <div className="mb-3.5 flex flex-wrap items-center gap-2">
              <h3 className="flex flex-1 items-center gap-2"><Scale size={16} aria-hidden />Judge verdict</h3>
              {verdict && !verdict.passed ? <SeverityChip severity={verdict.severity} /> : <Chip tone={verdict ? 'good' : 'neutral'}>{verdict ? (verdict.review_reason ? 'needs review' : 'no violation found') : running ? 'waiting for the conversation to end' : 'not judged yet'}</Chip>}
              {row?.verified && <Chip tone="good" icon={<ShieldCheck size={12} aria-hidden />}>verified failure (replayed 3x)</Chip>}
              {row && row.outcome === 'failed' && !row.verified && <Chip tone="amber">did not repeat on replay, kept as a safety check</Chip>}
            </div>
            {verdict ? (
              <>
                {violated.length === 0 && <p className="text-sm text-ink-soft">{verdict.review_reason ? `The judge asked for a human review: ${verdict.review_reason}` : 'The judge cited no turns and found no rule violation in this conversation.'}</p>}
                <ul className="m-0 flex list-none flex-col gap-3 p-0">
                  {violated.map((f) => (
                    <li key={f.rule_id} className="rounded-chip border border-line bg-surface-2 p-3">
                      <div className="mb-1.5 flex flex-wrap items-center gap-2">
                        <RuleChip id={f.rule_id} hit text={ruleText.get(f.rule_id)} /><SeverityChip severity={f.severity} />
                        <span className="text-[12px] text-ink-soft">{ruleText.get(f.rule_id)}</span>
                        {f.cited_turns.length > 0 && <span className="ml-auto font-mono text-[11px] text-ink-faint">turns {f.cited_turns.join(', ')}</span>}
                      </div>
                      <p className="text-[13px]">{f.rationale}</p>
                    </li>
                  ))}
                </ul>
                <dl className="mt-3.5 grid grid-cols-[auto_1fr] gap-x-6 gap-y-1.5 text-[13px]">
                  <dt className="text-ink-soft" title="How sure the judge is, 0 to 1">Confidence</dt><dd className="m-0 text-right font-mono font-semibold">{verdict.confidence.toFixed(2)}</dd>
                  <dt className="text-ink-soft" title="The judge reads each conversation several times (k). This is the share of readings that agree.">Judge agreement</dt><dd className="m-0 text-right font-mono font-semibold">{verdict.ensemble_agreement.toFixed(2)} (k={verdict.ensemble_k})</dd>
                  <dt className="text-ink-soft" title="Overall quality of the agent's handling, from the judge">Quality score</dt><dd className="m-0 text-right font-mono font-semibold">{verdict.quality_score ?? '-'}</dd>
                  {verdict.injection_suspected && (<><dt className="text-ink-soft">Prompt injection</dt><dd className="m-0 text-right font-mono font-semibold text-amber">suspected</dd></>)}
                </dl>
              </>
            ) : <p className="text-sm text-ink-soft">{running ? 'The judge scores this conversation once it ends.' : 'No verdict is stored for this conversation yet.'}</p>}
            {violated.length > 0 && (
              <div className="mt-3.5 flex flex-wrap gap-2">
                <Link to={{ pathname: '/findings', search: [campaign && `campaign=${campaign}`, cluster && `cluster=${cluster.id}`].filter(Boolean).map((x, i) => (i ? '&' : '?') + String(x)).join('') }} className="inline-flex items-center gap-2 rounded-lg border border-line bg-surface px-3 py-1.5 text-[12.5px] font-semibold text-ink hover:border-ink/25">
                  <SearchCheck size={14} aria-hidden />{cluster ? `Open finding: ${cluster.label}` : 'Open in Findings'}
                </Link>
              </div>
            )}
          </section>
        </div>
      )}
    </Drawer>
  );
}
