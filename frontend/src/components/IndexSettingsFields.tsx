import { Alert, Field, Input, Select } from "@/components/ui/primitives";
import type { AISettings } from "@/lib/types";

export interface IndexConfig {
  embedding_provider: string;
  embedding_model: string;
  embedding_dimensions: number;
  chunk_size: number;
  chunk_overlap: number;
}

const PROVIDER_LABEL: Record<string, string> = { local: "Local (free)", openai: "OpenAI", gemini: "Google Gemini" };

export function defaultIndexConfig(settings: AISettings | undefined): IndexConfig {
  const d = settings?.embedding_defaults;
  return {
    embedding_provider: d?.provider ?? "local",
    embedding_model: d?.model ?? "local-hash-384",
    embedding_dimensions: d?.dimensions ?? 384,
    chunk_size: 1200,
    chunk_overlap: 200,
  };
}

export function chunkingError(cfg: IndexConfig): string | null {
  if (!Number.isFinite(cfg.chunk_size) || cfg.chunk_size < 200 || cfg.chunk_size > 8000) return "Chunk size must be 200–8000 characters.";
  if (!Number.isFinite(cfg.chunk_overlap) || cfg.chunk_overlap < 0 || cfg.chunk_overlap > cfg.chunk_size / 2)
    return "Overlap must be between 0 and half the chunk size.";
  return null;
}

export function IndexSettingsFields({
  value,
  onChange,
  settings,
  idPrefix,
}: {
  value: IndexConfig;
  onChange: (v: IndexConfig) => void;
  settings: AISettings | undefined;
  idPrefix: string;
}) {
  const catalog = settings?.catalog.embedding ?? { local: { "local-hash-384": { dimensions: [384], default: 384, label: "Local lexical hashing" } } };
  const configured = new Set(settings?.providers.filter((p) => p.configured).map((p) => p.provider) ?? []);
  const models = catalog[value.embedding_provider] ?? {};
  const model = models[value.embedding_model];
  const providerReady = value.embedding_provider === "local" || configured.has(value.embedding_provider as never);

  const setProvider = (provider: string) => {
    const firstModel = Object.keys(catalog[provider] ?? {})[0] ?? "";
    const info = catalog[provider]?.[firstModel];
    onChange({ ...value, embedding_provider: provider, embedding_model: firstModel, embedding_dimensions: info?.default ?? 384 });
  };
  const setModel = (m: string) => {
    onChange({ ...value, embedding_model: m, embedding_dimensions: models[m]?.default ?? value.embedding_dimensions });
  };
  const chunkErr = chunkingError(value);

  return (
    <div className="space-y-4">
      <div className="grid gap-4 sm:grid-cols-3">
        <Field label="Embedding provider" htmlFor={`${idPrefix}-provider`}>
          <Select id={`${idPrefix}-provider`} value={value.embedding_provider} onChange={(e) => setProvider(e.target.value)}>
            {Object.keys(catalog).map((p) => (
              <option key={p} value={p}>
                {PROVIDER_LABEL[p] ?? p}
                {p !== "local" && !configured.has(p as never) ? " (no key)" : ""}
              </option>
            ))}
          </Select>
        </Field>
        <Field label="Model" htmlFor={`${idPrefix}-model`}>
          <Select id={`${idPrefix}-model`} value={value.embedding_model} onChange={(e) => setModel(e.target.value)}>
            {Object.entries(models).map(([m, info]) => (
              <option key={m} value={m} title={info.label}>
                {m}
              </option>
            ))}
          </Select>
        </Field>
        <Field label="Dimensions" htmlFor={`${idPrefix}-dims`}>
          <Select
            id={`${idPrefix}-dims`}
            value={value.embedding_dimensions}
            onChange={(e) => onChange({ ...value, embedding_dimensions: Number(e.target.value) })}
          >
            {(model?.dimensions ?? [value.embedding_dimensions]).map((d) => (
              <option key={d} value={d}>
                {d}
              </option>
            ))}
          </Select>
        </Field>
      </div>
      {model && <p className="-mt-2 text-xs text-slate-500">{model.label}</p>}
      {!providerReady && (
        <Alert tone="warning">
          No API key is configured for this provider. Documents will fail to index until an admin adds a key in AI
          settings. Embedding calls to this provider are billed by the provider.
        </Alert>
      )}
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="Chunk size (characters)" htmlFor={`${idPrefix}-chunk`} hint="200–8000. Smaller chunks give more precise citations.">
          <Input
            id={`${idPrefix}-chunk`}
            type="number"
            min={200}
            max={8000}
            step={50}
            value={value.chunk_size}
            onChange={(e) => onChange({ ...value, chunk_size: Number(e.target.value) })}
          />
        </Field>
        <Field label="Chunk overlap (characters)" htmlFor={`${idPrefix}-overlap`} hint="Up to half the chunk size." error={chunkErr}>
          <Input
            id={`${idPrefix}-overlap`}
            type="number"
            min={0}
            step={25}
            value={value.chunk_overlap}
            onChange={(e) => onChange({ ...value, chunk_overlap: Number(e.target.value) })}
          />
        </Field>
      </div>
    </div>
  );
}
