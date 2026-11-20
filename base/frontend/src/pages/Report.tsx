import { useEffect, useMemo } from 'react';
import { useSearchParams } from 'react-router-dom';
import { Copy, Download, FileText, Printer, TriangleAlert } from 'lucide-react';
import { useRuns } from '../api/hooks';
import { Banner, Button, Card, Chip, Empty, ErrorState, Loading, LinkButton, Page, PageHead, useToast } from '../components/ui';
import { STATUS_LABEL } from '../components/shell/status';
import { useActiveRunId } from '../state/activeRun';
import { useReportData } from '../features/report/data';
import { downloadMarkdown, reportMarkdown } from '../features/report/markdown';
import { buildReport } from '../features/report/model';
import { runVerdict } from '../features/result/verdict';
import { ReportView, REPORT_TOC } from '../features/report/ReportView';
import { timeAgo } from '../lib/format';
import { uuidOrNull } from '../lib/ids';

export default function ReportPage() {
  const [sp, setSp] = useSearchParams();
  const { runId: activeId, loading: activeLoading } = useActiveRunId();
  const runs = useRuns();
  const runId = uuidOrNull(sp.get('run')) ?? activeId;
  const d = useReportData(runId);
  const { toast } = useToast();
  const model = useMemo(() => buildReport(d), [d]);

  // print rules in index.css are scoped to this class so other pages keep printing as before
  useEffect(() => { document.body.classList.add('report-page'); return () => document.body.classList.remove('report-page'); }, []);
  useEffect(() => { document.title = runId ? `Agent Arena report ${runId.slice(0, 8)}` : 'Agent Arena report'; return () => { document.title = 'Agent Arena'; }; }, [runId]);

  const copy = async () => {
    if (!model) return;
    try { await navigator.clipboard.writeText(model.summaryText); toast('Summary copied'); } catch { toast('Could not copy: the browser blocked clipboard access', { tone: 'bad' }); }
  };
  const download = () => { if (model && !downloadMarkdown(`agent-arena-report-${model.runId.slice(0, 8)}.md`, reportMarkdown(model))) toast('Download failed', { tone: 'bad' }); };

  const selector = (
    <label className="no-print flex items-center gap-2 text-[12.5px] text-ink-soft">
      Run
      <select aria-label="Choose the run to report on" value={runId ?? ''} onChange={(e) => setSp({ run: e.target.value }, { replace: true })}
        className="max-w-[320px] cursor-pointer rounded-lg border border-line bg-surface px-2.5 py-1.5 font-mono text-[12px] text-ink">
        {(runs.data ?? []).map((r) => <option key={r.id} value={r.id}>{r.id.slice(0, 8)} · {r.start_version} · {STATUS_LABEL[r.status].toLowerCase()} · {timeAgo(r.started_at)}</option>)}
        {runId && !(runs.data ?? []).some((r) => r.id === runId) && <option value={runId}>{runId.slice(0, 8)}</option>}
      </select>
    </label>
  );
  const actions = (
    <div className="no-print flex flex-wrap items-center gap-2.5">
      {selector}
      <Button icon={<Printer size={15} />} onClick={() => window.print()} disabled={!model}>Print / Save as PDF</Button>
      <Button icon={<Download size={15} />} onClick={download} disabled={!model}>Download Markdown</Button>
      <Button icon={<Copy size={15} />} onClick={() => void copy()} disabled={!model}>Copy summary</Button>
    </div>
  );
  const head = <div className="no-print"><PageHead kicker={<Chip tone="accent" dot>Report</Chip>} title="Run report" actions={actions}>One document for judges and stakeholders: what was attacked, what broke, what the patch changed and whether it can ship. Every number comes from the run.</PageHead></div>;

  if (activeLoading && !runId) return <Page>{head}<Card><Loading label="Loading runs" /></Card></Page>;
  if (!runId) return <Page>{head}<Card><Empty icon={<FileText size={20} />} title="No run to report on yet" action={<LinkButton to="/new" variant="primary">Start a new run</LinkButton>}>Once a run exists, its report appears here.</Empty></Card></Page>;
  if (d.notFound) return <Page>{head}<Card><Empty icon={<FileText size={20} />} title="That run does not exist">No run has the id {runId}. Pick another run above.</Empty></Card></Page>;
  if (d.error && !d.run) return <Page>{head}<Card><ErrorState error={d.error} onRetry={d.refresh} /></Card></Page>;
  if (!model) return <Page>{head}<Card><Loading label="Building the report" /></Card></Page>;

  return (
    <Page>
      {head}
      {model.live && (
        <div className="no-print mb-4">
          <Banner flush tone="warn" icon={<TriangleAlert size={16} />}><b>Run in progress, report will change.</b> This page refreshes by itself until the run finishes. Print or export after it ends for a final copy.</Banner>
        </div>
      )}
      {d.coreLoading && <div className="no-print mb-3"><Loading label="Loading the rest of the data" className="!py-2" /></div>}
      <div className="rise min-[1500px]:grid min-[1500px]:grid-cols-[190px_minmax(0,1fr)] min-[1500px]:items-start min-[1500px]:gap-8">
        <nav aria-label="Report sections" className="no-print sticky top-40 hidden min-[1500px]:block">
          <div className="mb-2 font-mono text-[10.5px] uppercase tracking-[0.08em] text-ink-faint">On this page</div>
          <ul className="m-0 list-none space-y-0.5 border-l border-line p-0">
            {REPORT_TOC.map(([id, label]) => <li key={id}><a href={`#${id}`} onClick={(e) => { e.preventDefault(); document.getElementById(id)?.scrollIntoView({ behavior: 'smooth' }); }} className="block py-1 pl-3 text-[12.5px] text-ink-soft no-underline hover:text-accent-ink">{label}</a></li>)}
          </ul>
        </nav>
        <div className="min-w-0"><ReportView m={model} verdict={runVerdict(d.run)} /></div>
      </div>
    </Page>
  );
}
