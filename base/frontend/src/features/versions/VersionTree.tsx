import { useEffect, useMemo, useRef } from 'react';
import { Chip } from '../../components/ui';
import { cn } from '../../lib/cn';
import { pct } from '../../lib/format';
import type { LineageNode } from '../../api/types';
import { layoutTree, ORIGIN_TONE, STATUS_TONE, type VNode } from '../prompts/util';

const COL = 244, ROW = 62, NODE_W = 196, NODE_H = 50, PAD = 8;
const STATUS_BORDER: Record<string, string> = { promoted: 'var(--good)', rejected: 'var(--flagged)', candidate: 'var(--amber)' };

export function VersionTree({ nodes, from, to, onPick }: { nodes: LineageNode[]; from: string | null; to: string | null; onPick: (id: string) => void }) {
  const byNode = useMemo(() => new Map(nodes.map((n) => [n.id, n])), [nodes]);
  const vnodes = useMemo<VNode[]>(() => nodes.map((n) => ({ id: n.id, parentId: n.parent_id, origin: n.origin, status: n.status, words: null, createdAt: n.created_at, inAgents: true })).sort((a, b) => (a.createdAt ?? '').localeCompare(b.createdAt ?? '')), [nodes]);
  const { placed, rows, depth } = useMemo(() => layoutTree(vnodes), [vnodes]);
  const idx = new Map(placed.map((p) => [p.id, p]));
  const W = (depth + 1) * COL - (COL - NODE_W) + PAD * 2, H = Math.max(1, rows) * ROW - (ROW - NODE_H) + PAD * 2;
  const pos = (p: { depth: number; row: number }) => ({ x: PAD + p.depth * COL, y: PAD + p.row * ROW });
  const box = useRef<HTMLDivElement>(null);
  // a wide fan of sibling patches is taller than the box: start centred on the picked versions
  useEffect(() => {
    const el = box.current, a = idx.get(from ?? ''), b = idx.get(to ?? '');
    if (!el || (!a && !b)) return;
    const ys = [a, b].filter(Boolean).map((n) => pos(n!).y + NODE_H / 2), xs = [a, b].filter(Boolean).map((n) => pos(n!).x + NODE_W / 2);
    el.scrollTop = Math.max(0, ys.reduce((x, y) => x + y, 0) / ys.length - el.clientHeight / 2);
    el.scrollLeft = Math.max(0, xs.reduce((x, y) => x + y, 0) / xs.length - el.clientWidth / 2);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [from, to, nodes]);
  return (
    <div ref={box} className="overflow-auto pb-1" style={{ maxHeight: 460 }} tabIndex={0} role="group" aria-label="Version lineage tree">
      <div className="relative" style={{ width: W, height: H }}>
        <svg className="absolute inset-0" width={W} height={H} aria-hidden>
          {placed.filter((p) => p.parentId && idx.has(p.parentId)).map((e) => {
            const a = pos(idx.get(e.parentId!)!), b = pos(e);
            const x1 = a.x + NODE_W, y1 = a.y + NODE_H / 2, x2 = b.x, y2 = b.y + NODE_H / 2, mx = (x1 + x2) / 2;
            const hot = e.id === from || e.id === to;
            return <path key={e.id} d={`M${x1},${y1} C${mx},${y1} ${mx},${y2} ${x2},${y2}`} fill="none" stroke={hot ? 'var(--accent)' : 'var(--border-strong)'} strokeWidth={hot ? 2 : 1.5} />;
          })}
        </svg>
        {placed.map((p) => {
          const n = byNode.get(p.id)!, side = p.id === from ? 'A' : p.id === to ? 'B' : null, p0 = pos(p);
          return (
            <button key={p.id} type="button" onClick={() => onPick(p.id)} aria-pressed={!!side}
              aria-label={`${n.id}, ${n.status}, ${n.origin}${n.pass_rate != null ? `, pass rate ${pct(n.pass_rate)}` : ''}${side ? `, selected as ${side}` : ''}`}
              className={cn('absolute flex cursor-pointer flex-col justify-center rounded-[10px] border bg-surface px-2.5 text-left transition duration-150 ease-ease hover:-translate-y-px hover:shadow-lift', side ? 'bg-accent-tint shadow-[0_0_0_3px_var(--accent-tint)]' : 'shadow-chip')}
              style={{ left: p0.x, top: p0.y, width: NODE_W, height: NODE_H, borderColor: side ? 'var(--accent)' : STATUS_BORDER[n.status] ?? 'var(--border-strong)', borderLeftWidth: 4 }}>
              <span className="flex items-center gap-1.5">
                <span className={cn('truncate font-mono text-[12px] font-semibold', side && 'text-accent-ink')}>{n.id}</span>
                {side && <span className="ml-auto rounded-full bg-accent px-1.5 font-mono text-[10px] font-bold text-white">{side}</span>}
              </span>
              <span className="truncate font-mono text-[10.5px] text-ink-faint">{n.origin} · {n.status}</span>
              <span className="truncate font-mono text-[10.5px] text-ink-faint">{n.pass_rate != null ? `pass ${pct(n.pass_rate)}` : 'not evaluated'}{n.findings_open != null ? ` · ${n.findings_open} open` : ''} · {n.run_ids.length} run{n.run_ids.length === 1 ? '' : 's'}</span>
            </button>
          );
        })}
      </div>
    </div>
  );
}

export function Legend() {
  return (
    <div className="mb-3.5 flex flex-wrap items-center gap-x-5 gap-y-2 text-[12px] text-ink-soft" aria-hidden>
      {(['promoted', 'candidate', 'rejected'] as const).map((s) => <span key={s} className="flex items-center gap-1.5"><i className="h-2.5 w-2.5 rounded-[3px] border-2" style={{ borderColor: STATUS_BORDER[s] }} />{s}</span>)}
      <span className="text-ink-faint">Click two versions to compare their prompts. Clicking a third replaces the older pick.</span>
    </div>
  );
}

export function NodeChips({ n }: { n: LineageNode }) {
  return <><Chip tone="accent">{n.id}</Chip><Chip tone={STATUS_TONE(n.status)}>{n.status}</Chip><Chip tone={ORIGIN_TONE(n.origin)}>{n.origin}</Chip>{n.parent_id && <Chip>parent {n.parent_id}</Chip>}</>;
}
