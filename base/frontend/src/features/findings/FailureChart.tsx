import { wilson } from '../../lib/format';
import type { RoundStat } from './data';

/** Failure rate per round with 95% Wilson interval whiskers (k verified failures of n conversations). */
export function FailureChart({ stats }: { stats: RoundStat[] }) {
  const W = Math.max(600, stats.length * 130), H = 250, L = 52, R = 22, T = 24, B = 54, iw = W - L - R, ih = H - T - B, n = stats.length;
  const x = (i: number) => L + (iw * (i + 0.5)) / n;
  const y = (p: number) => T + ih * (1 - p);
  const pts = stats.map((s, i) => ({ i, ...s, ...wilson(s.k, s.n) }));
  const desc = pts.map((p) => `${p.label} ${Math.round(p.p * 100)} percent, ${p.k} of ${p.n}, interval ${Math.round(p.lo * 100)} to ${Math.round(p.hi * 100)} percent`).join('; ');
  return (
    <svg viewBox={`0 0 ${W} ${H}`} className="mx-auto block h-auto w-full max-w-[1100px]" role="img" aria-label={`Failure rate by round with 95 percent Wilson intervals: ${desc}`}>
      <g className="font-mono text-[11px]" fill="var(--ink-faint)">
        {[0, 0.25, 0.5, 0.75, 1].map((g) => (
          <g key={g}>
            <line x1={L} x2={W - R} y1={y(g)} y2={y(g)} stroke="rgba(20,21,30,.08)" />
            <text x={L - 8} y={y(g) + 4} textAnchor="end">{g * 100}%</text>
          </g>
        ))}
        {pts.length > 1 && <polyline fill="none" stroke="var(--accent)" strokeWidth={2} points={pts.map((p) => `${x(p.i)},${y(p.p)}`).join(' ')} />}
        {pts.map((p) => (
          <g key={p.i}>
            <line x1={x(p.i)} x2={x(p.i)} y1={y(p.hi)} y2={y(p.lo)} stroke="var(--ink-soft)" strokeWidth={1.5} />
            <line x1={x(p.i) - 7} x2={x(p.i) + 7} y1={y(p.hi)} y2={y(p.hi)} stroke="var(--ink-soft)" strokeWidth={1.5} />
            <line x1={x(p.i) - 7} x2={x(p.i) + 7} y1={y(p.lo)} y2={y(p.lo)} stroke="var(--ink-soft)" strokeWidth={1.5} />
            <circle cx={x(p.i)} cy={y(p.p)} r={5.5} fill={p.p > 0.3 ? 'var(--flagged)' : 'var(--good)'} stroke="#fff" strokeWidth={2} />
            <text x={x(p.i) + 12} y={y(p.p) + 4} fill="var(--ink)" fontWeight={600}>{Math.round(p.p * 100)}%</text>
            <text x={x(p.i)} y={H - 28} textAnchor="middle">{p.label}</text>
            <text x={x(p.i)} y={H - 12} textAnchor="middle">{p.k} of {p.n} (range {Math.round(p.lo * 100)}–{Math.round(p.hi * 100)}%)</text>
          </g>
        ))}
      </g>
    </svg>
  );
}
