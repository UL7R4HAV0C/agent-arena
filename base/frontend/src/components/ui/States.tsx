import type { ReactNode } from 'react';
import { AlertTriangle, Inbox } from 'lucide-react';
import { ApiError } from '../../api/client';
import { Button } from './Button';
import { cn } from '../../lib/cn';

export function Empty({ icon, title, children, action, className, compact }: { icon?: ReactNode; title: ReactNode; children?: ReactNode; action?: ReactNode; className?: string; compact?: boolean }) {
  if (compact) {
    return (
      <div className={cn('flex flex-wrap items-center gap-x-4 gap-y-2 px-2 py-3', className)}>
        <div className="inline-flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-accent-tint text-accent-ink">{icon ?? <Inbox size={17} />}</div>
        <div className="min-w-0 flex-1 basis-[220px]"><h2 className="mb-0.5 text-[15px]">{title}</h2>{children && <p className="m-0 max-w-[62ch] text-[13px] text-ink-soft">{children}</p>}</div>
        {action && <div className="ml-auto shrink-0">{action}</div>}
      </div>
    );
  }
  return (
    <div className={cn(className?.includes('py-') ? 'px-6 text-center' : 'px-6 py-9 text-center', className)}>
      <div className="mb-3.5 inline-flex h-11 w-11 items-center justify-center rounded-xl bg-accent-tint text-accent-ink">{icon ?? <Inbox size={20} />}</div>
      <h2 className="mb-1.5 text-[17px]">{title}</h2>
      {children && <p className="mx-auto mb-4 max-w-[46ch] text-sm text-ink-soft">{children}</p>}
      {action}
    </div>
  );
}

export function Loading({ label = 'Loading', className }: { label?: string; className?: string }) {
  return (
    <div role="status" aria-live="polite" className={cn('flex items-center justify-center gap-2.5 px-6 py-10 text-[13px] text-ink-soft', className)}>
      <span className="spinner" aria-hidden /> {label}
    </div>
  );
}

export function ErrorState({ error, onRetry, title = 'Could not load this', className }: { error: unknown; onRetry?: () => void; title?: string; className?: string }) {
  const msg = error instanceof ApiError ? `${error.message}${error.code ? ` (${error.code})` : ''}` : error instanceof Error ? error.message : String(error ?? 'Unknown error');
  return (
    <div role="alert" className={cn('px-6 py-10 text-center', className)}>
      <div className="mb-3 inline-flex h-11 w-11 items-center justify-center rounded-xl bg-flagged-tint text-flagged"><AlertTriangle size={20} /></div>
      <h2 className="mb-1.5 text-[17px]">{title}</h2>
      <p className="mx-auto mb-4 max-w-[52ch] break-words font-mono text-[12.5px] text-ink-soft">{msg}</p>
      {onRetry && <Button size="sm" onClick={onRetry}>Retry</Button>}
    </div>
  );
}

/** Convenience: render loading / error / empty / data for a react-query result. */
export function QueryBoundary<D>({ q, isEmpty, empty, children }: { q: { data?: D; isLoading: boolean; error: unknown; refetch: () => unknown }; isEmpty?: (d: D) => boolean; empty?: ReactNode; children: (d: D) => ReactNode }) {
  if (q.isLoading) return <Loading />;
  if (q.error) return <ErrorState error={q.error} onRetry={() => void q.refetch()} />;
  if (q.data === undefined) return null;
  if (isEmpty?.(q.data)) return <>{empty ?? <Empty title="Nothing here yet" />}</>;
  return <>{children(q.data)}</>;
}
