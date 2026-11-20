/** "local time, UTC+5:30": screens show browser-local times, the Report shows UTC; say which. */
export function tzLabel(): string {
  try {
    const off = -new Date().getTimezoneOffset();
    const sign = off >= 0 ? '+' : '-', a = Math.abs(off);
    return `local time, UTC${sign}${Math.floor(a / 60)}${a % 60 ? `:${String(a % 60).padStart(2, '0')}` : ''}`;
  } catch { return 'local time'; }
}
