export type Role = "owner" | "admin" | "editor" | "viewer";
export type DocumentStatus = "queued" | "processing" | "indexed" | "failed";

export interface User {
  id: string;
  email: string;
  full_name: string;
  created_at: string;
  last_workspace_id: string | null;
}

export interface Workspace {
  id: string;
  name: string;
  description: string;
  role: Role;
  created_at: string;
}

export interface KnowledgeBase {
  id: string;
  name: string;
  description: string;
  embedding_provider: string;
  embedding_model: string;
  embedding_dimensions: number;
  chunk_size: number;
  chunk_overlap: number;
  index_version: number;
  top_k: number;
  similarity_threshold: number;
  hybrid_search: boolean;
  rerank: boolean;
  max_context_chars: number;
  created_at: string;
  updated_at: string;
  stats: { documents: number; by_status: Partial<Record<DocumentStatus, number>>; storage_bytes: number; chunks: number };
  collections?: Collection[];
}

export interface Collection {
  id: string;
  knowledge_base_id: string;
  name: string;
  description: string;
  visibility: "workspace" | "editors" | "private";
  created_by: string | null;
  created_at: string;
  document_count: number | null;
}

export interface DocumentItem {
  id: string;
  knowledge_base_id: string;
  knowledge_base_name: string | null;
  collection_id: string | null;
  collection_name: string | null;
  title: string;
  original_filename: string;
  file_type: string;
  mime_type: string;
  size_bytes: number;
  checksum_sha256: string;
  status: DocumentStatus;
  status_detail: string;
  page_count: number;
  chunk_count: number;
  char_count: number;
  embedding_model: string | null;
  embedding_dimensions: number | null;
  index_version: number;
  created_at: string;
  updated_at: string;
  indexed_at: string | null;
}

export interface DocumentDetail extends DocumentItem {
  versions: {
    id: string;
    version_number: number;
    original_filename: string;
    size_bytes: number;
    created_by_email: string | null;
    created_at: string;
    is_current: boolean;
  }[];
  page_label: "page" | "section";
  sections: { page_number: number; section: string }[];
  can_preview_inline: boolean;
}

export interface PageText {
  document_id: string;
  page_number: number;
  section: string;
  text: string;
  total_pages: number;
  page_label: "page" | "section";
  chunks: { id: string; chunk_index: number; char_start: number; char_end: number }[];
}

export interface Citation {
  label: string;
  chunk_id: string;
  document_id: string;
  document_title: string;
  file_type: string;
  knowledge_base_id: string;
  knowledge_base_name: string;
  collection_name: string | null;
  page_number: number;
  section: string;
  location: string;
  char_start: number;
  char_end: number;
  snippet: string;
  vector_score: number | null;
  keyword_score: number | null;
  score: number;
  flagged_injection: boolean;
}

export interface Message {
  id: string;
  role: "user" | "assistant";
  content: string;
  answer_mode: "" | "generated" | "extractive" | "insufficient";
  citations: Citation[];
  retrieval_record_id: string | null;
  provider: string | null;
  model: string | null;
  prompt_tokens: number;
  completion_tokens: number;
  feedback: number | null;
  feedback_comment: string;
  created_at: string;
}

export interface Conversation {
  id: string;
  title: string;
  knowledge_base_ids: string[];
  created_at: string;
  updated_at: string;
  message_count: number | null;
  messages?: Message[];
}

export interface Passage {
  chunk_id: string;
  document_id: string;
  document_title: string;
  file_type: string;
  knowledge_base_id: string;
  knowledge_base_name: string;
  collection_name: string | null;
  page_number: number;
  section: string;
  text: string;
  char_start: number;
  char_end: number;
  vector_score: number | null;
  keyword_score: number | null;
  term_coverage: number;
  score: number;
  flagged_injection: boolean;
}

export interface Diagnostics {
  query_terms?: string[];
  top_k?: number;
  similarity_threshold?: number;
  hybrid?: boolean;
  rerank?: boolean;
  groups?: { provider: string; model: string; dimensions: number; candidates?: number; above_threshold?: number; best_similarity?: number | null; error?: string }[];
  keyword_candidates?: number;
  warnings?: string[];
  timings_ms?: Record<string, number>;
  context_chars?: number;
  context_truncated?: boolean;
  excluded_documents?: Record<string, number>;
  flagged_injection_chunks?: number;
  dropped_low_coverage?: number;
}

export interface UsageMetric {
  key: string;
  label: string;
  used: number;
  limit: number;
  unit: string;
  period: string;
  ratio: number;
  warning: boolean;
  exceeded: boolean;
}

export interface UsageSummary {
  metrics: UsageMetric[];
  totals: Record<string, number>;
  warning_ratio: number;
  billing: { configured: boolean; message: string };
}

export interface Member {
  id: string;
  user_id: string;
  email: string;
  full_name: string;
  role: Role;
  created_at: string;
}

export interface ProviderState {
  provider: "openai" | "anthropic" | "gemini";
  configured: boolean;
  source: "workspace" | "platform" | null;
  key_hint: string | null;
  updated_at: string | null;
  supports_embeddings: boolean;
  supports_generation: boolean;
  setup: string;
}

export interface AISettings {
  providers: ProviderState[];
  generation: { provider: string | null; model: string | null; available: boolean; message: string | null };
  embedding_defaults: { provider: string; model: string; dimensions: number; available: boolean };
  catalog: {
    embedding: Record<string, Record<string, { dimensions: number[]; default: number; label: string }>>;
    generation: Record<string, { suggested: string[] }>;
  };
  platform_keys_enabled: boolean;
  can_edit: boolean;
}
