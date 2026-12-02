import { AlertTriangle, CheckCircle2, Clock, FileSpreadsheet, FileText, FileType, Loader2, RefreshCw } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Alert, Badge } from "@/components/ui/primitives";
import { errorMessage } from "@/lib/api";
import type { DocumentStatus } from "@/lib/types";

export function StatusBadge({ status, detail }: { status: DocumentStatus; detail?: string }) {
  const map = {
    queued: { tone: "neutral" as const, icon: <Clock />, label: "Queued" },
    processing: { tone: "blue" as const, icon: <Loader2 className="animate-spin" />, label: "Processing" },
    indexed: { tone: "green" as const, icon: <CheckCircle2 />, label: "Indexed" },
    failed: { tone: "red" as const, icon: <AlertTriangle />, label: "Failed" },
  }[status];
  return (
    <Badge tone={map.tone} title={detail || undefined}>
      {map.icon}
      {map.label}
    </Badge>
  );
}

export function FileIcon({ type, className }: { type: string; className?: string }) {
  if (type === "csv" || type === "xlsx") return <FileSpreadsheet className={className ?? "size-4 text-emerald-600"} aria-hidden />;
  if (type === "pdf") return <FileType className={className ?? "size-4 text-red-600"} aria-hidden />;
  return <FileText className={className ?? "size-4 text-slate-500"} aria-hidden />;
}

export function QueryError({ error, onRetry }: { error: unknown; onRetry?: () => void }) {
  return (
    <Alert tone="error" title="Could not load data">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span>{errorMessage(error)}</span>
        {onRetry && (
          <Button size="sm" variant="outline" onClick={onRetry}>
            <RefreshCw /> Retry
          </Button>
        )}
      </div>
    </Alert>
  );
}

export function StatCard({ label, value, hint, icon }: { label: string; value: React.ReactNode; hint?: React.ReactNode; icon?: React.ReactNode }) {
  return (
    <div className="rounded-xl border border-slate-200 bg-white p-4">
      <div className="flex items-center justify-between text-sm text-slate-500">
        <span>{label}</span>
        {icon && <span className="text-slate-400 [&_svg]:size-4">{icon}</span>}
      </div>
      <div className="mt-2 text-2xl font-semibold tabular-nums text-slate-900">{value}</div>
      {hint && <div className="mt-1 text-xs text-slate-500">{hint}</div>}
    </div>
  );
}

/** Simple accessible horizontal bar list (no chart library needed). */
export function BarList({ items, format = (n: number) => String(n), empty = "No data yet." }: {
  items: { label: string; value: number; sub?: string }[];
  format?: (n: number) => string;
  empty?: string;
}) {
  const max = Math.max(1, ...items.map((i) => i.value));
  if (!items.length) return <p className="text-sm text-slate-500">{empty}</p>;
  return (
    <ul className="space-y-2.5">
      {items.map((item) => (
        <li key={item.label}>
          <div className="flex items-baseline justify-between gap-2 text-sm">
            <span className="min-w-0 truncate text-slate-700" title={item.label}>
              {item.label}
              {item.sub && <span className="ml-1 text-xs text-slate-400">{item.sub}</span>}
            </span>
            <span className="shrink-0 tabular-nums text-slate-900">{format(item.value)}</span>
          </div>
          <div className="mt-1 h-1.5 rounded-full bg-slate-100" aria-hidden>
            <div className="h-full rounded-full bg-indigo-500" style={{ width: `${(item.value / max) * 100}%` }} />
          </div>
        </li>
      ))}
    </ul>
  );
}

export function actionLabel(action: string): string {
  const labels: Record<string, string> = {
    "document.uploaded": "uploaded a document",
    "document.deleted": "deleted a document",
    "document.updated": "updated a document",
    "document.reindex": "re-indexed a document",
    "document.version_uploaded": "uploaded a new version",
    "document.download_url": "opened a document file",
    "knowledge_base.created": "created a knowledge base",
    "knowledge_base.updated": "updated a knowledge base",
    "knowledge_base.deleted": "deleted a knowledge base",
    "knowledge_base.reindex": "re-indexed a knowledge base",
    "collection.created": "created a collection",
    "collection.updated": "updated a collection",
    "collection.deleted": "deleted a collection",
    "member.added": "added a member",
    "member.role_changed": "changed a member's role",
    "member.removed": "removed a member",
    "workspace.created": "created the workspace",
    "workspace.updated": "updated the workspace",
    "workspace.ownership_transferred": "transferred ownership",
    "ai.credential_set": "saved an AI key",
    "ai.credential_deleted": "removed an AI key",
    "ai.credential_tested": "tested an AI key",
    "ai.generation_configured": "changed the answer model",
    "ai.embedding_defaults": "changed embedding defaults",
  };
  return labels[action] ?? action.replace(/[._]/g, " ");
}
