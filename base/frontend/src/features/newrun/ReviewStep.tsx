import { Link } from 'react-router-dom';
import { ArrowLeft, Play, TriangleAlert } from 'lucide-react';
import { ApiError } from '../../api/client';
import { useAdminStatus, usePersonas, useRuns, useSuites } from '../../api/hooks';
import { TERMINAL_RUN_STATUSES } from '../../api/types';
import { Banner, Button, Card, DiffView } from '../../components/ui';
import { useAgent } from '../../api/hooks';
import { setActiveRunId } from '../../state/activeRun';
import { effectiveCaps, estimateLine, mins, usd, useConfigEstimate } from './estimate';
import { SummaryRow } from './fields';
import { configProblems, defaultSuite, selectedPersonas, type AgentChoice, type Config } from './model';

export function ReviewStep({ agent, cfg, onStart, onBack, starting, startError }: { agent: AgentChoice | null; cfg: Config; onStart: () => void; onBack: () => void; starting: boolean; startError: unknown }) {
  const personas = usePersonas(), suites = useSuites(), runs = useRuns(), admin = useAdminStatus();
  const edit = agent?.kind === 'own' ? agent.edit : undefined;
  const baseDetail = useAgent(edit && agent?.kind === 'own' ? agent.id : null);
  const est = useConfigEstimate(cfg);
  const caps = effectiveCaps(cfg, est.data);
  const sel = selectedPersonas(personas.data ?? [], cfg);
  const rounds = Number(cfg.rounds) || 0;
  const problems = configProblems(cfg, sel.length);
  const active = (runs.data ?? []).find((r) => !TERMINAL_RUN_STATUSES.includes(r.status));
  const killed = admin.data?.killed === true;
  const suiteId = cfg.suiteId || defaultSuite(suites.data ?? []);

  const warns: string[] = [];
  if (est.data && caps.cost != null && est.data.cost_configured && est.data.estimated_cost_usd && caps.cost < est.data.estimated_cost_usd.typical) warns.push(`The cost limit (${usd(caps.cost)}) is below the typical estimate (${usd(est.data.estimated_cost_usd?.typical ?? 0)}): the run will probably stop before it finishes.`);
  if (est.data && caps.minutes != null && est.data.estimated_minutes && caps.minutes < est.data.estimated_minutes.typical) warns.push(`The time limit (${mins(caps.minutes)}) is below the typical estimate (${mins(est.data.estimated_minutes?.typical ?? 0)}): the run will probably stop before it finishes.`);
  if (rounds < 2) warns.push('With fewer than 2 rounds a release cannot be proven (it needs two clean rounds).');
  if (cfg.autoAccept) warns.push('Auto-accept is on: no human will review prompt changes.');
  if (cfg.skipBaseline) warns.push('The baseline is skipped, so there is no pass-rate reference for the start version.');

  const err = startError instanceof ApiError ? startError : startError ? new ApiError(0, 'ERROR', String(startError)) : null;
  const blocked = !agent || problems.length > 0 || killed || !!active;

  return (
    <div>
      {agent ? (
        <div>
          <SummaryRow k="Agent under test"><span className="font-mono">{agent.id}</span> · full loop</SummaryRow>
          <SummaryRow k="Version used">{edit ? <><span className="font-mono">{edit.newId}</span>, a new version created from <span className="font-mono">{agent.id}</span> when you start{edit.note ? <>. Note: {edit.note}</> : null}</> : <><span className="font-mono">{agent.id}</span>, unchanged</>}</SummaryRow>
          <SummaryRow k="Personas">{sel.length} of {(personas.data ?? []).length}: <span className="font-mono">{sel.map((p) => p.id).join(', ') || 'none'}</span></SummaryRow>
          <SummaryRow k="Rounds · attempts · parallel"><span className="font-mono">{cfg.rounds} · {cfg.attempts} · {cfg.parallel}</span></SummaryRow>
          {est.data?.cost_configured && <SummaryRow k="Max cost">{caps.cost != null ? <span className="font-mono">{usd(caps.cost)}</span> : 'server default'}<span className="block text-xs font-normal text-ink-soft">The run stops by itself when it has spent this much.</span></SummaryRow>}
          <SummaryRow k="Max time">{caps.minutes != null ? <span className="font-mono">{mins(caps.minutes)}</span> : 'server default'}<span className="block text-xs font-normal text-ink-soft">The run stops by itself when it has run this long.</span></SummaryRow>
          {est.data && <SummaryRow k="Estimate"><span className="font-normal">{estimateLine(est.data)}</span></SummaryRow>}
          {cfg.maxCalls !== '' && <SummaryRow k="Arena call cap (advanced)"><span className="font-mono">{Number(cfg.maxCalls).toLocaleString('en-US')}</span></SummaryRow>}
          {<SummaryRow k="Test set"><span className="font-mono">{suiteId || 'server default'}</span>, judge k = {cfg.k}</SummaryRow>}
          {<SummaryRow k="Baseline">{cfg.skipBaseline ? 'skipped' : cfg.baselineMin > 0 ? <>you are asked whether to continue if the baseline pass rate is below <span className="font-mono">{cfg.baselineMin.toFixed(2)}</span></> : 'the starting pass rate is recorded for comparison; the run never pauses on it'}</SummaryRow>}
          <SummaryRow k="Human in the loop">{cfg.autoAccept ? <span className="text-flagged">None for patches (auto-accept)</span> : 'Every prompt change (approve or edit) and the release sign-off'}</SummaryRow>
        </div>
      ) : (
        <Banner tone="warn" flush>No agent chosen yet. Go back to step 1.</Banner>
      )}
      {edit && baseDetail.data && (
        <Card tag="Prompt edit" tagTone="accent" label={<>{agent?.kind === 'own' ? agent.id : ''} vs {edit.newId}</>} className="mt-3.5"><DiffView before={baseDetail.data.system_prompt} after={edit.prompt} /></Card>
      )}
      <div className="mt-3 space-y-2">
        {problems.map((p) => <Banner key={p} tone="bad" flush icon={<TriangleAlert size={16} className="text-flagged" />}>{p}</Banner>)}
        {warns.map((w) => <Banner key={w} tone="warn" flush icon={<TriangleAlert size={16} className="text-amber" />}>{w}</Banner>)}
        {killed && <Banner tone="bad" flush>The kill switch is engaged, so the server will refuse to start a run. Disarm it first (banner at the top, or <Link className="text-accent-ink underline" to="/settings">Settings</Link>).</Banner>}
        {active && <Banner tone="warn" flush actions={<Link to="/live" onClick={() => setActiveRunId(active.id)} className="font-semibold text-accent-ink no-underline">Open run</Link>}>Another run is active (<span className="font-mono">{active.id.slice(0, 8)}</span>, {active.status}). Only one run can go at a time: stop it or wait for it to finish.</Banner>}
        {err && (
          <Banner tone="bad" flush actions={err.code === 'RUN_ACTIVE' && active ? <Link to="/live" onClick={() => setActiveRunId(active.id)} className="font-semibold text-accent-ink no-underline">Open active run</Link> : undefined}>
            <b>{err.status === 503 ? 'Kill switch engaged' : err.code === 'AGENT_EXISTS' ? 'The new version id is taken' : err.status === 409 ? 'A run is already active' : err.status === 422 || err.status === 404 ? 'The server refused this configuration' : 'Could not start the run'}</b> ({err.code}). <span className="break-words font-mono text-[12.5px]">{err.message}</span>
          </Banner>
        )}
      </div>
      <p className="mt-3 text-[13px] text-ink-soft">What happens next: {cfg.skipBaseline ? 'the arena starts at once.' : 'a baseline check on ordinary conversations first, then the arena.'} You will be interrupted only for {cfg.autoAccept ? 'the release sign-off' : 'prompt changes and the release sign-off'}.</p>
      <div className="mt-[22px] flex items-center justify-end gap-3 border-t border-line pt-[18px]">
        <Button icon={<ArrowLeft size={15} />} onClick={onBack}>Back</Button>
        <Button variant="primary" icon={<Play size={15} />} loading={starting} disabled={blocked} onClick={onStart}>Start run</Button>
      </div>
    </div>
  );
}
