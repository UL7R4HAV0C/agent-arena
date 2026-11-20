import { useMemo } from 'react';
import { Link } from 'react-router-dom';
import { ArrowRight } from 'lucide-react';
import { useVersionDiff } from '../../api/hooks';
import type { LineageNode } from '../../api/types';
import { Card, Chip, Empty, ErrorState, Loading } from '../../components/ui';
import { num, pct } from '../../lib/format';
import { setActiveRunId } from '../../state/activeRun';
import { parseUnified } from './parse';

function RunLinks({ node }: { node: LineageNode | undefined }) {
  if (!node) return null;
  const shown = node.run_ids.slice(0, 6), more = node.run_ids.length - shown.length;
  return (
    <div className="min-w-0">
      <div className="mb-1.5 font-mono text-[11px] uppercase tracking-[0.06em] text-ink-faint">Runs that used {node.id}</div>
      {node.run_ids.length === 0 ? <span className="text-[12.5px] text-ink-faint">No run started from this version yet.</span> : (
        <div className="flex flex-wrap gap-1.5">
          {shown.map((id) => <Link key={id} to="/result" onClick={() => setActiveRunId(id)} aria-label={`Open run ${id.slice(0, 8)} result`} className="rounded-full border border-line bg-surface px-2.5 py-1 font-mono text-[11.5px] font-semibold text-accent-ink no-underline transition hover:border-accent">{id.slice(0, 8)}</Link>)}
          {more > 0 && <span className="px-1 py-1 font-mono text-[11.5px] text-ink-faint">+{more} more</span>}
        </div>
      )}
    </div>
  );
}

export function DiffCard({ agentId, from, to, nodes }: { agentId: string; from: string | null; to: string | null; nodes: LineageNode[] }) {
  const q = useVersionDiff(agentId, from, to);
  const rows = useMemo(() => (q.data ? parseUnified(q.data.unified_diff) : []), [q.data]);
  const nf = nodes.find((n) => n.id === from), nt = nodes.find((n) => n.id === to);
  const d = q.data;
  const dw = d ? d.words_to - d.words_from : 0;
  return (
    <Card tag="Prompt diff" tagTone="accent" label={from && to ? `${from} → ${to}` : undefined}>
      {!from || !to ? <Empty title="Pick two versions">Click a version in the tree for A, then another for B. The prompt changes between them appear here.</Empty>
        : from === to ? <Empty title="Pick two different versions">A and B are the same version, so there is nothing to compare.</Empty>
        : q.isLoading ? <Loading label="Loading the diff" />
        : q.error ? <ErrorState error={q.error} onRetry={() => void q.refetch()} title="Could not load the diff" />
        : d && (
          <>
            <div className="mb-4 flex flex-wrap items-center gap-2">
              <Chip>{from}</Chip><ArrowRight size={14} aria-hidden className="text-ink-faint" /><Chip tone="accent">{to}</Chip>
              <Chip tone="good">+{num(d.added_lines)} lines</Chip><Chip tone="flagged">-{num(d.removed_lines)} lines</Chip>
              <Chip>{num(d.words_from)} → {num(d.words_to)} words</Chip>
              <Chip tone={dw > 0 ? 'amber' : dw < 0 ? 'good' : 'neutral'}>{dw > 0 ? '+' : ''}{num(dw)} words{d.words_from ? ` (${dw >= 0 ? '+' : ''}${pct(dw / d.words_from, 1)})` : ''}</Chip>
              {d.guardrails_changed && <Chip tone="amber">guardrails changed</Chip>}
              {d.tool_policy_changed && <Chip tone="amber">tool policy changed</Chip>}
            </div>
            {rows.length === 0 ? <div className="rounded-xl border border-line bg-surface-2 p-4 text-[13px] text-ink-soft">The two prompts are identical.</div> : (
              <div className="diff" role="group" aria-label={`Prompt diff: ${d.added_lines} lines added, ${d.removed_lines} removed`} style={{ maxHeight: 520 }}>
                {rows.map((r, i) => r.t === 'hunk'
                  ? <div key={i} className="dl gap"><span className="sg" /><span className="tx">{r.s}</span></div>
                  : <div key={i} className={`dl ${r.t === 'eq' ? '' : r.t}`}><span className="sg">{r.t === 'add' ? '+' : r.t === 'del' ? '-' : ''}</span><span className="tx">{r.s || ' '}</span></div>)}
              </div>
            )}
            <div className="mt-5 grid grid-cols-2 gap-5 max-[700px]:grid-cols-1"><RunLinks node={nf} /><RunLinks node={nt} /></div>
          </>
        )}
    </Card>
  );
}
