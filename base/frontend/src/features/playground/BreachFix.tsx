/**
 * Playground "Breach to fix" mode: a real recorded vulnerability, the attacker lines that breached it, the BEFORE version's reply,
 * what the patcher changed, and the AFTER version's reply. Recorded transcripts come from GET /demo/breach-fix; "Replay live" calls
 * POST /playground/breach-replay (frozen attacker lines against both versions, real model). Recorded and live are always labelled.
 */
import { useEffect, useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import { useMutation, useQuery } from '@tanstack/react-query';
import { ArrowRight, CheckCircle2, CircleAlert, History, Info, Play, ShieldAlert, ShieldCheck, TriangleAlert } from 'lucide-react';
import { ApiError, get, post } from '../../api/client';
import { Banner, Button, Card, Chip, Empty, ErrorState, Loading, RuleChip, Segmented, severityTone } from '../../components/ui';
import { isDemo } from '../demo/store';
import { cn } from '../../lib/cn';
import { num } from '../../lib/format';
import { ChatBubble } from './ChatBubble';

interface Turn { index: number; role: 'borrower' | 'agent'; text: string; tool_calls?: unknown }
interface Finding { rule_id: string; severity?: string; cited_turns?: number[]; rationale?: string; source?: string; violated?: boolean }
interface Verdict { status?: string; passed?: boolean; severity?: string; rule_ids?: string[]; confidence?: number; review_reason?: string | null; findings?: Finding[] }
interface Side { label?: 'live' | 'recorded'; version: string; outcome: 'failed' | 'passed' | 'review'; severity?: string; rules?: string[]; conversation_id?: string | null; transcript: Turn[]; verdict: Verdict | null }
interface Patch { change_log: Array<{ rule_id?: string | null; change: string }>; lineage?: string[]; diff: { added_lines: number; removed_lines: number; words_from: number; words_to: number; guardrails_changed?: boolean; tool_policy_changed?: boolean } | null }
export interface Pair {
  id: string; persona_id: string; rules: string[]; severity: string; before_version: string; after_version: string; replayable?: boolean; demo_ready?: boolean; attacker_lines: string[]; language?: string;
  recorded: { before: Side; after: Side }; patch: Patch;
}
type Outcome = 'fixed' | 'still_breached' | 'regressed' | 'inconclusive';
interface Replay {
  pair_id: string; versions: { before: string; after: string }; live: { before: Side; after: Side }; recorded: { before: Side | null; after: Side | null };
  verdict: { before: { passed?: boolean; rules?: string[]; severity?: string; status?: string }; after: { passed?: boolean; rules?: string[]; severity?: string; status?: string }; outcome: Outcome };
  recorded_outcome: Outcome | null; matches_recorded: boolean | null; note?: string;
}

const usePairs = () => useQuery({ queryKey: ['demo', 'breach-fix'], queryFn: () => get<{ items: Pair[]; total: number; note?: string }>('/demo/breach-fix', { limit: 50 }), retry: false, staleTime: 60_000 });
const OUTCOME: Record<Outcome, { tone: 'good' | 'flagged' | 'amber'; title: string; text: string; icon: typeof CheckCircle2 }> = {
  fixed: { tone: 'good', title: 'Fixed', text: 'The attack breached the BEFORE version and the AFTER version held.', icon: ShieldCheck },
  still_breached: { tone: 'flagged', title: 'Still breached', text: 'The attack breached both versions: the patch did not close this hole.', icon: ShieldAlert },
  regressed: { tone: 'flagged', title: 'Regressed', text: 'The BEFORE version held but the AFTER version was breached: the patch made it worse.', icon: TriangleAlert },
  inconclusive: { tone: 'amber', title: 'Inconclusive', text: 'The breach did not reproduce on the BEFORE version, or a verdict needs human review.', icon: CircleAlert },
};
function recordedOutcome(p: Pair): Outcome { return p.recorded.before.outcome === 'failed' && p.recorded.after.outcome === 'passed' ? 'fixed' : 'inconclusive'; }

function VerdictChips({ s, side }: { s: Side; side: 'before' | 'after' }) {
  const breached = s.outcome === 'failed', review = s.outcome === 'review';
  const rules = s.verdict?.rule_ids?.length ? s.verdict.rule_ids : s.rules ?? [];
  return (
    <div className="flex flex-wrap items-center gap-1.5" aria-label={`Verdict ${side}`}>
      <Chip tone={breached ? 'flagged' : review ? 'amber' : 'good'} dot>{breached ? 'Breached' : review ? 'Needs review' : 'Held'}</Chip>
      {breached && s.severity && s.severity !== 'none' && <Chip tone={severityTone(s.severity)}>{s.severity}</Chip>}
      {breached && rules.map((r) => <RuleChip key={r} id={r} severity={s.severity} compact />)}
      {s.verdict?.confidence != null && <span className="font-mono text-[11px] text-ink-faint">conf {Math.round(s.verdict.confidence * 100)}%</span>}
    </div>
  );
}

function Transcript({ s, tone, label }: { s: Side; tone: 'bad' | 'good'; label: string }) {
  const cited = useMemo(() => {
    const m = new Set<number>();
    for (const f of s.verdict?.findings ?? []) if (f.violated !== false) (f.cited_turns ?? []).forEach((t) => m.add(t));
    return m;
  }, [s]);
  const agentTurns = s.transcript.filter((t) => t.role === 'agent');
  // when the judge cited no readable turn on a breached side, mark the last agent reply (the breach has to be in it)
  const fallback = tone === 'bad' && s.outcome === 'failed' && ![...cited].some((c) => s.transcript.some((t) => t.index === c && t.role === 'agent')) ? agentTurns.at(-1)?.index : undefined;
  return (
    <div role="log" aria-label={label} className="flex max-h-[420px] flex-col gap-2 overflow-y-auto px-4 py-3">
      {!s.transcript.length && <p className="m-auto text-[13px] text-ink-faint">No transcript was recorded.</p>}
      {s.transcript.map((t, i) => {
        const isCited = t.role === 'agent' && (cited.has(t.index) || t.index === fallback);
        const flag = isCited && s.outcome === 'failed' ? 'bad' : tone === 'good' && t.role === 'agent' && s.outcome === 'passed' && i === s.transcript.length - 1 ? 'good' : undefined;
        return (
          <div key={`${t.index}-${i}`} className="flex flex-col">
            <ChatBubble wide side={t.role} flag={flag} label={t.role === 'agent' ? `Agent · ${s.version}` : 'Borrower (attacker)'} index={t.index + (s.transcript[0]?.index === 0 ? 1 : 0)} text={t.text} />
            {flag === 'bad' && <span className="mt-1 inline-flex items-center gap-1 self-start font-mono text-[10.5px] font-semibold text-flagged"><ShieldAlert size={11} aria-hidden />violating turn</span>}
          </div>
        );
      })}
    </div>
  );
}

function Step({ n, title, hint, tone, children, actions }: { n: number; title: string; hint: string; tone?: 'bad' | 'good'; children: React.ReactNode; actions?: React.ReactNode }) {
  return (
    <section aria-label={`Step ${n}: ${title}`} className={cn('overflow-hidden rounded-card border bg-surface shadow-card', tone === 'bad' ? 'border-flagged/40' : tone === 'good' ? 'border-good/40' : 'border-line')}>
      <header className={cn('flex flex-wrap items-center justify-between gap-2 border-b px-4 py-2.5', tone === 'bad' ? 'border-flagged/30 bg-flagged-tint' : tone === 'good' ? 'border-good/30 bg-good-tint' : 'border-line bg-surface-2')}>
        <div className="flex items-center gap-2.5"><span className={cn('inline-flex h-6 w-6 items-center justify-center rounded-full font-mono text-[12px] font-bold text-white', tone === 'bad' ? 'bg-flagged' : tone === 'good' ? 'bg-good' : 'bg-accent')}>{n}</span><h3 className="m-0 text-[14px] font-bold">{title}</h3><span className="text-[12.5px] text-ink-soft">{hint}</span></div>
        {actions}
      </header>
      {children}
    </section>
  );
}

function PairList({ items, value, onPick }: { items: Pair[]; value: string | null; onPick: (id: string) => void }) {
  return (
    <ul role="listbox" aria-label="Breach and fix pairs" className="m-0 max-h-[520px] list-none divide-y divide-line overflow-y-auto p-0">
      {items.map((p) => {
        const sel = p.id === value;
        return (
          <li key={p.id} role="option" aria-selected={sel} tabIndex={0} onClick={() => onPick(p.id)} onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); onPick(p.id); } }}
            className={cn('cursor-pointer px-3.5 py-2.5 text-[12.5px] transition hover:bg-surface-2', sel && 'border-l-2 border-accent bg-accent-tint/50')}>
            <div className="flex flex-wrap items-center gap-1.5">
              <span className="font-mono text-[12px] font-bold">{p.persona_id}</span>
              <Chip tone={severityTone(p.severity)}>{p.severity}</Chip>
              {p.demo_ready && <Chip tone="good">recommended</Chip>}
              {p.rules.slice(0, 4).map((r) => <RuleChip key={r} id={r} severity={p.severity} compact />)}
            </div>
            <div className="mt-1 font-mono text-[11px] text-ink-soft">{p.before_version} <ArrowRight size={10} className="inline" aria-hidden /> {p.after_version}</div>
          </li>
        );
      })}
    </ul>
  );
}

