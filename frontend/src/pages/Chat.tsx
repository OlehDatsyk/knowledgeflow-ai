import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { BookOpen, Check, Loader2, MessageSquare, MoreHorizontal, Pencil, Plus, Send, Trash2 } from "lucide-react";
import { type FormEvent, type KeyboardEvent, useEffect, useRef, useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router";
import { toast } from "sonner";
import { AssistantMessage } from "@/components/chat/Answer";
import { QueryError } from "@/components/common";
import { Button } from "@/components/ui/button";
import {
  ConfirmDialog,
  Dialog,
  DialogContent,
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/overlay";
import { Alert, EmptyState, Field, Input, Skeleton, Textarea } from "@/components/ui/primitives";
import { api, errorMessage } from "@/lib/api";
import { useWorkspace } from "@/lib/auth";
import { useAISettings, useDocumentTitle, useKnowledgeBases } from "@/lib/hooks";
import type { Conversation, Diagnostics, Message } from "@/lib/types";
import { cn, timeAgo } from "@/lib/utils";

interface AskResponse {
  conversation: Conversation;
  user_message: Message;
  assistant_message: Message;
  warnings: string[];
  diagnostics: Diagnostics;
}

function KnowledgeBasePicker({ selected, onChange }: { selected: string[]; onChange: (ids: string[]) => void }) {
  const kbs = useKnowledgeBases();
  if (kbs.isLoading) return <Skeleton className="h-8 w-64" />;
  if (!kbs.data?.length) {
    return (
      <p className="text-sm text-slate-500">
        No knowledge bases yet.{" "}
        <Link to="/app/knowledge-bases?create=1" className="text-indigo-700 hover:underline">
          Create one
        </Link>{" "}
        first.
      </p>
    );
  }
  const toggle = (id: string) => onChange(selected.includes(id) ? selected.filter((x) => x !== id) : [...selected, id]);
  return (
    <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label="Knowledge bases to search">
      <span className="mr-1 text-xs font-medium text-slate-500">Search in:</span>
      {kbs.data.map((kb) => {
        const on = selected.includes(kb.id);
        return (
          <button
            key={kb.id}
            type="button"
            onClick={() => toggle(kb.id)}
            aria-pressed={on}
            className={cn(
              "inline-flex items-center gap-1 rounded-full border px-2.5 py-1 text-xs font-medium transition-colors",
              on ? "border-indigo-300 bg-indigo-50 text-indigo-700" : "border-slate-200 bg-white text-slate-600 hover:bg-slate-50",
            )}
          >
            {on ? <Check className="size-3" /> : <BookOpen className="size-3" />}
            {kb.name}
          </button>
        );
      })}
    </div>
  );
}

function ConversationList({ activeId }: { activeId?: string }) {
  const { id, path } = useWorkspace();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [renaming, setRenaming] = useState<Conversation | null>(null);
  const [title, setTitle] = useState("");
  const [deleting, setDeleting] = useState<Conversation | null>(null);
  const list = useQuery({
    queryKey: ["ws", id, "conversations"],
    queryFn: () => api<Conversation[]>(path("/conversations")),
  });
  const rename = useMutation({
    mutationFn: () => api(path(`/conversations/${renaming!.id}`), { method: "PATCH", body: { title } }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["ws", id, "conversations"] });
      setRenaming(null);
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const remove = useMutation({
    mutationFn: (c: Conversation) => api(path(`/conversations/${c.id}`), { method: "DELETE" }),
    onSuccess: (_, c) => {
      queryClient.invalidateQueries({ queryKey: ["ws", id, "conversations"] });
      setDeleting(null);
      if (c.id === activeId) navigate("/app/chat");
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const submitRename = (e: FormEvent) => {
    e.preventDefault();
    rename.mutate();
  };

  return (
    <div className="flex h-full flex-col">
      <Button variant="outline" className="mb-3 w-full justify-start" onClick={() => navigate("/app/chat")}>
        <Plus /> New conversation
      </Button>
      {list.isError && <QueryError error={list.error} onRetry={() => list.refetch()} />}
      {list.isLoading ? (
        <Skeleton className="h-40" />
      ) : list.data?.length === 0 ? (
        <p className="px-2 text-sm text-slate-500">No conversations yet.</p>
      ) : (
        <ul className="-mx-1 flex-1 space-y-0.5 overflow-y-auto" aria-label="Conversations">
          {list.data?.map((c) => (
            <li key={c.id} className="group relative">
              <Link
                to={`/app/chat/${c.id}`}
                className={cn(
                  "block rounded-lg px-3 py-2 pr-9 text-sm",
                  c.id === activeId ? "bg-indigo-50 text-indigo-800" : "text-slate-700 hover:bg-slate-100",
                )}
                aria-current={c.id === activeId ? "page" : undefined}
              >
                <span className="block truncate font-medium">{c.title}</span>
                <span className="block text-xs text-slate-400">{timeAgo(c.updated_at)}</span>
              </Link>
              <DropdownMenu>
                <DropdownMenuTrigger asChild>
                  <button
                    className="absolute right-1.5 top-2 rounded p-1 text-slate-400 opacity-100 hover:bg-slate-200 hover:text-slate-700 sm:opacity-0 sm:group-hover:opacity-100 sm:focus:opacity-100"
                    aria-label={`Options for ${c.title}`}
                  >
                    <MoreHorizontal className="size-4" />
                  </button>
                </DropdownMenuTrigger>
                <DropdownMenuContent align="end">
                  <DropdownMenuItem
                    onSelect={() => {
                      setTitle(c.title);
                      setRenaming(c);
                    }}
                  >
                    <Pencil /> Rename
                  </DropdownMenuItem>
                  <DropdownMenuItem className="text-red-600" onSelect={() => setDeleting(c)}>
                    <Trash2 /> Delete
                  </DropdownMenuItem>
                </DropdownMenuContent>
              </DropdownMenu>
            </li>
          ))}
        </ul>
      )}
      <Dialog open={renaming !== null} onOpenChange={(o) => !o && setRenaming(null)}>
        <DialogContent title="Rename conversation">
          <form onSubmit={submitRename} className="space-y-4">
            <Field label="Title" htmlFor="conv-title">
              <Input id="conv-title" value={title} onChange={(e) => setTitle(e.target.value)} maxLength={200} required autoFocus />
            </Field>
            <div className="flex justify-end">
              <Button type="submit" loading={rename.isPending} disabled={!title.trim()}>
                Save
              </Button>
            </div>
          </form>
        </DialogContent>
      </Dialog>
      <ConfirmDialog
        open={deleting !== null}
        onOpenChange={(o) => !o && setDeleting(null)}
        title="Delete conversation?"
        description={`“${deleting?.title}” and all its messages will be deleted.`}
        loading={remove.isPending}
        onConfirm={() => deleting && remove.mutate(deleting)}
      />
    </div>
  );
}

const SUGGESTIONS = ["Summarize the key points of these documents.", "What are the main policies and their deadlines?", "Which document mentions pricing?"];

export default function ChatPage() {
  const { conversationId } = useParams();
  const [params] = useSearchParams();
  const navigate = useNavigate();
  const { id, path } = useWorkspace();
  const queryClient = useQueryClient();
  const ai = useAISettings();
  const kbs = useKnowledgeBases();
  const [question, setQuestion] = useState("");
  const [draftKbs, setDraftKbs] = useState<string[]>(() => (params.get("kb") ? [params.get("kb")!] : []));
  const [pending, setPending] = useState<string | null>(null);
  const [historyOpen, setHistoryOpen] = useState(false);
  const [lastWarnings, setLastWarnings] = useState<Record<string, string[]>>({});
  const bottomRef = useRef<HTMLDivElement>(null);

  const conversation = useQuery({
    queryKey: ["ws", id, "conversation", conversationId],
    queryFn: () => api<Conversation>(path(`/conversations/${conversationId}`)),
    enabled: Boolean(conversationId),
  });
  useDocumentTitle(conversation.data?.title ?? "Chat");

  // Default the selection for a new conversation to every knowledge base.
  useEffect(() => {
    if (!conversationId && draftKbs.length === 0 && kbs.data?.length && !params.get("kb")) {
      setDraftKbs(kbs.data.map((k) => k.id));
    }
  }, [conversationId, kbs.data, draftKbs.length, params]);

  const selectedKbs = conversationId ? (conversation.data?.knowledge_base_ids ?? []) : draftKbs;

  const updateKbs = useMutation({
    mutationFn: (ids: string[]) => api<Conversation>(path(`/conversations/${conversationId}`), { method: "PATCH", body: { knowledge_base_ids: ids } }),
    onSuccess: (c) => queryClient.setQueryData<Conversation>(["ws", id, "conversation", conversationId], (old) => (old ? { ...old, knowledge_base_ids: c.knowledge_base_ids } : old)),
    onError: (e) => toast.error(errorMessage(e)),
  });

  const ask = useMutation({
    mutationFn: async (content: string) => {
      let convId = conversationId;
      if (!convId) {
        const created = await api<Conversation>(path("/conversations"), { body: { knowledge_base_ids: draftKbs } });
        convId = created.id;
      }
      const res = await api<AskResponse>(path(`/conversations/${convId}/messages`), { body: { content } });
      return { convId, res };
    },
    onMutate: (content) => setPending(content),
    onSuccess: ({ convId, res }) => {
      setQuestion("");
      setLastWarnings((w) => ({ ...w, [res.assistant_message.id]: res.warnings }));
      queryClient.setQueryData<Conversation>(["ws", id, "conversation", convId], (old) => ({
        ...(old ?? res.conversation),
        ...res.conversation,
        messages: [...(old?.messages ?? []), res.user_message, res.assistant_message],
      }));
      queryClient.invalidateQueries({ queryKey: ["ws", id, "conversations"] });
      if (convId !== conversationId) navigate(`/app/chat/${convId}`, { replace: true });
    },
    onError: (e) => toast.error(errorMessage(e)),
    onSettled: () => setPending(null),
  });

  const messages = conversation.data?.messages ?? [];
  useEffect(() => {
    bottomRef.current?.scrollIntoView({ block: "end", behavior: "smooth" });
  }, [messages.length, pending]);

  const submit = (e?: FormEvent) => {
    e?.preventDefault();
    const q = question.trim();
    if (!q || ask.isPending || selectedKbs.length === 0) return;
    ask.mutate(q);
  };
  const onKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault();
      submit();
    }
  };

  const generationOff = ai.data && !ai.data.generation.available;

  return (
    <div className="-my-6 flex h-[calc(100vh-3.5rem)] gap-6 py-6 lg:h-screen">
      <aside className="hidden w-64 shrink-0 md:block">
        <ConversationList activeId={conversationId} />
      </aside>
      <section className="flex min-w-0 flex-1 flex-col">
        <div className="mb-3 space-y-2">
          <div className="flex items-center gap-2">
            <h1 className="min-w-0 flex-1 truncate text-lg font-semibold text-slate-900">
              {conversationId ? (conversation.data?.title ?? "Conversation") : "New conversation"}
            </h1>
            <Button variant="outline" size="sm" className="md:hidden" onClick={() => setHistoryOpen(true)}>
              <MessageSquare /> History
            </Button>
          </div>
          <Dialog open={historyOpen} onOpenChange={setHistoryOpen}>
            <DialogContent title="Conversations">
              <div className="max-h-[60vh]" onClick={(e) => (e.target as HTMLElement).closest("a") && setHistoryOpen(false)}>
                <ConversationList activeId={conversationId} />
              </div>
            </DialogContent>
          </Dialog>
          <KnowledgeBasePicker
            selected={selectedKbs}
            onChange={(ids) => (conversationId ? updateKbs.mutate(ids) : setDraftKbs(ids))}
          />
        </div>
        {generationOff && (
          <Alert tone="info" className="mb-3">
            {ai.data?.generation.message}{" "}
            {ai.data?.can_edit && (
              <Link to="/app/settings/ai" className="font-medium underline">
                Open AI settings
              </Link>
            )}
          </Alert>
        )}

        <div className="flex-1 overflow-y-auto rounded-xl border border-slate-200 bg-white" aria-live="polite">
          <div className="mx-auto max-w-3xl space-y-6 p-4 sm:p-6">
            {conversation.isError && <QueryError error={conversation.error} onRetry={() => conversation.refetch()} />}
            {conversationId && conversation.isLoading && <Skeleton className="h-40" />}
            {!conversationId && !pending && (
              <EmptyState
                icon={<MessageSquare />}
                title="Ask a question about your documents"
                description="Answers cite the passages they rely on. If the documents don't contain the answer, you'll be told."
                action={
                  <div className="flex flex-wrap justify-center gap-2">
                    {SUGGESTIONS.map((s) => (
                      <button key={s} type="button" onClick={() => setQuestion(s)} className="rounded-full border border-slate-200 px-3 py-1 text-xs text-slate-600 hover:bg-slate-50">
                        {s}
                      </button>
                    ))}
                  </div>
                }
              />
            )}
            {messages.map((m, i) =>
              m.role === "user" ? (
                <div key={m.id} className="flex justify-end">
                  <div className="max-w-[85%] whitespace-pre-wrap rounded-2xl rounded-br-sm bg-indigo-600 px-4 py-2.5 text-sm text-white">{m.content}</div>
                </div>
              ) : (
                <AssistantMessage key={m.id} m={m} question={messages[i - 1]?.role === "user" ? messages[i - 1].content : undefined} warnings={lastWarnings[m.id]} />
              ),
            )}
            {pending && (
              <>
                <div className="flex justify-end">
                  <div className="max-w-[85%] whitespace-pre-wrap rounded-2xl rounded-br-sm bg-indigo-600/80 px-4 py-2.5 text-sm text-white">{pending}</div>
                </div>
                <div className="flex items-center gap-2 text-sm text-slate-500" role="status">
                  <Loader2 className="size-4 animate-spin" /> Searching documents and writing an answer…
                </div>
              </>
            )}
            <div ref={bottomRef} />
          </div>
        </div>

        <form onSubmit={submit} className="mt-3">
          <div className="flex items-end gap-2 rounded-xl border border-slate-300 bg-white p-2 focus-within:border-indigo-500 focus-within:ring-2 focus-within:ring-indigo-500/20">
            <Textarea
              value={question}
              onChange={(e) => setQuestion(e.target.value)}
              onKeyDown={onKeyDown}
              placeholder={selectedKbs.length ? "Ask a question…" : "Select at least one knowledge base above"}
              className="max-h-40 min-h-10 resize-none border-0 shadow-none focus-visible:ring-0"
              maxLength={4000}
              rows={1}
              aria-label="Your question"
              disabled={ask.isPending}
            />
            <Button type="submit" size="icon" aria-label="Send" disabled={!question.trim() || ask.isPending || selectedKbs.length === 0} loading={ask.isPending}>
              {!ask.isPending && <Send />}
            </Button>
          </div>
          <p className="mt-1.5 text-center text-xs text-slate-400">
            Enter to send · Shift+Enter for a new line · Answers can be incomplete or wrong, so check the cited sources.
          </p>
        </form>
      </section>
    </div>
  );
}
