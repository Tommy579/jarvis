# Mémoire « second cerveau » — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Remplacer les faits isolés de Jarvis par des entités canoniques reliées. Il faut un seul chemin d'écriture, un ménage nocturne par le modèle, un dossier Obsidian généré et une API graphe.

**Architecture:** La base SQLite reste la source de vérité. Elle reçoit les tables `entities` et `entity_links` et de nouvelles colonnes sur `facts`. Le code est découpé en petits modules dans `jarvis_core/memory/` :
- `entities.py` : accès aux entités et aux liens ;
- `resolver.py` : résolution d'entité ;
- `gardener.py` : ménage nocturne ;
- `vault.py` : rendu Obsidian.

`MemoryEngine` les orchestre et devient l'unique point d'entrée des outils et des routes.

**Tech Stack:** Python 3.12, sqlite3/SQLCipher (`MemoryDatabase`), pydantic v2, FastAPI, pytest, `EmbeddingEngine` (fastembed ou n-gram de repli).

**Spec:** `docs/superpowers/specs/2026-12-16-memoire-second-cerveau-design.md`

## Global Constraints

- Types d'entité, exactement : `soi|personne|projet|lieu|organisation|outil|sujet`.
- Valeurs de `archived_reason`, exactement : `remplace|bruit|oubli_utilisateur|fusion`.
- Rien de `tres_prive` (ni entité ni fait) dans le dossier Obsidian, dans `GET /api/memory/graph`, ni dans le contexte quand `provider_trusted=False`.
- Le contexte injecté (système stable plus bloc dynamique, hors historique) reste ≤ `TOKEN_BUDGET * 4` caractères (6000 tokens). Le profil de base fait ≤ 3200 caractères (environ 800 tokens). Au plus 4 fiches d'entités.
- Aucun appel au modèle dans le chemin de réponse : l'extraction reste en `asyncio.create_task` (`agent/loop.py:1672`).
- Rôle modèle : `memory` (déjà dans `config/models.yaml`).
- Seuil de bruit : `importance < 0.3`, `use_count == 0` et `created_at` de plus de 60 jours.
- Plafond du ménage : 30 entités par nuit par défaut. Il est surchargeable par la variable `JARVIS_MEMORY_GARDEN_MAX`.
- Rien n'est supprimé : on archive (`superseded_by` + `archived_reason`, ou `archived_at` pour les liens).
- Prompts et textes en français. Bandeau de page exact : `> Page générée par Jarvis — ne pas éditer`.
- `rules.md` n'est jamais réécrit. `import_legacy.py` n'est pas modifié.
- **Écart au spec (choix builder) :** pas de table `vec_entities`. Les tables vec existantes sont figées à `FLOAT[128]` alors que fastembed produit 384 dimensions, et toute la recherche se fait déjà en Python. On stocke donc l'embedding en BLOB et en JSON sur la ligne `entities`, comme pour `facts`.

## Review Focus

1. **JSON d'extraction partiel ou faux** (texte autour, clés manquantes, lien vers une entité absente de `entities`) → on écrit ce qui est valide. La cible inconnue d'un lien est créée en type `sujet`. Un JSON illisible n'écrit rien et ne lève rien. → Task 3.
2. **Fait `tres_prive` sur une entité normale, entité `tres_prive` liée à une entité normale** → le fait disparaît du dossier, du graphe et du contexte non fiable. L'entité privée disparaît aussi des `[[liens]]` et des arêtes. → Tasks 5, 7, 8.
3. **Noms d'entités dangereux pour un fichier, ou en collision** (`"Projet: A/B"`, même nom pour deux types) → nom de fichier assaini, sans écrasement ni sortie du dossier. → Task 7.
4. **Le modèle échoue ou répond n'importe quoi pendant le ménage** → l'entité est sautée, aucun fait n'est archivé, le résumé reste inchangé, et le dossier est quand même régénéré. → Task 6.
5. **Migration relancée deux fois, ou lancée sur une base vide** → mêmes nombres d'entités, de faits actifs et de liens au second passage. Pas d'erreur sur une base vide. → Task 9.

---

### Task 1 : schéma — entités, liens, nouvelles colonnes de faits

**Files:**
- Modify: `packages/core/jarvis_core/memory/schema.py` (ajouter `(10, ...)` à `MIGRATIONS`)
- Modify: `packages/shared/jarvis_shared/models.py` (`Fact` + nouveaux modèles)
- Modify: `packages/core/jarvis_core/memory/storage.py` (`insert_fact` et `_row_to_fact` gèrent les nouvelles colonnes)
- Create: `packages/core/jarvis_core/memory/entities.py`
- Test: `tests/test_memory_entities.py`

