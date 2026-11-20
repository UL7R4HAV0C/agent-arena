/** Router + nav config in one place. Each page lives in its own file under src/pages (one owner per file). */
import { lazy, Suspense } from 'react';
import { RouteErrorBoundary } from './components/RouteErrorBoundary';
import { HashRouter, Navigate, Route, Routes } from 'react-router-dom';
import { Activity, BarChart3, Bot, BookMarked, CirclePlus, FileText, Flag, GitBranch, GitCompare, GitCompareArrows, GraduationCap, Gavel, LayoutDashboard, MessageSquare, SearchCheck, Settings2, Tags, Users, UsersRound, type LucideIcon } from 'lucide-react';
import { AppShell } from './components/shell/AppShell';
import { Loading } from './components/ui';
const OverviewPage = lazy(() => import('./pages/Overview'));
const NewRunPage = lazy(() => import('./pages/NewRun'));
const LivePage = lazy(() => import('./pages/Live'));
const ArenaPage = lazy(() => import('./pages/Arena'));
const FindingsPage = lazy(() => import('./pages/Findings'));
const DecisionPage = lazy(() => import('./pages/Decision'));
const ResultPage = lazy(() => import('./pages/Result'));
const ReportPage = lazy(() => import('./pages/Report'));
const LabelPage = lazy(() => import('./pages/Label'));
const PromptsPage = lazy(() => import('./pages/Prompts'));
const PlaygroundPage = lazy(() => import('./pages/Playground'));
const ComparePage = lazy(() => import('./pages/Compare'));
const VersionsPage = lazy(() => import('./pages/Versions'));
const AnalyticsPage = lazy(() => import('./pages/Analytics'));
const AgentsPage = lazy(() => import('./pages/Agents'));
const CoachPage = lazy(() => import('./pages/Coach'));
const JudgePage = lazy(() => import('./pages/Judge'));
const RolesPage = lazy(() => import('./pages/Roles'));
const SettingsPage = lazy(() => import('./pages/Settings'));

export interface NavItem { path: string; label: string; icon: LucideIcon; element: React.ReactElement }

export const NAV: NavItem[] = [
  { path: '/overview', label: 'Overview', icon: LayoutDashboard, element: <OverviewPage /> },
  { path: '/new', label: 'New run', icon: CirclePlus, element: <NewRunPage /> },
  { path: '/live', label: 'Live run', icon: Activity, element: <LivePage /> },
  { path: '/arena', label: 'Arena', icon: Users, element: <ArenaPage /> },
  { path: '/coach', label: 'Coach', icon: GraduationCap, element: <CoachPage /> },
  { path: '/findings', label: 'Findings', icon: SearchCheck, element: <FindingsPage /> },
  { path: '/decision', label: 'Patch', icon: GitCompare, element: <DecisionPage /> },
  { path: '/result', label: 'Result', icon: Flag, element: <ResultPage /> },
  { path: '/report', label: 'Report', icon: FileText, element: <ReportPage /> },
  { path: '/label', label: 'Label', icon: Tags, element: <LabelPage /> },
  { path: '/agents', label: 'Agents', icon: Bot, element: <AgentsPage /> },
  { path: '/roles', label: 'Roles', icon: UsersRound, element: <RolesPage /> },
  { path: '/judge', label: 'Judge', icon: Gavel, element: <JudgePage /> },
  { path: '/prompts', label: 'Prompts', icon: BookMarked, element: <PromptsPage /> },
  { path: '/playground', label: 'Playground', icon: MessageSquare, element: <PlaygroundPage /> },
  { path: '/compare', label: 'Compare', icon: GitCompareArrows, element: <ComparePage /> },
  { path: '/versions', label: 'Versions', icon: GitBranch, element: <VersionsPage /> },
  { path: '/analytics', label: 'Analytics', icon: BarChart3, element: <AnalyticsPage /> },
  { path: '/settings', label: 'Settings', icon: Settings2, element: <SettingsPage /> },
];

export function AppRoutes() {
  return (
    <HashRouter>
      <Routes>
        <Route element={<AppShell />}>
          <Route index element={<Navigate to="/overview" replace />} />
          {NAV.map((n) => <Route key={n.path} path={n.path} element={<RouteErrorBoundary><Suspense fallback={<Loading label="Loading page" className="py-24" />}>{n.element}</Suspense></RouteErrorBoundary>} />)}
          <Route path="*" element={<Navigate to="/overview" replace />} />
        </Route>
      </Routes>
    </HashRouter>
  );
}
