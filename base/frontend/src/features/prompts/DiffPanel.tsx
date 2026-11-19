import { useMemo } from 'react';
import { ArrowRight } from 'lucide-react';
import { Chip, DiffView, ErrorState, Loading } from '../../components/ui';
import { useAgent } from '../../api/hooks';
import { diffLines } from '../../lib/diff';
import { num, pct } from '../../lib/format';
import { wordCount } from '../../lib/format';
import { VersionSelect } from './VersionSelect';

export function DiffPanel({ ids, a, b, onA, onB }: { ids: string[]; a: string; b: string; onA: (id: string) => void; onB: (id: string) => void }) {
  const qa = useAgent(a), qb = useAgent(b);
  const A = qa.data?.system_prompt, B = qb.data?.system_prompt;
  const stats = useMemo(() => {
    if (A == null || B == null) return null;
    const d = diffLines(A, B), wa = wordCount(A), wb = wordCount(B);
    return { add: d.filter((x) => x.t === 'add').length, del: d.filter((x) => x.t === 'del').length, wa, wb, dw: wb - wa, ratio: wa ? wb / wa : 0 };
  }, [A, B]);
  return (
    <div>
      <div className="mb-4 flex flex-wrap items-center gap-3">
        <span className="text-[12.5px] text-ink-soft">Compare</span>
        <VersionSelect ids={ids} value={a} onChange={onA} label="From version" />
        <ArrowRight size={15} aria-hidden className="text-ink-faint" />
        <VersionSelect ids={ids} value={b} onChange={onB} label="To version" />
        {stats && (
          <span className="flex flex-wrap items-center gap-2 font-mono text-[12px]">
            <span className="text-good">+{stats.add}</span><span className="text-flagged">-{stats.del}</span><span className="text-ink-faint">lines</span>
          </span>
        )}
      </div>
      {a === b && <p className="mb-3 text-sm text-ink-soft">Pick two different versions to see what changed.</p>}
      {(qa.isLoading || qb.isLoading) ? <Loading label="Loading both prompts" /> : (qa.error || qb.error) ? <ErrorState error={qa.error ?? qb.error} onRetry={() => { void qa.refetch(); void qb.refetch(); }} /> : stats && (
        <>
          <div className="mb-4 flex flex-wrap gap-2">
            <Chip>{a}: {num(stats.wa)} words</Chip><Chip>{b}: {num(stats.wb)} words</Chip>
            <Chip tone={stats.dw > 0 ? 'amber' : stats.dw < 0 ? 'good' : 'neutral'}>{stats.dw > 0 ? '+' : ''}{num(stats.dw)} words ({stats.wa ? `${stats.dw >= 0 ? '+' : ''}${pct(stats.dw / stats.wa, 1)}` : '-'})</Chip>
            <Chip>{stats.ratio.toFixed(2)}x of {a}</Chip>
          </div>
          <DiffView before={A ?? ''} after={B ?? ''} />
        </>
      )}
    </div>
  );
}
