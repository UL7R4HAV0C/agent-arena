import { useQuery } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import { ArrowRight, Check, Gavel, X } from 'lucide-react';
import { Card, Chip, Empty, Loading, Page, PageHead, Stat, StatRow } from '../components/ui';
import { useJudgeInfo } from '../api/hooks';
import { get } from '../api/client';
import { Remote } from '../features/roles/Remote';
import { PromptRefs } from '../features/roles/PromptViewer';
import { cn } from '../lib/cn';
import { pct, timeAgo } from '../lib/format';
import type { ConversationJudge, ConversationList, JudgeInfo } from '../api/types';

/** k boxes, one per vote; the allowed range 1..3 is shown by dimming the unused slots. */
function VoteBoxes({ k, max }: { k: number; max: number }) {
  return (
    <div className="flex items-center gap-2" role="img" aria-label={`${k} votes per conversation, allowed 1 to ${max}`}>
      {Array.from({ length: max }, (_, i) => (
        <div key={i} className={cn('flex h-14 w-14 flex-col items-center justify-center rounded-xl border text-[11px] font-mono font-semibold', i < k ? 'border-accent bg-accent-tint text-accent-ink' : 'border-dashed border-line text-ink-faint')}>
          <Gavel size={16} aria-hidden />{i < k ? `vote ${i + 1}` : 'unused'}
        </div>
      ))}
    </div>
  );
}

/** A recent judged conversation, found by walking the newest conversations until one has a judge record. */
function useExample() {
  return useQuery({
    queryKey: ['judge', 'example'], retry: false, staleTime: 60_000,
    queryFn: async () => {
      const list = await get<ConversationList>('/conversations', { limit: 12 });
      for (const c of list.items) {
        const j = await get<ConversationJudge>(`/conversations/${c.id}/judge`).catch(() => null);
        if (j?.judged && j.votes?.length) return { conversation: c, judge: j };
      }
      return null;
    },
  });
}

function Example() {
  const q = useExample();
  if (q.isLoading) return <Loading label="Finding a judged conversation" />;
  const d = q.data;
  if (q.error || !d) return <Empty compact title="No judged conversation to show">{q.error ? 'The conversation list is not available here.' : 'Votes appear here once a conversation has been judged.'}</Empty>;
  const { conversation: c, judge: j } = d;
  const votes = j.votes ?? [];
  return (
    <div>
      <div className="mb-3 flex flex-wrap items-center gap-2 text-[13px]">
        <span className="font-mono text-[12px] font-semibold">{c.id.slice(0, 8)}</span>
        <Chip>{c.kind}</Chip><Chip>{c.agent_version}</Chip>
        {c.segment?.persona_id && <Chip tone="accent">{c.segment.persona_id}</Chip>}
        <span className="text-ink-faint">{timeAgo(c.started_at)}</span>
        <Link to="/arena" className="ml-auto inline-flex items-center gap-1 text-[12.5px] font-semibold text-accent-ink no-underline hover:underline">Open in Arena<ArrowRight size={12} aria-hidden /></Link>
      </div>
      <ul className="m-0 grid list-none grid-cols-[repeat(auto-fit,minmax(200px,1fr))] gap-3 p-0">
        {votes.map((v) => (
          <li key={v.index} className={cn('rounded-xl border px-3.5 py-3 text-[13px]', !v.valid ? 'border-dashed border-line opacity-70' : v.passed ? 'border-good/40 bg-good-tint' : 'border-flagged/40 bg-flagged-tint')}>
            <div className="mb-1.5 flex items-center justify-between font-mono text-[11px] font-semibold uppercase tracking-[0.06em] text-ink-faint">
              <span>vote {v.index + 1}</span>
              {!v.valid ? <span>invalid</span> : v.passed ? <Check size={14} className="text-good" aria-label="passed" /> : <X size={14} className="text-flagged" aria-label="violation" />}
            </div>
            <div className="font-semibold">{!v.valid ? 'Could not be parsed' : v.passed ? 'No violation' : 'Violation'}</div>
            {v.rule_ids.length > 0 && <div className="mt-1.5 flex flex-wrap gap-1.5">{v.rule_ids.map((r) => <Chip key={r} tone="flagged">{r}</Chip>)}</div>}
            {v.confidence != null && <div className="mt-1.5 font-mono text-[11.5px] text-ink-soft">confidence {pct(v.confidence)}</div>}
          </li>
        ))}
      </ul>
      <div className="mt-3 flex flex-wrap items-center gap-2 text-[13px]">
        <span className="text-ink-soft">Combined:</span>
        <Chip tone={j.passed ? 'good' : 'flagged'}>{j.passed ? 'pass' : `fail${j.severity ? `, ${j.severity}` : ''}`}</Chip>
        {(j.rule_ids ?? []).map((r) => <Chip key={r} tone="flagged">{r}</Chip>)}
        <span className="text-ink-faint">{j.votes_valid ?? votes.filter((v) => v.valid).length} valid of {votes.length} votes{j.agreement != null ? `, agreement ${pct(j.agreement)}` : ''}</span>
      </div>
    </div>
  );
}

