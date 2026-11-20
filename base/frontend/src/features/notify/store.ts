/** Opt-in browser notifications. Permission is only ever requested from an explicit click (enableDesktop). */
import { useSyncExternalStore } from 'react';

const KEY = 'aa.desktopNotify';
const listeners = new Set<() => void>();
const supported = () => typeof window !== 'undefined' && 'Notification' in window;
function read(): boolean { try { return window.localStorage.getItem(KEY) === '1'; } catch { return false; } }
let wanted = read();
const emit = () => listeners.forEach((l) => l());
const subscribe = (fn: () => void) => { listeners.add(fn); return () => { listeners.delete(fn); }; };

export type DesktopState = 'unsupported' | 'denied' | 'on' | 'off';
const state = (): DesktopState => (!supported() ? 'unsupported' : Notification.permission === 'denied' ? 'denied' : wanted && Notification.permission === 'granted' ? 'on' : 'off');
let snap = state();
const refresh = () => { const n = state(); if (n !== snap) { snap = n; emit(); } };
export const useDesktopState = () => useSyncExternalStore(subscribe, () => snap, () => 'unsupported' as DesktopState);

function persist(v: boolean) { wanted = v; try { window.localStorage.setItem(KEY, v ? '1' : '0'); } catch { /* storage unavailable */ } refresh(); }

/** Call from a click handler only. Returns the resulting state. */
export async function enableDesktop(): Promise<DesktopState> {
  if (!supported()) return 'unsupported';
  try {
    const p = Notification.permission === 'granted' ? 'granted' : await Notification.requestPermission();
    persist(p === 'granted');
  } catch { persist(false); }
  return snap;
}
export const disableDesktop = () => persist(false);

export function desktopNotify(title: string, body: string, tag: string) {
  if (snap !== 'on' || (typeof document !== 'undefined' && document.visibilityState === 'visible' && document.hasFocus())) return; // only when the tab is not in front
  try { new Notification(title, { body, tag, icon: '/favicon.svg' }); } catch { /* blocked */ }
}
