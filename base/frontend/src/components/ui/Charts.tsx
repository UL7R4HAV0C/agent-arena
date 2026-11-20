import { cn } from '../../lib/cn';

/** Ring gauge (value 0..1) with centre label. Tone defaults by threshold. */
export function Gauge({ value, label = 'pass rate', sub, threshold, size = 120, tone }: { value: number; label?: string; sub?: string; threshold?: number; size?: number; tone?: 'good' | 'amber' | 'flagged' | 'accent' }) {
  const v = Math.max(0, Math.min(1, Number.isFinite(value) ? value : 0));
  const C = 326.73;
  const t = tone ?? (threshold === undefined ? 'accent' : v >= threshold ? 'good' : 'amber');
  return (
    <div className="relative shrink-0" style={{ width: size, height: size }} role="img" aria-label={`${label}: ${Math.round(v * 100)} percent`}>
      <svg viewBox="0 0 120 120" className="h-full w-full -rotate-90">
        <circle cx="60" cy="60" r="52" fill="none" strokeWidth="10" stroke="var(--surface-2)" />
        <circle cx="60" cy="60" r="52" fill="none" strokeWidth="10" strokeLinecap="round" strokeDasharray={C} strokeDashoffset={C * (1 - v)} stroke={`var(--${t})`} style={{ transition: 'stroke-dashoffset 500ms var(--ease), stroke 300ms' }} />
      </svg>
      <div className="absolute inset-0 flex flex-col items-center justify-center font-mono text-[22px] font-semibold">
        {Math.round(v * 100)}%
        <small className="text-[10.5px] font-normal text-ink-faint">{sub ?? label}</small>
      </div>
    </div>
  );
}

/** Horizontal progress/usage bar (value 0..1) with optional threshold mark. */
export function Bar({ value, tone = 'accent', mark, className, label }: { value: number; tone?: 'accent' | 'good' | 'amber' | 'flagged'; mark?: number; className?: string; label?: string }) {
  const v = Math.max(0, Math.min(1, Number.isFinite(value) ? value : 0));
  return (
    <div role="progressbar" aria-label={label} aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(v * 100)} className={cn('relative h-1.5 overflow-hidden rounded border border-line bg-surface-2', className)}>
      <div className="absolute inset-y-0 left-0 rounded transition-[width] duration-[600ms] ease-ease" style={{ width: `${v * 100}%`, background: `var(--${tone})` }} />
      {mark !== undefined && <div className="absolute -bottom-0.5 -top-0.5 w-0.5 bg-ink opacity-55" style={{ left: `${mark * 100}%` }} />}
    </div>
  );
}

/** Tiny line chart. `band` draws a lo/hi interval (e.g. Wilson). Values are plotted as given; set `max` to fix the y scale. */
export function Sparkline({ values, band, width = 120, height = 32, max, tone = 'accent', label }: { values: number[]; band?: Array<[number, number]>; width?: number; height?: number; max?: number; tone?: 'accent' | 'good' | 'flagged' | 'amber'; label?: string }) {
  if (!values.length) return <svg width={width} height={height} role="img" aria-label={label ?? 'no data'} />;
  const hi = max ?? Math.max(...values, ...(band?.map((b) => b[1]) ?? []), 1e-9);
  const pad = 3;
  const x = (i: number) => (values.length === 1 ? width / 2 : pad + (i * (width - pad * 2)) / (values.length - 1));
  const y = (v: number) => height - pad - (Math.max(0, v) / hi) * (height - pad * 2);
  const pts = values.map((v, i) => `${x(i).toFixed(1)},${y(v).toFixed(1)}`).join(' ');
  const bandPath = band && band.length === values.length ? `M${band.map((b, i) => `${x(i).toFixed(1)},${y(b[1]).toFixed(1)}`).join(' L')} L${[...band].reverse().map((b, i) => `${x(band.length - 1 - i).toFixed(1)},${y(b[0]).toFixed(1)}`).join(' L')} Z` : null;
  return (
    <svg width={width} height={height} viewBox={`0 0 ${width} ${height}`} role="img" aria-label={label ?? `trend: ${values.map((v) => v.toFixed(2)).join(', ')}`}>
      {bandPath && <path d={bandPath} fill={`var(--${tone})`} opacity={0.12} />}
      <polyline points={pts} fill="none" stroke={`var(--${tone})`} strokeWidth={2} strokeLinecap="round" strokeLinejoin="round" />
      {values.map((v, i) => <circle key={i} cx={x(i)} cy={y(v)} r={2.5} fill={`var(--${tone})`} stroke="#fff" strokeWidth={1.5} />)}
    </svg>
  );
}
