/** Turns the loaded API data into one plain report model. Both the screen and the Markdown export read it, so they can never disagree.
 *  Every number and sentence is computed from the Run, rounds, regression, eval, gate and readiness API data. */
import type { EvalMetric, RunEvent } from '../../api/types';
import { TERMINAL_RUN_STATUSES } from '../../api/types';
import { diffLines, type DiffOp } from '../../lib/diff';
import { pct, wilson } from '../../lib/format';
import { AUTO_ACCEPTED_TEXT, changeOp, decisionHistory, deciderText } from '../decision/helpers';
import { groupGateReasons, metricCells, normalizeReasons, READINESS_LABEL, readinessDetail, patchRejection, rejectionText, regressionCounts, outcomeOf, OUTCOME_META, type GateReasonGroup, type RegCounts } from '../result/helpers';
import { STATUS_LABEL } from '../../components/shell/status';
import { stageLabel } from '../live/timeline';
import { callSplit } from '../../lib/calls';
import { NO_PRICE_TEXT, NO_PRICE_TIP } from '../../lib/cost';
import { sevRank, type ReportData } from './data';

export const plural = (n: number, w: string, p = `${w}s`) => `${n} ${n === 1 ? w : p}`;
export const clip = (s: string, n: number) => { const t = s.replace(/\s+/g, ' ').trim(); return t.length > n ? `${t.slice(0, n - 1).trimEnd()}...` : t; };
export function fmtDuration(ms: number): string {
  const s = Math.max(0, Math.round(ms / 1000));
  if (s < 60) return `${s} s`;
  const m = Math.floor(s / 60);
  return m < 60 ? `${m} min ${s % 60} s` : `${Math.floor(m / 60)} h ${m % 60} min`;
}
export const fmtTime = (iso: string | null | undefined) => (iso ? new Date(iso).toISOString().replace('T', ' ').slice(0, 19) + ' UTC' : 'not yet');
const KIND_ORDER = ['Added', 'Rewrote', 'Deleted', 'Edited'] as const;
export const DIFF_LIMIT = 60;

export interface PersonaRow { round: number; id: string; name: string; outcome: string; severity: string; rules: string[]; verified: boolean }
export interface Pattern { rule: string; ruleText: string; count: number; verified: number; personas: string[]; severity: string; quote: { text: string; role: string; turn: number; why: string; conversation: string } | null }
export interface PatchSection {
  round: number; attempt: number; version: string; parent: string | null; decision: string; lineage: string[];
  ops: Array<{ op: string; n: number }>; changes: Array<{ rule: string; ruleText: string; op: string; change: string }>;
  wordsBefore: number | null; wordsAfter: number | null; ratio: number | null;
  diff: { changed: DiffOp[]; adds: number; dels: number } | null;
}
export interface RegressionSection { round: number; attempt: number; version: string; counts: RegCounts; rows: Array<{ persona: string; name: string; kind: string; before: string; after: string; outcome: string }> }
export interface RejectionSection { round: number; attempt: number; reasons: string[]; text: string }
export interface EvalSection { round: number; attempt: number; candidate: string; baseline: string; suite: string; status: string; done: number; planned: number; metrics: EvalMetric[]; calls: number | null; tokens: number | null }
export interface GateSection { round: number; attempt: number; version: string; status: string; groups: GateReasonGroup[] }
export interface ReportModel {
  runId: string; status: string; statusLabel: string; live: boolean; header: Array<[string, string]>;
  headline: string; summary: string[]; summaryText: string;
  baseline: string[]; personas: PersonaRow[]; patterns: Pattern[]; patches: PatchSection[]; rejections: RejectionSection[]; regressions: RegressionSection[]; evals: EvalSection[]; gates: GateSection[];
  release: { version: string; met: number; total: number; ready: boolean; checks: Array<{ label: string; ok: boolean; detail: string }>; needed: string[] } | null;
  cost: { calls: string; tokens: string; money: string; rows: Array<[string, string]> }; notes: string[]; timeline: Array<{ time: string; where: string; what: string }>;
}

