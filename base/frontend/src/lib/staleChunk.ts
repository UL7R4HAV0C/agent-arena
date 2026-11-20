/** A rebuild redeploys hashed chunks; an already open tab then asks for an old /assets/<hash>.js and the lazy import fails.
 *  Reload once (guarded by sessionStorage + timestamp so it can never loop). Returns true when a reload was started. */
const KEY = 'arena.chunkReload';
export const isChunkError = (e: unknown) => /dynamically imported module|Importing a module script failed|Failed to fetch dynamically|error loading dynamically|Unable to preload CSS/i.test(String((e as Error)?.message ?? e));

export function reloadOnce(): boolean {
  try {
    const last = Number(sessionStorage.getItem(KEY) ?? 0);
    if (Date.now() - last < 30_000) return false;
    sessionStorage.setItem(KEY, String(Date.now()));
  } catch { return false; }
  window.location.reload();
  return true;
}

export function installStaleChunkHandler() {
  window.addEventListener('vite:preloadError', (ev) => { if (reloadOnce()) ev.preventDefault(); });
  window.addEventListener('unhandledrejection', (ev) => { if (isChunkError(ev.reason) && reloadOnce()) ev.preventDefault(); });
}
