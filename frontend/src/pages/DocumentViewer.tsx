import { useMutation, useQuery } from "@tanstack/react-query";
import { ChevronLeft, ChevronRight, Download, ExternalLink, Eye, FileText, X } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router";
import { toast } from "sonner";
import { FileIcon, QueryError, StatusBadge } from "@/components/common";
import { Button } from "@/components/ui/button";
import { Alert, Badge, Card, CardContent, CardHeader, CardTitle, Select, Skeleton } from "@/components/ui/primitives";
import { api, errorMessage } from "@/lib/api";
import { useWorkspace } from "@/lib/auth";
import { useDocumentTitle } from "@/lib/hooks";
import type { DocumentDetail, PageText } from "@/lib/types";
import { formatBytes, formatDate, formatNumber } from "@/lib/utils";

interface Segment {
  text: string;
  kind: "plain" | "chunk" | "term";
}

/** Split text into plain / highlighted-chunk / matched-term segments. Pure, so it is unit-tested. */
export function highlightSegments(text: string, range: [number, number] | null, terms: string[]): Segment[] {
  const parts: Segment[] = [];
  const pushTerms = (s: string, base: "plain" | "chunk") => {
    const cleaned = terms.map((t) => t.trim()).filter((t) => t.length > 1);
    if (!cleaned.length || base === "chunk") {
      if (s) parts.push({ text: s, kind: base });
      return;
    }
    const escaped = cleaned.map((t) => t.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
    const re = new RegExp(`\\b(${escaped.join("|")})\\w*`, "gi");
    let last = 0;
    for (const m of s.matchAll(re)) {
      const idx = m.index ?? 0;
      if (idx > last) parts.push({ text: s.slice(last, idx), kind: base });
      parts.push({ text: m[0], kind: "term" });
      last = idx + m[0].length;
    }
    if (last < s.length) parts.push({ text: s.slice(last), kind: base });
  };
  if (range && range[0] >= 0 && range[1] > range[0] && range[0] < text.length) {
    const [a, b] = [range[0], Math.min(range[1], text.length)];
    pushTerms(text.slice(0, a), "plain");
    parts.push({ text: text.slice(a, b), kind: "chunk" });
    pushTerms(text.slice(b), "plain");
  } else {
    pushTerms(text, "plain");
  }
  return parts;
}

export default function DocumentViewerPage() {
  const { documentId = "" } = useParams();
  const { id, path } = useWorkspace();
  const [params, setParams] = useSearchParams();
  const chunkId = params.get("chunk");
  const terms = useMemo(() => (params.get("q") ?? "").split(/\s+/).filter(Boolean).slice(0, 12), [params]);
  const [previewUrl, setPreviewUrl] = useState<string | null>(null);

  const doc = useQuery({
    queryKey: ["ws", id, "document", documentId],
    queryFn: () => api<DocumentDetail>(path(`/documents/${documentId}`)),
    refetchInterval: (q) => (q.state.data && (q.state.data.status === "queued" || q.state.data.status === "processing") ? 3000 : false),
  });
  useDocumentTitle(doc.data?.title ?? "Document");

  const chunk = useQuery({
    queryKey: ["ws", id, "chunk", chunkId],
    queryFn: () => api<{ id: string; page_number: number; char_start: number; char_end: number }>(path(`/chunks/${chunkId}`)),
    enabled: Boolean(chunkId),
    retry: false,
  });

  const pageParam = Number(params.get("page"));
  const pageNumber = Number.isInteger(pageParam) && pageParam > 0 ? pageParam : (chunk.data?.page_number ?? doc.data?.sections[0]?.page_number ?? 1);

  const page = useQuery({
    queryKey: ["ws", id, "page", documentId, pageNumber],
    queryFn: () => api<PageText>(path(`/documents/${documentId}/pages/${pageNumber}`)),
    enabled: doc.data?.status === "indexed" && (!chunkId || chunk.isFetched),
  });

  useEffect(() => {
    if (chunk.data && page.data) {
      document.getElementById("kf-active-chunk")?.scrollIntoView({ block: "center", behavior: "smooth" });
    }
  }, [chunk.data, page.data]);

  const download = useMutation({
    mutationFn: (opts: { inline: boolean; version_id?: string }) =>
      api<{ url: string; inline: boolean }>(path(`/documents/${documentId}/download-url`), { body: opts }),
    onSuccess: (res) => {
      if (res.inline) setPreviewUrl(res.url);
      else window.location.assign(res.url);
    },
    onError: (e) => toast.error(errorMessage(e)),
  });

  const goTo = (n: number) => {
    const next = new URLSearchParams(params);
    next.set("page", String(n));
    if (chunk.data && chunk.data.page_number !== n) next.delete("chunk");
    setParams(next);
  };

  if (doc.isError) return <QueryError error={doc.error} onRetry={() => doc.refetch()} />;
  if (!doc.data) return <Skeleton className="h-96" />;
  const d = doc.data;
  const sections = d.sections;
  const idx = sections.findIndex((s) => s.page_number === pageNumber);
  const label = d.page_label === "page" ? "Page" : "Section";
  const range: [number, number] | null = chunk.data && chunk.data.page_number === pageNumber ? [chunk.data.char_start, chunk.data.char_end] : null;
  const segments = page.data ? highlightSegments(page.data.text, range, terms) : [];

  return (
    <>
      <Link to={`/app/knowledge-bases/${d.knowledge_base_id}`} className="mb-3 inline-flex items-center gap-1 text-sm text-slate-500 hover:text-slate-900">
        <ChevronLeft className="size-4" /> {d.knowledge_base_name ?? "Knowledge base"}
      </Link>
      <div className="mb-5 flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
        <div className="min-w-0">
          <h1 className="flex items-center gap-2 text-xl font-semibold text-slate-900 sm:text-2xl">
            <FileIcon type={d.file_type} className="size-6 shrink-0 text-slate-400" />
            <span className="break-words">{d.title}</span>
          </h1>
          <div className="mt-1 flex flex-wrap items-center gap-2 text-sm text-slate-500">
            <StatusBadge status={d.status} detail={d.status_detail} />
            <span>{d.original_filename}</span>
            {d.collection_name && <Badge>{d.collection_name}</Badge>}
          </div>
        </div>
        <div className="flex shrink-0 flex-wrap gap-2">
          {d.can_preview_inline && (
            <Button variant="outline" onClick={() => download.mutate({ inline: true })} loading={download.isPending && download.variables?.inline}>
              <Eye /> View original
            </Button>
          )}
          <Button variant="outline" onClick={() => download.mutate({ inline: false })} loading={download.isPending && !download.variables?.inline}>
            <Download /> Download
          </Button>
        </div>
      </div>

      {d.status === "failed" && (
        <Alert tone="error" title="Processing failed" className="mb-4">
          {d.status_detail || "The document could not be processed."}
        </Alert>
      )}
      {(d.status === "queued" || d.status === "processing") && (
        <Alert tone="info" title="Still processing" className="mb-4">
          {d.status_detail || "Text will appear here once indexing finishes."}
        </Alert>
      )}
      {chunkId && chunk.isError && (
        <Alert tone="warning" className="mb-4">
          The cited passage is no longer available. The document may have been re-indexed or replaced by a newer version.
        </Alert>
      )}

      {previewUrl && (
        <Card className="mb-6 overflow-hidden">
          <div className="flex items-center justify-between border-b border-slate-200 px-4 py-2 text-sm">
            <span className="font-medium text-slate-700">Original file</span>
            <div className="flex gap-1">
              <Button variant="ghost" size="sm" asChild>
                <a href={previewUrl} target="_blank" rel="noopener noreferrer">
                  <ExternalLink /> New tab
                </a>
              </Button>
              <Button variant="ghost" size="icon" aria-label="Close preview" onClick={() => setPreviewUrl(null)}>
                <X />
              </Button>
            </div>
          </div>
          <iframe title={`Original: ${d.title}`} src={previewUrl} className="h-[70vh] w-full bg-slate-100" />
        </Card>
      )}

      <div className="grid gap-6 lg:grid-cols-[1fr_280px]">
        <Card className="min-w-0">
          {d.status === "indexed" && sections.length > 0 && (
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 px-4 py-2">
              <Button variant="ghost" size="sm" disabled={idx <= 0} onClick={() => goTo(sections[idx - 1].page_number)}>
                <ChevronLeft /> Previous
              </Button>
              <Select
                className="h-8 w-auto max-w-xs"
                value={pageNumber}
                onChange={(e) => goTo(Number(e.target.value))}
                aria-label={`Go to ${label.toLowerCase()}`}
              >
                {sections.map((s) => (
                  <option key={s.page_number} value={s.page_number}>
                    {label} {s.page_number}
                    {s.section && d.page_label === "section" ? ` · ${s.section.slice(0, 50)}` : ""}
                  </option>
                ))}
              </Select>
              <Button variant="ghost" size="sm" disabled={idx < 0 || idx >= sections.length - 1} onClick={() => goTo(sections[idx + 1].page_number)}>
                Next <ChevronRight />
              </Button>
            </div>
          )}
          <div className="p-5">
            {page.isError ? (
              <QueryError error={page.error} />
            ) : d.status !== "indexed" ? (
              <p className="text-sm text-slate-500">No text available yet.</p>
            ) : !page.data ? (
              <Skeleton className="h-64" />
            ) : (
              <>
                {page.data.section && <h2 className="mb-3 text-sm font-semibold text-slate-700">{page.data.section}</h2>}
                <div className="whitespace-pre-wrap break-words font-serif text-[15px] leading-7 text-slate-800">
                  {segments.map((s, i) =>
                    s.kind === "chunk" ? (
                      <mark key={i} id="kf-active-chunk" className="kf-highlight rounded bg-amber-100 px-0.5 ring-1 ring-amber-300">
                        {s.text}
                      </mark>
                    ) : s.kind === "term" ? (
                      <mark key={i} className="rounded bg-indigo-100 px-0.5">
                        {s.text}
                      </mark>
                    ) : (
                      <span key={i}>{s.text}</span>
                    ),
                  )}
                </div>
              </>
            )}
          </div>
        </Card>

        <div className="space-y-4">
          <Card>
            <CardHeader>
              <CardTitle>Details</CardTitle>
            </CardHeader>
            <CardContent>
              <dl className="space-y-2 text-sm">
                {[
                  ["Type", d.file_type.toUpperCase()],
                  ["Size", formatBytes(d.size_bytes)],
                  [d.page_label === "page" ? "Pages" : "Sections", formatNumber(d.page_count)],
                  ["Chunks", formatNumber(d.chunk_count)],
                  ["Characters", formatNumber(d.char_count)],
                  ["Embedding", d.embedding_model ? `${d.embedding_model} (${d.embedding_dimensions}d)` : "—"],
                  ["Indexed", formatDate(d.indexed_at)],
                  ["Uploaded", formatDate(d.created_at)],
                ].map(([k, v]) => (
                  <div key={k} className="flex justify-between gap-3">
                    <dt className="text-slate-500">{k}</dt>
                    <dd className="text-right font-medium text-slate-900">{v}</dd>
                  </div>
                ))}
              </dl>
              <p className="mt-3 break-all text-[11px] text-slate-400" title="SHA-256 checksum">
                SHA-256 {d.checksum_sha256}
              </p>
            </CardContent>
          </Card>
          <Card>
            <CardHeader>
              <CardTitle>Versions</CardTitle>
            </CardHeader>
            <CardContent>
              <ul className="space-y-2 text-sm">
                {d.versions.map((v) => (
                  <li key={v.id} className="flex items-center justify-between gap-2">
                    <span className="min-w-0">
                      <span className="font-medium text-slate-900">v{v.version_number}</span>
                      {v.is_current && (
                        <Badge tone="green" className="ml-1">
                          current
                        </Badge>
                      )}
                      <span className="block truncate text-xs text-slate-500">
                        {formatDate(v.created_at)} · {v.created_by_email ?? "deleted user"}
                      </span>
                    </span>
                    <Button variant="ghost" size="icon" aria-label={`Download version ${v.version_number}`} onClick={() => download.mutate({ inline: false, version_id: v.id })}>
                      <Download />
                    </Button>
                  </li>
                ))}
              </ul>
            </CardContent>
          </Card>
          <Button variant="outline" className="w-full" asChild>
            <Link to={`/app/chat?kb=${d.knowledge_base_id}`}>
              <FileText /> Ask about this knowledge base
            </Link>
          </Button>
        </div>
      </div>
    </>
  );
}
