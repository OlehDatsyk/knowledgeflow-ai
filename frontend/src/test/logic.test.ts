import { describe, expect, it } from "vitest";
import { citationHref, linkCitations } from "@/components/chat/Answer";
import { chunkingError } from "@/components/IndexSettingsFields";
import { formatBytes, pluralize, precheckFile } from "@/lib/utils";
import { passwordProblems, safeNext } from "@/pages/Auth";
import { highlightSegments } from "@/pages/DocumentViewer";

describe("formatting helpers", () => {
  it("formats bytes", () => {
    expect(formatBytes(0)).toBe("0 B");
    expect(formatBytes(512)).toBe("512 B");
    expect(formatBytes(1536)).toBe("1.5 KB");
    expect(formatBytes(20 * 1024 * 1024)).toBe("20 MB");
  });
  it("pluralizes", () => {
    expect(pluralize(1, "document")).toBe("1 document");
    expect(pluralize(3, "document")).toBe("3 documents");
  });
});

describe("precheckFile", () => {
  const file = (name: string, size: number) => new File([new Uint8Array(size)], name);
  it("accepts supported types", () => {
    expect(precheckFile(file("a.pdf", 10), 100)).toBeNull();
    expect(precheckFile(file("notes.MD", 10), 100)).toBeNull();
  });
  it("rejects unsupported, empty and oversized files", () => {
    expect(precheckFile(file("a.exe", 10), 100)).toMatch(/Unsupported/);
    expect(precheckFile(file("a.txt", 0), 100)).toMatch(/empty/);
    expect(precheckFile(file("a.txt", 200), 100)).toMatch(/Larger/);
  });
});

describe("password rules (mirror the server)", () => {
  it("requires length and character classes", () => {
    expect(passwordProblems("short")).toHaveLength(2);
    expect(passwordProblems("alllowercaseletters")).toHaveLength(1);
    expect(passwordProblems("Correct-Horse-42")).toEqual([]);
  });
});

describe("safeNext prevents open redirects", () => {
  it("only allows in-app paths", () => {
    expect(safeNext("/app/chat")).toBe("/app/chat");
    expect(safeNext("https://evil.example")).toBe("/app");
    expect(safeNext("//evil.example")).toBe("/app");
    expect(safeNext("/login")).toBe("/app");
    expect(safeNext(null)).toBe("/app");
  });
});

describe("chunking validation", () => {
  const base = { embedding_provider: "local", embedding_model: "local-hash-384", embedding_dimensions: 384 };
  it("matches server limits", () => {
    expect(chunkingError({ ...base, chunk_size: 1200, chunk_overlap: 200 })).toBeNull();
    expect(chunkingError({ ...base, chunk_size: 100, chunk_overlap: 0 })).toMatch(/Chunk size/);
    expect(chunkingError({ ...base, chunk_size: 1000, chunk_overlap: 600 })).toMatch(/Overlap/);
  });
});

describe("citations", () => {
  it("links only known labels", () => {
    const labels = new Set(["S1", "S2"]);
    expect(linkCitations("Fact [S1].", labels)).toBe("Fact [S1](#cite-S1).");
    expect(linkCitations("Both [S1, S2]", labels)).toBe("Both [S1](#cite-S1) [S2](#cite-S2)");
    expect(linkCitations("Unknown [S9]", labels)).toBe("Unknown [S9]");
  });
  it("builds viewer links", () => {
    expect(citationHref({ document_id: "d1", chunk_id: "c1", page_number: 3 }, "leave policy")).toBe(
      "/app/documents/d1?chunk=c1&page=3&q=leave+policy",
    );
  });
});

describe("highlightSegments", () => {
  it("marks the chunk range exactly", () => {
    const segs = highlightSegments("abcdefghij", [2, 5], []);
    expect(segs).toEqual([
      { text: "ab", kind: "plain" },
      { text: "cde", kind: "chunk" },
      { text: "fghij", kind: "plain" },
    ]);
    expect(segs.map((s) => s.text).join("")).toBe("abcdefghij");
  });
  it("marks query terms outside the chunk and escapes regex characters", () => {
    const segs = highlightSegments("Leave policy (v2) allows leaves.", null, ["leave", "(v2"]);
    expect(segs.filter((s) => s.kind === "term").map((s) => s.text)).toEqual(["Leave", "leaves"]);
    expect(segs.map((s) => s.text).join("")).toBe("Leave policy (v2) allows leaves.");
  });
  it("ignores an out-of-range chunk", () => {
    expect(highlightSegments("abc", [10, 20], [])).toEqual([{ text: "abc", kind: "plain" }]);
  });
});
