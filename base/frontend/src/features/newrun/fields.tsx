import { useId, type ReactNode } from 'react';
import { cn } from '../../lib/cn';

export const inputCls = 'w-full rounded-[10px] border border-line bg-surface-2 px-[13px] py-2.5 font-mono text-sm text-ink transition duration-150 placeholder:text-ink-faint focus:border-accent focus:bg-white focus:outline-none focus:shadow-[0_0_0_3px_var(--accent-tint)] disabled:opacity-50';

/** Uppercase label + control + hint/error (the prototype's `.field`). `children` receives the generated input id. */
export function Field({ label, hint, error, children, className }: { label: ReactNode; hint?: ReactNode; error?: ReactNode; children: (id: string) => ReactNode; className?: string }) {
  const id = useId();
  return (
    <div className={cn('mb-[18px]', className)}>
      <label htmlFor={id} className="mb-[7px] block text-[11px] font-semibold uppercase tracking-[0.05em] text-ink-soft">{label}</label>
      {children(id)}
      {error ? <div role="alert" className="mt-1.5 text-[12.5px] text-flagged">{error}</div> : hint ? <div className="mt-1.5 text-xs text-ink-faint">{hint}</div> : null}
    </div>
  );
}

/** Number input that keeps the raw text while typing and reports a numeric value (or null when empty/invalid). */
export function NumField({ label, value, onChange, min, max, step = 1, hint, placeholder, optional }: {
  label: ReactNode; value: string; onChange: (v: string) => void; min: number; max: number; step?: number; hint?: ReactNode; placeholder?: string; optional?: boolean;
}) {
  const n = value === '' ? null : Number(value);
  const bad = n !== null && (!Number.isFinite(n) || n < min || n > max);
  const missing = n === null && !optional;
  return (
    <Field label={label} hint={hint} error={bad ? `Enter a value from ${min} to ${max}.` : missing ? 'Required.' : undefined}>
      {(id) => <input id={id} type="number" inputMode="decimal" min={min} max={max} step={step} value={value} placeholder={placeholder} aria-invalid={bad || missing} onChange={(e) => onChange(e.target.value)} className={cn(inputCls, (bad || missing) && 'border-flagged')} />}
    </Field>
  );
}

export const numOk = (v: string, min: number, max: number, optional = false) => (v === '' ? optional : Number.isFinite(Number(v)) && Number(v) >= min && Number(v) <= max);

/** A bordered row with a title, a description and a control on the right (the prototype's `.switch-row`). */
export function SwitchRow({ title, desc, children, id }: { title: ReactNode; desc: ReactNode; children: ReactNode; id?: string }) {
  return (
    <div className="flex items-start justify-between gap-5 border-t border-line px-1 py-[18px] first:border-t-0 max-[700px]:flex-col">
      <div>
        <div id={id} className="mb-1 text-[15px] font-bold">{title}</div>
        <div className="max-w-[56ch] text-[13px] text-ink-soft">{desc}</div>
      </div>
      <div className="flex shrink-0 items-center">{children}</div>
    </div>
  );
}

export function SummaryRow({ k, children }: { k: ReactNode; children: ReactNode }) {
  return (
    <div className="flex justify-between gap-[18px] border-t border-line py-2.5 text-[13.5px] first:border-t-0">
      <span className="text-ink-soft">{k}</span>
      <b className="text-right font-medium">{children}</b>
    </div>
  );
}

/** Extract {{var}} template variables from a prompt (same syntax the agents service renders). */
export function templateVars(text: string): string[] {
  return [...new Set([...text.matchAll(/\{\{\s*([\w.]+)\s*\}\}/g)].map((m) => m[1]))];
}
