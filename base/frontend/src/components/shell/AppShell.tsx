import { useEffect, useState } from 'react';
import { Link, Outlet, useLocation, useNavigate } from 'react-router-dom';
import { GitCompare, Menu, OctagonX, Pause, Play, Square, TriangleAlert, WifiOff } from 'lucide-react';
import { useActiveRunId } from '../../state/activeRun';
import { useRun } from '../../api/runStore';
import { useAdminStatus, usePauseRun, useResumeRun, useStopRun, useUnkill } from '../../api/hooks';
import { TERMINAL_RUN_STATUSES, type Run } from '../../api/types';
import { Banner, Button, Chip, ConfirmModal, useToast } from '../ui';
import { Sidebar, useSidebar } from './Sidebar';
import { NAV } from '../../routes';
import { STATUS_LABEL, STATUS_TONE, tickerText } from './status';
import { ApiError } from '../../api/client';
import { ReplayBar } from '../../features/replay/ReplayBar';
import { callSplit, ARENA_CAP_TIP } from '../../lib/calls';
import { cn } from '../../lib/cn';
import { num } from '../../lib/format';
import { clock } from '../../features/live/useNow';
import { DemoBar } from '../../features/demo/DemoBar';
import { isDemo } from '../../features/demo/store';
import { GlobalUiProvider, HeaderTools } from '../../features/palette/GlobalUi';
import { bindReplayRun, syncReplayUrl, useReplayFrame } from '../../features/replay/store';

function KillIndicator() {
  const s = useAdminStatus();
  if (s.error) {
    const off = !(s.error instanceof ApiError) || s.error.status === 0 || s.error.status >= 500;
    return <Chip tone="amber" icon={<WifiOff size={12} />} className="shrink-0" >{off ? 'API offline' : 'status n/a'}</Chip>;
  }
  if (!s.data) return null;
  if (isDemo()) return <Chip tone="accent" dot className="shrink-0 max-[1100px]:hidden" title="Recorded data, no LLM is called">Recorded run</Chip>;
  const fake = s.data.llm_mode === 'fake';
  return s.data.killed
    ? <Link to="/settings" className="shrink-0 no-underline" aria-label="Kill switch engaged: open settings"><Chip tone="crit" icon={<OctagonX size={12} />}>KILL ON</Chip></Link>
    : <Link to="/settings" className="shrink-0 no-underline" aria-label="Kill switch off: LLM calls enabled"><Chip tone="neutral" dot className="max-[1100px]:hidden" title={fake ? 'ARENA_LLM_MODE=fake: scripted answers, no API keys used' : 'Real provider calls'}>{fake ? <span className="text-amber">LLM fake (no keys)</span> : <span className="text-good">LLM live</span>}</Chip></Link>;
}

/** Run total (all activities) next to the arena-only cap. Red only when the arena count itself is above the cap. */
function CallsChip({ run, replayingEvents }: { run: Run; replayingEvents: number | null }) {
  if (replayingEvents != null) return <span className="whitespace-nowrap font-mono text-[11.5px] text-ink-soft">{replayingEvents} recorded events</span>;
  const c = callSplit(run);
  return (
    <span className="whitespace-nowrap font-mono text-[11.5px] text-ink-soft" title={ARENA_CAP_TIP}>
      <b className="font-semibold text-ink">{num(c.total)}</b> calls
      {c.arena != null && <> · arena <b className={cn('font-semibold', c.over ? 'text-flagged' : 'text-ink')}>{num(c.arena)}</b>{c.cap ? `/${num(c.cap)}` : ''}</>}
    </span>
  );
}

