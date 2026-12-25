import { useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useState } from "react";
import { Navigate, Route, Routes, useLocation, useNavigate } from "react-router";
import { Button, Loading, Notice, useFeedback } from "./components/ui";
import { logout, restoreSession, setSignedOutHandler, type User } from "./lib/api";
import { AgentsPage } from "./pages/agents";
import { AnalyticsPage } from "./pages/analytics";
import { ApprovalsPage } from "./pages/approvals";
import { ForgotPage, LoginPage, RegisterPage, ResetPage, VerifyPage } from "./pages/auth";
import { DashboardPage } from "./pages/dashboard";
import { EditorPage } from "./pages/editor";
import { ExecutionPage } from "./pages/execution";
import { ExecutionsPage } from "./pages/executions";
import { KnowledgePage } from "./pages/knowledge";
import { WorkspaceLayout } from "./pages/layout";
import { SettingsPage } from "./pages/settings";
import { TeamPage } from "./pages/team";
import { NewWorkflowPage, WorkflowsPage } from "./pages/workflows";
import { InvitePage, WorkspacesPage } from "./pages/workspaces";

export function App() {
  const [user, setUser] = useState<User | null>();
  const [problem, setProblem] = useState<string>();
  const queries = useQueryClient();
  const navigate = useNavigate();
  const location = useLocation();
  const { toast } = useFeedback();

  const restore = useCallback(() => {
    setProblem(undefined);
    restoreSession().then(setUser, (error: Error) => setProblem(error.message));
  }, []);
  useEffect(restore, [restore]);

  const forget = useCallback(() => {
    queries.clear(); // the next person on this device must not see cached data
    setUser(null);
  }, [queries]);
  useEffect(() => {
    setSignedOutHandler(() => {
      forget();
      toast("Your session ended. Sign in again.", "fail");
    });
  }, [forget, toast]);

  const signOut = async () => {
    try {
      await logout();
      forget();
      navigate("/login");
    } catch (error) {
      toast((error as Error).message, "fail");
    }
  };

  if (problem) {
    return <div className="mx-auto mt-24 max-w-lg px-4"><Notice tone="fail" actions={<Button onClick={restore}>Try again</Button>}>{problem}</Notice></div>;
  }
  if (user === undefined) return <Loading />;

  if (!user) {
    return (
      <Routes>
        <Route path="/login" element={<LoginPage onSignedIn={setUser} />} />
        <Route path="/register" element={<RegisterPage onSignedIn={setUser} />} />
        <Route path="/forgot-password" element={<ForgotPage />} />
        <Route path="/reset-password" element={<ResetPage />} />
        <Route path="/verify-email" element={<VerifyPage />} />
        <Route path="*" element={<Navigate to="/login" replace state={{ from: location.pathname + location.hash }} />} />
      </Routes>
    );
  }
  return (
    <Routes>
      <Route path="/" element={<WorkspacesPage user={user} onSignOut={signOut} />} />
      <Route path="/verify-email" element={<VerifyPage />} />
      <Route path="/reset-password" element={<ResetPage />} />
      <Route path="/invite" element={<InvitePage />} />
      <Route path="/w/:workspaceId" element={<WorkspaceLayout user={user} onSignOut={signOut} />}>
        <Route index element={<DashboardPage />} />
        <Route path="workflows" element={<WorkflowsPage />} />
        <Route path="workflows/new" element={<NewWorkflowPage />} />
        <Route path="workflows/:workflowId" element={<EditorPage />} />
        <Route path="executions" element={<ExecutionsPage />} />
        <Route path="executions/:executionId" element={<ExecutionPage />} />
        <Route path="approvals" element={<ApprovalsPage />} />
        <Route path="agents" element={<AgentsPage />} />
        <Route path="knowledge" element={<KnowledgePage />} />
        <Route path="analytics" element={<AnalyticsPage />} />
        <Route path="team" element={<TeamPage />} />
        <Route path="settings" element={<SettingsPage />} />
      </Route>
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  );
}
