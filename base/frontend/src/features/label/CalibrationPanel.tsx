import { useState } from 'react';
import { FlaskConical, Lock, Scissors } from 'lucide-react';
import { Button, Card, Chip, ErrorState, Loading, Stat, useToast } from '../../components/ui';
import { Confirm } from '../settings/Confirm';
import { cn } from '../../lib/cn';
import { NUM, TABLE, TD, TH } from '../../lib/tbl';
import { errText, useAssignSplits, useCalibrationStatus, useProgress, useRunCalibration, type SplitCounts } from './api';

const KAPPA_MIN = 0.7;
const RECOMMENDED = 70; // spec: ~70 holdout items keeps the kappa interval near +-0.1
export const MIN_LABELS = 1;

export function CalibrationPanel() {
  const q = useCalibrationStatus(), progress = useProgress();
  const judge = { data: q.judge };
  const run = useRunCalibration(), splits = useAssignSplits();
  const { toast } = useToast();
  const [ask, setAsk] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [counts, setCounts] = useState<SplitCounts | null>(null);
  const labelled = Object.values(progress.data ?? {}).reduce((a, p) => a + p.done, 0);
  const r = q.report;
  const ok = r ? r.kappa_binary >= KAPPA_MIN : false;
  const state: 'running' | 'done' | 'blocked' | 'ready' = run.isPending ? 'running' : r ? 'done' : labelled < MIN_LABELS ? 'blocked' : 'ready';
  const tag = { running: 'Running', done: ok ? 'Judge calibrated' : 'Below the bar', blocked: 'Not enough labels', ready: 'Ready to run' }[state];
  const tone = state === 'done' ? (ok ? 'good' : 'flagged') : state === 'running' ? 'accent' : 'amber';

  const onSplits = () => splits.mutate(undefined, { onSuccess: (c) => { setCounts(c); setErr(null); toast('Splits assigned'); }, onError: (e) => setErr(errText(e)) });
  const onRun = () => run.mutate(undefined, {
    onSuccess: (x) => { setAsk(false); setErr(null); toast(`Calibration finished: kappa ${x.kappa_binary.toFixed(2)} on ${x.n} items`); },
    onError: (e) => { setAsk(false); setErr(errText(e)); },
  });

  return (
    <Card tag={tag} tagTone={tone} label="judge calibration" className="h-full"
      actions={<Button size="sm" variant={state === 'ready' ? 'primary' : 'ghost'} icon={<FlaskConical size={13} />} disabled={state === 'blocked' || state === 'done'} loading={state === 'running'} onClick={() => setAsk(true)}>Run calibration</Button>}>
      <div className="mb-4 flex flex-wrap items-center gap-2">
        <Chip tone={judge.data?.frozen ? 'good' : 'neutral'} icon={<Lock size={11} aria-hidden />}>{judge.data ? (judge.data.frozen ? 'frozen' : 'not frozen') : '...'}</Chip>
        <Chip tone={judge.data?.calibrated ? 'good' : 'amber'}>{judge.data ? (judge.data.calibrated ? 'calibrated' : 'not calibrated') : '...'}</Chip>
        {judge.data && <Chip title={judge.data.judge_config_hash}>{judge.data.model} · k={judge.data.ensemble_k} · {judge.data.judge_config_hash.slice(7, 17)}</Chip>}
      </div>
      {q.isLoading ? <Loading /> : q.error ? <ErrorState error={q.error} onRetry={() => void q.refetch()} /> : r ? (
        <div>
          <div className="mb-4 flex flex-wrap gap-3">
            <Stat value={r.kappa_binary.toFixed(2)} tone={ok ? 'good' : 'bad'} label="Cohen's kappa" detail={`95% CI ${r.kappa_ci_low.toFixed(2)} to ${r.kappa_ci_high.toFixed(2)}`} />
            <Stat value={r.n} label="holdout items" />
            <Stat value={r.n_needs_review} label="need review" />
          </div>
          <p className="mb-3 text-[13px] text-ink-soft">Holdout run{r.forced ? ' (forced)' : ''}. The release needs kappa of at least {KAPPA_MIN.toFixed(2)} on the first holdout run; the holdout is now locked for this judge config.</p>
          <p className="mb-1.5 font-mono text-[10.5px] uppercase tracking-[0.08em] text-ink-faint">Confusion (judge verdict on human-labelled items)</p>
          <div className="mb-4 flex flex-wrap gap-1.5">{Object.entries(r.confusion).map(([k, v]) => <Chip key={k}>{k}: {v}</Chip>)}</div>
          {Object.keys(r.per_language).length > 0 && (() => {
            const cols = Object.keys(Object.values(r.per_language)[0]).slice(0, 3);
            return (
              <div className="overflow-x-auto rounded-xl border border-line">
                <table className={TABLE}><thead><tr><th className={TH}>Language</th>{cols.map((k) => <th key={k} className={cn(TH, NUM)}>{k}</th>)}</tr></thead>
                  <tbody>{Object.entries(r.per_language).map(([l, v]) => <tr key={l}><td className={TD}>{l}</td>{cols.map((k) => <td key={k} className={cn(TD, NUM)}>{typeof v[k] === 'number' ? (v[k] as number).toFixed(2).replace(/\.00$/, '') : String(v[k] ?? '-')}</td>)}</tr>)}</tbody></table>
              </div>
            );
          })()}
          <p className="mt-3 text-[12px] text-ink-faint">The API reports the breakdown per language, not per rule.</p>
        </div>
      ) : (
        <div>
          {state === 'blocked' ? (
            <p className="mb-3 text-[14px]"><b>Not enough labels.</b> You have <b className="font-mono">{labelled}</b> human label{labelled === 1 ? '' : 's'}; calibration needs at least {MIN_LABELS} in the holdout split, and about {RECOMMENDED} holdout items for an interval of roughly +-0.1. Label conversations on the left first.</p>
          ) : state === 'running' ? (
            <p className="mb-3 text-[14px]"><b>Running.</b> The judge is scoring every holdout conversation (k={judge.data?.ensemble_k ?? 3}). This can take a few minutes; keep this page open.</p>
          ) : (
            <p className="mb-3 text-[14px]"><b>Ready.</b> {labelled} human label{labelled === 1 ? '' : 's'} exist{labelled === 1 ? 's' : ''}{labelled < RECOMMENDED ? `; fewer than the ~${RECOMMENDED} recommended, so the kappa interval will be wide` : ''}. Assign splits once labelling is done, then run the holdout.</p>
          )}
          {q.checked
            ? <p className="mb-3 rounded-xl bg-surface-2 px-3.5 py-3 font-mono text-[12px] text-ink-soft">API says: {q.reason ?? 'no holdout calibration run exists yet'}</p>
            : <p className="mb-3 text-[12.5px] text-ink-faint">The judge-config endpoint reports no passing calibration. "Check status" asks the server whether a holdout run exists that did not reach the bar.</p>}
          <div className="flex flex-wrap items-center gap-2.5">
            {q.canCheck && <Button size="sm" onClick={q.check}>Check status</Button>}
            <Button size="sm" icon={<Scissors size={13} />} onClick={onSplits} loading={splits.isPending} disabled={labelled < MIN_LABELS}>Assign train / dev / holdout splits</Button>
            {counts && <span className="font-mono text-[12px] text-ink-soft">{Object.entries(counts).map(([k, v]) => `${k} ${v}`).join(' · ')}</span>}
          </div>
        </div>
      )}
      {err && <p role="alert" className="mt-3 rounded-xl bg-flagged-tint px-3.5 py-2.5 text-[13px] text-flagged">{err}</p>}
      <Confirm open={ask} onClose={() => setAsk(false)} onConfirm={onRun} loading={run.isPending} title="Run holdout calibration" confirmLabel="Spend LLM calls and run">
        <p><b className="text-ink">This spends LLM calls.</b> The judge scores every human-labelled holdout conversation ({judge.data ? `ensemble k=${judge.data.ensemble_k}` : 'ensemble'}), counted against the calibration cap in the budget.</p>
        <p><b className="text-ink">The holdout is one-shot.</b> Only the first holdout run counts toward the "judge_calibrated" readiness check; the API refuses a second run unless forced, and a successful run freezes the judge config. Finish labelling and assign splits first.</p>
        <p>You have <b className="text-ink">{labelled}</b> human label{labelled === 1 ? '' : 's'}{labelled < RECOMMENDED ? `, below the ~${RECOMMENDED} recommended.` : '.'}</p>
      </Confirm>
    </Card>
  );
}