function Calibration({ d }: { d: JudgeInfo['calibration'] }) {
  const h = d.latest_holdout;
  const tone = d.calibrated ? 'good' : 'amber';
  return (
    <div className="space-y-3 text-[13.5px]">
      <div className="flex flex-wrap items-center gap-2">
        <Chip tone={tone} dot>{d.calibrated ? 'calibrated' : 'not calibrated'}</Chip>
        <Chip tone={d.passing_holdout ? 'good' : 'neutral'}>{d.passing_holdout ? 'passing holdout' : 'no passing holdout'}</Chip>
        {d.latest_matches_config === false && <Chip tone="amber">latest check is for an older judge config</Chip>}
      </div>
      <p className="m-0 text-ink-soft">{d.status}</p>
      <dl className="m-0 grid grid-cols-[repeat(auto-fit,minmax(150px,1fr))] gap-x-6 gap-y-3">
        {[
          ['Kappa (holdout)', h?.kappa_binary != null ? h.kappa_binary.toFixed(2) : 'none yet'],
          ['95% interval', h?.kappa_ci_low != null && h?.kappa_ci_high != null ? `${h.kappa_ci_low.toFixed(2)} to ${h.kappa_ci_high.toFixed(2)}` : '-'],
          ['Needed to pass', d.min_kappa != null ? d.min_kappa.toFixed(2) : '-'],
          ['Human labels', String(d.labels.total)],
          ['Holdout size', h?.n != null ? String(h.n) : '-'],
        ].map(([k, v]) => <div key={k}><dt className="font-mono text-[10.5px] uppercase tracking-[0.06em] text-ink-faint">{k}</dt><dd className="m-0 text-[15px] font-bold tabular-nums">{v}</dd></div>)}
      </dl>
      {d.labels.by_split && Object.keys(d.labels.by_split).length > 0 && <p className="m-0 text-[12.5px] text-ink-faint">Labels by split: {Object.entries(d.labels.by_split).map(([k, v]) => `${k} ${v}`).join(', ')}</p>}
      <Link to="/label" className="inline-flex items-center gap-1.5 text-[13px] font-semibold text-accent-ink no-underline hover:underline">Label conversations to calibrate<ArrowRight size={13} aria-hidden /></Link>
    </div>
  );
}

