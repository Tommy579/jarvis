import { expect, test } from "@playwright/test";

function makeTwelveStepGoal(id = "goal_12") {
  const now = "2026-12-17T10:00:00.000Z";
  const roles = ["research", "browser", "coder", "writer", "cli_agent"];
  const subtasks = Array.from({ length: 12 }, (_, i) => ({
    id: `step_${i + 1}`,
    goal_id: id,
    title: `Étape ${i + 1} · Analyse`,
    description: `Description de l'étape ${i + 1}`,
    instructions: `Exécuter l'étape ${i + 1}`,
    role_profile: roles[i % roles.length],
    assigned_model: "gemini-4-argon",
    depends_on: i < 4 ? [] : i < 8 ? [`step_${(i % 4) + 1}`] : [`step_${4 + (i % 4) + 1}`],
    status: i < 4 ? "completed" : i < 7 ? "running" : "pending",
    attempt: 1,
    max_attempts: 2,
    result: i < 4 ? "Terminé" : "",
    error: null,
    runs: [],
    created_at: now,
    updated_at: now,
  }));
  return {
    id,
    title: "Refonte carte agents",
    goal: "Construire et tester la carte interactive",
    status: "running",
    success_criteria: ["Tests verts"],
    verified_criteria: [],
    orchestrator_model: "gemini-4-argon",
    allowed_models: ["gemini-4-argon"],
    tokens_used: 12000,
    cost_usd: 0.04,
    max_cost_usd: 2.0,
    progress_pct: 42,
    current_phase: "Vague 2",
    final_summary: "",
    pause_reason: null,
    wake_at: null,
    sleep_reason: null,
    pivot_count: 0,
    autonomy_scope: null,
    revenue_oracle: null,
    mission_config: null,
    pending_secret_request: null,
    notify_on_finish: true,
    subtasks,
    events: [],
    created_at: now,
    updated_at: now,
    finished_at: null,
  };
}

