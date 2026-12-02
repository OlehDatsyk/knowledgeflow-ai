import { useQuery } from "@tanstack/react-query";
import { useEffect } from "react";
import { api } from "./api";
import { useWorkspace } from "./auth";
import type { AISettings, Collection, KnowledgeBase } from "./types";

export interface PublicConfig {
  registration_enabled: boolean;
  password_reset_email_enabled: boolean;
  max_upload_bytes: number;
  max_files_per_upload: number;
}

export function usePublicConfig() {
  return useQuery({
    queryKey: ["public-config"],
    queryFn: () => api<PublicConfig>("/api/auth/config", { auth: false }),
    staleTime: Infinity,
  });
}

export function useKnowledgeBases() {
  const { id, path } = useWorkspace();
  return useQuery({
    queryKey: ["ws", id, "knowledge-bases"],
    queryFn: () => api<KnowledgeBase[]>(path("/knowledge-bases")),
  });
}

export function useCollections(kbId: string | undefined) {
  const { id, path } = useWorkspace();
  return useQuery({
    queryKey: ["ws", id, "collections", kbId],
    queryFn: () => api<Collection[]>(path(`/knowledge-bases/${kbId}/collections`)),
    enabled: Boolean(kbId),
  });
}

export function useDocumentTitle(title: string) {
  useEffect(() => {
    document.title = title ? `${title} · KnowledgeFlow AI` : "KnowledgeFlow AI";
  }, [title]);
}

export function useAISettings() {
  const { id, path } = useWorkspace();
  return useQuery({
    queryKey: ["ws", id, "ai-settings"],
    queryFn: () => api<AISettings>(path("/ai-settings")),
  });
}
