import { useState } from 'react';
import { Check, Square } from 'lucide-react';
import { ApiError } from '../../api/client';
import { useDecide, useEvalItems } from '../../api/hooks';
import type { Decision, Run, RunEvent } from '../../api/types';
import { Banner, Bar, Button, Card, Chip, ConfirmModal, Empty, Gauge, Loading, RuleChip, ScrollBox, useToast } from '../../components/ui';
import { pct } from '../../lib/format';

/** The baseline stage_end event of this run carries pass_rate and the eval run id. */
export function baselineResult(events: RunEvent[]): { passRate: number | null; evalRunId: string | null } {
  for (let i = events.length - 1; i >= 0; i--) {
    const e = events[i];
    if (e.stage === 'baseline' && e.kind === 'stage_end') return { passRate: typeof e.payload.pass_rate === 'number' ? e.payload.pass_rate : null, evalRunId: (e.payload.eval_run_id as string) ?? null };
  }
  return { passRate: null, evalRunId: null };
}

export function BaselineDecision({ run, d, events, onDone }: { run: Run; d: Decision; events: RunEvent[]; onDone: () => void }) {
  const { passRate, evalRunId } = baselineResult(events);
  const threshold = run.config.baseline_min_pass ?? 0;
  const items = useEvalItems(evalRunId);
  const decide = useDecide();
  const { toast } = useToast();
  const [askStop, setAskStop] = useState(false);
  const failed = (items.data ?? []).filter((i) => i.kind === 'golden' && i.candidate_passed === false);
  const golden = (items.data ?? []).filter((i) => i.kind === 'golden');
  const act = (action: 'continue' | 'stop') =>
    decide.mutate({ runId: run.id, decisionId: d.id, action }, { onSuccess: () => { toast(action === 'continue' ? 'Continuing with the arena' : 'Run stopped'); onDone(); } });
  const err = decide.error instanceof ApiError ? decide.error : decide.error ? new ApiError(0, 'ERROR', String(decide.error)) : null;
  const seg = (s: unknown) => (typeof s === 'string' ? s : s && typeof s === 'object' ? Object.values(s as Record<string, string>).join(' / ') : '');

  return (
    <div className="space-y-[18px]">
      <Card tag={<span className="inline-flex items-center gap-1.5"><span className="dot-live h-[5px] w-[5px] rounded-full bg-current" aria-hidden />Decision needed</span>} tagTone="amber" label={`baseline of ${run.start_version} · below threshold`}>
        <div className="flex flex-wrap items-center gap-6">
          <Gauge value={passRate ?? 0} threshold={threshold} sub={golden.length ? `${golden.length - failed.length}/${golden.length}` : 'pass rate'} />
          <div className="min-w-[260px] flex-1">
            <div className="grid grid-cols-[150px_1fr_auto] items-center gap-3.5 text-[13.5px] max-[700px]:grid-cols-1"><span className="text-ink-soft">Pass rate vs threshold</span><Bar value={passRate ?? 0} mark={threshold} tone="amber" label="Baseline pass rate with threshold" /><span className="font-mono">{pct(passRate)} / {pct(threshold)}</span></div>
            <p className="mt-3 text-sm text-ink-soft">{d.recommendation || `The start version passed ${pct(passRate)} of the golden conversations, below the ${pct(threshold)} you set.`} Attacking a version that already fails ordinary conversations is allowed, but the patcher may be fixing the wrong thing. You decide.</p>
          </div>
        </div>
      </Card>
      <Card tag="Failed golden items" tagTone="flagged" label={items.data ? `${failed.length} of ${golden.length}` : undefined} bodyClassName="py-2">
        {!evalRunId ? <Empty title="No baseline evaluation found">The baseline stage did not report an evaluation run id.</Empty>
          : items.isLoading ? <Loading label="Loading golden items" />
          : items.error ? <div className="py-4 text-sm text-flagged">Could not load the items: {items.error instanceof Error ? items.error.message : 'error'}</div>
          : failed.length === 0 ? <Empty title="The server lists no failed golden items">Either the per-item list is not available yet or every item passed.</Empty>
          : (
            <ScrollBox className="max-h-[360px]"><ul className="m-0 list-none p-0">
              {failed.map((i) => (
                <li key={i.item_id} className="flex flex-wrap items-center gap-2.5 border-t border-line py-2.5 text-[13px] first:border-t-0">
                  <Chip tone="flagged">failed</Chip><span className="font-mono">{i.item_id}</span>
                  {seg(i.segment) && <span className="text-ink-faint">{seg(i.segment)}</span>}
                  <span className="ml-auto flex gap-1.5">{i.rules.map((r) => <RuleChip key={r} id={r} />)}</span>
                </li>
              ))}
            </ul></ScrollBox>
          )}
      </Card>
      <Card className="sticky bottom-4 z-[5]" bodyClassName="!p-0">
        <div className="flex flex-wrap items-center justify-between gap-5 px-[22px] py-[18px]">
          <div><div className="mb-1 text-[15px] font-bold">Your call</div><div className="max-w-[56ch] text-[13px] text-ink-soft">The run has been waiting for your decision since {new Date(d.created_at).toLocaleTimeString('en-GB')}. Continue starts the arena anyway; Stop ends the run here.</div></div>
          <div className="flex gap-2.5">
            <Button variant="danger" icon={<Square size={14} />} loading={decide.isPending && decide.variables?.action === 'stop'} onClick={() => setAskStop(true)}>Stop</Button>
            <Button variant="primary" icon={<Check size={15} />} loading={decide.isPending && decide.variables?.action === 'continue'} onClick={() => act('continue')}>Continue anyway</Button>
          </div>
        </div>
        {err && <Banner tone="bad" className="border-t"><b>Could not record the decision</b> ({err.code}). <span className="font-mono text-[12.5px]">{err.message}</span></Banner>}
      </Card>
      <ConfirmModal open={askStop} onClose={() => setAskStop(false)} title="Stop this run?" confirmLabel="Stop run" cancelLabel="Keep waiting" danger loading={decide.isPending} onConfirm={() => { setAskStop(false); act('stop'); }}>
        The run ends here, before the arena starts. The baseline result is kept.
      </ConfirmModal>
    </div>
  );
}
