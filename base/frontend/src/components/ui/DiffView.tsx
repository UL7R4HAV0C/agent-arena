import { useMemo } from 'react';
import { diffLines } from '../../lib/diff';

/** Red/green line diff of two texts, computed client-side (LCS). Long unchanged runs collapse to a gap row unless `context` is Infinity. */
export function DiffView({ before, after, context = 3, className }: { before: string; after: string; context?: number; className?: string }) {
  const rows = useMemo(() => {
    const d = diffLines(before, after);
    const keep = d.map((x) => x.t !== 'eq');
    const near = d.map((_, i) => { for (let k = Math.max(0, i - context); k <= Math.min(d.length - 1, i + context); k++) if (keep[k]) return true; return false; });
    const out: Array<{ t: 'eq' | 'add' | 'del' | 'gap'; s: string }> = [];
    let hidden = 0;
    d.forEach((x, i) => {
      if (near[i] || context === Infinity) { if (hidden) { out.push({ t: 'gap', s: `${hidden} unchanged lines` }); hidden = 0; } out.push(x); } else hidden++;
    });
    if (hidden) out.push({ t: 'gap', s: `${hidden} unchanged lines` });
    return { out, adds: d.filter((x) => x.t === 'add').length, dels: d.filter((x) => x.t === 'del').length };
  }, [before, after, context]);
  if (!rows.adds && !rows.dels) return <div className="diff p-3 text-[12.5px] text-ink-faint">No differences.</div>;
  return (
    <div className={`diff ${className ?? ''}`} role="group" aria-label={`Diff: ${rows.adds} added, ${rows.dels} removed`}>
      {rows.out.map((r, i) => (
        <div key={i} className={`dl ${r.t}`}>
          <span className="sg">{r.t === 'add' ? '+' : r.t === 'del' ? '-' : ''}</span>
          <span className="tx">{r.t === 'gap' ? `... ${r.s} ...` : r.s || ' '}</span>
        </div>
      ))}
    </div>
  );
}
