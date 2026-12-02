import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router";
import { BarList, QueryError, StatCard } from "@/components/common";
import { Card, CardContent, CardDescription, CardHeader, CardTitle, PageHeader, Select, Skeleton } from "@/components/ui/primitives";
import { api } from "@/lib/api";
import { useWorkspace } from "@/lib/auth";
import { useDocumentTitle } from "@/lib/hooks";
import { formatBytes, formatNumber, timeAgo } from "@/lib/utils";

interface AnalyticsData {
  period_days: number;
  documents_by_type: { file_type: string; documents: number; bytes: number }[];
  documents_by_status: Record<string, number>;
  storage_by_knowledge_base: { name: string; documents: number; bytes: number }[];
  queries_by_knowledge_base: { name: string; queries: number }[];
  top_collections: { name: string; knowledge_base: string; retrieved_passages: number }[];
  retrieval: {
    total: number;
    avg_latency_ms: number;
    avg_results: number;
    zero_result: number;
    daily: { day: string; total: number; chat: number; avg_latency_ms: number; zero_result: number }[];
  };
  ai_usage: {
    daily: { day: string; [kind: string]: number | string }[];
    by_model: { provider: string; model: string; kind: string; quantity: number }[];
    answer_modes: Record<string, number>;
    feedback: { helpful: number; not_helpful: number };
  };
  recent_conversations: { id: string; title: string; messages: number; updated_at: string }[];
}

function DailyBars({ data }: { data: { day: string; total: number; zero_result: number }[] }) {
  if (!data.length) return <p className="text-sm text-slate-500">No queries in this period.</p>;
  const max = Math.max(1, ...data.map((d) => d.total));
  return (
    <div>
      <div className="flex h-36 gap-1" role="img" aria-label={`Queries per day, peak ${max}`}>
        {data.map((d) => (
          <div key={d.day} className="flex h-full max-w-12 flex-1 flex-col justify-end" title={`${d.day}: ${d.total} queries, ${d.zero_result} with no results`}>
            <div className="rounded-t bg-indigo-500" style={{ height: `${((d.total - d.zero_result) / max) * 100}%` }} />
            {d.zero_result > 0 && <div className="bg-amber-400" style={{ height: `${(d.zero_result / max) * 100}%` }} />}
          </div>
        ))}
      </div>
      <div className="mt-1 flex justify-between text-[11px] text-slate-400">
        <span>{data[0].day}</span>
        <span>{data[data.length - 1].day}</span>
      </div>
      <div className="mt-2 flex gap-4 text-xs text-slate-500">
        <span className="flex items-center gap-1">
          <span className="size-2 rounded-sm bg-indigo-500" /> with results
        </span>
        <span className="flex items-center gap-1">
          <span className="size-2 rounded-sm bg-amber-400" /> no results
        </span>
      </div>
    </div>
  );
}

const KIND_LABEL: Record<string, string> = {
  embedding_tokens: "Embedding tokens",
  generation_input_tokens: "Generation input tokens",
  generation_output_tokens: "Generation output tokens",
};