export function AppShell() {
  const { runId, selected, select } = useActiveRunId();
  const r = useRun(runId, { replay: true });
  const replay = useReplayFrame();
  const loc = useLocation();
  const status = useAdminStatus();
  const nav = useNavigate();
  const { toast } = useToast();
  const pause = usePauseRun(), resume = useResumeRun(), stop = useStopRun(), unkill = useUnkill();
  const run = r.run;
  const [askStop, setAskStop] = useState(false);
  const sb = useSidebar();
  const pageTitle = NAV.find((n) => loc.pathname.startsWith(n.path))?.label ?? 'Agent Arena';

  // every route gets its own tab title (the Report sets its own, with the run id)
  useEffect(() => {
    if (loc.pathname.startsWith('/report')) return;
    const item = NAV.find((n) => loc.pathname.startsWith(n.path));
    document.title = item ? `${item.label} · Agent Arena` : 'Agent Arena';
  }, [loc.pathname]);

  // a stale stored id (db wiped, unknown id) must not stick forever
  useEffect(() => { if (r.notFound && selected) select(null); }, [r.notFound, selected, select]);

  // a replay follows the active run (also when it was opened from a link) and keeps its URL in step with the page
  useEffect(() => { bindReplayRun(runId); }, [runId, replay.wanted]);
  useEffect(() => { if (replay.wanted) syncReplayUrl(); }, [loc.pathname, replay.wanted]);

  // never any run controls while replaying: the run is finished and the replay is display only
  const live = !!run && !TERMINAL_RUN_STATUSES.includes(run.status) && !r.replaying;
  const killed = status.data?.killed === true;
  const decision = r.pendingDecision;
  const act = <T,>(p: Promise<T>) => p.then(() => r.refresh()).catch((e: unknown) => toast(e instanceof Error ? e.message : 'Action failed', { tone: 'bad' }));

  return (
    <GlobalUiProvider>
      <a href="#main-content" className="absolute -left-[999px] top-2 z-[100] rounded-lg bg-accent px-3.5 py-2 text-white focus:left-2">Skip to content</a>
      <div aria-hidden className="pointer-events-none fixed inset-0 -z-10 overflow-hidden"><div className="ambient-blob absolute -right-[18vw] -top-[20vw] h-[46vw] w-[46vw] rounded-full blur-[70px]" style={{ background: 'radial-gradient(circle, rgba(0,113,227,0.08), transparent 70%)' }} /></div>

      <div className="flex min-h-screen items-start">
      <Sidebar collapsed={sb.collapsed} narrow={sb.narrow} drawer={sb.drawer} onToggle={sb.toggle} onClose={sb.closeDrawer} dotFor={decision ? '/decision' : undefined} />
      <div className="min-w-0 flex-1">
      <header className="sticky top-0 z-[12] flex h-16 items-center gap-4 border-b border-line bg-surface px-7 min-[1280px]:px-12 max-[900px]:gap-3 max-[900px]:px-3.5">
        {sb.narrow && <button type="button" onClick={sb.toggle} aria-label="Open navigation" aria-expanded={sb.drawer} aria-keyshortcuts="Control+B Meta+B" className="flex h-9 w-9 shrink-0 cursor-pointer items-center justify-center rounded-full border border-line bg-surface-2 text-ink-soft transition hover:text-ink active:scale-[0.96]"><Menu size={17} aria-hidden /></button>}
        <div className="min-w-0 flex-1 truncate font-display text-[17px] font-bold tracking-tight" aria-hidden>{pageTitle}</div>
        <KillIndicator />
        <HeaderTools />
        <button type="button" onClick={() => nav(run ? '/live' : '/new')} aria-label="Agent under test and active run"
          className="flex max-w-[260px] shrink-0 cursor-pointer items-center gap-2 overflow-hidden whitespace-nowrap rounded-full border border-line bg-surface-2 py-1.5 pl-1.5 pr-3 text-[13px] font-semibold text-ink transition hover:border-ink/20 hover:shadow-[0_3px_10px_-4px_var(--shadow-2)] active:scale-[0.97]">
          <span aria-hidden className="flex h-[22px] w-[22px] shrink-0 items-center justify-center rounded-full bg-accent font-display text-[11px] font-bold text-white">{(run?.current_version ?? run?.start_version ?? 'A').charAt(0).toUpperCase()}</span>
          <span className="truncate max-[900px]:hidden">{run ? `${run.current_version} · ${STATUS_LABEL[run.status].toLowerCase()}` : 'No run yet'}</span>
        </button>
      </header>

      <div className="sticky top-16 z-[11]">
        <DemoBar />
        <ReplayBar />
        {run && (
          <div className="flex min-h-[46px] flex-wrap items-center gap-3.5 border-b border-line bg-surface px-7 py-2 text-[12.5px] min-[1280px]:px-12 max-[900px]:px-3.5">
            <Chip tone={STATUS_TONE[run.status]} dot live={run.status === 'running'}>{STATUS_LABEL[run.status]}</Chip>
            <span className="whitespace-nowrap font-mono text-[11.5px] text-ink-soft"><b className="text-ink">{run.start_version}</b>{run.current_version !== run.start_version && ` → ${run.current_version}`} · round {Math.max(1, run.current_round)}/{run.config?.rounds ?? '?'}</span>
            <span className="min-w-0 flex-1 truncate text-ink-soft" title={tickerText(run, r.events)}>{tickerText(run, r.events)}</span>
            <CallsChip run={run} replayingEvents={r.replaying ? r.events.length : null} />
            {live && (
              <>
                {run.status === 'paused'
                  ? <Button size="sm" icon={<Play size={14} />} loading={resume.isPending} onClick={() => act(resume.mutateAsync(run.id))}>Resume</Button>
                  : <Button size="sm" icon={<Pause size={14} />} loading={pause.isPending} disabled={run.status === 'awaiting_decision'} onClick={() => act(pause.mutateAsync(run.id))} title="Takes effect at the next stage boundary">Pause</Button>}
                <Button size="sm" variant="danger" icon={<Square size={13} />} loading={stop.isPending} onClick={() => setAskStop(true)}>Stop</Button>
              </>
            )}
          </div>
        )}
        {killed && (
          <Banner tone="bad" icon={<OctagonX size={16} />} actions={<Button size="sm" loading={unkill.isPending} onClick={() => act(unkill.mutateAsync())}>Disarm and resume</Button>}>
            <b>Kill switch engaged.</b> All LLM calls are halted. No further spend until you disarm it.
          </Banner>
        )}
        {decision && loc.pathname !== '/decision' && !(decision.kind === 'next_cycle' && loc.pathname === '/result') && (
          <Banner tone="warn" icon={<GitCompare size={16} />} actions={r.replaying ? undefined : <Button size="sm" variant="primary" onClick={() => nav('/decision')}>{decision.kind === 'baseline_low' ? 'Review baseline' : decision.kind === 'next_cycle' ? 'Choose next step' : 'Review diff'}</Button>}>
            {decision.kind === 'baseline_low'
              ? <><b>Baseline pass rate is low.</b> {r.replaying ? 'In the recording the run waited here for a decision.' : `The run is waiting for you to continue or stop (since ${clock(decision.created_at)}).`}</>
              : decision.kind === 'next_cycle'
              ? <><b>The gate did not pass.</b> {r.replaying ? 'In the recording the run waited here for a decision.' : `The run is waiting for you to run the next cycle or stop (since ${clock(decision.created_at)}).`}</>
              : <><b>Prompt updated{decision.patch_version ? `: ${decision.patch_version} proposed` : ''}.</b> {r.replaying ? 'In the recording the run waited here; the recorded decision is applied automatically.' : `The run is waiting for your decision (since ${clock(decision.created_at)}).`}</>}
          </Banner>
        )}
        {r.error && !r.notFound && runId && <Banner tone="warn" icon={<TriangleAlert size={16} />}>Cannot reach run {runId.slice(0, 8)}: {r.error.message}. Retrying.</Banner>}
      </div>

      {run && (
        <ConfirmModal open={askStop} onClose={() => setAskStop(false)} title="Stop this run?" confirmLabel="Stop run" cancelLabel="Keep running" danger loading={stop.isPending}
          onConfirm={() => void act(stop.mutateAsync(run.id)).then(() => setAskStop(false))}>
          The run ends at its current point. Findings and versions created so far are kept, but no further rounds will start. A stopped run cannot be resumed.
        </ConfirmModal>
      )}
      <main id="main-content" className="relative mx-auto w-full max-w-[1600px] px-8 pb-[90px] min-[1280px]:px-12 pt-11 max-[900px]:px-4 max-[900px]:pb-[70px] max-[900px]:pt-7"><Outlet /></main>
      </div>
      </div>
    </GlobalUiProvider>
  );
}
