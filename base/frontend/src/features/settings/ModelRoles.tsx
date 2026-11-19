import { useMemo } from 'react';
import { Card, Chip, ErrorState, Loading } from '../../components/ui';
import { useAdminStatus, useJudgeConfig, useLedger } from '../../api/hooks';
import { TABLE, TD, TH, NUM } from '../../lib/tbl';
import { cn } from '../../lib/cn';
import { num } from '../../lib/format';

export function ModelRoles() {
  const status = useAdminStatus(), judge = useJudgeConfig(), ledger = useLedger(undefined, 500);
  const roles = useMemo(() => {
    const m = new Map<string, { role: string; provider: string; model: string; n: number }>();
    for (const it of ledger.data?.items ?? []) {
      const k = `${it.role}|${it.provider}|${it.model}`;
      const cur = m.get(k);
      if (cur) cur.n += 1; else m.set(k, { role: it.role, provider: it.provider, model: it.model, n: 1 });
    }
    return [...m.values()].sort((a, b) => b.n - a.n);
  }, [ledger.data]);
  const mode = status.data?.llm_mode;
  return (
    <Card tag="Model roles" label={mode ? `mode: ${mode}` : undefined} flush className="h-full">
      <div className="flex flex-wrap items-center gap-2 border-b border-line px-[18px] py-3.5 text-[13px]">
        <span className="text-ink-soft">LLM mode</span>
        {status.isLoading ? <span className="spinner" aria-hidden /> : status.error ? <Chip tone="amber">unknown</Chip> : <Chip tone={mode === 'live' ? 'good' : 'amber'} dot>{mode}</Chip>}
        <span className="text-ink-faint">{mode === 'live' ? 'Real provider calls, counted against the caps.' : mode === 'fake' ? 'Scripted fake provider, no spend.' : ''}</span>
      </div>
      <div className="border-b border-line px-[18px] py-4">
        <div className="mb-2 font-mono text-[10.5px] font-semibold uppercase tracking-[0.08em] text-ink-faint">Judge</div>
        {judge.isLoading ? <Loading className="py-3" /> : judge.error ? <ErrorState error={judge.error} onRetry={() => void judge.refetch()} className="py-4" /> : judge.data && (
          <div className="flex flex-wrap items-center gap-2">
            <Chip tone="accent">{judge.data.provider}</Chip><Chip>{judge.data.model}</Chip><Chip>ensemble k={judge.data.ensemble_k}</Chip>
            <Chip tone={judge.data.frozen ? 'good' : 'amber'}>{judge.data.frozen ? 'frozen' : 'not frozen'}</Chip>
            <Chip tone={judge.data.calibrated ? 'good' : 'amber'}>{judge.data.calibrated ? 'calibrated' : 'not calibrated'}</Chip>
            <span className="font-mono text-[11.5px] text-ink-faint" title={judge.data.judge_config_hash}>{judge.data.judge_config_hash.slice(0, 15)}</span>
          </div>
        )}
      </div>
      <div className="px-[18px] pb-1 pt-4 text-[12px] text-ink-soft">Roles seen in the latest {ledger.data ? num(ledger.data.items.length) : '...'} ledger calls (the API has no static role-to-model table):</div>
      {ledger.isLoading ? <Loading className="py-5" /> : ledger.error ? <ErrorState error={ledger.error} onRetry={() => void ledger.refetch()} className="py-5" /> : !roles.length ? <p className="px-[18px] pb-5 pt-2 text-sm text-ink-soft">No LLM call has been recorded yet.</p> : (
        <div className="overflow-x-auto">
          <table className={TABLE}>
            <thead><tr><th className={TH}>Role</th><th className={TH}>Provider</th><th className={TH}>Model</th><th className={cn(TH, NUM)}>Calls</th></tr></thead>
            <tbody>{roles.map((r) => <tr key={`${r.role}${r.provider}${r.model}`}><td className={cn(TD, 'font-semibold')}>{r.role}</td><td className={TD}><Chip tone={r.provider === 'fake' ? 'neutral' : 'accent'}>{r.provider}</Chip></td><td className={cn(TD, 'font-mono text-[12px]')}>{r.model}</td><td className={cn(TD, NUM)}>{r.n}</td></tr>)}</tbody>
          </table>
        </div>
      )}
    </Card>
  );
}
