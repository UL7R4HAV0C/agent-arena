/** Watches run status (the shared run channel for the active run + GET /runs for the rest) and the kill switch.
 *  Raises a toast, a document-title badge and, only if the user opted in, a browser notification. Never fires on first sight of a status
 *  (page load) and never while a replay is wanted. */
import { useEffect, useRef } from 'react';
import { useNavigate } from 'react-router-dom';
import { useAdminStatus, useRuns } from '../../api/hooks';
import { useRun } from '../../api/runStore';
import { useActiveRunId } from '../../state/activeRun';
import { useReplayFrame } from '../replay/store';
import { useToast } from '../../components/ui';
import { desktopNotify } from './store';
import type { RunStatus } from '../../api/types';

const BAD: RunStatus[] = ['failed', 'killed', 'interrupted'];

function useTitleBadge(count: number) {
  useEffect(() => {
    const el = document.querySelector('title');
    if (!el) return;
    const strip = (t: string) => t.replace(/^\(\d+\) /, '');
    const apply = () => {
      const want = count > 0 ? `(${count}) ${strip(document.title)}` : strip(document.title);
      if (document.title !== want) document.title = want;
    };
    apply();
    const mo = new MutationObserver(apply);
    mo.observe(el, { childList: true, characterData: true, subtree: true });
    return () => { mo.disconnect(); document.title = strip(document.title); };
  }, [count]);
}

export function Notifier() {
  const nav = useNavigate();
  const { toast } = useToast();
  const { runId } = useActiveRunId();
  const runs = useRuns();
  const active = useRun(runId, { sse: false });
  const admin = useAdminStatus();
  const replay = useReplayFrame();
  const seen = useRef(new Map<string, string>());
  const killed = useRef<boolean | null>(null);
  const wanted = replay.wanted;

  const statuses = new Map<string, { status: RunStatus; version: string }>();
  for (const r of runs.data ?? []) statuses.set(r.id, { status: r.status, version: r.current_version ?? r.start_version });
  if (active.runId && active.realRun) statuses.set(active.runId, { status: active.realRun.status, version: active.realRun.current_version });

  const waiting = [...statuses.values()].filter((s) => s.status === 'awaiting_decision').length;
  useTitleBadge(wanted ? 0 : waiting);

  const sig = [...statuses].map(([id, s]) => `${id}:${s.status}`).join('|');
  useEffect(() => {
    for (const [id, s] of statuses) {
      const prev = seen.current.get(id);
      seen.current.set(id, s.status);
      if (prev === undefined || prev === s.status || wanted) continue;
      const short = id.slice(0, 8);
      if (s.status === 'awaiting_decision') {
        const msg = `Run ${short} needs your decision`;
        toast(msg, { ms: 9000, action: { label: 'Review', onClick: () => nav('/decision') } });
        desktopNotify('Agent Arena: decision needed', `${msg} (${s.version}).`, `dec-${id}`);
      } else if (s.status === 'completed') {
        toast(`Run ${short} finished`, { ms: 8000, action: { label: 'Result', onClick: () => nav('/result') } });
        desktopNotify('Agent Arena: run finished', `Run ${short} (${s.version}) completed.`, `end-${id}`);
      } else if (BAD.includes(s.status)) {
        toast(`Run ${short} ${s.status}`, { tone: 'bad', ms: 10000, action: { label: 'Open', onClick: () => nav('/live') } });
        desktopNotify(`Agent Arena: run ${s.status}`, `Run ${short} (${s.version}) ${s.status}.`, `end-${id}`);
      }
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sig, wanted]);

  const k = admin.data?.killed;
  useEffect(() => {
    if (typeof k !== 'boolean') return;
    const prev = killed.current;
    killed.current = k;
    if (prev === null || prev === k || wanted) return;
    toast(k ? 'Kill switch engaged: all LLM calls halted' : 'Kill switch disarmed: LLM calls enabled', { tone: k ? 'bad' : 'info', ms: 9000, action: { label: 'Settings', onClick: () => nav('/settings') } });
    desktopNotify('Agent Arena: kill switch', k ? 'Engaged. All LLM calls are halted.' : 'Disarmed. LLM calls are enabled.', 'kill');
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [k, wanted]);

  return null;
}
