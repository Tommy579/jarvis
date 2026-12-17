# Carte vivante des agents — Plan d'implémentation

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Remplacer la page Agents par une grande carte explorable, sobre et animée, sans perdre une seule fonction actuelle.

**Architecture:** Des modules purs (affichage, placement, caméra, mouvement, message) portent toutes les règles et se testent sans DOM. Un composant `AgentMap` dessine les liens sur un canvas et les agents en boutons HTML, avec une boucle d'animation hors de l'état React. La nouvelle carte est construite à côté de l'ancienne, puis `GoalsPage` bascule à la tâche 8 et l'ancien code est supprimé.

**Tech Stack:** React 19, TypeScript, Zustand, TanStack Query, Vitest + Testing Library, Playwright. Aucune dépendance ajoutée.

**Spec:** `docs/superpowers/specs/2026-12-17-carte-agents-design.md`. Référence visuelle : `docs/superpowers/specs/2026-12-17-carte-agents-maquette.html`, à ouvrir avant les tâches 3 à 8.

## Global Constraints

- Pas de changement du backend, des API ni de `web/src/types/generated.ts`.
- Textes d'interface en français, tutoiement.
- Les `data-testid` existants restent : `agent-map`, `dag-node-<id>`, `active-goal-hud`, `active-goal-stage`, `empty-goal-stage`, `goal-side-panel`, `goal-node-inspector`, `goal-journal-list`, `goal-history-button`, `goal-history-drawer`, `goals-error-banner`, `archive-readonly-banner`.
- Les identifiants internes des nœuds ne changent pas.
- Couleurs via les jetons de `web/src/styles/theme.css`, en thème clair et sombre. Bleu accent : activité et boutons principaux. Orange : ce qui attend Tom. Rouge : bloqué ou en échec.
- Un statut est toujours écrit, jamais seulement coloré. Contraste des textes : 4,5:1 au moins.
- Zones cliquables d'au moins 44 × 44 px.
- `prefers-reduced-motion` : ni inertie, ni impulsion, ni reflet, ni glissade.
- Le code de la maquette est jetable : reprendre les valeurs, pas la structure.
- `goalTopology.ts`, `GoalTrackerCard.tsx` et leurs styles ne sont pas modifiés.
- Commandes lancées depuis `web/`. Point de départ : 119 tests verts, `npx tsc -b --noEmit` sans erreur.

## Review Focus

