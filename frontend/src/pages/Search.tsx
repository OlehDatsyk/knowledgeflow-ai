import { useMutation } from "@tanstack/react-query";
import { FileSearch, Search as SearchIcon, ShieldAlert } from "lucide-react";
import { type FormEvent, useState } from "react";
import { Link } from "react-router";
import { DiagnosticsView } from "@/components/chat/Answer";
import { FileIcon } from "@/components/common";
import { Button } from "@/components/ui/button";
import { Badge, Card, EmptyState, Field, Input, Select } from "@/components/ui/primitives";
import { api, errorMessage } from "@/lib/api";
import { useWorkspace } from "@/lib/auth";
import { useDocumentTitle, useKnowledgeBases } from "@/lib/hooks";
import type { Diagnostics, DocumentItem, Passage } from "@/lib/types";
import { highlightSegments } from "./DocumentViewer";

interface SearchResult {
  passages: Passage[];
  documents: DocumentItem[];
  diagnostics: Diagnostics;
}

const FILE_TYPES = ["pdf", "docx", "txt", "md", "csv", "xlsx"] as const;

function Highlighted({ text, terms }: { text: string; terms: string[] }) {
  return (
    <>
      {highlightSegments(text, null, terms).map((s, i) =>
        s.kind === "term" ? (
          <mark key={i} className="rounded bg-amber-100 px-0.5">
            {s.text}
          </mark>
        ) : (
          <span key={i}>{s.text}</span>
        ),
      )}
    </>
  );
}

