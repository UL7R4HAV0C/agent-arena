import { useMemo } from 'react';
import { useQueries } from '@tanstack/react-query';
import { get } from '../../api/client';
import { isTestId, TEST_MODE, useAgents, useRuns, useTargets, useVersions } from '../../api/hooks';
import type { LineageNode } from '../../api/types';

export interface AgentFamily {
  id: string;              // root version id (or the URL target id)
  kind: 'prompt' | 'url';
  origin: string;          // DB | Pasted | URL | Patched ...
  versions: number;
  latest: string;          // newest version id
  latestAt: string | null;
  passRate: number | null; // newest known baseline pass rate in the family
  passRateVersion: string | null;
  lastRunAt: string | null;
  runs: number;
  verification: string | null;
  endpoint?: string;
}

const ORIGIN_LABEL: Record<string, string> = { baseline: 'DB', manual: 'Pasted', patcher: 'Patched' };
const newest = <T extends { created_at: string | null }>(xs: T[]) => [...xs].sort((a, b) => (b.created_at ?? '').localeCompare(a.created_at ?? ''))[0];

/** One entry per agent "family" (a root prompt version and all its descendants) plus registered URL agents, derived only from
 *  GET /agents, GET /agents/{root}/lineage, GET /runs, GET /targets and GET /versions. Nothing is invented: unknown stays null. */
export function useAgentFamilies() {
  const agents = useAgents(), runs = useRuns(), targets = useTargets(), versions = useVersions();
  const roots = useMemo(() => {
    const all = agents.data ?? [], ids = new Set(all.map((a) => a.id));
    return all.filter((a) => !a.parent_id || !ids.has(a.parent_id));
  }, [agents.data]);
  const lineages = useQueries({
    queries: roots.map((r) => ({
      queryKey: ['agents', 'lineage', r.id], staleTime: 10_000,
      queryFn: async () => (await get<{ nodes: LineageNode[] }>(`/agents/${encodeURIComponent(r.id)}/lineage`)).nodes,
    })),
  });
  const loading = agents.isLoading || lineages.some((l) => l.isLoading);
  const error = agents.error ?? lineages.find((l) => l.error)?.error ?? null;

  const families = useMemo<AgentFamily[]>(() => {
    const runIndex = new Map((runs.data ?? []).map((r) => [r.id, r.started_at]));
    const byId = new Map((agents.data ?? []).map((a) => [a.id, a]));
    const out: AgentFamily[] = [];
    roots.forEach((root, i) => {
      const nodes = (lineages[i]?.data ?? []).filter((n) => TEST_MODE || !isTestId(n.id));
      const list = nodes.length ? nodes : [{ id: root.id, parent_id: null, origin: root.origin, status: root.status, created_at: root.created_at, pass_rate: null, findings_open: null, run_ids: [] as string[] }];
      const latest = newest(list);
      const rated = newest(list.filter((n) => n.pass_rate != null));
      const runIds = new Set(list.flatMap((n) => n.run_ids));
      const lastRun = [...runIds].map((id) => runIndex.get(id)).filter(Boolean).sort().at(-1) ?? null;
      out.push({
        id: root.id, kind: 'prompt', origin: ORIGIN_LABEL[root.origin] ?? root.origin, versions: list.length, latest: latest.id, latestAt: latest.created_at,
        passRate: rated?.pass_rate ?? null, passRateVersion: rated?.id ?? null, lastRunAt: lastRun, runs: runIds.size,
        verification: byId.get(latest.id)?.verification ?? root.verification ?? null,
      });
    });
    for (const t of targets.data ?? []) {
      if (t.id === 'own' || (!TEST_MODE && isTestId(t.id))) continue;
      const vs = (versions.data ?? []).filter((v) => v.target_id === t.id);
      const rs = (runs.data ?? []).filter((r) => r.config?.target_id === t.id);
      const latest = vs.length ? newest(vs) : null;
      out.push({
        id: t.id, kind: 'url', origin: 'URL', versions: vs.length, latest: latest?.id ?? t.id, latestAt: latest?.created_at ?? null, passRate: null, passRateVersion: null,
        lastRunAt: rs.map((r) => r.started_at).sort().at(-1) ?? null, runs: rs.length, verification: null, endpoint: t.base_url,
      });
    }
    return out.sort((a, b) => (b.latestAt ?? '').localeCompare(a.latestAt ?? ''));
  }, [roots, lineages, runs.data, agents.data, targets.data, versions.data]);

  const totalVersions = families.reduce((n, f) => n + f.versions, 0);
  return { families, totalAgents: families.length, totalVersions, loading, error, refetch: () => { void agents.refetch(); lineages.forEach((l) => void l.refetch()); } };
}
