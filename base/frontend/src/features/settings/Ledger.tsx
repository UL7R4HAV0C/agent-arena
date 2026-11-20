import { useState } from 'react';
import { tzLabel } from '../../lib/tz';
import { Card, Chip, Empty, ErrorState, Loading, Button, ScrollBox } from '../../components/ui';
import { useBudgetActivities, useLedger } from '../../api/hooks';
import { cn } from '../../lib/cn';
import { num } from '../../lib/format';
import { NUM, TABLE, TD, TH } from '../../lib/tbl';

const fmtTs = (iso: string) => { const d = new Date(iso); return Number.isNaN(+d) ? iso : d.toLocaleString('en-GB', { month: 'short', day: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false }); };
const sel = 'cursor-pointer rounded-btn border border-line bg-surface px-3 py-1.5 font-mono text-[12.5px] font-semibold text-ink hover:border-line-strong focus:border-accent';

export function Ledger() {
  const [activity, setActivity] = useState('');
  const [limit, setLimit] = useState(50);
  const q = useLedger(activity || undefined, limit);
  const acts = Object.keys(useBudgetActivities().data?.activities ?? {});
  const t = q.data?.totals ?? {};
  const n = (k: string) => (typeof t[k] === 'number' ? (t[k] as number) : null);
  const items = q.data?.items ?? [];
  return (
    <Card tag="Cost ledger" label={q.data ? `newest ${items.length}${n('calls') != null ? ` of ${num(n('calls'))}` : ''}` : undefined} flush className="rise-item"
      actions={<div className="flex flex-wrap items-center gap-2">
        <select aria-label="Filter by activity" className={sel} value={activity} onChange={(e) => setActivity(e.target.value)}><option value="">all activities</option>{acts.map((a) => <option key={a} value={a}>{a}</option>)}</select>
        <select aria-label="Rows to show" className={sel} value={limit} onChange={(e) => setLimit(+e.target.value)}>{[25, 50, 100, 250, 500].map((l) => <option key={l} value={l}>{l} rows</option>)}</select>
      </div>}>
      <div className="flex flex-wrap items-center gap-2 border-b border-line px-[18px] py-3 text-[12.5px] text-ink-soft">
        <span>Totals{activity ? ` for ${activity}` : ' (all calls)'}:</span>
        {n('calls') != null && <Chip tone="accent">{num(n('calls'))} calls</Chip>}
        {n('tokens_in') != null && <Chip>{num(n('tokens_in'))} tokens in</Chip>}
        {n('tokens_out') != null && <Chip>{num(n('tokens_out'))} tokens out</Chip>}
        {Object.entries(t).filter(([k]) => !['calls', 'tokens_in', 'tokens_out'].includes(k) && typeof t[k] === 'number').map(([k, v]) => <Chip key={k}>{k} {num(v as number)}</Chip>)}
      </div>
      {q.isLoading ? <Loading /> : q.error ? <ErrorState error={q.error} onRetry={() => void q.refetch()} /> : !items.length ? <Empty title="No ledger rows">{activity ? `No call is recorded for "${activity}".` : 'No LLM call has been recorded yet.'}</Empty> : (
        <>
          <ScrollBox className="max-h-[440px] overflow-x-auto">
            <table className={TABLE}>
              <thead className="sticky top-0"><tr><th className={TH} title={tzLabel()}>Time (local)</th><th className={TH}>Activity</th><th className={TH}>Role</th><th className={TH}>Provider</th><th className={TH}>Model</th><th className={cn(TH, NUM)}>In</th><th className={cn(TH, NUM)}>Out</th><th className={cn(TH, NUM)}>Latency</th></tr></thead>
              <tbody>{items.map((it, i) => (
                <tr key={`${it.ts}${i}`}>
                  <td className={cn(TD, 'whitespace-nowrap font-mono text-[11.5px] text-ink-faint')}>{fmtTs(it.ts)}</td>
                  <td className={cn(TD, 'font-mono text-[12px]')}>{it.activity}</td>
                  <td className={TD}>{it.role}</td>
                  <td className={TD}><Chip tone={it.provider === 'fake' ? 'neutral' : 'accent'}>{it.provider}</Chip>{it.cached && <Chip className="ml-1">cached</Chip>}</td>
                  <td className={cn(TD, 'font-mono text-[11.5px] text-ink-soft')}>{it.model}</td>
                  <td className={cn(TD, NUM)}>{num(it.tokens_in)}</td><td className={cn(TD, NUM)}>{num(it.tokens_out)}</td>
                  <td className={cn(TD, NUM)}>{it.latency_ms == null ? '-' : `${num(it.latency_ms)} ms`}</td>
                </tr>))}</tbody>
            </table>
          </ScrollBox>
          <div className="flex items-center justify-between gap-3 border-t border-line px-[18px] py-3 text-[12.5px] text-ink-soft">
            <span>Showing the newest {items.length} rows{limit >= 500 ? ' (the API maximum)' : ''}.</span>
            {items.length >= limit && limit < 500 && <Button size="sm" onClick={() => setLimit((l) => Math.min(500, l * 2))}>Load more</Button>}
          </div>
        </>
      )}
    </Card>
  );
}
