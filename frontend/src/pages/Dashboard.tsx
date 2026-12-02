import { useQuery } from "@tanstack/react-query";
import { AlertTriangle, BookOpen, CheckCircle2, FileText, Loader2, MessageSquare, Plus, Upload } from "lucide-react";
import { Link } from "react-router";
import { actionLabel, QueryError, StatCard } from "@/components/common";
import { Button } from "@/components/ui/button";
import { Alert, Card, CardContent, CardHeader, CardTitle, EmptyState, PageHeader, Progress, Skeleton } from "@/components/ui/primitives";
import { api } from "@/lib/api";
import { useAuth, useWorkspace } from "@/lib/auth";
import { useDocumentTitle } from "@/lib/hooks";
import type { UsageSummary } from "@/lib/types";
import { formatBytes, formatNumber, timeAgo } from "@/lib/utils";

interface DashboardData {
  totals: {
    documents: number;
    knowledge_bases: number;
    processing: number;
    indexed: number;
    failed: number;
    questions_asked: number;
    my_questions: number;
  };
  storage: { used_bytes: number; limit_bytes: number };
  knowledge_bases: { id: string; name: string; documents: number; storage_bytes: number; chunks: number; queries: number; embedding_model: string }[];
  recent_activity: { action: string; actor_email: string | null; target_type: string; details: Record<string, string>; created_at: string }[];
}

