import { useEffect, useRef, useState } from 'react';
import { ArrowRight, BadgeCheck, Check, Download, Hourglass, X } from 'lucide-react';
import { ApiError } from '../../api/client';
import { useAgent, useReadiness, useSignoff } from '../../api/hooks';
import type { Run, RunEvent, RoundSummary } from '../../api/types';
import { Banner, Button, Card, LinkButton, ErrorState, Loading, Sparkline, Stat, StatRow } from '../../components/ui';
import { cn } from '../../lib/cn';
import { num, pct } from '../../lib/format';
import { ARENA_CAP_TIP, callSplit } from '../../lib/calls';
import { useLineage } from '../decision/helpers';
import { Field, inputCls } from '../newrun/fields';
import { humanEdits, READINESS_LABEL, readinessDetail, releaseMarkdown } from './helpers';

const reduced = () => typeof window !== 'undefined' && window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;

export function NextRoundCard({ round, nextRound }: { round: RoundSummary; nextRound: number | null }) {
  return (
    <Card tag="Next round starts" tagTone="accent" label={nextRound ? `round ${nextRound}` : 'waiting for the next round'}>
      <p className="mb-3.5 text-sm">Round {round.round} was <b>{round.clean ? 'clean' : 'not clean'}</b> ({round.verified_failures} verified failure{round.verified_failures === 1 ? '' : 's'} in {round.conversations} conversations, clean streak {round.clean_streak}). The version is not proven yet, so the next round starts with <b>updated attackers</b>: the coach rewrites the tactics that worked and the ones that failed.</p>
      <div className="flex flex-wrap items-center gap-3"><LinkButton to="/arena" icon={<ArrowRight size={15} />}>See the evolved attackers in the Arena</LinkButton><span className="text-xs text-ink-faint">Release needs consecutive clean rounds; the readiness card appears when the run ends.</span></div>
    </Card>
  );
}

export function PendingCard({ title, children }: { title: string; children: string }) {
  return <Card tag={title} tagTone="amber"><div className="flex items-start gap-3 text-sm text-ink-soft"><Hourglass size={18} className="mt-0.5 shrink-0 text-amber" aria-hidden />{children}</div></Card>;
}

