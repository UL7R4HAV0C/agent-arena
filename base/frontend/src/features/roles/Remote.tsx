/** Loading / error wrapper for the BE-K endpoints. A 404 means either the demo recording does not include the route,
 *  or the arena service has not been restarted with it: both get an honest explanation instead of a raw error. */
import type { ReactNode } from 'react';
import { FlaskConical } from 'lucide-react';
import { Card, Empty, ErrorState, Loading } from '../../components/ui';
import { ApiError } from '../../api/client';
import { isDemo } from '../demo/store';

export function Remote<D>({ q, what, children }: { q: { data?: D; isLoading: boolean; error: unknown; refetch: () => unknown }; what: string; children: (d: D) => ReactNode }) {
  if (q.isLoading) return <Card><Loading label={`Loading ${what}`} /></Card>;
  if (q.error) {
    const missing = q.error instanceof ApiError && q.error.status === 404;
    if (missing && isDemo()) return <Card><Empty icon={<FlaskConical size={20} />} title="Not part of the demo recording">The recorded demo run does not include {what}. Exit demo mode to see it on live data.</Empty></Card>;
    if (missing) return <Card><Empty title={`${what} is not available yet`}>The arena service does not expose this endpoint. It needs a restart on the latest build.</Empty></Card>;
    return <Card><ErrorState error={q.error} onRetry={() => void q.refetch()} title={`Could not load ${what}`} /></Card>;
  }
  return q.data ? <>{children(q.data)}</> : null;
}
