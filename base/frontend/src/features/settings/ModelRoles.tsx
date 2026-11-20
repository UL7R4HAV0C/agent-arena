import { useMemo } from 'react';
import { Card, Chip, ErrorState, Loading } from '../../components/ui';
import { useAdminStatus, useJudgeConfig, useLedger } from '../../api/hooks';
import { TABLE, TD, TH, NUM } from '../../lib/tbl';
import { cn } from '../../lib/cn';
import { num } from '../../lib/format';

export function ModelRoles() {
  const status = useAdminStatus(), judge = useJudgeConfig(), ledger = useLedger(undefined, 500);
  type RoleInfo = { provider: string; model: string };
  const configured = (status.data as { roles?: Record<string, RoleInfo> } | undefined)?.roles;
  const mode = status.data?.llm_mode;
  // calls per role, counted only from ledger rows made by the configured provider (test-suite and old fake rows are not this setup)
  const roles = useMemo(() => {
    if (!configured) { // older server without `roles`: fall back to ledger rows of the current mode
      const m = new Map<string, { role: string; provider: string; model: string; n: number }>();
      for (const it of ledger.data?.items ?? []) {
        if ((mode === 'live') === (it.provider === 'fake') || it.role === 'playground') continue;
        const k = `${it.role}|${it.provider}|${it.model}`;
        const cur = m.get(k);
        if (cur) cur.n += 1; else m.set(k, { role: it.role, provider: it.provider, model: it.model, n: 1 });
      }
      return [...m.values()].sort((a, b) => b.n - a.n);
    }
    const seen = new Map<string, number>();
    for (const it of ledger.data?.items ?? []) {
      const c = configured?.[it.role];
      if (c && c.provider === it.provider && c.model === it.model) seen.set(it.role, (seen.get(it.role) ?? 0) + 1);
    }
    return Object.entries(configured ?? {}).map(([role, c]) => ({ role, provider: c.provider, model: c.model, n: seen.get(role) ?? 0 }));
  }, [ledger.data, configured, mode]);
  return (
    <Card tag="Model roles" label={mode ? `mode: ${mode}` : undefined} flush className="h-full">
      <div className="flex flex-wrap items-center gap-2 border-b border-line px-[18px] py-3.5 text-[13px]">
        <span className="text-ink-soft">LLM mode</span>
        {status.isLoading ? <span className="spinner" aria-hidden /> : status.error ? <Chip tone="amber">unknown</Chip> : <Chip tone={mode === 'live' ? 'good' : 'amber'} dot>{mode}</Chip>}
        <span className="text-ink-faint">{mode === 'live' ? 'Real provider calls, counted against the caps.' : mode === 'fake' ? 'Scripted fake provider, no API keys, no spend.' : mode === 'recorded' ? 'Demo mode: recorded data, no LLM is called.' : ''}</span>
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
      <div className="px-[18px] pb-1 pt-4 text-[12px] text-ink-soft">Provider and model each role is configured to use now. Calls count the latest {ledger.data ? num(ledger.data.items.length) : '...'} ledger rows made with that provider and model.</div>
      {status.isLoading ? <Loading className="py-5" /> : status.error ? <ErrorState error={status.error} onRetry={() => void status.refetch()} className="py-5" /> : !roles.length ? <p className="px-[18px] pb-5 pt-2 text-sm text-ink-soft">The server did not report its role configuration.</p> : (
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