export function ReadinessCard({ version, run, events }: { version: string; run: Run; events: RunEvent[] }) {
  const q = useReadiness(version);
  const signoff = useSignoff();
  const agent = useAgent(version);
  const lineage = useLineage(version);
  const [by, setBy] = useState('operator');
  const [ticked, setTicked] = useState(0);
  const summaryRef = useRef<HTMLDivElement>(null);
  const checks = q.data?.checks ?? [];
  useEffect(() => { // tick the checks one by one the first time they arrive
    if (!checks.length) return;
    if (reduced()) { setTicked(checks.length); return; }
    if (ticked >= checks.length) return;
    const t = setTimeout(() => setTicked((n) => n + 1), 260);
    return () => clearTimeout(t);
  }, [checks.length, ticked]);

  // after a successful sign-off, bring the release summary into view
  useEffect(() => { if (signoff.isSuccess) setTimeout(() => summaryRef.current?.scrollIntoView({ block: 'start', behavior: reduced() ? 'auto' : 'smooth' }), 150); }, [signoff.isSuccess]);

  if (q.isLoading) return <Card tag="Readiness"><Loading label="Running the readiness checks" /></Card>;
  if (q.error) return <Card tag="Readiness"><ErrorState error={q.error} onRetry={() => void q.refetch()} /></Card>;
  const signed = checks.find((c) => c.name === 'human_signoff')?.ok === true;
  const others = checks.filter((c) => c.name !== 'human_signoff');
  const allOthers = others.length > 0 && others.every((c) => c.ok);
  const done = ticked >= checks.length;
  const ready = q.data?.ready === true;
  const err = signoff.error instanceof ApiError ? signoff.error : signoff.error ? new ApiError(0, 'ERROR', String(signoff.error)) : null;
  const trend = run.rounds.map((r) => r.failure_rate);
  const calls = callSplit(run);
  const md = releaseMarkdown({ run, version, hash: agent.data?.config_hash ?? null, trend, edits: humanEdits(events), signedOff: signed, checks, lineage });
  const download = () => {
    const url = URL.createObjectURL(new Blob([md], { type: 'text/markdown' }));
    const a = document.createElement('a'); a.href = url; a.download = `release-${version}.md`; a.click(); URL.revokeObjectURL(url);
  };

  return (
    <>
      <Card tag={ready ? 'Released' : 'Readiness'} tagTone={ready ? 'good' : 'amber'} label={`${version} · version being released`} flush>
        <div>
          <p className="border-b border-line px-[22px] py-3 text-[13.5px] text-ink-soft">{ready ? <>All five checks are met and a human has signed off: <b className="text-ink">{version}</b> is released.</> : <>A version is released only when all five checks are met. <b className="text-ink">{checks.filter((c) => c.ok).length} of {checks.length}</b> are met for <b className="text-ink">{version}</b> right now.</>}</p>
          {checks.map((c, i) => {
            const shown = i < ticked;
            return (
              <div key={c.name} className="flex items-start gap-3 border-t border-line px-[22px] py-3 text-[13.5px] first:border-t-0">
                <span className={cn('inline-flex h-[22px] w-[22px] shrink-0 items-center justify-center rounded-full border border-line bg-surface-2 text-transparent transition duration-300 ease-ease', shown && c.ok && '!scale-[1.08] !border-transparent !bg-good !text-white', shown && !c.ok && '!border-transparent !bg-flagged !text-white')} aria-hidden>
                  {c.ok ? <Check size={12} strokeWidth={3} /> : <X size={12} strokeWidth={3} />}
                </span>
                <span className="min-w-0 flex-1"><b className="font-semibold">{READINESS_LABEL[c.name] ?? c.name}</b><span className="sr-only">{shown ? (c.ok ? ': passed' : ': not met') : ': checking'}</span>
                  <span className="mt-0.5 block text-[12.5px] leading-snug text-ink-soft" title={c.detail}>{shown ? readinessDetail(c.name, c.detail, c.ok, version) : 'Checking...'}</span></span>
                <span className={cn('mt-0.5 shrink-0 font-mono text-[11px] font-semibold', shown && c.ok ? 'text-good' : 'text-ink-faint')}>{shown ? (c.ok ? 'met' : 'not met') : ''}</span>
              </div>
            );
          })}
          <div className="flex flex-wrap items-end gap-3.5 border-t border-line px-[22px] py-[18px]">
            {!signed && (
              <Field label="Signed off by" className="mb-0 w-[200px]">{(id) => <input id={id} value={by} onChange={(e) => setBy(e.target.value)} className={inputCls} />}</Field>
            )}
            <span className="min-w-[200px] flex-1 pb-2 text-[13px] text-ink-soft">{signed ? 'Signed off. The release summary is below.' : !done ? 'Waiting for the checks to finish...' : allOthers ? 'All four automated checks passed. Only a human can release.' : 'Sign-off unlocks when the other four checks are met. The ones marked "not met" above are what is missing.'}</span>
            <Button className="ml-auto" variant="good" icon={<BadgeCheck size={16} />} loading={signoff.isPending} disabled={signed || !done || !allOthers || !by.trim()} onClick={() => signoff.mutate({ version, by: by.trim() })}>Sign off and release</Button>
          </div>
          {err && <Banner tone="bad"><b>Sign-off failed</b> ({err.code}). <span className="font-mono text-[12.5px]">{err.message}</span></Banner>}
        </div>
      </Card>
      {signed && (
        <div ref={summaryRef} className="scroll-mt-[130px]"><Card tag="Release summary" tagTone="good" label={version}>
          <StatRow className="!mb-4">
            <Stat value={version} label="version" tone="good" />
            <Stat value={agent.data?.config_hash ? agent.data.config_hash.slice(0, 10) : '-'} label="prompt hash" />
            <Stat value={run.rounds.length} label="rounds" />
            <Stat value={num(calls.total)} label="LLM calls, whole run" title={ARENA_CAP_TIP} />
            {run.tokens_total != null && <Stat value={num(run.tokens_total)} label="tokens, whole run" />}
            {calls.arena != null && <Stat value={`${num(calls.arena)}${calls.cap ? ` / ${num(calls.cap)}` : ''}`} label="arena cap used" tone={calls.over ? 'bad' : undefined} title={ARENA_CAP_TIP} />}
            <Stat value={humanEdits(events)} label="human edits" />
          </StatRow>
          <div className="flex flex-wrap items-center justify-between gap-3 border-t border-line py-2.5 text-[13.5px]"><span className="text-ink-soft">Failure-rate trend</span><span className="flex items-center gap-3"><Sparkline values={trend} max={1} tone="good" label={`Failure rate per round: ${trend.map((t) => pct(t)).join(', ')}`} /><b className="font-mono font-medium">{trend.map((t) => pct(t)).join(' → ') || 'n/a'}</b></span></div>
          <div className="flex justify-between gap-4 border-t border-line py-2.5 text-[13.5px]"><span className="text-ink-soft">Prompt lineage</span><b className="break-words text-right font-mono text-xs font-medium">{lineage.join(' → ')}</b></div>
          <div className="mt-4"><Button variant="primary" icon={<Download size={15} />} onClick={download}>Download release report (.md)</Button></div>
          <pre tabIndex={0} aria-label="Release report preview" className="mt-3.5 max-h-[360px] overflow-y-auto whitespace-pre-wrap rounded-xl border border-line bg-surface-2 px-4 py-3.5 font-mono text-xs leading-[1.55]">{md}</pre>
        </Card></div>
      )}
      {!signed && <p className="rounded-card border border-dashed border-line-strong px-5 py-4 text-[13px] text-ink-soft">The release summary (version, prompt hash, rounds, failure-rate trend, calls) appears here after the sign-off.</p>}
    </>
  );
}
