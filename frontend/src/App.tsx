import { Loader2 } from "lucide-react";
import type { ReactNode } from "react";
import { Navigate, Route, Routes, useLocation } from "react-router";
import AppShell from "./components/AppShell";
import { useAuth } from "./lib/auth";
import AISettingsPage from "./pages/AISettings";
import AnalyticsPage from "./pages/Analytics";
import { ForgotPasswordPage, LoginPage, RegisterPage, ResetPasswordPage } from "./pages/Auth";
import ChatPage from "./pages/Chat";
import DashboardPage from "./pages/Dashboard";
import DocumentViewerPage from "./pages/DocumentViewer";
import KnowledgeBaseDetailPage from "./pages/KnowledgeBaseDetail";
import KnowledgeBasesPage from "./pages/KnowledgeBases";
import LandingPage from "./pages/Landing";
import NotFoundPage from "./pages/NotFound";
import ProfilePage from "./pages/Profile";
import SearchPage from "./pages/Search";
import WorkspaceSettingsPage from "./pages/WorkspaceSettings";

function FullScreenLoader() {
  return (
    <div className="flex min-h-screen items-center justify-center text-slate-500" role="status" aria-label="Loading">
      <Loader2 className="size-6 animate-spin" />
    </div>
  );
}

function RequireAuth({ children }: { children: ReactNode }) {
  const { status } = useAuth();
  const location = useLocation();
  if (status === "loading") return <FullScreenLoader />;
  if (status === "anonymous") {
    return <Navigate to={`/login?next=${encodeURIComponent(location.pathname + location.search)}`} replace />;
  }
  return <>{children}</>;
}

function GuestOnly({ children }: { children: ReactNode }) {
  const { status } = useAuth();
  if (status === "loading") return <FullScreenLoader />;
  if (status === "authenticated") return <Navigate to="/app" replace />;
  return <>{children}</>;
}

export default function App() {
  return (
    <Routes>
      <Route path="/" element={<LandingPage />} />
      <Route path="/login" element={<GuestOnly><LoginPage /></GuestOnly>} />
      <Route path="/register" element={<GuestOnly><RegisterPage /></GuestOnly>} />
      <Route path="/forgot-password" element={<GuestOnly><ForgotPasswordPage /></GuestOnly>} />
      <Route path="/reset-password" element={<ResetPasswordPage />} />
      <Route
        path="/app"
        element={
          <RequireAuth>
            <AppShell />
          </RequireAuth>
        }
      >
        <Route index element={<DashboardPage />} />
        <Route path="knowledge-bases" element={<KnowledgeBasesPage />} />
        <Route path="knowledge-bases/:kbId" element={<KnowledgeBaseDetailPage />} />
        <Route path="documents/:documentId" element={<DocumentViewerPage />} />
        <Route path="chat" element={<ChatPage />} />
        <Route path="chat/:conversationId" element={<ChatPage />} />
        <Route path="search" element={<SearchPage />} />
        <Route path="analytics" element={<AnalyticsPage />} />
        <Route path="settings/ai" element={<AISettingsPage />} />
        <Route path="settings/workspace" element={<WorkspaceSettingsPage />} />
        <Route path="profile" element={<ProfilePage />} />
        <Route path="*" element={<NotFoundPage inApp />} />
      </Route>
      <Route path="*" element={<NotFoundPage />} />
    </Routes>
  );
}
