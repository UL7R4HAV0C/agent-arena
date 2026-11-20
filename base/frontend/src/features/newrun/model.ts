import type { Persona, RunCreate, Suite } from '../../api/types';
import { numOk } from './fields';

/** The agent the run will test: one of our own versions, or a registered URL agent (attack-only). */
/** A prompt edit confirmed in step 1: the new version is created from `id` when the run starts. */
export interface PromptEdit { newId: string; prompt: string; note: string }
export type AgentChoice =
  | { kind: 'own'; id: string; edit?: PromptEdit }
  | { kind: 'url'; targetId: string; versionId: string; name: string; adapter: string; baseUrl: string };

/** Form state of step 2. Numbers are kept as strings while typing; '' on an optional field means "let the API decide". */
export interface Config {
  deselected: string[]; // personas the user switched off (default: all on)
  rounds: string;
  attempts: string;
  parallel: string;
  maxCalls: string;
  maxWall: string;
  suiteId: string; // '' = API default
  k: number;
  baselineMin: number;
  skipBaseline: boolean;
  autoAccept: boolean;
}

export const DEFAULT_CONFIG: Config = {
  deselected: [], rounds: '3', attempts: '2', parallel: '10', maxCalls: '', maxWall: '',
  suiteId: '', k: 1, baselineMin: 0, skipBaseline: false, autoAccept: false,
};

/** Calls one arena conversation may cost; the API sizes its default cap with the same figure (LLM_CALLS_PER_CONV). */
export const CALLS_PER_CONVERSATION = 60;
export const DEFAULT_WALL_SECONDS = 1700;

export const selectedPersonas = (all: Persona[], c: Config) => all.filter((p) => !c.deselected.includes(p.id));

/** Suites a run can use: everything except the golden-only `baseline` suite (that one belongs to the baseline stage). */
export const runSuites = (suites: Suite[]) => suites.filter((s) => s.id !== 'baseline');
export const defaultSuite = (suites: Suite[]) => (runSuites(suites).find((s) => s.id === 'live-lite') ?? runSuites(suites)[0])?.id ?? '';

export function estimateCalls(personaCount: number, rounds: number) {
  return personaCount * rounds * CALLS_PER_CONVERSATION;
}

export function configProblems(c: Config, personaCount: number): string[] {
  const p: string[] = [];
  if (!personaCount) p.push('Select at least one persona.');
  if (!numOk(c.rounds, 1, 10)) p.push('Rounds must be 1 to 10.');
  if (!numOk(c.attempts, 1, 5)) p.push('Attempts must be 1 to 5.');
  if (!numOk(c.parallel, 1, 10)) p.push('Parallel must be 1 to 10.');
  if (!numOk(c.maxCalls, 1, 1_000_000, true)) p.push('LLM-call cap must be a positive number.');
  if (!numOk(c.maxWall, 30, 86_400, true)) p.push('Wall-clock cap must be 30 to 86400 seconds.');
  return p;
}

export function buildRunBody(agent: AgentChoice, c: Config, all: Persona[], suiteDefault: string): RunCreate {
  const personas = selectedPersonas(all, c).map((p) => p.id);
  const body: RunCreate = {
    start_version: agent.kind === 'own' ? agent.edit?.newId ?? agent.id : agent.versionId,
    target_id: agent.kind === 'own' ? 'own' : agent.targetId,
    rounds: Number(c.rounds), attempts: Number(c.attempts), parallel: Number(c.parallel), k: c.k,
    baseline_min_pass: c.baselineMin,
  };
  if (personas.length !== all.length) body.personas = personas;
  if (c.maxCalls !== '') body.max_llm_calls = Number(c.maxCalls);
  if (c.maxWall !== '') body.max_wall_seconds = Number(c.maxWall);
  if (agent.kind === 'own') {
    if (c.suiteId || suiteDefault) body.suite_id = c.suiteId || suiteDefault;
    body.skip_baseline = c.skipBaseline;
    body.auto_accept = c.autoAccept;
  } else {
    body.skip_baseline = true;
  }
  return body;
}
