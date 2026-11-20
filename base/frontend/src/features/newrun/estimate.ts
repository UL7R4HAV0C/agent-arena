import { useEffect, useState } from 'react';
import { usePersonas, useRunEstimate, useSuites } from '../../api/hooks';
import type { RunEstimate } from '../../api/types';
import { defaultSuite, selectedPersonas, type Config } from './model';
import { numOk } from './fields';

function useDebounced<T>(v: T, ms: number): T {
  const [d, setD] = useState(v);
  useEffect(() => { const t = setTimeout(() => setD(v), ms); return () => clearTimeout(t); }, [v, ms]);
  return d;
}

/** The server's cost/time estimate for the current wizard setup (GET /runs/estimate), refreshed (debounced) as personas, rounds, attempts, k or suite change. */
export function useConfigEstimate(cfg: Config) {
  const personas = usePersonas(), suites = useSuites();
  const ids = selectedPersonas(personas.data ?? [], cfg).map((p) => p.id);
  const rounds = Number(cfg.rounds), attempts = Number(cfg.attempts);
  const valid = ids.length > 0 && numOk(cfg.rounds, 1, 10) && numOk(cfg.attempts, 1, 5);
  const key = JSON.stringify({ personas: ids, rounds, attempts, k: cfg.k, suite: cfg.suiteId || defaultSuite(suites.data ?? []) });
  const q = JSON.parse(useDebounced(key, 400)) as { personas: string[]; rounds: number; attempts: number; k: number; suite: string };
  const query = useRunEstimate(q, valid && !!q.suite && q.personas.length > 0);
  const data: RunEstimate | undefined = valid ? query.data : undefined;
  return { data, loading: valid && (query.isFetching || JSON.stringify(q.personas) !== JSON.stringify(ids)), unavailable: valid && !!query.error && !query.data, valid };
}

export const usd = (n: number) => (n >= 100 ? `$${Math.round(n)}` : n >= 1 ? `$${n.toFixed(2)}` : `$${n.toFixed(3).replace(/0$/, '')}`);
export const mins = (n: number) => (n >= 90 ? `${(n / 60).toFixed(1)} h` : `${Math.max(1, Math.round(n))} min`);

/** How many finished runs the estimate rests on (0 when none). */
export const basisRuns = (e: RunEstimate): number => e.n_runs ?? 0;

/** The one-line estimate sentence shared by the wizard and the review step. */
export function estimateLine(e: RunEstimate): string {
  const n = basisRuns(e);
  if (!n || !e.estimated_minutes) return 'No history yet: there is no finished run here to estimate from, so no figure is shown. The limits below start from the server defaults.';
  const basis = `based on ${n} finished run${n === 1 ? '' : 's'} here`;
  const m = e.estimated_minutes;
  const time = `about ${mins(m.typical)} (range ${mins(m.low)} to ${mins(m.high)})`;
  const c = e.estimated_cost_usd;
  if (!e.cost_configured || !c) return `Estimated for this setup: ${time}, ${basis}. Cost is not configured on this server (model prices are not set), so no dollar figure is shown.`;
  return `Estimated for this setup: about ${usd(c.typical)} (range ${usd(c.low)} to ${usd(c.high)}), ${time}, ${basis}.`;
}

/** The caps the run will be started with: what the user typed, else the server's suggestion. */
export const effectiveCaps = (cfg: Config, e?: RunEstimate) => ({
  cost: cfg.maxCost !== null ? Number(cfg.maxCost) : e?.cost_configured ? e.suggested_max_cost_usd ?? undefined : undefined,
  minutes: cfg.maxMinutes !== null ? Number(cfg.maxMinutes) : e?.suggested_max_minutes ?? undefined,
});
