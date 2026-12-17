# Sous-agent TikTok (phase 1, démo) — Plan d'implémentation

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Un agent système « TikTok » dans la carte des agents, dont le panneau connecte le compte et publie une vidéo du dossier « prêtes à publier » via une carte conforme aux règles TikTok, uniquement sur clic humain.

**Architecture:** Un module de file d'attente (`tiktok_queue.py`) gère les dossiers `pretes/` et `publiees/`. Un module de routes dédié (`api/tiktok_routes.py`) expose statut, vidéos, creator_info, publication et suivi, en s'appuyant sur `TikTokIntegration`. Côté web, un nœud `agent:tiktok` est ajouté à la scène et un composant `TikTokPublishPanel` s'affiche dans `SidePanel` pour ce nœud. L'agent IA perd ses outils de publication et gagne `tiktok_prepare_post`.

**Tech Stack:** Python 3 / FastAPI / Pydantic / pytest ; React + TypeScript / TanStack Query / Vitest ; types TS générés par `make codegen-types`.

**Spec:** `docs/superpowers/specs/2026-12-17-tiktok-subagent-demo-design.md`

## Global Constraints

- Une publication directe ne part que via `POST /api/tiktok/publish`, appelé par un clic dans la carte. Aucun outil d'agent ne publie.
- Confidentialité : aucune valeur par défaut, ni côté UI ni côté API (champ requis, validé contre `privacy_level_options`).
- Cases commentaires / duos / collages non cochées par défaut ; désactivées si `comment_disabled` / `duet_disabled` / `stitch_disabled`.
- « Contenu de marque » (`brand_content_toggle`) interdit `SELF_ONLY`.
- Autorisations OAuth demandées : `user.info.basic`, `video.publish` (plus `video.upload`).
- Dossiers : `<data_dir>/tiktok/pretes/` et `<data_dir>/tiktok/publiees/` ; extensions vidéo `.mp4`, `.mov`, `.webm` ; compagnon `<nom>.json` = `{"caption": str, "is_aigc": bool}`.
- Textes d'interface en français. Mention de consentement exacte : « En publiant, vous acceptez la Music Usage Confirmation de TikTok. » (lien `https://www.tiktok.com/legal/page/global/music-usage-confirmation/en`) ; avec contenu de marque : « En publiant, vous acceptez la Branded Content Policy et la Music Usage Confirmation de TikTok. » (lien Branded Content Policy `https://www.tiktok.com/legal/page/global/bc-policy/en`).
- Libellés de divulgation : « Votre marque » → « Votre vidéo sera étiquetée "Contenu promotionnel". » ; « Contenu de marque » → « Votre vidéo sera étiquetée "Partenariat rémunéré". »
- Libellés de confidentialité : `PUBLIC_TO_EVERYONE` « Tout le monde », `MUTUAL_FOLLOW_FRIENDS` « Amis », `FOLLOWER_OF_CREATOR` « Abonnés », `SELF_ONLY` « Moi uniquement ».

## Review Focus

