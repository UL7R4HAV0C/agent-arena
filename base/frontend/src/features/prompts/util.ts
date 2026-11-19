import type { AgentListItem, VersionRow } from '../../api/types';
import type { Tone } from '../../components/ui';

export interface VNode { id: string; parentId: string | null; origin: string; status: string; words: number | null; createdAt: string | null; inAgents: boolean }
export interface Placed extends VNode { depth: number; row: number }

export const STATUS_TONE = (s: string): Tone => (s === 'promoted' ? 'good' : s === 'rejected' ? 'flagged' : s === 'candidate' ? 'amber' : 'neutral');
export const ORIGIN_TONE = (o: string): Tone => (o === 'patcher' ? 'accent' : o === 'baseline' ? 'good' : 'neutral');

/** Merge GET /agents (words, has prompt) with GET /versions (parent edges for versions with no prompt folder). Agents win on conflict. */
export function mergeVersions(agents: AgentListItem[], versions: VersionRow[]): VNode[] {
  const map = new Map<string, VNode>();
  for (const v of versions) map.set(v.id, { id: v.id, parentId: v.parent_id, origin: v.origin, status: v.status, words: null, createdAt: v.created_at, inAgents: false });
  for (const a of agents) map.set(a.id, { id: a.id, parentId: a.parent_id, origin: a.origin, status: a.status, words: a.words, createdAt: a.created_at, inAgents: true });
  return [...map.values()].sort((a, b) => (a.createdAt ?? '').localeCompare(b.createdAt ?? ''));
}

/** Tidy tree layout: x by depth, y by leaf order (parents centred on their children). */
export function layoutTree(nodes: VNode[]): { placed: Placed[]; rows: number; depth: number } {
  const ids = new Set(nodes.map((n) => n.id));
  const kids = new Map<string, VNode[]>();
  const roots: VNode[] = [];
  for (const n of nodes) {
    if (n.parentId && ids.has(n.parentId)) kids.set(n.parentId, [...(kids.get(n.parentId) ?? []), n]);
    else roots.push(n);
  }
  const placed: Placed[] = [];
  let row = 0, maxDepth = 0;
  const walk = (n: VNode, depth: number): number => {
    maxDepth = Math.max(maxDepth, depth);
    const ch = kids.get(n.id) ?? [];
    let y: number;
    if (!ch.length) y = row++;
    else { const ys = ch.map((c) => walk(c, depth + 1)); y = (ys[0] + ys[ys.length - 1]) / 2; }
    placed.push({ ...n, depth, row: y });
    return y;
  };
  roots.forEach((r) => walk(r, 0));
  return { placed, rows: row, depth: maxDepth };
}

export const TEMPLATE_VAR = /(\{\{\s*[\w.]+\s*\}\})/g;

export const agentIdFromPrompt = (name: string) => (name.startsWith('arena.agent.') ? name.slice('arena.agent.'.length) : null);
export const personaIdFromPrompt = (name: string) => /^arena\.personas\.(?:standalone\.)?(P\d+)/.exec(name)?.[1] ?? null;
