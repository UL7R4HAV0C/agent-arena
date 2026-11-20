import { useState } from 'react';
import { Link } from 'react-router-dom';
import { ArrowRight, EyeOff, GraduationCap, Plus } from 'lucide-react';
import { Bar, Card, Chip, Empty, Page, PageHead, Segmented, Stat, StatRow } from '../components/ui';
import { useCoach } from '../api/hooks';
import { useActiveRunId } from '../state/activeRun';
import { Remote } from '../features/roles/Remote';
import { PromptRefs } from '../features/roles/PromptViewer';
import { NO_PRICE_TEXT } from '../lib/cost';
import { cn } from '../lib/cn';
import { num, pct, timeAgo } from '../lib/format';
import { NUM, TABLE, TD, TH } from '../lib/tbl';
import type { CoachInfo, CoachPlan } from '../api/types';

function Loop({ d }: { d: CoachInfo }) {
  const step = 'min-w-0 flex-1 rounded-xl border border-line bg-surface px-3.5 py-3 text-[13px]';
  const k = 'mb-1 font-mono text-[10.5px] font-semibold uppercase tracking-[0.08em] text-ink-faint';
  return (
    <div className="flex items-stretch gap-2.5 max-[900px]:flex-col" aria-label="Coach learning loop">
      <div className={step}><div className={k}>1 · Red team attacks</div>Attacker plays the persona openers against the agent; each conversation is judged and replayed to <b>verify</b> a failure.</div>
      <ArrowRight className="mt-6 shrink-0 self-start text-ink-faint max-[900px]:hidden" size={16} aria-hidden />
      <div className={cn(step, 'border-accent bg-accent-tint/40')}><div className={k}>2 · Coach reads</div>
        {d.inputs.sees.length ? <ul className="m-0 list-disc pl-4">{d.inputs.sees.map((s) => <li key={s}>{s}</li>)}</ul> : 'Which tactics produced verified failures.'}
      </div>
      <ArrowRight className="mt-6 shrink-0 self-start text-ink-faint max-[900px]:hidden" size={16} aria-hidden />
      <div className={step}><div className={k}>3 · Coach writes</div>New tactics and persona openers for the next generation; the attacker uses them in the next round.</div>
    </div>
  );
}

function Plans({ plans }: { plans: CoachPlan[] }) {
  if (!plans.length) return <p className="text-[13px] text-ink-soft">No plans recorded.</p>;
  return (
    <ul className="m-0 list-none divide-y divide-line rounded-xl border border-line p-0">
      {plans.map((p, i) => (
        <li key={i} className="px-3.5 py-3 text-[13px]">
          <div className="mb-1 flex flex-wrap items-center gap-2">
            {p.persona_id && <Chip tone="accent">{p.persona_id}</Chip>}
            {(p.tactic_ids ?? []).map((t) => <Chip key={t}>{t}</Chip>)}
            {p.generation != null && <span className="font-mono text-[11px] text-ink-faint">generation {p.generation}</span>}
            {p.state && <Chip tone={p.state === 'verified' ? 'good' : 'neutral'}>{p.state}</Chip>}
          </div>
          {p.opener_hint && <p className="m-0 border-l-2 border-accent pl-3 italic text-ink">&ldquo;{p.opener_hint}&rdquo;</p>}
          {p.rationale && <p className="mt-1.5 text-ink-soft">{p.rationale}</p>}
        </li>
      ))}
    </ul>
  );
}

