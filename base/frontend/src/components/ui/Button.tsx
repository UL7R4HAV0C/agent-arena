import { forwardRef, type ButtonHTMLAttributes, type ReactNode } from 'react';
import { Link, type LinkProps } from 'react-router-dom';
import { cn } from '../../lib/cn';

type Variant = 'primary' | 'ghost' | 'danger' | 'dangerOutline' | 'good';
const V: Record<Variant, string> = {
  primary: 'bg-accent text-white shadow-primary hover:enabled:bg-[#0064cc]',
  ghost: 'bg-surface text-ink border-line hover:enabled:border-ink/25',
  danger: 'bg-flagged text-white hover:enabled:bg-[#b0312b]',
  dangerOutline: 'bg-surface text-flagged border-flagged/35 hover:enabled:bg-flagged-tint hover:enabled:border-flagged/60',
  good: 'bg-good text-white hover:enabled:brightness-95',
};

export interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> { variant?: Variant; size?: 'md' | 'sm'; icon?: ReactNode; loading?: boolean }

export const Button = forwardRef<HTMLButtonElement, ButtonProps>(function Button({ variant = 'ghost', size = 'md', icon, loading, className, children, disabled, type = 'button', ...rest }, ref) {
  return (
    <button
      ref={ref}
      type={type}
      disabled={disabled || loading}
      className={cn(
        'inline-flex items-center justify-center gap-2 whitespace-nowrap border border-transparent font-body font-semibold transition duration-150 ease-ease active:scale-[0.97] disabled:cursor-not-allowed disabled:opacity-45 disabled:active:scale-100',
        size === 'md' ? 'rounded-btn px-[18px] py-2.5 text-sm' : 'rounded-lg px-3 py-1.5 text-[12.5px]',
        V[variant], className,
      )}
      {...rest}
    >
      {loading ? <span className="spinner" aria-hidden /> : icon}
      {children}
    </button>
  );
});

export const IconButton = forwardRef<HTMLButtonElement, ButtonHTMLAttributes<HTMLButtonElement> & { label: string }>(function IconButton({ label, className, children, type = 'button', ...rest }, ref) {
  return (
    <button ref={ref} type={type} aria-label={label} title={label} className={cn('inline-flex h-8 w-8 cursor-pointer items-center justify-center rounded-lg border border-line bg-surface text-ink-soft transition hover:border-line-strong hover:text-ink', className)} {...rest}>
      {children}
    </button>
  );
});

/** A real link that looks like a Button (never nest a <button> inside an <a>). */
export function LinkButton({ variant = 'ghost', size = 'md', icon, className, children, ...rest }: Omit<LinkProps, 'children'> & { variant?: Variant; size?: 'md' | 'sm'; icon?: ReactNode; children: ReactNode }) {
  return (
    <Link className={cn('inline-flex items-center justify-center gap-2 whitespace-nowrap border border-transparent font-body font-semibold no-underline transition duration-150 ease-ease active:scale-[0.97]', size === 'md' ? 'rounded-btn px-[18px] py-2.5 text-sm' : 'rounded-lg px-3 py-1.5 text-[12.5px]', V[variant], className)} {...rest}>
      {icon}{children}
    </Link>
  );
}