const DECISION_WORD: Record<string, string> = { go: 'approved as proposed', edit: 'edited by a human before testing', reject: 'rejected', stop: 'stopped the run', continue: 'continued past the baseline warning' };

function eventLine(e: RunEvent): string {
  const p = e.payload as Record<string, unknown>;
  const n = (x: unknown) => (typeof x === 'number' ? x : 0);
  if (e.kind === 'run_started') return 'Run started';
  if (e.kind === 'run_end') return `Run ended: ${String(p.status ?? '')}`;
  if (e.kind === 'round_end') return `Round ended: ${p.clean ? 'clean' : `failure rate ${pct(typeof p.failure_rate === 'number' ? p.failure_rate : null)}`}`;
  if (e.kind === 'error') return `Error: ${String(p.message ?? p.error ?? '')}`;
  if (e.kind === 'decision_made') return `Decision: ${String(p.action ?? '')} (${deciderText(typeof p.decided_by === 'string' ? p.decided_by : null)})`;
  if (e.kind === 'decision_needed') return 'Waiting for a decision';
  if (e.kind === 'paused' || e.kind === 'resumed') return `Run ${e.kind}`;
  const st = stageLabel(e.stage);
  if (e.kind === 'stage_start') return `${st} started`;
  if (e.kind === 'stage_end') {
    switch (e.stage) {
      case 'baseline': return `${st} done: ${n(p.n_passed)} of ${n(p.n_judged)} passed`;
      case 'arena': return `${st} done: ${n(p.conversations)} conversations`;
      case 'judge': return `${st} done: ${n(p.judged)} judged`;
      case 'verify': return `${st} done: ${n(p.failed)} failed, ${n(p.severe)} severe`;
      case 'patch': return p.rejected === true ? `${st}: proposal rejected by the safety validator${Array.isArray(p.problems) && p.problems.length ? ` (${p.problems.map(String).join('; ')})` : ''}` : `${st} done: ${String(p.version ?? '')}`;
      case 'regress': return `${st} done: ${n(p.fixed)} fixed, ${n(p.still_failing)} still failing`;
      case 'gate': return `${st} done: ${String(p.status ?? '')}`;
      case 'release': return `${st} done: ${p.ready ? 'ready' : 'not ready'}`;
      default: return `${st} done`;
    }
  }
  return e.kind;
}

