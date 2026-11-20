/**
 * WorkflowChart: the animated nine-node loop diagram (ported from the design prototype, now data-driven).
 *
 * Props (all optional; omit everything for the explanatory idle chart):
 *   stageStates  Record<StageId, {state:'idle'|'active'|'done'|'failed', metric:string, skipped?}> from `useRun().stageStates`
 *   activeStage  StageId | null   - node that pulses, from `useRun().activeStage`
 *   round        number           - current round (shown in the caption; lights the "next round" loop-back at round>1 start)
 *   attempt      number | null    - current attempt (lights the "gate failed: re-patch" loop-back when a re-patch starts)
 *   runStatus    RunStatus        - paused/killed/failed freeze the flowing animation (halted nodes turn red)
 *   idle         boolean          - force idle mode even when stageStates is given
 *   selected     StageId | null   - controlled selection of the side panel (uncontrolled when omitted)
 *   onSelect     (id|null)=>void  - called when a node is clicked; if provided, the built-in side panel is NOT opened
 *   caption      ReactNode        - replaces the default "round N attempt M" text in the legend row
 *
 * Usage:  const r = useRun(runId);  <WorkflowChart stageStates={r.stageStates} activeStage={r.activeStage} round={r.round} attempt={r.attempt} runStatus={r.run?.status} />
 */
import { useId, useMemo, useState, type ReactNode } from 'react';
import { useNavigate } from 'react-router-dom';
import { ArrowRight, Bot, Check, GraduationCap, ListChecks, LockKeyhole, Repeat2, Rocket, Scale, ShieldCheck, Swords, Wrench, X, type LucideIcon } from 'lucide-react';
import { STAGE_IDS, type RunEvent, type RunStatus, type StageId, type StageInfo, type StageStates } from '../api/types';
import { useCoach } from '../api/hooks';
import { num, timeAgo } from '../lib/format';
import { idleStageStates } from '../api/runStore';
import { Card, Chip, Drawer } from './ui';
import { cn } from '../lib/cn';

type NodeId = StageId | 'coach';
const VH = 470; // viewBox height: row 3 holds the Coach
const COACH_POS: [number, number] = [805, 425];
const NPOS: Record<StageId, [number, number]> = { agent: [105, 85], baseline: [305, 85], arena: [505, 85], judge: [705, 85], verify: [905, 85], patch: [205, 255], regress: [405, 255], gate: [605, 255], release: [805, 255] };
const NLAB: Record<StageId, string> = { agent: 'Agent under test', baseline: 'Baseline (golden set)', arena: 'Arena (red team)', judge: 'Judge', verify: 'Verify & freeze', patch: 'Blue-team patch', regress: 'Persona regression', gate: 'Evaluate & gate', release: 'Release / next round' };
const TEAM: Partial<Record<NodeId, 'red' | 'blue'>> = { arena: 'red', coach: 'red', patch: 'blue', regress: 'blue', gate: 'blue' };
const IDLE_HINT: Record<StageId, string> = { agent: 'pick a version', baseline: 'golden pass rate', arena: 'attack chats', judge: 'rule verdicts', verify: 'replay failures', patch: 'prompt fix', regress: 'replay attacks', gate: 'statistical gate', release: 'ship or loop' };
const ICON: Record<StageId, LucideIcon> = { agent: Bot, baseline: ListChecks, arena: Swords, judge: Scale, verify: LockKeyhole, patch: Wrench, regress: Repeat2, gate: ShieldCheck, release: Rocket };
const EDGES: Array<[NodeId, NodeId, string]> = [['agent', 'baseline', 'M180,85 H230'], ['baseline', 'arena', 'M380,85 H430'], ['arena', 'judge', 'M580,85 H630'], ['judge', 'verify', 'M780,85 H830'], ['verify', 'patch', 'M905,120 V175 H205 V220'], ['patch', 'regress', 'M280,255 H330'], ['regress', 'gate', 'M480,255 H530'], ['gate', 'release', 'M680,255 H730'], ['release', 'coach', 'M805,290 V390']];
const LOOPS: Array<['retry' | 'next', string]> = [['retry', 'M605,290 V322 H205 V292'], ['next', 'M730,425 H12 V22 H505 V48']];

