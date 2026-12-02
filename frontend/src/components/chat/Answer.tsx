import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, ChevronDown, ChevronRight, ExternalLink, FileSearch, ShieldAlert, ThumbsDown, ThumbsUp } from "lucide-react";
import { type ReactNode, useState } from "react";
import ReactMarkdown from "react-markdown";
import { Link } from "react-router";
import remarkGfm from "remark-gfm";
import { toast } from "sonner";
import { FileIcon } from "@/components/common";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/primitives";
import { api, errorMessage } from "@/lib/api";
import { useWorkspace } from "@/lib/auth";
import type { Citation, Diagnostics, Message } from "@/lib/types";
import { cn } from "@/lib/utils";

/** Turn "[S1]" / "[S1, S2]" markers into in-page citation links that the renderer intercepts. */
export function linkCitations(content: string, labels: Set<string>): string {
  return content.replace(/\[((?:S\d+)(?:\s*,\s*S\d+)*)\]/g, (match, inner: string) => {
    const parts = inner.split(/\s*,\s*/);
    if (!parts.every((p) => labels.has(p))) return match;
    return parts.map((p) => `[${p}](#cite-${p})`).join(" ");
  });
}

export function citationHref(c: Pick<Citation, "document_id" | "chunk_id" | "page_number">, query?: string) {
  const params = new URLSearchParams({ chunk: c.chunk_id, page: String(c.page_number) });
  if (query) params.set("q", query);
  return `/app/documents/${c.document_id}?${params}`;
}

function CitationCard({ c, active, query }: { c: Citation; active: boolean; query?: string }) {
  return (
    <li id={`citation-${c.label}`} className={cn("rounded-lg border bg-white p-3 text-sm transition-colors", active ? "border-amber-400 ring-2 ring-amber-200" : "border-slate-200")}>
      <div className="flex items-start gap-2">
        <span className="mt-0.5 rounded bg-indigo-600 px-1.5 text-xs font-semibold text-white">{c.label}</span>
        <div className="min-w-0 flex-1">
          <Link to={citationHref(c, query)} className="inline-flex items-center gap-1.5 font-medium text-slate-900 hover:text-indigo-700">
            <FileIcon type={c.file_type} />
            <span className="break-words">{c.document_title}</span>
            <ExternalLink className="size-3 text-slate-400" />
          </Link>
          <p className="text-xs text-slate-500">
            {c.knowledge_base_name}
            {c.collection_name ? ` · ${c.collection_name}` : ""} · {c.location}
          </p>
          <p className="mt-1.5 line-clamp-4 text-slate-600">{c.snippet}</p>
          <div className="mt-1.5 flex flex-wrap gap-1.5">
            <Badge title="Fused relevance score">score {c.score.toFixed(3)}</Badge>
            {c.vector_score !== null && <Badge title="Cosine similarity">vector {c.vector_score.toFixed(3)}</Badge>}
            {c.keyword_score !== null && <Badge title="Full-text rank">keyword {c.keyword_score.toFixed(3)}</Badge>}
            {c.flagged_injection && (
              <Badge tone="amber" title="This passage contains text that looks like instructions to an AI. It was treated as untrusted data.">
                <ShieldAlert /> instruction-like text
              </Badge>
            )}
          </div>
        </div>
      </div>
    </li>
  );
}

