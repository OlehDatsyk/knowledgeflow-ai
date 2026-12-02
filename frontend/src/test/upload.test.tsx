import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { UploadTab } from "@/components/kb/UploadTab";
import type { KnowledgeBase } from "@/lib/types";

vi.mock("@/lib/auth", () => ({
  useWorkspace: () => ({ id: "w1", path: (p: string) => `/api/workspaces/w1${p}`, can: () => true }),
}));
vi.mock("@/lib/hooks", () => ({
  usePublicConfig: () => ({ data: { max_upload_bytes: 1000, max_files_per_upload: 2 } }),
  useCollections: () => ({ data: [] }),
}));

const kb = { id: "k1", chunk_size: 1200, embedding_model: "local-hash-384" } as KnowledgeBase;

describe("UploadTab", () => {
  it("keeps chosen files after the input is reset (regression)", () => {
    render(
      <QueryClientProvider client={new QueryClient()}>
        <UploadTab kb={kb} onDone={() => {}} />
      </QueryClientProvider>,
    );
    const input = screen.getByLabelText("Choose files to upload") as HTMLInputElement;
    const files = [new File(["hello"], "a.txt"), new File(["x"], "bad.exe"), new File([new Uint8Array(2000)], "big.md")];
    fireEvent.change(input, { target: { files } });
    expect(screen.getByText("a.txt")).toBeInTheDocument();
    expect(screen.getByText("Unsupported file type")).toBeInTheDocument();
    expect(screen.getByText(/Larger than/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Upload 1 file/ })).toBeEnabled();
  });
});
