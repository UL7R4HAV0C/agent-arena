export type DiffRow = { t: 'add' | 'del' | 'eq' | 'hunk'; s: string };

/** Unified diff text -> rows for display (file headers dropped, @@ lines become hunk separators). */
export function parseUnified(text: string): DiffRow[] {
  const out: DiffRow[] = [];
  let inHunk = false;
  for (const line of text.split('\n')) {
    if (line.startsWith('@@')) { inHunk = true; out.push({ t: 'hunk', s: line }); continue; }
    if (!inHunk) continue; // --- / +++ headers
    if (line.startsWith('\\')) continue; // "\ No newline at end of file"
    if (line.startsWith('+')) out.push({ t: 'add', s: line.slice(1) });
    else if (line.startsWith('-')) out.push({ t: 'del', s: line.slice(1) });
    else if (line.startsWith(' ')) out.push({ t: 'eq', s: line.slice(1) });
  }
  return out;
}
