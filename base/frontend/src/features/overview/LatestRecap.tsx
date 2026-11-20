import { ArrowRight, FileText, History } from 'lucide-react';
import { useReadiness } from '../../api/hooks';
import { useRun } from '../../api/runStore';
import { TERMINAL_RUN_STATUSES, type Run, type RunEvent } from '../../api/types';
import { AUTO_ACCEPTED_TEXT, patchDecider } from '../decision/helpers';
import { Button, Card, Chip, LinkButton, type Tone } from '../../components/ui';
import { restartReplay, startReplay } from '../replay/store';
import { STATUS_LABEL, STATUS_TONE } from '../../components/shell/status';
import { stageLabel } from '../live/timeline';
import { groupGateReasons, normalizeReasons, READINESS_LABEL } from '../result/helpers';
import { timeAgo } from '../../lib/format';

const plural = (n: number, w: string) => `${n} ${w}${n === 1 ? '' : 's'}`;

/** Plain-words account of one run: what was found, what was patched, the gate result, readiness. All numbers come from the Run + readiness API. */
export function LatestRecap({ runId, onOpen }: { runId: string; onOpen: (id: string) => void }) {
  const { run, loading, notFound, replaying, realRun, events } = useRun(runId, { sse: false, replay: true });
  const done = !!run && TERMINAL_RUN_STATUSES.includes(run.status);
  const rounds = run?.rounds ?? [];
  const last = rounds[rounds.length - 1];
  const version = run ? run.promoted_version ?? last?.version ?? run.current_version : undefined;
  const ready = useReadiness(done ? version : undefined);
  if (notFound) return null;
  if (!run || loading) return <Card tag="Latest run recap" label="loading"><p className="py-6 text-center text-[13px] text-ink-soft">Reading the latest run...</p></Card>;

  const rows = done ? recapRows(run, events, ready.data?.checks ?? null, ready.data?.ready ?? false) : null;
  const headline = !done ? progressText(run) : verdict(run, ready.data?.ready ?? false);
  return (
    <Card tag="Latest run recap" tagTone={headline.tone} label={`run ${run.id.slice(0, 8)} · ${run.start_version} · ${timeAgo(run.started_at)}`}>
      <div className="mb-4 flex flex-wrap items-center gap-3">
        <Chip tone={STATUS_TONE[run.status]} dot live={run.status === 'running'}>{STATUS_LABEL[run.status]}</Chip>
        <h2 className="text-[19px]">{headline.title}</h2>
      </div>
      {rows ? (
        <dl className="m-0 divide-y divide-line border-y border-line">
          {rows.map(([k, v]) => (
            <div key={k} className="grid grid-cols-[110px_1fr] gap-4 py-2.5 text-[13.5px] max-[700px]:grid-cols-1 max-[700px]:gap-0.5">
              <dt className="font-mono text-[11px] uppercase tracking-[0.06em] text-ink-faint">{k}</dt>
              <dd className="m-0 text-ink">{v}</dd>
            </div>
          ))}
        </dl>
      ) : <p className="text-[13.5px] text-ink-soft">{headline.detail}</p>}
      <div className="mt-4 flex flex-wrap items-center gap-2.5">
        {realRun && TERMINAL_RUN_STATUSES.includes(realRun.status) && (
          <Button size="sm" icon={<History size={14} />} onClick={() => (replaying ? restartReplay() : startReplay(run.id))}>{replaying ? 'Restart replay' : 'Replay this run'}</Button>
        )}
        {replaying && !done ? <span className="text-[12.5px] text-ink-soft">Replaying the recording: the recap fills in when the replay reaches the end.</span> : done ? (
          <>
            <LinkButton to="/result" onClick={() => onOpen(run.id)} variant="primary" size="sm" icon={<ArrowRight size={14} />}>Open the result</LinkButton>
            <LinkButton to="/findings" onClick={() => onOpen(run.id)} size="sm">See the findings</LinkButton>
            <LinkButton to={`/report?run=${run.id}`} onClick={() => onOpen(run.id)} size="sm" icon={<FileText size={14} />}>Report</LinkButton>
          </>
        ) : <LinkButton to="/live" onClick={() => onOpen(run.id)} variant="primary" size="sm" icon={<ArrowRight size={14} />}>Watch it live</LinkButton>}
      </div>
    </Card>
  );
}

function progressText(run: Run): { title: string; detail: string; tone: Tone } {
  if (run.status === 'awaiting_decision') return { title: 'Waiting for your decision', detail: 'The blue team proposed a change to the prompt. Open the Patch page to approve, edit or reject it.', tone: 'amber' };
  const total = run.config?.rounds;
  return { title: 'Run in progress', detail: `Round ${Math.max(1, run.current_round)}${total ? ` of ${total}` : ''} is under way${run.stage ? `, currently at: ${stageLabel(run.stage)}` : ''}.`, tone: 'accent' };
}