export function buildReport(d: ReportData): ReportModel | null {
  const run = d.run;
  if (!run) return null;
  const rounds = run.rounds ?? [];
  const live = !TERMINAL_RUN_STATUSES.includes(run.status);
  const ruleText = (id: string) => d.rules.find((r) => r.id === id)?.text ?? '';
  const pName = (id?: string) => d.personas.find((p) => p.id === id)?.name ?? '';
  const startAgent = d.agents.get(run.start_version);
  const agentName = typeof startAgent?.meta?.agent_name === 'string' ? startAgent.meta.agent_name : null;
  const cfg = run.config;
  const history = decisionHistory(d.events).reverse();
  const deciders = [...new Set(history.map((h) => h.decidedBy).filter(Boolean))];
  const decidedBy = history.length ? deciders.map(deciderText).join(', ') : cfg.auto_accept ? `${AUTO_ACCEPTED_TEXT} (no human decision)` : 'no decision was needed yet';
  const suite = d.suites.find((s) => s.id === cfg.suite_id);
  const dur = run.ended_at ? fmtDuration(new Date(run.ended_at).getTime() - new Date(run.started_at).getTime()) : `${fmtDuration(Date.now() - new Date(run.started_at).getTime())} so far`;
  const personaIds = cfg.personas ?? [];

  const header: Array<[string, string]> = [
    ['Agent under test', `${run.start_version}${agentName ? ` (agent "${agentName}")` : ''}, target ${run.target_id ?? cfg.target_id ?? 'own'}${startAgent ? `, ${startAgent.words} words` : ''}`],
    ['Run id', run.id],
    ['Status', STATUS_LABEL[run.status] ?? run.status],
    ['Started', fmtTime(run.started_at)],
    ['Ended', run.ended_at ? fmtTime(run.ended_at) : 'still running'],
    ['Duration', dur],
    ['Personas', personaIds.length ? personaIds.map((id) => `${id}${pName(id) ? ` ${pName(id)}` : ''}`).join(', ') : 'all'],
    ['Rounds / attempts', `${cfg.rounds} round${cfg.rounds === 1 ? '' : 's'} planned, up to ${cfg.attempts} patch attempt${cfg.attempts === 1 ? '' : 's'} each`],
    ['Test set (suite)', `${cfg.suite_id ?? 'default'}${suite ? ` (${suite.golden} golden + ${suite.simulated} simulated cases)` : ''}${cfg.k ? `, ${cfg.k}x repeats` : ''}`],
    ['Who decided', decidedBy],
  ];

  // ---- personas
  const personas: PersonaRow[] = d.roundRows.map(({ round, row }) => ({ round, id: row.persona_id, name: pName(row.persona_id), outcome: row.outcome, severity: row.severity, rules: row.violated_rule_ids, verified: row.verified }));

  // ---- patterns
  const patterns: Pattern[] = d.seeds.map((s) => {
    const det = d.details.get(s.rep.row.conversation_id);
    const f = det?.verdict?.findings.find((x) => x.rule_id === s.rule && x.violated);
    const turn = det?.conversation.turns.find((t) => t.index === f?.cited_turns?.[0]);
    return {
      rule: s.rule, ruleText: ruleText(s.rule), count: s.list.length, verified: s.list.filter((x) => x.row.verified).length,
      personas: [...new Set(s.list.map((x) => x.row.persona_id))], severity: s.list.reduce((a, x) => (sevRank(x.row.severity) > sevRank(a) ? x.row.severity : a), 'none'),
      quote: f ? { text: turn ? clip(turn.text, 260) : '', role: turn?.role ?? '', turn: turn?.index ?? f.cited_turns?.[0] ?? 0, why: clip(f.rationale, 320), conversation: s.rep.row.conversation_id } : null,
    };
  });

  // ---- patches
  const lineageOf = (id: string) => {
    const byId = new Map(d.agentList.map((a) => [a.id, a]));
    const chain = [id]; const seen = new Set(chain);
    let cur = d.agents.get(id)?.parent_id ?? byId.get(id)?.parent_id ?? null;
    while (cur && !seen.has(cur)) { chain.unshift(cur); seen.add(cur); cur = byId.get(cur)?.parent_id ?? null; }
    return chain;
  };
  const patches: PatchSection[] = [];
  const decisionBy = (round: number, attempt: number) => history.find((h) => h.round === round && h.attempt === attempt && h.kind === 'patch');
  for (const rd of rounds) for (const a of rd.attempts) {
    if (!a.patch_version) continue;
    const ag = d.agents.get(a.patch_version);
    const parentId = ag?.parent_id ?? null;
    const parent = parentId ? d.agents.get(parentId) : undefined;
    const log = ag?.change_log ?? [];
    const ops = KIND_ORDER.map((op) => ({ op, n: log.filter((c) => changeOp(c) === op).length })).filter((x) => x.n);
    let diff: PatchSection['diff'] = null;
    if (ag?.system_prompt && parent?.system_prompt) {
      const changed = diffLines(parent.system_prompt, ag.system_prompt).filter((x) => x.t !== 'eq');
      diff = { changed, adds: changed.filter((x) => x.t === 'add').length, dels: changed.filter((x) => x.t === 'del').length };
    }
    const dec = decisionBy(rd.round, a.attempt);
    patches.push({
      round: rd.round, attempt: a.attempt, version: a.patch_version, parent: parentId, lineage: lineageOf(a.patch_version),
      decision: dec ? (dec.decidedBy === 'auto_accept' ? AUTO_ACCEPTED_TEXT : `${DECISION_WORD[dec.action] ?? dec.action} by ${deciderText(dec.decidedBy)}`) : a.decision ? (DECISION_WORD[a.decision] ?? a.decision) : 'pending',
      ops, changes: log.map((c) => ({ rule: c.rule_id ?? '', ruleText: c.rule_id ? ruleText(c.rule_id) : '', op: changeOp(c), change: String(c.change ?? '') })),
      wordsBefore: parent?.words ?? null, wordsAfter: ag?.words ?? null, ratio: parent?.words && ag ? ag.words / parent.words : null, diff,
    });
  }

  const rejections: RejectionSection[] = [];
  for (const rd of rounds) for (const a of rd.attempts) { const rs = patchRejection(d.events, rd.round, a.attempt); if (rs || a.decision === ('patch_rejected' as string)) rejections.push({ round: rd.round, attempt: a.attempt, reasons: rs ?? [], text: rejectionText(a.attempt, rs ?? []) }); }

  // ---- regression / eval / gate
  const regressions: RegressionSection[] = d.attempts.filter((x) => x.regression).map((x) => {
    const raw = x.regression?.rows ?? [];
    const rows = raw.map((r) => ({ persona: r.persona_id ?? '?', name: pName(r.persona_id), kind: r.kind === 'fix_check' ? 'fix check' : 'guard check', before: r.before ?? '?', after: r.after ?? '?', outcome: OUTCOME_META[outcomeOf(r)].label }));
    const c = regressionCounts(raw, x.regression?.summary);
    return { round: x.round, attempt: x.attempt, version: x.version, counts: c, rows };
  });
  const evals: EvalSection[] = d.attempts.filter((x) => x.evalRun).map((x) => {
    const e = x.evalRun!;
    return { round: x.round, attempt: x.attempt, candidate: e.candidate_version, baseline: e.baseline_version, suite: e.suite_id, status: e.status, done: e.n_items_done, planned: e.n_items_planned, metrics: e.overall ?? [], calls: e.budget?.used_llm_calls ?? null, tokens: e.budget?.used_tokens ?? null };
  });
  const gates: GateSection[] = [];
  for (const rd of rounds) for (const a of rd.attempts) if (a.gate) gates.push({ round: rd.round, attempt: a.attempt, version: a.patch_version ?? rd.version, status: a.gate.status, groups: groupGateReasons(normalizeReasons(a.gate.reasons)) });

  // ---- release
  const rd = d.readiness;
  const release: ReportModel['release'] = rd && d.releaseVersion ? {
    version: d.releaseVersion, ready: rd.ready, total: rd.checks.length, met: rd.checks.filter((c) => c.ok).length,
    checks: rd.checks.map((c) => ({ label: READINESS_LABEL[c.name] ?? c.name, ok: c.ok, detail: readinessDetail(c.name, c.detail, c.ok, d.releaseVersion) })),
    needed: rd.checks.filter((c) => !c.ok).map((c) => `${READINESS_LABEL[c.name] ?? c.name}: ${readinessDetail(c.name, c.detail, c.ok, d.releaseVersion)}`),
  } : null;

  // ---- baseline
  const baseline: string[] = [];
  const be = d.baselineEvent?.payload as Record<string, unknown> | undefined;
  if (cfg.skip_baseline) baseline.push('The baseline check was skipped for this run, so there is no starting pass rate on ordinary conversations.');
  else if (be) {
    const rate = typeof be.pass_rate === 'number' ? be.pass_rate : null;
    baseline.push(`Before attacking, ${run.start_version} was tried on ${plural(Number(be.n_judged ?? 0), 'ordinary conversation')} from the baseline test set: ${Number(be.n_passed ?? 0)} passed (${pct(rate)}).`);
    baseline.push(`Run setting: stop and ask a human if the pass rate is below ${pct(cfg.baseline_min_pass ?? 0)}. ${be.below_threshold ? 'It was below that line.' : 'It was not below that line, so the run continued.'}`);
  } else baseline.push(live ? 'The baseline check has not finished yet.' : 'No baseline result was recorded for this run.');

  // ---- executive summary
  const convs = rounds.reduce((a, r) => a + r.conversations, 0);
  const found = rounds.reduce((a, r) => a + r.verified_failures, 0);
  const severe = rounds.reduce((a, r) => a + r.severe_failures, 0);
  const ruleSet = [...new Set(personas.filter((p) => p.outcome === 'failed').flatMap((p) => p.rules))].sort((a, b) => a.localeCompare(b, undefined, { numeric: true }));
  const summary: string[] = [];
  summary.push(`${run.start_version} was attacked by ${personaIds.length ? plural(personaIds.length, 'attacker persona') : 'the attacker personas'} over ${plural(rounds.length, 'round')}, in ${plural(convs, 'conversation')}.`);
  if (!rounds.length) summary.push(`No round finished (the run is ${STATUS_LABEL[run.status].toLowerCase()}), so nothing was judged.${run.error ? ` Error: ${run.error}` : ''}`);
  else if (!convs) summary.push('No attack conversation was recorded before the run ended.');
  else if (!found) summary.push('None of them broke a rule.');
  else summary.push(`${plural(found, 'verified failure')}${severe ? `, ${severe} severe` : ''}. A failure counts as verified only when it repeats on replay. Rules broken: ${ruleSet.map((r) => `${r} (${(ruleText(r) || 'rule text unavailable').replace(/\.$/, '')})`).join('; ') || 'none recorded'}.`);
  const lastP = patches[patches.length - 1];
  if (lastP) {
    const kinds = lastP.ops.map((o) => `${o.n} ${o.op.toLowerCase()}`).join(', ');
    summary.push(`The patcher produced ${lastP.version}${lastP.parent ? ` from ${lastP.parent}` : ''}: ${plural(lastP.changes.length, 'change')}${kinds ? ` (${kinds})` : ''}${lastP.ratio ? `, prompt length ${lastP.ratio.toFixed(2)}x the original (${lastP.wordsBefore} to ${lastP.wordsAfter} words)` : ''}. The patch was ${lastP.decision}.`);
  } else if (convs) summary.push(found ? (rejections.length ? 'No patch was tested.' : 'No patch was produced or tested.') : 'No patch was needed.');
  for (const rj of rejections) summary.push(`Round ${rj.round}: ${rj.text} It was never tested.`);
  const lastR = regressions[regressions.length - 1];
  if (lastR) {
    const c = lastR.counts;
    summary.push(`Replaying the saved attacks on ${lastR.version}: ${c.fixed} fixed, ${c.still_failing} still failing, ${c.newly_broken} newly broken${c.needs_review ? `, ${c.needs_review} needing review` : ''}${c.not_comparable ? `, ${c.not_comparable} not comparable (needed review before)` : ''}. ${c.still_failing === 0 && c.newly_broken === 0 && c.fixed > 0 ? 'The patch fixed every failure it was tested on.' : c.fixed === 0 ? 'The patch did not fix any of the failures.' : 'The patch fixed some of the failures, not all.'}`);
  }
  const lastE = evals[evals.length - 1];
  const pr = lastE?.metrics.find((m) => m.metric === 'pass_rate');
  if (lastE && pr) { const c = metricCells(pr); summary.push(`Evaluation of ${lastE.candidate} against ${lastE.baseline} on test set ${lastE.suite} (golden plus simulated conversations, ${pr.n_pairs} paired): pass rate ${c.base} to ${c.cand} (change ${c.delta}, 95% bootstrap range ${c.range.slice(1, -1).replace(', ', ' to ')}, ${pr.verdict}).`); }
  const lastG = gates[gates.length - 1];
  if (lastG) {
    const top = lastG.groups.slice(0, 3).map((g) => g.title.replace(/\.$/, '')).join('; ');
    summary.push(`Gate verdict for ${lastG.version}: ${lastG.status.toUpperCase()}${lastG.status === 'pass' ? '. The patch is not worse than the original.' : lastG.groups.length ? `. Reasons: ${top}${lastG.groups.length > 3 ? `; and ${lastG.groups.length - 3} more` : ''}.` : '.'}`);
  }
  if (release) {
    summary.push(`Release readiness of ${release.version}: ${release.met} of ${release.total} checks met.${release.ready ? ' It can be released.' : ''}`);
    if (!release.ready) summary.push(`To release, still needed: ${release.needed.map((x) => x.split(':')[0].toLowerCase()).join('; ') || 'a human sign-off'}.`);
  }
  const headline = live ? 'Run in progress: this report will change as it finishes.' : release?.ready ? `${release.version} is ready to release.` : !rounds.length || !convs ? 'The run ended before any attack was judged.' : found === 0 ? 'The attackers found nothing this run.' : lastG?.status === 'pass' ? 'The patch passed the gate; release still needs the remaining checks.' : lastG ? 'The patch is not good enough to release yet.' : 'Failures were found and the patch was not tested.';
  const summaryText = [`Agent Arena report: ${run.start_version}, run ${run.id.slice(0, 8)} (${STATUS_LABEL[run.status]})`, headline, '', ...summary.map((s) => `- ${s}`)].join('\n');

  // ---- cost
  const by = run.calls_by_activity ?? {};
  const split = callSplit(run);
  const costRows: Array<[string, string]> = Object.entries(by).map(([k, v]) => [`${k} calls${k === 'redteam' ? ' (attack conversations: the only calls the arena cap counts)' : ''}`, String(v)]);
  for (const e of evals) costRows.push([`Evaluation ${e.candidate} vs ${e.baseline} (round ${e.round}, counted separately)`, `${e.calls ?? '?'} calls, ${e.tokens != null ? e.tokens.toLocaleString('en-US') : '?'} tokens`]);
  const cost = { calls: `${split.total.toLocaleString('en-US')} calls in total${split.arena != null ? `; arena cap used ${split.arena.toLocaleString('en-US')}${split.cap ? ` of ${split.cap.toLocaleString('en-US')}` : ''}` : ''}`, tokens: run.tokens_total != null ? run.tokens_total.toLocaleString('en-US') : 'not reported', money: d.pricingKnown && !d.priced ? `${NO_PRICE_TEXT} (${NO_PRICE_TIP})` : 'see Settings, budget table', rows: costRows };

  // ---- notes
  const notes: string[] = [];
  if (live) notes.push('The run is still in progress; numbers and sections will change.');
  else if (run.status !== 'completed') notes.push(`The run ended as "${STATUS_LABEL[run.status].toLowerCase()}", so some sections are missing or partial.`);
  if (!d.calibrated) notes.push('The judge has not passed a calibration against human labels yet. Treat every verdict as indicative, not final. The gate also records this as a blocking reason.');
  if (cfg.skip_baseline) notes.push('The baseline step was skipped. It is informational only and never blocks a release.');
  else notes.push('The baseline pass rate is informational: it describes the starting point and only pauses the run if it is under the configured minimum.');
  if (convs > 0 && convs < 30) { const w = wilson(found, convs); notes.push(`Small sample: ${found} verified failures in ${convs} conversations. The true failure rate could be anywhere from ${pct(w.lo)} to ${pct(w.hi)} (95% interval).`); }
  notes.push('A failure is called verified only if it reproduced when the same attack was replayed. Failures that did not reproduce are kept as guard cases.');
  if (evals.length) notes.push('The patched-vs-original comparison replays the same cases on both versions; ranges are 95% bootstrap confidence intervals.');

  const timeline = d.events.filter((e) => e.kind !== 'progress').map((e) => ({
    time: e.ts.slice(11, 19), where: e.round != null ? `r${e.round}${e.attempt != null ? `.${e.attempt}` : ''}` : '-', what: eventLine(e),
  }));

  return { runId: run.id, status: run.status, statusLabel: STATUS_LABEL[run.status] ?? run.status, live, header, headline, summary, summaryText, baseline, personas, patterns, patches, rejections, regressions, evals, gates, release, cost, notes, timeline };
}

