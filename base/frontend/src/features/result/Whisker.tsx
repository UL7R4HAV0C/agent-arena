/** Point estimate with a confidence-interval whisker on a symmetric axis; the dashed line is zero. */
export function Whisker({ value, lo, hi, range, width = 150, label }: { value: number; lo: number; hi: number; range: number; width?: number; label: string }) {
  const h = 26, pad = 6;
  const x = (v: number) => pad + ((Math.max(-range, Math.min(range, v)) + range) / (2 * range)) * (width - pad * 2);
  const good = lo > 0, bad = hi < 0;
  const color = good ? 'var(--good)' : bad ? 'var(--flagged)' : 'var(--accent)';
  return (
    <svg width={width} height={h} viewBox={`0 0 ${width} ${h}`} role="img" aria-label={label} className="block">
      <line x1={pad} x2={width - pad} y1={h / 2} y2={h / 2} stroke="var(--border-strong)" strokeWidth={1} opacity={0.5} />
      <line x1={x(0)} x2={x(0)} y1={4} y2={h - 4} stroke="var(--ink-faint)" strokeDasharray="3 3" />
      <line x1={x(lo)} x2={x(hi)} y1={h / 2} y2={h / 2} stroke={color} strokeWidth={4} strokeLinecap="round" />
      <circle cx={x(value)} cy={h / 2} r={4.5} fill={color} stroke="#fff" strokeWidth={2} />
    </svg>
  );
}
