import { useRef } from 'react';
import { Link2, Pause, Play, RotateCcw, X } from 'lucide-react';
import { Button, Chip, IconButton, useToast } from '../../components/ui';
import { stageLabel } from '../live/timeline';
import { axisDur, mmss, realToAxis, speedFactor, SPEEDS, STAGE_COLOR, type ReplayData, type SpeedKey } from './model';
import { restartReplay, seekAxis, seekFrac, setReplayCompress, setReplaySpeed, stopReplay, syncReplayUrl, togglePlaying, useReplayClock, useReplayFrame } from './store';

const pctOf = (x: number, D: number) => (D > 0 ? Math.min(100, Math.max(0, (x / D) * 100)) : 0);

function Scrubber({ data, compress, pos, D, label }: { data: ReplayData; compress: boolean; pos: number; D: number; label: string }) {
  const ref = useRef<HTMLDivElement>(null);
  const at = (clientX: number) => { const r = ref.current?.getBoundingClientRect(); if (r && r.width > 0) seekFrac((clientX - r.left) / r.width); };
  const frac = pctOf(pos, D);
  const segs = data.segments.filter((s) => s.stage !== 'agent').map((s) => {
    const a = realToAxis(data, s.start, compress), b = realToAxis(data, s.end, compress);
    return { s, left: pctOf(a, D), width: Math.max(pctOf(b - a, D), 0.6) };
  });
  const layer = (faded: boolean) => segs.map(({ s, left, width }) => (
    <span key={s.key} aria-hidden className="absolute inset-y-0 min-w-[3px]" style={{ left: `${left}%`, width: `${width}%`, background: STAGE_COLOR[s.stage] ?? '#888', opacity: faded ? 0.3 : 1 }} />
  ));
  const step = Math.max(1, D / 50);
  return (
    <div ref={ref} role="slider" tabIndex={0} aria-label="Replay position" aria-valuemin={0} aria-valuemax={Math.round(D)} aria-valuenow={Math.round(pos)} aria-valuetext={label}
      className="relative h-[24px] w-full cursor-pointer touch-none select-none rounded-md focus-visible:outline focus-visible:outline-2 focus-visible:outline-accent"
      onPointerDown={(e) => { e.currentTarget.setPointerCapture(e.pointerId); at(e.clientX); }}
      onPointerMove={(e) => { if (e.buttons) at(e.clientX); }}
      onKeyDown={(e) => {
        const k = e.key;
        if (k === 'ArrowRight' || k === 'ArrowUp') seekAxis(pos + step);
        else if (k === 'ArrowLeft' || k === 'ArrowDown') seekAxis(pos - step);
        else if (k === 'PageUp') seekAxis(pos + D / 10);
        else if (k === 'PageDown') seekAxis(pos - D / 10);
        else if (k === 'Home') seekAxis(0);
        else if (k === 'End') seekAxis(D);
        else if (k === ' ' || k === 'Enter') togglePlaying();
        else return;
        e.preventDefault();
      }}>
      <div className="absolute inset-x-0 top-[10px] h-[8px] overflow-hidden rounded-full bg-line">
        {layer(true)}
        <div className="absolute inset-0" style={{ clipPath: `inset(0 ${100 - frac}% 0 0)` }}>{layer(false)}</div>
      </div>
      {data.markers.filter((m) => m.kind === 'decision_needed' || m.kind === 'decision_made').map((m, i) => (
        <span key={i} title={m.label} className="absolute top-[1px] h-[9px] w-[9px] -translate-x-1/2 rotate-45 border border-ink"
          style={{ left: `${pctOf(realToAxis(data, m.off, compress), D)}%`, background: m.kind === 'decision_needed' ? 'var(--amber)' : 'var(--good)' }} />
      ))}
      <span aria-hidden className="absolute top-[5px] h-[18px] w-[3px] -translate-x-1/2 rounded bg-ink shadow-[0_0_0_2px_var(--surface)]" style={{ left: `${frac}%` }} />
    </div>
  );
}

