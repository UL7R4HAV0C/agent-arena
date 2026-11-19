import { useArmsRace, useMetricsSummary, useReadiness, useRuns } from '../../api/hooks';
import { Sparkline, Stat, StatRow } from '../../components/ui';
import { STATUS_LABEL } from '../../components/shell/status';
import { num, pct } from '../../lib/format';

/** KPI chips, all from the API: metrics summary, readiness of the newest run's version, latest run, arms-race trend. */
export function Kpis() {
  const m = useMetricsSummary();
  const runs = useRuns();
  const arms = useArmsRace();
  const latest = runs.data?.[0];
  const version = latest ? latest.promoted_version ?? latest.current_version ?? latest.start_version : undefined;
  const ready = useReadiness(version);
  const s = m.data;
  const asr = (arms.data ?? []).map((p) => p.attack_success_rate);
  const lastAsr = asr.length ? asr[asr.length - 1] : null;
  const checks = ready.data?.checks ?? [];
  return (
    <StatRow className="rise">
      <Stat tone="accent" value={s ? num(s.conversations_total) : '-'} label="conversations run" detail={s ? `${num(s.conversations_last_hour)} last hour` : m.error ? 'unavailable' : undefined} />
      <Stat value={s ? num(s.verified_test_cases) : '-'} label="verified attack scripts" />
      <Stat tone={s && s.open_severe_clusters > 0 ? 'bad' : s ? 'good' : undefined} value={s ? num(s.open_severe_clusters) : '-'} label="open severe clusters" />
      {version && (
        <Stat tone={ready.data?.ready ? 'good' : undefined} value={ready.data ? `${checks.filter((c) => c.ok).length}/${checks.length}` : '-'} label="release checks" detail={`${version}${ready.data ? (ready.data.ready ? ' · ready' : ' · not ready') : ready.error ? ' · unavailable' : ''}`} />
      )}
      <Stat value={latest ? STATUS_LABEL[latest.status] : 'none yet'} label="latest run" detail={latest ? `${latest.start_version}${latest.current_version !== latest.start_version ? ` → ${latest.current_version}` : ''}` : undefined} />
      {asr.length > 0 && (
        <div className="flex items-center gap-[9px] rounded-chip border border-line bg-surface px-[18px] py-1.5 shadow-chip transition duration-200 ease-ease hover:-translate-y-0.5 hover:shadow-lift">
          {asr.length > 1 && <Sparkline values={asr} max={1} width={96} height={30} tone={asr[asr.length - 1] <= asr[0] ? 'good' : 'flagged'} label={`Attack success rate by generation: ${asr.map((v) => pct(v)).join(', ')}`} />}
          <span className="font-mono text-[19px] font-semibold tracking-tight">{pct(lastAsr)}</span>
          <span className="text-[12.5px] text-ink-soft">attack success</span>
          <span className="font-mono text-[11.5px] text-ink-faint">{asr.length} gen</span>
        </div>
      )}
    </StatRow>
  );
}
