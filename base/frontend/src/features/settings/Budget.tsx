import { BudgetBinding } from './BudgetBinding';
import { Info } from 'lucide-react';
import { Bar, Card, Chip, Empty, ErrorState, Loading } from '../../components/ui';
import { useBudgetActivities } from '../../api/hooks';
import { cn } from '../../lib/cn';
import { num } from '../../lib/format';
import { NO_PRICE_TIP } from '../../lib/cost';
import { NUM, TABLE, TD, TH } from '../../lib/tbl';

export function Budget() {
  const q = useBudgetActivities();
  const acts = Object.entries(q.data?.activities ?? {}).sort((a, b) => (b[1].percent_of_cap ?? -1) - (a[1].percent_of_cap ?? -1) || Object.values(b[1].calls).reduce((s, n) => s + n, 0) - Object.values(a[1].calls).reduce((s, n) => s + n, 0));
  const priced = acts.some(([, u]) => u.usd > 0); // all prices 0 means pricing.yaml was never filled in: a $0.00 would read as free
  return (
    <div className="flex flex-col gap-[18px]">
    <BudgetBinding />
    <Card tag="Budget caps per activity" label="calls per provider" flush className="rise-item">
      {q.isLoading ? <Loading /> : q.error ? <ErrorState error={q.error} onRetry={() => void q.refetch()} /> : !acts.length ? <Empty title="No activity recorded yet">Usage appears here after the first LLM call.</Empty> : (
        <div className="overflow-x-auto">
          <table className={TABLE}>
            <thead><tr><th className={TH}>Activity</th><th className={TH}>Calls / cap, by provider</th><th className={cn(TH, NUM)}>Tokens in</th><th className={cn(TH, NUM)}>Tokens out</th><th className={TH} style={{ minWidth: 170 }}>Cap used</th><th className={cn(TH, NUM)}>Cost</th></tr></thead>
            <tbody>
              {acts.map(([name, u]) => {
                const pc = u.percent_of_cap, uncapped = pc == null, tone = uncapped ? 'accent' : pc >= 90 ? 'flagged' : pc >= 70 ? 'amber' : 'accent';
                return (
                  <tr key={name}>
                    <td className={cn(TD, 'font-mono text-[12.5px] font-semibold')}>{name}</td>
                    <td className={TD}>
                      <div className="flex flex-wrap gap-1.5">
                        {Object.entries(u.calls).map(([prov, n]) => { const cap = u.caps?.[prov]; return <Chip key={prov} tone={cap && n / cap >= 0.9 ? 'flagged' : 'neutral'}>{prov} {num(n)}{cap ? ` / ${num(cap)}` : ' / no cap'}</Chip>; })}
                      </div>
                    </td>
                    <td className={cn(TD, NUM)}>{num(u.tokens_in)}</td><td className={cn(TD, NUM)}>{num(u.tokens_out)}</td>
                    <td className={TD}>
                      {uncapped ? <span className="text-[12px] text-ink-faint">uncapped</span> : (
                        <div className="flex items-center gap-2.5"><Bar className="flex-1" label={`${name} cap used`} value={pc / 100} tone={tone} /><span className="w-[44px] text-right font-mono text-[12px]">{pc.toFixed(1)}%</span></div>
                      )}
                    </td>
                    <td className={cn(TD, NUM)}>{priced ? `$${u.usd.toFixed(2)}` : <span className="cursor-help text-ink-faint" title={NO_PRICE_TIP}>cost not configured</span>}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
      <p className="flex items-start gap-2 border-t border-line bg-surface-2 px-[18px] py-3 text-[12.5px] text-ink-soft"><Info size={14} className="mt-0.5 shrink-0" aria-hidden /><span>{!priced && acts.length > 0 && <><b className="text-ink">Cost is not configured:</b> the prices in <code className="font-mono text-[12px] text-ink">config/pricing.yaml</code> are 0, so tokens are shown but no dollar amount. </>}<b className="text-ink">Per-run safety limits:</b> each run has a Max cost (USD) and a Max time (minutes), chosen in New run before it starts. The run stops by itself when it has spent that much or has run that long. The per-activity caps below are a separate server-wide guard, read-only here. They live in <code className="font-mono text-[12px] text-ink">config/budget.yaml</code> and are loaded when the arena starts: edit the file and restart the arena to change them. When an activity reaches its cap its LLM calls are refused.</span></p>
    </Card>
    </div>
  );
}