function verdict(run: Run, ready: boolean): { title: string; tone: Tone; detail: string } {
  const rounds = run.rounds ?? [];
  const last = rounds[rounds.length - 1];
  const attempts = last?.attempts ?? [];
  const lastAtt = attempts[attempts.length - 1];
  if (run.status === 'failed' || run.status === 'killed') return { title: run.status === 'killed' ? 'Halted by the kill switch' : 'The run hit an error', tone: 'flagged', detail: '' };
  if (!last) return { title: run.status === 'stopped' ? 'Stopped before the first round finished' : 'Ended before any round finished', tone: 'neutral', detail: '' };
  if (ready) return { title: `${run.promoted_version ?? last.version} is ready to ship`, tone: 'good', detail: '' };
  if (last.clean) return { title: 'The attackers found nothing this round', tone: 'good', detail: '' };
  if (lastAtt?.gate?.status === 'pass') return { title: 'The patch passed the gate; release needs a human sign-off', tone: 'good', detail: '' };
  if (lastAtt?.gate?.status === 'fail') return { title: 'The patch is not good enough yet', tone: 'amber', detail: '' };
  if (run.status === 'stopped') return { title: 'Stopped before the patch was tested', tone: 'neutral', detail: '' };
  return { title: 'Run finished with open issues', tone: 'amber', detail: '' };
}

function recapRows(run: Run, events: RunEvent[], checks: Array<{ name: string; ok: boolean }> | null, ready: boolean): Array<[string, React.ReactNode]> {
  const rounds = run.rounds ?? [];
  const out: Array<[string, React.ReactNode]> = [];
  if (!rounds.length) {
    out.push(['Found', 'No round finished, so nothing was judged.']);
    if (run.error) out.push(['Error', <span className="font-mono text-[12.5px]">{run.error}</span>]);
    return out;
  }
  const found = rounds.reduce((a, r) => a + r.verified_failures, 0);
  const severe = rounds.reduce((a, r) => a + r.severe_failures, 0);
  const convs = rounds.reduce((a, r) => a + r.conversations, 0);
  out.push(['Found', found === 0
    ? `${plural(convs, 'attack conversation')} across ${plural(rounds.length, 'round')}: none broke a rule.`
    : <>{plural(convs, 'attack conversation')} across {plural(rounds.length, 'round')}: <b>{plural(found, 'verified failure')}</b>{severe ? `, ${severe} severe` : ''}. A failure counts only if it repeats when replayed.</>]);
  const att = rounds.flatMap((r) => r.attempts.map((a) => ({ ...a, round: r.round }))).filter((a) => a.patch_version);
  const lastAtt = att[att.length - 1];
  if (!lastAtt) out.push(['Patched', found === 0 ? 'No patch was needed.' : 'No patch was produced or tested.']);
  else {
    const rg = lastAtt.regression;
    // "you" only when a human decided; with auto-accept nobody reviewed the patch (decided_by comes from the decision_made event, config.auto_accept is the fallback)
    const by = patchDecider(events, lastAtt.round, lastAtt.attempt) ?? (run.config?.auto_accept ? 'auto_accept' : null);
    const auto = by === 'auto_accept';
    const how = !lastAtt.decision || lastAtt.decision === 'pending' as string ? 'Decision pending'
      : auto ? `It was ${AUTO_ACCEPTED_TEXT}: no human reviewed it`
      : lastAtt.decision === 'edit' ? (by === 'human' ? 'You edited it' : 'It was edited before testing')
      : lastAtt.decision === 'reject' ? (by === 'human' ? 'You rejected it' : 'It was rejected')
      : lastAtt.decision === 'go' ? (by === 'human' ? 'You approved it' : 'It was approved')
      : 'Decision recorded';
    out.push(['Patched', <><b className="font-mono text-[12.5px]">{lastAtt.patch_version}</b> rewrote the prompt. {how}.{rg ? ` Replaying the saved attacks: ${rg.fixed} fixed, ${rg.still_failing} still failing, ${rg.newly_broken} newly broken${rg.review ? `, ${rg.review} needing review` : ''}.` : ''}</>]);
  }
  const g = lastAtt?.gate;
  if (g) {
    const groups = groupGateReasons(normalizeReasons(g.reasons));
    out.push(['Gate', g.status === 'pass' ? 'Passed: the patch is not worse than the original.' : <>{g.status === 'fail' ? 'Failed' : 'Inconclusive'}{groups.length ? <>: {groups.slice(0, 2).map((x) => x.title.toLowerCase() + (x.count > 1 && !/^\d/.test(x.title) ? ` (×${x.count})` : '')).join('; ')}{groups.length > 2 ? `; and ${groups.length - 2} more` : ''}.</> : '.'}</>]);
  }
  if (checks) {
    const miss = checks.filter((c) => !c.ok);
    out.push(['Release', ready ? 'All five checks are met and a human signed off.' : `${checks.length - miss.length} of ${checks.length} release checks met. Missing: ${miss.map((c) => (READINESS_LABEL[c.name] ?? c.name).toLowerCase()).join(', ')}.`]);
  }
  return out;
}