export default function SearchPage() {
  useDocumentTitle("Search");
  const { path } = useWorkspace();
  const kbs = useKnowledgeBases();
  const [query, setQuery] = useState("");
  const [kbId, setKbId] = useState("");
  const [fileType, setFileType] = useState("");
  const [mode, setMode] = useState<"hybrid" | "keyword" | "semantic">("hybrid");
  const [topK, setTopK] = useState(10);
  const [showDiag, setShowDiag] = useState(false);

  const search = useMutation({
    mutationFn: () =>
      api<SearchResult>(path("/search"), {
        body: {
          query: query.trim(),
          mode,
          top_k: topK,
          knowledge_base_ids: kbId ? [kbId] : null,
          file_types: fileType ? [fileType] : null,
        },
      }),
  });

  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (query.trim()) search.mutate();
  };

  const terms = search.data?.diagnostics.query_terms ?? query.split(/\s+/);
  const r = search.data;

  return (
    <>
      <h1 className="mb-1 text-xl font-semibold text-slate-900 sm:text-2xl">Search</h1>
      <p className="mb-5 text-sm text-slate-500">Find passages and documents across your knowledge bases. Search does not call a generation model.</p>
      <Card className="mb-6 p-4">
        <form onSubmit={submit} className="space-y-3">
          <div className="flex gap-2">
            <Input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Search for a topic, phrase or question…" maxLength={1000} aria-label="Search query" autoFocus />
            <Button type="submit" loading={search.isPending} disabled={!query.trim()}>
              <SearchIcon /> Search
            </Button>
          </div>
          <div className="grid gap-3 sm:grid-cols-4">
            <Field label="Knowledge base" htmlFor="s-kb">
              <Select id="s-kb" value={kbId} onChange={(e) => setKbId(e.target.value)}>
                <option value="">All knowledge bases</option>
                {kbs.data?.map((kb) => (
                  <option key={kb.id} value={kb.id}>
                    {kb.name}
                  </option>
                ))}
              </Select>
            </Field>
            <Field label="File type" htmlFor="s-type">
              <Select id="s-type" value={fileType} onChange={(e) => setFileType(e.target.value)}>
                <option value="">All types</option>
                {FILE_TYPES.map((t) => (
                  <option key={t} value={t}>
                    {t.toUpperCase()}
                  </option>
                ))}
              </Select>
            </Field>
            <Field label="Mode" htmlFor="s-mode" hint={mode === "keyword" ? "No embedding call." : mode === "semantic" ? "Vector similarity only." : "Vector + keyword, fused."}>
              <Select id="s-mode" value={mode} onChange={(e) => setMode(e.target.value as typeof mode)}>
                <option value="hybrid">Hybrid</option>
                <option value="keyword">Keyword</option>
                <option value="semantic">Semantic</option>
              </Select>
            </Field>
            <Field label="Results" htmlFor="s-topk">
              <Select id="s-topk" value={topK} onChange={(e) => setTopK(Number(e.target.value))}>
                {[5, 10, 20, 30].map((n) => (
                  <option key={n} value={n}>
                    {n}
                  </option>
                ))}
              </Select>
            </Field>
          </div>
        </form>
      </Card>

      {search.isError && <p className="mb-4 text-sm text-red-600" role="alert">{errorMessage(search.error)}</p>}

      {!r && !search.isPending && <EmptyState icon={<FileSearch />} title="Search your documents" description="Results show the matching passage, where it is, and how it scored." />}

      {r && (
        <div className="grid gap-6 lg:grid-cols-[1fr_300px]">
          <div className="space-y-3">
            <div className="flex items-center justify-between">
              <h2 className="text-sm font-semibold text-slate-700">
                {r.passages.length} passage{r.passages.length === 1 ? "" : "s"}
              </h2>
              <Button variant="ghost" size="sm" onClick={() => setShowDiag((s) => !s)} aria-expanded={showDiag}>
                Diagnostics
              </Button>
            </div>
            {showDiag && (
              <Card className="p-3">
                <DiagnosticsView d={r.diagnostics} />
              </Card>
            )}
            {r.passages.length === 0 ? (
              <EmptyState title="No passages matched" description={r.diagnostics.warnings?.[0] ?? "Try different words, or switch the mode to Keyword."} />
            ) : (
              <ol className="space-y-3">
                {r.passages.map((p) => (
                  <li key={p.chunk_id}>
                    <Card className="p-4">
                      <Link
                        to={`/app/documents/${p.document_id}?${new URLSearchParams({ chunk: p.chunk_id, page: String(p.page_number), q: terms.join(" ") })}`}
                        className="inline-flex items-center gap-1.5 font-medium text-slate-900 hover:text-indigo-700"
                      >
                        <FileIcon type={p.file_type} /> {p.document_title}
                      </Link>
                      <p className="text-xs text-slate-500">
                        {p.knowledge_base_name}
                        {p.collection_name ? ` · ${p.collection_name}` : ""} · {p.file_type === "pdf" ? `page ${p.page_number}` : p.section || `section ${p.page_number}`}
                      </p>
                      <p className="mt-2 line-clamp-5 whitespace-pre-wrap text-sm text-slate-700">
                        <Highlighted text={p.text} terms={terms} />
                      </p>
                      <div className="mt-2 flex flex-wrap gap-1.5">
                        <Badge>score {p.score.toFixed(3)}</Badge>
                        {p.vector_score !== null && <Badge>vector {p.vector_score.toFixed(3)}</Badge>}
                        {p.keyword_score !== null && <Badge>keyword {p.keyword_score.toFixed(3)}</Badge>}
                        <Badge>terms {Math.round(p.term_coverage * 100)}%</Badge>
                        {p.flagged_injection && (
                          <Badge tone="amber">
                            <ShieldAlert /> instruction-like text
                          </Badge>
                        )}
                      </div>
                    </Card>
                  </li>
                ))}
              </ol>
            )}
          </div>
          <div>
            <h2 className="mb-3 text-sm font-semibold text-slate-700">Matching titles</h2>
            {r.documents.length === 0 ? (
              <p className="text-sm text-slate-500">No document titles match.</p>
            ) : (
              <ul className="space-y-2">
                {r.documents.map((d) => (
                  <li key={d.id}>
                    <Link to={`/app/documents/${d.id}`} className="flex items-center gap-2 rounded-lg border border-slate-200 bg-white px-3 py-2 text-sm hover:border-indigo-300">
                      <FileIcon type={d.file_type} />
                      <span className="min-w-0 flex-1 truncate">{d.title}</span>
                    </Link>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </div>
      )}
    </>
  );
}