- Nom de vidéo malveillant (`../.env`, chemin absolu, fichier non vidéo) sur les routes fichier/publication : 404, jamais de lecture hors de `pretes/`. → test Task 2.
- Double clic sur « Publier » : une seule requête ; le bouton est désactivé pendant l'envoi. → test Task 6.
- Jeton TikTok expiré ou révoqué : statut « non connecté » avec bouton Connecter, pas d'erreur 500. → test Task 3.
- App non validée : TikTok renvoie une erreur pour une confidentialité non privée ; le message TikTok s'affiche dans la carte. → test Task 6.
- Vidéo publiée puis suivi relancé : le déplacement vers `publiees/` est idempotent (pas d'erreur si déjà déplacée). → test Task 3.

---

### Task 1: Connecteur et OAuth

**Files:**
- Modify: `packages/core/jarvis_core/integrations/base.py` (`TIKTOK_OAUTH_SCOPES`)
- Modify: `packages/core/jarvis_core/integrations/tiktok.py` (`publish_video`)
- Test: `tests/test_tiktok_integration.py`

**Interfaces:**
- Produces: `TikTokIntegration.publish_video(..., brand_content_toggle: bool = False, brand_organic_toggle: bool = False)` ; ces deux valeurs sont toujours envoyées dans `post_info`.

- [ ] **Step 1: Tests** — `test_tiktok_scopes_exclude_video_upload`: `TIKTOK_OAUTH_SCOPES == ("user.info.basic", "video.publish")`. `test_publish_video_sends_brand_toggles`: avec un `httpx.MockTransport` (même style que `test_tiktok_connector_upload_draft_publish_status_and_ssrf`), `post_info["brand_content_toggle"] is True` et `post_info["brand_organic_toggle"] is False` quand on passe `brand_content_toggle=True`. Adapter le test d'URL OAuth existant (scope `user.info.basic,video.publish`).
- [ ] **Step 2:** `.venv/bin/python -m pytest tests/test_tiktok_integration.py -q` → FAIL sur ces tests.
- [ ] **Step 3:** Implémenter.
- [ ] **Step 4:** Même commande → PASS.
- [ ] **Step 5:** Commit `feat(tiktok): scopes sans video.upload et divulgation commerciale`.

### Task 2: File d'attente « prêtes à publier »

**Files:**
- Create: `packages/core/jarvis_core/integrations/tiktok_queue.py`
- Test: `tests/test_tiktok_queue.py`

**Interfaces:**
- Produces:
  - `VIDEO_SUFFIXES = (".mp4", ".mov", ".webm")`
  - `ready_dir(data_dir: Path) -> Path` / `published_dir(data_dir: Path) -> Path` (créent le dossier, mode 0o700)
  - `@dataclass ReadyVideo(name: str, size_bytes: int, duration_sec: float | None, caption: str, is_aigc: bool)`
  - `list_ready(data_dir: Path) -> list[ReadyVideo]` (tri par nom ; durée via `ffprobe` si présent, sinon `None` ; compagnon absent → `caption=""`, `is_aigc=True`)
  - `resolve_ready_video(data_dir: Path, name: str) -> Path` (lève `FileNotFoundError` si `name` contient un séparateur, commence par `.`, n'a pas une extension vidéo, ou n'est pas un fichier de `pretes/`)
  - `write_sidecar(data_dir: Path, name: str, *, caption: str, is_aigc: bool) -> Path`
  - `move_to_published(data_dir: Path, name: str, record: dict[str, Any]) -> bool` (déplace vidéo + compagnon, écrit `record` fusionné dans le compagnon de `publiees/` ; renvoie `False` sans erreur si la vidéo n'est plus dans `pretes/`)

- [ ] **Step 1: Tests** — `test_list_ready_reads_sidecar_and_ignores_non_video` ; `test_resolve_rejects_traversal` paramétré sur `["../.env", "/etc/passwd", ".hidden.mp4", "notes.txt", "absent.mp4", "sub/x.mp4"]` → `FileNotFoundError` ; `test_write_sidecar_roundtrip` ; `test_move_to_published_is_idempotent` (2ᵉ appel → `False`, fichier présent dans `publiees/` avec `publish_id` dans le compagnon).
- [ ] **Step 2:** `.venv/bin/python -m pytest tests/test_tiktok_queue.py -q` → FAIL (module absent).
- [ ] **Step 3:** Implémenter.
- [ ] **Step 4:** → PASS.
- [ ] **Step 5:** Commit `feat(tiktok): file d'attente des vidéos prêtes à publier`.

### Task 3: Routes API TikTok

**Files:**
- Modify: `packages/shared/jarvis_shared/rest_models.py`
- Create: `packages/core/jarvis_core/api/tiktok_routes.py`
- Modify: `packages/core/jarvis_core/api/server.py` (appel d'enregistrement dans `create_app` ; route `oauth/url` + callback pour `return_to`)
- Modify: `web/src/types/generated.ts` (via `make codegen-types`)
- Test: `tests/test_tiktok_publish_api.py`

**Interfaces:**
- Consumes: Task 1 (`publish_video`), Task 2 (toutes les fonctions).
- Produces (modèles Pydantic, exportés en TS) :
  - `TikTokAccountStatus(connected: bool, open_id: str | None = None, display_name: str | None = None, client_configured: bool)`
  - `TikTokReadyVideo(name: str, size_bytes: int, duration_sec: float | None, caption: str, is_aigc: bool)`
  - `TikTokPublishRequest(video_name: str, caption: str = Field(max_length=2200), privacy_level: Literal["PUBLIC_TO_EVERYONE","MUTUAL_FOLLOW_FRIENDS","FOLLOWER_OF_CREATOR","SELF_ONLY"], allow_comment: bool, allow_duet: bool, allow_stitch: bool, is_aigc: bool, brand_content_toggle: bool = False, brand_organic_toggle: bool = False)` — `privacy_level` sans défaut.
  - `TikTokPublishResponse(publish_id: str)`
  - `TikTokPublishStatus(publish_id: str, status: str, done: bool, failed: bool, fail_reason: str | None = None)`
- Produces (routes, auth habituelle) : `GET /api/tiktok/status`, `POST /api/tiktok/disconnect`, `GET /api/tiktok/videos`, `GET /api/tiktok/videos/{name}/file`, `GET /api/tiktok/creator-info` (renvoie le `data` brut de TikTok), `POST /api/tiktok/publish`, `GET /api/tiktok/publish/{publish_id}`.
- `register_tiktok_routes(application: FastAPI, core_state: JarvisCoreState) -> None`.

Règles :
- `status` : pas de jeton → `connected=False` ; jeton présent → `get_user_info()` ; toute erreur TikTok → `connected=False` (pas de 500).
- `disconnect` : vide `TIKTOK_ACCESS_TOKEN` et `TIKTOK_REFRESH_TOKEN` (même mécanisme que `_persist_env`), met l'intégration `connected=False` et sauvegarde l'état.
- `publish` : 400 si `brand_content_toggle` et `privacy_level == "SELF_ONLY"` ; appelle `creator_info`, 400 si `privacy_level` absent de `privacy_level_options` ; 404 si vidéo introuvable ; mappe `allow_*` vers `disable_*` ; erreur TikTok → 502 avec le message TikTok dans `detail` ; mémorise `publish_id → video_name` dans `core_state` (dict).
- `publish/{id}` : `done = status == "PUBLISH_COMPLETE"`, `failed = status == "FAILED"` ; si `done`, `move_to_published(...)` avec `{publish_id, privacy_level, published_at}`.
- OAuth : `GET /api/integrations/{id}/oauth/url?return_to=/goals` ; `return_to` accepté seulement s'il vaut `/goals` ou `/config` ; stocké dans l'état OAuth ; le callback redirige vers `{return_to}?oauth=success&provider=tiktok` (défaut `/config`).

- [ ] **Step 1: Tests** (TestClient + `JarvisCoreState(data_dir=tmp_path)`, connecteur TikTok stubbé par `monkeypatch` sur ses méthodes async) :
  - `test_status_disconnected_without_token`, `test_status_disconnected_when_tiktok_errors` (`get_user_info` lève → 200, `connected is False`).
  - `test_disconnect_clears_tokens`.
  - `test_videos_lists_ready_and_file_serves_bytes` ; `test_video_file_rejects_traversal` (`/api/tiktok/videos/..%2F.env/file` → 404).
  - `test_publish_requires_privacy` (champ absent → 422).
  - `test_publish_rejects_branded_self_only` (→ 400, `publish_video` non appelé).
  - `test_publish_rejects_privacy_not_in_options` (→ 400).
  - `test_publish_maps_interactions_and_returns_id` (`allow_comment=True` → `disable_comment=False`, `allow_duet=False` → `disable_duet=True`).
  - `test_publish_tiktok_error_is_502_with_message`.
  - `test_status_complete_moves_video_once` (deux GET successifs → 200 les deux fois, vidéo dans `publiees/`).
  - `test_oauth_url_return_to_goals_and_rejects_external` (`return_to=https://evil` → retour `/config`).
- [ ] **Step 2:** `.venv/bin/python -m pytest tests/test_tiktok_publish_api.py -q` → FAIL.
- [ ] **Step 3:** Implémenter modèles, routes, enregistrement, `return_to`.
- [ ] **Step 4:** → PASS ; puis `make codegen-types` et `git diff --stat web/src/types/generated.ts` montre les 5 nouveaux types.
- [ ] **Step 5:** `.venv/bin/python -m pytest tests/test_tiktok_integration.py tests/test_security_api.py -q` → PASS.
- [ ] **Step 6:** Commit `feat(tiktok): routes de publication pour le sous-agent`.

### Task 4: Outils de l'agent IA

**Files:**
- Modify: `packages/core/jarvis_core/tools/integrations.py` (retirer `tiktok_upload_draft`, `tiktok_publish_video` et leurs modèles d'arguments ; ajouter `tiktok_prepare_post` ; paramètre de constructeur `tiktok_data_dir: Path | None = None`)
- Modify: `packages/core/jarvis_core/runtime.py` (passer `data_dir`)
- Modify: `packages/core/jarvis_core/tools/autonomy.py`, `packages/core/jarvis_core/tools/registry.py` (références à `tiktok_publish_video`)
- Test: `tests/test_tiktok_integration.py` (remplacer `test_tiktok_tools_registered_selected_and_publish_sensitive`)

**Interfaces:**
- Consumes: Task 2 (`write_sidecar`, `resolve_ready_video`).
- Produces: outil `tiktok_prepare_post(video_name: str, caption: str (max 2200), is_aigc: bool = True)` → `{"ok": True, "video_name": ..., "sidecar": <chemin>}`, risque `REVERSIBLE_WRITE`, auto-approuvable ; erreur claire si la vidéo n'est pas dans `pretes/` ou si `tiktok_data_dir` est `None`.

- [ ] **Step 1: Test** `test_tiktok_tools_cannot_publish` : `registry.get("tiktok_publish_video") is None`, `registry.get("tiktok_upload_draft") is None`, `tiktok_prepare_post` présent en `REVERSIBLE_WRITE`, `tiktok_creator_info`/`tiktok_publish_status` en `READ_ONLY` ; `select_tool_names("prépare la vidéo tiktok")` contient `tiktok_prepare_post`. Test `test_prepare_post_writes_sidecar` (vidéo factice dans `tmp_path/tiktok/pretes`).
- [ ] **Step 2:** → FAIL.
- [ ] **Step 3:** Implémenter ; `grep -rn "tiktok_publish_video\|tiktok_upload_draft" packages/ web/src` ne renvoie plus que des absences volontaires.
- [ ] **Step 4:** `.venv/bin/python -m pytest tests/test_tiktok_integration.py tests/test_skills_loader.py -q` → PASS.
- [ ] **Step 5:** Commit `feat(tiktok): l'agent prépare les publications sans pouvoir publier`.

### Task 5: Nœud « TikTok » dans la carte des agents

**Files:**
- Modify: `web/src/api/client.ts` (méthodes `getTikTokStatus`, `disconnectTikTok`, `getTikTokVideos`, `getTikTokCreatorInfo`, `publishTikTok`, `getTikTokPublishStatus`, `tiktokVideoUrl(name): string`, et `getIntegrationOAuthUrl(id, returnTo?)` si absent)
- Modify: `web/src/components/Icon.tsx` (icône `video`)
- Modify: `web/src/lib/agentScene.ts` (entrée `tiktokStatus?: TikTokAccountStatus | null`, nœud `agent:tiktok`)
- Modify: `web/src/pages/GoalsPage.tsx` (requête `["tiktok-status"]`, passage à la scène ; si l'URL contient `provider=tiktok`, sélectionner `agent:tiktok` et ouvrir le panneau)
- Test: `web/src/tests/agentScene.test.tsx`

**Interfaces:**
- Produces: `TIKTOK_AGENT_NODE_ID = "agent:tiktok"` exporté par `agentScene.ts`. Nœud : label « TikTok », sous-titre « Publication », icône `video`, ton `rose` ; disponibilité `inactive` si `!client_configured`, `potential` sinon ; stat « Compte » = `display_name` ou « Non connecté ».

- [ ] **Step 1: Tests** `scene contains tiktok node when configured` (stat Compte = « Noopie ») et `tiktok node inactive without client key`.
- [ ] **Step 2:** `cd web && npx vitest run src/tests/agentScene.test.tsx` → FAIL.
- [ ] **Step 3:** Implémenter.
- [ ] **Step 4:** → PASS ; `cd web && npx tsc --noEmit` sans erreur.
- [ ] **Step 5:** Commit `feat(web): nœud TikTok dans la carte des agents`.

### Task 6: Carte de publication

**Files:**
- Create: `web/src/components/agent-map/TikTokPublishPanel.tsx`
- Modify: `web/src/components/agent-map/SidePanel.tsx` (rendu quand `selectedNode.id === TIKTOK_AGENT_NODE_ID`)
- Modify: `web/src/styles/theme.css` (styles de la carte, avec les variables existantes)
- Test: `web/src/tests/tiktokPublishPanel.test.tsx`

**Interfaces:**
- Consumes: Task 5 (méthodes `apiClient`), Task 3 (types générés).
- Produces: `TikTokPublishPanel(): JSX.Element` sans props (toutes les données via TanStack Query).

Comportement (spec, section Interface) :
- Non connecté : bouton « Connecter TikTok » → `getIntegrationOAuthUrl("tiktok", "/goals")` puis `window.location.assign(url)`. Connecté : « Compte : {display_name} » + bouton « Déconnecter ».
- Liste radio des vidéos prêtes (nom, durée m:ss, taille Mo) ; message si vide : « Aucune vidéo dans jarvis-data/tiktok/pretes/. ».
- Carte : `<video controls src={tiktokVideoUrl(name)}>`, « Publié sur : {creator_nickname} », légende (pré-remplie depuis le compagnon, max 2200), `<select>` confidentialité avec option vide « Choisir… » sélectionnée au départ et uniquement les `privacy_level_options`, trois cases non cochées (désactivées selon creator_info), case « Contenu généré par IA » (valeur du compagnon), interrupteur divulgation commerciale + deux cases et libellés, mention de consentement, bouton « Publier ».
- Si `creator_info` indique l'impossibilité de publier (réponse en erreur) ou si `duration_sec > max_video_post_duration_sec` : message et bouton désactivé.
- « Publier » désactivé si : pas de confidentialité ; divulgation activée sans case ; « Contenu de marque » + « Moi uniquement » (et l'option « Moi uniquement » est alors désactivée) ; envoi en cours.
- Après envoi : « Publication envoyée. Elle peut mettre quelques minutes à apparaître sur TikTok. » puis suivi toutes les 3 s (arrêt à `done`/`failed` ou après 5 min) : « Traitement par TikTok… » → « Publiée ✓ » ou « Échec : {fail_reason} ». À `done`, invalider la requête des vidéos.
- Erreur API : afficher `detail` tel quel dans la carte.

- [ ] **Step 1: Tests** (API mockée comme dans les tests existants) :
  - `privacy select starts empty and publish is disabled`.
  - `interaction checkboxes start unchecked and follow creator_info disabled flags`.
  - `branded content disables self only and changes consent text`.
  - `publish sends exactly one request on double click`.
  - `shows tiktok error detail` (rejet `{"detail": "unaudited_client_can_only_post_to_private_accounts"}` → texte visible).
  - `disconnected shows connect button`.
- [ ] **Step 2:** `cd web && npx vitest run src/tests/tiktokPublishPanel.test.tsx` → FAIL.
- [ ] **Step 3:** Implémenter.
- [ ] **Step 4:** → PASS ; `cd web && npx vitest run && npx tsc --noEmit && npm run build` sans erreur.
- [ ] **Step 5:** Commit `feat(web): carte de publication TikTok conforme`.

### Task 7: Vérification de bout en bout

- [ ] **Step 1:** `.venv/bin/python -m pytest -q` → tout PASS (comparer aux échecs déjà présents avant la branche s'il y en a).
- [ ] **Step 2:** Copier `~/Téléchargements/final.mp4` dans `jarvis-data/tiktok/pretes/`, redémarrer Jarvis, ouvrir `/goals`, sélectionner « TikTok » : compte « Noopie », vidéo listée, aperçu lisible, bouton Publier grisé tant que la confidentialité n'est pas choisie. Ne pas publier (réservé à l'enregistrement de la démo).
- [ ] **Step 3:** Commit éventuel des ajustements.
