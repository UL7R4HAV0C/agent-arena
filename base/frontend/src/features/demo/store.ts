/** Demo mode flag. Persisted in localStorage (`aa.demo`) and switchable with the hash flag `#/overview?demo=1`.
 *  Switching always reloads the page, so cached live data and demo data can never mix. */
import { ApiError } from '../../api/client';

const KEY = 'aa.demo';
export const DEMO_RUN_ID = '56eb03b3-2889-4ca5-9aa1-3b868c78e58d';
export const DEMO_READONLY_MSG = 'Demo mode is read-only: this is a recorded run, nothing is sent anywhere. Exit demo to use the live app.';

function fromUrl(): boolean { try { return /[?&]demo=1(?:[&#]|$)/.test(window.location.href); } catch { return false; } }
function stored(): boolean { try { return window.localStorage.getItem(KEY) === '1'; } catch { return false; } }

const urlFlag = fromUrl();
if (urlFlag) { try { window.localStorage.setItem(KEY, '1'); } catch { /* storage unavailable: the hash flag still works for this load */ } }
const on = urlFlag || stored();

export const isDemo = () => on;
export const demoReadOnlyError = () => new ApiError(403, 'DEMO_READONLY', DEMO_READONLY_MSG);

function setRun(id: string | null) { try { if (id) window.localStorage.setItem('aa.activeRun', id); else window.localStorage.removeItem('aa.activeRun'); } catch { /* ignore */ } }

export function enterDemo(path = '/overview') {
  try { window.localStorage.setItem(KEY, '1'); } catch { /* ignore */ }
  setRun(DEMO_RUN_ID);
  window.location.hash = `#${path}`;
  window.location.reload();
}
export function exitDemo() {
  try { window.localStorage.removeItem(KEY); } catch { /* ignore */ }
  setRun(null);
  window.location.hash = '#/overview';
  window.location.reload();
}