export default function AnalyticsPage() {
  useDocumentTitle("Analytics");
  const { id, path } = useWorkspace();
  const [days, setDays] = useState(30);
  const q = useQuery({
    queryKey: ["ws", id, "analytics", days],
    queryFn: () => api<AnalyticsData>(path(`/analytics?days=${days}`)),
  });
  const a = q.data;
  const fb = a?.ai_usage.feedback;
  const rated = fb ? fb.helpful + fb.not_helpful : 0;

  return (
    <>
      <PageHeader
        title="Analytics"
        description="Every number here comes from recorded activity in this workspace."
        actions={
          <Select value={days} onChange={(e) => setDays(Number(e.target.value))} aria-label="Period" className="w-40">
            <option value={7}>Last 7 days</option>
            <option value={30}>Last 30 days</option>
            <option value={90}>Last 90 days</option>
            <option value={365}>Last 365 days</option>
          </Select>
        }
      />
      {q.isError && <QueryError error={q.error} onRetry={() => q.refetch()} />}
      {!a ? (
        !q.isError && <Skeleton className="h-96" />
      ) : (
        <div className="space-y-6">
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
            <StatCard label="Retrievals" value={formatNumber(a.retrieval.total)} hint="Chat questions and searches" />
            <StatCard label="Avg. retrieval latency" value={`${formatNumber(a.retrieval.avg_latency_ms)} ms`} />
            <StatCard
              label="No-result queries"
              value={formatNumber(a.retrieval.zero_result)}
              hint={a.retrieval.total ? `${Math.round((a.retrieval.zero_result / a.retrieval.total) * 100)}% of queries` : undefined}
            />
            <StatCard label="Helpful answers" value={rated ? `${Math.round((fb!.helpful / rated) * 100)}%` : "—"} hint={`${rated} rated answers`} />
          </div>

          <Card>
            <CardHeader>
              <CardTitle>Queries per day</CardTitle>
            </CardHeader>
            <CardContent>
              <DailyBars data={a.retrieval.daily} />
            </CardContent>
          </Card>

          <div className="grid gap-6 lg:grid-cols-2">
            <Card>
              <CardHeader>
                <CardTitle>Most-queried knowledge bases</CardTitle>
              </CardHeader>
              <CardContent>
                <BarList items={a.queries_by_knowledge_base.map((k) => ({ label: k.name, value: k.queries }))} format={formatNumber} />
              </CardContent>
            </Card>
            <Card>
              <CardHeader>
                <CardTitle>Most-cited collections</CardTitle>
                <CardDescription>Passages retrieved from each collection.</CardDescription>
              </CardHeader>
              <CardContent>
                <BarList items={a.top_collections.map((c) => ({ label: c.name, sub: c.knowledge_base, value: c.retrieved_passages }))} format={formatNumber} />
              </CardContent>
            </Card>
            <Card>
              <CardHeader>
                <CardTitle>Storage by knowledge base</CardTitle>
              </CardHeader>
              <CardContent>
                <BarList items={a.storage_by_knowledge_base.map((k) => ({ label: k.name, sub: `${k.documents} docs`, value: k.bytes }))} format={formatBytes} />
              </CardContent>
            </Card>
            <Card>
              <CardHeader>
                <CardTitle>Documents by type</CardTitle>
              </CardHeader>
              <CardContent>
                <BarList items={a.documents_by_type.map((t) => ({ label: t.file_type.toUpperCase(), sub: formatBytes(t.bytes), value: t.documents }))} format={formatNumber} />
              </CardContent>
            </Card>
            <Card>
              <CardHeader>
                <CardTitle>AI usage by model</CardTitle>
                <CardDescription>Tokens reported by external providers. Local embeddings are free and not counted.</CardDescription>
              </CardHeader>
              <CardContent>
                <BarList
                  items={a.ai_usage.by_model.map((m) => ({ label: `${m.provider} · ${m.model}`, sub: KIND_LABEL[m.kind] ?? m.kind, value: m.quantity }))}
                  format={formatNumber}
                  empty="No AI usage recorded."
                />
              </CardContent>
            </Card>
            <Card>
              <CardHeader>
                <CardTitle>How questions were answered</CardTitle>
              </CardHeader>
              <CardContent>
                <BarList
                  items={Object.entries(a.ai_usage.answer_modes).map(([mode, n]) => ({
                    label: { generated: "AI answer", extractive: "Cited passages (no AI)", insufficient: "Not enough evidence" }[mode] ?? mode,
                    value: n,
                  }))}
                  format={formatNumber}
                  empty="No questions yet."
                />
              </CardContent>
            </Card>
          </div>

          <Card>
            <CardHeader>
              <CardTitle>Your recent conversations</CardTitle>
            </CardHeader>
            <CardContent>
              {a.recent_conversations.length === 0 ? (
                <p className="text-sm text-slate-500">No conversations yet.</p>
              ) : (
                <ul className="divide-y divide-slate-100">
                  {a.recent_conversations.map((c) => (
                    <li key={c.id} className="flex items-center justify-between gap-3 py-2 text-sm">
                      <Link to={`/app/chat/${c.id}`} className="min-w-0 truncate font-medium text-slate-900 hover:text-indigo-700">
                        {c.title}
                      </Link>
                      <span className="shrink-0 text-xs text-slate-500">
                        {c.messages} messages · {timeAgo(c.updated_at)}
                      </span>
                    </li>
                  ))}
                </ul>
              )}
            </CardContent>
          </Card>
        </div>
      )}
    </>
  );
}
