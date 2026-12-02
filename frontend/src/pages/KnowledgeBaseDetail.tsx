import { useQuery } from "@tanstack/react-query";
import { ChevronLeft, FileText, FolderTree, MessageSquare, Settings, Upload } from "lucide-react";
import { Link, useParams, useSearchParams } from "react-router";
import { QueryError } from "@/components/common";
import { CollectionsTab } from "@/components/kb/CollectionsTab";
import { DocumentsTab } from "@/components/kb/DocumentsTab";
import { SettingsTab } from "@/components/kb/SettingsTab";
import { UploadTab } from "@/components/kb/UploadTab";
import { Button } from "@/components/ui/button";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/overlay";
import { Badge, PageHeader, Skeleton } from "@/components/ui/primitives";
import { api } from "@/lib/api";
import { useWorkspace } from "@/lib/auth";
import { useDocumentTitle } from "@/lib/hooks";
import type { KnowledgeBase } from "@/lib/types";
import { formatBytes, formatNumber, pluralize } from "@/lib/utils";

const TABS = ["documents", "upload", "collections", "settings"] as const;
type Tab = (typeof TABS)[number];

export default function KnowledgeBaseDetailPage() {
  const { kbId = "" } = useParams();
  const { id, path, can } = useWorkspace();
  const [params, setParams] = useSearchParams();
  const kb = useQuery({
    queryKey: ["ws", id, "knowledge-base", kbId],
    queryFn: () => api<KnowledgeBase>(path(`/knowledge-bases/${kbId}`)),
  });
  useDocumentTitle(kb.data?.name ?? "Knowledge base");

  const requested = params.get("tab") as Tab | null;
  const tab: Tab = requested && TABS.includes(requested) && (requested !== "upload" || can("editor")) ? requested : "documents";
  const setTab = (t: string) => {
    const next = new URLSearchParams(params);
    next.set("tab", t);
    setParams(next, { replace: true });
  };

  if (kb.isError) {
    return (
      <>
        <Link to="/app/knowledge-bases" className="mb-4 inline-flex items-center gap-1 text-sm text-slate-500 hover:text-slate-900">
          <ChevronLeft className="size-4" /> Knowledge bases
        </Link>
        <QueryError error={kb.error} onRetry={() => kb.refetch()} />
      </>
    );
  }
  if (!kb.data) return <Skeleton className="h-64" />;
  const k = kb.data;
  const pending = (k.stats.by_status.queued ?? 0) + (k.stats.by_status.processing ?? 0);

  return (
    <>
      <Link to="/app/knowledge-bases" className="mb-3 inline-flex items-center gap-1 text-sm text-slate-500 hover:text-slate-900">
        <ChevronLeft className="size-4" /> Knowledge bases
      </Link>
      <PageHeader
        title={k.name}
        description={
          <span className="flex flex-wrap items-center gap-x-3 gap-y-1">
            {k.description && <span>{k.description}</span>}
            <span>{pluralize(k.stats.documents, "document")}</span>
            <span>{formatNumber(k.stats.chunks)} chunks</span>
            <span>{formatBytes(k.stats.storage_bytes)}</span>
            <Badge tone="indigo">
              {k.embedding_model} · {k.embedding_dimensions}d
            </Badge>
            {pending > 0 && <Badge tone="blue">{pending} indexing</Badge>}
          </span>
        }
        actions={
          <Button variant="outline" asChild>
            <Link to={`/app/chat?kb=${k.id}`}>
              <MessageSquare /> Chat with this knowledge base
            </Link>
          </Button>
        }
      />
      <Tabs value={tab} onValueChange={setTab}>
        <TabsList>
          <TabsTrigger value="documents">
            <FileText /> Documents
          </TabsTrigger>
          {can("editor") && (
            <TabsTrigger value="upload">
              <Upload /> Upload
            </TabsTrigger>
          )}
          <TabsTrigger value="collections">
            <FolderTree /> Collections
          </TabsTrigger>
          <TabsTrigger value="settings">
            <Settings /> Settings
          </TabsTrigger>
        </TabsList>
        <TabsContent value="documents">
          <DocumentsTab kb={k} onUpload={() => setTab("upload")} />
        </TabsContent>
        {can("editor") && (
          <TabsContent value="upload">
            <UploadTab kb={k} onDone={() => setTab("documents")} />
          </TabsContent>
        )}
        <TabsContent value="collections">
          <CollectionsTab kb={k} />
        </TabsContent>
        <TabsContent value="settings">
          <SettingsTab kb={k} />
        </TabsContent>
      </Tabs>
    </>
  );
}