test.describe("Carte vivante des agents", () => {
  test("glisser la carte puis Tout voir", async ({ page }) => {
    await page.goto("/goals");
    const map = page.getByTestId("agent-map");
    await expect(map).toBeVisible();

    await page.getByRole("button", { name: "Tout voir" }).click();
    await page.waitForTimeout(450);

    const jarvis = page.getByTestId("dag-node-__main_agent__");
    const before = await jarvis.boundingBox();
    expect(before).not.toBeNull();

    const box = await map.boundingBox();
    expect(box).not.toBeNull();
    await page.mouse.move(box!.x + box!.width * 0.7, box!.y + box!.height * 0.5);
    await page.mouse.down();
    await page.mouse.move(box!.x + box!.width * 0.5, box!.y + box!.height * 0.4, { steps: 6 });
    await page.mouse.up();

    const moved = await jarvis.boundingBox();
    expect(Math.hypot(moved!.x - before!.x, moved!.y - before!.y)).toBeGreaterThan(20);

    await page.getByRole("button", { name: "Tout voir" }).click();
    await expect(async () => {
      const after = await jarvis.boundingBox();
      expect(Math.hypot(after!.x - before!.x, after!.y - before!.y)).toBeLessThan(8);
    }).toPass({ timeout: 3000 });
  });

  test("déplacer un agent le ramène en place sans ouvrir le panneau", async ({ page }) => {
    await page.goto("/goals");
    const node = page.getByTestId("dag-node-agent:memory");
    await expect(node).toBeVisible();

    const before = await node.boundingBox();
    await page.mouse.move(before!.x + before!.width / 2, before!.y + before!.height / 2);
    await page.mouse.down();
    await page.mouse.move(before!.x + 60, before!.y + 40, { steps: 5 });
    await page.mouse.up();

    await expect(page.getByTestId("goal-side-panel")).toHaveCount(0);
    await expect(async () => {
      const after = await node.boundingBox();
      expect(Math.hypot(after!.x - before!.x, after!.y - before!.y)).toBeLessThan(4);
    }).toPass({ timeout: 3000 });
  });

  test("parcours au clavier seul : atteindre, ouvrir, fermer, focus rendu", async ({ page }) => {
    await page.goto("/goals");
    const jarvis = page.getByTestId("dag-node-__main_agent__");
    await jarvis.focus();
    await expect(jarvis).toBeFocused();

    await page.keyboard.press("ArrowLeft");
    const focused = page.locator('[data-testid^="dag-node-"]:focus');
    await expect(focused).toBeVisible();
    const focusedId = await focused.getAttribute("data-testid");
    expect(focusedId).not.toBe("dag-node-__main_agent__");

    await page.keyboard.press("Enter");
    await expect(page.getByTestId("goal-side-panel")).toBeVisible();

    await page.getByTestId("goal-side-panel").getByRole("button", { name: "Fermer", exact: true }).click();
    await expect(page.getByTestId("goal-side-panel")).toHaveCount(0);
    await expect(page.getByTestId(focusedId!)).toBeFocused();
  });

  test("lancer une mission depuis la page", async ({ page }) => {
    const created = makeTwelveStepGoal("goal_created");
    created.title = "Vérifier les performances web";
    let goalsList: unknown[] = [];
    await page.route("**/api/goals**", async (route) => {
      if (route.request().method() === "POST") {
        goalsList = [created];
        await route.fulfill({
          status: 200,
          contentType: "application/json",
          body: JSON.stringify(created),
        });
        return;
      }
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify(goalsList),
      });
    });

    await page.goto("/goals");
    const input = page.getByPlaceholder("Confier une mission à Jarvis…");
    await input.fill("Vérifier les performances web");
    await page.getByRole("button", { name: "Envoyer" }).click();

    await expect(page.getByTestId("active-goal-stage")).toBeVisible();
    await expect(page.getByTestId("active-goal-hud")).toContainText("Vérifier les performances web");
  });

  test("mouvement réduit : aucun décalage pendant un glissement", async ({ page }) => {
    await page.emulateMedia({ reducedMotion: "reduce" });
    await page.goto("/goals");
    const map = page.getByTestId("agent-map");
    await expect(map).toBeVisible();

    const box = await map.boundingBox();
    const jarvis = page.getByTestId("dag-node-__main_agent__");
    const mem = page.getByTestId("dag-node-agent:memory");
    const j0 = await jarvis.boundingBox();
    const m0 = await mem.boundingBox();

    await page.mouse.move(box!.x + box!.width * 0.7, box!.y + box!.height * 0.5);
    await page.mouse.down();
    await page.mouse.move(box!.x + box!.width * 0.55, box!.y + box!.height * 0.5, { steps: 4 });

    const j1 = await jarvis.boundingBox();
    const m1 = await mem.boundingBox();
    await page.mouse.up();

    // En mouvement réduit, la distance relative entre Jarvis et Mémoire ne varie pas.
    const dxJ = j1!.x - j0!.x;
    const dxM = m1!.x - m0!.x;
    expect(Math.abs(dxJ - dxM)).toBeLessThan(1.5);
  });

  test("vue d'ensemble 1440x900 avec 12 étapes : aucun nom visible ne recouvre un autre", async ({
    page,
  }) => {
    const goal12 = makeTwelveStepGoal();
    await page.route("**/api/goals**", async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify([goal12]),
      });
    });

    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto("/goals");
    await expect(page.getByTestId("dag-node-step_12")).toBeVisible();

    const boxes = await page.evaluate(() => {
      const labels = Array.from(document.querySelectorAll<HTMLElement>(".amap-node__label"));
      return labels
        .filter((el) => getComputedStyle(el).opacity !== "0")
        .map((el) => {
          const r = el.getBoundingClientRect();
          return { text: el.textContent ?? "", left: r.left, right: r.right, top: r.top, bottom: r.bottom };
        });
    });

    expect(boxes.length).toBeGreaterThan(10);
    for (let i = 0; i < boxes.length; i++) {
      for (let j = i + 1; j < boxes.length; j++) {
        const a = boxes[i];
        const b = boxes[j];
        const overlapX = Math.min(a.right, b.right) - Math.max(a.left, b.left);
        const overlapY = Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top);
        expect(overlapX > 2 && overlapY > 2).toBe(false);
      }
    }
  });

  test("captures 1440x900, 1280x720 et 390x844 en clair et sombre", async ({ page }) => {
    const goal12 = makeTwelveStepGoal();
    await page.route("**/api/goals**", async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify([goal12]),
      });
    });

    const sizes = [
      { width: 1440, height: 900, tag: "1440x900" },
      { width: 1280, height: 720, tag: "1280x720" },
      { width: 390, height: 844, tag: "390x844" },
    ];
    for (const scheme of ["dark", "light"] as const) {
      await page.emulateMedia({ colorScheme: scheme });
      for (const s of sizes) {
        await page.setViewportSize({ width: s.width, height: s.height });
        await page.goto("/goals");
        await expect(page.getByTestId("dag-node-step_1")).toBeVisible();
        await page.waitForTimeout(350);
        await page.screenshot({ path: `test-results/agents-map-${s.tag}-${scheme}.png` });
      }
    }
  });
});
