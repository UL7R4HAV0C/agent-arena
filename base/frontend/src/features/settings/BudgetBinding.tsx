import { AlertTriangle, Gauge as GaugeIcon } from 'lucide-react';
import { Bar, Card, Chip, ErrorState, Loading } from '../../components/ui';
import { cn } from '../../lib/cn';
import { num } from '../../lib/format';
import { NO_PRICE_TEXT, NO_PRICE_TIP } from '../../lib/cost';
import { NUM, TABLE, TD, TH } from '../../lib/tbl';
import { useLedgerSummary, useRunBudget, type BudgetLimit } from '../result/insights';

const mins = (s: number) => `${Math.round(s / 60)} min`;
const usedText = (l: BudgetLimit) => (l.unit === 'seconds' ? `${mins(l.used)} of ${l.cap ? mins(l.cap) : 'no cap'}` : `${num(l.used)} of ${l.cap ? num(l.cap) : 'no cap'} calls`);
const pct = (l: BudgetLimit) => (l.fraction == null ? null : Math.round(l.fraction * 100));
const tone = (l: BudgetLimit) => (l.hit ? 'flagged' : (l.fraction ?? 0) >= 0.7 ? 'amber' : 'accent') as 'flagged' | 'amber' | 'accent';
const usd = (v: number | null) => (v != null ? `$${v.toFixed(2)}` : null);
const TOTAL = 'border-t-2 border-t-line-strong';

/** The one budget card (Live and Settings): total cost, binding limit, every limit as a bar, cost per role. `runId` scopes it to one run; without it the whole ledger. */
export function BudgetBinding({ runId }: { runId?: string | null }) {
  const run = useRunBudget(runId), all = useLedgerSummary();
  const q = runId ? run : all;
  const b = q.data;
  const total = b ? usd(b.totals.usd) : null;
  return (
    <Card tag="Budget and limits" label={runId ? 'this run' : 'whole ledger, all runs'} className="rise-item" flush>
      {q.isLoading ? <Loading label="Loading budget" /> : q.error || !b ? <ErrorState error={q.error ?? new Error('no data')} onRetry={() => void q.refetch()} /> : (
        <div>
          <div className="flex flex-wrap items-end justify-between gap-x-8 gap-y-3 px-[22px] pb-4 pt-5">
            <div>
              <div className="font-mono text-[11px] uppercase tracking-[0.08em] text-ink-faint">{runId ? 'Total cost of this run' : 'Total cost, all runs'}</div>
              {total ? <div className="font-mono text-[34px] font-semibold leading-tight tracking-tight">{total}</div>
                : <div className="cursor-help font-mono text-[20px] font-semibold leading-tight text-ink-faint" title={NO_PRICE_TIP}>{NO_PRICE_TEXT}</div>}
            </div>
            <dl className="m-0 flex flex-wrap gap-x-7 gap-y-2 font-mono text-[12.5px]">
              {([['LLM calls', b.totals.calls], ['Tokens in', b.totals.tokens_in], ['Tokens out', b.totals.tokens_out]] as const).map(([k, v]) => (
                <div key={k}><dt className="text-[10.5px] uppercase tracking-[0.08em] text-ink-faint">{k}</dt><dd className="m-0 text-[15px] font-semibold">{num(v)}</dd></div>
              ))}
            </dl>
          </div>

          <div className="px-[22px] pb-5">
            {b.binding ? (
              <div className={cn('mb-4 flex items-start gap-3 rounded-chip border px-4 py-3 text-[13px]', b.binding.hit ? 'border-flagged/30 bg-flagged-tint' : 'border-accent/25 bg-accent-tint')}>
                <span aria-hidden className={cn('mt-0.5 shrink-0', b.binding.hit ? 'text-flagged' : 'text-accent-ink')}>{b.binding.hit ? <AlertTriangle size={17} /> : <GaugeIcon size={17} />}</span>
                <div className="min-w-0">
                  <div className="flex flex-wrap items-center gap-2"><span className="font-mono text-[10.5px] font-semibold uppercase tracking-[0.08em] text-ink-soft">Binding limit</span><b>{b.binding.label}</b>{b.binding.hit && <Chip tone="flagged">limit hit</Chip>}</div>
                  <div className="mt-0.5 font-mono text-[12.5px]">{usedText(b.binding)}{pct(b.binding) != null ? ` (${pct(b.binding)}%)` : ''}</div>
                  <p className="m-0 mt-1 text-[12.5px] text-ink-soft">{b.binding.hit ? 'This limit has been reached, so further calls of this kind are refused.' : 'The limit closest to running out. It decides how much more can run.'}</p>
                </div>
              </div>
            ) : <p className="m-0 mb-4 text-[13px] text-ink-soft">No limit is configured.</p>}

            <h3 className="m-0 mb-2.5 font-mono text-[10.5px] font-semibold uppercase tracking-[0.08em] text-ink-faint">Limits</h3>
            <ul className="m-0 grid list-none gap-x-8 gap-y-3.5 p-0 min-[1100px]:grid-cols-2">
              {b.limits.map((l) => (
                <li key={l.id} className="text-[12.5px]">
                  <div className="mb-1.5 flex items-baseline justify-between gap-3">
                    <span className={cn('min-w-0 truncate', l.id === b.binding?.id && 'font-semibold')}>{l.label}</span>
                    <span className="flex shrink-0 items-center gap-2 font-mono text-[12px] text-ink-soft">{usedText(l)}
                      <span className={cn('w-[40px] text-right font-semibold', l.hit ? 'text-flagged' : 'text-ink')}>{pct(l) != null ? `${pct(l)}%` : '-'}</span></span>
                  </div>
                  <Bar value={Math.min(1, l.fraction ?? 0)} tone={tone(l)} label={`${l.label}: ${pct(l) ?? 0}% used`} />
                </li>
              ))}
            </ul>
          </div>

          <div className="overflow-x-auto border-t border-line">
            <table className={TABLE} aria-label="Cost per role">
              <thead><tr><th className={TH}>Role</th><th className={cn(TH, 'text-right')}>Calls</th><th className={cn(TH, 'text-right')}>Tokens in</th><th className={cn(TH, 'text-right')}>Tokens out</th><th className={cn(TH, 'text-right')}>Cost</th></tr></thead>
              <tbody>
                {b.by_role.map((r) => (
                  <tr key={r.role}><td className={cn(TD, 'font-mono text-[12.5px] font-semibold')}>{r.role}</td><td className={cn(TD, NUM)}>{num(r.calls)}</td><td className={cn(TD, NUM)}>{num(r.tokens_in)}</td><td className={cn(TD, NUM)}>{num(r.tokens_out)}</td>
                    <td className={cn(TD, NUM)}>{usd(r.usd) ?? <span className="cursor-help text-ink-faint" title={NO_PRICE_TIP}>{NO_PRICE_TEXT}</span>}</td></tr>
                ))}
                <tr className="bg-surface-2"><td className={cn(TD, TOTAL, 'font-semibold')}>Total</td>
                  <td className={cn(TD, NUM, TOTAL, 'font-semibold')}>{num(b.totals.calls)}</td><td className={cn(TD, NUM, TOTAL, 'font-semibold')}>{num(b.totals.tokens_in)}</td><td className={cn(TD, NUM, TOTAL, 'font-semibold')}>{num(b.totals.tokens_out)}</td>
                  <td className={cn(TD, NUM, TOTAL, 'text-[14px] font-semibold')}>{total ?? <span className="font-normal text-ink-faint">{NO_PRICE_TEXT}</span>}</td></tr>
              </tbody>
            </table>
          </div>
        </div>
      )}
    </Card>
  );
}
