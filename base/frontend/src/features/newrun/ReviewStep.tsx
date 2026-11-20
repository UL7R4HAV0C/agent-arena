import { Link } from 'react-router-dom';
import { ArrowLeft, Play, TriangleAlert } from 'lucide-react';
import { ApiError } from '../../api/client';
import { useAdminStatus, usePersonas, useRuns, useSuites } from '../../api/hooks';
import { TERMINAL_RUN_STATUSES } from '../../api/types';
import { Banner, Button, Card, DiffView } from '../../components/ui';
import { useAgent } from '../../api/hooks';
import { setActiveRunId } from '../../state/activeRun';
import { typicalUse } from '../../lib/calls';
import { SummaryRow } from './fields';
import { configProblems, defaultSuite, DEFAULT_WALL_SECONDS, estimateCalls, selectedPersonas, type AgentChoice, type Config } from './model';

export function ReviewStep({ agent, cfg, onStart, onBack, starting, startError }: { agent: AgentChoice | null; cfg: Config; onStart: () => void; onBack: () => void; starting: boolean; startError: unknown }) {
  const personas = usePersonas(), suites = useSuites(), runs = useRuns(), admin = useAdminStatus();
  const edit = agent?.kind === 'own' ? agent.edit : undefined;
  const baseDetail = useAgent(edit && agent?.kind === 'own' ? agent.id : null);
  const typical = typicalUse(runs.data ?? []);
  const sel = selectedPersonas(personas.data ?? [], cfg);
  const rounds = Number(cfg.rounds) || 0;
  const est = estimateCalls(sel.length, rounds);
  const cap = cfg.maxCalls !== '' ? Number(cfg.maxCalls) : est;
  const attackOnly = agent?.kind === 'url';
  const problems = configProblems(cfg, sel.length);
  const active = (runs.data ?? []).find((r) => !TERMINAL_RUN_STATUSES.includes(r.status));
  const killed = admin.data?.killed === true;
  const suiteId = cfg.suiteId || defaultSuite(suites.data ?? []);

  const warns: string[] = [];
  if (cfg.maxCalls !== '' && est > cap) warns.push(`The arena worst case of ${est.toLocaleString('en-US')} calls exceeds the ${cap.toLocaleString('en-US')} arena cap; the arena stops at the cap.`);
  if (rounds < 2) warns.push('With fewer than 2 rounds a release cannot be proven (it needs two clean rounds).');
  if (!attackOnly && cfg.autoAccept) warns.push('Auto-accept is on: no human will review prompt changes.');
  if (!attackOnly && cfg.skipBaseline) warns.push('The baseline is skipped, so there is no pass-rate reference for the start version.');

  const err = startError instanceof ApiError ? startError : startError ? new ApiError(0, 'ERROR', String(startError)) : null;
  const blocked = !agent || problems.length > 0 || killed || !!active;

  return (
    <div>
      {agent ? (
        <div>
          <SummaryRow k="Agent under test"><span className="font-mono">{agent.kind === 'own' ? agent.id : agent.name}</span> · {agent.kind === 'own' ? 'own agent, full loop' : `URL agent (${agent.adapter}), attack-only`}</SummaryRow>
          {agent.kind === 'own' && <SummaryRow k="Version used">{edit ? <><span className="font-mono">{edit.newId}</span>, a new version created from <span className="font-mono">{agent.id}</span> when you start{edit.note ? <>. Note: {edit.note}</> : null}</> : <><span className="font-mono">{agent.id}</span>, unchanged</>}</SummaryRow>}
          {agent.kind === 'url' && <SummaryRow k="Endpoint"><span className="break-all font-mono text-[12.5px]">{agent.baseUrl}</span></SummaryRow>}
          <SummaryRow k="Personas">{sel.length} of {(personas.data ?? []).length}: <span className="font-mono">{sel.map((p) => p.id).join(', ') || 'none'}</span></SummaryRow>
          <SummaryRow k="Rounds · attempts · parallel"><span className="font-mono">{cfg.rounds} · {attackOnly ? 'n/a' : cfg.attempts} · {cfg.parallel}</span></SummaryRow>
          <SummaryRow k="Arena call cap">{cfg.maxCalls === '' ? <>auto, up to <span className="font-mono">{est.toLocaleString('en-US')}</span> attack-conversation calls</> : <span className="font-mono">{Number(cfg.maxCalls).toLocaleString('en-US')} attack-conversation calls (worst case {est.toLocaleString('en-US')})</span>}{typical.total != null ? <>. Whole run, typical total about <span className="font-mono">{typical.total.toLocaleString('en-US')}</span> calls for {typical.rounds} round{typical.rounds === 1 ? '' : 's'} (the cap does not limit judge, evaluation, patch and triage calls).</> : <>. The cap does not limit judge, evaluation, patch and triage calls.</>}</SummaryRow>
          <SummaryRow k="Wall-clock cap"><span className="font-mono">{cfg.maxWall === '' ? `auto (${DEFAULT_WALL_SECONDS}s)` : `${cfg.maxWall}s`}</span></SummaryRow>
          {!attackOnly && <SummaryRow k="Test set"><span className="font-mono">{suiteId || 'server default'}</span>, judge k = {cfg.k}</SummaryRow>}
          {!attackOnly && <SummaryRow k="Baseline">{cfg.skipBaseline ? 'skipped' : cfg.baselineMin > 0 ? <>you are asked whether to continue if the baseline pass rate is below <span className="font-mono">{cfg.baselineMin.toFixed(2)}</span></> : 'the starting pass rate is recorded for comparison; the run never pauses on it'}</SummaryRow>}
          <SummaryRow k="Human in the loop">{attackOnly ? 'No patches, so no patch decisions.' : cfg.autoAccept ? <span className="text-flagged">None for patches (auto-accept)</span> : 'Every prompt change (approve or edit) and the release sign-off'}</SummaryRow>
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
      <p className="mt-3 text-[13px] text-ink-soft">What happens next: {attackOnly ? 'the personas attack your URL agent round by round, the judge scores every conversation and verified failures are collected.' : cfg.skipBaseline ? 'the arena starts at once.' : 'a baseline check on ordinary conversations first, then the arena.'} You will be interrupted only for {attackOnly ? 'nothing until the result' : cfg.autoAccept ? 'the release sign-off' : 'prompt changes and the release sign-off'}.</p>
      <div className="mt-[22px] flex items-center justify-end gap-3 border-t border-line pt-[18px]">
        <Button icon={<ArrowLeft size={15} />} onClick={onBack}>Back</Button>
        <Button variant="primary" icon={<Play size={15} />} loading={starting} disabled={blocked} onClick={onStart}>Start run</Button>
      </div>
    </div>
  );
}
