import { useQueryClient } from "@tanstack/react-query";
import { CheckCircle2, CloudUpload, Trash2, XCircle } from "lucide-react";
import { type DragEvent, useRef, useState } from "react";
import { toast } from "sonner";
import { FileIcon } from "@/components/common";
import { Button } from "@/components/ui/button";
import { Alert, Card, Field, Select } from "@/components/ui/primitives";
import { api, errorMessage } from "@/lib/api";
import { useWorkspace } from "@/lib/auth";
import { useCollections, usePublicConfig } from "@/lib/hooks";
import type { KnowledgeBase } from "@/lib/types";
import { cn, FILE_ACCEPT, fileExtension, formatBytes, precheckFile } from "@/lib/utils";

interface Pending {
  key: string;
  file: File;
  error: string | null;
}

interface UploadResult {
  filename: string;
  accepted: boolean;
  error?: string;
}

export function UploadTab({ kb, onDone }: { kb: KnowledgeBase; onDone: () => void }) {
  const { id, path } = useWorkspace();
  const queryClient = useQueryClient();
  const config = usePublicConfig();
  const collections = useCollections(kb.id);
  const inputRef = useRef<HTMLInputElement>(null);
  const [files, setFiles] = useState<Pending[]>([]);
  const [collectionId, setCollectionId] = useState("");
  const [dragging, setDragging] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [results, setResults] = useState<UploadResult[] | null>(null);

  const maxBytes = config.data?.max_upload_bytes ?? 20 * 1024 * 1024;
  const maxFiles = config.data?.max_files_per_upload ?? 10;

  const add = (list: FileList | null) => {
    if (!list) return;
    // Copy now: FileList from an input or a drop event is emptied once the event handler returns.
    const incoming = Array.from(list);
    setResults(null);
    setFiles((prev) => {
      const next = [...prev];
      for (const file of incoming) {
        const key = `${file.name}:${file.size}:${file.lastModified}`;
        if (next.some((p) => p.key === key)) continue;
        next.push({ key, file, error: precheckFile(file, maxBytes) });
      }
      return next;
    });
  };

  const onDrop = (e: DragEvent) => {
    e.preventDefault();
    setDragging(false);
    add(e.dataTransfer.files);
  };

  const valid = files.filter((f) => !f.error);
  const tooMany = valid.length > maxFiles;

  const upload = async () => {
    if (!valid.length || tooMany) return;
    setUploading(true);
    try {
      const form = new FormData();
      for (const p of valid) form.append("files", p.file, p.file.name);
      if (collectionId) form.append("collection_id", collectionId);
      const res = await api<{ results: UploadResult[]; accepted: number; rejected: number }>(path(`/knowledge-bases/${kb.id}/documents`), { form });
      setResults(res.results);
      setFiles([]);
      queryClient.invalidateQueries({ queryKey: ["ws", id] });
      if (res.accepted) toast.success(`${res.accepted} file${res.accepted === 1 ? "" : "s"} uploaded. Indexing has started.`);
      if (res.rejected) toast.warning(`${res.rejected} file${res.rejected === 1 ? "" : "s"} rejected`);
    } catch (e) {
      toast.error(errorMessage(e));
    } finally {
      setUploading(false);
    }
  };

  return (
    <div className="grid gap-6 lg:grid-cols-3">
      <div className="space-y-4 lg:col-span-2">
        <div
          onDragOver={(e) => {
            e.preventDefault();
            setDragging(true);
          }}
          onDragLeave={() => setDragging(false)}
          onDrop={onDrop}
          className={cn(
            "flex flex-col items-center justify-center rounded-xl border-2 border-dashed px-6 py-12 text-center transition-colors",
            dragging ? "border-indigo-500 bg-indigo-50" : "border-slate-300 bg-white",
          )}
        >
          <CloudUpload className="size-10 text-indigo-500" aria-hidden />
          <p className="mt-3 font-medium text-slate-900">Drag and drop files here</p>
          <p className="mt-1 text-sm text-slate-500">
            PDF, DOCX, TXT, MD, CSV, XLSX · up to {formatBytes(maxBytes)} each · {maxFiles} per upload
          </p>
          <Button variant="outline" className="mt-4" onClick={() => inputRef.current?.click()}>
            Choose files
          </Button>
          <input
            ref={inputRef}
            type="file"
            multiple
            accept={FILE_ACCEPT}
            className="sr-only"
            aria-label="Choose files to upload"
            onChange={(e) => {
              add(e.target.files);
              e.target.value = "";
            }}
          />
        </div>

        {files.length > 0 && (
          <Card>
            <ul className="divide-y divide-slate-100">
              {files.map((p) => (
                <li key={p.key} className="flex items-center gap-3 px-4 py-2.5 text-sm">
                  <FileIcon type={fileExtension(p.file.name)} />
                  <span className="min-w-0 flex-1 truncate" title={p.file.name}>
                    {p.file.name}
                  </span>
                  <span className="text-xs text-slate-500">{formatBytes(p.file.size)}</span>
                  {p.error && <span className="text-xs text-red-600">{p.error}</span>}
                  <Button
                    variant="ghost"
                    size="icon"
                    aria-label={`Remove ${p.file.name}`}
                    onClick={() => setFiles((prev) => prev.filter((x) => x.key !== p.key))}
                    disabled={uploading}
                  >
                    <Trash2 />
                  </Button>
                </li>
              ))}
            </ul>
          </Card>
        )}
        {tooMany && <Alert tone="warning">Upload at most {maxFiles} files at once. Remove some files or upload in batches.</Alert>}

        {results && (
          <Card className="p-4">
            <h3 className="text-sm font-semibold text-slate-900">Upload results</h3>
            <ul className="mt-2 space-y-1.5 text-sm">
              {results.map((r, i) => (
                <li key={i} className="flex items-start gap-2">
                  {r.accepted ? <CheckCircle2 className="mt-0.5 size-4 text-emerald-600" /> : <XCircle className="mt-0.5 size-4 text-red-600" />}
                  <span>
                    <span className="font-medium">{r.filename}</span>
                    {r.accepted ? <span className="text-slate-500"> queued for indexing</span> : <span className="text-red-700"> {r.error}</span>}
                  </span>
                </li>
              ))}
            </ul>
            <Button variant="link" className="mt-2 h-auto px-0" onClick={onDone}>
              View documents and processing status
            </Button>
          </Card>
        )}
      </div>

      <div className="space-y-4">
        <Card className="space-y-4 p-4">
          <Field label="Add to collection" htmlFor="upload-collection" hint="Optional. Collections control who can see documents.">
            <Select id="upload-collection" value={collectionId} onChange={(e) => setCollectionId(e.target.value)}>
              <option value="">No collection</option>
              {collections.data?.map((c) => (
                <option key={c.id} value={c.id}>
                  {c.name} ({c.visibility})
                </option>
              ))}
            </Select>
          </Field>
          <Button className="w-full" onClick={upload} loading={uploading} disabled={!valid.length || tooMany}>
            Upload {valid.length ? `${valid.length} file${valid.length === 1 ? "" : "s"}` : ""}
          </Button>
        </Card>
        <Alert tone="info" title="How processing works">
          Files are checked by content signature, text is extracted, split into chunks of about {kb.chunk_size} characters and embedded with{" "}
          <span className="font-medium">{kb.embedding_model}</span>. Identical files already in this knowledge base are skipped. Scanned PDFs without a text layer cannot be read (no OCR).
        </Alert>
      </div>
    </div>
  );
}
