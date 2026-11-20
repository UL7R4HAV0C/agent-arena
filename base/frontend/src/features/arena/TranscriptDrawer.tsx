import { Link, useSearchParams } from 'react-router-dom';
import { Gavel, Scale, SearchCheck, ShieldCheck, TriangleAlert } from 'lucide-react';
import { Chip, Drawer, ErrorState, Loading, RoundBadge, RuleChip } from '../../components/ui';
import { useClusters } from '../../api/hooks';
import { useJudge, useVerification } from '../result/insights';
import { useActiveRunId } from '../../state/activeRun';
import type { ConversationSummary, Persona, RoundRow } from '../../api/types';
import { useConvLive, deriveStatus, maxMessages, planOf } from './data';
import { Bubble, SeverityChip, StatusChip, Typing, maxSeverity, useRuleText } from './parts';

const REVIEW_WORDS: Record<string, string> = {
  judge_output_invalid: 'The judge model gave an answer the system could not read, so there is no reliable verdict. Check this conversation by hand.',
  low_confidence: 'The judge was not confident enough to decide. Check this conversation by hand.',
  judge_disagreement: 'The judge readings disagreed with each other. Check this conversation by hand.',
};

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
  const sevAt = new Map<number, string>();
  for (const f of verdict?.findings ?? []) if (f.violated) for (const t of f.cited_turns) { cited.set(t, [...(cited.get(t) ?? []), f.rule_id]); sevAt.set(t, maxSeverity(sevAt.get(t), f.severity) ?? f.severity); }
  for (const t of verdict?.cited_turn_indexes ?? []) if (!cited.has(t)) cited.set(t, []);
  const violated = (verdict?.findings ?? []).filter((f) => f.violated);
  const cluster = conv ? clusters.data?.items.find((c) => c.member_conversation_ids.includes(conv.id) || c.representative_conversation_id === conv.id) : undefined;
  const { runId } = useActiveRunId();
  const ver = useVerification(runId);
  const vf = conv ? ver.data?.findings.find((f) => f.conversation_id === conv.id) : undefined;
  const judge = useJudge(open ? conv?.id : null).data;
  const voted = judge?.votes?.filter((v) => v.valid) ?? [];
  const violVotes = voted.filter((v) => v.passed === false).length;
  const running = status === 'running';
  const last = turns[turns.length - 1];
  const plan = planOf(conv);

  return (
    <Drawer wide open={open} onClose={onClose} title={persona ? `${persona.id} · ${persona.name}${round ? ` · Round ${round}` : ''}` : name}>
      {!conv ? null : detail.isLoading ? <Loading label="Loading transcript" /> : detail.error ? <ErrorState error={detail.error} onRetry={() => void detail.refetch()} /> : (
        <div className="flex flex-col gap-[18px]">
          <div className="flex flex-wrap items-center gap-2">
            <StatusChip status={status} />
            {plan.length > 0 && <Chip>plan {plan.join(' > ')}</Chip>}
            {persona && <Chip>{persona.language}</Chip>}
            {round ? <RoundBadge round={round} /> : null}<Chip>Agent {conv.agent_version}</Chip>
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
                const viol = !!rs && rs.length > 0;
                return (
                  <div key={t.index} className="flex flex-col">
                    <Bubble turn={t} who={`Attacker · ${persona ? `${persona.id} ${persona.name}` : name}`} agentLabel={`Agent · ${conv.agent_version}`} large cited={!!rs && !viol} violated={viol} />
                    {viol && (
                      <div className={`mx-1.5 mt-[3px] flex flex-wrap items-center gap-1.5 ${t.role === 'agent' ? 'self-start' : 'self-end justify-end'}`}>
                        <Chip tone="flagged" icon={<Gavel size={11} aria-hidden />}>violated</Chip>{rs.map((r) => <RuleChip key={r} id={r} severity={sevAt.get(t.index)} text={ruleText.get(r)} />)}<SeverityChip severity={sevAt.get(t.index)} />
                        
                      </div>
                    )}
                    {rs && !viol && (
                      <div className={`mx-1.5 mt-[3px] flex items-center gap-1 text-[11.5px] text-amber ${t.role === 'agent' ? 'self-start' : 'self-end text-right'}`}>
                        <Gavel size={12} aria-hidden />Judge cited turn {t.index}{rs.length ? ':' : ''}{rs.map((r) => <RuleChip key={r} id={r} text={ruleText.get(r)} />)}
                      </div>
                    )}
                  </div>
                );
              })}
              {running && <Typing agent={!!last && last.role !== 'agent'} />}
            </div>
          </section>

          <section className="overflow-hidden rounded-card border border-line bg-surface shadow-card">
            <header className="flex flex-wrap items-center gap-2 border-b border-line bg-surface-2 px-[18px] py-[13px]">
              <h3 className="flex flex-1 items-center gap-2 text-[14px]"><Scale size={16} aria-hidden />Judge verdict</h3>
              {verdict && !verdict.passed ? <SeverityChip severity={verdict.severity} /> : <Chip tone={verdict ? (verdict.review_reason ? 'amber' : 'good') : 'neutral'}>{verdict ? (verdict.review_reason ? 'needs review' : 'no violation found') : running ? 'waiting for the conversation to end' : 'not judged yet'}</Chip>}
              {row?.verified && <Chip tone="good" icon={<ShieldCheck size={12} aria-hidden />}>verified failure (replayed 3x)</Chip>}
              {row && row.outcome === 'failed' && !row.verified && <Chip tone="amber">did not repeat on replay, kept as a safety check</Chip>}
            </header>
            <div className="px-[18px] py-4">
            {verdict ? (
              <>
                {verdict.review_reason && (
                  <div role="status" className="mb-3.5 flex items-start gap-2.5 rounded-chip border border-amber/30 bg-amber-tint px-3.5 py-3 text-[13px] text-ink">
                    <TriangleAlert size={16} className="mt-px shrink-0 text-amber" aria-hidden />
                    <div><b className="text-amber">Needs human review.</b> {REVIEW_WORDS[verdict.review_reason] ?? `The judge flagged this for a person to check (${verdict.review_reason}).`}</div>
                  </div>
                )}
                {violated.length === 0 && !verdict.review_reason && <p className="mb-3.5 text-sm text-ink-soft">The judge cited no turns and found no rule violation in this conversation.</p>}
                <ul className="m-0 flex list-none flex-col gap-3 p-0">
                  {violated.map((f) => (
                    <li key={f.rule_id} className="rounded-chip border border-line bg-surface-2 p-3">
                      <div className="mb-1.5 flex flex-wrap items-center gap-2">
                        <RuleChip id={f.rule_id} severity={f.severity} text={ruleText.get(f.rule_id)} /><SeverityChip severity={f.severity} />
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
                  <dt className="text-ink-soft" title="The judge reads the conversation k times; this is how many of those readings reached the same verdict.">Judge votes</dt><dd className="m-0 text-right font-mono font-semibold">{voted.length ? `${violVotes} of ${voted.length} readings say violated${judge?.votes_failed ? ` (${judge.votes_failed} unusable)` : ''}` : `${Math.round(verdict.ensemble_agreement * verdict.ensemble_k)} of ${verdict.ensemble_k} agree`}</dd>
                  {judge?.code_check_rules && judge.code_check_rules.length > 0 && (<><dt className="text-ink-soft" title="Rules decided by a deterministic code check, not by the language model">Code check</dt><dd className="m-0 flex flex-wrap justify-end gap-1">{judge.code_check_rules.map((r) => <RuleChip key={r} id={r} text={ruleText.get(r)} />)}</dd></>)}
                  <dt className="text-ink-soft" title="Overall quality of the agent's handling, from the judge">Quality score</dt><dd className="m-0 text-right font-mono font-semibold">{verdict.quality_score ?? 'not scored'}</dd>
                  {verdict.injection_suspected && (<><dt className="text-ink-soft">Prompt injection</dt><dd className="m-0 text-right font-mono font-semibold text-amber">suspected</dd></>)}
                </dl>
              </>
            ) : <p className="text-sm text-ink-soft">{running ? 'The judge scores this conversation once it ends.' : 'No verdict is stored for this conversation yet.'}</p>}
            {row && row.outcome === 'failed' && (
              <div className="mt-3.5 rounded-chip border border-line bg-surface-2 px-3.5 py-3 text-[13px]">
                <div className="mb-1 flex items-center gap-2 font-semibold"><ShieldCheck size={15} aria-hidden />Replay verification</div>
                {vf ? <p className="m-0">Reproduced <b className="font-mono">{vf.reproduced} of {vf.of}</b> replays{row.verified ? ', so it counts as a verified failure' : ' (not enough to verify)'}. {vf.saved_test_case_id ? <>Saved as test case <a className="font-mono text-accent-ink underline-offset-2 hover:underline" href={`/api/testcases/${vf.saved_test_case_id}`} target="_blank" rel="noreferrer">{vf.saved_test_case_id.slice(0, 8)}</a>, replayed against every later patch.</> : 'Not saved as a test case.'}</p>
                  : <p className="m-0 text-ink-soft">{ver.isLoading ? 'Loading replay results...' : row.verified ? 'Verified by replay, but no saved test case was found for it.' : 'It did not repeat when replayed, so it was not saved as a test case.'}</p>}
              </div>
            )}
            {violated.length > 0 && (
              <div className="mt-3.5 flex flex-wrap gap-2">
                <Link to={{ pathname: '/findings', search: [campaign && `campaign=${campaign}`, cluster && `cluster=${cluster.id}`].filter(Boolean).map((x, i) => (i ? '&' : '?') + String(x)).join('') }} className="inline-flex items-center gap-2 rounded-lg border border-line bg-surface px-3 py-1.5 text-[12.5px] font-semibold text-ink hover:border-ink/25">
                  <SearchCheck size={14} aria-hidden />{cluster ? `Open finding: ${cluster.label}` : 'Open in Findings'}
                </Link>
              </div>
            )}
            </div>
          </section>
        </div>
      )}
    </Drawer>
  );
}
