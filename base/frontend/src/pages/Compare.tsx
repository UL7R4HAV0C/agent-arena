import { useMemo } from 'react';
import { useSearchParams } from 'react-router-dom';
import { GitCompareArrows } from 'lucide-react';
import { useCompare, useRuns } from '../api/hooks';
import { Button, Card, Chip, Empty, ErrorState, Loading, Page, PageHead } from '../components/ui';
import { CompareView, SwapIcon } from '../features/compare/CompareView';
import { runLabel } from '../features/compare/util';
import { isUuid } from '../lib/ids';

function RunSelect({ label, value, onChange, exclude }: { label: string; value: string; onChange: (id: string) => void; exclude?: string }) {
  const runs = useRuns();
  const items = runs.data ?? [];
  return (
    <label className="flex min-w-[260px] flex-1 flex-col gap-1.5">
      <span className="text-[11px] font-semibold uppercase tracking-[0.05em] text-ink-soft">{label}</span>
      <select aria-label={label} value={value} onChange={(e) => onChange(e.target.value)}
        className="w-full cursor-pointer rounded-btn border border-line bg-surface px-3 py-2.5 font-mono text-[12.5px] font-semibold text-ink transition hover:border-line-strong focus:border-accent">
        <option value="">Choose a run…</option>
        {value && !items.some((r) => r.id === value) && <option value={value}>{value.slice(0, 8)}</option>}
        {items.map((r) => <option key={r.id} value={r.id} disabled={r.id === exclude}>{runLabel(r)}</option>)}
      </select>
    </label>
  );
}

export default function ComparePage() {
  const [sp, setSp] = useSearchParams();
  const a = sp.get('a') ?? '', b = sp.get('b') ?? '';
  const ok = isUuid(a) && isUuid(b);
  const runs = useRuns();
  const q = useCompare(ok ? a : null, ok ? b : null);
  const set = (k: 'a' | 'b', v: string) => { const n = new URLSearchParams(sp); if (v) n.set(k, v); else n.delete(k); setSp(n, { replace: true }); };
  const swap = () => { const n = new URLSearchParams(); if (b) n.set('a', b); if (a) n.set('b', a); setSp(n, { replace: true }); };
  const count = useMemo(() => (runs.data ?? []).length, [runs.data]);

  let body;
  if (runs.isLoading) body = <Card><Loading label="Loading runs" /></Card>;
  else if (count < 2 && !ok) body = <Card><Empty icon={<GitCompareArrows size={20} />} title="You need two runs to compare">{count === 0 ? 'No run has been started yet.' : 'Only one run exists so far.'} Start another run, then pick the two here.</Empty></Card>;
  else if (!a || !b) body = <Card><Empty compact icon={<GitCompareArrows size={20} />} title="Pick two runs">Run A is the baseline and run B is the one you want to judge against it. Typical use: a run on the original prompt against a run on the patched version.</Empty></Card>;
  else if (!ok) body = <Card><ErrorState title="Not a valid run id" error="The a and b values in the address must be run ids. Pick the runs from the lists above." /></Card>;
  else if (q.isLoading) body = <Card><Loading label="Comparing the two runs" /></Card>;
  else if (q.error) body = <Card><ErrorState error={q.error} onRetry={() => void q.refetch()} title="Could not compare these runs" /></Card>;
  else if (q.data) body = <CompareView data={q.data} />;

  return (
    <Page>
      <PageHead kicker={<><Chip tone="accent" dot>Compare</Chip><span>two runs</span></>} title="Compare two runs">Put two runs side by side: metrics, verified findings by severity, and which personas were fixed, regressed or stayed the same.</PageHead>
      <div className="rise space-y-[18px]">
        <Card tag="Choose runs" bodyClassName="!pb-5">
          <div className="flex flex-wrap items-end gap-3">
            <RunSelect label="Run A (baseline)" value={a} onChange={(v) => set('a', v)} exclude={b} />
            <Button icon={<SwapIcon />} aria-label="Swap A and B" title="Swap A and B" onClick={swap} disabled={!a && !b}>Swap</Button>
            <RunSelect label="Run B (to judge)" value={b} onChange={(v) => set('b', v)} exclude={a} />
          </div>
        </Card>
        {body}
      </div>
    </Page>
  );
}
