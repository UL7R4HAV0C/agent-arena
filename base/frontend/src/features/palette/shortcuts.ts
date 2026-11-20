/** One table for the 'g then key' navigation shortcuts; the help dialog and the key handler both read it. */
export const GO_KEYS: Array<{ key: string; path: string; label: string }> = [
  { key: 'o', path: '/overview', label: 'Overview' },
  { key: 'n', path: '/new', label: 'New run' },
  { key: 'l', path: '/live', label: 'Live run' },
  { key: 'a', path: '/arena', label: 'Arena' },
  { key: 'f', path: '/findings', label: 'Findings' },
  { key: 'd', path: '/decision', label: 'Patch decision' },
  { key: 'r', path: '/result', label: 'Result' },
  { key: 't', path: '/report', label: 'Report' },
  { key: 'b', path: '/label', label: 'Label' },
  { key: 'v', path: '/prompts', label: 'Prompts and versions' },
  { key: 'y', path: '/playground', label: 'Playground' },
  { key: 'c', path: '/analytics', label: 'Analytics' },
  { key: 's', path: '/settings', label: 'Settings' },
];

export const OTHER_KEYS: Array<{ keys: string[]; label: string }> = [
  { keys: ['Ctrl', 'K'], label: 'Command palette (Cmd+K on Mac)' },
  { keys: ['Ctrl', 'B'], label: 'Toggle sidebar (Cmd+B on Mac)' },
  { keys: ['?'], label: 'This help' },
  { keys: ['Esc'], label: 'Close any dialog' },
];

export function isTyping(t: EventTarget | null): boolean {
  const el = t as HTMLElement | null;
  if (!el || !el.tagName) return false;
  return el.isContentEditable || ['INPUT', 'TEXTAREA', 'SELECT'].includes(el.tagName) || el.getAttribute('role') === 'textbox';
}
