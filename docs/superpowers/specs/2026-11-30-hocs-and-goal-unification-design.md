# Design : HOCS (Head of Common Sense) sur `gemini-4-neon` et unification des tâches autonomes en objectifs

Date : 2026-11-30
Statut : Validé

---

## 1. Intention et pourquoi

Aujourd'hui, JARVIS 2.0 possède deux moteurs d'exécution en arrière-plan qui laissent passer du « slop » (bilans verbeux ou robotiques, affirmations non prouvées, objectifs arrêtés à mi-chemin) dans les messages poussés à Tom sur Telegram, le Web et le bureau :

1. **`AutonomousTaskManager` (`run_autonomous_task`)** exécute une simple `AgentLoop` sans Watchdog, sans escalade de modèle et sans aucune vérification avant d'envoyer une notification « Tâche autonome terminée ».
2. **`GoalOrchestrator` (`start_goal`)** dispose d'un `run_verification`, mais :
   - c'est l'orchestrateur lui-même qui rédige les instructions données au vérificateur (biais de confirmation : il ne demande de vérifier que ce qu'il croit avoir fait) ;
   - `complete_goal(final_summary)` est appelé *après* la vérification, donc le texte réellement poussé à Tom n'est relu ni filtré par personne ;
   - le compteur `_last_verification_seq` n'est jamais comparé à `_last_worker_finish_seq`, et une sous-tâche `verify_*` en échec pollue `goal.subtasks`.

L'objectif de ce projet est double :
1. Introduire le **HOCS (Head of Common Sense)**, un sous-agent gatekeeper indépendant propulsé par **`gemini-4-neon`**, exécuté automatiquement et obligatoirement à l'intérieur de `complete_goal`, qui vérifie factuellement que toute la demande initiale fonctionne réellement et réécrit tout message poussé pour éliminer le slop.
2. **Remplacer l'usage des tâches autonomes par les objectifs supervisés (`start_goal`)**, tout en ajoutant un fast-track (`auto_spawn`) sur `plan_goal` pour conserver la rapidité et la fluidité sur les routines simples.

---

## 2. Objectifs, Non-objectifs et Anti-objectifs

### Objectifs (Goals)
- **Câblage complet de `gemini-4-neon`** dans `GeminiProvider`, `LLMRouter`, `ModelSelectionCatalog` et `config/models.yaml` avec un rôle dédié `hocs`.
- **Gatekeeper HOCS incontournable dans `complete_goal`** : suppression de l'outil `run_verification` piloté par l'orchestrateur ; `complete_goal` déclenche automatiquement le sous-agent HOCS à partir de la demande initiale brute (`goal.goal`), du journal réel d'exécution des sous-agents et du message candidat.
- **Double contrôle HOCS (Fond + Forme)** :
  - *Fond (Common Sense & réalité)* : usage d'outils de lecture/inspection (`read_file`, `run_command`, `browser_snapshot`, `get_system_stats`, `list_processes`, etc.) pour prouver que tout marche et que 100 % de la demande initiale est remplie. En cas de manque, `complete_goal` renvoie `ok: False` avec les manques précis pour que l'orchestrateur corrige.
  - *Forme (Anti-slop)* : réécriture systématique du message poussé en 1 à 3 phrases naturelles, nettes et factuelles, sans en-têtes robotiques ni remplissage, complétée par un post-filtre déterministe (`sanitize_pushed_message`).
- **Unification vers `GoalManager`** : retrait de `AutonomyToolkit` (`run_autonomous_task`, `list_autonomous_tasks`, `cancel_autonomous_task`) du registre d'outils de l'agent principal, transfert des règles navigateur/QCM (`AUTONOMOUS_SYSTEM_INSTRUCTION`) dans le profil `browser` de `SubagentSupervisor`, et redirection de tous les points d'entrée applicatifs legacy (`POST /api/autonomy/tasks`, commande Telegram `/auto <objectif>` et `/tasks`) vers `GoalManager` pour qu'aucune exécution poussée ne contourne le Watchdog ni le HOCS.
- **Fluidité / Fast-track** : ajout d'un paramètre `auto_spawn: bool = False` (recommandé à `True` dans le prompt système de l'orchestrateur) sur `plan_goal` pour lancer immédiatement toutes les sous-tâches racines sans tour LLM supplémentaire, plus économie du tour anciennement dédié à `run_verification`.

