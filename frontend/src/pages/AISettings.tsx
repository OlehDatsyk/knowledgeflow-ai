import { useMutation, useQueryClient } from "@tanstack/react-query";
import { CheckCircle2, KeyRound, PlugZap, Trash2 } from "lucide-react";
import { type FormEvent, useEffect, useState } from "react";
import { toast } from "sonner";
import { QueryError } from "@/components/common";
import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/overlay";
import { Alert, Badge, Card, CardContent, CardDescription, CardHeader, CardTitle, Field, Input, PageHeader, Select, Skeleton } from "@/components/ui/primitives";
import { api, errorMessage } from "@/lib/api";
import { useWorkspace } from "@/lib/auth";
import { useAISettings, useDocumentTitle } from "@/lib/hooks";
import type { AISettings, ProviderState } from "@/lib/types";
import { formatDate } from "@/lib/utils";

const NAMES: Record<string, string> = { openai: "OpenAI", anthropic: "Anthropic", gemini: "Google Gemini", local: "Local (free)" };

function ProviderCard({ p, canEdit }: { p: ProviderState; canEdit: boolean }) {
  const { id, path } = useWorkspace();
  const queryClient = useQueryClient();
  const [key, setKey] = useState("");
  const [removing, setRemoving] = useState(false);
  const refresh = () => queryClient.invalidateQueries({ queryKey: ["ws", id, "ai-settings"] });

  const save = useMutation({
    mutationFn: () => api(path(`/ai-settings/credentials/${p.provider}`), { method: "PUT", body: { api_key: key.trim() } }),
    onSuccess: () => {
      setKey("");
      refresh();
      toast.success(`${NAMES[p.provider]} key saved (encrypted)`);
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const remove = useMutation({
    mutationFn: () => api(path(`/ai-settings/credentials/${p.provider}`), { method: "DELETE" }),
    onSuccess: () => {
      setRemoving(false);
      refresh();
      toast.success("Key removed");
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const test = useMutation({
    mutationFn: () => api<{ ok: boolean; message: string }>(path(`/ai-settings/credentials/${p.provider}/test`), { method: "POST" }),
    onSuccess: (r) => (r.ok ? toast.success(r.message) : toast.error(r.message)),
    onError: (e) => toast.error(errorMessage(e)),
  });

  const submit = (e: FormEvent) => {
    e.preventDefault();
    save.mutate();
  };

  return (
    <Card>
      <CardHeader>
        <div className="flex items-center justify-between gap-2">
          <CardTitle>{NAMES[p.provider]}</CardTitle>
          {p.configured ? (
            <Badge tone="green">
              <CheckCircle2 /> {p.source === "platform" ? "Server key" : "Configured"}
            </Badge>
          ) : (
            <Badge>Not configured</Badge>
          )}
        </div>
        <CardDescription>
          {[p.supports_embeddings && "Embeddings", p.supports_generation && "Answers"].filter(Boolean).join(" · ")}
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-3">
        {p.key_hint && (
          <p className="text-sm text-slate-600">
            Workspace key <code className="rounded bg-slate-100 px-1">{p.key_hint}</code>
            {p.updated_at && <span className="text-xs text-slate-400"> · updated {formatDate(p.updated_at)}</span>}
          </p>
        )}
        {p.source === "platform" && !p.key_hint && <p className="text-sm text-slate-600">Using the server-wide key provided by the operator.</p>}
        {canEdit && (
          <form onSubmit={submit} className="flex gap-2">
            <Input
              type="password"
              autoComplete="off"
              spellCheck={false}
              placeholder={p.key_hint ? "Replace key…" : "Paste API key…"}
              value={key}
              onChange={(e) => setKey(e.target.value)}
              aria-label={`${NAMES[p.provider]} API key`}
              maxLength={500}
            />
            <Button type="submit" loading={save.isPending} disabled={key.trim().length < 8}>
              Save
            </Button>
          </form>
        )}
        <p className="text-xs text-slate-500">{p.setup}</p>
        <div className="flex flex-wrap gap-2">
          {p.configured && canEdit && (
            <Button variant="outline" size="sm" onClick={() => test.mutate()} loading={test.isPending}>
              <PlugZap /> Test connection
            </Button>
          )}
          {p.key_hint && canEdit && (
            <Button variant="ghost" size="sm" className="text-red-600" onClick={() => setRemoving(true)}>
              <Trash2 /> Remove key
            </Button>
          )}
        </div>
      </CardContent>
      <ConfirmDialog
        open={removing}
        onOpenChange={setRemoving}
        title={`Remove ${NAMES[p.provider]} key?`}
        description="Knowledge bases that embed with this provider will stop indexing and answering until a key is added again."
        confirmLabel="Remove key"
        loading={remove.isPending}
        onConfirm={() => remove.mutate()}
      />
    </Card>
  );
}

function GenerationCard({ s }: { s: AISettings }) {
  const { id, path } = useWorkspace();
  const queryClient = useQueryClient();
  const [provider, setProvider] = useState(s.generation.provider ?? "");
  const [model, setModel] = useState(s.generation.model ?? "");
  useEffect(() => {
    setProvider(s.generation.provider ?? "");
    setModel(s.generation.model ?? "");
  }, [s.generation.provider, s.generation.model]);
  const suggested = provider ? (s.catalog.generation[provider]?.suggested ?? []) : [];
  const configured = new Set(s.providers.filter((p) => p.configured).map((p) => p.provider));

  const save = useMutation({
    mutationFn: () => api(path("/ai-settings/generation"), { method: "PUT", body: provider ? { provider, model: model.trim() } : { provider: null, model: null } }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["ws", id, "ai-settings"] });
      toast.success(provider ? "Answer model saved" : "AI answers turned off");
    },
    onError: (e) => toast.error(errorMessage(e)),
  });

  return (
    <Card>
      <CardHeader>
        <CardTitle>Answer generation</CardTitle>
        <CardDescription>The model that writes answers from retrieved passages. Without one, chat shows cited passages instead.</CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        {s.generation.available ? (
          <Alert tone="success">
            Answers are generated by <strong>{s.generation.model}</strong> ({NAMES[s.generation.provider ?? ""]}).
          </Alert>
        ) : (
          <Alert tone="info">{s.generation.message}</Alert>
        )}
        <fieldset disabled={!s.can_edit} className="grid gap-4 sm:grid-cols-2">
          <Field label="Provider" htmlFor="gen-provider">
            <Select
              id="gen-provider"
              value={provider}
              onChange={(e) => {
                setProvider(e.target.value);
                setModel(s.catalog.generation[e.target.value]?.suggested[0] ?? "");
              }}
            >
              <option value="">Off (cited passages only)</option>
              {Object.keys(s.catalog.generation).map((p) => (
                <option key={p} value={p}>
                  {NAMES[p] ?? p}
                  {!configured.has(p as never) ? " (no key)" : ""}
                </option>
              ))}
            </Select>
          </Field>
          <Field label="Model" htmlFor="gen-model" hint="Pick a suggestion or type any model ID your key can use.">
            <Input id="gen-model" list="gen-models" value={model} onChange={(e) => setModel(e.target.value)} disabled={!provider} maxLength={120} />
            <datalist id="gen-models">
              {suggested.map((m) => (
                <option key={m} value={m} />
              ))}
            </datalist>
          </Field>
        </fieldset>
        {provider && (
          <p className="text-xs text-slate-500">Each question sends the question and retrieved passages to {NAMES[provider]}; usage is billed to the key's account.</p>
        )}
        {s.can_edit && (
          <div className="flex justify-end">
            <Button onClick={() => save.mutate()} loading={save.isPending} disabled={Boolean(provider) && !model.trim()}>
              Save
            </Button>
          </div>
        )}
      </CardContent>
    </Card>
  );
}

function EmbeddingDefaultsCard({ s }: { s: AISettings }) {
  const { id, path } = useWorkspace();
  const queryClient = useQueryClient();
  const [provider, setProvider] = useState(s.embedding_defaults.provider);
  const [model, setModel] = useState(s.embedding_defaults.model);
  const [dims, setDims] = useState(s.embedding_defaults.dimensions);
  const models = s.catalog.embedding[provider] ?? {};
  const save = useMutation({
    mutationFn: () => api(path("/ai-settings/embedding-defaults"), { method: "PUT", body: { provider, model, dimensions: dims } }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["ws", id, "ai-settings"] });
      toast.success("Embedding defaults saved");
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  return (
    <Card>
      <CardHeader>
        <CardTitle>Default embedding model</CardTitle>
        <CardDescription>Pre-selected for new knowledge bases. Existing knowledge bases keep their own model.</CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        <fieldset disabled={!s.can_edit} className="grid gap-4 sm:grid-cols-3">
          <Field label="Provider" htmlFor="emb-provider">
            <Select
              id="emb-provider"
              value={provider}
              onChange={(e) => {
                const p = e.target.value;
                const first = Object.keys(s.catalog.embedding[p] ?? {})[0] ?? "";
                setProvider(p);
                setModel(first);
                setDims(s.catalog.embedding[p]?.[first]?.default ?? 384);
              }}
            >
              {Object.keys(s.catalog.embedding).map((p) => (
                <option key={p} value={p}>
                  {NAMES[p] ?? p}
                </option>
              ))}
            </Select>
          </Field>
          <Field label="Model" htmlFor="emb-model">
            <Select
              id="emb-model"
              value={model}
              onChange={(e) => {
                setModel(e.target.value);
                setDims(models[e.target.value]?.default ?? dims);
              }}
            >
              {Object.keys(models).map((m) => (
                <option key={m} value={m}>
                  {m}
                </option>
              ))}
            </Select>
          </Field>
          <Field label="Dimensions" htmlFor="emb-dims">
            <Select id="emb-dims" value={dims} onChange={(e) => setDims(Number(e.target.value))}>
              {(models[model]?.dimensions ?? [dims]).map((d) => (
                <option key={d} value={d}>
                  {d}
                </option>
              ))}
            </Select>
          </Field>
        </fieldset>
        {models[model] && <p className="text-xs text-slate-500">{models[model].label}</p>}
        {s.can_edit && (
          <div className="flex justify-end">
            <Button onClick={() => save.mutate()} loading={save.isPending}>
              Save
            </Button>
          </div>
        )}
      </CardContent>
    </Card>
  );
}

export default function AISettingsPage() {
  useDocumentTitle("AI settings");
  const settings = useAISettings();
  const s = settings.data;
  return (
    <>
      <PageHeader title="AI settings" description="API keys are encrypted at rest and never shown again after saving. Only the last four characters are displayed." />
      {settings.isError && <QueryError error={settings.error} onRetry={() => settings.refetch()} />}
      {!s ? (
        !settings.isError && <Skeleton className="h-96" />
      ) : (
        <div className="space-y-6">
          {!s.can_edit && <Alert tone="info">Only workspace admins and owners can change AI settings.</Alert>}
          <Alert tone="warning" title="Costs">
            The app works without any API key (local keyword embeddings and cited-passage answers). Embedding documents and generating answers with OpenAI,
            Anthropic or Gemini are billed by those providers to the key's account. Usage is tracked under Workspace → Usage.
          </Alert>
          <GenerationCard s={s} />
          <EmbeddingDefaultsCard s={s} />
          <div>
            <h2 className="mb-3 flex items-center gap-2 text-sm font-semibold text-slate-700">
              <KeyRound className="size-4" /> Provider keys
            </h2>
            <div className="grid gap-4 lg:grid-cols-3">
              {s.providers.map((p) => (
                <ProviderCard key={p.provider} p={p} canEdit={s.can_edit} />
              ))}
            </div>
          </div>
        </div>
      )}
    </>
  );
}
