import { useMutation, useQueryClient } from "@tanstack/react-query";
import { RefreshCw, Trash2 } from "lucide-react";
import { type FormEvent, useState } from "react";
import { useNavigate } from "react-router";
import { toast } from "sonner";
import { chunkingError, type IndexConfig, IndexSettingsFields } from "@/components/IndexSettingsFields";
import { Button } from "@/components/ui/button";
import { ConfirmDialog, Dialog, DialogContent } from "@/components/ui/overlay";
import { Alert, Card, CardContent, CardDescription, CardHeader, CardTitle, Field, Input, Textarea } from "@/components/ui/primitives";
import { api, errorMessage } from "@/lib/api";
import { useWorkspace } from "@/lib/auth";
import { useAISettings } from "@/lib/hooks";
import type { KnowledgeBase } from "@/lib/types";
import { pluralize } from "@/lib/utils";

function ReindexDialog({ kb, onClose }: { kb: KnowledgeBase; onClose: () => void }) {
  const { id, path } = useWorkspace();
  const settings = useAISettings();
  const queryClient = useQueryClient();
  const [index, setIndex] = useState<IndexConfig>({
    embedding_provider: kb.embedding_provider,
    embedding_model: kb.embedding_model,
    embedding_dimensions: kb.embedding_dimensions,
    chunk_size: kb.chunk_size,
    chunk_overlap: kb.chunk_overlap,
  });
  const reindex = useMutation({
    mutationFn: () => api<{ queued_documents: number }>(path(`/knowledge-bases/${kb.id}/reindex`), { body: index }),
    onSuccess: (res) => {
      queryClient.invalidateQueries({ queryKey: ["ws", id] });
      toast.success(`Re-indexing ${pluralize(res.queued_documents, "document")}`);
      onClose();
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const external = index.embedding_provider !== "local";
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent
        title="Re-index knowledge base"
        description="Rebuilds chunks and embeddings for every document. Search keeps using the old index for each document until its new index is ready."
        className="max-w-2xl"
      >
        <div className="space-y-4">
          <IndexSettingsFields idPrefix="kb-reindex" value={index} onChange={setIndex} settings={settings.data} />
          {external && kb.stats.chunks > 0 && (
            <Alert tone="warning">
              Re-embedding about {kb.stats.chunks.toLocaleString()} chunks with {index.embedding_provider} uses paid API calls billed to the
              configured key.
            </Alert>
          )}
          <div className="flex justify-end">
            <Button onClick={() => reindex.mutate()} loading={reindex.isPending} disabled={chunkingError(index) !== null}>
              <RefreshCw /> Re-index {pluralize(kb.stats.documents, "document")}
            </Button>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}

export function SettingsTab({ kb }: { kb: KnowledgeBase }) {
  const { id, path, can } = useWorkspace();
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const editable = can("editor");
  const [name, setName] = useState(kb.name);
  const [description, setDescription] = useState(kb.description);
  const [topK, setTopK] = useState(kb.top_k);
  const [threshold, setThreshold] = useState(kb.similarity_threshold);
  const [hybrid, setHybrid] = useState(kb.hybrid_search);
  const [rerank, setRerank] = useState(kb.rerank);
  const [maxContext, setMaxContext] = useState(kb.max_context_chars);
  const [reindexing, setReindexing] = useState(false);
  const [deleting, setDeleting] = useState(false);

  const save = useMutation({
    mutationFn: () =>
      api(path(`/knowledge-bases/${kb.id}`), {
        method: "PATCH",
        body: { name, description, top_k: topK, similarity_threshold: threshold, hybrid_search: hybrid, rerank, max_context_chars: maxContext },
      }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["ws", id] });
      toast.success("Settings saved");
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const remove = useMutation({
    mutationFn: () => api(path(`/knowledge-bases/${kb.id}`), { method: "DELETE" }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["ws", id] });
      toast.success("Knowledge base deleted");
      navigate("/app/knowledge-bases");
    },
    onError: (e) => toast.error(errorMessage(e)),
  });

  const submit = (e: FormEvent) => {
    e.preventDefault();
    save.mutate();
  };
  const invalid = !name.trim() || topK < 1 || topK > 30 || threshold < -1 || threshold > 1 || maxContext < 1000 || maxContext > 60000;

  return (
    <div className="grid gap-6 lg:grid-cols-2">
      <Card>
        <CardHeader>
          <CardTitle>General and retrieval</CardTitle>
          <CardDescription>These take effect on the next question; no re-indexing needed.</CardDescription>
        </CardHeader>
        <CardContent>
          <form onSubmit={submit} className="space-y-4">
            <fieldset disabled={!editable} className="space-y-4">
              <Field label="Name" htmlFor="kbs-name">
                <Input id="kbs-name" value={name} onChange={(e) => setName(e.target.value)} maxLength={120} required />
              </Field>
              <Field label="Description" htmlFor="kbs-desc">
                <Textarea id="kbs-desc" value={description} onChange={(e) => setDescription(e.target.value)} maxLength={2000} />
              </Field>
              <div className="grid gap-4 sm:grid-cols-2">
                <Field label="Passages per answer (top-k)" htmlFor="kbs-topk" hint="1–30">
                  <Input id="kbs-topk" type="number" min={1} max={30} value={topK} onChange={(e) => setTopK(Number(e.target.value))} />
                </Field>
                <Field label="Similarity threshold" htmlFor="kbs-threshold" hint="Vector hits below this cosine similarity are ignored (-1 to 1).">
                  <Input id="kbs-threshold" type="number" min={-1} max={1} step={0.05} value={threshold} onChange={(e) => setThreshold(Number(e.target.value))} />
                </Field>
                <Field label="Max context (characters)" htmlFor="kbs-context" hint="1,000–60,000 characters sent to the model.">
                  <Input id="kbs-context" type="number" min={1000} max={60000} step={500} value={maxContext} onChange={(e) => setMaxContext(Number(e.target.value))} />
                </Field>
              </div>
              <label className="flex items-start gap-2 text-sm">
                <input type="checkbox" className="mt-0.5" checked={hybrid} onChange={(e) => setHybrid(e.target.checked)} />
                <span>
                  <span className="font-medium text-slate-800">Hybrid search</span>
                  <span className="block text-slate-500">Combine vector similarity with keyword (full-text) matching.</span>
                </span>
              </label>
              <label className="flex items-start gap-2 text-sm">
                <input type="checkbox" className="mt-0.5" checked={rerank} onChange={(e) => setRerank(e.target.checked)} />
                <span>
                  <span className="font-medium text-slate-800">Rerank</span>
                  <span className="block text-slate-500">Boost passages that contain more of the question's terms.</span>
                </span>
              </label>
            </fieldset>
            {editable && (
              <div className="flex justify-end">
                <Button type="submit" loading={save.isPending} disabled={invalid}>
                  Save changes
                </Button>
              </div>
            )}
          </form>
        </CardContent>
      </Card>

      <div className="space-y-6">
        <Card>
          <CardHeader>
            <CardTitle>Index configuration</CardTitle>
            <CardDescription>Changing these rebuilds the index for every document.</CardDescription>
          </CardHeader>
          <CardContent>
            <dl className="grid grid-cols-2 gap-x-4 gap-y-2 text-sm">
              <dt className="text-slate-500">Embedding provider</dt>
              <dd className="font-medium text-slate-900">{kb.embedding_provider}</dd>
              <dt className="text-slate-500">Model</dt>
              <dd className="break-all font-medium text-slate-900">{kb.embedding_model}</dd>
              <dt className="text-slate-500">Dimensions</dt>
              <dd className="font-medium text-slate-900">{kb.embedding_dimensions}</dd>
              <dt className="text-slate-500">Chunk size / overlap</dt>
              <dd className="font-medium text-slate-900">
                {kb.chunk_size} / {kb.chunk_overlap}
              </dd>
              <dt className="text-slate-500">Index version</dt>
              <dd className="font-medium text-slate-900">v{kb.index_version}</dd>
            </dl>
            {kb.embedding_provider === "local" && (
              <p className="mt-3 text-xs text-slate-500">
                Local hashing embeddings match words, not meaning. For paraphrased questions, add an OpenAI or Gemini key and re-index.
              </p>
            )}
            {editable && (
              <Button variant="outline" className="mt-4" onClick={() => setReindexing(true)}>
                <RefreshCw /> Change settings and re-index
              </Button>
            )}
          </CardContent>
        </Card>

        {can("admin") && (
          <Card className="border-red-200">
            <CardHeader>
              <CardTitle className="text-red-700">Delete knowledge base</CardTitle>
              <CardDescription>Permanently deletes all documents, files, chunks and embeddings in it.</CardDescription>
            </CardHeader>
            <CardContent>
              <Button variant="destructive" onClick={() => setDeleting(true)}>
                <Trash2 /> Delete knowledge base
              </Button>
            </CardContent>
          </Card>
        )}
      </div>

      {reindexing && <ReindexDialog kb={kb} onClose={() => setReindexing(false)} />}
      <ConfirmDialog
        open={deleting}
        onOpenChange={setDeleting}
        title={`Delete “${kb.name}”?`}
        description={`${pluralize(kb.stats.documents, "document")} and all their data will be permanently deleted. This cannot be undone.`}
        loading={remove.isPending}
        onConfirm={() => remove.mutate()}
      />
    </div>
  );
}