export function DiagnosticsView({ d }: { d: Diagnostics }) {
  return (
    <div className="space-y-2 text-xs text-slate-600">
      {d.warnings && d.warnings.length > 0 && (
        <ul className="space-y-1">
          {d.warnings.map((w, i) => (
            <li key={i} className="flex gap-1.5 text-amber-800">
              <AlertTriangle className="mt-0.5 size-3.5 shrink-0" /> {w}
            </li>
          ))}
        </ul>
      )}
      <dl className="grid grid-cols-2 gap-x-4 gap-y-1 sm:grid-cols-4">
        {d.query_terms && (
          <>
            <dt className="text-slate-400">Query terms</dt>
            <dd className="col-span-1 sm:col-span-3">{d.query_terms.join(", ") || "—"}</dd>
          </>
        )}
        <dt className="text-slate-400">Top-k</dt>
        <dd>{d.top_k ?? "—"}</dd>
        <dt className="text-slate-400">Threshold</dt>
        <dd>{d.similarity_threshold ?? "—"}</dd>
        <dt className="text-slate-400">Hybrid / rerank</dt>
        <dd>
          {d.hybrid ? "on" : "off"} / {d.rerank ? "on" : "off"}
        </dd>
        <dt className="text-slate-400">Keyword candidates</dt>
        <dd>{d.keyword_candidates ?? "—"}</dd>
        <dt className="text-slate-400">Context</dt>
        <dd>
          {d.context_chars ?? 0} chars{d.context_truncated ? " (truncated)" : ""}
        </dd>
        {d.dropped_low_coverage !== undefined && (
          <>
            <dt className="text-slate-400">Dropped (no term overlap)</dt>
            <dd>{d.dropped_low_coverage}</dd>
          </>
        )}
      </dl>
      {d.groups && d.groups.length > 0 && (
        <table className="w-full text-left">
          <thead className="text-slate-400">
            <tr>
              <th className="font-normal">Embedding group</th>
              <th className="font-normal">Candidates</th>
              <th className="font-normal">Above threshold</th>
              <th className="font-normal">Best similarity</th>
            </tr>
          </thead>
          <tbody>
            {d.groups.map((g, i) => (
              <tr key={i}>
                <td>
                  {g.model} ({g.dimensions}d){g.error && <span className="text-red-600"> · {g.error}</span>}
                </td>
                <td>{g.candidates ?? "—"}</td>
                <td>{g.above_threshold ?? "—"}</td>
                <td>{g.best_similarity != null ? g.best_similarity.toFixed(3) : "—"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {d.timings_ms && (
        <p className="text-slate-400">
          Timings:{" "}
          {Object.entries(d.timings_ms)
            .map(([k, v]) => `${k} ${Math.round(v)} ms`)
            .join(" · ")}
        </p>
      )}
    </div>
  );
}

function RetrievalDetails({ recordId }: { recordId: string }) {
  const { id, path } = useWorkspace();
  const record = useQuery({
    queryKey: ["ws", id, "retrieval-record", recordId],
    queryFn: () => api<{ diagnostics: Diagnostics; latency_ms: number; result_count: number }>(path(`/retrieval-records/${recordId}`)),
  });
  if (record.isLoading) return <p className="text-xs text-slate-400">Loading…</p>;
  if (record.isError) return <p className="text-xs text-red-600">{errorMessage(record.error)}</p>;
  if (!record.data) return null;
  return (
    <div className="space-y-2">
      <p className="text-xs text-slate-500">
        {record.data.result_count} passages retrieved in {record.data.latency_ms} ms
      </p>
      <DiagnosticsView d={record.data.diagnostics} />
    </div>
  );
}

function ModeBadge({ m }: { m: Message }) {
  if (m.answer_mode === "generated")
    return (
      <Badge tone="indigo" title="Generated by an AI model from the cited passages">
        AI answer · {m.model}
      </Badge>
    );
  if (m.answer_mode === "extractive")
    return (
      <Badge tone="blue" title="No AI model was used. These are the most relevant passages, quoted directly.">
        Cited passages (no AI model)
      </Badge>
    );
  if (m.answer_mode === "insufficient")
    return (
      <Badge tone="amber" title="The documents did not contain enough evidence to answer.">
        Not enough evidence
      </Badge>
    );
  return null;
}

function FeedbackButtons({ m }: { m: Message }) {
  const { id, path } = useWorkspace();
  const queryClient = useQueryClient();
  const [value, setValue] = useState<number | null>(m.feedback);
  const send = useMutation({
    mutationFn: (v: number) => api<Message>(path(`/messages/${m.id}/feedback`), { body: { value: v } }),
    onMutate: (v) => setValue(v || null),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["ws", id, "analytics"] }),
    onError: (e) => {
      setValue(m.feedback);
      toast.error(errorMessage(e));
    },
  });
  return (
    <div className="flex items-center gap-1">
      <Button
        variant="ghost"
        size="icon"
        className={cn("size-7", value === 1 && "bg-emerald-50 text-emerald-700")}
        aria-label="Helpful"
        aria-pressed={value === 1}
        onClick={() => send.mutate(value === 1 ? 0 : 1)}
      >
        <ThumbsUp />
      </Button>
      <Button
        variant="ghost"
        size="icon"
        className={cn("size-7", value === -1 && "bg-red-50 text-red-700")}
        aria-label="Not helpful"
        aria-pressed={value === -1}
        onClick={() => send.mutate(value === -1 ? 0 : -1)}
      >
        <ThumbsDown />
      </Button>
    </div>
  );
}

export function AssistantMessage({ m, question, warnings }: { m: Message; question?: string; warnings?: string[] }) {
  const [active, setActive] = useState<string | null>(null);
  const [showSources, setShowSources] = useState(m.answer_mode !== "extractive");
  const [showDetails, setShowDetails] = useState(false);
  const labels = new Set(m.citations.map((c) => c.label));
  const content = linkCitations(m.content, labels);

  const openCitation = (label: string) => {
    setShowSources(true);
    setActive(label);
    requestAnimationFrame(() => document.getElementById(`citation-${label}`)?.scrollIntoView({ block: "nearest", behavior: "smooth" }));
  };

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <ModeBadge m={m} />
      </div>
      {warnings && warnings.length > 0 && (
        <ul className="space-y-1 rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-900">
          {warnings.map((w, i) => (
            <li key={i} className="flex gap-1.5">
              <AlertTriangle className="mt-0.5 size-3.5 shrink-0" /> {w}
            </li>
          ))}
        </ul>
      )}
      <div className="prose-answer text-[15px] leading-7 text-slate-800">
        <ReactMarkdown
          remarkPlugins={[remarkGfm]}
          components={{
            a: ({ href, children }: { href?: string; children?: ReactNode }) => {
              if (href?.startsWith("#cite-")) {
                const label = href.slice(6);
                return (
                  <button
                    type="button"
                    onClick={() => openCitation(label)}
                    className="mx-0.5 inline-flex items-center rounded bg-indigo-100 px-1 align-baseline text-xs font-semibold text-indigo-700 hover:bg-indigo-200"
                    aria-label={`Show source ${label}`}
                  >
                    {children}
                  </button>
                );
              }
              return (
                <a href={href} target="_blank" rel="noopener noreferrer nofollow" className="text-indigo-700 underline">
                  {children}
                </a>
              );
            },
            img: () => null,
          }}
        >
          {content}
        </ReactMarkdown>
      </div>
      <div className="flex flex-wrap items-center gap-2">
        {m.citations.length > 0 && (
          <Button variant="ghost" size="sm" onClick={() => setShowSources((s) => !s)} aria-expanded={showSources}>
            {showSources ? <ChevronDown /> : <ChevronRight />} {m.citations.length} source{m.citations.length === 1 ? "" : "s"}
          </Button>
        )}
        {m.retrieval_record_id && (
          <Button variant="ghost" size="sm" onClick={() => setShowDetails((s) => !s)} aria-expanded={showDetails}>
            <FileSearch /> Retrieval details
          </Button>
        )}
        <div className="ml-auto">
          <FeedbackButtons m={m} />
        </div>
      </div>
      {showSources && m.citations.length > 0 && (
        <ol className="grid gap-2">
          {m.citations.map((c) => (
            <CitationCard key={c.label} c={c} active={active === c.label} query={question} />
          ))}
        </ol>
      )}
      {showDetails && m.retrieval_record_id && (
        <div className="rounded-lg border border-slate-200 bg-slate-50 p-3">
          <RetrievalDetails recordId={m.retrieval_record_id} />
        </div>
      )}
    </div>
  );
}
