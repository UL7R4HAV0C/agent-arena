/** Inline-SVG charts for the Analytics page. Colour roles: accent = baseline pass, flagged = arena fail; severity is one ordered red-to-grey ramp.
 *  Every chart has a text legend/labels and a table view, so identity never rests on colour alone. */
import { useState, type ReactNode } from 'react';
import { cn } from '../../lib/cn';
import { pct } from '../../lib/format';

export const SEV_ORDER = ['critical', 'high', 'medium', 'low'] as const;
export const SEV_COLOR: Record<string, string> = { critical: '#8e1f1a', high: '#c73b34', medium: '#c28a2c', low: '#8b90a0' };

export function Legend({ items }: { items: Array<{ label: string; color: string; dash?: boolean }> }) {
  return (
    <ul className="m-0 mb-3 flex list-none flex-wrap gap-x-5 gap-y-1.5 p-0 text-[12.5px] text-ink-soft" aria-label="Legend">
      {items.map((i) => (
        <li key={i.label} className="flex items-center gap-2">
          <svg width="18" height="8" aria-hidden><line x1="0" y1="4" x2="18" y2="4" stroke={i.color} strokeWidth="3" strokeLinecap="round" strokeDasharray={i.dash ? '4 3' : undefined} /></svg>{i.label}
        </li>
      ))}
    </ul>
  );
}

/** Tooltip host: children report hover with show(); positions are percentages of the chart box. */
export function useTip() {
  const [tip, setTip] = useState<{ x: number; y: number; text: ReactNode } | null>(null);
  return { tip, show: (x: number, y: number, text: ReactNode) => setTip({ x, y, text }), hide: () => setTip(null) };
}
export function Tip({ tip, w, h }: { tip: { x: number; y: number; text: ReactNode } | null; w: number; h: number }) {
  if (!tip) return null;
  const left = (tip.x / w) * 100, top = (tip.y / h) * 100;
  return <div role="tooltip" className={cn('pointer-events-none absolute z-10 -translate-y-full whitespace-nowrap rounded-lg bg-ink px-2.5 py-1.5 text-[12px] text-white shadow-lg', left > 70 ? '-translate-x-full' : left < 30 ? '' : '-translate-x-1/2')} style={{ left: `${left}%`, top: `calc(${top}% - 8px)` }}>{tip.text}</div>;
}

export interface TrendPoint { label: string; baseline: number | null; arena: number | null }

/** Two-line trend (0..100%) across runs, oldest left. Null points leave a gap. */
export function TrendChart({ points }: { points: TrendPoint[] }) {
  const W = 760, H = 240, L = 40, R = 16, T = 14, B = 34;
  const { tip, show, hide } = useTip();
  const x = (i: number) => (points.length === 1 ? (L + W - R) / 2 : L + (i * (W - L - R)) / (points.length - 1));
  const y = (v: number) => T + (1 - v) * (H - T - B);
  const path = (k: 'baseline' | 'arena') => {
    let d = '', pen = false;
    points.forEach((p, i) => { const v = p[k]; if (v == null) { pen = false; return; } d += `${pen ? 'L' : 'M'}${x(i).toFixed(1)} ${y(v).toFixed(1)} `; pen = true; });
    return d;
  };
  const step = Math.max(1, Math.ceil(points.length / 8));
  return (
    <div className="relative">
      <svg viewBox={`0 0 ${W} ${H}`} className="block h-auto w-full" role="img" aria-label={`Baseline pass rate and arena fail rate across ${points.length} runs`}>
        {[0, 0.25, 0.5, 0.75, 1].map((g) => (
          <g key={g}><line x1={L} x2={W - R} y1={y(g)} y2={y(g)} stroke="var(--border)" strokeWidth="1" /><text x={L - 8} y={y(g) + 4} textAnchor="end" fontSize="11" fill="var(--ink-faint)" fontFamily="JetBrains Mono, monospace">{Math.round(g * 100)}%</text></g>
        ))}
        {points.map((p, i) => i % step === 0 || i === points.length - 1 ? <text key={i} x={x(i)} y={H - 10} textAnchor="middle" fontSize="11" fill="var(--ink-faint)" fontFamily="JetBrains Mono, monospace">{p.label}</text> : null)}
        <path d={path('baseline')} fill="none" stroke="var(--accent)" strokeWidth="2" strokeLinejoin="round" strokeLinecap="round" />
        <path d={path('arena')} fill="none" stroke="var(--flagged)" strokeWidth="2" strokeDasharray="6 4" strokeLinejoin="round" strokeLinecap="round" />
        {points.map((p, i) => (
          <g key={i}>
            {p.baseline != null && <circle cx={x(i)} cy={y(p.baseline)} r="4" fill="var(--accent)" stroke="var(--surface)" strokeWidth="2" />}
            {p.arena != null && <circle cx={x(i)} cy={y(p.arena)} r="4" fill="var(--flagged)" stroke="var(--surface)" strokeWidth="2" />}
            <rect x={x(i) - (W - L - R) / Math.max(1, points.length) / 2} y={T} width={(W - L - R) / Math.max(1, points.length)} height={H - T - B} fill="transparent" tabIndex={0}
              aria-label={`${p.label}: baseline pass ${pct(p.baseline)}, arena fail ${pct(p.arena)}`}
              onMouseEnter={() => show(x(i), y(p.baseline ?? p.arena ?? 0.5), <>{p.label}<br />baseline pass {pct(p.baseline)}<br />arena fail {pct(p.arena)}</>)} onMouseLeave={hide}
              onFocus={() => show(x(i), y(p.baseline ?? p.arena ?? 0.5), <>{p.label}<br />baseline pass {pct(p.baseline)}<br />arena fail {pct(p.arena)}</>)} onBlur={hide} />
          </g>
        ))}
      </svg>
      <Tip tip={tip} w={W} h={H} />
    </div>
  );
}

