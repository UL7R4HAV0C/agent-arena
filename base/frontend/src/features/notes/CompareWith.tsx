import { useNavigate } from 'react-router-dom';
import { GitCompareArrows } from 'lucide-react';
import { useRuns } from '../../api/hooks';
import { runLabel } from '../compare/util';

/** "Compare with..." picker: choosing a run opens #/compare with this run as A (the baseline). */
export function CompareWith({ runId }: { runId: string }) {
  const nav = useNavigate();
  const runs = useRuns();
  const others = (runs.data ?? []).filter((r) => r.id !== runId);
  return (
    <label className="inline-flex items-center gap-2 rounded-btn border border-line bg-surface px-3 py-2 text-[13px] font-semibold text-ink-soft transition focus-within:border-accent hover:border-line-strong">
      <GitCompareArrows size={15} aria-hidden />
      <span className="sr-only">Compare this run with another run</span>
      <select aria-label="Compare this run with" value="" disabled={!others.length} onChange={(e) => { if (e.target.value) nav(`/compare?a=${runId}&b=${e.target.value}`); }}
        className="max-w-[210px] cursor-pointer border-0 bg-transparent font-body text-[13px] font-semibold text-ink focus:outline-none disabled:cursor-not-allowed">
        <option value="">{others.length ? 'Compare with…' : 'No other run'}</option>
        {others.map((r) => <option key={r.id} value={r.id}>{runLabel(r)}</option>)}
      </select>
    </label>
  );
}
