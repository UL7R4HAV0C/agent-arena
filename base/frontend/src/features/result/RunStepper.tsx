import { useLocation } from 'react-router-dom';
import { useRun } from '../../api/runStore';
import type { Run } from '../../api/types';
import { Stepper, type StepItem, type StepTone } from '../../components/Stepper';
import { STATUS_LABEL } from '../../components/shell/status';
import { useActiveRunId } from '../../state/activeRun';
import { runVerdict } from './verdict';

const LIVE_STATES = ['queued', 'running', 'paused', 'awaiting_decision'];
const plural = (n: number, w: string) => `${n} ${w}${n === 1 ? '' : 's'}`;

/** The five steps of a run, each summarised from the Run object only. */
export function runSteps(run: Run): StepItem[] {
  const rounds = run.rounds ?? [];
  const live = LIVE_STATES.includes(run.status);
  const convs = rounds.reduce((s, r) => s + r.conversations, 0);
  const verified = rounds.reduce((s, r) => s + r.verified_failures, 0);
  const severe = rounds.reduce((s, r) => s + r.severe_failures, 0);
  const attempts = rounds.flatMap((r) => r.attempts);
  const lastAt = attempts[attempts.length - 1];
  const v = runVerdict(run);

  const liveTone: StepTone = live ? 'accent' : run.status === 'completed' ? 'good' : run.status === 'failed' || run.status === 'killed' ? 'bad' : 'warn';
  const findTone: StepTone = !rounds.length ? 'neutral' : verified > 0 ? 'bad' : 'good';
  let patch: { s: string; t: StepTone } = { s: 'not reached', t: 'neutral' };
  if (run.pending_decision?.kind === 'patch') patch = { s: 'decision needed', t: 'warn' };
  else if (lastAt) {
    const rej = lastAt.decision === ('patch_rejected' as string) || lastAt.decision === 'reject';
    const reg = lastAt.regression;
    patch = rej ? { s: `${lastAt.patch_version ?? 'patch'} rejected`, t: 'warn' } : reg ? { s: `${lastAt.patch_version ?? 'patch'} · ${reg.fixed} fixed${reg.newly_broken ? `, ${reg.newly_broken} broken` : ''}`, t: reg.newly_broken ? 'bad' : 'good' } : { s: lastAt.patch_version ?? 'patch proposed', t: 'accent' };
  } else if (rounds.length && rounds[rounds.length - 1].clean) patch = { s: 'not needed (clean)', t: 'good' };
  else if (live && rounds.length) patch = { s: 'in progress', t: 'accent' };
  const res: { s: string; t: StepTone } = !v || v.kind === 'pending' ? { s: live ? 'gate pending' : 'no gate result', t: live ? 'accent' : 'neutral' } : { s: `gate ${v.kind === 'inconclusive' ? 'inconclusive' : v.kind.toUpperCase()}`, t: v.kind === 'pass' ? 'good' : v.kind === 'fail' ? 'bad' : 'warn' };

  return [
    { key: 'live', label: 'Live', subtitle: STATUS_LABEL[run.status], tone: liveTone, to: '/live' },
    { key: 'arena', label: 'Arena', subtitle: convs ? plural(convs, 'conversation') : live ? 'attacking' : 'no conversations', tone: convs ? 'good' : live ? 'accent' : 'neutral', to: '/arena' },
    { key: 'findings', label: 'Findings', subtitle: !rounds.length ? 'not judged yet' : `${plural(verified, 'verified failure')}${severe ? `, ${severe} severe` : ''}`, tone: findTone, to: '/findings' },
    { key: 'patch', label: 'Patch', subtitle: patch.s, tone: patch.t, to: '/decision' },
    { key: 'result', label: 'Result', subtitle: res.s, tone: res.t, to: '/result' },
  ];
}

const KEYS: Record<string, string> = { '/live': 'live', '/arena': 'arena', '/findings': 'findings', '/decision': 'patch', '/result': 'result' };

/** Self-contained: reads the active run and renders nothing until there is one. */
export function RunStepper() {
  const { runId } = useActiveRunId();
  const r = useRun(runId);
  const loc = useLocation();
  if (!r.run) return null;
  return <Stepper steps={runSteps(r.run)} current={KEYS[loc.pathname]} />;
}