export interface StackRow { label: string; counts: Record<string, number> }

/** One stacked bar per run (columns), critical at the base. 2px surface gap between segments. */
export function StackedBars({ rows }: { rows: StackRow[] }) {
  const W = 760, H = 240, L = 40, R = 16, T = 14, B = 34;
  const { tip, show, hide } = useTip();
  const totals = rows.map((r) => SEV_ORDER.reduce((s, k) => s + (r.counts[k] ?? 0), 0));
  const max = Math.max(1, ...totals);
  const ticks = niceTicks(max);
  const top = ticks[ticks.length - 1];
  const y = (v: number) => T + (1 - v / top) * (H - T - B);
  const slot = (W - L - R) / rows.length, bw = Math.min(34, slot * 0.6);
  const step = Math.max(1, Math.ceil(rows.length / 8));
  return (
    <div className="relative">
      <svg viewBox={`0 0 ${W} ${H}`} className="block h-auto w-full" role="img" aria-label={`Findings by severity for ${rows.length} runs`}>
        {ticks.map((g) => <g key={g}><line x1={L} x2={W - R} y1={y(g)} y2={y(g)} stroke="var(--border)" /><text x={L - 8} y={y(g) + 4} textAnchor="end" fontSize="11" fill="var(--ink-faint)" fontFamily="JetBrains Mono, monospace">{g}</text></g>)}
        {rows.map((r, i) => {
          const cx = L + slot * i + slot / 2;
          let acc = 0;
          const label = `${r.label}: ${SEV_ORDER.map((k) => `${r.counts[k] ?? 0} ${k}`).join(', ')}`;
          return (
            <g key={i} tabIndex={0} aria-label={label} onMouseEnter={() => show(cx, y(totals[i]), <>{r.label}<br />{SEV_ORDER.map((k) => <span key={k} className="block">{r.counts[k] ?? 0} {k}</span>)}</>)} onMouseLeave={hide}
              onFocus={() => show(cx, y(totals[i]), label)} onBlur={hide}>
              <rect x={cx - slot / 2} y={T} width={slot} height={H - T - B} fill="transparent" />
              {SEV_ORDER.map((k) => {
                const v = r.counts[k] ?? 0;
                if (!v) return null;
                const y1 = y(acc + v), y0 = y(acc);
                acc += v;
                return <rect key={k} x={cx - bw / 2} y={y1} width={bw} height={Math.max(1, y0 - y1 - 2)} rx="3" fill={SEV_COLOR[k]} />;
              })}
              {i % step === 0 || i === rows.length - 1 ? <text x={cx} y={H - 10} textAnchor="middle" fontSize="11" fill="var(--ink-faint)" fontFamily="JetBrains Mono, monospace">{r.label}</text> : null}
            </g>
          );
        })}
      </svg>
      <Tip tip={tip} w={W} h={H} />
    </div>
  );
}

function niceTicks(max: number): number[] {
  const stepRaw = max / 4, mag = 10 ** Math.floor(Math.log10(stepRaw)), n = stepRaw / mag;
  const step = (n <= 1 ? 1 : n <= 2 ? 2 : n <= 5 ? 5 : 10) * mag;
  const out = [0]; while (out[out.length - 1] < max) out.push(out[out.length - 1] + step);
  return out;
}

/** Horizontal bars as HTML (labels stay text, wrap-safe). `value` is 0..1 of `max`. */
export function HBars({ rows, valueLabel }: { rows: Array<{ label: ReactNode; sub?: string; value: number; text: string; title?: string }>; valueLabel?: string }) {
  return (
    <ul className="m-0 flex list-none flex-col gap-2.5 p-0" aria-label={valueLabel}>
      {rows.map((r, i) => (
        <li key={i} title={r.title} className="grid grid-cols-[minmax(90px,170px)_1fr_92px] items-center gap-3 text-[13px] max-[640px]:grid-cols-[110px_1fr_92px]">
          <span className="min-w-0 truncate text-ink">{r.label}{r.sub && <span className="ml-1.5 font-mono text-[11px] text-ink-faint">{r.sub}</span>}</span>
          <span className="h-2.5 overflow-hidden rounded-full bg-surface-2" role="presentation"><span className="block h-full rounded-full bg-accent" style={{ width: `${Math.max(r.value > 0 ? 2 : 0, Math.min(1, r.value) * 100)}%` }} /></span>
          <span className="whitespace-nowrap text-right font-mono text-[12px] text-ink-soft">{r.text}</span>
        </li>
      ))}
    </ul>
  );
}
