import { useMetricsSummary, useReadiness, useRuns } from '../../api/hooks';
import { Stat, StatRow, Tooltip } from '../../components/ui';
import { num } from '../../lib/format';

/** KPI chips, all from the API: metrics summary, readiness of the newest run's version, latest run, arms-race trend. */
export function Kpis() {
  const m = useMetricsSummary();
  const runs = useRuns();
  const latest = runs.data?.find((x) => x.status === 'completed') ?? runs.data?.[0];
  const version = latest ? latest.promoted_version ?? latest.current_version ?? latest.start_version : undefined;
  const ready = useReadiness(version);
  const s = m.data;
  const checks = ready.data?.checks ?? [];
  return (
    <StatRow className="rise">
      <Tooltip text="Every conversation the arena has had with an agent, across all runs, including golden-set replays and judge checks."><Stat tone="accent" value={s ? num(s.conversations_total) : '-'} label="conversations run" detail={s ? `${num(s.conversations_last_hour)} last hour` : m.error ? 'unavailable' : undefined} /></Tooltip>
      <Tooltip text="Attacks that broke a rule and broke it again on replay. They are saved as scripts and replayed against every patch."><Stat value={s ? num(s.verified_test_cases) : '-'} label="verified attack scripts" /></Tooltip>
      <Tooltip text="A failure pattern groups similar failures together. These are the serious ones nobody has marked fixed or won't-fix yet."><Stat value={s ? num(s.open_severe_clusters) : '-'} label="open severe patterns, all runs" detail="not just the latest run" /></Tooltip>
      {version && (
        <Tooltip text="A version ships only when five checks are met: gate passed, clean rounds in a row, golden pass rate, judge calibrated, human sign-off."><Stat tone={ready.data?.ready ? 'good' : undefined} value={ready.data ? `${checks.filter((c) => c.ok).length}/${checks.length}` : '-'} label="release checks met" detail={`${version}${ready.data ? (ready.data.ready ? ' · ready' : '') : ready.error ? ' · unavailable' : ''}`} /></Tooltip>
      )}
    </StatRow>
  );
}
