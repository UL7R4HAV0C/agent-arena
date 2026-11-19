import { Bar } from '../../components/ui';

export const GROWTH_CAP = 1.5; // patcher.MAX_LENGTH_FACTOR: a patch may be at most 1.5x the prompt it patches

/** Prompt length growth vs the 1.5x cap. The bar spans 0..2x so the cap marker sits at 75%. */
export function GrowthMeter({ before, after }: { before: number; after: number }) {
  const ratio = before > 0 ? after / before : 0;
  const ok = ratio <= GROWTH_CAP;
  return (
    <div>
      <div className="grid grid-cols-[170px_1fr_64px] items-center gap-3.5 text-[13.5px] max-[700px]:grid-cols-[1fr_64px]" role="img" aria-label={`Prompt length ${ratio.toFixed(2)} times the parent; limit ${GROWTH_CAP} times`}>
        <span className="text-ink-soft max-[700px]:col-span-2">Prompt length vs parent</span>
        <Bar value={ratio / 2} tone={ok ? 'good' : 'flagged'} mark={GROWTH_CAP / 2} label="Prompt growth" />
        <span className={`text-right font-mono font-medium ${ok ? 'text-good' : 'text-flagged'}`}>{ratio.toFixed(2)}x</span>
      </div>
      <div className="mt-1.5 text-xs text-ink-faint">{before} to {after} words. Limit {GROWTH_CAP}x (marker). {ok ? 'Within the limit.' : 'Over the limit: the server will refuse it. Shorten the prompt before applying.'}</div>
    </div>
  );
}
