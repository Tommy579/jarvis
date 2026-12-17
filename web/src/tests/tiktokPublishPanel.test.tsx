import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => ({
  getTikTokStatus: vi.fn(),
  getTikTokVideos: vi.fn(),
  getTikTokCreatorInfo: vi.fn(),
  publishTikTok: vi.fn(),
  getTikTokPublishStatus: vi.fn(),
  disconnectTikTok: vi.fn(),
  getIntegrationOAuthUrl: vi.fn(),
  tiktokVideoUrl: (name: string) => `/api/tiktok/videos/${name}/file`,
}));

vi.mock("../api/client", () => ({ apiClient: api }));

import { TikTokPublishPanel } from "../components/agent-map/TikTokPublishPanel";

const CREATOR = {
  creator_nickname: "Noopie",
  privacy_level_options: ["PUBLIC_TO_EVERYONE", "FOLLOWER_OF_CREATOR", "SELF_ONLY"],
  comment_disabled: false,
  duet_disabled: true,
  stitch_disabled: false,
  max_video_post_duration_sec: 600,
};

function renderPanel() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <TikTokPublishPanel />
    </QueryClientProvider>
  );
}

async function openCard() {
  renderPanel();
  fireEvent.click(await screen.findByLabelText(/final\.mp4/));
  await screen.findByText("Publié sur : Noopie");
  return screen.getByRole("button", { name: "Publier" });
}

beforeEach(() => {
  vi.clearAllMocks();
  api.getTikTokStatus.mockResolvedValue({
    connected: true,
    open_id: "oid",
    display_name: "Noopie",
    client_configured: true,
  });
  api.getTikTokVideos.mockResolvedValue([
    { name: "final.mp4", size_bytes: 33_767_810, duration_sec: 69.3, caption: "Blocky", is_aigc: true },
  ]);
  api.getTikTokCreatorInfo.mockResolvedValue(CREATOR);
  api.getTikTokPublishStatus.mockResolvedValue({
    publish_id: "p~1",
    status: "PROCESSING_UPLOAD",
    done: false,
    failed: false,
    fail_reason: null,
  });
});

describe("TikTokPublishPanel", () => {
  it("privacy select starts empty and publish is disabled", async () => {
    const publish = await openCard();
    const select = screen.getByLabelText("Confidentialité") as HTMLSelectElement;
    expect(select.value).toBe("");
    expect((publish as HTMLButtonElement).disabled).toBe(true);
    fireEvent.change(select, { target: { value: "PUBLIC_TO_EVERYONE" } });
    expect((publish as HTMLButtonElement).disabled).toBe(false);
    expect(screen.getByText("Publié sur : Noopie")).toBeTruthy();
  });

  it("interaction checkboxes start unchecked and follow creator_info disabled flags", async () => {
    await openCard();
    const comment = screen.getByLabelText("Autoriser les commentaires") as HTMLInputElement;
    const duet = screen.getByLabelText("Autoriser les duos") as HTMLInputElement;
    const stitch = screen.getByLabelText("Autoriser les collages") as HTMLInputElement;
    expect([comment.checked, duet.checked, stitch.checked]).toEqual([false, false, false]);
    expect((duet as HTMLButtonElement).disabled).toBe(true);
    expect((comment as HTMLButtonElement).disabled).toBe(false);
    expect((stitch as HTMLButtonElement).disabled).toBe(false);
  });

  it("branded content disables self only and changes consent text", async () => {
    const publish = await openCard();
    expect(screen.getByRole("link", { name: "Music Usage Confirmation" })).toBeTruthy();
    expect(screen.queryByRole("link", { name: "Branded Content Policy" })).toBeNull();
    fireEvent.click(screen.getByLabelText("Divulguer un contenu commercial"));
    fireEvent.change(screen.getByLabelText("Confidentialité"), {
      target: { value: "PUBLIC_TO_EVERYONE" },
    });
    expect((publish as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(screen.getByLabelText("Contenu de marque"));
    expect((publish as HTMLButtonElement).disabled).toBe(false);
    expect(screen.getByText(/Partenariat rémunéré/)).toBeTruthy();
    expect(screen.getByRole("link", { name: "Branded Content Policy" })).toBeTruthy();
    const selfOnly = screen.getByRole("option", { name: "Moi uniquement" }) as HTMLOptionElement;
    expect(selfOnly.disabled).toBe(true);
  });

  it("publish sends exactly one request on double click", async () => {
    let resolve: (v: { publish_id: string }) => void = () => undefined;
    api.publishTikTok.mockReturnValue(new Promise((r) => (resolve = r)));
    const publish = await openCard();
    fireEvent.change(screen.getByLabelText("Confidentialité"), {
      target: { value: "SELF_ONLY" },
    });
    fireEvent.click(screen.getByLabelText("Autoriser les commentaires"));
    fireEvent.click(publish);
    fireEvent.click(publish);
    expect(api.publishTikTok).toHaveBeenCalledTimes(1);
    expect(api.publishTikTok).toHaveBeenCalledWith({
      video_name: "final.mp4",
      caption: "Blocky",
      privacy_level: "SELF_ONLY",
      allow_comment: true,
      allow_duet: false,
      allow_stitch: false,
      is_aigc: true,
      brand_content_toggle: false,
      brand_organic_toggle: false,
    });
    resolve({ publish_id: "p~1" });
    expect(await screen.findByText(/peut mettre quelques minutes/)).toBeTruthy();
  });

  it("shows tiktok error detail", async () => {
    api.publishTikTok.mockRejectedValue(
      new Error("Erreur TikTok (unaudited_client_can_only_post_to_private_accounts)")
    );
    const publish = await openCard();
    fireEvent.change(screen.getByLabelText("Confidentialité"), {
      target: { value: "PUBLIC_TO_EVERYONE" },
    });
    fireEvent.click(publish);
    expect(
      await screen.findByText(/unaudited_client_can_only_post_to_private_accounts/)
    ).toBeTruthy();
    await waitFor(() => expect((publish as HTMLButtonElement).disabled).toBe(false));
  });

  it("disconnected shows connect button", async () => {
    api.getTikTokStatus.mockResolvedValue({
      connected: false,
      open_id: null,
      display_name: null,
      client_configured: true,
    });
    renderPanel();
    expect(await screen.findByRole("button", { name: "Connecter TikTok" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Publier" })).toBeNull();
  });

  it("disconnect revokes and reports a revoke failure", async () => {
    api.disconnectTikTok.mockResolvedValue({
      connected: false,
      open_id: null,
      display_name: null,
      client_configured: true,
      revoke_error: "Erreur TikTok (invalid_request)",
    });
    renderPanel();
    fireEvent.click(await screen.findByRole("button", { name: "Déconnecter" }));
    expect(api.disconnectTikTok).toHaveBeenCalledTimes(1);
    expect(await screen.findByText(/invalid_request/)).toBeTruthy();
  });
});
