import { useId, type ReactNode } from 'react';

/** CSS tooltip: shows on hover and keyboard focus of its child. */
export function Tooltip({ text, children }: { text: string; children: ReactNode }) {
  const id = useId();
  return (
    <span className="group relative inline-flex [&>*:first-child]:flex-1" aria-describedby={id}>
      {children}
      <span id={id} role="tooltip" className="pointer-events-none absolute left-1/2 top-full z-30 mt-1.5 w-max max-w-[260px] -translate-x-1/2 rounded-lg bg-ink px-2.5 py-1.5 text-[12px] font-normal leading-snug text-white opacity-0 shadow-lg transition-opacity duration-150 group-focus-within:opacity-100 group-hover:opacity-100">{text}</span>
    </span>
  );
}
