import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { describe, expect, it, vi } from "vitest";
import { AssistantMessage } from "@/components/chat/Answer";
import type { Message } from "@/lib/types";

vi.mock("@/lib/auth", () => ({
  useWorkspace: () => ({
    id: "w1",
    workspace: { id: "w1", name: "Test", description: "", role: "viewer", created_at: "" },
    path: (p: string) => `/api/workspaces/w1${p}`,
    can: () => false,
  }),
}));

describe("assistant answer", () => {
  const message: Message = {
    id: "m1",
    role: "assistant",
    content: "Employees get 25 days of leave [S1].",
    answer_mode: "generated",
    citations: [
      {
        label: "S1",
        chunk_id: "c1",
        document_id: "d1",
        document_title: "Handbook",
        file_type: "pdf",
        knowledge_base_id: "k1",
        knowledge_base_name: "HR",
        collection_name: null,
        page_number: 2,
        section: "",
        location: "page 2",
        char_start: 0,
        char_end: 40,
        snippet: "Employees receive 25 days of paid leave.",
        vector_score: 0.81,
        keyword_score: 0.2,
        score: 0.03,
        flagged_injection: true,
      },
    ],
    retrieval_record_id: null,
    provider: "anthropic",
    model: "claude-sonnet-5-5",
    prompt_tokens: 10,
    completion_tokens: 5,
    feedback: null,
    feedback_comment: "",
    created_at: new Date().toISOString(),
  };

  it("renders citation buttons, sources and the injection warning", () => {
    const client = new QueryClient();
    render(
      <QueryClientProvider client={client}>
        <MemoryRouter>
          <AssistantMessage m={message} question="leave days" />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    expect(screen.getByRole("button", { name: "Show source S1" })).toBeInTheDocument();
    expect(screen.getByText(/AI answer · claude-sonnet-5-5/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Handbook/ })).toHaveAttribute("href", "/app/documents/d1?chunk=c1&page=2&q=leave+days");
    expect(screen.getByText(/instruction-like text/)).toBeInTheDocument();
  });
});
