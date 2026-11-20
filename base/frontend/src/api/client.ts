/** Thin fetch wrapper. The browser only ever calls same-origin `/api/...` (nginx / vite proxy strip the prefix). */
import { isSafePath } from '../lib/ids';
import { demoGet } from '../features/demo/bundle';
import { demoReadOnlyError, isDemo } from '../features/demo/store';

export const API_BASE = '/api';

export class ApiError extends Error {
  status: number;
  code: string;
  constructor(status: number, code: string, message: string) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.code = code;
  }
  get notFound() {
    return this.status === 404;
  }
}

async function parseError(res: Response): Promise<ApiError> {
  let code = `HTTP_${res.status}`;
  let message = res.statusText || `Request failed (${res.status})`;
  try {
    const body = await res.json();
    if (body?.error && typeof body.error === 'object') {
      code = body.error.code ?? code;
      message = body.error.message ?? message;
    } else if (typeof body?.detail === 'string') {
      // FastAPI default (unknown route): {"detail":"Not Found"}
      message = body.detail;
      if (res.status === 404) code = 'NOT_FOUND';
    } else if (Array.isArray(body?.detail)) {
      message = body.detail.map((d: { msg?: string }) => d.msg).join('; ');
      code = 'VALIDATION_ERROR';
    }
  } catch {
    /* non-JSON body */
  }
  return new ApiError(res.status, code, message);
}

type Query = Record<string, string | number | boolean | undefined | null>;

export function qs(q?: Query): string {
  if (!q) return '';
  const p = new URLSearchParams();
  for (const [k, v] of Object.entries(q)) if (v !== undefined && v !== null && v !== '') p.set(k, String(v));
  const s = p.toString();
  return s ? `?${s}` : '';
}

export async function api<T>(path: string, init?: RequestInit & { query?: Query; json?: unknown }): Promise<T> {
  const { query, json, ...rest } = init ?? {};
  // ids from the URL / localStorage are interpolated into paths by the hooks: refuse anything that is not a plain path
  if (!isSafePath(path)) throw new ApiError(0, 'BAD_PATH', 'Refused a request with an invalid id in its path');
  if (isDemo()) {
    // demo mode: GETs come from the recorded bundle, everything else is refused; no request ever reaches the live API
    if ((rest.method ?? 'GET').toUpperCase() !== 'GET') throw demoReadOnlyError();
    return demoGet<T>(path, new URLSearchParams(qs(query).slice(1)));
  }
  const headers = new Headers(rest.headers);
  let body = rest.body;
  if (json !== undefined) {
    headers.set('Content-Type', 'application/json');
    body = JSON.stringify(json);
  }
  let res: Response;
  try {
    res = await fetch(`${API_BASE}${path}${qs(query)}`, { ...rest, headers, body });
  } catch (e) {
    throw new ApiError(0, 'NETWORK', e instanceof Error ? e.message : 'Network error');
  }
  if (!res.ok) throw await parseError(res);
  if (res.status === 204) return undefined as T;
  const text = await res.text();
  return (text ? JSON.parse(text) : undefined) as T;
}

export const get = <T>(path: string, query?: Query, signal?: AbortSignal) => api<T>(path, { method: 'GET', query, signal });
export const post = <T>(path: string, json?: unknown) => api<T>(path, { method: 'POST', json: json ?? {} });
export const patch = <T>(path: string, json?: unknown) => api<T>(path, { method: 'PATCH', json: json ?? {} });

/** GET that turns a 404 into `fallback` (endpoints another team is still building, or "no data yet"). */
export async function getOr<T>(path: string, fallback: T, query?: Query): Promise<T> {
  try {
    return await get<T>(path, query);
  } catch (e) {
    if (e instanceof ApiError && (e.status === 404 || e.status === 405)) return fallback;
    throw e;
  }
}