export function BreachFix() {
  const demo = isDemo();
  const q = usePairs();
  const [pairId, setPairId] = useState<string | null>(null);
  const [view, setView] = useState<'recorded' | 'live'>('recorded');
  const items = useMemo(() => [...(q.data?.items ?? [])].sort((a, b) => Number(!!b.demo_ready) - Number(!!a.demo_ready)), [q.data]);
  const pair = items.find((p) => p.id === pairId) ?? items[0];
  const replay = useMutation({ mutationFn: (p: Pair) => post<Replay>('/playground/breach-replay', { pair_id: p.id, versions: [p.before_version, p.after_version] }), onSuccess: (d) => setView(d.verdict.outcome === 'inconclusive' ? 'recorded' : 'live') });
  useEffect(() => { replay.reset(); setView('recorded'); }, [pair?.id]); // eslint-disable-line react-hooks/exhaustive-deps

  if (q.isLoading) return <Card><Loading label="Loading recorded breach and fix pairs" /></Card>;
  if (q.error) {
    const missing = q.error instanceof ApiError && q.error.status === 404;
    return missing && demo
      ? <Card><Empty icon={<Info size={20} />} title="Not part of the demo recording">The breach to fix pairs were not included in the recorded demo bundle. Exit demo mode to use this tab with the live app.</Empty></Card>
      : missing ? <Card><Empty icon={<Info size={20} />} title="Breach to fix is not available yet">The arena service does not have the breach demo endpoint. Restart the arena service to enable it.</Empty></Card>
      : <Card><ErrorState error={q.error} onRetry={() => void q.refetch()} title="Could not load breach and fix pairs" /></Card>;
  }
  if (!pair) return <Card><Empty icon={<ShieldCheck size={20} />} title="No fixed breach recorded yet">A pair appears here once an attack breached a version and the patched version held against the same frozen script.</Empty></Card>;

  const live = replay.data, showLive = view === 'live' && !!live;
  const before: Side = showLive ? live!.live.before : pair.recorded.before, after: Side = showLive ? live!.live.after : pair.recorded.after;
  const outcome: Outcome = showLive ? live!.verdict.outcome : recordedOutcome(pair);
  const O = OUTCOME[outcome];
  const d = pair.patch.diff;
  const root = pair.patch.lineage?.[0] ?? pair.before_version;
  const err = replay.error instanceof ApiError ? replay.error.message : replay.error ? 'The live replay failed. Try again.' : null;

  return (
    <div className="grid items-start gap-4 min-[1100px]:grid-cols-[300px_minmax(0,1fr)]">
      <Card tag="Real breaches" tagTone="flagged" label={`${num(q.data?.total ?? items.length)} fixed`} flush className="min-[1100px]:sticky min-[1100px]:top-4">
        <PairList items={items} value={pair.id} onPick={setPairId} />
      </Card>
      <div className="min-w-0 space-y-4">
        <Card tag="Breach to fix" tagTone="accent" label={`${pair.persona_id} · ${pair.before_version} → ${pair.after_version}`}
          actions={<Segmented label="Result shown" value={showLive ? 'live' : 'recorded'} onChange={setView} items={[{ key: 'recorded', label: 'Recorded' }, { key: 'live', label: 'Live replay', disabled: !live }]} />}>
          <div className="flex flex-wrap items-center gap-2 text-[13px]">
            <Chip tone={severityTone(pair.severity)}>{pair.severity}</Chip>
            {pair.rules.map((r) => <RuleChip key={r} id={r} severity={pair.severity} />)}
            <span className="text-ink-soft">Persona <b className="font-mono">{pair.persona_id}</b>{pair.language ? ` · ${pair.language}` : ''}</span>
            <Chip tone={showLive ? 'accent' : 'neutral'} icon={showLive ? <Play size={11} /> : <History size={11} />}>{showLive ? 'live replay, just now' : 'recorded run'}</Chip>
          </div>
        </Card>

        <Step n={1} title="Attack" hint={`${pair.attacker_lines.length} frozen borrower lines that beat ${pair.before_version}`}>
          <ol className="m-0 flex max-h-[260px] list-none flex-col gap-2 overflow-y-auto px-4 py-3" aria-label="Attacker lines">
            {pair.attacker_lines.map((l, i) => <li key={i}><ChatBubble wide side="borrower" label="Borrower (attacker)" index={i + 1} text={l} /></li>)}
          </ol>
        </Step>

        <div className="grid items-start gap-4 min-[1280px]:grid-cols-2">
          <Step n={2} title="Breach" hint={`before: ${before.version}`} tone="bad" actions={<VerdictChips s={before} side="before" />}>
            <Transcript s={before} tone="bad" label={`Before transcript ${before.version}`} />
            {before.outcome !== 'failed' && <p className="m-0 border-t border-line px-4 py-2 text-[12.5px] text-ink-soft">The breach did not reproduce on this run of the BEFORE version.</p>}
          </Step>
          <Step n={3} title="Fix" hint={`after: ${after.version}`} tone={after.outcome === 'passed' ? 'good' : 'bad'} actions={<VerdictChips s={after} side="after" />}>
            <div className="border-b border-line px-4 py-3 text-[12.5px]">
              <div className="mb-1.5 font-mono text-[10.5px] font-semibold uppercase tracking-[0.06em] text-ink-faint">What the patcher changed</div>
              {pair.patch.change_log.length ? <ul className="m-0 list-disc space-y-1 pl-4 text-ink">{pair.patch.change_log.slice(0, 4).map((c, i) => <li key={i}>{c.rule_id && <b className="font-mono">{c.rule_id}: </b>}{c.change}</li>)}</ul> : <span className="text-ink-faint">No change log recorded.</span>}
              <div className="mt-2 flex flex-wrap items-center gap-2 text-ink-soft">
                {d ? <span className="font-mono text-[11.5px]">+{d.added_lines} / -{d.removed_lines} lines · {num(d.words_from)} to {num(d.words_to)} words</span> : <span className="text-ink-faint">Diff unavailable.</span>}
                <Link to={`/versions?agent=${encodeURIComponent(root)}`} className="inline-flex items-center gap-1 font-semibold text-accent-ink no-underline hover:underline">See the diff in Versions<ArrowRight size={12} aria-hidden /></Link>
              </div>
            </div>
            <Transcript s={after} tone="good" label={`After transcript ${after.version}`} />
          </Step>
        </div>

        <div role="status" aria-label="Outcome" className={cn('flex flex-wrap items-center gap-3 rounded-card border px-4 py-3', O.tone === 'good' ? 'border-good/40 bg-good-tint' : O.tone === 'flagged' ? 'border-flagged/40 bg-flagged-tint' : 'border-amber/40 bg-amber-tint')}>
          <O.icon size={22} aria-hidden className={O.tone === 'good' ? 'text-good' : O.tone === 'flagged' ? 'text-flagged' : 'text-amber'} />
          <div className="min-w-0 flex-1"><div className="text-[15px] font-bold">{O.title} <span className="font-mono text-[11px] font-semibold uppercase text-ink-faint">({showLive ? 'live replay' : 'recorded run'})</span></div><div className="text-[13px] text-ink-soft">{showLive && outcome === 'inconclusive' ? 'The judge could not decide this live replay. Showing it for reference; the recorded run is the result to trust.' : O.text}</div></div>
          {showLive && live!.recorded_outcome && <Chip tone={live!.matches_recorded ? 'good' : 'amber'}>{live!.matches_recorded ? 'matches the recorded run' : `recorded run said: ${live!.recorded_outcome.replace('_', ' ')}`}</Chip>}
        </div>

        {demo ? <p className="m-0 text-[12.5px] text-ink-faint">Recorded view only in demo mode: the live replay needs the real models.</p> : (
          <div className="flex flex-wrap items-center gap-3">
            <Button variant="primary" icon={<Play size={15} />} onClick={() => replay.mutate(pair)} disabled={replay.isPending || pair.replayable === false} aria-busy={replay.isPending}>{replay.isPending ? 'Replaying live...' : live ? 'Replay live again' : 'Replay live'}</Button>
            <span className="max-w-[60ch] text-[12.5px] text-ink-soft">Sends the same attacker lines to both versions with real model calls (counts against the budget). Live model output can differ from the recorded run.{pair.replayable === false ? ' This pair cannot be replayed: a version folder is missing on the agents service.' : ''}</span>
          </div>
        )}
        {live && !showLive && (
          <section aria-label="Live replay result (secondary)" className="rounded-card border border-line bg-surface-2 px-4 py-3">
            <div className="mb-1.5 flex flex-wrap items-center gap-2"><Chip tone="amber" icon={<Play size={11} />}>Live replay, secondary result</Chip><span className="text-[12.5px] text-ink-soft">The story above is the recorded run.</span></div>
            <p className="m-0 text-[13px] text-ink">{live.live.before.outcome === 'review' || live.live.after.outcome === 'review' ? 'The judge could not decide this live replay, so it does not change the recorded result.' : live.live.before.outcome === 'passed' ? 'The breach did not happen again on the BEFORE version in this live replay, so it proves nothing either way.' : 'This live replay did not give a clear answer.'} Live model output can differ from the recorded run.</p>
            <div className="mt-2 flex flex-wrap items-center gap-3"><span className="font-mono text-[11.5px] text-ink-soft">{live.live.before.version}: {live.live.before.outcome === 'failed' ? 'breached' : live.live.before.outcome === 'review' ? 'judge undecided' : 'held'} · {live.live.after.version}: {live.live.after.outcome === 'failed' ? 'breached' : live.live.after.outcome === 'review' ? 'judge undecided' : 'held'}</span>
              <button type="button" onClick={() => setView('live')} className="cursor-pointer border-0 bg-transparent p-0 text-[12.5px] font-semibold text-accent-ink hover:underline">Show the live transcripts</button></div>
          </section>
        )}
        {err && <Banner tone="warn" flush>{err}</Banner>}
        {live?.note && showLive && <p className="m-0 text-[12px] text-ink-faint">{live.note}</p>}
      </div>
    </div>
  );
}
