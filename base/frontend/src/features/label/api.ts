/** Label page data layer. Payload shapes mirror base/src/agentbase/arena/api/routes_labels.py exactly. */
import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { ApiError, get, post } from '../../api/client';
import { useJudgeConfig } from '../../api/hooks';
import { severityOf } from '../../lib/rules';

export type Progress = Record<string, { done: number; total: number }>;
export interface Agreement { n_shared: number; n_shared_complete: number; complete: boolean; fleiss_kappa_passed: number | null; pairwise_cohen: Record<string, number>; mean_abs_quality_diff: number | null }
export interface QueueTurn { index: number; role: string; text: string }
export interface QueueItem { conversation_id: string; language: string; turns: QueueTurn[] }
export interface Queue { remaining: number; next: QueueItem | null }
export interface LabelBody { conversation_id: string; labeller: string; quality: number; failure_tags: string[] }
export interface CalReport { judge_config_hash: string; split: string; n: number; kappa_binary: number; kappa_ci_low: number; kappa_ci_high: number; kappa_weighted: number | null; confusion: Record<string, number>; per_language: Record<string, Record<string, unknown>>; n_needs_review: number; forced: boolean }
export type SplitCounts = Record<string, number>;

const RANK: Record<string, number> = { low: 1, medium: 2, high: 3, critical: 4 };
export function derive(tags: string[]): { passed: boolean; severity: string | null } {
  let top: string | null = null;
  for (const t of tags) { const s = severityOf(t); if (s && (RANK[s] ?? 0) > (RANK[top ?? ''] ?? 0)) top = s; }
  return { passed: !tags.some((t) => (RANK[severityOf(t) ?? ''] ?? 0) >= 2), severity: top };
}

export const errText = (e: unknown) => (e instanceof ApiError ? `${e.message} (${e.code})` : e instanceof Error ? e.message : 'Request failed');

export const useProgress = () => useQuery({ queryKey: ['labels', 'progress'], queryFn: () => get<Progress>('/labels/progress'), refetchInterval: 15_000 });
export const useAgreement = () => useQuery({ queryKey: ['labels', 'agreement'], queryFn: () => get<Agreement>('/labels/agreement'), refetchInterval: 20_000 });
export const useQueue = (labeller: string) => useQuery({ queryKey: ['labels', 'queue', labeller], queryFn: () => get<Queue>('/labels/queue', { labeller }), enabled: !!labeller, staleTime: 0 });

export function useSaveLabel() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (b: LabelBody) => post<{ ok: boolean }>('/labels', b),
    onSuccess: () => { void qc.invalidateQueries({ queryKey: ['labels', 'progress'] }); void qc.invalidateQueries({ queryKey: ['labels', 'agreement'] }); void qc.invalidateQueries({ queryKey: ['labels', 'queue'] }); },
  });
}
export function useAssign() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (b: { labellers: string[]; n_shared: number; force?: boolean }) => post<{ n_shared: number; by_labeller: Record<string, number> }>('/labels/assign', b),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ['labels'] }),
  });
}
export const useAssignSplits = () => useMutation({ mutationFn: () => post<SplitCounts>('/labels/splits', {}) });

/**
 * Holdout calibration status without console noise. GET /calibration answers 404 until a holdout run exists, and the browser logs
 * every failed fetch as a console error. So it is only fetched (a) when GET /judge/config already says "calibrated" (then a report exists)
 * or (b) after the user presses "Check status" (the panels offer it). While neither holds, the status is derived from /judge/config alone.
 */
export function useCalibrationStatus() {
  const judge = useJudgeConfig();
  const [asked, setAsked] = useState(false);
  const enabled = judge.data?.calibrated === true || asked;
  const q = useQuery({
    queryKey: ['calibration', 'status'],
    enabled,
    queryFn: async (): Promise<{ report: CalReport | null; reason: string | null }> => {
      try {
        const body = await get<CalReport & { status?: string; reason?: string }>('/calibration');
        // tolerate a server that answers 200 {status: "none"} instead of 404
        return body && typeof body.kappa_binary === 'number' ? { report: body, reason: null } : { report: null, reason: body?.reason ?? 'no holdout calibration run exists yet' };
      } catch (e) { if (e instanceof ApiError && e.status === 404) return { report: null, reason: e.message }; throw e; }
    },
  });
  return {
    report: q.data?.report ?? null, reason: q.data?.reason ?? null, isLoading: q.isLoading, error: q.error, refetch: q.refetch,
    /** true once the report endpoint has been asked (on load because the judge is calibrated, or by the user) */
    checked: q.data !== undefined, canCheck: !enabled && q.data === undefined, check: () => setAsked(true), judge: judge.data,
  };
}
export function useRunCalibration() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => post<CalReport>('/calibration/run', { split: 'holdout', force: false }),
    onSuccess: (r) => { qc.setQueryData(['calibration', 'status'], { report: r, reason: null }); void qc.invalidateQueries({ queryKey: ['judge'] }); void qc.invalidateQueries({ queryKey: ['readiness'] }); },
  });
}

export function store(key: string, v?: string): string {
  try { if (v !== undefined) window.localStorage.setItem(key, v); return window.localStorage.getItem(key) ?? ''; } catch { return v ?? ''; }
}