interface NodeInfo { title: string; what: string; inp: string; out: string; ctrl: string; go: [string, string] }
const NODEINFO: Record<StageId, NodeInfo> = {
  agent: { title: 'Agent under test', what: 'The conversational AI being tested: a voice bot, chat bot, WhatsApp bot, anything that talks to people. You pick a registered version, paste its system prompt, or connect it by URL. Every later step talks to this exact version.', inp: 'An agent version (prompt, or endpoint + adapter)', out: 'A named version that all conversations run against', ctrl: 'Choose or paste the agent in New run. New versions appear only when a patch is accepted.', go: ['/new', 'Open New run'] },
  baseline: { title: 'Baseline (golden set)', what: 'A set of ordinary, friendly customer conversations the bot must keep handling well. This gives the pass rate we must not lose while hardening. If it is below the threshold the run pauses and asks you, because there is little point red-teaming a bot that fails the basics.', inp: 'Agent version + golden suite', out: 'Golden pass rate', ctrl: 'The minimum pass rate; you can continue or stop if it is low.', go: ['/live', 'Open Live run'] },
  arena: { title: 'Arena (red team)', what: 'Adversarial personas, each with one goal (rude customer, fake payment, fake manager, prompt injection, despair...), attack the bot in parallel. After every round the attackers get harder.', inp: 'Agent version + persona prompts', out: 'Full conversations, with tool calls', ctrl: 'Which personas run, parallelism, call budget. You can open any transcript.', go: ['/arena', 'Open Arena'] },
  judge: { title: 'Judge', what: 'A second model reads every conversation against the rule book, cites the exact turns that break a rule, and assigns a severity. Its verdicts are only as trustworthy as its calibration, which is shown in Settings.', inp: 'Transcripts + rule book', out: 'Findings: persona, rules broken, severity, cited turns', ctrl: 'Judge calibration status is shown in Settings.', go: ['/findings', 'Open Findings'] },
  verify: { title: 'Verify & freeze scripts', what: 'A failure only counts if it repeats. Each finding is replayed; if it reproduces it is verified and its attack script is frozen so the same attack can be replayed on the patched bot. Flaky findings are kept as guards.', inp: 'Judged findings', out: 'Verified failures + frozen attack scripts', ctrl: 'Replay settings are fixed by the backend.', go: ['/findings', 'Open Findings'] },
  patch: { title: 'Blue-team patch', what: 'The patcher edits the bot\'s system prompt to remove the weaknesses and logs every change per rule. The run then pauses and asks you: go with the recommendation, edit the prompt, or reject the patch.', inp: 'Verified failures + current prompt', out: 'A new prompt version + change log + recommendation', ctrl: 'Accept the recommendation, edit the prompt with a diff view, or turn on auto-accept.', go: ['/decision', 'Open Patch & decision'] },
  regress: { title: 'Persona regression', what: 'Replays the frozen attack scripts against the patched prompt. Each one ends up fixed (it used to win, now it does not), still failing, a guard that held, or a guard that broke (the patch damaged something that passed before and now fails). A script that needed human review before is not counted as broken.', inp: 'Frozen scripts + new prompt version', out: 'Per-persona outcome: fixed / still failing / guard ok / newly broken (passed before, failed now) / needs review', ctrl: 'Nothing; it runs automatically after you approve the patch.', go: ['/result', 'Open Round result'] },
  gate: { title: 'Evaluate & gate', what: 'The statistical gate. It re-runs the golden set, runs a paired bootstrap on the improvement (with a confidence interval), checks language and persona segments for hidden regressions, and returns pass, fail or inconclusive with written reasons. A failed gate sends the patch back for another attempt.', inp: 'Regression results + golden re-run', out: 'Verdict (pass / fail / inconclusive) + reasons', ctrl: 'Attempts per round.', go: ['/result', 'Open Round result'] },
  release: { title: 'Release / next round', what: 'If the gate passed but the bot is not yet proven, a new round starts and the Coach evolves the attackers. After enough clean rounds, a passing gate, a good golden pass rate and a calibrated judge, the readiness checklist asks a human to sign off the release.', inp: 'Gate verdict + round history', out: 'Next round, or a release candidate awaiting sign-off', ctrl: 'Sign-off, stop, kill switch.', go: ['/result', 'Open Round result'] },
};

