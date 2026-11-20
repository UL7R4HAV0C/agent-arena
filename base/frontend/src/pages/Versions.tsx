import { useEffect, useMemo, useState } from 'react';
import { GitBranch } from 'lucide-react';
import { useSearchParams } from 'react-router-dom';
import { useAgents, useLineage, TEST_MODE, isTestId } from '../api/hooks';
import { Card, Chip, Empty, ErrorState, Loading, Page, PageHead } from '../components/ui';
import { DiffCard } from '../features/versions/DiffCard';
import { Legend, NodeChips, VersionTree } from '../features/versions/VersionTree';

export default function VersionsPage() {
  const [sp] = useSearchParams();
  const agents = useAgents();
  const roots = useMemo(() => {
    const all = agents.data ?? [], ids = new Set(all.map((a) => a.id));
    return all.filter((a) => !a.parent_id || !ids.has(a.parent_id)).map((a) => a.id);
  }, [agents.data]);
  const [rootPick, setRootPick] = useState<string | null>(sp.get('agent'));
  const root = rootPick && roots.includes(rootPick) ? rootPick : roots.includes('bb-v0') ? 'bb-v0' : roots[0] ?? null;
  const lin = useLineage(root);
  const nodes = useMemo(() => (lin.data ?? []).filter((n) => TEST_MODE || !isTestId(n.id)), [lin.data]);
  const [pick, setPick] = useState<{ from: string | null; to: string | null }>({ from: null, to: null });

  // default: the newest version against its parent; a stale pick (agent switched) is reset
  useEffect(() => {
    if (!nodes.length) return;
    const ids = new Set(nodes.map((n) => n.id));
    setPick((p) => {
      if (p.from && p.to && ids.has(p.from) && ids.has(p.to)) return p;
      const newest = [...nodes].sort((a, b) => (b.created_at ?? '').localeCompare(a.created_at ?? ''))[0];
      return newest.parent_id && ids.has(newest.parent_id) ? { from: newest.parent_id, to: newest.id } : { from: null, to: null };
    });
  }, [nodes]);
  const onPick = (id: string) => setPick((p) => (id === p.to || id === p.from ? p : !p.from ? { from: id, to: p.to } : !p.to ? { from: p.from, to: id } : { from: p.to, to: id }));

  const loading = agents.isLoading || (!!root && lin.isLoading);
  const err = agents.error ?? lin.error;
  const sel = (id: string | null) => nodes.find((n) => n.id === id);
  const promoted = nodes.filter((n) => n.status === 'promoted').length, rejected = nodes.filter((n) => n.status === 'rejected').length;

  return (
    <Page>
      <PageHead kicker={<><Chip tone="accent" dot>Versions</Chip><span>lineage and prompt diff</span></>} title="Version history">How an agent's prompt changed from the original, which patches were promoted or rejected, and exactly what each patch added or removed.</PageHead>
      <div className="rise grid items-start gap-[18px] min-[1440px]:grid-cols-2 [&>*]:min-w-0">
        <Card tag="Lineage" label={nodes.length ? `${nodes.length} versions · ${promoted} promoted · ${rejected} rejected` : undefined}
          actions={roots.length > 1 && root ? (
            <select aria-label="Agent" value={root} onChange={(e) => { setRootPick(e.target.value); setPick({ from: null, to: null }); }} className="cursor-pointer rounded-btn border border-line bg-surface px-3 py-1.5 font-mono text-[12.5px] font-semibold text-ink focus:border-accent">
              {roots.map((r) => <option key={r} value={r}>{r}</option>)}
            </select>
          ) : undefined}>
          {loading ? <Loading label="Loading versions" />
            : err ? <ErrorState error={err} onRetry={() => { void agents.refetch(); void lin.refetch(); }} title="Could not load versions" />
            : !root || !nodes.length ? <Empty icon={<GitBranch size={20} />} title="No versions yet">Register an agent from New run. Every patch the blue team writes adds a child version here.</Empty>
            : (
              <>
                <Legend />
                <VersionTree nodes={nodes} from={pick.from} to={pick.to} onPick={onPick} />
                {(sel(pick.from) || sel(pick.to)) && (
                  <div className="mt-4 space-y-2">
                    {([['A', pick.from], ['B', pick.to]] as const).map(([s, id]) => { const n = sel(id); return n && <div key={s} className="flex flex-wrap items-center gap-2"><span className="w-4 font-mono text-[11px] font-bold text-accent-ink">{s}</span><NodeChips n={n} /></div>; })}
                  </div>
                )}
              </>
            )}
        </Card>
        {root && nodes.length > 0 && <DiffCard agentId={root} from={pick.from} to={pick.to} nodes={nodes} />}
      </div>
    </Page>
  );
}
