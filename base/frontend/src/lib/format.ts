export const pad = (n: number) => String(n).padStart(2, '0');
export const pct = (x: number | null | undefined, digits = 0) => (x == null || Number.isNaN(x) ? '-' : `${(x * 100).toFixed(digits)}%`);
export const num = (x: number | null | undefined) => (x == null ? '-' : x.toLocaleString('en-US'));
export function duration(ms: number) {
  const s = Math.max(0, Math.floor(ms / 1000));
  return `${pad(Math.floor(s / 60))}:${pad(s % 60)}`;
}
export function timeAgo(iso: string | null | undefined, now = Date.now()) {
  if (!iso) return '-';
  const s = Math.round((now - new Date(iso).getTime()) / 1000);
  if (s < 5) return 'just now';
  if (s < 60) return `${s}s ago`;
  if (s < 3600) return `${Math.floor(s / 60)}m ago`;
  if (s < 86400) return `${Math.floor(s / 3600)}h ago`;
  return `${Math.floor(s / 86400)}d ago`;
}
/** Wilson 95% interval (z = 1.96) for k successes of n. */
export function wilson(k: number, n: number) {
  if (!n) return { p: 0, lo: 0, hi: 0 };
  const z = 1.96, p = k / n, d = 1 + (z * z) / n, c = p + (z * z) / (2 * n);
  const m = z * Math.sqrt((p * (1 - p)) / n + (z * z) / (4 * n * n));
  return { p, lo: Math.max(0, (c - m) / d), hi: Math.min(1, (c + m) / d) };
}
export const wordCount = (s: string) => (s.trim() ? s.trim().split(/\s+/).length : 0);