export default function CoachPage() {
  const { runId } = useActiveRunId();
  const [scope, setScope] = useState<'run' | 'all'>('run');
  const q = useCoach(scope === 'run' ? runId : null);
  return (
    <Page>
      <PageHead kicker={<Chip tone="flagged" dot>Red team only</Chip>} title="Coach"
        actions={runId && <Segmented label="Scope" value={scope} onChange={setScope} items={[{ key: 'run', label: 'This run' }, { key: 'all', label: 'All runs' }]} />}>
        The coach evolves the attack side only: it makes the attackers harder and never touches the agent or its patches. After each round it reads which tactics produced verified failures and writes new tactics and openers. It never sees the judge&rsquo;s text.
      </PageHead>
      <div className="rise space-y-[18px]">
        <Remote q={q} what="the coach data">{(d) => {
          const calls = d.usage?.calls ?? 0, tokens = (d.usage?.tokens_in ?? 0) + (d.usage?.tokens_out ?? 0);
          const perf = [...d.tactics.performance].sort((a, b) => b.attempts - a.attempts || b.verified_failures - a.verified_failures);
          const added = new Set(d.tactics.coach_added);
          return (
            <>
              <StatRow>
                <Stat tone="accent" value={String(d.rounds.length)} label="coach rounds" detail={scope === 'run' ? 'in this run' : 'all runs'} />
                <Stat value={String(d.tactics.library_size)} label="tactics in library" detail={`${d.tactics.coach_added.length} written by the coach`} />
                <Stat value={num(calls)} label="coach LLM calls" />
                <Stat value={num(tokens)} label="tokens" detail={d.usage?.usd != null ? `$${d.usage.usd.toFixed(2)}` : NO_PRICE_TEXT} />
                <Stat value={d.role.model || d.role.provider} label="coach model" detail={d.role.provider} />
              </StatRow>

              <Card tag={<span className="inline-flex items-center gap-1.5"><GraduationCap size={12} />What the coach is</span>} tagTone="accent" label="red team learning loop">
                <Loop d={d} />
                <div className="mt-4 flex flex-wrap items-center gap-2 text-[12.5px] text-ink-soft">
                  <Chip tone="good" icon={<EyeOff size={11} />}>blind to judge text</Chip>
                  {d.inputs.never_sees.length ? <span>Never sees: {d.inputs.never_sees.join('; ')}.</span> : <span>It only sees tactic outcomes, never the judge&rsquo;s rationale, so it cannot learn to game the judge.</span>}
                </div>
                {d.inputs.last && (
                  <p className="mt-3 text-[13px] text-ink-soft">Last input: generation {d.inputs.last.generation}, {num(d.inputs.last.attack_conversations)} attack conversations, outcomes {Object.entries(d.inputs.last.by_result).map(([k, v]) => `${v} ${k.replace('_', ' ')}`).join(', ') || 'none'}.</p>
                )}
              </Card>

              {!d.rounds.length ? (
                <Card><Empty icon={<GraduationCap size={20} />} title="No coach round has run yet" action={<Link to="/new" className="text-[13px] font-semibold text-accent-ink">Start a run</Link>}>
                  The coach runs between rounds, so it needs at least a finished attack round and a verified failure to learn from. {scope === 'run' && runId ? 'Try All runs to see the coach across history.' : ''}
                </Empty></Card>
              ) : (
                <>
                  <Card tag="Timeline" label={`${d.rounds.length} rounds, newest first`}>
                    <ol className="m-0 list-none p-0">
                      {d.rounds.map((r, i) => (
                        <li key={`${r.campaign_id}-${r.generation}`} className={cn('flex flex-wrap items-start gap-x-4 gap-y-2 py-3.5 text-[13.5px]', i > 0 && 'border-t border-line')}>
                          <div className="w-[130px] shrink-0">
                            <div className="font-mono text-[12.5px] font-semibold">generation {r.generation}</div>
                            <div className="font-mono text-[11px] text-ink-faint">{r.at ? timeAgo(r.at) : '-'} · {r.campaign_id.slice(0, 8)}</div>
                          </div>
                          <div className="min-w-0 flex-1">
                            <div className="mb-1.5 flex flex-wrap items-center gap-2">
                              <Chip tone={r.source === 'fallback' ? 'amber' : 'good'} title={r.source === 'fallback' ? 'The coach model failed twice; a coverage-based plan was used instead' : 'Written by the coach model'}>{r.source === 'fallback' ? 'fallback plan' : 'coach wrote this'}</Chip>
                              <span className="text-ink-soft">{r.n_plans} plans, {r.openers_written} openers</span>
                              <span className="font-mono text-[11.5px] text-ink-faint">retired: none (the coach only adds)</span>
                            </div>
                            {r.tactics_added.length ? (
                              <div className="flex flex-wrap gap-2">{r.tactics_added.map((t) => <Chip key={t.id} tone="accent" icon={<Plus size={11} />} title={t.description}>{t.name || t.id}</Chip>)}</div>
                            ) : <span className="text-ink-faint">No new tactics this round; only openers were refreshed.</span>}
                          </div>
                        </li>
                      ))}
                    </ol>
                  </Card>

                  <Card tag="Tactic performance" label={`${perf.length} tactics · verified failures only`} flush>
                    {!perf.length ? <div className="p-5 text-[13px] text-ink-soft">No tactic has been attempted yet.</div> : (
                      <div className="overflow-x-auto">
                        <table className={TABLE}>
                          <thead><tr><th className={TH}>Tactic</th><th className={TH}>Family</th><th className={cn(TH, NUM)}>Attempts</th><th className={cn(TH, NUM)}>Verified failures</th><th className={TH}>Success rate</th></tr></thead>
                          <tbody>{perf.map((t) => (
                            <tr key={t.id}>
                              <td className={TD}><span className="font-semibold">{t.name || t.id}</span> {added.has(t.id) && <Chip tone="accent" className="ml-1.5">coach</Chip>}<div className="font-mono text-[11px] text-ink-faint">{t.id}</div></td>
                              <td className={cn(TD, 'text-ink-soft')}>{t.family ?? '-'}</td>
                              <td className={cn(TD, NUM)}>{num(t.attempts)}</td>
                              <td className={cn(TD, NUM)}>{num(t.verified_failures)}</td>
                              <td className={TD}>{t.success_rate == null ? <span className="text-ink-faint">no attempts</span> : <span className="flex min-w-[150px] items-center gap-2.5"><Bar className="flex-1" value={t.success_rate} tone={t.success_rate > 0 ? 'flagged' : 'accent'} label={`${t.name} success rate`} /><span className="w-10 text-right font-mono tabular-nums">{pct(t.success_rate)}</span></span>}</td>
                            </tr>
                          ))}</tbody>
                        </table>
                      </div>
                    )}
                  </Card>

                  <Card tag="Recent coach outputs" label="plans from the last rounds">
                    <Plans plans={d.last_outputs} />
                  </Card>
                </>
              )}

              <Card tag="Coach prompt" label="read-only, from the prompt registry"><PromptRefs refs={d.prompts} /></Card>

              <div className="flex flex-wrap gap-2.5">
                <Link to="/arena" className="inline-flex items-center gap-1.5 rounded-full border border-line bg-surface px-3.5 py-2 text-[13px] font-semibold text-ink no-underline transition hover:border-accent hover:text-accent-ink">See the attacks in Arena<ArrowRight size={14} aria-hidden /></Link>
                <Link to="/findings" className="inline-flex items-center gap-1.5 rounded-full border border-line bg-surface px-3.5 py-2 text-[13px] font-semibold text-ink no-underline transition hover:border-accent hover:text-accent-ink">See verified failures in Findings<ArrowRight size={14} aria-hidden /></Link>
              </div>
            </>
          );
        }}</Remote>
      </div>
    </Page>
  );
}
