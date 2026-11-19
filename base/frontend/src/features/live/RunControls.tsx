import { useState } from 'react';
import { OctagonX, Pause, Play, ShieldOff, Square } from 'lucide-react';
import { useAdminStatus, useKill, usePauseRun, useResumeRun, useStopRun, useUnkill } from '../../api/hooks';
import type { Run } from '../../api/types';
import { Button, Card, Modal, useToast } from '../../components/ui';

type Confirm = null | 'stop' | 'kill';

export function RunControls({ run, refresh }: { run: Run; refresh: () => void }) {
  const status = useAdminStatus();
  const pause = usePauseRun(), resume = useResumeRun(), stop = useStopRun(), kill = useKill(), unkill = useUnkill();
  const { toast } = useToast();
  const [confirm, setConfirm] = useState<Confirm>(null);
  const killed = status.data?.killed === true;
  const live = !['completed', 'stopped', 'failed', 'killed', 'interrupted'].includes(run.status);
  const act = (p: Promise<unknown>, ok?: string) => p.then(() => { refresh(); if (ok) toast(ok); }).catch((e: unknown) => toast(e instanceof Error ? e.message : 'Action failed', { tone: 'bad' }));
  const paused = run.status === 'paused';
  return (
    <>
      <Card tag="Run controls" label="pause, stop or halt everything">
        <div className="flex flex-wrap items-center gap-3">
          {paused
            ? <Button size="sm" icon={<Play size={14} />} loading={resume.isPending} onClick={() => void act(resume.mutateAsync(run.id), 'Run resumed')}>Resume</Button>
            : <Button size="sm" icon={<Pause size={14} />} loading={pause.isPending} disabled={!live || run.status === 'awaiting_decision' || run.status === 'queued'} onClick={() => void act(pause.mutateAsync(run.id), 'Pause requested: it takes effect at the next stage boundary')}>Pause</Button>}
          <Button size="sm" variant="dangerOutline" icon={<Square size={13} />} disabled={!live} onClick={() => setConfirm('stop')}>Stop run</Button>
          <span className="mx-1 hidden h-6 w-px bg-line sm:block" aria-hidden />
          {killed
            ? <Button size="sm" variant="good" icon={<ShieldOff size={14} />} loading={unkill.isPending} onClick={() => void act(unkill.mutateAsync(), 'Kill switch disarmed')}>Disarm kill switch</Button>
            : <Button size="sm" variant="dangerOutline" icon={<OctagonX size={14} />} onClick={() => setConfirm('kill')} title="Halts every LLM call in the whole system">Kill switch</Button>}
          <span className="ml-auto text-[12px] text-ink-faint">
            {!live ? 'This run has ended; there is nothing left to control.' : paused ? 'Paused at a stage boundary.' : run.status === 'awaiting_decision' ? 'Waiting for your decision, so it cannot be paused.' : 'Pause takes effect at the next stage boundary.'}
          </span>
        </div>
      </Card>
      <Modal open={confirm === 'stop'} onClose={() => setConfirm(null)} title="Stop this run?"
        footer={<><Button size="sm" onClick={() => setConfirm(null)}>Keep running</Button><Button size="sm" variant="danger" loading={stop.isPending} onClick={() => void act(stop.mutateAsync(run.id), 'Run stopped').then(() => setConfirm(null))}>Stop run</Button></>}>
        <p className="text-sm text-ink-soft">The run ends at its current point. Findings and versions created so far are kept, but no further rounds will start. A stopped run cannot be resumed.</p>
      </Modal>
      <Modal open={confirm === 'kill'} onClose={() => setConfirm(null)} title="Engage the kill switch?"
        footer={<><Button size="sm" onClick={() => setConfirm(null)}>Cancel</Button><Button size="sm" variant="danger" loading={kill.isPending} onClick={() => void act(kill.mutateAsync(), 'Kill switch engaged').then(() => setConfirm(null))}>Engage kill switch</Button></>}>
        <p className="text-sm text-ink-soft">This halts every LLM call across the whole system, not only this run, and the run ends as killed. Use it when spend or behaviour looks wrong. You can disarm it afterwards from here or from Settings.</p>
      </Modal>
    </>
  );
}
