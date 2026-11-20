/** Serves GET requests from the recorded bundle (public/demo/bundle.json) in demo mode. Format: see scripts/export_demo_bundle.py.
 *  Keys are `path` or `path?query` with the query sorted by name; a miss is a 404, exactly like an unknown route on the live API. */
import { ApiError } from '../../api/client';

interface Bundle { meta: { default_run: string }; routes: Record<string, unknown> }
let loading: Promise<Bundle> | null = null;

function load(): Promise<Bundle> {
  loading ??= fetch(`${import.meta.env.BASE_URL}demo/bundle.json`).then((r) => {
    if (!r.ok) throw new ApiError(r.status, 'DEMO_BUNDLE', 'The demo bundle is missing (public/demo/bundle.json)');
    return r.json() as Promise<Bundle>;
  });
  loading.catch(() => { loading = null; });
  return loading;
}

const key = (path: string, q: URLSearchParams) => {
  const items = [...q.entries()].filter(([, v]) => v !== '').sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0));
  return items.length ? `${path}?${new URLSearchParams(items).toString()}` : path;
};
const miss = (k: string) => new ApiError(404, 'NOT_FOUND', `Not in the demo recording: ${k}`);

export async function demoGet<T>(path: string, query?: URLSearchParams): Promise<T> {
  const b = await load();
  const q = query ?? new URLSearchParams();
  const R = b.routes;
  const k = key(path, q);
  const m = /^(\/runs\/[0-9a-f-]+)\/events$/.exec(path);
  if (m && R[path]) {
    // the recorded events are one list; serve the cursor page the client asks for
    const all = (R[path] as { events: { id: number }[] }).events;
    const after = Number(q.get('after') ?? 0), limit = Number(q.get('limit') ?? 500);
    const events = all.filter((e) => e.id > after).slice(0, limit);
    return { events, last_id: events.length ? events[events.length - 1].id : Math.max(after, all.at(-1)?.id ?? 0) } as T;
  }
  if (path === '/conversations' && R[k] === undefined && q.get('campaign_id')) {
    // the recording holds each campaign's full list; narrow it by the optional filters the UI adds
    const full = R[`/conversations?campaign_id=${q.get('campaign_id')}&limit=200`] as { items: { kind?: string }[]; total?: number } | undefined;
    if (full) {
      const kind = q.get('kind');
      const items = kind ? full.items.filter((c) => c.kind === kind) : full.items;
      return { ...full, items, total: items.length } as T;
    }
  }
  let hit = R[k] ?? (q.size ? R[path] : undefined);
  if (hit === undefined) throw miss(k);
  if ((path === '/healthz' || path === '/admin/status') && hit && typeof hit === 'object') hit = { ...hit, llm_mode: 'recorded', killed: false };
  return hit as T;
}