/** Persistent strip under the header while a replay is on: it can never be mistaken for a live run. */
export function ReplayBar() {
  const f = useReplayFrame();
  const c = useReplayClock();
  const { toast } = useToast();
  if (!f.wanted) return null;
  const short = f.runId ? f.runId.slice(0, 8) : '';
  const shell = 'flex flex-wrap items-center gap-x-3.5 gap-y-1.5 border-b border-line bg-[color-mix(in_srgb,var(--amber)_11%,var(--surface))] px-7 py-2 text-[12.5px] max-[900px]:px-3.5';
  const exit = <Button size="sm" variant="ghost" icon={<X size={14} />} onClick={stopReplay} aria-label="Exit replay">Exit</Button>;

  if (f.status !== 'ready' || !f.data) {
    const msg = f.status === 'loading' || f.status === 'idle' ? `Loading the recording of run ${short || '...'}`
      : f.status === 'empty' ? `Run ${short} recorded no events, so there is nothing to replay.`
      : f.status === 'unsupported' ? (f.error ?? 'This run is still in progress, so there is no finished recording to replay yet.')
      : `Could not load the recording of run ${short}: ${f.error ?? 'unknown error'}`;
    return (
      <div role="status" data-testid="replay-bar" data-state={f.status} className={shell}>
        <Chip tone="amber" icon={<Play size={11} />}>REPLAY{short ? ` · run ${short}` : ''}</Chip>
        <span className="min-w-0 flex-1 text-ink-soft">{msg}</span>
        {exit}
      </div>
    );
  }

  const d = f.data;
  const D = axisDur(d, f.compress);
  const factor = speedFactor(d, f.speedKey, f.compress);
  const pos = realToAxis(d, c.tReal, f.compress);
  const clockLabel = `${mmss(pos / factor)}/${mmss(D / factor)}`;
  const last = f.events[f.events.length - 1];
  const where = last?.stage && last.stage !== 'agent' ? stageLabel(last.stage) : last?.kind === 'run_end' ? 'Run ended' : last?.kind === 'run_started' ? 'Run started' : '';
  const recorded = new Date(d.t0).toLocaleString('en-GB', { day: 'numeric', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit' });
  const copy = () => {
    syncReplayUrl();
    const url = window.location.href;
    (navigator.clipboard?.writeText(url) ?? Promise.reject(new Error('no clipboard'))).then(() => toast('Replay link copied')).catch(() => toast(url));
  };
  return (
    <div data-testid="replay-bar" data-state="ready" data-playing={f.playing} data-pos={pos.toFixed(2)} data-dur={D.toFixed(2)} data-events={f.n} className={shell}>
      <Chip tone="amber" icon={<Play size={11} />} title="You are watching a recording of a finished run. Nothing here is live and nothing is sent to the agent.">
        <span data-testid="replay-chip">REPLAY · run {short} · {clockLabel}</span>
      </Chip>
      <div className="flex items-center gap-1.5">
        <IconButton label={f.playing ? 'Pause replay' : f.complete ? 'Replay again' : 'Play replay'} onClick={togglePlaying}>{f.playing ? <Pause size={15} /> : <Play size={15} />}</IconButton>
        <IconButton label="Restart replay" onClick={restartReplay}><RotateCcw size={14} /></IconButton>
      </div>
      <div className="flex min-w-[200px] flex-1 flex-col gap-0.5">
        <Scrubber data={d} compress={f.compress} pos={pos} D={D} label={`${clockLabel}${where ? `, ${where}` : ''}`} />
        <div className="flex flex-wrap items-center justify-between gap-x-3 font-mono text-[10.5px] text-ink-faint">
          <span>recorded {recorded} · {f.n}/{d.events.length} events · run time {mmss(c.tReal)} of {mmss(d.durReal)}</span>
          <span className="text-ink-soft">{where}</span>
        </div>
      </div>
      <select aria-label="Replay speed" value={f.speedKey} onChange={(e) => setReplaySpeed(e.target.value as SpeedKey)}
        className="h-8 cursor-pointer rounded-lg border border-line bg-surface px-2 text-[12.5px] font-semibold text-ink">
        {SPEEDS.map((x) => <option key={x.key} value={x.key}>{x.label}</option>)}
      </select>
      <label className="flex cursor-pointer items-center gap-1.5 whitespace-nowrap text-[12px] text-ink-soft" title={`Waits between events longer than 3 s are shortened. The run took ${mmss(d.durReal)}; compressed it is ${mmss(d.durC)}.`}>
        <input type="checkbox" className="h-4 w-4" checked={f.compress} onChange={(e) => setReplayCompress(e.target.checked)} />Compress idle gaps
      </label>
      <IconButton label="Copy replay link" onClick={copy}><Link2 size={14} /></IconButton>
      {exit}
    </div>
  );
}
