/** Router + nav config in one place. Each page lives in its own file under src/pages (one owner per file). */
import { HashRouter, Navigate, Route, Routes } from 'react-router-dom';
import { Activity, BookMarked, CirclePlus, Flag, GitCompare, LayoutDashboard, SearchCheck, Settings2, Users, type LucideIcon } from 'lucide-react';
import { AppShell } from './components/shell/AppShell';
import OverviewPage from './pages/Overview';
import NewRunPage from './pages/NewRun';
import LivePage from './pages/Live';
import ArenaPage from './pages/Arena';
import FindingsPage from './pages/Findings';
import DecisionPage from './pages/Decision';
import ResultPage from './pages/Result';
import PromptsPage from './pages/Prompts';
import SettingsPage from './pages/Settings';

export interface NavItem { path: string; label: string; icon: LucideIcon; element: React.ReactElement }

export const NAV: NavItem[] = [
  { path: '/overview', label: 'Overview', icon: LayoutDashboard, element: <OverviewPage /> },
  { path: '/new', label: 'New run', icon: CirclePlus, element: <NewRunPage /> },
  { path: '/live', label: 'Live run', icon: Activity, element: <LivePage /> },
  { path: '/arena', label: 'Arena', icon: Users, element: <ArenaPage /> },
  { path: '/findings', label: 'Findings', icon: SearchCheck, element: <FindingsPage /> },
  { path: '/decision', label: 'Patch', icon: GitCompare, element: <DecisionPage /> },
  { path: '/result', label: 'Result', icon: Flag, element: <ResultPage /> },
  { path: '/prompts', label: 'Prompts', icon: BookMarked, element: <PromptsPage /> },
  { path: '/settings', label: 'Settings', icon: Settings2, element: <SettingsPage /> },
];

export function AppRoutes() {
  return (
    <HashRouter>
      <Routes>
        <Route element={<AppShell />}>
          <Route index element={<Navigate to="/overview" replace />} />
          {NAV.map((n) => <Route key={n.path} path={n.path} element={n.element} />)}
          <Route path="*" element={<Navigate to="/overview" replace />} />
        </Route>
      </Routes>
    </HashRouter>
  );
}
