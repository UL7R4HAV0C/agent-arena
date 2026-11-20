/** Presenter mode: bigger type, secondary chrome hidden, chart-only Overview. Persisted in localStorage (try/catch), mirrored on <html data-presenter>. */
import { useSyncExternalStore } from 'react';

const KEY = 'aa.presenter';
const listeners = new Set<() => void>();
function read(): boolean { try { return window.localStorage.getItem(KEY) === '1'; } catch { return false; } }
let on = read();
function apply() { try { if (on) document.documentElement.setAttribute('data-presenter', ''); else document.documentElement.removeAttribute('data-presenter'); } catch { /* no DOM */ } }
apply();

export function setPresenter(v: boolean) {
  on = v;
  try { window.localStorage.setItem(KEY, v ? '1' : '0'); } catch { /* storage unavailable */ }
  apply();
  listeners.forEach((l) => l());
}
export const togglePresenter = () => setPresenter(!on);
const subscribe = (fn: () => void) => { listeners.add(fn); return () => { listeners.delete(fn); }; };
export const usePresenter = () => useSyncExternalStore(subscribe, () => on, () => false);