**Interfaces:**
- Produces (dans `jarvis_shared/models.py`) :
  - `EntityType = Literal["soi","personne","projet","lieu","organisation","outil","sujet"]`
  - `class Entity(BaseModel)` avec les champs `id` (`"ent_" + hex12`), `name`, `type`, `aliases: list[str]=[]`, `summary=""`, `sensitivity: Sensitivity=NORMAL`, `importance: float=0.5`, `mention_count: int=0`, `created_at`, `updated_at`, `last_seen_at: str|None`, `merged_into: str|None`
  - `class EntityLink(BaseModel)` avec les champs `id` (`"lnk_"+hex12`), `src_entity_id`, `dst_entity_id`, `relation`, `weight: float=1.0`, `fact_id: str|None`, `created_at`, `archived_at: str|None`
  - `Fact` reçoit `entity_id: str|None=None`, `importance: float=0.5`, `valid_from: str|None=None`, `archived_reason: str|None=None`
- Produces : la migration 10 crée :
  - `entities` (colonnes ci-dessus, plus `aliases_json TEXT`, `embedding BLOB`, `embedding_json TEXT DEFAULT '[]'`) ;
  - `entity_links` ;
  - les colonnes `facts.entity_id/importance/valid_from/archived_reason` et `people.entity_id` ;
  - les index `idx_entity_links_src`, `idx_entity_links_dst`, `idx_facts_entity`.
- Produces (dans `memory/entities.py`) : `class EntityStore` avec `__init__(self, storage: MemoryStorage)`, et les méthodes :
  - `upsert(entity: Entity, embedding: list[float]) -> Entity`
  - `get(entity_id: str) -> Entity | None`
  - `list_active() -> list[tuple[Entity, list[float]]]` (exclut `merged_into`)
  - `find_by_normalized_name(norm: str) -> list[Entity]` (sur le nom et les alias)
  - `touch(entity_id: str) -> None` (`mention_count+1`, `last_seen_at`)
  - `add_link(link: EntityLink) -> EntityLink` (dédoublonne sur src+dst+relation actifs : incrémente `weight`)
  - `list_links(entity_id: str | None = None, include_archived=False) -> list[EntityLink]`
  - `archive_fact(fact_id: str, reason: str, replaced_by: str | None = None) -> None` (met `superseded_by = replaced_by or reason`)
  - `facts_for(entity_id: str) -> list[Fact]` (actifs, triés par `importance` décroissante)
  - `merge(keep_id: str, drop_id: str) -> None` (réaffecte les faits et les liens, archive tout auto-lien `src_entity_id == dst_entity_id` avec `archived_at` et dédoublonne les liens `(src_entity_id, dst_entity_id, relation)` actifs en additionnant `weight`, fusionne les alias, met `merged_into`)
  - `modified_since(iso: str | None) -> list[Entity]`

- [ ] **Step 1 : écrire les tests qui échouent** dans `tests/test_memory_entities.py`, avec une fixture `MemoryDatabase(tmp_path/"jarvis.db")` + `MemoryStorage` comme dans `tests/test_memory_unification.py` :
  - `test_migration_10_creates_tables` : `{"entities","entity_links"} <= db.table_names()` et `db.schema_version >= 10`.
  - `test_upsert_and_find_by_alias` : une entité `Heartbeat`, type `projet`, alias `["Heartbeat Monitoring"]`. Alors `find_by_normalized_name("heartbeat monitoring")` renvoie son id.
  - `test_add_link_dedup_increments_weight` : deux `add_link` identiques → un seul lien, `weight == 2.0`.
  - `test_merge_moves_facts_and_links` : après `merge(a, b)`, les faits de `b` ont `entity_id == a`, `get(b).merged_into == a`, les alias de `a` contiennent le nom de `b`, et `list_active()` ne renvoie plus `b`.
  - `test_archive_fact_sets_reason` : `archive_fact(id, "bruit")` → le fait disparaît de `storage.list_active_facts()`, et la ligne a `archived_reason == "bruit"`.
- [ ] **Step 2 :** `pytest tests/test_memory_entities.py -v` → FAIL (import de `EntityStore` impossible).
- [ ] **Step 3 :** implémenter la migration, les modèles et `EntityStore`. La normalisation est confiée à `resolver.normalize` de la Task 2 : pour l'instant, la définir dans `entities.py` sous le nom `normalize_name(s) -> str` (minuscules, accents retirés via `unicodedata` NFKD, espaces et ponctuation réduits à un espace, puis strip). La Task 2 la réutilise.
- [ ] **Step 4 :** `pytest tests/test_memory_entities.py tests/test_memory_unification.py -v` → PASS.
- [ ] **Step 5 : commit** `feat(memory): tables entités et liens + EntityStore`.

### Task 2 : résolution d'entité

