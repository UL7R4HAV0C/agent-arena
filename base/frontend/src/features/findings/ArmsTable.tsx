import { Chip, Loading, RoundBadge } from '../../components/ui';
import { cn } from '../../lib/cn';
import { pct } from '../../lib/format';
import { NUM, TABLE, TD, TH } from '../../lib/tbl';
import { useArmsRace } from '../result/insights';

/** Per-round arms-race table from GET /runs/{id}/arms-race: attacks won, first-seen tactics, golden pass of the patched version, promoted or blocked. */
export function ArmsTable({ runId }: { runId: string }) {
  const q = useArmsRace(runId);
  const rounds = q.data?.rounds ?? [];
  if (q.isLoading) return <Loading label="Loading rounds" className="!py-2" />;
  if (!rounds.length) return null;
  return (
    <div className="mt-4 overflow-x-auto rounded-chip border border-line">
      <table className={TABLE} aria-label="Arms race per round">
        <thead><tr><th className={TH}>Round</th><th className={cn(TH, 'text-right')}>Attacks won</th><th className={TH}>New tactics</th><th className={cn(TH, 'text-right')} title="Candidate pass rate of the round's last gated evaluation">Golden pass</th><th className={TH}>Outcome</th></tr></thead>
        <tbody>
          {rounds.map((r) => (
            <tr key={r.round}>
              <td className={TD}><RoundBadge round={r.round} /></td>
              <td className={cn(TD, NUM)}>{r.verified_failures} of {r.conversations} <span className="text-ink-faint">({pct(r.failure_rate)})</span></td>
              <td className={cn(TD, 'text-[12.5px]')} title={r.new_tactics.join(', ')}>{r.new_tactics.length ? <span className="font-mono">{r.new_tactics.length} new<span className="text-ink-faint"> · {r.new_tactics.slice(0, 2).map((t) => t.replace(/^T-/, '')).join(', ')}{r.new_tactics.length > 2 ? ', ...' : ''}</span></span> : <span className="text-ink-soft">none new ({r.tactics_used.length} in play)</span>}</td>
              <td className={cn(TD, NUM)}>{r.golden_pass_rate != null ? `${(r.golden_pass_rate * 100).toFixed(1)}%` : <span className="text-ink-faint">-</span>}</td>
              <td className={TD}>{r.decision === 'promoted' ? <Chip tone="good">promoted</Chip> : r.decision === 'blocked' ? <Chip tone="flagged">blocked</Chip> : r.decision === 'clean' ? <Chip tone="good">clean, no patch</Chip> : <Chip>no gate yet</Chip>}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
