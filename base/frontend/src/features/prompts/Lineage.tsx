import { useMemo, useState } from 'react';
import { Card, Chip, Empty, ErrorState, Loading } from '../../components/ui';
import { GitBranch } from 'lucide-react';
import { cn } from '../../lib/cn';
import { num } from '../../lib/format';
import { layoutTree, mergeVersions, ORIGIN_TONE, STATUS_TONE } from './util';
import { useVersionFamilies } from '../../components/VersionPicker';
import { AgentCards } from '../../components/AgentVersionBlocks';
import { isTestId, TEST_MODE } from '../../api/hooks';
import type { AgentListItem, VersionRow } from '../../api/types';

const COL = 236, ROW = 54, NODE_W = 184, NODE_H = 40, PAD = 8;

const STATUS_BORDER: Record<string, string> = { promoted: 'var(--good)', rejected: 'var(--flagged)', candidate: 'var(--amber)' };

export function Lineage({ agents, versions, loading, error, selected, onSelect, current, start, onRetry }: {
  agents?: AgentListItem[]; versions?: VersionRow[]; loading: boolean; error: unknown; selected: string | null; onSelect: (id: string) => void;
  current?: string | null; start?: string | null; onRetry: () => void;
}) {
  const [showAll, setShowAll] = useState(false);
  // versions without a prompt folder (legacy rows) cannot be opened or run: not shown. Of many sibling patches only the newest few are drawn.
  const { families } = useVersionFamilies();
  const [famPick, setFamPick] = useState<string | null>(null);
  const merged = useMemo(() => mergeVersions(agents ?? [], versions ?? []).filter((n) => n.inAgents && (TEST_MODE || !isTestId(n.id))), [agents, versions]);
  const rootOf = useMemo(() => { const by = new Map(merged.map((n) => [n.id, n])); return (id: string) => { let c = by.get(id), k = 0; while (c?.parentId && by.has(c.parentId) && k++ < 50) c = by.get(c.parentId); return c?.id ?? id; }; }, [merged]);
  // one agent at a time: the agent of the selected / current version, else the newest family
  const fam = (famPick && families.some((f) => f.root === famPick) ? famPick : null) ?? [selected, current, start].filter(Boolean).map((i) => rootOf(i as string)).find((r) => families.some((f) => f.root === r)) ?? families[0]?.root ?? null;
  const all = useMemo(() => (fam ? merged.filter((n) => rootOf(n.id) === fam) : merged), [merged, fam, rootOf]);
  const { nodes, hidden } = useMemo(() => {
    if (showAll) return { nodes: all, hidden: 0 };
    const keep = new Set<string>([selected, current, start].filter(Boolean) as string[]);
    const childCount = new Map<string, number>();
    for (const n of all) if (n.parentId) childCount.set(n.parentId, (childCount.get(n.parentId) ?? 0) + 1);
    const isLeaf = (id: string) => !all.some((x) => x.parentId === id);
    const seen = new Map<string, number>();
    const out: typeof all = [];
    for (const n of [...all].reverse()) { // newest first
      const siblings = n.parentId ? childCount.get(n.parentId) ?? 0 : 0;
      const k = n.parentId ? seen.get(n.parentId) ?? 0 : 0;
      if (n.parentId) seen.set(n.parentId, k + 1);
      const collapse = isLeaf(n.id) && n.status !== 'promoted' && !keep.has(n.id) && (n.status === 'rejected' || (siblings > 3 && k >= 3));
      if (!collapse) out.push(n);
    }
    return { nodes: out.reverse(), hidden: all.length - out.length };
  }, [all, showAll, selected, current, start]);
  const { placed, rows, depth } = useMemo(() => layoutTree(nodes), [nodes]);
  const byId = useMemo(() => new Map(placed.map((p) => [p.id, p])), [placed]);
  const W = (depth + 1) * COL - (COL - NODE_W) + PAD * 2, H = Math.max(1, rows) * ROW - (ROW - NODE_H) + PAD * 2;
  const pos = (p: { depth: number; row: number }) => ({ x: PAD + p.depth * COL, y: PAD + p.row * ROW });
  const edges = placed.filter((p) => p.parentId && byId.has(p.parentId));
  const promoted = all.filter((n) => n.status === 'promoted').length, rejected = all.filter((n) => n.status === 'rejected').length;

  return (
    <Card tag="Version lineage" label={all.length ? `${all.length} versions · ${promoted} promoted · ${rejected} rejected` : undefined} className="rise-item">
      {loading ? <Loading label="Loading versions" /> : error ? <ErrorState error={error} onRetry={onRetry} /> : !all.length ? (
        <Empty icon={<GitBranch size={20} />} title="No versions yet">Register an agent from New run. Every accepted patch adds a child version here.</Empty>
      ) : (
        <>
          {families.length > 1 && <div className="mb-4"><div className="mb-1.5 font-mono text-[10.5px] uppercase tracking-[0.06em] text-ink-faint">Agent</div><AgentCards compact families={families} value={fam} label="Agents" onPick={setFamPick} /></div>}
          <div className="mb-3.5 flex flex-wrap items-center gap-x-5 gap-y-2 text-[12px] text-ink-soft" aria-hidden>
            <span className="flex items-center gap-1.5"><i className="h-2.5 w-2.5 rounded-[3px] border-2" style={{ borderColor: 'var(--good)' }} />promoted</span>
            <span className="flex items-center gap-1.5"><i className="h-2.5 w-2.5 rounded-[3px] border-2" style={{ borderColor: 'var(--amber)' }} />candidate</span>
            <span className="flex items-center gap-1.5"><i className="h-2.5 w-2.5 rounded-[3px] border-2" style={{ borderColor: 'var(--flagged)' }} />rejected</span>
            <span className="flex items-center gap-1.5"><i className="h-2.5 w-2.5 rounded-full bg-accent" />in the active run</span>
            <span className="text-ink-faint">Click a version to read its prompt below.</span>
            {(hidden > 0 || showAll) && <button type="button" onClick={() => setShowAll((v) => !v)} className="cursor-pointer border-0 bg-transparent p-0 text-[12px] font-semibold text-accent-ink">{showAll ? 'Collapse rejected and older versions' : `Show all versions (+${hidden})`}</button>}
          </div>
          <div className="overflow-x-auto pb-1" tabIndex={0} role="group" aria-label="Version lineage tree">
            <div className="relative" style={{ width: W, height: H }}>
              <svg className="absolute inset-0" width={W} height={H} aria-hidden>
                {edges.map((e) => {
                  const a = pos(byId.get(e.parentId!)!), b = pos(e);
                  const x1 = a.x + NODE_W, y1 = a.y + NODE_H / 2, x2 = b.x, y2 = b.y + NODE_H / 2, mx = (x1 + x2) / 2;
                  const hot = e.id === selected || e.parentId === selected;
                  return <path key={e.id} d={`M${x1},${y1} C${mx},${y1} ${mx},${y2} ${x2},${y2}`} fill="none" stroke={hot ? 'var(--accent)' : 'var(--border-strong)'} strokeWidth={hot ? 2 : 1.5} style={{ transition: 'stroke 200ms' }} />;
                })}
              </svg>
              {placed.map((n) => {
                const p = pos(n), sel = n.id === selected, live = n.id === current, isStart = n.id === start;
                return (
                  <button key={n.id} type="button" onClick={() => onSelect(n.id)} aria-pressed={sel}
                    aria-label={`${n.id}, ${n.status}, ${n.origin}${n.words != null ? `, ${n.words} words` : ''}${live ? ', in the active run' : ''}`}
                    className={cn('absolute flex cursor-pointer flex-col justify-center rounded-[10px] border bg-surface px-2.5 text-left transition duration-150 ease-ease hover:-translate-y-px hover:shadow-lift', sel ? 'bg-accent-tint shadow-[0_0_0_3px_var(--accent-tint)]' : 'shadow-chip', !n.inAgents && 'border-dashed')}
                    style={{ left: p.x, top: p.y, width: NODE_W, height: NODE_H, borderColor: sel ? 'var(--accent)' : STATUS_BORDER[n.status] ?? 'var(--border-strong)', borderLeftWidth: 4 }}>
                    <span className="flex items-center gap-1.5">
                      <span className={cn('truncate font-mono text-[12px] font-semibold', sel && 'text-accent-ink')}>{n.id}</span>
                      {live && <span title="Active run is on this version" className="dot-live h-[7px] w-[7px] shrink-0 rounded-full bg-accent text-accent-ink" />}
                      {isStart && !live && <span title="Active run started here" className="h-[7px] w-[7px] shrink-0 rounded-full border-2 border-accent" />}
                    </span>
                    <span className="truncate font-mono text-[10.5px] text-ink-faint">{n.origin} · {n.words != null ? `${num(n.words)} w` : 'no prompt'}</span>
                  </button>
                );
              })}
            </div>
          </div>
          <div className="mt-4 flex flex-wrap gap-2">
            {selected && (() => { const n = all.find((x) => x.id === selected); return n ? <><Chip tone="accent">{n.id}</Chip><Chip tone={STATUS_TONE(n.status)}>{n.status}</Chip><Chip tone={ORIGIN_TONE(n.origin)}>{n.origin}</Chip>{n.words != null && <Chip>{num(n.words)} words</Chip>}{n.parentId && <Chip>parent {n.parentId}</Chip>}</> : null; })()}
          </div>
        </>
      )}
    </Card>
  );
}
