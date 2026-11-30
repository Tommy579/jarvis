import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const SEEDED = [
  {
    id: "user_1",
    role: "user" as const,
    content: "Premier message",
    created_at: "2026-11-30T00:00:00.000Z",
    usage: null,
    tools: [],
  },
  {
    id: "user_2",
    role: "user" as const,
    content: "Deuxieme message en attente",
    created_at: "2026-11-30T00:00:01.000Z",
    usage: null,
    tools: [],
  },
];

vi.mock("../api/client", () => {
  const resolved = () => Promise.resolve(SEEDED);
  return {
    apiClient: new Proxy(
      {},
      {
        get: () => resolved,
      }
    ),
  };
});

import { ConversationPage } from "../pages/ConversationPage";
import { useJarvisStore } from "../store/useJarvisStore";

// jsdom n'implemente pas scrollIntoView, appele par la page.
if (!Element.prototype.scrollIntoView) {
  Element.prototype.scrollIntoView = () => undefined;
}

function renderPage() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <ConversationPage />
    </QueryClientProvider>
  );
}

describe("badge « En attente » sur un message en file", () => {
  beforeEach(() => {
    useJarvisStore.setState({
      messages: SEEDED,
      queuedMessageIds: [],
      queuedTurns: 0,
      streamingText: "",
      goals: {},
      goalMode: false,
    });
  });

  it("affiche le badge sur le message marque en file", () => {
    useJarvisStore.setState({ queuedMessageIds: ["user_2"] });
    renderPage();
    const badge = screen.getByTestId("queued-user_2");
    expect(badge.textContent).toContain("En attente");
    expect(screen.queryByTestId("queued-user_1")).toBeNull();
  });

  it("n'affiche aucun badge quand la file est vide", () => {
    renderPage();
    expect(screen.queryByTestId("queued-user_1")).toBeNull();
    expect(screen.queryByTestId("queued-user_2")).toBeNull();
  });
});