export default function DashboardPage() {
  useDocumentTitle("Dashboard");
  const { user } = useAuth();
  const { id, path, can, workspace } = useWorkspace();
  const dash = useQuery({
    queryKey: ["ws", id, "dashboard"],
    queryFn: () => api<DashboardData>(path("/dashboard")),
    refetchInterval: (q) => ((q.state.data?.totals.processing ?? 0) > 0 ? 4000 : false),
  });
  const usage = useQuery({ queryKey: ["ws", id, "usage"], queryFn: () => api<UsageSummary>(`/api/workspaces/${id}/usage`) });
  const warnings = usage.data?.metrics.filter((m) => m.warning) ?? [];
  const d = dash.data;

  return (
    <>
      <PageHeader
        title={`Hello${user?.full_name ? `, ${user.full_name.split(" ")[0]}` : ""}`}
        description={`Overview of ${workspace.name}.`}
        actions={
          <>
            <Button variant="outline" asChild>
              <Link to="/app/chat">
                <MessageSquare /> Ask a question
              </Link>
            </Button>
            {can("editor") && (
              <Button asChild>
                <Link to="/app/knowledge-bases?create=1">
                  <Plus /> New knowledge base
                </Link>
              </Button>
            )}
          </>
        }
      />

      {warnings.map((m) => (
        <Alert key={m.key} tone={m.exceeded ? "error" : "warning"} className="mb-4" title={m.exceeded ? `${m.label} limit reached` : `${m.label} is above ${Math.round((usage.data?.warning_ratio ?? 0.8) * 100)}%`}>
          {m.unit === "bytes" ? `${formatBytes(m.used)} of ${formatBytes(m.limit)}` : `${formatNumber(m.used)} of ${formatNumber(m.limit)} ${m.unit}`} used ({m.period}).
        </Alert>
      ))}

      {dash.isError && <QueryError error={dash.error} onRetry={() => dash.refetch()} />}

      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        {d ? (
          <>
            <StatCard label="Documents" value={formatNumber(d.totals.documents)} icon={<FileText />} hint={`${formatNumber(d.totals.indexed)} indexed`} />
            <StatCard label="Knowledge bases" value={formatNumber(d.totals.knowledge_bases)} icon={<BookOpen />} />
            <StatCard
              label="Processing"
              value={formatNumber(d.totals.processing)}
              icon={d.totals.processing ? <Loader2 className="animate-spin" /> : <CheckCircle2 />}
              hint={d.totals.failed ? <span className="text-red-600">{d.totals.failed} failed</span> : "No failures"}
            />
            <StatCard label="Questions asked" value={formatNumber(d.totals.questions_asked)} icon={<MessageSquare />} hint={`${formatNumber(d.totals.my_questions)} by you`} />
          </>
        ) : (
          Array.from({ length: 4 }).map((_, i) => <Skeleton key={i} className="h-28" />)
        )}
      </div>

      <div className="mt-6 grid gap-6 lg:grid-cols-3">
        <Card className="lg:col-span-2">
          <CardHeader>
            <CardTitle>Knowledge bases</CardTitle>
          </CardHeader>
          <CardContent>
            {!d ? (
              <Skeleton className="h-32" />
            ) : d.knowledge_bases.length === 0 ? (
              <EmptyState
                icon={<BookOpen />}
                title="No knowledge bases yet"
                description="Create a knowledge base, upload a few documents, then ask questions about them."
                action={
                  can("editor") && (
                    <Button asChild>
                      <Link to="/app/knowledge-bases?create=1">
                        <Plus /> Create knowledge base
                      </Link>
                    </Button>
                  )
                }
              />
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full text-sm">
                  <thead className="text-left text-xs uppercase tracking-wide text-slate-500">
                    <tr>
                      <th className="py-2 pr-3 font-medium">Name</th>
                      <th className="py-2 pr-3 text-right font-medium">Docs</th>
                      <th className="py-2 pr-3 text-right font-medium">Chunks</th>
                      <th className="py-2 pr-3 text-right font-medium">Storage</th>
                      <th className="py-2 text-right font-medium">Queries</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {d.knowledge_bases.map((kb) => (
                      <tr key={kb.id}>
                        <td className="py-2.5 pr-3">
                          <Link to={`/app/knowledge-bases/${kb.id}`} className="font-medium text-slate-900 hover:text-indigo-700">
                            {kb.name}
                          </Link>
                          <div className="text-xs text-slate-500">{kb.embedding_model}</div>
                        </td>
                        <td className="py-2.5 pr-3 text-right tabular-nums">{formatNumber(kb.documents)}</td>
                        <td className="py-2.5 pr-3 text-right tabular-nums">{formatNumber(kb.chunks)}</td>
                        <td className="py-2.5 pr-3 text-right tabular-nums">{formatBytes(kb.storage_bytes)}</td>
                        <td className="py-2.5 text-right tabular-nums">{formatNumber(kb.queries)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </CardContent>
        </Card>

        <div className="space-y-6">
          <Card>
            <CardHeader>
              <CardTitle>Storage</CardTitle>
            </CardHeader>
            <CardContent>
              {d ? (
                <>
                  <Progress
                    label="Storage used"
                    value={d.storage.limit_bytes ? d.storage.used_bytes / d.storage.limit_bytes : 0}
                    tone={d.storage.used_bytes >= d.storage.limit_bytes ? "red" : d.storage.used_bytes / d.storage.limit_bytes >= 0.8 ? "amber" : "indigo"}
                  />
                  <p className="mt-2 text-sm text-slate-600">
                    {formatBytes(d.storage.used_bytes)} of {formatBytes(d.storage.limit_bytes)}
                  </p>
                  <Link to="/app/settings/workspace?tab=usage" className="mt-2 inline-block text-sm text-indigo-700 hover:underline">
                    View all usage
                  </Link>
                </>
              ) : (
                <Skeleton className="h-10" />
              )}
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <CardTitle>Recent activity</CardTitle>
            </CardHeader>
            <CardContent>
              {!d ? (
                <Skeleton className="h-24" />
              ) : d.recent_activity.length === 0 ? (
                <p className="text-sm text-slate-500">Nothing yet.</p>
              ) : (
                <ul className="space-y-3">
                  {d.recent_activity.map((a, i) => (
                    <li key={i} className="text-sm">
                      <p className="text-slate-700">
                        <span className="font-medium text-slate-900">{a.actor_email ?? "System"}</span> {actionLabel(a.action)}
                        {(a.details.title || a.details.filename || a.details.name) && (
                          <span className="text-slate-500"> · {a.details.title || a.details.filename || a.details.name}</span>
                        )}
                      </p>
                      <p className="text-xs text-slate-400">{timeAgo(a.created_at)}</p>
                    </li>
                  ))}
                </ul>
              )}
            </CardContent>
          </Card>

          {d && d.totals.failed > 0 && (
            <Alert tone="warning" title="Some documents failed to process">
              <span className="flex items-center gap-1">
                <AlertTriangle className="size-4" /> Open the knowledge base to see the error and retry.
              </span>
            </Alert>
          )}
          {d && d.totals.documents === 0 && d.knowledge_bases.length > 0 && can("editor") && (
            <Button variant="outline" className="w-full" asChild>
              <Link to={`/app/knowledge-bases/${d.knowledge_bases[0].id}?tab=upload`}>
                <Upload /> Upload your first documents
              </Link>
            </Button>
          )}
        </div>
      </div>
    </>
  );
}
