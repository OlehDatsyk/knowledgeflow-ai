import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ChevronLeft, ChevronRight, Eye, FileText, MoreHorizontal, Pencil, RefreshCw, Trash2, Upload } from "lucide-react";
import { type FormEvent, useEffect, useState } from "react";
import { Link } from "react-router";
import { toast } from "sonner";
import { FileIcon, QueryError, StatusBadge } from "@/components/common";
import { Button } from "@/components/ui/button";
import {
  ConfirmDialog,
  Dialog,
  DialogContent,
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/overlay";
import { EmptyState, Field, Input, Select, Skeleton } from "@/components/ui/primitives";
import { api, errorMessage } from "@/lib/api";
import { useWorkspace } from "@/lib/auth";
import { useCollections } from "@/lib/hooks";
import type { DocumentItem, KnowledgeBase } from "@/lib/types";
import { formatBytes, formatNumber, timeAgo } from "@/lib/utils";

const PAGE_SIZE = 25;

function EditDocumentDialog({ doc, kb, onClose }: { doc: DocumentItem; kb: KnowledgeBase; onClose: () => void }) {
  const { id, path } = useWorkspace();
  const collections = useCollections(kb.id);
  const queryClient = useQueryClient();
  const [title, setTitle] = useState(doc.title);
  const [collectionId, setCollectionId] = useState(doc.collection_id ?? "");
  const save = useMutation({
    mutationFn: () =>
      api(path(`/documents/${doc.id}`), {
        method: "PATCH",
        body: collectionId ? { title, collection_id: collectionId } : { title, clear_collection: true },
      }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["ws", id] });
      toast.success("Document updated");
      onClose();
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const submit = (e: FormEvent) => {
    e.preventDefault();
    save.mutate();
  };
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent title="Edit document" description={doc.original_filename}>
        <form onSubmit={submit} className="space-y-4">
          <Field label="Title" htmlFor="doc-title">
            <Input id="doc-title" value={title} onChange={(e) => setTitle(e.target.value)} maxLength={300} required />
          </Field>
          <Field label="Collection" htmlFor="doc-collection" hint="Moving a document changes who can see it, based on the collection's visibility.">
            <Select id="doc-collection" value={collectionId} onChange={(e) => setCollectionId(e.target.value)}>
              <option value="">No collection</option>
              {collections.data?.map((c) => (
                <option key={c.id} value={c.id}>
                  {c.name} ({c.visibility})
                </option>
              ))}
            </Select>
          </Field>
          <div className="flex justify-end">
            <Button type="submit" loading={save.isPending} disabled={!title.trim()}>
              Save
            </Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  );
}

function NewVersionDialog({ doc, onClose }: { doc: DocumentItem; onClose: () => void }) {
  const { id, path } = useWorkspace();
  const queryClient = useQueryClient();
  const [file, setFile] = useState<File | null>(null);
  const upload = useMutation({
    mutationFn: () => {
      const form = new FormData();
      form.append("file", file!);
      return api(path(`/documents/${doc.id}/versions`), { form });
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["ws", id] });
      toast.success("New version uploaded. Re-indexing has started.");
      onClose();
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent title="Upload a new version" description={`Replaces the current content of “${doc.title}”. Older versions stay downloadable.`}>
        <div className="space-y-4">
          <Field label="File" htmlFor="version-file" hint={`Must be the same type (${doc.file_type.toUpperCase()}).`}>
            <Input id="version-file" type="file" accept={`.${doc.file_type}`} onChange={(e) => setFile(e.target.files?.[0] ?? null)} />
          </Field>
          <div className="flex justify-end">
            <Button onClick={() => upload.mutate()} loading={upload.isPending} disabled={!file}>
              <Upload /> Upload version
            </Button>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}

export function DocumentsTab({ kb, onUpload }: { kb: KnowledgeBase; onUpload: () => void }) {
  const { id, path, can } = useWorkspace();
  const queryClient = useQueryClient();
  const collections = useCollections(kb.id);
  const [q, setQ] = useState("");
  const [debouncedQ, setDebouncedQ] = useState("");
  const [status, setStatus] = useState("");
  const [fileType, setFileType] = useState("");
  const [collectionId, setCollectionId] = useState("");
  const [page, setPage] = useState(0);
  const [editing, setEditing] = useState<DocumentItem | null>(null);
  const [versioning, setVersioning] = useState<DocumentItem | null>(null);
  const [deleting, setDeleting] = useState<DocumentItem | null>(null);

  useEffect(() => {
    const t = setTimeout(() => {
      setDebouncedQ(q.trim());
      setPage(0);
    }, 300);
    return () => clearTimeout(t);
  }, [q]);

  const params = new URLSearchParams({ knowledge_base_id: kb.id, limit: String(PAGE_SIZE), offset: String(page * PAGE_SIZE) });
  if (debouncedQ) params.set("q", debouncedQ);
  if (status) params.set("status", status);
  if (fileType) params.set("file_type", fileType);
  if (collectionId) params.set("collection_id", collectionId);

  const docs = useQuery({
    queryKey: ["ws", id, "documents", params.toString()],
    queryFn: () => api<{ total: number; items: DocumentItem[] }>(path(`/documents?${params}`)),
    refetchInterval: (query) =>
      query.state.data?.items.some((d) => d.status === "queued" || d.status === "processing") ? 3000 : false,
  });

  // When a document finishes, refresh KB stats too.
  const pendingCount = docs.data?.items.filter((d) => d.status === "queued" || d.status === "processing").length ?? 0;
  useEffect(() => {
    queryClient.invalidateQueries({ queryKey: ["ws", id, "knowledge-base", kb.id] });
  }, [pendingCount, queryClient, id, kb.id]);

  const reindex = useMutation({
    mutationFn: (doc: DocumentItem) => api(path(`/documents/${doc.id}/reindex`), { method: "POST" }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["ws", id, "documents"] });
      toast.success("Re-indexing queued");
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const remove = useMutation({
    mutationFn: (doc: DocumentItem) => api(path(`/documents/${doc.id}`), { method: "DELETE" }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["ws", id] });
      toast.success("Document deleted");
      setDeleting(null);
    },
    onError: (e) => toast.error(errorMessage(e)),
  });

  const total = docs.data?.total ?? 0;
  const pages = Math.max(1, Math.ceil(total / PAGE_SIZE));
  const filtered = Boolean(debouncedQ || status || fileType || collectionId);

  return (
    <div className="space-y-4">
      <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
        <Input placeholder="Search titles and filenames…" value={q} onChange={(e) => setQ(e.target.value)} aria-label="Search documents" />
        <Select value={status} onChange={(e) => (setStatus(e.target.value), setPage(0))} aria-label="Filter by status">
          <option value="">All statuses</option>
          <option value="queued">Queued</option>
          <option value="processing">Processing</option>
          <option value="indexed">Indexed</option>
          <option value="failed">Failed</option>
        </Select>
        <Select value={fileType} onChange={(e) => (setFileType(e.target.value), setPage(0))} aria-label="Filter by file type">
          <option value="">All file types</option>
          {["pdf", "docx", "txt", "md", "csv", "xlsx"].map((t) => (
            <option key={t} value={t}>
              {t.toUpperCase()}
            </option>
          ))}
        </Select>
        <Select value={collectionId} onChange={(e) => (setCollectionId(e.target.value), setPage(0))} aria-label="Filter by collection">
          <option value="">All collections</option>
          {collections.data?.map((c) => (
            <option key={c.id} value={c.id}>
              {c.name}
            </option>
          ))}
        </Select>
      </div>

      {docs.isError && <QueryError error={docs.error} onRetry={() => docs.refetch()} />}
      {docs.isLoading ? (
        <Skeleton className="h-48" />
      ) : docs.data && docs.data.items.length === 0 ? (
        filtered ? (
          <EmptyState title="No documents match these filters" />
        ) : (
          <EmptyState
            icon={<FileText />}
            title="No documents yet"
            description="Upload PDF, DOCX, TXT, Markdown, CSV or XLSX files to build this knowledge base."
            action={
              can("editor") && (
                <Button onClick={onUpload}>
                  <Upload /> Upload documents
                </Button>
              )
            }
          />
        )
      ) : (
        <div className="overflow-x-auto rounded-xl border border-slate-200 bg-white">
          <table className="w-full min-w-[720px] text-sm">
            <thead className="border-b border-slate-200 bg-slate-50 text-left text-xs uppercase tracking-wide text-slate-500">
              <tr>
                <th className="px-4 py-2.5 font-medium">Document</th>
                <th className="px-4 py-2.5 font-medium">Status</th>
                <th className="px-4 py-2.5 font-medium">Collection</th>
                <th className="px-4 py-2.5 text-right font-medium">Size</th>
                <th className="px-4 py-2.5 text-right font-medium">Chunks</th>
                <th className="px-4 py-2.5 font-medium">Added</th>
                <th className="px-2 py-2.5">
                  <span className="sr-only">Actions</span>
                </th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {docs.data?.items.map((doc) => (
                <tr key={doc.id} className="align-top">
                  <td className="max-w-xs px-4 py-3">
                    <Link to={`/app/documents/${doc.id}`} className="flex items-start gap-2 font-medium text-slate-900 hover:text-indigo-700">
                      <FileIcon type={doc.file_type} />
                      <span className="min-w-0 break-words">{doc.title}</span>
                    </Link>
                    <p className="ml-6 truncate text-xs text-slate-500" title={doc.original_filename}>
                      {doc.original_filename}
                    </p>
                    {doc.status === "failed" && doc.status_detail && (
                      <p className="ml-6 mt-1 text-xs text-red-600" role="alert">
                        {doc.status_detail}
                      </p>
                    )}
                    {doc.status === "processing" && doc.status_detail && <p className="ml-6 mt-1 text-xs text-sky-700">{doc.status_detail}</p>}
                  </td>
                  <td className="px-4 py-3">
                    <StatusBadge status={doc.status} detail={doc.status_detail} />
                  </td>
                  <td className="px-4 py-3 text-slate-600">{doc.collection_name ?? <span className="text-slate-400">—</span>}</td>
                  <td className="px-4 py-3 text-right tabular-nums text-slate-600">{formatBytes(doc.size_bytes)}</td>
                  <td className="px-4 py-3 text-right tabular-nums text-slate-600">{formatNumber(doc.chunk_count)}</td>
                  <td className="whitespace-nowrap px-4 py-3 text-slate-500">{timeAgo(doc.created_at)}</td>
                  <td className="px-2 py-2">
                    <DropdownMenu>
                      <DropdownMenuTrigger asChild>
                        <Button variant="ghost" size="icon" aria-label={`Actions for ${doc.title}`}>
                          <MoreHorizontal />
                        </Button>
                      </DropdownMenuTrigger>
                      <DropdownMenuContent align="end">
                        <DropdownMenuItem asChild>
                          <Link to={`/app/documents/${doc.id}`}>
                            <Eye /> Open
                          </Link>
                        </DropdownMenuItem>
                        {can("editor") && (
                          <>
                            <DropdownMenuItem onSelect={() => setEditing(doc)}>
                              <Pencil /> Rename or move
                            </DropdownMenuItem>
                            <DropdownMenuItem onSelect={() => setVersioning(doc)}>
                              <Upload /> Upload new version
                            </DropdownMenuItem>
                            <DropdownMenuItem
                              disabled={doc.status === "queued" || doc.status === "processing"}
                              onSelect={() => reindex.mutate(doc)}
                            >
                              <RefreshCw /> {doc.status === "failed" ? "Retry processing" : "Re-index"}
                            </DropdownMenuItem>
                            <DropdownMenuSeparator />
                            <DropdownMenuItem className="text-red-600" onSelect={() => setDeleting(doc)}>
                              <Trash2 /> Delete
                            </DropdownMenuItem>
                          </>
                        )}
                      </DropdownMenuContent>
                    </DropdownMenu>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {total > PAGE_SIZE && (
        <div className="flex items-center justify-between text-sm text-slate-600">
          <span>
            {page * PAGE_SIZE + 1}–{Math.min(total, (page + 1) * PAGE_SIZE)} of {formatNumber(total)}
          </span>
          <div className="flex gap-2">
            <Button variant="outline" size="sm" disabled={page === 0} onClick={() => setPage((p) => p - 1)}>
              <ChevronLeft /> Previous
            </Button>
            <Button variant="outline" size="sm" disabled={page + 1 >= pages} onClick={() => setPage((p) => p + 1)}>
              Next <ChevronRight />
            </Button>
          </div>
        </div>
      )}

      {editing && <EditDocumentDialog doc={editing} kb={kb} onClose={() => setEditing(null)} />}
      {versioning && <NewVersionDialog doc={versioning} onClose={() => setVersioning(null)} />}
      <ConfirmDialog
        open={deleting !== null}
        onOpenChange={(o) => !o && setDeleting(null)}
        title="Delete document?"
        description={`“${deleting?.title}”, all its versions, chunks and embeddings will be permanently deleted. Past chat answers keep their text but their citations will no longer open.`}
        loading={remove.isPending}
        onConfirm={() => deleting && remove.mutate(deleting)}
      />
    </div>
  );
}
