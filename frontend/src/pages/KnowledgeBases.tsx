import { useMutation, useQueryClient } from "@tanstack/react-query";
import { BookOpen, FileText, Plus } from "lucide-react";
import { type FormEvent, useEffect, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router";
import { toast } from "sonner";
import { QueryError } from "@/components/common";
import { chunkingError, defaultIndexConfig, type IndexConfig, IndexSettingsFields } from "@/components/IndexSettingsFields";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent } from "@/components/ui/overlay";
import { Badge, Card, EmptyState, Field, Input, PageHeader, Skeleton, Textarea } from "@/components/ui/primitives";
import { api, errorMessage } from "@/lib/api";
import { useWorkspace } from "@/lib/auth";
import { useAISettings, useDocumentTitle, useKnowledgeBases } from "@/lib/hooks";
import type { KnowledgeBase } from "@/lib/types";
import { formatBytes, formatNumber, pluralize, timeAgo } from "@/lib/utils";

function CreateKnowledgeBaseDialog({ open, onOpenChange }: { open: boolean; onOpenChange: (o: boolean) => void }) {
  const { id, path } = useWorkspace();
  const settings = useAISettings();
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [index, setIndex] = useState<IndexConfig>(defaultIndexConfig(undefined));
  const [touched, setTouched] = useState(false);

  useEffect(() => {
    if (settings.data && !touched) setIndex(defaultIndexConfig(settings.data));
  }, [settings.data, touched]);

  const create = useMutation({
    mutationFn: () => api<KnowledgeBase>(path("/knowledge-bases"), { body: { name, description, ...index } }),
    onSuccess: (kb) => {
      queryClient.invalidateQueries({ queryKey: ["ws", id] });
      toast.success(`Knowledge base “${kb.name}” created`);
      onOpenChange(false);
      navigate(`/app/knowledge-bases/${kb.id}?tab=upload`);
    },
    onError: (e) => toast.error(errorMessage(e)),
  });

  const submit = (e: FormEvent) => {
    e.preventDefault();
    create.mutate();
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent title="New knowledge base" description="Group related documents and choose how they are indexed." className="max-w-2xl">
        <form onSubmit={submit} className="space-y-4">
          <Field label="Name" htmlFor="kb-name">
            <Input id="kb-name" value={name} onChange={(e) => setName(e.target.value)} maxLength={120} required autoFocus />
          </Field>
          <Field label="Description" htmlFor="kb-desc">
            <Textarea id="kb-desc" value={description} onChange={(e) => setDescription(e.target.value)} maxLength={2000} />
          </Field>
          <fieldset className="rounded-lg border border-slate-200 p-4">
            <legend className="px-1 text-sm font-medium text-slate-700">Indexing</legend>
            <IndexSettingsFields
              idPrefix="kb-new"
              value={index}
              settings={settings.data}
              onChange={(v) => {
                setTouched(true);
                setIndex(v);
              }}
            />
          </fieldset>
          <div className="flex justify-end">
            <Button type="submit" loading={create.isPending} disabled={!name.trim() || chunkingError(index) !== null}>
              Create knowledge base
            </Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  );
}

export default function KnowledgeBasesPage() {
  useDocumentTitle("Knowledge bases");
  const { can } = useWorkspace();
  const kbs = useKnowledgeBases();
  const [params, setParams] = useSearchParams();
  const [open, setOpen] = useState(params.get("create") === "1" && can("editor"));
  const [filter, setFilter] = useState("");

  const onOpenChange = (o: boolean) => {
    setOpen(o);
    if (!o && params.has("create")) {
      params.delete("create");
      setParams(params, { replace: true });
    }
  };

  const items = (kbs.data ?? []).filter((kb) => kb.name.toLowerCase().includes(filter.trim().toLowerCase()));

  return (
    <>
      <PageHeader
        title="Knowledge bases"
        description="Each knowledge base has its own embedding model, chunking and retrieval settings."
        actions={
          can("editor") && (
            <Button onClick={() => setOpen(true)}>
              <Plus /> New knowledge base
            </Button>
          )
        }
      />
      {kbs.isError && <QueryError error={kbs.error} onRetry={() => kbs.refetch()} />}
      {kbs.data && kbs.data.length > 6 && (
        <Input className="mb-4 max-w-xs" placeholder="Filter by name…" value={filter} onChange={(e) => setFilter(e.target.value)} aria-label="Filter knowledge bases" />
      )}
      {kbs.isLoading ? (
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {Array.from({ length: 3 }).map((_, i) => (
            <Skeleton key={i} className="h-40" />
          ))}
        </div>
      ) : kbs.data?.length === 0 ? (
        <EmptyState
          icon={<BookOpen />}
          title="No knowledge bases yet"
          description={can("editor") ? "Create one to start uploading documents." : "An editor needs to create a knowledge base first."}
          action={
            can("editor") && (
              <Button onClick={() => setOpen(true)}>
                <Plus /> Create knowledge base
              </Button>
            )
          }
        />
      ) : (
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {items.map((kb) => (
            <Link key={kb.id} to={`/app/knowledge-bases/${kb.id}`} className="group">
              <Card className="h-full p-5 transition-shadow group-hover:shadow-md">
                <div className="flex items-start justify-between gap-2">
                  <h2 className="font-semibold text-slate-900 group-hover:text-indigo-700">{kb.name}</h2>
                  {(kb.stats.by_status.processing ?? 0) + (kb.stats.by_status.queued ?? 0) > 0 && <Badge tone="blue">Indexing</Badge>}
                  {(kb.stats.by_status.failed ?? 0) > 0 && <Badge tone="red">{kb.stats.by_status.failed} failed</Badge>}
                </div>
                <p className="mt-1 line-clamp-2 min-h-10 text-sm text-slate-500">{kb.description || "No description"}</p>
                <div className="mt-4 flex flex-wrap gap-x-4 gap-y-1 text-xs text-slate-500">
                  <span className="inline-flex items-center gap-1">
                    <FileText className="size-3.5" /> {pluralize(kb.stats.documents, "document")}
                  </span>
                  <span>{formatNumber(kb.stats.chunks)} chunks</span>
                  <span>{formatBytes(kb.stats.storage_bytes)}</span>
                </div>
                <div className="mt-3 flex items-center justify-between text-xs text-slate-400">
                  <span className="truncate">{kb.embedding_model}</span>
                  <span>Updated {timeAgo(kb.updated_at)}</span>
                </div>
              </Card>
            </Link>
          ))}
        </div>
      )}
      {can("editor") && <CreateKnowledgeBaseDialog open={open} onOpenChange={onOpenChange} />}
    </>
  );
}
