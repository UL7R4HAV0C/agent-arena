import type { Persona, RunCreate, Suite } from '../../api/types';
import { numOk } from './fields';

/** A prompt edit confirmed in step 1: the new version is created from `id` when the run starts. */
export interface PromptEdit { newId: string; prompt: string; note: string }
/** The agent the run will test: one of our own versions (picked from the database or created from a pasted prompt). */
export type AgentChoice = { kind: 'own'; id: string; edit?: PromptEdit };

/** Form state of step 2. Numbers are kept as strings while typing; '' on an optional field means "let the API decide". */
export interface Config {
  selected: string[] | null; // persona ids chosen; null = the tested default set
  rounds: string;
  attempts: string;
  parallel: string;
  maxCost: string | null; // USD; null = untouched, the server's suggestion is used
  maxMinutes: string | null; // minutes; null = untouched, the server's suggestion is used
  maxCalls: string; // Advanced: raw arena call cap, '' = server-sized
  suiteId: string; // '' = API default
  k: number;
  baselineMin: number;
  skipBaseline: boolean;
  autoAccept: boolean;
}

export const DEFAULT_CONFIG: Config = {
  selected: null, rounds: '3', attempts: '2', parallel: '10', maxCost: null, maxMinutes: null, maxCalls: '',
  suiteId: '', k: 1, baselineMin: 0, skipBaseline: false, autoAccept: false,
};

/** Calls one arena conversation may cost; the API sizes its default cap with the same figure (LLM_CALLS_PER_CONV). */
export const CALLS_PER_CONVERSATION = 60;

/** Older servers do not send `tested`: then every persona counts as part of the default set. */
export const isTested = (p: Persona) => p.tested ?? true;
export const selectedPersonas = (all: Persona[], c: Config) => (c.selected === null ? all.filter(isTested) : all.filter((p) => c.selected!.includes(p.id)));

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
  if (c.maxCost !== null && !numOk(c.maxCost, 0.01, 100_000)) p.push('Max cost must be a positive amount in USD.');
  if (c.maxMinutes !== null && !numOk(c.maxMinutes, 1, 1_440)) p.push('Max time must be 1 to 1440 minutes.');
  return p;
}

export function buildRunBody(agent: AgentChoice, c: Config, all: Persona[], suiteDefault: string, est?: { cost?: number; minutes?: number }): RunCreate {
  const personas = selectedPersonas(all, c).map((p) => p.id);
  const body: RunCreate = {
    start_version: agent.edit?.newId ?? agent.id,
    target_id: 'own',
    rounds: Number(c.rounds), attempts: Number(c.attempts), parallel: Number(c.parallel), k: c.k,
    baseline_min_pass: c.baselineMin,
  };
  body.personas = personas;
  if (c.maxCalls !== '') body.max_llm_calls = Number(c.maxCalls);
  const cost = c.maxCost !== null ? Number(c.maxCost) : est?.cost;
  const minutes = c.maxMinutes !== null ? Number(c.maxMinutes) : est?.minutes;
  if (cost != null && cost > 0) body.max_cost_usd = cost;
  if (minutes != null && minutes > 0) body.max_minutes = minutes;
  if (c.suiteId || suiteDefault) body.suite_id = c.suiteId || suiteDefault;
  body.skip_baseline = c.skipBaseline;
  body.auto_accept = c.autoAccept;
  return body;
}
