export function VersionSelect({ ids, value, onChange, label }: { ids: string[]; value: string; onChange: (id: string) => void; label: string }) {
  return (
    <select aria-label={label} value={value} onChange={(e) => onChange(e.target.value)}
      className="cursor-pointer rounded-btn border border-line bg-surface px-3 py-2 font-mono text-[12.5px] font-semibold text-ink outline-none transition hover:border-line-strong focus:border-accent">
      {!ids.includes(value) && value && <option value={value}>{value}</option>}
      {ids.map((id) => <option key={id} value={id}>{id}</option>)}
    </select>
  );
}