- **Secret annoncé en direct** : `goal.updated` ne transporte pas `pending_secret_request`, qui arrive au rafraîchissement suivant (4 s). Pendant ce délai, `pause_reason` commence par « Secret requis ( » : le champ doit déjà être masqué. → test tâche 5.
- **Rafraîchissement pendant un geste** : des données arrivent toutes les 4 s. Elles ne doivent ni recadrer la caméra ni lâcher l'agent tenu. → test tâche 6.
- **Double envoi** (Entrée deux fois) : une seule mission créée. → test tâche 5.
- **Plan inhabituel** : rôle inconnu, dépendance vers une étape absente ou dépendances en boucle. La carte s'affiche quand même. → tests tâches 1 et 2.
- **Réglages pas encore chargés ou en erreur** : « Vérification… » puis « État inconnu », jamais « Non configuré » à tort. → test tâche 1.

## Fichiers

| Fichier | Rôle |
|---|---|
| `src/lib/agentDisplay.ts` | Nom, famille, niveau, état affiché de chaque nœud, phrase de résumé |
| `src/lib/agentLayout.ts` | Placement |
| `src/lib/agentCamera.ts` | Cadrage et zoom |
| `src/lib/agentMotion.ts` | Réglages et physique |
| `src/lib/missionComposer.ts` | Comportement du champ de message |
| `src/hooks/useAgentMap.ts` | Gestes, caméra, boucle d'animation, dessin |
| `src/components/agent-map/AgentMap.tsx`, `MapNode.tsx` | La carte et ses boutons |
| `src/components/agent-map/FamilyBar.tsx`, `MissionDock.tsx` | Familles et barre de mission |
| `src/components/agent-map/panel/` | `AgentPanel.tsx`, `AgentDetails.tsx`, `AgentJournal.tsx`, `HeartbeatLauncher.tsx`, `MissionMoney.tsx` |
| `src/styles/agent-map.css` | Styles de la page, importés après `theme.css`, dans la couche `components` |

Écart assumé avec la spec : l'état d'affichage vit dans `agentDisplay.ts` plutôt que dans `agentScene.ts`, qui fait déjà 1 755 lignes. La carte est un nouveau composant `AgentMap`, pour que chaque commit reste fonctionnel jusqu'à la bascule.

---

### Task 1: État affiché, noms et résumé

**Files:**
- Create: `web/src/lib/agentDisplay.ts`
- Create: `web/src/tests/fixtures/agentScene.ts` (`SAMPLE_MODELS`, `makeGoal` et `baseInput`, extraits de `agentScene.test.tsx`)
- Modify: `web/src/tests/agentScene.test.tsx` (importe ces fixtures)
- Test: `web/src/tests/agentDisplay.test.ts`

**Interfaces:**
- Consumes: `AgentScene`, `AgentSceneInput`, `SceneNode`, les constantes d'identifiants de `agentScene.ts`, `getAgentRoleMeta` de `goalTopology.ts`.
- Produces:

```ts
export type AgentFamily = "jarvis" | "cap" | "mission" | "business" | "video" | "heartbeat" | "trading";
export type DisplayState =
  | "run" | "ask" | "blocked" | "done" | "wait" | "skipped"
  | "ready" | "unconfigured" | "paused" | "checking" | "unknown";
export type LinkStyle = "plain" | "dashed" | "active" | "done";
export type QueryState = "loading" | "error" | "ready";
export interface DisplayInput extends AgentSceneInput {
  sources: Record<"models" | "mcp" | "heartbeat" | "trading" | "tiktok" | "ventures", QueryState>;
}
export interface NodeDisplay {
  name: string; fullName: string; role: string; family: AgentFamily; level: 0 | 1 | 2;
  state: DisplayState; stateText: string; link: LinkStyle; progress?: number; // 0..100
}
export const FAMILIES: Record<AgentFamily, { label: string; hue: number }>;
export function computeDisplay(scene: AgentScene, input: DisplayInput): Record<string, NodeDisplay>;
export function summarize(scene: AgentScene, display: Record<string, NodeDisplay>, input: DisplayInput, nowMs: number): string;
```

- `name` est coupé à 24 caractères avec « … » ; `fullName` ne l'est jamais. `role` est une phrase simple, reprise de la maquette pour chaque agent connu.
- `link` : `run` → `active`, `done` → `done`, `unconfigured`, `paused`, `unknown` → `dashed`, sinon `plain`.

- [ ] **Step 1: Créer la branche et committer la spec, la maquette et ce plan**

```bash
git switch -c feat/carte-agents
git add -- docs/superpowers/specs/2026-12-17-carte-agents-design.md docs/superpowers/specs/2026-12-17-carte-agents-maquette.html docs/superpowers/plans/2026-12-17-carte-agents.md
git commit -m "docs(agents): conception, maquette et plan de la carte vivante"
```

- [ ] **Step 2: Extraire les fixtures, puis écrire les tests**

`display(overrides)` construit la scène et appelle `computeDisplay`, avec toutes les `sources` à `"ready"` par défaut.

```ts
it.each([
  ["__main_agent__", "Jarvis", "jarvis", 0],
  ["agent:triage", "Alertes", "cap", 2],
  ["agent:mcp", "Outils connectés", "cap", 2],
  ["agent:hocs", "Vérification", "mission", 2],
  ["orchestrator:general_subagent", "Renfort", "mission", 2],
  ["orchestrator:ceo", "Projets business", "business", 1],
  ["orchestrator:heartbeat", "Heartbeat", "heartbeat", 1],
  ["orchestrator:trading", "Trading", "trading", 1],
  ["subrole:cli_agent", "Terminal", "mission", 2],
])("%s s'affiche %s", (id, name, family, level) => {
  expect(display()[id]).toMatchObject({ name, family, level });
});

// États : identifiant, variation, état, texte exact
// TikTok connecté / clés sans compte / sans clés
["ready", "Prêt"], ["ask", "Compte à connecter"], ["unconfigured", "Non configuré"]
// Heartbeat sans prod ni local ; Trading configured: false
["unconfigured", "Non configuré"]
// emergency_stop: true, sur orchestrator:heartbeat configuré
["paused", "Arrêté"]
// sources.heartbeat "loading" puis "error"
["checking", "Vérification…"], ["unknown", "État inconnu"]
// étapes : pending, running, retrying, stalled, failed, completed, skipped
["wait", "À venir"], ["run", "Au travail"], ["run", "Nouvel essai"], ["blocked", "Bloqué"],
["blocked", "Échec"], ["done", "Terminé"], ["skipped", "Ignoré"]
// Jarvis selon la mission : waiting_user, waiting_approval, paused_budget
["ask", "Attend ta réponse"], ["ask", "Attend ton accord"], ["ask", "Budget atteint"]
// mission paused / sleeping, sur le chef de mission
["paused", "En pause"], ["paused", "En veille"]
```

Autres tests, un `it` chacun :
- une étape `running` avec `last_tool: "web_search"` a pour `stateText` « Utilise web_search » ;
- deux étapes `research` affichent leurs titres, une seule affiche « Recherche » ;
- rôle inconnu `"foo_bar"` : `name` vaut le titre de l'étape, `family` vaut `mission`, rien ne lève ;
- titre de 80 caractères : `name.length <= 24`, `fullName` complet ;
- deux missions actives : chaque chef de mission porte le titre de la sienne.

Pour `summarize`, une assertion par ligne, dans cet ordre de priorité :

```ts
"Arrêt d'urgence actif. Tous les agents sont arrêtés."
"Connexion perdue. La carte montre le dernier état connu."
"Jarvis a besoin de toi pour continuer."        // une mission attend
"2 missions attendent ta réponse."              // plusieurs
"La mission est en pause."
"1 agent travaille pour toi." / "3 agents travaillent pour toi."   // Jarvis et les chefs de mission ne comptent pas
"Jarvis prépare la mission."                    // mission active, aucune étape au travail
"Mission terminée."                             // finie depuis moins de 5 min
"Tout est calme. TikTok attend que tu connectes ton compte."
"Tout est calme."
```

- [ ] **Step 3: Vérifier l'échec** — `npx vitest run src/tests/agentDisplay.test.ts` → FAIL, module introuvable.
- [ ] **Step 4: Implémenter `agentDisplay.ts`**. Ne pas déduire « non configuré » de `availability` : lire `models` (rôle absent), `heartbeatStatus.environments.*.configured`, `tradingStatus.configured`, `tiktokStatus.client_configured`, et `mcpServers` (aucun connecté).
- [ ] **Step 5: Vérifier** — `npx vitest run src/tests/agentDisplay.test.ts src/tests/agentScene.test.tsx && npx tsc -b --noEmit` → PASS.
- [ ] **Step 6: Commit** — `feat(agents): état affiché, noms clairs et phrase de résumé`.

---

### Task 2: Placement automatique

**Files:**
- Create: `web/src/lib/agentLayout.ts`
- Test: `web/src/tests/agentLayout.test.ts`

**Interfaces:**
- Consumes: `AgentScene`, `NodeDisplay`.
- Produces:

```ts
export const RADIUS: readonly [58, 40, 30];
export const LABEL_ZOOM = 0.5; // zoom auquel la lisibilité est garantie
export interface PlacedNode { id: string; x: number; y: number; level: 0 | 1 | 2; parentIds: string[]; labelSide: "up" | "down" }
export interface PlacedEdge { id: string; fromId: string; toId: string }
export interface AgentLayout { nodes: PlacedNode[]; byId: Record<string, PlacedNode>; edges: PlacedEdge[]; bounds: { minX: number; minY: number; maxX: number; maxY: number } }
export function labelBox(node: PlacedNode, name: string): { left: number; right: number; top: number; bottom: number };
export function findConflicts(layout: AgentLayout, names: Record<string, string>): string[];
export function layoutAgents(scene: AgentScene, display: Record<string, NodeDisplay>): AgentLayout;
```

`labelBox` estime le nom à 7,4 px par caractère plus 8, sur deux lignes de 18 px, le tout divisé par `LABEL_ZOOM`. `findConflicts` renvoie une ligne par recouvrement (disque ou nom) et par lien passant à moins de `rayon + 6` d'un agent non relié.

- [ ] **Step 1: Écrire les tests**

```ts
it.each([1, 5, 12, 25])("place %i étapes sans conflit", (n) => {
  const { layout, names } = place([goalWith(n)]);
  expect(findConflicts(layout, names)).toEqual([]);
});
it("place 3 missions de 12 étapes sans conflit", …);
it("place 10 projets business sans conflit", …);
it("garde les positions quand seuls les statuts changent", () => {
  expect(positions(goalWith(12, "pending"))).toEqual(positions(goalWith(12, "running")));
});
it("met Jarvis à l'origine et la mission de gauche à droite", () => {
  // main = (0,0) ; chef.x > 0 ; chaque vague plus à droite que la précédente ; vérification en dernier
});
it("limite une colonne à 5 étapes", …);
it("place la vérification au bout de la branche Mission sans mission", …); // agent:hocs
it.each([["absente", ["nope"]], ["en boucle", ["s2"]]])("supporte une dépendance %s", (_l, deps) => {
  const { layout } = place([goalWithDeps({ s1: deps, s2: ["s1"] })]);
  expect(layout.byId.s1).toBeDefined();
  expect(layout.edges.every((e) => layout.byId[e.fromId] && layout.byId[e.toId])).toBe(true);
});
```

- [ ] **Step 2: Vérifier l'échec** — `npx vitest run src/tests/agentLayout.test.ts` → FAIL.
- [ ] **Step 3: Implémenter `layoutAgents`**

Positions de départ tirées de la maquette (angle en degrés, 0 à droite, sens horaire ; x × 1,12 et y × 0,9) :

| Élément | Angle, rayon |
|---|---|
| Mémoire, Vision, Voix, Alertes, Réflexion, Outils connectés | -143/350, -163/480, 178/340, 161/490, 142/355, 124/490 |
| TikTok, Projets business | -106/400, -57/400 |
| Renfort, Trading, Heartbeat | 72/300, 98/400, 49/440 |
| Chef de mission | (430, 0) |

Méthode, déterministe :
1. Poser les secteurs, puis les enfants vers l'extérieur de leur parent.
2. Mission : colonnes de 5 étapes au plus par vague, pas vertical de 180, pas horizontal `max(270, demi-largeurs des noms voisins + 24)`, une colonne sur deux décalée d'un demi-pas. Plusieurs missions : empilées, centrées sur y = 0.
3. Retirer les liens redondants (A→C quand A→B→C existe) et les liens vers un nœud absent.
4. Si la mission empiète sur un autre secteur, pousser ce secteur vers l'extérieur le long de son angle.
5. Tant que `findConflicts` n'est pas vide, au plus 200 fois : déplacer verticalement de `rayon + 12` l'agent de niveau 2 en cause, du côté le plus libre. Si cela ne suffit pas, multiplier les pas par 1,15 et recommencer, au plus 6 fois. Au-delà, garder le meilleur résultat.

- [ ] **Step 4: Vérifier** — même commande → PASS. Ajouter une assertion : 3 missions de 25 étapes placées en moins de 50 ms.
- [ ] **Step 5: Commit** — `feat(agents): placement automatique de la carte`.

---

### Task 3: Mouvement

**Files:**
- Create: `web/src/lib/agentMotion.ts`
- Test: `web/src/tests/agentMotion.test.ts`

**Interfaces:**
- Consumes: `PlacedNode`.
- Produces:

```ts
export const FLOW: readonly { share: number; stiffness: number; damping: number; maxLagPx: number }[];
// [0.05,170,24,5] [0.22,90,13,26] [0.62,40,7.2,78]
export const HOVER = { scale: 1.14, selectedScale: 1.1, stiffness: 260, damping: 17, pulsePerSec: 1.7, dimOpacity: 0.38 };
export const RETURN = { stiffness: 130, damping: 21 };
export const GLIDE = { maxPxPerSec: 900, friction: 4, cameraShare: 0.3 };
export interface Body { id: string; x: number; y: number; scale: number; lagX: number; lagY: number }
export interface Motion {
  bodies: ReadonlyMap<string, Body>;
  sync(nodes: PlacedNode[]): void;                       // nouveaux : partent du parent ; existants : gardent leur position
  pushCamera(dx: number, dy: number, zoom: number, source: "gesture" | "auto"): void; // déplacement en unités monde
  hold(id: string, x: number, y: number): void;
  release(): void;
  setHover(id: string | null): void;
  setSelected(id: string | null): void;
  step(dtSec: number): boolean;                          // false quand tout est au repos
}
export function createMotion(opts: { reduced: boolean }): Motion;
```

- [ ] **Step 1: Écrire les tests**. `pan(speed)` applique 12 images de `speed` px puis renvoie le retard maximal à l'écran par niveau.

```ts
it("retarde davantage les petits agents", () => { const [a, b, c] = pan(14); expect(a).toBeLessThan(b); expect(b).toBeLessThan(c); });
it("retarde davantage quand le geste est fort", () => { expect(pan(4)[2]).toBeLessThan(pan(14)[2]); expect(pan(14)[2]).toBeLessThan(pan(42)[2]); });
it("respecte les plafonds", () => { const r = pan(400); [5, 26, 78].forEach((m, i) => expect(r[i]).toBeLessThanOrEqual(m)); });
it("revient exactement en place en 2 s", () => { /* step 1/60 × 120 : retard 0, position = placement, step() renvoie false */ });
it("ne bouge pas en mouvement réduit", () => { expect(pan(42, { reduced: true })).toEqual([0, 0, 0]); });
it("un déplacement automatique donne 30 % de l'effet", …);
it("les enfants suivent à moitié un parent tenu, puis tout revient", …);
it("sync pendant hold garde l'agent tenu sous le pointeur", …);
it("un nouvel agent part de la position de son parent", …);
it("reste stable avec dt = 0,1 s", …); // onglet ralenti : aucune valeur non finie, plafonds respectés
```

- [ ] **Step 2: Vérifier l'échec** — `npx vitest run src/tests/agentMotion.test.ts` → FAIL.
- [ ] **Step 3: Implémenter**. Pas interne de 12 ms au plus. Retard affiché : `max * tanh(brut / max)`, brut borné à 3 × max, le tout divisé par le zoom. Raideur multipliée par `1.2 - 0.45 * min(1, distance / 1060)`. Cible du retard : 50 % de celui du parent (moyenne s'il y en a plusieurs). Au repos sous 0,05 px et 0,05 px/s : caler sur la valeur exacte.
- [ ] **Step 4: Vérifier** → PASS. **Step 5: Commit** — `feat(agents): inertie et ressorts de la carte`.

---

### Task 4: Caméra

**Files:**
- Create: `web/src/lib/agentCamera.ts`
- Test: `web/src/tests/agentCamera.test.ts`

**Interfaces:**
- Consumes: `AgentLayout`, `RADIUS`.
- Produces:

```ts
export const ZOOM = { min: 0.3, max: 2.2, fitMax: 1.15, overviewMin: 0.5, hideSmallNames: 0.46, showAllStatus: 0.8 };
export interface Camera { x: number; y: number; zoom: number }
export interface Viewport { width: number; height: number; insets: { top: number; right: number; bottom: number; left: number } }
export function toScreen(c: Camera, v: Viewport, x: number, y: number): [number, number];
export function toWorld(c: Camera, v: Viewport, sx: number, sy: number): [number, number];
export function zoomAt(c: Camera, v: Viewport, factor: number, sx: number, sy: number): Camera;
export function frameNodes(layout: AgentLayout, ids: string[], v: Viewport): Camera;
export function initialCamera(layout: AgentLayout, v: Viewport, missionIds: string[]): Camera;
```

- [ ] **Step 1: Écrire les tests**
  - `toWorld(toScreen(p))` redonne `p`, avec des marges asymétriques ;
  - `zoomAt` garde fixe le point sous le pointeur et reste entre 0,3 et 2,2 ;
  - `frameNodes` : tous les disques demandés tiennent dans la zone hors marges ; `ids` vide ou inconnus cadre tout ;
  - `initialCamera` : 1440 × 900 voit tout ; 390 × 844 avec mission cadre la mission ; sans mission, Jarvis et les capacités ;
  - fenêtre de taille 0 : résultat fini.
- [ ] **Step 2: Vérifier l'échec** — `npx vitest run src/tests/agentCamera.test.ts` → FAIL.
- [ ] **Step 3: Implémenter. Step 4: Vérifier** → PASS.
- [ ] **Step 5: Commit** — `feat(agents): cadrage et zoom de la carte`.

---

### Task 5: Barre de mission et champ de message

**Files:**
- Create: `web/src/lib/missionComposer.ts`, `web/src/components/agent-map/MissionDock.tsx`
- Test: `web/src/tests/missionDock.test.tsx`

**Interfaces:**
- Consumes: `GoalRecord`, `GOAL_STATUS_META` et `ACTIVE_STATUSES` (à déplacer de `GoalsPage.tsx` vers `missionComposer.ts`, exportés).
- Produces:

```ts
export type ComposerMode = "create" | "steer" | "answer" | "budget" | "secret" | "hidden";
export function getComposerMode(goal: GoalRecord | null, readOnly: boolean): ComposerMode;
export function pickDefaultGoal(active: GoalRecord[]): GoalRecord | null; // la plus ancienne en attente de Tom, sinon la plus récente
export interface MissionDockProps {
  goal: GoalRecord | null; goals: GoalRecord[]; readOnly: boolean; busy: boolean;
  onSelectGoal(id: string): void;
  onCreate(text: string): Promise<void>;
  onSteer(goalId: string, text: string, extraBudgetUsd: number | null): Promise<void>;
  onPause(id: string): void; onResume(id: string): void; onCancel(id: string): void;
  onRefresh(id: string): void; onEmergencyStop(): void; onOpenVault(): void;
}
```

Textes exacts : « Confier une mission à Jarvis… », « Ajouter une consigne… », « Ta réponse… », « Ajouter et reprendre », « Ouvrir le coffre ». Menu « Plus d'actions » : « Nouvelle mission », « Actualiser », « Arrêter l'objectif », « Arrêt d'urgence » (avec `ConfirmButton`).

- [ ] **Step 1: Écrire les tests**

```ts
expect(getComposerMode(null, false)).toBe("create");
expect(getComposerMode(goal({ status: "running" }), false)).toBe("steer");
expect(getComposerMode(goal({ status: "waiting_user", pause_reason: "Quel budget ?" }), false)).toBe("answer");
expect(getComposerMode(goal({ status: "paused_budget" }), false)).toBe("budget");
expect(getComposerMode(goal({ status: "waiting_user", pending_secret_request: secret }), false)).toBe("secret");
// temps réel : le détail du secret n'est pas encore arrivé
expect(getComposerMode(goal({ status: "waiting_user", pause_reason: "Secret requis (STRIPE / api_key) : paiement" }), false)).toBe("secret");
expect(getComposerMode(goal({ status: "completed" }), false)).toBe("create");
expect(getComposerMode(goal({}), true)).toBe("hidden");
```

Sur le composant :
- mode `secret` : aucun `textbox`, la raison est affichée, « Ouvrir le coffre » appelle `onOpenVault`, « Reprendre » appelle `onResume` ;
- le passage de `steer` à `secret` pendant la frappe retire le champ et n'envoie rien ;
- deux soumissions de suite avant la réponse : `onCreate` appelé une fois ;
- `onCreate` rejetée : le texte reste dans le champ ; résolue : le champ se vide ;
- mode `budget` : envoi sans texte possible, `onSteer` reçoit le montant ; hors de 0,10 à 20 $, le bouton est désactivé ;
- changer de mission affichée garde un brouillon séparé par mission, pour ne pas envoyer une réponse à la mauvaise ;
- « Arrêt d'urgence » présent avec une seule mission, et confirmé avant l'appel.

- [ ] **Step 2: Vérifier l'échec** — `npx vitest run src/tests/missionDock.test.tsx` → FAIL.
- [ ] **Step 3: Implémenter. Step 4: Vérifier** — même commande et `npx tsc -b --noEmit` → PASS.
- [ ] **Step 5: Commit** — `feat(agents): barre de mission et champ de message`.

---

### Task 6: La carte

**Files:**
- Create: `web/src/hooks/useAgentMap.ts`, `web/src/components/agent-map/AgentMap.tsx`, `MapNode.tsx`, `FamilyBar.tsx`, `web/src/styles/agent-map.css`
- Modify: `web/src/main.tsx` (import du CSS)
- Test: `web/src/tests/agentMap.test.tsx`

**Interfaces:**
- Consumes: tout ce que produisent les tâches 1 à 4.
- Produces:

```ts
export interface AgentMapHandle { focusNode(id: string): void; frame(ids: string[]): void; fit(): void }
export interface AgentMapProps {
  layout: AgentLayout; display: Record<string, NodeDisplay>; icons: Record<string, IconName>;
  selectedId: string | null; onSelect(id: string | null): void;
  missionIds: string[]; insets: Viewport["insets"]; live: boolean; ariaLabel: string;
}
export const AgentMap: React.ForwardRefExoticComponent<AgentMapProps & React.RefAttributes<AgentMapHandle>>;
export function FamilyBar(props: { families: AgentFamily[]; onPick(f: AgentFamily): void }): JSX.Element;
```

- [ ] **Step 1: Écrire les tests**. jsdom n'a pas de canvas : `getContext` renvoie `null` et le composant doit fonctionner sans dessiner. Simuler la taille avec `clientWidth` et `clientHeight`, et piloter `requestAnimationFrame` à la main.
  - chaque agent est un `button` nommé « Mémoire, Prêt », avec `data-testid="dag-node-agent:memory"` ;
  - un clic appelle `onSelect(id)` ; un second clic, le fond ou Échap appellent `onSelect(null)` ;
  - glisser un agent de plus de 5 px n'appelle pas `onSelect` ; 4 px l'appelle ;
  - glisser le fond déplace la caméra ; la molette zoome sans Ctrl et avec Ctrl ;
  - flèche droite depuis Jarvis : focus sur un agent plus à droite ; `+`, `-`, `0` agissent ; un seul agent a `tabIndex=0`, les autres `-1` ;
  - **nouvelles données pendant un glissement** : re-rendre avec un nouveau `layout` de mêmes positions ne change ni la caméra ni l'agent tenu ;
  - re-rendu avec d'autres statuts : la caméra ne bouge pas ;
  - `focusNode` sur un identifiant absent ne lève pas ;
  - `FamilyBar` : un bouton par famille présente, un clic appelle `onPick` ;
  - `live={false}` : aucune animation d'activité demandée ;
  - au repos, plus aucun `requestAnimationFrame` en attente ; idem après démontage ;
  - annonces : un changement de 3 statuts produit une seule annonce, un changement de pourcentage aucune.
- [ ] **Step 2: Vérifier l'échec** — `npx vitest run src/tests/agentMap.test.tsx` → FAIL.
- [ ] **Step 3: Implémenter `useAgentMap`**. Les positions, l'échelle et les liens sont écrits directement dans le DOM et le canvas, jamais dans l'état React. Un glissement commence à 5 px, deux pointeurs font un pincement. `touch-action: none` sur la carte seulement. La boucle s'arrête quand `step()` renvoie `false`, que la caméra est arrivée et qu'aucun lien n'est actif, ou quand l'onglet est caché.
- [ ] **Step 4: Implémenter le dessin et les styles** d'après la spec :
  - liens droits : 1,15 px au repos, 1,6 px en bleu si actifs, 2,4 px au survol, pointillés `3 5` ; arrêt au bord des disques ;
  - reflet des liens actifs : segment d'un quart du lien, 0,38 trajet par seconde ;
  - survol : halo, impulsion de l'agent vers ses voisins, autres agents à 38 % ;
  - rayon minimal à l'écran de 18 px (niveaux 0 et 1) et 14 px (niveau 2) ; zone cliquable de 44 px par un pseudo-élément ;
  - onde fine de 0,9 s autour d'un agent qui démarre ou se termine ;
  - sous un zoom de 0,46, les agents de niveau 2 perdent leur nom, sauf `run`, `ask`, `blocked`, survolés, sélectionnés ou au focus ; au-dessus de 0,8, tous affichent leur statut ;
  - couleurs du canvas relues quand le thème change.
- [ ] **Step 5: Vérifier** — `npx vitest run src/tests/agentMap.test.tsx && npx tsc -b --noEmit` → PASS.
- [ ] **Step 6: Commit** — `feat(agents): carte explorable avec liens droits et survol animé`.

---

### Task 7: Le panneau

**Files:**
- Create: `web/src/components/agent-map/panel/AgentPanel.tsx`, `AgentDetails.tsx`, `AgentJournal.tsx`, `HeartbeatLauncher.tsx`, `MissionMoney.tsx`
- Create: `web/src/lib/agentJournal.ts` (calculs `events` et `currentTasks`, extraits sans changement de `SidePanel.tsx`)
- Test: `web/src/tests/agentPanel.test.tsx`

**Interfaces:**
- Consumes: `NodeDisplay`, `SceneNode`, `TikTokPublishPanel`, `CeoSidePanelSection`, `VentureDetailSidePanelSection`.
- Produces: `AgentPanel`, avec les props actuelles de `SidePanel`, moins `open` et `onToggleOpen`, plus :

```ts
display: Record<string, NodeDisplay>;
onClose(): void;
spending: { frozen: boolean } | null;
onToggleSpending(): void;
```

`selectedNode: null` affiche le journal global. `SidePanel.tsx` reste en place jusqu'à la tâche 8.

- [ ] **Step 1: Porter les tests du panneau**. Copier dans `agentPanel.test.tsx`, en visant `AgentPanel`, les tests de `agentScene.test.tsx` qui protègent une fonction : journal filtré par sous-agent, tâche actuelle et historique, consignes longues avec « Voir plus », critères Validé ou Non validé, tâches parallèles de Renfort. Ajouter :
  - ordre : nom et statut, phrase de rôle, action principale, « En ce moment », « Relié à », « Détails techniques » replié ;
  - modèle, raisonnement, jetons, coût, tentatives et modèles autorisés sont dans « Détails techniques », absents ailleurs ;
  - une erreur ou un résultat est visible sans rien déplier ;
  - « Relié à » appelle `onSelectAndFocus` ;
  - à l'ouverture, le focus va sur « Fermer » ;
  - le panneau du chef de mission affiche ventes, déploiements, offres et gel des dépenses quand `mission_config` les contient ; un lien non http(s) reste du texte (`isSafeHttpUrl`) ;
  - TikTok, Heartbeat et CEO : leurs sections sont rendues et leurs actions appelées avec les mêmes arguments qu'avant.
- [ ] **Step 2: Vérifier l'échec** — `npx vitest run src/tests/agentPanel.test.tsx` → FAIL.
- [ ] **Step 3: Implémenter**. Panneau de 340 px à droite ; sous 760 px, feuille en bas de 52 % de haut au plus.
- [ ] **Step 4: Vérifier** — même commande et `npx tsc -b --noEmit` → PASS.
- [ ] **Step 5: Commit** — `feat(agents): panneau de détail simplifié`.

---

### Task 8: Bascule de la page et nettoyage

**Files:**
- Modify: `web/src/pages/GoalsPage.tsx`, `web/src/App.tsx` (passe `onOpenVault={() => navigate("/config")}`), `web/src/pages/ConfigPage.tsx` (`id="coffre"` sur la section « Coffre & Monétisation »)
- Modify: `web/src/lib/agentScene.ts` (retirer `layoutAgentScene` et les types de placement), `web/src/styles/theme.css`
- Modify: `web/src/tests/agentScene.test.tsx`, `web/src/tests/goalTopology.test.tsx`
- Delete: `GraphCanvas.tsx`, `AgentNode.tsx`, `AgentEdge.tsx`, `MapControls.tsx`, `SidePanel.tsx`, `hooks/useGraphPanZoom.ts`, `hooks/usePointerReactiveGraph.ts`
- Test: `web/src/tests/agentsPage.test.tsx`

**Interfaces:**
- Consumes: `AgentMap`, `FamilyBar`, `MissionDock`, `AgentPanel`, `computeDisplay`, `summarize`, `layoutAgents`, `pickDefaultGoal`.
- Produces: `GoalsPage({ onOpenVault }: { onOpenVault?: () => void })`.

- [ ] **Step 1: Écrire les tests de page**
  - au premier affichage, pas de panneau ouvert, même si `jarvis_goals_panel_open` vaut `"1"` (clé retirée) ;
  - `?provider=tiktok` ouvre le panneau TikTok et nettoie l'URL ;
  - sans mission, envoyer un texte appelle `createGoal({ goal, notify_on_finish: true })`, puis la carte cadre la nouvelle mission ;
  - en mode Ask, le texte part préfixé par `/ask `, comme avec `/goal` ;
  - un secret demandé n'appelle jamais `steerGoal` ;
  - « Journal » ouvre le journal global ; un événement lié sélectionne et cadre l'agent ;
  - une archive ouverte est en lecture seule et « Revenir au direct » la quitte ;
  - erreur de `/api/goals` après un premier succès : bandeau affiché **et** carte conservée ;
  - l'agent sélectionné disparaît : le panneau se ferme et le focus va sur la carte.
- [ ] **Step 2: Vérifier l'échec** — `npx vitest run src/tests/agentsPage.test.tsx` → FAIL.
- [ ] **Step 3: Brancher les nouveaux composants dans `GoalsPage`**. `layoutAgents` est mémorisé sur la structure (identifiants, parents, noms), pas sur les statuts. `onOpenVault` va sur `/config`, puis fait défiler jusqu'à `#coffre`.
- [ ] **Step 4: Supprimer l'ancien code**. Vérifier d'abord avec `grep -rn "GraphCanvas\|useGraphPanZoom\|usePointerReactiveGraph\|layoutAgentScene\|SidePanel\b" src`. Dans `theme.css`, retirer seulement les classes `agent-map*`, `agent-node*`, `agent-edge*`, `agent-sidepanel*`, `goal-stage*` et `goal-hud*` qu'aucun fichier de `src/` n'utilise plus.
- [ ] **Step 5: Adapter les anciens tests**. Supprimer ceux qui visent l'ancien placement, le zoom affiché en % et le projecteur. Garder l'assertion sur `setGoals` sans doublon, dans un test à part. Garder tous ceux sur les données de la scène.
- [ ] **Step 6: Vérifier** — `npx vitest run && npm run build` → tout passe, aucun import mort.
- [ ] **Step 7: Commit** — `feat(agents): nouvelle page Agents`.

---

### Task 9: Parcours réels, rendu et fluidité

**Files:**
- Modify: `web/tests/app.spec.ts`
- Create: `web/tests/agents-map.spec.ts`
- Modify: `web/playwright.config.ts` (ajouter ce fichier au projet `mock`), `CHANGELOG.md`

**Interfaces:**
- Consumes: la page complète et `mock-server.mjs`. Les grands jeux de données passent par `page.route("**/api/goals**", …)`, sans modifier le mock.

- [ ] **Step 1: Mettre à jour `app.spec.ts`** pour les libellés qui ont changé, sans retirer de parcours : carte, détail d'un agent, 375 px sans débordement, arrêt d'une mission, historique, bandeau d'erreur 500.
- [ ] **Step 2: Écrire `agents-map.spec.ts`**
  - déplacer la carte, puis « Tout voir » ;
  - déplacer un agent : il revient en place et le panneau reste fermé ;
  - parcours au clavier seul : atteindre un agent, l'ouvrir, le fermer, le focus revient ;
  - lancer une mission depuis la page ;
  - mouvement réduit : aucun décalage pendant un glissement ;
  - en vue d'ensemble à 1440 × 900, aucun nom visible n'en recouvre un autre, avec 12 étapes ;
  - captures à 1440 × 900, 1280 × 720 et 390 × 844, en clair et sombre, enregistrées dans `test-results/`.
- [ ] **Step 3: Lancer** — `npx playwright test --project=mock` → PASS.
- [ ] **Step 4: Comparer les captures à la maquette** et corriger les écarts d'aspect. Contrôler les contrastes des textes dans les deux thèmes.
- [ ] **Step 5: Mesurer la fluidité, sans rien lancer d'autre en parallèle** : 60 agents, 3 secondes de déplacement continu, navigateur avec affichage. Attendu : 55 images par seconde au moins. Noter la valeur obtenue dans le message de commit.
- [ ] **Step 6: Vérifier avec le vrai Jarvis** déjà lancé, en lecture seule : ouvrir la page, parcourir les panneaux, sans lancer de mission ni d'action.
- [ ] **Step 7: Compléter `CHANGELOG.md`, puis commit** — `test(agents): parcours de la carte et mesure de fluidité`.
- [ ] **Step 8: Demander à Tom** d'essayer la page et le zoom à deux doigts sur son téléphone.