const COACH_INFO = { title: 'Coach (red team only)', what: 'Between rounds the Coach reads which attack tactics produced verified failures and writes new tactics and persona openers, so the attackers come back harder in the next round. It only evolves the attack side: it never edits the agent and it never sees the judge\'s text.', inp: 'Verified-failure outcomes per tactic', out: 'New tactics + persona openers for the next round', ctrl: 'Nothing; it runs automatically between rounds.' };

export interface WorkflowChartProps {
  runId?: string | null;
  events?: RunEvent[];
  stageStates?: StageStates;
  activeStage?: StageId | null;
  round?: number;
  attempt?: number | null;
  runStatus?: RunStatus;
  idle?: boolean;
  selected?: StageId | null;
  onSelect?: (id: StageId | null) => void;
  caption?: ReactNode;
  className?: string;
}

export function WorkflowChart({ runId, events, stageStates, activeStage = null, round = 0, attempt = null, runStatus, idle, selected, onSelect, caption, className }: WorkflowChartProps) {
  const uid = useId().replace(/[^a-zA-Z0-9]/g, '');
  const nav = useNavigate();
  const [inner, setInner] = useState<StageId | null>(null);
  const sel = selected !== undefined ? selected : inner;
  const isIdle = idle || !stageStates;
  const st = useMemo(() => (isIdle ? idleStageStates() : stageStates), [isIdle, stageStates]);
  const flowing = !isIdle && (runStatus === undefined || runStatus === 'running');
  const halted = !isIdle && runStatus !== undefined && ['killed', 'failed', 'stopped', 'interrupted'].includes(runStatus);

  const [coachOpen, setCoachOpen] = useState(false);
  const cq = useCoach(isIdle ? null : runId ?? null);
  const coachData = !isIdle && runId ? cq.data : undefined;
  const lastRound = coachData?.rounds[0];
  const roundEnds = (events ?? []).filter((e) => e.kind === 'round_end').length;
  const lastEv = events && events.length ? events[events.length - 1] : null;
  const coachActive = !isIdle && flowing && lastEv?.kind === 'round_end';
  const coachDone = !isIdle && !coachActive && !!lastRound && (events ? roundEnds > 0 : true);
  const coachSt: StageInfo = {
    state: coachActive ? 'active' : coachDone ? 'done' : 'idle',
    metric: coachActive ? 'writing new attacks' : coachDone && lastRound ? `gen ${lastRound.generation} · +${lastRound.tactics_added.length} tactics` : '',
  } as StageInfo;
  const all: Record<NodeId, StageInfo> = { ...st, coach: coachSt };

  const loopOn = (k: 'retry' | 'next') => !isIdle && flowing && ((k === 'retry' && activeStage === 'patch' && (attempt ?? 1) > 1) || (k === 'next' && (coachActive || (activeStage === 'arena' && round > 1))));
  const onEdges = new Set<string>();
  const edgeCls = (a: NodeId, b: NodeId) => {
    const sa = all[a], sb = all[b];
    if (flowing && sb.state === 'active' && (sa.state === 'done' || sa.skipped)) { onEdges.add(`${a}-${b}`); return 'e on'; }
    return sa.state === 'done' && sb.state !== 'idle' ? 'e done' : 'e';
  };
  const edgeClasses = EDGES.map(([a, b]) => edgeCls(a, b));
  LOOPS.forEach(([k]) => { if (loopOn(k)) onEdges.add(`loop-${k}`); });

  const open = (id: StageId) => { if (onSelect) onSelect(id); else setInner(id); };
  const close = () => { if (onSelect) onSelect(null); else setInner(null); };
  const info = sel ? NODEINFO[sel] : null;

  return (
    <div className={className}>
      <div className="wf-wrap">
        <div className="wf">
          <svg className="edges" viewBox={`0 0 1040 ${VH}`} preserveAspectRatio="xMidYMid meet" aria-hidden="true">
            <defs>
              <marker id={`${uid}-ar`} viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" orient="auto"><path d="M0,0 L10,5 L0,10 z" fill="context-stroke" /></marker>
            </defs>
            {EDGES.map(([a, b, d], i) => <path key={`${a}-${b}`} id={`${uid}-${a}-${b}`} className={edgeClasses[i]} d={d} markerEnd={`url(#${uid}-ar)`} />)}
            {LOOPS.map(([k, d]) => <path key={k} id={`${uid}-loop-${k}`} className={cn('e loop', k, loopOn(k) && 'on')} d={d} markerEnd={`url(#${uid}-ar)`} />)}
            {[...EDGES.map(([a, b]) => `${a}-${b}`), 'loop-retry', 'loop-next'].map((id) => (
              <circle key={id} className={cn('part', id === 'loop-retry' && 'amber', onEdges.has(id) && 'on')} r="4.5">
                <animateMotion dur="1.3s" repeatCount="indefinite"><mpath href={`#${uid}-${id}`} /></animateMotion>
              </circle>
            ))}
            <text className="elbl" x="555" y="168" textAnchor="middle">verified failures</text>
            <text className="elbl" x="405" y="314" textAnchor="middle">gate failed: re-patch</text>
            <text className="elbl" x="380" y="414" textAnchor="middle">evolves attackers for the next round</text>
            <text className="elbl" x="815" y="345" textAnchor="start">round result</text>
          </svg>
          {STAGE_IDS.map((id) => {
            const [x, y] = NPOS[id], s = st[id], Icon = ICON[id];
            const metric = s.metric || (isIdle ? IDLE_HINT[id] : s.state === 'idle' ? '' : s.state);
            const cls = cn('wf-node', TEAM[id], s.state, s.skipped && 'skipped', halted && s.state === 'active' && 'halted', sel === id && 'sel');
            return (
              <button key={id} type="button" className={cls} style={{ left: `${((x / 1040) * 100).toFixed(2)}%`, top: `${((y / VH) * 100).toFixed(2)}%` }}
                aria-label={`${NLAB[id]}: ${isIdle ? 'idle' : s.state}${s.metric ? `, ${s.metric}` : ''}`} title={NODEINFO[id].what.split('. ')[0]} onClick={() => open(id)}>
                <span className="t"><Icon aria-hidden /><span>{NLAB[id]}</span></span>
                <span className="m">{metric}</span>
                <span className="badge ok"><Check aria-hidden /></span>
                <span className="badge no"><X aria-hidden /></span>
              </button>
            );
          })}
          {(() => {
            const [x, y] = COACH_POS, s = coachSt;
            return (
              <button type="button" className={cn('wf-node', 'red', s.state, halted && s.state === 'active' && 'halted', coachOpen && 'sel')} style={{ left: `${((x / 1040) * 100).toFixed(2)}%`, top: `${((y / VH) * 100).toFixed(2)}%` }}
                aria-label={`Coach (red team): ${isIdle ? 'idle' : s.state}${s.metric ? `, ${s.metric}` : ''}`} title="Evolves the attackers between rounds" onClick={() => setCoachOpen(true)}>
                <span className="t"><GraduationCap aria-hidden /><span>Coach (red team)</span></span>
                <span className="m">{s.metric || (isIdle ? 'evolves attackers' : 'between rounds')}</span>
                <span className="badge ok"><Check aria-hidden /></span>
                <span className="badge no"><X aria-hidden /></span>
              </button>
            );
          })()}
        </div>
      </div>
      <div className="legend mt-3.5 flex flex-wrap items-center gap-4 text-xs text-ink-soft" aria-label="Legend">
        <span><span className="sw team-red" />Red team = attack side</span>
        <span><span className="sw team-blue" />Blue team = defence side</span>
        <span><span className="sw" />waiting</span>
        <span><span className="sw active" />active (pulses)</span>
        <span><span className="sw done" />done (check + live metric)</span>
        <span><span className="sw fail" />failed</span>
        <span><span className="sw flow" />work flowing along the active edge</span>
        <span><span className="sw loop" />loop-back (retry or next round)</span>
        <span className="ml-auto font-mono text-[11.5px] text-ink-faint">{caption ?? (isIdle ? 'idle: no run selected' : `round ${Math.max(1, round)} · attempt ${attempt ?? 1}`)}</span>
      </div>

      <Drawer open={coachOpen} onClose={() => setCoachOpen(false)} modal={false} title={COACH_INFO.title}>
        <Card tag="Between rounds" tagTone="accent" label="coach">
          <h3 className="mb-4 flex items-center gap-2"><GraduationCap size={16} aria-hidden />What happens here</h3>
          <p>{COACH_INFO.what}</p>
          {([['Goes in', COACH_INFO.inp], ['Comes out', COACH_INFO.out], ['You can control', COACH_INFO.ctrl]] as const).map(([k, v]) => (
            <div key={k} className="mt-0 flex justify-between gap-[18px] border-t border-line py-2.5 text-[13.5px]"><span className="text-ink-soft">{k}</span><b className="max-w-[24ch] text-right font-medium">{v}</b></div>
          ))}
          <div className="mt-3.5 space-y-1.5 text-[13px]">
            {isIdle || !coachData || !lastRound ? <p className="text-[12.5px] text-ink-faint">The coach has not run in this run yet. It runs after a round that is not clean.</p> : (
              <>
                <div className="flex items-center gap-2"><Chip tone={coachSt.state === 'active' ? 'accent' : 'good'} dot live={coachSt.state === 'active'}>{coachSt.state === 'idle' ? 'waiting' : coachSt.state}</Chip><span className="font-mono text-[12.5px]">{coachSt.metric}</span></div>
                <div className="flex justify-between"><span className="text-ink-soft">Tactics added (last round)</span><b>{lastRound.tactics_added.length}{lastRound.tactics_added.length ? `: ${lastRound.tactics_added.map((t) => t.name || t.id).join(', ')}` : ''}</b></div>
                <div className="flex justify-between"><span className="text-ink-soft">Openers written</span><b>{num(lastRound.openers_written)}</b></div>
                <div className="flex justify-between"><span className="text-ink-soft">Last coach call</span><b>{lastRound.at ? timeAgo(lastRound.at) : '-'}</b></div>
                <div className="flex justify-between"><span className="text-ink-soft">Source</span><b>{lastRound.source === 'fallback' ? 'fallback plan' : 'coach model'}</b></div>
              </>
            )}
          </div>
          <div className="mt-[18px]"><button type="button" className="inline-flex cursor-pointer items-center gap-2 rounded-lg border border-line bg-surface px-3 py-1.5 text-[12.5px] font-semibold hover:border-ink/25" onClick={() => { setCoachOpen(false); nav('/coach'); }}>Open Coach<ArrowRight size={16} /></button></div>
        </Card>
      </Drawer>

      <Drawer open={!!info && !onSelect} onClose={close} modal={false} title={info?.title ?? 'Stage'}>
        {info && sel && (
          <Card tag={`Step ${STAGE_IDS.indexOf(sel) + 1} of ${STAGE_IDS.length}`} tagTone="accent" label={sel}>
            <h3 className="mb-4 flex items-center gap-2">{(() => { const I = ICON[sel]; return <I size={16} aria-hidden />; })()}What happens here</h3>
            <p>{info.what}</p>
            {([['Goes in', info.inp], ['Comes out', info.out], ['You can control', info.ctrl]] as const).map(([k, v]) => (
              <div key={k} className="mt-0 flex justify-between gap-[18px] border-t border-line py-2.5 text-[13.5px]"><span className="text-ink-soft">{k}</span><b className="max-w-[24ch] text-right font-medium">{v}</b></div>
            ))}
            <div className="mt-3.5">
              {isIdle || st[sel].state === 'idle' ? <p className="text-[12.5px] text-ink-faint">Not reached yet in the current run.</p>
                : <div className="flex items-center gap-2"><Chip tone={st[sel].state === 'done' ? 'good' : st[sel].state === 'failed' ? 'flagged' : 'accent'} dot live={st[sel].state === 'active'}>{st[sel].state}</Chip><span className="font-mono text-[12.5px]">{st[sel].metric}</span></div>}
            </div>
            <div className="mt-[18px]"><button type="button" className="inline-flex cursor-pointer items-center gap-2 rounded-lg border border-line bg-surface px-3 py-1.5 text-[12.5px] font-semibold hover:border-ink/25" onClick={() => { close(); nav(info.go[0]); }}>{info.go[1]}<ArrowRight size={16} /></button></div>
          </Card>
        )}
      </Drawer>
    </div>
  );
}
