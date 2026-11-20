import { Component, type ReactNode } from 'react';
import { isChunkError, reloadOnce } from '../lib/staleChunk';

/** Route-level boundary: a render or chunk-load error shows a calm reload card instead of a white page. */
export class RouteErrorBoundary extends Component<{ children: ReactNode }, { error: Error | null }> {
  state = { error: null as Error | null };
  static getDerivedStateFromError(error: Error) { return { error }; }
  componentDidCatch(error: Error) { if (isChunkError(error)) reloadOnce(); }
  render() {
    const { error } = this.state;
    if (!error) return this.props.children;
    return (
      <div role="alert" className="mx-auto my-16 max-w-lg rounded-2xl border border-line bg-surface p-6 text-center">
        <h2 className="text-lg font-semibold">This page was updated, reloading…</h2>
        <p className="mt-1.5 text-sm text-ink-soft">A new version of the app was installed. If nothing happens, reload the page.</p>
        <button type="button" onClick={() => window.location.reload()} className="mt-4 rounded-lg border border-line px-4 py-1.5 text-sm font-medium hover:bg-surface-2">Reload</button>
        <details className="mt-4 text-left text-xs text-ink-faint"><summary className="cursor-pointer">Details</summary><pre className="mt-2 whitespace-pre-wrap break-words">{String(error.message || error)}</pre></details>
      </div>
    );
  }
}
