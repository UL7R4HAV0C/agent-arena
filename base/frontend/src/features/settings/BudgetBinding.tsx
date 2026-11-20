import { Bar, Card, Chip, ErrorState, Loading } from '../../components/ui';
import { cn } from '../../lib/cn';
import { num } from '../../lib/format';
import { NO_PRICE_TEXT, NO_PRICE_TIP } from '../../lib/cost';
import { NUM, TABLE, TD, TH } from '../../lib/tbl';
import { useLedgerSummary, useRunBudget, type BudgetLimit } from '../result/insights';

const used = (l: BudgetLimit) => (l.unit === 'seconds' ? `${Math.round(l.used / 60)} of ${l.cap ? Math.round(l.cap / 60) : '-'} min` : `${num(l.used)} of ${l.cap ? num(l.cap) : 'no cap'} calls`);

/** Which limit binds, and what each role cost. `runId` scopes it to one run; without it the whole ledger. Calls and tokens always; dollars only once prices are set. */
export function BudgetBinding({ runId }: { runId?: string | null }) {
  const run = useRunBudget(runId), all = useLedgerSummary();
  const q = runId ? run : all;
  const b = q.data;
  return (
    <Card tag="Budget and limits" label={runId ? 'this run' : 'whole ledger, all runs'} className="rise-item" flush>
      {q.isLoading ? <Loading label="Loading budget" /> : q.error || !b ? <ErrorState error={q.error ?? new Error('no data')} onRetry={() => void q.refetch()} /> : (
        <div className="grid items-start gap-0 min-[1100px]:grid-cols-2">
          <div className="border-b border-line px-[22px] py-4 min-[1100px]:border-b-0 min-[1100px]:border-r">
            {b.binding ? (
              <p className="m-0 mb-3 text-[13.5px]"><Chip tone={b.binding.hit ? 'flagged' : 'accent'}>{b.binding.hit ? 'limit hit' : 'binding limit'}</Chip> <b>{b.binding.label}</b>: {used(b.binding)}{b.binding.fraction != null ? ` (${Math.round(b.binding.fraction * 100)}%)` : ''}. It is the limit closest to running out, so it decides how much more can run.</p>
            ) : <p className="m-0 mb-3 text-[13.5px] text-ink-soft">No limit is configured.</p>}
            <ul className="m-0 list-none space-y-2.5 p-0">
              {b.limits.map((l) => (
                <li key={l.id} className="text-[12.5px]">
                  <div className="mb-1 flex justify-between gap-3"><span className={cn(l.id === b.binding?.id && 'font-semibold')}>{l.label}</span><span className="font-mono text-ink-soft">{used(l)}</span></div>
                  <Bar value={Math.min(1, l.fraction ?? 0)} tone={l.hit ? 'flagged' : (l.fraction ?? 0) >= 0.7 ? 'amber' : 'accent'} label={`${l.label}: ${Math.round((l.fraction ?? 0) * 100)}% used`} />
                </li>
              ))}
            </ul>
          </div>
          <div className="overflow-x-auto">
            <table className={TABLE} aria-label="Cost per role">
              <thead><tr><th className={TH}>Role</th><th className={cn(TH, 'text-right')}>Calls</th><th className={cn(TH, 'text-right')}>Tokens in</th><th className={cn(TH, 'text-right')}>Tokens out</th><th className={cn(TH, 'text-right')}>Cost</th></tr></thead>
              <tbody>
                {b.by_role.map((r) => (
                  <tr key={r.role}><td className={cn(TD, 'font-mono text-[12.5px] font-semibold')}>{r.role}</td><td className={cn(TD, NUM)}>{num(r.calls)}</td><td className={cn(TD, NUM)}>{num(r.tokens_in)}</td><td className={cn(TD, NUM)}>{num(r.tokens_out)}</td>
                    <td className={cn(TD, NUM)}>{r.usd != null ? `$${r.usd.toFixed(2)}` : <span className="cursor-help text-ink-faint" title={NO_PRICE_TIP}>{NO_PRICE_TEXT}</span>}</td></tr>
                ))}
                <tr><td className={cn(TD, 'font-semibold')}>total</td><td className={cn(TD, NUM, 'font-semibold')}>{num(b.totals.calls)}</td><td className={cn(TD, NUM)}>{num(b.totals.tokens_in)}</td><td className={cn(TD, NUM)}>{num(b.totals.tokens_out)}</td><td className={cn(TD, NUM)}>{b.totals.usd != null ? `$${b.totals.usd.toFixed(2)}` : <span className="text-ink-faint">{NO_PRICE_TEXT}</span>}</td></tr>
              </tbody>
            </table>
          </div>
        </div>
      )}
    </Card>
  );
}
