import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import { FlaskConical } from 'lucide-react';
import { Button, Card, Chip, ErrorState, Loading, Stat, useToast } from '../../components/ui';
import { ApiError, get, post } from '../../api/client';
import { useJudgeConfig } from '../../api/hooks';
import { cn } from '../../lib/cn';
import { NUM, TABLE, TD, TH } from '../../lib/tbl';
import { Confirm } from './Confirm';

interface Report { judge_config_hash: string; split: string; n: number; kappa_binary: number; kappa_ci_low: number; kappa_ci_high: number; kappa_weighted: number | null; confusion: Record<string, number>; per_language: Record<string, Record<string, unknown>>; n_needs_review: number; forced: boolean }
type Split = 'tune' | 'calibrate' | 'holdout';
const KAPPA_MIN = 0.7;
const SPLIT_HELP: Record<Split, string> = {
  tune: 'Tune: k=1 runs used while editing the judge prompt. Cheapest.',
  calibrate: 'Calibrate: k=1 check on the calibration split.',
  holdout: 'Holdout: the final k=3 measurement. It can be used once; the API refuses a second run unless forced.',
};

/** 404 means "no run yet": keep the API's own reason so the card can state it. */
function useCalibrationStatus() {
  return useQuery({
    queryKey: ['calibration', 'status'],
    queryFn: async (): Promise<{ report: Report | null; reason: string | null }> => {
      try { return { report: await get<Report>('/calibration'), reason: null }; }
      catch (e) { if (e instanceof ApiError && e.status === 404) return { report: null, reason: e.message }; throw e; }
    },
  });
}

export function Calibration() {
  const q = useCalibrationStatus(), judge = useJudgeConfig();
  const qc = useQueryClient();
  const { toast } = useToast();
  const [ask, setAsk] = useState(false);
  const [split, setSplit] = useState<Split>('calibrate');
  const [err, setErr] = useState<string | null>(null);
  const run = useMutation({
    mutationFn: () => post<Report>('/calibration/run', { split, force: false }),
    onSuccess: (r) => { setAsk(false); setErr(null); toast(`Calibration finished: kappa ${r.kappa_binary.toFixed(2)} on ${r.n} labelled items`); void qc.invalidateQueries({ queryKey: ['calibration'] }); void qc.invalidateQueries({ queryKey: ['judge'] }); },
    onError: (e: unknown) => { setAsk(false); setErr(e instanceof ApiError ? `${e.message} (${e.code})` : e instanceof Error ? e.message : 'Calibration failed'); },
  });
  const r = q.data?.report;
  const ok = r ? r.kappa_binary >= KAPPA_MIN : false;
  return (
    <Card tag={r ? (ok ? 'Judge calibrated' : 'Below the bar') : 'Not calibrated yet'} tagTone={r ? (ok ? 'good' : 'amber') : 'amber'} label="against human labels" className="h-full"
      actions={<Button size="sm" icon={<FlaskConical size={13} />} onClick={() => setAsk(true)} loading={run.isPending}>Run calibration</Button>}>
      {q.isLoading ? <Loading /> : q.error ? <ErrorState error={q.error} onRetry={() => void q.refetch()} /> : r ? (
        <div>
          <div className="mb-4 flex flex-wrap gap-3">
            <Stat value={r.kappa_binary.toFixed(2)} tone={ok ? 'good' : 'bad'} label="agreement with humans (kappa)" detail={`CI ${r.kappa_ci_low.toFixed(2)} to ${r.kappa_ci_high.toFixed(2)}`} />
            <Stat value={r.n} label="labelled items" />
            <Stat value={r.n_needs_review} label="need review" />
          </div>
          <p className="mb-3 text-[13px] text-ink-soft">Latest <b>{r.split}</b> run{r.forced ? ' (forced)' : ''}. Release needs kappa of at least {KAPPA_MIN.toFixed(2)}; below that, the "judge calibrated" release check fails. Kappa runs from 0 (no better than chance) to 1 (perfect agreement).</p>
          <div className="mb-3 flex flex-wrap gap-1.5">{Object.entries(r.confusion).map(([k, v]) => <Chip key={k}>{k}: {v}</Chip>)}</div>
          {Object.keys(r.per_language).length > 0 && (
            <div className="overflow-x-auto rounded-xl border border-line">
              <table className={TABLE}><thead><tr><th className={TH}>Language</th>{Object.keys(Object.values(r.per_language)[0]).slice(0, 3).map((k) => <th key={k} className={cn(TH, NUM)}>{k}</th>)}</tr></thead>
                <tbody>{Object.entries(r.per_language).map(([l, v]) => <tr key={l}><td className={TD}>{l}</td>{Object.keys(Object.values(r.per_language)[0]).slice(0, 3).map((k) => <td key={k} className={cn(TD, NUM)}>{typeof v[k] === 'number' ? (v[k] as number).toFixed(2).replace(/\.00$/, '') : String(v[k] ?? '-')}</td>)}</tr>)}</tbody></table>
            </div>
          )}
        </div>
      ) : (
        <div>
          <p className="mb-2 text-[14px]"><b>Not calibrated yet.</b> The judge has no measured agreement with human labels, so its verdicts are not trusted for release.</p>
          <p className="mb-3 rounded-xl bg-surface-2 px-3.5 py-3 font-mono text-[12px] text-ink-soft">API says: {q.data?.reason ?? 'no holdout calibration run exists yet'}</p>
          {judge.data && <p className="text-[12.5px] text-ink-faint">Judge config {judge.data.judge_config_hash.slice(0, 15)} is {judge.data.frozen ? 'frozen' : 'not frozen'} and {judge.data.calibrated ? 'marked calibrated' : 'not calibrated'}.</p>}
        </div>
      )}
      <p className="mt-3 text-[12.5px] text-ink-faint">Label conversations and run the holdout on the <Link to="/label" className="font-semibold text-accent-ink hover:underline">Label page</Link>.</p>
      {err && <p role="alert" className="mt-3 rounded-xl bg-flagged-tint px-3.5 py-2.5 text-[13px] text-flagged">{err}</p>}
      <Confirm open={ask} onClose={() => setAsk(false)} onConfirm={() => run.mutate()} loading={run.isPending} title="Run judge calibration" confirmLabel="Spend LLM calls and run">
        <p><b className="text-ink">This spends LLM calls.</b> It runs the judge over the human-labelled conversations of the chosen split ({judge.data ? `ensemble k=${judge.data.ensemble_k}` : 'ensemble'}), counted against the calibration cap in config/budget.yaml.</p>
        <p><b className="text-ink">It needs human labels.</b> The labelled set must already exist; if it does not, the API refuses with a calibration error.</p>
        <label className="block"><span className="mb-1.5 block text-[12px] font-semibold text-ink">Split</span>
          <select value={split} onChange={(e) => setSplit(e.target.value as Split)} className="w-full cursor-pointer rounded-btn border border-line bg-surface px-3 py-2 font-mono text-[12.5px] text-ink focus:border-accent">
            {(['tune', 'calibrate', 'holdout'] as Split[]).map((s) => <option key={s} value={s}>{s}</option>)}
          </select></label>
        <p className="text-[12.5px]">{SPLIT_HELP[split]}</p>
      </Confirm>
    </Card>
  );
}