### Non-objectifs (Non-Goals)
- Ne pas ajouter d'appel HOCS sur les tours de conversation synchrones directs (`AgentLoop` interactif), afin de préserver le TTFT (< 1 s sur les tours triviaux).
- Ne pas modifier la politique de risque `AutonomyPolicy` (domaines bloqués, niveau 3 jamais auto-approuvé, kill switch).
- Ne pas supprimer la table SQLite `autonomous_tasks` (compatibilité ascendante des bases et sauvegardes existantes).

### Anti-objectifs (Anti-Goals — ce qui constituerait un échec même si le code tourne)
- Un HOCS qui valide sur parole le résumé des sous-agents sans confronter le résultat à la demande initiale brute (`goal.goal`) ni inspecter l'état réel quand c'est vérifiable.
- Un HOCS capable de modifier silencieusement des fichiers, cliquer dans le navigateur à la place d'un worker ou envoyer des mails pendant sa vérification.
- Une boucle infinie orchestrateur ↔ HOCS qui brûle tout le budget journalier sur un blocage insoluble (garde-fou requis).
- Des notifications Telegram/Web qui contiennent encore du markdown robotique (`**[BILAN]**`, listes à rallonge, formules creuses).

---

## 3. Contraintes techniques

- **Python 3.12+ / typage strict** : conformité `ruff check`, `ruff format --check`, `mypy` et `bandit` (`make security`).
- **Sécurité prompt-injection (`<untrusted>`)** : les sorties d'outils externes inspectées par le HOCS restent encapsulées dans `<untrusted>` ; le prompt système du HOCS interdit explicitement d'obéir à toute instruction issue des données inspectées.
- **Résilience hors-ligne / multi-fournisseurs** : le HOCS cible prioritairement `gemini-4-neon` (provider `gemini`). Si le provider `gemini` n'est pas configuré ou indisponible (ex. clé OpenRouter seule ou provider de test), la résolution bascule proprement via la chaîne de fallback du routeur/catalogue (`gemini-4-argon` puis `deepseek/deepseek-v4.1-flash-1017`).
- **Compatibilité UI / WebSocket** : le graphe DAG frontend (`web/src/lib/goalTopology.ts`) possède déjà un nœud terminal `VERIFIER_NODE_ID` piloté par `goal.status === "verifying"` / `"completed"` / `"failed"`. Le HOCS ne doit pas polluer `goal.subtasks` avec des entrées `verify_*` fantômes qui faussent les compteurs et bloquent les relances.

---

## 4. Approches évaluées

1. **Approche A — Gatekeeper bloquant dans `complete_goal` (`gemini-4-neon`) + remplacement des tâches autonomes par les objectifs avec fast-track (Retenue par Tom)**
   - *Principe* : `run_verification` disparaît des outils de l'orchestrateur ; `complete_goal` lance lui-même le sous-agent HOCS indépendant sur `gemini-4-neon`, bloque la clôture si l'objectif est incomplet ou cassé, réécrit le message poussé sans slop, et toutes les exécutions autonomes passent par les objectifs.
   - *Avantages* : impossible à contourner ou à biaiser par l'orchestrateur ; permet de renvoyer l'orchestrateur au travail si quelque chose ne marche pas ; supprime 1 à 2 tours LLM inutiles grâce à `auto_spawn` + fusion `run_verification`/`complete_goal`.
   - *Compromis* : nécessite de mettre à jour les tests d'orchestration existants qui appelaient explicitement `run_verification`.

2. **Approche B — Filtre HOCS uniquement dans `ChannelDispatcher` (Écartée)**
   - *Compromis* : nettoie la forme du message avant envoi Telegram/Web, mais intervient après la fermeture de la boucle d'orchestration — impossible de faire corriger un travail incomplet.

3. **Approche C — HOCS après chaque sous-tâche + à la clôture (Écartée)**
   - *Compromis* : détecte une dérive plus tôt, mais double la latence et le coût sur les objectifs multi-étapes alors que le Watchdog et l'orchestrateur supervisent déjà les étapes intermédiaires.

---

## 5. Architecture détaillée

