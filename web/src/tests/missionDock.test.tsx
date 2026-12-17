import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { MissionDock, type MissionDockProps } from "../components/agent-map/MissionDock";
import { getComposerMode, pickDefaultGoal } from "../lib/missionComposer";
import { HttpError } from "../api/client";
import type { GoalRecord, PendingSecretRequest } from "../types/generated";
import { makeGoal as goal } from "./fixtures/agentScene";

const secret: PendingSecretRequest = {
  key: "STRIPE",
  category: "api_key",
  reason: "Encaisser les paiements",
  domain: "stripe.com",
  requested_at: "2026-12-17T10:00:00.000Z",
};
const SECRET_REASON = "Secret requis (STRIPE / api_key) : paiement";

const CREATE = "Confier une mission à Jarvis…";
const STEER = "Ajouter une consigne…";
const ANSWER = "Ta réponse…";

function setup(overrides: Partial<MissionDockProps> = {}) {
  const initial: MissionDockProps = {
    goal: null,
    goals: overrides.goal ? [overrides.goal] : [],
    readOnly: false,
    busy: false,
    onSelectGoal: vi.fn(),
    onCreate: vi.fn(() => Promise.resolve()),
    onSteer: vi.fn(() => Promise.resolve()),
    onPause: vi.fn(),
    onResume: vi.fn(),
    onCancel: vi.fn(),
    onRefresh: vi.fn(),
    onEmergencyStop: vi.fn(),
    onOpenVault: vi.fn(),
    ...overrides,
  };
  const view = render(<MissionDock {...initial} />);
  let props = initial;
  return {
    props: initial,
    update(next: Partial<MissionDockProps>) {
      props = { ...props, ...next };
      view.rerender(<MissionDock {...props} />);
    },
  };
}

