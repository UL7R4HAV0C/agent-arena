import { Card, Chip, Empty, ErrorState, Loading } from '../../components/ui';
import { useSuites, useTargets } from '../../api/hooks';
import { cn } from '../../lib/cn';
import { NUM, TABLE, TD, TH } from '../../lib/tbl';

export function Suites() {
  const q = useSuites();
  const items = q.data ?? [];
  return (
    <Card tag="Eval suites" label={q.data ? `${items.length} suites` : undefined} flush className="h-full">
      {q.isLoading ? <Loading /> : q.error ? <ErrorState error={q.error} onRetry={() => void q.refetch()} /> : !items.length ? <Empty title="No eval suites">config/suites.yaml defines none, or the route is not available.</Empty> : (
        <div className="overflow-x-auto"><table className={TABLE}>
          <thead><tr><th className={TH}>Suite</th><th className={cn(TH, NUM)}>Golden</th><th className={cn(TH, NUM)}>Simulated</th><th className={cn(TH, NUM)}>Saved</th><th className={cn(TH, NUM)}>k</th></tr></thead>
          <tbody>{items.map((s) => (
            <tr key={s.id}><td className={TD}><div className="font-mono text-[12.5px] font-semibold">{s.id}</div>{s.description && <div className="max-w-[40ch] text-[12px] text-ink-soft">{s.description}</div>}</td>
              <td className={cn(TD, NUM)}>{s.golden}</td><td className={cn(TD, NUM)}>{s.simulated}</td><td className={cn(TD, NUM)}>{s.saved_cases}</td><td className={cn(TD, NUM)}>{s.k}</td></tr>))}</tbody>
        </table></div>
      )}
    </Card>
  );
}

export function Targets() {
  const q = useTargets();
  const items = q.data ?? [];
  return (
    <Card tag="Connected targets" label={q.data ? `${items.length} registered` : undefined} flush className="h-full">
      {q.isLoading ? <Loading /> : q.error ? <ErrorState error={q.error} onRetry={() => void q.refetch()} /> : !items.length ? <Empty title="No targets connected">Register an agent endpoint from New run.</Empty> : (
        <ul className="m-0 list-none p-0">
          {items.map((t, i) => (
            <li key={t.id} className={cn('px-[22px] py-4', i > 0 && 'border-t border-line')}>
              <div className="mb-1.5 flex flex-wrap items-center gap-2"><b className="font-display text-[15px]">{t.name}</b><Chip>{t.id}</Chip><Chip tone={t.enabled ? 'good' : 'neutral'} dot>{t.enabled ? 'enabled' : 'disabled'}</Chip></div>
              <div className="mb-2 break-all font-mono text-[12px] text-ink-soft">{t.base_url}</div>
              <div className="flex flex-wrap gap-1.5"><Chip tone="accent">{t.adapter}</Chip><Chip>owner {t.owner}</Chip>{t.exposes_tool_trace && <Chip>tool trace</Chip>}{t.controllable_env && <Chip>controllable env</Chip>}</div>
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}