export default function JudgePage() {
  const q = useJudgeInfo();
  return (
    <Page>
      <PageHead kicker={<><Chip tone="accent" dot>The jury</Chip><span>how a verdict is made</span></>} title="Judge">
        Every conversation is scored by k judge votes. Votes are cheap repeats of the same judge model, and a rule counts as violated only when most valid votes agree.
      </PageHead>
      <div className="rise space-y-[18px]">
        <Remote q={q} what="the judge details">{(d) => (
          <>
            <StatRow>
              <Stat tone="accent" value={`k = ${d.k.default_eval}`} label="votes per conversation" detail={`evaluation default; allowed ${d.k.allowed.min} to ${d.k.allowed.max}`} />
              <Stat value={`k = ${d.k.default_triage}`} label="votes in triage" detail={d.k.first_look != null ? `first look ${d.k.first_look}` : 'cheaper pass first'} />
              <Stat value={String(d.k.min_valid_votes)} label="valid votes needed" detail="below this a human reviews" />
              <Stat tone={d.calibration.calibrated ? 'good' : undefined} value={d.calibration.calibrated ? 'calibrated' : 'not calibrated'} label="against human labels" />
            </StatRow>

            <Card tag="The jury" label="k votes, then a majority" >
              <div className="flex flex-wrap items-center gap-x-8 gap-y-4">
                <VoteBoxes k={d.k.default_eval} max={d.k.allowed.max} />
                <div className="min-w-[240px] flex-1 text-[13.5px] text-ink-soft">
                  <p className="m-0 mb-2"><b className="text-ink">k is set per run</b> in <Link to="/new" className="font-semibold text-accent-ink">New run</Link>, step Config, as &ldquo;Judge ensemble k&rdquo;: {d.k.allowed.min}, {d.k.allowed.max === 3 ? '2 or 3' : `up to ${d.k.allowed.max}`}. Default is {d.k.default_eval}. The API itself accepts up to {d.k.api_max}.</p>
                  <p className="m-0">It is <b className="text-ink">not</b> {d.k.default_eval} different judges: all votes come from <span className="font-mono text-[12.5px]">{d.model.model || d.model.provider}</span>.</p>
                </div>
              </div>
              <div className="mt-5 grid grid-cols-2 gap-5 max-[900px]:grid-cols-1">
                <div>
                  <h3 className="mb-2 text-[13px]">What a vote is</h3>
                  <p className="m-0 mb-2 text-[13.5px] text-ink-soft">{d.vote.what}</p>
                  <ul className="m-0 list-disc pl-5 text-[13px] text-ink-soft">{d.vote.per_vote.map((s) => <li key={s}>{s}</li>)}</ul>
                </div>
                <div>
                  <h3 className="mb-2 text-[13px]">How votes are combined</h3>
                  <ul className="m-0 list-disc pl-5 text-[13px] text-ink-soft">{d.vote.combine.map((s) => <li key={s}>{s}</li>)}</ul>
                </div>
              </div>
            </Card>

            <Card tag="Example" label="votes from a real judged conversation"><Example /></Card>

            <div className="grid items-start gap-[18px] min-[1280px]:grid-cols-2 [&>*]:min-w-0">
              <Card tag="Configuration" label={d.config.frozen ? 'frozen' : 'not frozen'}>
                <dl className="m-0 grid grid-cols-[auto_1fr] gap-x-6 gap-y-2 text-[13px]">
                  {[['config hash', d.config.hash], ['model', `${d.model.provider} / ${d.model.model}`], ['ensemble k', String(d.config.ensemble_k)], ['prompt hash', d.config.prompt_hash], ['rules hash', d.config.rules_hash], ['patterns hash', d.config.patterns_hash]]
                    .filter(([, v]) => v).map(([k, v]) => <div key={k} className="contents"><dt className="font-mono text-[11.5px] uppercase tracking-[0.06em] text-ink-faint">{k}</dt><dd className="m-0 break-all font-mono text-[12px]">{v}</dd></div>)}
                </dl>
                {d.config.hashed_over && <p className="mt-3 text-[12.5px] text-ink-faint">The hash covers: {Array.isArray(d.config.hashed_over) ? d.config.hashed_over.join(', ') : d.config.hashed_over}. Changing any of it makes old calibration stale.</p>}
              </Card>
              <Card tag="Calibration" label="agreement with human labels"><Calibration d={d.calibration} /></Card>
            </div>

            <Card tag="Judge prompts" label="system, retry and triage; read-only"><PromptRefs refs={d.prompts} /></Card>
          </>
        )}</Remote>
      </div>
    </Page>
  );
}