**Files:**
- Create: `packages/core/jarvis_core/memory/resolver.py`
- Test: `tests/test_memory_resolver.py`

**Interfaces:**
- Consumes : `EntityStore`, `normalize_name`, `EmbeddingEngine`.
- Produces : `class EntityResolver` avec `__init__(self, store: EntityStore, embedder: EmbeddingEngine, similarity_threshold: float = 0.88)`, et les méthodes :
  - `resolve(name: str, type: EntityType = "sujet", aliases: list[str] | None = None, sensitivity: Sensitivity = NORMAL) -> Entity` :
    1. nom ou alias normalisé identique (tout type) → entité existante, les nouveaux alias sont ajoutés ;
    2. sinon, la meilleure similarité cosinus ≥ seuil **dans le même type** → entité existante, et `name` devient un alias ;
    3. sinon, création.

    Appelle toujours `touch`.
  - `ensure_self(name: str = "Tom") -> Entity` : l'unique entité de type `soi`.
  - `candidates(text: str, limit: int = 6) -> list[Entity]` : entités dont un nom ou alias normalisé apparaît dans `normalize_name(text)`, complétées par le top cosinus ≥ 0.5.

- [ ] **Step 1 : tests qui échouent** :
  - `test_resolve_exact_alias_case_and_accents` : `"Préférences"` et `"preferences"` donnent la même entité.
  - `test_resolve_heartbeat_variants` : `resolve("Heartbeat","projet")` puis `resolve("heartbeat","projet")` et `resolve("Heartbeat Monitoring","projet", aliases=["heartbeat"])` → un seul id, et « Heartbeat Monitoring » figure dans les alias.
  - `test_resolve_same_name_other_type_by_alias_still_merges` : `resolve("Supabase","outil")` puis `resolve("supabase","sujet")` → même id (l'alias exact passe outre le type).
  - `test_ensure_self_idempotent` : deux appels → même id, type `soi`.
  - `test_candidates_finds_mentioned_entity` : avec Heartbeat existante, `candidates("on bosse sur heartbeat ce soir")` contient Heartbeat.
- [ ] **Step 2 :** `pytest tests/test_memory_resolver.py -v` → FAIL.
- [ ] **Step 3 :** implémenter `EntityResolver`. Embedding d'une entité : `embedder.embed(f"{name} " + " ".join(aliases))`. Tous les tests passent par `EmbeddingEngine(use_fastembed=False)`. Le seuil 0.88 est à recalibrer en Task 9 sur les données réelles.
- [ ] **Step 4 :** PASS.
- [ ] **Step 5 : commit** `feat(memory): résolution d'entités par alias et similarité`.

### Task 3 : chemin d'écriture — `save_fact` rattaché, nouvelle extraction

**Files:**
- Modify: `packages/core/jarvis_core/memory/engine.py` (`__init__`, `save_fact`, `forget_topic`, `extract_facts_from_turn_async`, `apply_extracted_facts_json`)
- Test: `tests/test_memory_extraction.py` (à créer). Garder vert `tests/test_memory_filter.py`.

**Interfaces:**
- Consumes : `EntityStore`, `EntityResolver`.
- Produces :
  - `MemoryEngine.entities: EntityStore` et `MemoryEngine.resolver: EntityResolver`, créés dans `__init__`.
  - `save_fact(subject, predicate, obj, text=None, category="general", confidence=0.9, source="conversation", sensitivity=NORMAL, *, entity: str | None = None, entity_type: EntityType = "sujet", importance: float = 0.5, replaces: str | None = None) -> Fact`. L'entité vaut `entity or subject` et passe par `resolver.resolve`. Si `subject` est « Tom » ou vide et qu'`entity` est absent → `ensure_self()`. La contradiction se détecte sur **(entity_id, predicate normalisé)** et non plus sur subject : objet différent → l'ancien fait est archivé par `archive_fact(old.id, "remplace", new.id)`. `replaces` archive explicitement le fait désigné s'il est actif. La logique de doublon exact et de cosinus ≥ 0.95 est conservée, mais au sein de la même entité.
  - `apply_extraction_payload(payload: dict) -> list[Fact]` : traite `entities[]`, `facts[]` et `links[]` (format ci-dessous). Chaque lien crée un `EntityLink` dont `fact_id` est le premier fait créé de l'entité source, ou `None`.
  - `apply_extracted_facts_json(raw_json_text, min_confidence=0.72) -> list[Fact]` : parse le JSON puis délègue à `apply_extraction_payload`. Accepte toujours l'ancien format `{"facts":[{subject,predicate,object,...}]}`.
  - `extract_facts_from_turn_async(user_text, assistant_text, router) -> list[Fact]` : le prompt inclut `resolver.candidates(user_text + " " + assistant_text)` avec, pour chaque candidat, son nom, son type et ses faits actifs (`id`, `text`, au plus 5).
  - `forget_topic(query) -> int` archive avec la raison `"oubli_utilisateur"`.
- Format JSON demandé au modèle (copie exacte à mettre dans le prompt) :
  `{"entities":[{"name":"...","type":"soi|personne|projet|lieu|organisation|outil|sujet","aliases":["..."]}],"facts":[{"entity":"...","predicate":"...","object":"...","text":"...","category":"...","importance":0.5,"confidence":0.9,"sensitivity":"normal|prive|tres_prive","remplace":"fact_xxx ou null"}],"links":[{"source":"...","relation":"...","target":"..."}]}`

- [ ] **Step 1 : tests qui échouent**. Moteur avec `EmbeddingEngine(use_fastembed=False)`, wiki sous tmp. Faux routeur : une classe dont `async complete(role, messages, temperature)` renvoie un objet avec `.text` fixe et enregistre `messages` dans `self.seen`.
  - `test_contradiction_on_same_entity_archives_old` : `save_fact("Tom","chemin","~/Documents/heartbeat", entity="Heartbeat", entity_type="projet")` puis la même chose avec `"/home/tom/Documents/projets/heartbeat"` → un seul fait actif « chemin » pour Heartbeat (le second), et l'ancien a `archived_reason == "remplace"`.
  - `test_paraphrased_subject_maps_to_same_entity` : faits sur `entity="heartbeat"` et `entity="Heartbeat Monitoring"` (`aliases` via payload) → même `entity_id`.
  - `test_apply_payload_creates_links_and_unknown_target_as_sujet` : un lien `Heartbeat -utilise-> Supabase` sans Supabase dans `entities` → Supabase est créé avec `type == "sujet"`, et `list_links(heartbeat.id)` contient la relation `"utilise"`.
  - `test_apply_payload_explicit_remplace` : `remplace` pointe un id actif → ce fait est archivé avec `"remplace"`.
  - `test_garbage_json_writes_nothing` : `apply_extracted_facts_json("pas du json {")` vaut `[]`, sans exception, et le nombre de faits ne change pas.
  - `test_partial_payload_keeps_valid_items` : un fait sans `predicate` et un fait valide → 1 fait écrit.
  - `test_legacy_facts_format_still_supported`.
  - `test_extraction_prompt_contains_candidate_facts` : avec Heartbeat existante et un fait, `extract_facts_from_turn_async("heartbeat est en prod", "ok", fake)` → `fake.seen` contient l'id du fait existant.
- [ ] **Step 2 :** `pytest tests/test_memory_extraction.py -v` → FAIL.
- [ ] **Step 3 :** implémenter. On garde le filtre `_EPHEMERAL_PREDICATE_RE`, `_TRIVIAL_OBJECT_VALUES` et `min_confidence`. `subject` du `Fact` vaut le nom canonique de l'entité.
- [ ] **Step 4 :** `pytest tests/test_memory_extraction.py tests/test_memory_filter.py tests/test_memory_unification.py -v` → PASS.
- [ ] **Step 5 : commit** `feat(memory): faits rattachés aux entités, extraction avec liens et remplacements`.

### Task 4 : un seul chemin pour les outils et les routes

**Files:**
- Modify: `packages/core/jarvis_core/tools/standard.py` (`StandardToolkit.__init__`, `memory_search`, `memory_save`, `memory_forget`)
- Modify: `packages/core/jarvis_core/runtime.py` (après `memory_engine = MemoryEngine(...)` vers la ligne 561 : renseigner `memory_engine` sur le toolkit standard, en gardant la référence créée ligne 482)
- Modify: `packages/core/jarvis_core/api/server.py` (`POST /api/facts` et `DELETE /api/facts/{id}`)
- Test: `tests/test_memory_single_path.py`. Garder verts `tests/test_audit_fixes.py`, `tests/test_frontend_repetitif.py` et `tests/test_ws_agent.py`.

**Interfaces:**
- Consumes : `MemoryEngine.save_fact`, `MemoryEngine.search`, `MemoryEngine.forget_topic`, `EntityStore.archive_fact`.
- Produces :
  - `StandardToolkit(..., memory_engine: MemoryEngine | None = None)` et l'attribut public `memory_engine`.
  - Quand `memory_engine` est défini, les trois outils passent par lui :
    - `memory_save` → `save_fact(..., source="tool_memory_save", confidence=0.95)` ;
    - `memory_search` → `search(query, limit, provider_trusted=False)`, en ne gardant que les faits ;
    - `memory_forget` → `archive_fact(id, "oubli_utilisateur")` par id, ou `forget_topic(query)` par requête.
  - Sinon (le cas des tests existants sans engine), le comportement actuel est inchangé.
  - Les formes de retour (`{"ok", "fact"}`, `{"ok", "facts"}`, `{"ok", "deleted_count"}`) ne changent pas.
  - Côté REST : `POST /api/facts` passe par `runtime.memory_engine.save_fact` si le runtime existe. `DELETE` archive au lieu de supprimer. Les lectures restent sur `core_state.db`.

- [ ] **Step 1 : tests qui échouent** :
  - `test_tool_save_goes_through_engine_contradiction` : un toolkit avec engine reçoit `memory_save` deux fois avec le même `subject`/`predicate` et des objets différents → 1 actif et 1 archivé `remplace`.
  - `test_tool_forget_archives_not_deletes` : la ligne existe toujours, `archived_reason == "oubli_utilisateur"`.
  - `test_tool_search_excludes_tres_prive_via_engine`.
- [ ] **Step 2 :** FAIL.
- [ ] **Step 3 :** implémenter.
- [ ] **Step 4 :** `pytest tests/test_memory_single_path.py tests/test_audit_fixes.py tests/test_frontend_repetitif.py tests/test_ws_agent.py tests/test_runtime.py -v` → PASS.
- [ ] **Step 5 : commit** `refactor(memory): outils et API mémoire passent par MemoryEngine`.

### Task 5 : contexte injecté — profil et fiches d'entités

**Files:**
- Modify: `packages/core/jarvis_core/memory/engine.py` (`assemble_context`, `inspect_context_breakdown`, nouvelle méthode)
- Modify: `packages/core/jarvis_core/agent/loop.py:422` (libellé `"Profil & fiches mémoire"`, la clé `wiki_profile` est inchangée)
- Test: `tests/test_memory_context.py`. Garder vert `tests/test_context_and_latency.py`.

**Interfaces:**
- Consumes : `EntityStore.facts_for`, `list_links`, `get` ; `resolver.ensure_self` ; `search`.
- Produces : `MemoryEngine.build_memory_block(query: str, provider_trusted: bool = False) -> str`. Elle renvoie, dans cet ordre :
  1. `### Profil` : le résumé de l'entité `soi` et ses faits par importance, coupés à 3200 caractères ;
  2. `### Fiches pertinentes` : au plus 4 entités. On les obtient par le score `search()` des faits, agrégé par `entity_id`, plus la similarité nom/alias de la requête. Chaque fiche contient :
     - `#### <Nom> (<type>)` ;
     - le résumé ;
     - au plus 6 faits ;
     - une ligne `Liens : <relation> → A, B ; ...` (voisins directs non privés) ;
  3. `### Souvenirs récents` : au plus 4 épisodes.

  `assemble_context` remplace `moi_md` + `memory_block` par ce bloc. Les épisodes et faits `tres_prive` sont exclus sauf si `provider_trusted` et `query_touches_highly_private_topic(query)` (règle actuelle). Une entité `tres_prive` est exclue de la même manière, y compris comme voisine. `inspect_context_breakdown` mesure le nouveau bloc sous la clé existante `wiki_profile`.

- [ ] **Step 1 : tests qui échouent** :
  - `test_block_contains_entity_card_and_neighbors` : Heartbeat avec un fait et un lien vers Supabase ; la requête « où en est heartbeat » produit un bloc qui contient `#### Heartbeat` et `Supabase`.
  - `test_block_max_four_cards`.
  - `test_profile_capped_3200_chars` : 200 faits longs sur `soi` → la section Profil fait au plus 3200 caractères.
  - `test_tres_prive_fact_and_entity_hidden_when_untrusted` : une entité normale liée à une entité `tres_prive` → ni le nom privé ni le fait privé n'apparaissent.
  - `test_assemble_context_under_budget` : la somme des longueurs des deux messages système est ≤ `TOKEN_BUDGET*4`.
- [ ] **Step 2 :** FAIL.
- [ ] **Step 3 :** implémenter.
- [ ] **Step 4 :** `pytest tests/test_memory_context.py tests/test_context_and_latency.py -v` → PASS.
- [ ] **Step 5 : commit** `feat(memory): contexte par fiches d'entités et voisins`.

### Task 6 : ménage nocturne (le jardinier)

**Files:**
- Create: `packages/core/jarvis_core/memory/gardener.py`
- Modify: `packages/core/jarvis_core/memory/engine.py` (`consolidate_nightly` devient le wrapper synchrone des étapes sans modèle, et on ajoute `async consolidate_nightly_async`)
- Modify: `packages/core/jarvis_core/api/server.py:1708` (`_nightly_consolidation` appelle `await runtime.memory_engine.consolidate_nightly_async(runtime.router)`)
- Test: `tests/test_memory_gardener.py`

**Interfaces:**
- Consumes : `EntityStore` (`modified_since`, `merge`, `facts_for`, `archive_fact`, `upsert`), `VaultWriter.write_all` (Task 7, injecté : on passe un callable `on_done: Callable[[dict], None] | None` pour ne pas dépendre de l'ordre des tâches), `storage.purge_old_raw_episodes`.
- Produces :
  - `class MemoryGardener` avec `__init__(self, engine: MemoryEngine, max_entities: int = int(os.environ.get("JARVIS_MEMORY_GARDEN_MAX", 30)))` et `async run(self, router, now: datetime | None = None, full: bool = False) -> dict[str, int]`. Clés du résultat : `merged_entities`, `archived_duplicates`, `archived_contradictions`, `archived_noise`, `summaries_rewritten`, `skipped_entities`, `purged_episodes`. Le dernier passage est stocké dans la table `settings`, clé `memory.last_garden_at`. `full=True` ignore cette date et sert à la migration.
  - Les étapes, dans l'ordre :
    1. **Fusion d'entités.** Les paires de même type avec cosinus ≥ 0.92 ou un nom normalisé inclus dans l'autre sont soumises au modèle avec la question `{"meme_entite": true|false}`. Si oui, on garde celle qui a le plus de `mention_count`.
    2. **Revue par entité.** Pour chaque entité modifiée (plafond `max_entities`), le prompt contient les faits actifs (`id`, `text`, `created_at`). Réponse JSON attendue : `{"doublons":[ids],"contradictions":[{"garder":id,"archiver":[ids]}],"resume":"3 à 5 lignes"}`. Les ids inconnus sont ignorés. Toute exception ou JSON invalide → l'entité compte dans `skipped_entities`, et rien n'est modifié pour elle.
    3. **Archivage du bruit.** On archive les faits sans appel au modèle, avec la raison `bruit`, selon les seuils des Global Constraints.
    4. **Purge des épisodes** de plus de 90 jours (comme aujourd'hui).
    5. **Appel de `on_done(result)`.**
  - `MemoryEngine.consolidate_nightly_async(router, now=None, full=False) -> dict` instancie le jardinier, passe `on_done` = régénération du dossier et commit git (Task 7), et renvoie le résultat.

- [ ] **Step 1 : tests qui échouent.** Faux routeur avec réponses en file :
  - `test_review_archives_duplicates_and_contradictions_and_rewrites_summary`.
  - `test_router_failure_skips_entity_and_changes_nothing` : `complete` lève une exception → `skipped_entities == 1`, les faits actifs sont inchangés, le résumé est inchangé, `on_done` est quand même appelé.
  - `test_noise_archived_only_when_all_three_conditions` : (0.2, jamais utilisé, 61 jours) → archivé ; (0.2, utilisé, 61 jours) → gardé ; (0.2, jamais utilisé, 10 jours) → gardé.
  - `test_entity_merge_confirmed_by_model`.
  - `test_cap_limits_reviewed_entities` : 5 entités et `max_entities=2` → 2 appels de revue.
  - `test_incremental_uses_last_garden_at` : un second `run` sans modification → 0 appel de revue.
- [ ] **Step 2 :** FAIL.
- [ ] **Step 3 :** implémenter.
- [ ] **Step 4 :** `pytest tests/test_memory_gardener.py tests/test_routines.py -v` → PASS.
- [ ] **Step 5 : commit** `feat(memory): jardinier nocturne (fusion, contradictions, bruit, résumés)`.

### Task 7 : dossier Obsidian généré

**Files:**
- Create: `packages/core/jarvis_core/memory/vault.py`
- Modify: `packages/core/jarvis_core/memory/wiki.py` (`DEFAULT_WIKI_PAGES` ne garde que `rules.md` ; on ajoute `MANUAL_PAGES = {"rules.md"}` ; `commit_changes` s'utilise même si `auto_git=False` via un paramètre `force: bool = False`)
- Test: `tests/test_memory_vault.py`

**Interfaces:**
- Consumes : `EntityStore.list_active`, `facts_for`, `list_links` ; `MarkdownWiki.root_dir`.
- Produces :
  - `TYPE_FOLDERS = {"soi": "", "personne": "Personnes", "projet": "Projets", "lieu": "Lieux", "organisation": "Organisations", "outil": "Outils", "sujet": "Sujets"}`.
  - `safe_filename(name: str) -> str` : retire `/\:*?"<>|#^[]`, réduit les espaces, limite à 120 caractères, et renvoie `"sans-nom"` si le résultat est vide.
  - `class VaultWriter` avec `__init__(self, wiki: MarkdownWiki, store: EntityStore)` et les méthodes :
    - `write_all(journal_entry: str | None = None) -> dict[str, int]` (clés `written`, `removed`). L'entité `soi` est écrite dans `Tom.md` à la racine. `index.md` est réécrit. `journal_entry` est ajouté en tête de `journal.md` sous un titre `## AAAA-MM-JJ`. Les pages d'entités générées qui ne correspondent plus à une entité active sont supprimées. On ne touche à aucun fichier sans en-tête `generated: jarvis`, ni à `MANUAL_PAGES`.
    - `render_entity(entity, facts, links, names_by_id) -> str`.
  - Format de page : en-tête YAML avec `id`, `type`, `aliases` (liste), `updated`, `generated: jarvis` ; le bandeau exact ; `# <Nom>` ; le résumé ; `## Faits` (liste) ; `## Liens` (lignes `- <relation> → [[<Nom cible>]]`).
  - **Collisions** : si deux entités donnent le même `safe_filename` dans le même dossier, la seconde reçoit le suffixe ` (<type>)`, puis ` (<id court>)`.
  - **Confidentialité** : les entités `tres_prive` n'ont pas de page, n'apparaissent pas dans les liens ni dans l'index. Les faits `tres_prive` sont omis.

- [ ] **Step 1 : tests qui échouent** :
  - `test_page_has_frontmatter_banner_and_wikilinks` : Heartbeat → `Projets/Heartbeat.md` contient `generated: jarvis`, `> Page générée par Jarvis — ne pas éditer` et `[[Supabase]]`.
  - `test_unsafe_and_colliding_names` : `"Projet: A/B"` crée un fichier sous le dossier racine (vérifié par `resolve().is_relative_to(root)`) ; deux entités nommées `Mars` (lieu et sujet) dans des dossiers différents → 2 fichiers ; deux entités `X` de type `sujet` (ids différents) → 2 fichiers distincts.
  - `test_tres_prive_never_written` : on parcourt tous les `.md` → aucun ne contient le nom ni le texte privé.
  - `test_rules_md_untouched_and_stale_pages_removed` : `rules.md` est modifié à la main avant `write_all` et reste identique ; une page générée d'une entité fusionnée est supprimée.
  - `test_journal_prepends_entry`.
- [ ] **Step 2 :** FAIL.
- [ ] **Step 3 :** implémenter, puis brancher `on_done` dans `consolidate_nightly_async` (Task 6) : `VaultWriter(...).write_all(journal_entry=<résumé du dict>)` puis `wiki.commit_changes(f"Ménage mémoire {date}", force=True)`.
- [ ] **Step 4 :** `pytest tests/test_memory_vault.py tests/test_memory_gardener.py -v` → PASS.
- [ ] **Step 5 : commit** `feat(memory): dossier Obsidian généré (pages d'entités, index, journal)`.

### Task 8 : API graphe

**Files:**
- Modify: `packages/shared/jarvis_shared/rest_models.py`
- Modify: `packages/core/jarvis_core/api/server.py` (section `# === Memoire ===`)
- Modify (régénéré) : `web/src/types/generated.ts` via `make codegen-types`
- Test: `tests/test_memory_graph_api.py`

**Interfaces:**
- Produces :
  - `MemoryGraphNode(id: str, name: str, type: str, importance: float, mention_count: int, fact_count: int)` ;
  - `MemoryGraphEdge(source: str, target: str, relation: str, weight: float)` ;
  - `MemoryGraph(nodes: list[MemoryGraphNode], edges: list[MemoryGraphEdge], generated_at: str)` ;
  - `MemoryEngine.graph_snapshot() -> MemoryGraph` : sans entités `tres_prive`, sans arêtes qui y touchent, sans liens archivés, sans entités fusionnées ;
  - `GET /api/memory/graph` → `MemoryGraph`.

- [ ] **Step 1 : tests qui échouent**, avec le `TestClient` FastAPI suivant le motif des tests d'API existants (`grep -l TestClient tests/`) :
  - `test_graph_returns_nodes_and_edges` ;
  - `test_graph_excludes_tres_prive_nodes_and_edges` ;
  - `test_graph_excludes_archived_links`.
- [ ] **Step 2 :** FAIL.
- [ ] **Step 3 :** implémenter, puis lancer `make codegen-types`.
- [ ] **Step 4 :** `pytest tests/test_memory_graph_api.py -v` → PASS ; `cd web && npx tsc --noEmit` → aucune erreur.
- [ ] **Step 5 : commit** `feat(memory): API graphe pour la future vue 3D`.

### Task 9 : migration `jarvis memory migrate`

**Files:**
- Create: `packages/core/jarvis_core/memory/migrate.py`
- Modify: `packages/core/jarvis_core/cli.py` (sous-commande `memory` avec l'action `migrate`, et l'option `--no-llm` qui saute le jardinier)
- Test: `tests/test_memory_migrate.py`

**Interfaces:**
- Consumes : `backup.backup_database`, `EntityResolver`, `MemoryEngine.save_fact`, `consolidate_nightly_async(full=True)`, `VaultWriter`.
- Produces : `async migrate_memory(engine: MemoryEngine, router, backup_dir: Path | None, *, use_llm: bool = True) -> dict[str, int]`. Clés du résultat : `facts_attached`, `entities`, `links`, `pages_archived`. Les étapes :
  1. sauvegarde si `backup_dir` est fourni ;
  2. `ensure_self()` ;
  3. chaque fait actif avec `entity_id IS NULL` est rattaché. Quand `use_llm=True`, **tous** ces faits (y compris ceux ayant `subject == "Tom"`, comme les 6 faits Heartbeat en production) sont soumis par lots de 20 au modèle (`{"<fact_id>": {"entity": "...", "type": "..."}}`) ; le repli `subject == "Tom"` → `soi` ne s'applique que si `use_llm=False` ou si le modèle renvoie `"Tom"` / type `"soi"` / omet le fait. On fait un UPDATE de `entity_id` **sans recréer le fait**. Un fait déjà rattaché est ignoré, d'où l'idempotence ;
  4. chaque ligne `people` reçoit une entité `personne` (`people.entity_id`) ;
  5. jardinier `full=True` si `use_llm` ;
  6. les anciennes pages de `wiki/` qui ne sont ni générées ni dans `MANUAL_PAGES` sont déplacées dans `wiki/_archive/` en gardant le chemin relatif. Ça inclut `moi.md`, `préférences.md`, `preferences.md`, `regles.md`, `santé.md`, `famille.md`, `projets.md` et `projets/`. Leur contenu reste consultable : on ne fait **pas** de fusion de texte automatique (choix builder : ces pages sont des vidages de faits déjà présents en base) ;
  7. `write_all` du dossier.

- [ ] **Step 1 : tests qui échouent** :
  - `test_migrate_attaches_all_active_facts` : 6 faits Heartbeat à la façon de la production (sujets « Tom », textes variés), `use_llm=False` → `facts_attached == 6`, et aucun fait actif n'a `entity_id` NULL.
  - `test_migrate_idempotent` : un second lancement donne les mêmes nombres d'entités, de faits actifs et de liens, et `facts_attached == 0`.
  - `test_migrate_empty_db` : pas d'erreur, `entities == 1` (soi).
  - `test_legacy_pages_moved_to_archive_rules_kept` : le contenu de `préférences.md` se retrouve sous `_archive/`, et `rules.md` reste à sa place.
  - `test_heartbeat_single_entity_with_llm` : faux routeur qui mappe les 6 faits sur `"Heartbeat"`, puis une revue qui archive les chemins contradictoires → un seul fait « chemin » actif.
- [ ] **Step 2 :** FAIL.
- [ ] **Step 3 :** implémenter, avec `cli.py` qui suit le motif de `_run_backup_cmd` (`_data_dir()`, construction du runtime comme `cli.py:192`, `asyncio.run`).
- [ ] **Step 4 :** `pytest tests/test_memory_migrate.py -v` → PASS.
- [ ] **Step 5 : vérification sur une copie réelle :**
  1. `cp -r jarvis-data /tmp/claude-1000/s/466545397063/scratchpad/jd && JARVIS_DATA_DIR=/tmp/claude-1000/s/466545397063/scratchpad/jd python -m jarvis_core.cli memory migrate` → les nombres s'affichent ;
  2. `sqlite3 .../jd/jarvis.db "select count(*) from facts where superseded_by is null and entity_id is null"` → 0 ;
  3. une seule entité dont le nom ou un alias contient « heartbeat », avec un seul fait de chemin actif ;
  4. si le seuil 0.88 de la Task 2 fusionne trop ou pas assez, l'ajuster et noter la valeur retenue dans le commit.
- [ ] **Step 6 : commit** `feat(memory): commande de migration vers le cerveau d'entités`.

### Task 10 : vérification finale

- [ ] `pytest -q` → tout passe (comparer à l'état avant la branche ; noter tout échec préexistant).
- [ ] `make lint typecheck` → OK.
- [ ] `python -m jarvis_core.cli eval` (évaluations `evals/harness.py`) → pas de régression par rapport à `main`.
- [ ] Manuel : lancer Jarvis sur la copie migrée. Dire « mon projet heartbeat est maintenant dans ~/Documents/projets/heartbeat2 ». Déclencher le ménage (`consolidate_nightly_async` via un petit script). Puis demander « où est heartbeat ? » → la réponse donne heartbeat2 et mentionne une voisine (Supabase, par exemple).
- [ ] Ouvrir `.../jd/wiki` dans Obsidian, vue graphe → les pages sont reliées et aucune page privée n'apparaît.
