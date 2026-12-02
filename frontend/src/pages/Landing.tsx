import {
  ArrowRight,
  FileSearch,
  FileText,
  Gauge,
  KeyRound,
  Layers,
  LockKeyhole,
  MessageSquareQuote,
  Users,
} from "lucide-react";
import { Link } from "react-router";
import { Logo } from "@/components/AppShell";
import { Button } from "@/components/ui/button";
import { useAuth } from "@/lib/auth";
import { useDocumentTitle } from "@/lib/hooks";

const FEATURES = [
  {
    icon: FileText,
    title: "Bring your documents",
    text: "PDF, DOCX, TXT, Markdown, CSV and XLSX. Files are validated by signature, parsed, chunked and indexed in the background.",
  },
  {
    icon: FileSearch,
    title: "Hybrid retrieval",
    text: "Vector similarity (pgvector) fused with Postgres full-text search, then reranked and de-duplicated.",
  },
  {
    icon: MessageSquareQuote,
    title: "Answers with citations",
    text: "Every answer links to the exact page or section it came from. When the evidence is weak, it says so.",
  },
  {
    icon: Users,
    title: "Workspaces and roles",
    text: "Owner, admin, editor and viewer roles, private collections, and strict isolation between workspaces.",
  },
  {
    icon: KeyRound,
    title: "Your own AI keys",
    text: "OpenAI, Anthropic and Gemini keys are encrypted at rest. Without keys, local keyword embeddings still work.",
  },
  {
    icon: Gauge,
    title: "Usage you can see",
    text: "Storage, documents, questions and token usage are tracked per workspace, with clear quotas.",
  },
];

const STEPS = [
  { n: "1", title: "Create a knowledge base", text: "Choose an embedding model and chunking settings." },
  { n: "2", title: "Upload documents", text: "Watch each file move from queued to indexed." },
  { n: "3", title: "Ask questions", text: "Get grounded answers and open the cited passages." },
];

export default function LandingPage() {
  useDocumentTitle("");
  const { status } = useAuth();
  const signedIn = status === "authenticated";
  return (
    <div className="min-h-screen bg-white">
      <header className="border-b border-slate-100">
        <div className="mx-auto flex h-16 max-w-6xl items-center justify-between px-4 sm:px-6">
          <Logo />
          <nav className="flex items-center gap-2">
            {signedIn ? (
              <Button asChild>
                <Link to="/app">Open app</Link>
              </Button>
            ) : (
              <>
                <Button variant="ghost" asChild>
                  <Link to="/login">Sign in</Link>
                </Button>
                <Button asChild>
                  <Link to="/register">Get started</Link>
                </Button>
              </>
            )}
          </nav>
        </div>
      </header>

      <main>
        <section className="mx-auto max-w-6xl px-4 pb-16 pt-16 sm:px-6 sm:pt-24">
          <div className="max-w-3xl">
            <p className="inline-flex items-center gap-2 rounded-full bg-indigo-50 px-3 py-1 text-xs font-medium text-indigo-700">
              <LockKeyhole className="size-3.5" aria-hidden /> Private knowledge bases for your team
            </p>
            <h1 className="mt-5 text-4xl font-semibold tracking-tight text-slate-900 sm:text-5xl">
              Ask your documents. Get answers you can check.
            </h1>
            <p className="mt-5 text-lg text-slate-600">
              KnowledgeFlow AI turns your files into a searchable knowledge base. Answers cite the exact passages they
              rely on, so you can verify them in one click.
            </p>
            <div className="mt-8 flex flex-wrap gap-3">
              <Button size="lg" asChild>
                <Link to={signedIn ? "/app" : "/register"}>
                  {signedIn ? "Go to dashboard" : "Create a free account"} <ArrowRight />
                </Link>
              </Button>
              {!signedIn && (
                <Button size="lg" variant="outline" asChild>
                  <Link to="/login">Sign in</Link>
                </Button>
              )}
            </div>
          </div>
        </section>

        <section className="border-y border-slate-100 bg-slate-50 py-16" aria-labelledby="features">
          <div className="mx-auto max-w-6xl px-4 sm:px-6">
            <h2 id="features" className="text-2xl font-semibold text-slate-900">
              What it does
            </h2>
            <div className="mt-8 grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
              {FEATURES.map(({ icon: Icon, title, text }) => (
                <div key={title} className="rounded-xl border border-slate-200 bg-white p-5">
                  <Icon className="size-5 text-indigo-600" aria-hidden />
                  <h3 className="mt-3 font-semibold text-slate-900">{title}</h3>
                  <p className="mt-1 text-sm text-slate-600">{text}</p>
                </div>
              ))}
            </div>
          </div>
        </section>

        <section className="mx-auto max-w-6xl px-4 py-16 sm:px-6" aria-labelledby="how">
          <h2 id="how" className="text-2xl font-semibold text-slate-900">
            How it works
          </h2>
          <ol className="mt-8 grid gap-4 sm:grid-cols-3">
            {STEPS.map((s) => (
              <li key={s.n} className="rounded-xl border border-slate-200 p-5">
                <span className="flex size-8 items-center justify-center rounded-full bg-indigo-600 text-sm font-semibold text-white">
                  {s.n}
                </span>
                <h3 className="mt-3 font-semibold text-slate-900">{s.title}</h3>
                <p className="mt-1 text-sm text-slate-600">{s.text}</p>
              </li>
            ))}
          </ol>
          <div className="mt-10 rounded-xl border border-slate-200 bg-slate-50 p-5 text-sm text-slate-600">
            <p className="flex items-start gap-2">
              <Layers className="mt-0.5 size-4 shrink-0 text-slate-500" aria-hidden />
              Answers come from retrieved passages, and retrieval can miss things. Always open the citations for
              decisions that matter.
            </p>
          </div>
        </section>
      </main>

      <footer className="border-t border-slate-100 py-8 text-center text-sm text-slate-500">
        KnowledgeFlow AI · MIT licensed
      </footer>
    </div>
  );
}
