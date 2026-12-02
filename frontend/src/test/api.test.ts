import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { api, ApiError, getAccessToken, setAccessToken, setSessionExpiredHandler } from "@/lib/api";

function json(status: number, body: unknown) {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

describe("api client", () => {
  const fetchMock = vi.fn();
  beforeEach(() => {
    vi.stubGlobal("fetch", fetchMock);
    setAccessToken("old-token");
  });
  afterEach(() => {
    fetchMock.mockReset();
    vi.unstubAllGlobals();
    setSessionExpiredHandler(null);
    setAccessToken(null);
  });

  it("sends the bearer token and CSRF header", async () => {
    fetchMock.mockResolvedValueOnce(json(200, { ok: true }));
    await api("/api/thing");
    const [, init] = fetchMock.mock.calls[0];
    expect(init.headers.Authorization).toBe("Bearer old-token");
    expect(init.headers["X-KF-Client"]).toBe("web");
    expect(init.credentials).toBe("same-origin");
  });

  it("refreshes once on 401 and retries", async () => {
    fetchMock
      .mockResolvedValueOnce(json(401, { detail: "expired" }))
      .mockResolvedValueOnce(json(200, { access_token: "new-token" }))
      .mockResolvedValueOnce(json(200, { value: 42 }));
    const result = await api<{ value: number }>("/api/thing");
    expect(result.value).toBe(42);
    expect(fetchMock.mock.calls[1][0]).toBe("/api/auth/refresh");
    expect(fetchMock.mock.calls[2][1].headers.Authorization).toBe("Bearer new-token");
    expect(getAccessToken()).toBe("new-token");
  });

  it("calls the session-expired handler when refresh fails", async () => {
    const expired = vi.fn();
    setSessionExpiredHandler(expired);
    fetchMock.mockResolvedValueOnce(json(401, { detail: "expired" })).mockResolvedValueOnce(json(401, { detail: "no session" }));
    await expect(api("/api/thing")).rejects.toBeInstanceOf(ApiError);
    expect(expired).toHaveBeenCalledOnce();
  });

  it("surfaces the server's error detail", async () => {
    fetchMock.mockResolvedValueOnce(json(409, { detail: "A collection with this name already exists." }));
    await expect(api("/api/thing", { body: {} })).rejects.toMatchObject({ status: 409, message: "A collection with this name already exists." });
  });

  it("sends JSON bodies with POST by default", async () => {
    fetchMock.mockResolvedValueOnce(new Response(null, { status: 204 }));
    await api("/api/thing", { body: { a: 1 } });
    const [, init] = fetchMock.mock.calls[0];
    expect(init.method).toBe("POST");
    expect(init.headers["Content-Type"]).toBe("application/json");
    expect(init.body).toBe('{"a":1}');
  });
});
