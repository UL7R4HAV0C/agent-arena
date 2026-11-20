/** Selected run id: kept in memory + localStorage (try/catch) and seeded from `?run=<id>` in the URL/hash. */
import { useCallback, useMemo, useSyncExternalStore } from 'react';
import { useRuns } from '../api/hooks';
import { TERMINAL_RUN_STATUSES } from '../api/types';
import { uuidOrNull } from '../lib/ids';

const KEY = 'aa.activeRun';
const listeners = new Set<() => void>();

function readUrl(): string | null {
  try {
    const m = /[?&]run=([^&#]+)/.exec(window.location.href);
    return m ? uuidOrNull(decodeURIComponent(m[1])) : null;
  } catch { return null; }
}
function readStored(): string | null {
  try { return uuidOrNull(window.localStorage.getItem(KEY)); } catch { return null; }
}
let current: string | null = readUrl() ?? readStored();

export function setActiveRunId(id: string | null) {
  id = uuidOrNull(id);
  current = id;
  try { if (id) window.localStorage.setItem(KEY, id); else window.localStorage.removeItem(KEY); } catch { /* storage unavailable */ }
  listeners.forEach((l) => l());
}
const subscribe = (fn: () => void) => { listeners.add(fn); return () => { listeners.delete(fn); }; };

/** The explicitly selected run id (or null). */
export function useSelectedRunId() {
  const id = useSyncExternalStore(subscribe, () => current);
  return [id, setActiveRunId] as const;
}

/**
 * The run the UI should show: the selected one, else the newest live run, else the newest run.
 * `runId` is null while nothing exists (empty state).
 */
export function useActiveRunId() {
  const [selected, setSelected] = useSelectedRunId();
  const runs = useRuns();
  const fallback = useMemo(() => {
    const items = runs.data ?? [];
    return (items.find((r) => !TERMINAL_RUN_STATUSES.includes(r.status)) ?? items[0])?.id ?? null;
  }, [runs.data]);
  const select = useCallback((id: string | null) => setSelected(id), [setSelected]);
  return { runId: selected ?? fallback, selected, select, runs: runs.data ?? [], loading: runs.isLoading };
}