function deferred() {
  let resolve!: () => void;
  let reject!: (err: Error) => void;
  const promise = new Promise<void>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

const field = () => screen.getByRole<HTMLInputElement>("textbox");
const type = (text: string) => fireEvent.change(field(), { target: { value: text } });
const submit = () => fireEvent.submit(field().form!);
const openMenu = () => fireEvent.click(screen.getByRole("button", { name: "Plus d'actions" }));

describe("getComposerMode", () => {
  it("suit la situation de la mission", () => {
    expect(getComposerMode(null, false)).toBe("create");
    expect(getComposerMode(goal({ status: "running" }), false)).toBe("steer");
    expect(getComposerMode(goal({ status: "waiting_approval" }), false)).toBe("steer");
    expect(
      getComposerMode(goal({ status: "waiting_user", pause_reason: "Quel budget ?" }), false)
    ).toBe("answer");
    expect(getComposerMode(goal({ status: "paused_budget" }), false)).toBe("budget");
    expect(getComposerMode(goal({ status: "completed" }), false)).toBe("create");
    expect(getComposerMode(goal({}), true)).toBe("hidden");
  });

  it("reconnaît un secret par chacun des trois signaux", () => {
    const waiting = { status: "waiting_user" } as const;
    expect(getComposerMode(goal({ ...waiting, pending_secret_request: secret }), false)).toBe(
      "secret"
    );
    // temps réel : le détail du secret n'est pas encore arrivé
    expect(getComposerMode(goal({ ...waiting, pause_reason: SECRET_REASON }), false)).toBe(
      "secret"
    );
    expect(
      getComposerMode(goal({ ...waiting, current_phase: "En attente du secret 'STRIPE'" }), false)
    ).toBe("secret");
  });

  it("garde le champ masqué si la mission est mise en pause avant la réponse", () => {
    expect(getComposerMode(goal({ status: "paused", pause_reason: SECRET_REASON }), false)).toBe(
      "secret"
    );
    expect(
      getComposerMode(goal({ status: "paused", pending_secret_request: secret }), false)
    ).toBe("secret");
  });

  it("rend le champ après la reprise, même si l'ancienne demande reste dans les données", () => {
    const resumed = { pending_secret_request: secret, current_phase: "Reprise en cours" };
    expect(getComposerMode(goal({ ...resumed, status: "running" }), false)).toBe("steer");
    expect(getComposerMode(goal({ ...resumed, status: "paused_budget" }), false)).toBe("budget");
  });

  it("ignore une ancienne demande dès que la pause a une autre raison", () => {
    const leftover = { pending_secret_request: secret, current_phase: "En attente de votre réponse" };
    expect(
      getComposerMode(
        goal({ ...leftover, status: "waiting_user", pause_reason: "Quel budget ?" }),
        false
      )
    ).toBe("answer");
    expect(
      getComposerMode(
        goal({
          ...leftover,
          status: "paused",
          current_phase: "Reprise en cours",
          pause_reason: "Pause demandée par l'utilisateur.",
        }),
        false
      )
    ).toBe("steer");
  });

  it("reste sur le secret quand la pause n'a pas de raison écrite", () => {
    for (const pause_reason of [null, "", "  "]) {
      expect(
        getComposerMode(
          goal({ status: "waiting_user", pending_secret_request: secret, pause_reason }),
          false
        )
      ).toBe("secret");
    }
  });

  it("reconnaît une nouvelle demande de secret après une première", () => {
    // Temps réel : `pending_secret_request` est encore celui de la première demande.
    expect(
      getComposerMode(
        goal({
          status: "waiting_user",
          pending_secret_request: secret,
          current_phase: "En attente du secret 'IBAN'",
          pause_reason: "Secret requis (IBAN / iban) : virement",
        }),
        false
      )
    ).toBe("secret");
  });

  it("permet une nouvelle mission quand celle qui demandait un secret est arrêtée", () => {
    expect(
      getComposerMode(
        goal({ status: "cancelled", pending_secret_request: secret, pause_reason: SECRET_REASON }),
        false
      )
    ).toBe("create");
  });
});

describe("pickDefaultGoal", () => {
  it("prend la plus ancienne en attente de Tom, sinon la plus récente", () => {
    const old = goal({ id: "old", created_at: "2026-12-01T00:00:00.000Z" });
    const mid = goal({ id: "mid", created_at: "2026-12-02T00:00:00.000Z" });
    const recent = goal({ id: "recent", created_at: "2026-12-03T00:00:00.000Z" });
    expect(pickDefaultGoal([])).toBeNull();
    expect(pickDefaultGoal([mid, recent, old])?.id).toBe("recent");
    expect(
      pickDefaultGoal([
        { ...recent, status: "waiting_user" },
        { ...mid, status: "paused_budget" },
        old,
      ])?.id
    ).toBe("mid");
    expect(pickDefaultGoal([recent, { ...old, status: "waiting_approval" }])?.id).toBe("old");
  });
});

describe("MissionDock : secret", () => {
  it("remplace le champ par la raison, le coffre et la reprise", () => {
    const g = goal({ status: "waiting_user", pending_secret_request: secret });
    const { props } = setup({ goal: g });
    expect(screen.queryByRole("textbox")).toBeNull();
    expect(screen.getByText("Encaisser les paiements")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Ouvrir le coffre" }));
    expect(props.onOpenVault).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByRole("button", { name: "Reprendre" }));
    expect(props.onResume).toHaveBeenCalledWith(g.id);
  });

  it("affiche la raison de la demande quand celle de la pause est vide", () => {
    setup({
      goal: goal({ status: "waiting_user", pending_secret_request: secret, pause_reason: "  " }),
    });
    expect(screen.queryByRole("textbox")).toBeNull();
    expect(screen.getByText("Encaisser les paiements")).toBeTruthy();
  });

  it("retire le champ pendant la frappe et n'envoie rien", () => {
    const { props, update } = setup({ goal: goal() });
    type("sk_live_123");
    const form = field().form!;
    update({ goal: goal({ status: "waiting_user", pause_reason: SECRET_REASON }) });
    expect(screen.queryByRole("textbox")).toBeNull();
    expect(screen.getByText(SECRET_REASON)).toBeTruthy();
    fireEvent.submit(form);
    expect(props.onSteer).not.toHaveBeenCalled();
    expect(props.onCreate).not.toHaveBeenCalled();
  });

  it("déplace le focus vers le coffre seulement si le champ l'avait", () => {
    const asking = goal({ status: "waiting_user", pause_reason: SECRET_REASON });
    const { update } = setup({ goal: goal() });
    field().focus();
    update({ goal: asking });
    expect(document.activeElement).toBe(screen.getByRole("button", { name: "Ouvrir le coffre" }));

    update({ goal: goal() });
    const refresh = screen.getByRole("button", { name: "Plus d'actions" });
    refresh.focus();
    update({ goal: asking });
    expect(document.activeElement).toBe(refresh);

    update({ goal: goal() });
    refresh.blur();
    update({ goal: asking });
    expect(document.activeElement).toBe(document.body);
  });

  it("garde la zone d'annonce en place avant que la raison arrive", () => {
    const { update } = setup({ goal: goal() });
    const live = screen.getByRole("status");
    expect(live.textContent).toBe("");
    update({ goal: goal({ status: "waiting_user", pause_reason: SECRET_REASON }) });
    expect(screen.getByRole("status")).toBe(live);
    expect(live.textContent).toBe(SECRET_REASON);
  });

  it("masque aussi le champ « nouvelle mission » et n'y donne plus accès", () => {
    const { update } = setup({ goal: goal() });
    openMenu();
    fireEvent.click(screen.getByRole("menuitem", { name: "Nouvelle mission" }));
    expect(field().placeholder).toBe(CREATE);
    update({ goal: goal({ status: "waiting_user", pause_reason: SECRET_REASON }) });
    expect(screen.queryByRole("textbox")).toBeNull();
    openMenu();
    expect(
      screen.getByRole<HTMLButtonElement>("menuitem", { name: "Nouvelle mission" }).disabled
    ).toBe(true);
  });
});

describe("MissionDock : envoi", () => {
  it("transmet la réponse à une question posée après un secret déjà réglé", async () => {
    const g = goal({
      status: "waiting_user",
      pending_secret_request: secret,
      current_phase: "En attente de votre réponse",
      pause_reason: "Quel budget ?",
    });
    const { props } = setup({ goal: g });
    expect(screen.getByText("Quel budget ?")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Ouvrir le coffre" })).toBeNull();
    type("20 €");
    submit();
    expect(props.onSteer).toHaveBeenCalledWith(g.id, "20 €", null);
    await waitFor(() => expect(field().value).toBe(""));
  });

  it("n'envoie qu'une fois pour deux soumissions dans le même instant, puis vide le champ", async () => {
    const pending = deferred();
    const { props } = setup({ onCreate: vi.fn(() => pending.promise) });
    expect(field().placeholder).toBe(CREATE);
    type("  Comparer trois hébergeurs ");
    const form = field().form!;
    act(() => {
      form.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
      form.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
    });
    submit();
    expect(props.onCreate).toHaveBeenCalledTimes(1);
    expect(props.onCreate).toHaveBeenCalledWith("Comparer trois hébergeurs");
    await act(async () => pending.resolve());
    expect(field().value).toBe("");
    submit();
    expect(props.onCreate).toHaveBeenCalledTimes(1);
  });

  it("garde le texte et le dit quand l'envoi échoue, puis permet de réessayer", async () => {
    const onCreate = vi
      .fn<(text: string) => Promise<void>>()
      .mockRejectedValueOnce(new Error("Serveur occupé"))
      .mockResolvedValueOnce();
    setup({ onCreate });
    type("Ma mission");
    submit();
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toBe("Envoi impossible, ton texte est conservé. Serveur occupé");
    expect(field().value).toBe("Ma mission");
    submit();
    await waitFor(() => expect(field().value).toBe(""));
    expect(onCreate).toHaveBeenCalledTimes(2);
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("refuse un texte vide et respecte busy", () => {
    const { props, update } = setup({ goal: goal() });
    const send = () => screen.getByRole<HTMLButtonElement>("button", { name: "Envoyer" });
    type("   ");
    expect(send().disabled).toBe(true);
    submit();
    type("Continue");
    expect(send().disabled).toBe(false);
    update({ busy: true });
    expect(send().disabled).toBe(true);
    submit();
    expect(props.onSteer).not.toHaveBeenCalled();
  });

  it("affiche la question et envoie la réponse à la mission", async () => {
    const g = goal({ status: "waiting_user", pause_reason: "Quel budget ?" });
    const { props } = setup({ goal: g });
    expect(screen.getByText("Quel budget ?")).toBeTruthy();
    expect(field().placeholder).toBe(ANSWER);
    type("20 €");
    submit();
    expect(props.onSteer).toHaveBeenCalledWith(g.id, "20 €", null);
    await waitFor(() => expect(field().value).toBe(""));
  });

  it("envoie le budget sans texte et refuse un montant hors limites", async () => {
    const g = goal({ status: "paused_budget" });
    const { props } = setup({ goal: g });
    const amount = screen.getByRole<HTMLInputElement>("spinbutton");
    const button = screen.getByRole<HTMLButtonElement>("button", { name: "Ajouter et reprendre" });
    for (const value of ["0.09", "20.01", "-1", ""]) {
      fireEvent.change(amount, { target: { value } });
      expect(button.disabled).toBe(true);
      fireEvent.click(button);
    }
    expect(props.onSteer).not.toHaveBeenCalled();
    for (const value of ["0.10", "20", "2.5"]) {
      fireEvent.change(amount, { target: { value } });
      expect(button.disabled).toBe(false);
    }
    fireEvent.click(button);
    expect(props.onSteer).toHaveBeenCalledWith(g.id, "", 2.5);
    await waitFor(() => expect(amount.value).toBe("0.50"));
  });

  it("n'ajoute jamais de budget avec Entrée dans un champ", async () => {
    const { props, update } = setup({ goal: goal() });
    type("plus court");
    update({ goal: goal({ status: "paused_budget" }) });
    expect(field().value).toBe("plus court");
    submit();
    expect(props.onSteer).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Ajouter et reprendre" }));
    expect(props.onSteer).toHaveBeenCalledWith("goal_scene_1", "plus court", 0.5);
    await waitFor(() => expect(field().value).toBe(""));
  });

  it("remplace le bouton Envoyer, pour qu'un clic déjà commencé n'ajoute pas de budget", () => {
    const { update } = setup({ goal: goal() });
    const before = screen.getByRole("button", { name: "Envoyer" });
    update({ goal: goal({ status: "paused_budget" }) });
    expect(before.isConnected).toBe(false);
  });

  it.each([401, 403])("dit que le texte est conservé même sur un refus %i", async (status) => {
    setup({ onCreate: vi.fn(() => Promise.reject(new HttpError("refus", status))) });
    type("Ma mission");
    submit();
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("Envoi impossible, ton texte est conservé.");
    expect(alert.textContent).toContain("jeton");
    expect(field().value).toBe("Ma mission");
  });
});

describe("MissionDock : textes non envoyés", () => {
  const a = goal({ id: "a", title: "Mission A" });
  const b = goal({ id: "b", title: "Mission B" });
  const doneA: GoalRecord = { ...a, status: "completed" };
  const button = (name: string) => screen.getByRole("button", { name });

  it("montre l'échec d'une consigne dont la mission s'est terminée entre-temps", async () => {
    const pending = deferred();
    const { props, update } = setup({ goal: a, onSteer: vi.fn(() => pending.promise) });
    type("plus court");
    submit();
    update({ goal: doneA, goals: [doneA] });
    // L'envoi est en cours : rien à signaler tant que le résultat est inconnu.
    expect(screen.queryByText("plus court")).toBeNull();
    await act(async () => pending.reject(new Error("Coupure")));
    expect(
      screen.getByText("Mission « Mission A ». Envoi impossible, ton texte est conservé. Coupure")
    ).toBeTruthy();
    expect(screen.getByText("plus court")).toBeTruthy();
    expect(field().value).toBe("");

    fireEvent.click(button("Reprendre dans une nouvelle mission"));
    expect(field().value).toBe("plus court");
    expect(document.activeElement).toBe(field());
    expect(screen.queryByText(/Mission « Mission A »/)).toBeNull();
    expect(props.onCreate).not.toHaveBeenCalled();
    expect(props.onSteer).toHaveBeenCalledTimes(1);
  });

  it("ne signale rien quand cet envoi réussit", async () => {
    const pending = deferred();
    const { update } = setup({ goal: a, onSteer: vi.fn(() => pending.promise) });
    type("plus court");
    submit();
    update({ goal: doneA, goals: [doneA] });
    await act(async () => pending.resolve());
    expect(screen.queryByText("plus court")).toBeNull();
    expect(screen.queryByText(/Mission A ».* n'a pas été envoyé/)).toBeNull();
  });

  it("montre l'échec d'une nouvelle mission quand une autre est apparue", async () => {
    const pending = deferred();
    const { update } = setup({ onCreate: vi.fn(() => pending.promise) });
    type("Comparer");
    submit();
    update({ goal: b, goals: [b] });
    await act(async () => pending.reject(new Error("Coupure")));
    expect(
      screen.getByText("Nouvelle mission. Envoi impossible, ton texte est conservé. Coupure")
    ).toBeTruthy();
    expect(field().value).toBe("");
    fireEvent.click(button("Reprendre ce texte"));
    expect(field().placeholder).toBe(CREATE);
    expect(field().value).toBe("Comparer");
  });

  it("signale une consigne commencée quand sa mission se termine, et l'efface sur demande", () => {
    const { update } = setup({ goal: a });
    type("plus court");
    update({ goal: doneA, goals: [doneA] });
    const message =
      "Ta consigne pour « Mission A » n'a pas été envoyée : la mission n'est plus active.";
    expect(screen.getByText(message)).toBeTruthy();
    expect(screen.getByText("plus court")).toBeTruthy();
    // Toujours vrai quand la mission a quitté la liste.
    update({ goal: b, goals: [b] });
    expect(screen.getByText(message)).toBeTruthy();
    fireEvent.click(button("Effacer ce texte"));
    expect(screen.queryByText(message)).toBeNull();
    expect(screen.queryByText("plus court")).toBeNull();
  });

  it("ajoute le texte repris sans écraser une nouvelle mission déjà commencée", () => {
    const { update } = setup({ goal: a, goals: [a, b] });
    type("plus court");
    openMenu();
    fireEvent.click(screen.getByRole("menuitem", { name: "Nouvelle mission" }));
    type("Comparer");
    update({ goal: b, goals: [b] });
    fireEvent.click(button("Reprendre dans une nouvelle mission"));
    expect(field().placeholder).toBe(CREATE);
    expect(field().value).toBe("Comparer plus court");
  });

  it("ne signale qu'un envoi raté quand Tom change de mission, pas un brouillon", async () => {
    const pending = deferred();
    const { props, update } = setup({
      goal: a,
      goals: [a, b],
      onSteer: vi.fn(() => pending.promise),
    });
    type("pour A");
    update({ goal: b });
    expect(screen.queryByText("pour A")).toBeNull();
    update({ goal: a });
    submit();
    update({ goal: b });
    await act(async () => pending.reject(new Error("Coupure")));
    expect(screen.getByText("pour A")).toBeTruthy();
    fireEvent.click(button("Voir cette mission"));
    expect(props.onSelectGoal).toHaveBeenCalledWith("a");

    fireEvent.click(button("Ignorer"));
    expect(screen.queryByText("pour A")).toBeNull();
    update({ goal: a });
    expect(field().value).toBe("pour A");
  });

  it("ne permet aucune reprise tant qu'un secret est demandé", () => {
    const { update } = setup({ goal: a, goals: [a, b] });
    type("plus court");
    const secretB: GoalRecord = { ...b, status: "waiting_user", pause_reason: SECRET_REASON };
    update({ goal: secretB, goals: [secretB] });
    expect(screen.getByText("plus court")).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Reprendre (ce|dans)/ })).toBeNull();
    expect(screen.queryByRole("textbox")).toBeNull();
    expect(button("Effacer ce texte")).toBeTruthy();
  });

  it("montre un échec en lecture seule, sans reprise", async () => {
    const pending = deferred();
    const { update } = setup({ goal: a, onSteer: vi.fn(() => pending.promise) });
    type("pour A");
    submit();
    update({ goal: { ...b, status: "completed" }, goals: [], readOnly: true });
    await act(async () => pending.reject(new Error("Coupure")));
    expect(screen.getByText(/Coupure/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Reprendre/ })).toBeNull();
    // « Ignorer » ferme l'avis mais ne perd pas le texte.
    fireEvent.click(button("Ignorer"));
    update({ goal: a, goals: [a], readOnly: false });
    expect(field().value).toBe("pour A");
  });

  it("quitte la saisie d'une nouvelle mission quand la mission affichée change", () => {
    const { update } = setup({ goal: a, goals: [a, b] });
    openMenu();
    fireEvent.click(screen.getByRole("menuitem", { name: "Nouvelle mission" }));
    type("Comparer");
    update({ goal: b });
    expect(field().placeholder).toBe(STEER);
    expect(field().value).toBe("");
    update({ goal: a });
    expect(field().placeholder).toBe(STEER);
    openMenu();
    fireEvent.click(screen.getByRole("menuitem", { name: "Nouvelle mission" }));
    expect(field().value).toBe("Comparer");
  });
});

describe("MissionDock : plusieurs missions", () => {
  const a = goal({ id: "a", title: "Mission A" });
  const b = goal({ id: "b", title: "Mission B" });

  it("garde un brouillon et un montant par mission", () => {
    const pausedA: GoalRecord = { ...a, status: "paused_budget" };
    const pausedB: GoalRecord = { ...b, status: "paused_budget" };
    const { props, update } = setup({ goal: pausedA, goals: [pausedA, pausedB] });
    type("pour A");
    fireEvent.change(screen.getByRole("spinbutton"), { target: { value: "5" } });
    fireEvent.change(screen.getByRole("combobox", { name: "Mission affichée" }), {
      target: { value: "b" },
    });
    expect(props.onSelectGoal).toHaveBeenCalledWith("b");
    update({ goal: pausedB });
    expect(field().value).toBe("");
    expect(screen.getByRole<HTMLInputElement>("spinbutton").value).toBe("0.50");
    type("pour B");
    update({ goal: pausedA });
    expect(field().value).toBe("pour A");
    expect(screen.getByRole<HTMLInputElement>("spinbutton").value).toBe("5");
  });

  it("applique la réussite et l'échec au brouillon d'origine", async () => {
    const first = deferred();
    const second = deferred();
    const onSteer = vi
      .fn<MissionDockProps["onSteer"]>()
      .mockReturnValueOnce(first.promise)
      .mockReturnValueOnce(second.promise);
    const { update } = setup({ goal: a, goals: [a, b], onSteer });
    type("pour A");
    submit();
    update({ goal: b });
    type("pour B");
    submit();
    expect(onSteer).toHaveBeenCalledTimes(2);

    await act(async () => first.reject(new Error("Coupure")));
    expect(screen.queryByRole("alert")).toBeNull();
    update({ goal: a });
    expect(field().value).toBe("pour A");
    expect(screen.getByRole("alert").textContent).toContain("Coupure");

    await act(async () => second.resolve());
    expect(field().value).toBe("pour A");
    update({ goal: b });
    expect(field().value).toBe("");
  });

  it("n'envoie jamais une consigne commencée comme nouvelle mission", () => {
    const { props, update } = setup({ goal: a });
    type("plus court");
    update({ goal: { ...a, status: "completed" } });
    expect(field().placeholder).toBe(CREATE);
    expect(field().value).toBe("");
    submit();
    expect(props.onCreate).not.toHaveBeenCalled();
  });
});

describe("MissionDock : barre et menu", () => {
  it("affiche le statut, l'avancement et Pause", () => {
    const { props } = setup({ goal: goal() });
    const root = screen.getByTestId("active-goal-hud");
    expect(within(root).getByText("En cours")).toBeTruthy();
    expect(within(root).getByText("Pipeline audio")).toBeTruthy();
    expect(within(root).getByText("50 %")).toBeTruthy();
    expect(screen.queryByRole("combobox")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Pause" }));
    expect(props.onPause).toHaveBeenCalledWith("goal_scene_1");
  });

  it("garde une mission annulée visible sans proposer de l'arrêter", () => {
    setup({ goal: goal({ status: "cancelled" }) });
    expect(screen.getByTestId("active-goal-hud").textContent).toContain("Annulé");
    openMenu();
    expect(screen.queryByRole("menuitem", { name: "Arrêter l'objectif" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Arrêt d'urgence" })).toBeNull();
  });

  it("n'offre aucune action en lecture seule", () => {
    setup({ goal: goal(), readOnly: true });
    expect(screen.getByText("Pipeline audio")).toBeTruthy();
    expect(screen.queryByRole("textbox")).toBeNull();
    expect(screen.queryByRole("button")).toBeNull();
  });

  it("actualise et arrête la mission affichée", () => {
    const { props } = setup({ goal: goal() });
    openMenu();
    fireEvent.click(screen.getByRole("menuitem", { name: "Actualiser" }));
    expect(props.onRefresh).toHaveBeenCalledWith("goal_scene_1");
    expect(screen.queryByRole("menu")).toBeNull();
    openMenu();
    fireEvent.click(screen.getByRole("menuitem", { name: "Arrêter l'objectif" }));
    expect(props.onCancel).toHaveBeenCalledWith("goal_scene_1");
  });

  it("confirme l'arrêt d'urgence, même avec une seule mission", () => {
    const { props } = setup({ goal: goal() });
    openMenu();
    fireEvent.click(screen.getByRole("button", { name: "Arrêt d'urgence" }));
    expect(props.onEmergencyStop).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Confirmer" }));
    expect(props.onEmergencyStop).toHaveBeenCalledTimes(1);
  });

  it("passe en nouvelle mission et en revient sans mélanger les brouillons", async () => {
    const { props } = setup({ goal: goal() });
    type("consigne");
    openMenu();
    fireEvent.click(screen.getByRole("menuitem", { name: "Nouvelle mission" }));
    expect(field().placeholder).toBe(CREATE);
    expect(field().value).toBe("");
    expect(document.activeElement).toBe(field());
    fireEvent.click(screen.getByRole("button", { name: "Revenir à la mission" }));
    expect(field().placeholder).toBe(STEER);
    expect(field().value).toBe("consigne");

    openMenu();
    fireEvent.click(screen.getByRole("menuitem", { name: "Nouvelle mission" }));
    type("autre mission");
    submit();
    expect(props.onCreate).toHaveBeenCalledWith("autre mission");
    expect(props.onSteer).not.toHaveBeenCalled();
    await waitFor(() => expect(field().placeholder).toBe(STEER));
  });

  it("se pilote au clavier et rend le focus à son bouton", () => {
    setup({ goal: goal() });
    const trigger = screen.getByRole("button", { name: "Plus d'actions" });
    openMenu();
    const first = screen.getByRole("menuitem", { name: "Nouvelle mission" });
    expect(document.activeElement).toBe(first);
    fireEvent.keyDown(first, { key: "ArrowDown" });
    expect(document.activeElement).toBe(screen.getByRole("menuitem", { name: "Actualiser" }));
    fireEvent.keyDown(document.activeElement!, { key: "End" });
    expect(document.activeElement).toBe(screen.getByRole("button", { name: "Arrêt d'urgence" }));
    fireEvent.keyDown(document.activeElement!, { key: "ArrowDown" });
    expect(document.activeElement).toBe(first);
    fireEvent.keyDown(first, { key: "Escape" });
    expect(screen.queryByRole("menu")).toBeNull();
    expect(document.activeElement).toBe(trigger);
  });

  it("ferme le menu au clic extérieur et au changement de mission", () => {
    const { update } = setup({ goal: goal() });
    openMenu();
    fireEvent.mouseDown(document.body);
    expect(screen.queryByRole("menu")).toBeNull();
    openMenu();
    update({ goal: goal({ id: "autre" }) });
    expect(screen.queryByRole("menu")).toBeNull();
  });
});
