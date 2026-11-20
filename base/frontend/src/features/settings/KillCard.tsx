import { useState } from 'react';
import { OctagonX } from 'lucide-react';
import { Card, Chip, ErrorState, Switch, useToast } from '../../components/ui';
import { useAdminStatus, useKill, useUnkill } from '../../api/hooks';
import { num } from '../../lib/format';
import { Confirm } from './Confirm';

export function KillCard() {
  const s = useAdminStatus();
  const kill = useKill(), unkill = useUnkill();
  const { toast } = useToast();
  const [ask, setAsk] = useState(false);
  const killed = s.data?.killed === true;
  const busy = kill.isPending || unkill.isPending;
  const run = () => (killed ? unkill : kill).mutateAsync().then(() => { setAsk(false); toast(killed ? 'Kill switch disarmed. LLM calls resume.' : 'Kill switch armed. All LLM calls are halted.'); }).catch((e: unknown) => { setAsk(false); toast(e instanceof Error ? e.message : 'Could not change the kill switch', { tone: 'bad' }); });
  return (
    <Card tag={killed ? 'Armed' : 'Standing by'} tagTone={killed ? 'crit' : 'neutral'} label="global kill switch" armed={killed} flush className="h-full">
      {s.error && !s.data ? <ErrorState error={s.error} onRetry={() => void s.refetch()} /> : (
        <>
          <div className="flex items-center justify-between gap-5 px-[22px] py-5">
            <div>
              <div id="kill-title" className="mb-1 flex items-center gap-2 font-display text-[15.5px] font-semibold"><OctagonX size={16} className={killed ? 'text-flagged' : 'text-ink-faint'} aria-hidden />Kill switch</div>
              <p className="max-w-[44ch] text-[13px] text-ink-soft">Stops every LLM call immediately, for the running run and for any new one. No further spend until it is disarmed.</p>
            </div>
            <span role="status" className="flex items-center gap-3">
              <span className="font-mono text-[11.5px] font-semibold text-ink-soft">{s.isLoading ? '...' : killed ? 'ON' : 'OFF'}</span>
              <Switch danger on={killed} onChange={() => setAsk(true)} disabled={s.isLoading || !!s.error || busy} label={killed ? 'Disarm the kill switch' : 'Arm the kill switch'} />
            </span>
          </div>
          <div className="flex flex-wrap items-center gap-2 border-t border-line px-[22px] py-3.5 text-[13px]">
            <Chip tone={killed ? 'crit' : 'good'} dot live={killed}>{killed ? 'LLM calls blocked' : 'LLM calls allowed'}</Chip>
            {s.data && <Chip>{num(s.data.budget_calls_per_hour)} calls/hour ceiling</Chip>}
            <span className="text-[12px] text-ink-faint">Live status, refreshed every 8 s.</span>
          </div>
        </>
      )}
      <Confirm open={ask} onClose={() => setAsk(false)} onConfirm={() => void run()} loading={busy} danger={!killed} title={killed ? 'Disarm the kill switch' : 'Arm the kill switch'} confirmLabel={killed ? 'Disarm and resume' : 'Arm kill switch'}>
        {killed
          ? <p>LLM calls will be allowed again. Runs that were halted do not restart by themselves: resume or start them from the run controls.</p>
          : <><p>Every LLM call stops right away, including the active run. This is the emergency stop for runaway spend.</p><p>You can disarm it here at any time.</p></>}
      </Confirm>
    </Card>
  );
}