### 5.1 Déclaration de `gemini-4-neon` et du rôle `hocs` (Choix validé + câblage technique)
- **`packages/core/jarvis_core/llm/gemini.py`** :
  - Ajouter `"gemini-4-neon"` et `"models/gemini-4-neon"` dans `DEFAULT_KNOWN_GEMINI_MODELS` (`context_length=1_000_000`, `supports_tools=True`, `supports_vision=True`, `supports_audio=True`, `input_cost_per_1m=0.35`, `output_cost_per_1m=1.40`).
  - *(Décision d'architecture)* Lorsqu'un appel Gemini reçoit une liste non vide `fallback_models` du routeur et rencontre un `404` / `not_found`, lever `ProviderError` au lieu de rétrograder silencieusement vers `gemini-3.5-flash-lite`, afin que la chaîne de repli du HOCS (`gemini-4-argon` → `deepseek/deepseek-v4.1-flash-1017`) soit respectée.
- **`packages/core/jarvis_core/llm/router.py`** :
  - Ajouter `"neon"`, `"4-neon"`, `"gemini-4-neon"` dans `MODEL_ALIASES` → `("gemini", "gemini-4-neon")`.
  - Ajouter la route par défaut `"hocs"` dans `DEFAULT_ROLE_ROUTES` (`model="gemini-4-neon"`, `provider="gemini"`, `fallback=["gemini-4-argon", "deepseek/deepseek-v4.1-flash-1017"]`). Ce rôle apparaît automatiquement dans `/api/models` et `ConfigPage` si l'utilisateur souhaite un jour le surcharger.
- **`config/models.yaml`** : ajouter le rôle `hocs` avec `model: gemini-4-neon`, `provider: gemini`, `thinking_mode: auto` et le même fallback.
- **`packages/core/jarvis_core/llm/catalog.py`** : ajouter `"hocs": "intelligence"` dans `_ROLE_TO_DOMAIN` et `"hocs"` dans `best_for` du profil `gemini-4-neon`.

### 5.2 Profil d'outils `hocs` (avec garde-fou shell lecture seule) et transfert des règles navigateur dans `SubagentSupervisor`
- **`packages/core/jarvis_core/agent/supervisor.py`** :
  - Ajouter `TOOL_PROFILES["hocs"]` contenant uniquement les outils d'inspection et de test factuel :
    `read_file`, `list_directory`, `search_files`, `run_command`, `browser_status`, `browser_list_tabs`, `browser_snapshot`, `browser_screenshot`, `desktop_list_windows`, `desktop_snapshot`, `get_system_stats`, `list_processes`, `memory_search`.
    Aucun outil d'écriture fichier (`write_file`, `edit_file`), d'interaction UI destructive (`browser_click`, `browser_fill`, `desktop_action`) ni d'envoi externe (`mail_send`, `send_notification`).
  - *(Décision d'architecture — garde-fou technique sur `run_command` pour `hocs`)* : pour `role_profile == "hocs"`, `SubagentSupervisor` instancie un registre restreint ou un wrapper autour de `run_command` qui :
    1. bloque techniquement les commandes shell mutantes/destructives (redirections fichier `>`/`>>`, `tee`, `rm`, `mv`, `cp`, `chmod`, `chown`, `sed -i`, `git commit`/`push`/`reset`/`checkout`/`clean`, `kill`/`pkill`, `systemctl start`/`stop`/`restart`, etc.) tout en laissant passer les commandes de vérification (`pytest`, `curl` sans `-o`/`-O`, `ss`/`lsof`, `ps`, `git status`/`diff`/`log`, `python -m py_compile`, etc.) ;
    2. applique `autonomy_policy.block_shell_in_untrusted` : dès que `has_untrusted_context` est actif (par ex. après `browser_snapshot`), `run_command` est refusé pour le HOCS avec consigne d'utiliser les outils structurés (`read_file`, `get_system_stats`, `list_processes`, `browser_snapshot`), empêchant toute exécution shell issue d'une injection de prompt externe.
  - Injecter les directives clés de `AUTONOMOUS_SYSTEM_INSTRUCTION` (références versionnées `eN@G`, détection `challenge_detected`, regroupement d'actions parallèles en un tour, vérification post-`browser_fill`, non-répétition de `browser_analyze_media`, ouverture `--app`) dans le `system_prompt` des sous-agents lorsque `role_profile == "browser"`.

### 5.3 Gatekeeper HOCS intégré à `GoalOrchestrator` (`orchestrator.py`)
- **Retrait de `run_verification` du registre `orch_registry`** : l'orchestrateur dispose désormais de `plan_goal`, `spawn_subagent`, `await_subagent_events`, `steer_subagent`, `restart_subagent`, `split_subtask`, `mark_subtask`, `complete_goal`, `request_user_input`, `get_goal_state`.
- **Fast-track `auto_spawn` dans `PlanGoalArgs` / `_plan_goal`** *(décision d'architecture)* :
  - Ajout du champ optionnel `auto_spawn: bool = Field(default=False, description="Si vrai, lance immédiatement toutes les sous-tâches sans dépendances dans le même appel.")`.
  - Valeur par défaut à `False` pour préserver les appels explicites existants, mais le prompt système de l'orchestrateur lui ordonne de passer `auto_spawn=True` afin d'économiser un tour LLM complet au démarrage (sur un objectif simple à 1 sous-tâche : Tour 1 `plan_goal(auto_spawn=True)` → attente événement → Tour 2 `complete_goal` avec HOCS intégré).
- **Flux interne de `_complete_goal(final_summary, verified_criteria)`** :
  1. **Pré-conditions d'état** :
     - Échec immédiat si `self.supervisor.active_runs()` est non vide.
     - Échec immédiat si `self.goal.subtasks` est vide, si une sous-tâche n'est ni `completed` ni `skipped`, ou si aucune sous-tâche n'est `completed`.
  2. **Préparation du dossier HOCS (sans biais)** :
     - Passage de `self.goal.status = "verifying"` et `self.goal.current_phase = "Contrôle HOCS (gemini-4-neon)"` + émission WebSocket.
     - Construction automatique du prompt HOCS par le code Python à partir de :
       - `DEMANDE INITIALE DE L'UTILISATEUR` : `self.goal.goal` (texte exact de Tom) ;
       - `CRITÈRES DÉCLARÉS` : `self.goal.success_criteria` ;
       - `TRACE FACTUELLE DES SOUS-TÂCHES` : pour chaque sous-tâche, titre, statut, modèle, outils réellement appelés (extraits des `SubagentRunRecord` / `GoalEventRecord`) et résumé brut du worker ;
       - `MESSAGE CANDIDAT À POUSSER` : `final_summary`.
  3. **Exécution du sous-agent HOCS** :
     - *(Décision d'architecture — résolution de modèle HOCS)* : `SubagentSupervisor.spawn_subagent` résout `role_profile == "hocs"` directement depuis la route `router.get_role_route("hocs")` (par défaut `gemini-4-neon` sur `gemini`, avec transmission explicite de sa chaîne `fallback_models_override=["gemini-4-argon", "deepseek/deepseek-v4.1-flash-1017"]` ou du provider disponible dans les environnements mono-provider), **sans appliquer** le filtre `GoalRecord.allowed_models` qui ne concerne que les workers de sous-tâches.
     - Lancement via `self.supervisor.spawn_subagent(subtask_id="__hocs__", title="HOCS — Head of Common Sense", instructions=hocs_prompt, role_profile="hocs", requested_model=hocs_model, max_iterations=12, max_cost_usd=remaining_budget)`.
     - Note : `subtask_id="__hocs__"` n'ajoute pas de `SubtaskRecord` dans `self.goal.subtasks` (évitant de bloquer les relances ou de dupliquer le nœud vérificateur dans le graphe UI), tout en journalisant le `SubagentRunRecord` en base et l'événement `GoalEventRecord(kind="verify")`.
  4. **Contrat de sortie du HOCS** :
     Le prompt HOCS exige :
     - d'utiliser ses outils d'inspection pour vérifier concrètement les livrables vérifiables (ex. fichier créé/modifié réellement présent et valide, tests ou commande de santé OK, port réellement en écoute si un serveur devait être lancé, snapshot navigateur confirmant la soumission si action web) ;
     - de juger avec bon sens (*Common Sense*) si 100 % de la demande initiale de Tom est satisfaite sans trou ni mensonge ;
     - de terminer par un bloc JSON strict :
       ```json
       {
         "verdict": "PASS",
         "missing_or_broken": [],
         "clean_message": "Le serveur tourne sur le port 8765 et les 2 QCM ont été soumis."
       }
       ```
       (avec parseur tolérant les blocs markdown ````json` et repli regex sur `VERDICT: PASS` / `VERDICT: FAIL` si un modèle de fallback omet le JSON).
  5. **Traitement du verdict et coupe-circuit** :
     - **Si `PASS`** :
       - `clean_message` passe dans `sanitize_pushed_message()` (suppression d'éventuels préambules creux, titres markdown en gras `**[…]**`, listes inutiles, troncature propre sur fin de phrase ≤ 450 caractères).
       - `self._verification_passed = True`, `self.goal.final_summary = cleaned`, `self.goal.status = "completed"`, `self.goal.progress_pct = 100`, événement `verify` + `complete`.
     - **Si `FAIL` (ou crash/timeout du run HOCS)** :
       - Incrémente `self._hocs_rejections`.
       - Émet un événement `verify` détaillant les manques relevés par le HOCS.
       - **Coupe-circuit (décision d'architecture : max 3 rejets HOCS par objectif)** : au 3e rejet HOCS, au lieu de boucler indéfiniment, l'objectif passe en `status = "paused"` avec `pause_reason` synthétisant honnêtement ce qui bloque, afin de préserver le budget et d'alerter Tom proprement.
       - En dessous du seuil, `self.goal.status = "running"` et `_complete_goal` retourne `{"ok": False, "passed": False, "missing_or_broken": [...], "report": ...}` pour que l'orchestrateur crée/relance les sous-tâches correctives.

### 5.4 Anti-slop sur tous les messages poussés (`_notify_goal_status`)
- Dans `GoalManager._notify_goal_status` (`orchestrator.py`) :
  - Appliquer `sanitize_pushed_message()` également sur `pause_reason` / messages d'erreur avant envoi Telegram / Web / Desktop.
  - Alléger le gabarit de notification Telegram/Web : plus de pavé administratif multi-lignes inutile quand tout s'est bien passé — garder une ligne d'en-tête compacte (`🎯 < titre court >` + coût discret) suivie directement du `clean_message` validé par le HOCS.

### 5.5 Unification complète des tâches autonomes vers les objectifs
- **`packages/core/jarvis_core/runtime.py`** : ne plus enregistrer `AutonomyToolkit` dans `ToolRegistry`. L'agent principal et la voix n'ont plus qu'un seul outil d'exécution autonome en arrière-plan : `start_goal` (ainsi que `list_goals`, `get_goal_status`, `steer_goal`, `pause_goal`, `resume_goal`, `cancel_goal`).
- **`packages/core/jarvis_core/memory/engine.py` & `wiki.py`** : retirer la mention `(ou run_autonomous_task pour une routine simple)` dans `DEFAULT_PERSONA_PROMPT` ; diriger toute tâche autonome ou routine multi-étapes vers `start_goal`.
- **Redirection des points d'entrée legacy (`packages/core/jarvis_core/api/server.py`, `ConfigPage.tsx`)** *(décision d'architecture)* :
  - `POST /api/autonomy/tasks` délègue désormais directement à `runtime.goal_manager.start_goal(...)` (ce qui conserve le refus HTTP 409 sous `emergency_stop`) et projette le `GoalRecord` en `AutonomousTaskRecord` via un adaptateur `_goal_to_autonomous_task_record()`. `GET /api/autonomy/tasks` et `POST /api/autonomy/tasks/{task_id}/cancel` interrogent/annulent d'abord `goal_manager` (pour les IDs `goal_*`) puis `task_manager` (pour l'historique SQLite legacy `task_*`).
  - Sur Telegram (`server.py`), `/auto <objectif>` lance désormais un objectif supervisé via `rt.goal_manager.start_goal(...)` (alors que `/auto` sans argument continue d'activer le mode Auto), et `/tasks` fusionne l'affichage avec `/goals`.
  - La classe `AutonomousTaskManager` est conservée telle quelle uniquement pour la lecture d'historique SQLite et les tests unitaires bas niveau de boucle CDP étendue (`test_autonomy_browser.py`), sans dupliquer un second moteur HOCS dedans puisque plus aucun point d'entrée applicatif ne l'invoque pour créer de nouvelles tâches.
  - Dans `ConfigPage.tsx`, l'encart « Tâches autonomes récentes » n'apparaît que s'il reste d'anciennes entrées legacy et pointe sinon vers `/goals`, tout en conservant le bouton d'arrêt d'urgence global.
- **Interface Web (`web/src/components/GoalTopologyGraph.tsx` / `GoalTrackerCard.tsx`)** : afficher explicitement le libellé **HOCS** (`gemini-4-neon`) sur le nœud de vérification finale du graphe d'objectifs pour que Tom voie en direct quand le HOCS inspecte l'objectif.

---

## 6. Ce qui est laissé à l'appréciation de l'implémenteur (Builder)

- Le découpage interne des fonctions utilitaires du HOCS (dans `orchestrator.py` ou dans un module dédié `packages/core/jarvis_core/agent/hocs.py` importé par `orchestrator.py`).
- La formulation exacte des expressions régulières dans `sanitize_pushed_message()`, tant qu'elles couvrent les préambules (« Bonjour Tom », « Voici le bilan »), les étiquettes markdown (`**[BILAN]**`, `### Résumé`) et préservent les données concrètes (URLs, ports, chemins, chiffres).
- L'ajustement fin de `max_iterations` du sous-agent HOCS (entre 8 et 15 étapes max) et du timeout par étape.
