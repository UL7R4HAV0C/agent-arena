import { useState } from 'react';
import { Link } from 'react-router-dom';
import { ArrowRight, Check, CirclePlus, Square } from 'lucide-react';
import { ApiError } from '../../api/client';
import { useDecide } from '../../api/hooks';
import type { Decision, Run, RunEvent } from '../../api/types';
import { Banner, Button, Card, Chip, ConfirmModal, useToast } from '../../components/ui';
import { decisionHistory, deciderText } from './helpers';

/**
 * "What next?" after a gate that did not pass (FAIL or INCONCLUSIVE). One source of truth for the choice:
 * run the next cycle (next round) or stop here. Wired to the run's pending `next_cycle` decision
 * (POST /runs/{id}/decisions/{id} {action:'next_round'|'stop'}); without a pending decision it shows what was chosen, or how to go on.
 */
export function NextCycleCard({ run, decision, round, verdict, events, onDone, detailed }: {
  run: Run; decision: Decision | null; round?: number; verdict: 'fail' | 'inconclusive'; events: RunEvent[]; onDone?: () => void; detailed?: boolean;
}) {
  const decide = useDecide();
  const { toast } = useToast();
  const [askStop, setAskStop] = useState(false);
  const pending = decision && decision.kind === 'next_cycle' && decision.status === 'pending' ? decision : null;
  const err = decide.error instanceof ApiError ? decide.error : decide.error ? new ApiError(0, 'ERROR', String(decide.error)) : null;
  const act = (action: 'next_round' | 'stop') => pending && decide.mutate({ runId: run.id, decisionId: pending.id, action }, {
    onSuccess: () => { toast(action === 'next_round' ? 'Starting the next cycle' : 'Run stopped here'); onDone?.(); },
  });
  const made = decisionHistory(events).find((h) => h.kind === 'next_cycle' && (round == null || h.round === round));
  const g = pending?.gate;
  const word = verdict === 'fail' ? 'FAIL' : 'INCONCLUSIVE';
  const left = g?.rounds_left;

  return (
    <Card tag={pending ? <span className="inline-flex items-center gap-1.5"><span className="dot-live h-[5px] w-[5px] rounded-full bg-current" aria-hidden />What next?</span> : 'What next?'} tagTone={pending ? 'amber' : 'neutral'}
      label={`gate ${word}${round != null ? ` · round ${round}` : ''}`} className={pending ? 'border-amber/50' : undefined}>
      <h2 className="m-0 mb-1.5 text-[17px] font-bold tracking-tight">{pending ? 'The gate did not pass. Choose how this run goes on.' : made ? (made.action === 'next_round' ? 'You chose to run the next cycle.' : 'You chose to stop here.') : 'The gate did not pass for this round.'}</h2>
      <p className="m-0 mb-4 max-w-[70ch] text-[13.5px] text-ink-soft">
        {pending ? (pending.recommendation || (g?.reason ?? 'The candidate was not proven safe to release.')) : made ? `Recorded ${deciderText(made.decidedBy)} at ${new Date(made.ts).toLocaleTimeString('en-GB')}.` : run.status === 'running' || run.status === 'queued' ? 'The run will ask here whether to attack again or stop, as soon as it has finished the round.' : 'This run ended at this point without asking, so there is nothing to answer here. Start a new run to try again.'}
      </p>
      {pending && detailed && g && g.failed_checks.length > 0 && (
        <ul className="m-0 mb-4 list-none rounded-chip border border-line p-0">
          {g.failed_checks.map((c, i) => <li key={i} className="flex flex-wrap items-baseline gap-2.5 border-t border-line px-3.5 py-2 text-[13px] first:border-t-0"><Chip tone="flagged">{c.code}</Chip><span className="min-w-0 flex-1 text-ink-soft">{c.detail}</span></li>)}
        </ul>
      )}
      {pending ? (
        <div className="grid gap-3 min-[760px]:grid-cols-2">
          <div className="flex flex-col gap-2 rounded-xl border border-accent/30 bg-accent-tint p-4">
            <b className="text-[14.5px]">Run the next cycle</b>
            <span className="text-[13px] text-ink-soft">Starts the next round now: the attackers learn from this round, then attack the version again. {left != null ? `${left} round${left === 1 ? '' : 's'} left in this run.` : ''}</span>
            <Button className="mt-1 self-start" variant="primary" icon={<ArrowRight size={15} />} loading={decide.isPending && decide.variables?.action === 'next_round'} disabled={decide.isPending} onClick={() => act('next_round')}>Run the next cycle</Button>
          </div>
          <div className="flex flex-col gap-2 rounded-xl border border-line bg-surface p-4">
            <b className="text-[14.5px]">Stop here</b>
            <span className="text-[13px] text-ink-soft">Ends the run now. Everything found so far, the versions and the report are kept. Nothing is released.</span>
            <Button className="mt-1 self-start" variant="danger" icon={<Square size={13} />} loading={decide.isPending && decide.variables?.action === 'stop'} disabled={decide.isPending} onClick={() => setAskStop(true)}>Stop here</Button>
          </div>
        </div>
      ) : made ? (
        <Chip tone={made.action === 'next_round' ? 'accent' : 'neutral'} icon={made.action === 'next_round' ? <Check size={12} /> : <Square size={11} />}>{made.action === 'next_round' ? 'next cycle started' : 'run stopped'}</Chip>
      ) : !['running', 'queued', 'paused', 'awaiting_decision'].includes(run.status) ? (
        <div className="flex flex-wrap items-center gap-3"><Link to="/new" className="inline-flex items-center gap-2 rounded-btn bg-accent px-[18px] py-2.5 text-sm font-semibold text-white no-underline shadow-primary"><CirclePlus size={16} />Start a new run</Link></div>
      ) : null}
      {err && <Banner tone="bad" flush className="mt-3"><b>{err.code === 'DECISION_CLOSED' ? 'This question was already answered' : 'Could not record your choice'}</b> ({err.code}). <span className="font-mono text-[12.5px]">{err.message}</span></Banner>}
      <ConfirmModal open={askStop} onClose={() => setAskStop(false)} title="Stop this run here?" confirmLabel="Stop run" cancelLabel="Keep waiting" danger loading={decide.isPending} onConfirm={() => { setAskStop(false); act('stop'); }}>
        The run ends now, with no further rounds. Findings, versions and the report are kept.
      </ConfirmModal>
    </Card>
  );
}
