import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";
import App from "@/App";
import { AuthProvider } from "@/lib/auth";

function json(status: number, body: unknown) {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

function renderApp(path: string) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[path]}>
        <AuthProvider>
          <App />
        </AuthProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
  localStorage.clear();
});

describe("routing and auth", () => {
  it("redirects anonymous users from the app to the login page", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string) => (url === "/api/auth/refresh" ? json(401, { detail: "no session" }) : json(200, { registration_enabled: true }))),
    );
    renderApp("/app/knowledge-bases");
    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeInTheDocument();
  });

  it("shows the server error when login fails", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string) => {
        if (url === "/api/auth/refresh") return json(401, { detail: "no session" });
        if (url === "/api/auth/login") return json(401, { detail: "Invalid email or password." });
        return json(200, { registration_enabled: true, password_reset_email_enabled: false });
      }),
    );
    renderApp("/login");
    const user = userEvent.setup();
    await user.type(await screen.findByLabelText("Email"), "a@example.com");
    await user.type(screen.getByLabelText("Password"), "wrong-password");
    await user.click(screen.getByRole("button", { name: "Sign in" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Invalid email or password.");
  });

  it("renders the landing page with sign-up actions", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => json(401, { detail: "no session" })));
    renderApp("/");
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("Ask your documents");
    await waitFor(() => expect(screen.getAllByRole("link", { name: /sign in/i }).length).toBeGreaterThan(0));
  });
});
