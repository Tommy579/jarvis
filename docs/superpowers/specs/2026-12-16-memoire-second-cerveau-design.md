# Mémoire « second cerveau » pour Jarvis — design

## Contexte et pourquoi

Tom trouve la mémoire de Jarvis mal gérée et cite **quatre symptômes** : il oublie ce qu'on lui a dit, il se trompe ou se contredit, il retient n'importe quoi, et il ne relie rien. État constaté dans `jarvis-data/jarvis.db` et `jarvis-data/wiki/` :

- **Des faits isolés.** 226 faits en base, dont 70 actifs. Ce sont des phrases sujet-prédicat-objet sans liens entre elles.
- **Des doublons et contradictions.** Heartbeat apparaît dans 6 faits avec 3 chemins différents. La déduplication ne marche que si `subject` et `predicate` sont identiques ou si la similarité cosinus dépasse 0,95. Les reformulations passent donc toutes.
- **Deux chemins d'écriture parallèles.** Les outils `memory_save`, `memory_search` et `memory_forget` (`tools/standard.py:1296-1345`) passent par `MemoryDatabase.create_fact` et `search_facts_hybrid` dans `memory/schema.py`. Ils contournent `MemoryEngine.save_fact` et sa détection de contradictions (`memory/engine.py:266`).
- **Un wiki dupliqué.** On trouve `preferences.md` et `préférences.md`, `rules.md` et `regles.md`, `projets/` et `projets.md`. `moi.md` est un vidage des faits, régénéré chaque nuit et injecté en entier à chaque message (`engine.py:871`).
- **Pas d'historique git.** `auto_git=False` (`runtime.py:398`).

Le plugin Claude Code « claude-obsidian » ne s'applique pas directement : il donne une mémoire à Claude Code, pas au runtime de Jarvis. On reprend sa méthode (le « LLM Wiki » de Karpathy : une page par entité, des liens `[[...]]`, un index, un journal, un ménage régulier).

Choix de Tom :
- **Jarvis gère la mémoire, Tom la consulte parfois.** La base SQLite reste la source de vérité, et le dossier Obsidian est une vue générée.
- **Approche A** : un cerveau maison fait d'entités et de liens.

## Objectifs / non-objectifs / anti-objectifs

**Objectifs**
1. Chaque fait est rattaché à une **entité** canonique : Tom, une personne, un projet, un lieu, une organisation, un outil ou un sujet. Une entité a des alias.
2. Les entités sont **reliées** entre elles, par exemple Heartbeat → utilise → Supabase.
3. **Plus de contradictions actives.** Une nouvelle valeur remplace l'ancienne, qui est archivée avec une date et non supprimée.
4. **Moins de bruit.** Les faits sans importance et jamais réutilisés sont archivés automatiquement.
5. **Meilleur rappel.** Le contexte injecté se compose des fiches d'entités pertinentes et de leurs voisines, plutôt que de `moi.md` en entier et de 12 phrases.
6. **Un dossier Obsidian propre et généré**, plus un graphe exposé par l'API, prêt pour la future vue 3D en forme de cerveau.

**Non-objectifs (pour ce chantier)**
- L'interface 3D elle-même (chantier suivant, qui s'appuiera sur l'API graphe).
- L'édition de la mémoire par Tom dans Obsidian. Les pages générées sont en lecture seule. `rules.md` reste éditable à la main.
- Une base graphe externe (Neo4j) ou une bibliothèque tierce (mem0, Graphiti).

**Anti-objectifs** (échec même si ça « marche ») :
- Faire fuiter des faits `tres_prive` dans le dossier Obsidian, dans l'API graphe ou chez un fournisseur non fiable.
- Laisser grossir le contexte injecté au-delà du budget actuel (`TOKEN_BUDGET = 6000`).
- Ajouter un appel au modèle bloquant dans le chemin de réponse. L'extraction reste en tâche de fond.
- Perdre les 70 faits actifs existants pendant la migration.

## Approches considérées

- **A. Cerveau maison avec entités et liens dans SQLite** — **choisie**. C'est la seule qui couvre les quatre symptômes. Elle réutilise la base chiffrée, les embeddings et la recherche hybride déjà en place, et le graphe sert directement à la 3D.
- B. Une bibliothèque tierce (mem0, Graphiti, Cognee). Écartée : leur mode graphe exige souvent Neo4j, elles contournent SQLCipher et le filtre de confidentialité, et leurs prompts sont en anglais.
- C. Réparer l'existant (dédoublonnage, nettoyage). Écartée : ça ne règle pas « il ne relie rien » et ça ne prépare pas la 3D.

## Design

### 1. Modèle de données (nouvelle migration dans `memory/schema.py` `MIGRATIONS`)

- **`entities`** : `id`, `name` (canonique), `type` (`soi|personne|projet|lieu|organisation|outil|sujet`), `aliases_json`, `summary` (résumé court réécrit par le ménage nocturne), `sensitivity`, `importance`, `mention_count`, `created_at`, `updated_at`, `last_seen_at`, `embedding`. On ajoute une table virtuelle `vec_entities` à côté de `vec_facts`.
- **`facts`** reçoit de nouvelles colonnes :
  - `entity_id` (l'entité dont parle le fait) ;
  - `importance` (0 à 1) ;
  - `valid_from` ;
  - `archived_reason` (`remplace|bruit|oubli_utilisateur|fusion`).

  `superseded_by` reste en place.
- **`entity_links`** : `id`, `src_entity_id`, `dst_entity_id`, `relation` (verbe court, par ex. « utilise » ou « travaille_sur »), `weight`, `fact_id` (la provenance), `created_at`, `archived_at`.
- La table `people` existante est conservée (VIP, anniversaire, contact). Chaque personne obtient une entité de type `personne`, liée par une colonne `entity_id`. *(Mon choix : ne pas casser les notifications et les contacts qui lisent `people`.)*

### 2. Écriture : un seul chemin

- `MemoryEngine` devient l'unique point d'écriture et de recherche. Les outils `memory_save`, `memory_search` et `memory_forget` (`tools/standard.py`) et les routes REST des faits (`api/server.py`) l'appellent au lieu d'appeler `MemoryDatabase` directement. On garde les signatures publiques des outils.
- **Nouvelle extraction** (elle remplace le prompt de `extract_facts_from_turn_async`, `engine.py:551`). Elle reste en tâche de fond, avec le rôle `memory` de `config/models.yaml`.
  1. Avant l'appel, on cherche les entités candidates de l'échange (alias exact, puis similarité d'embedding) et on donne au modèle leur nom canonique et leurs faits actifs.
  2. Le modèle renvoie du JSON :
     - `entities` : réutilisées ou nouvelles, avec type et alias ;
     - `facts` : entité, prédicat, objet, texte, importance, sensibilité, et `remplace: <fact_id>` quand le fait corrige un fait existant ;
     - `links` : source, relation, cible.
  3. **Résolution d'entité** côté code : nom ou alias normalisé (minuscules, sans accents) identique → même entité. Sinon, similarité ≥ seuil dans le même type → même entité, et le nouveau nom devient un alias. Sinon, on crée l'entité.
  4. **Contradiction** : le `remplace` explicite du modèle s'applique. Sinon, la règle actuelle (même entité et même prédicat, objet différent) archive l'ancien fait avec `archived_reason=remplace`.
- On garde les garde-fous existants : `should_remember_turn`, le filtre `<untrusted>`, `_EPHEMERAL_PREDICATE_RE` et le seuil de confiance.

### 3. Lecture : le contexte injecté (`assemble_context`, `engine.py:853`)

- **Profil de base** : le résumé de l'entité `soi` (Tom) et ses faits les plus importants, plafonnés à environ 800 tokens. Il remplace `moi.md` en entier.
- **Fiches pertinentes** : une recherche hybride sur les faits et les entités (même pondération que `search`) donne au plus 4 entités. Pour chacune : son résumé, ses faits actifs principaux, et les noms de ses voisines directes avec la relation (« Heartbeat — utilise → Supabase, Docker »).
- Les épisodes récents pertinents restent, mais en fin de bloc, et en nombre réduit.
- On garde le budget de 6 000 tokens et le filtre `tres_prive` (`provider_trusted`).

### 4. Ménage nocturne (on étend `consolidate_nightly`, déjà branché dans `api/server.py:1708`)

Il ne traite que les entités modifiées depuis le dernier passage. Il devient asynchrone et utilise le rôle `memory`.
1. Il **fusionne les entités en double** : alias ou embedding très proches dans le même type, avec confirmation par le modèle. Les faits et les liens sont rattachés à l'entité gardée.
2. Pour chaque entité, il donne au modèle ses faits actifs. Le modèle désigne les **doublons** et les **contradictions** à archiver, puis **réécrit le résumé** (3 à 5 lignes).
3. Il archive le **bruit** : `importance` < 0,3, jamais réutilisé, plus de 60 jours. On archive, on ne supprime pas.
4. Il **régénère le dossier Obsidian** (section 5) et fait un commit git du dossier, une fois par nuit seulement.
5. Il garde la purge actuelle des épisodes de plus de 90 jours.

Il a un plafond d'appels au modèle par nuit (configurable). Si un appel échoue, on saute l'entité et on n'archive rien.

### 5. Dossier Obsidian généré (`memory/wiki.py`)

- **Emplacement** : `jarvis-data/wiki/` (on garde l'emplacement).
- **Structure** :
  - `Tom.md` ;
  - `Personnes/`, `Projets/`, `Lieux/`, `Organisations/`, `Outils/`, `Sujets/` ;
  - `index.md` (liste par type) ;
  - `journal.md` (ce que le ménage a fait chaque nuit) ;
  - `rules.md` (manuel, jamais réécrit).
- **Contenu d'une page** :
  - un en-tête YAML (`id`, `type`, `aliases`, `updated`) ;
  - le bandeau « Page générée par Jarvis — ne pas éditer » ;
  - le résumé ;
  - les faits ;
  - `## Liens` avec des `[[Nom]]`.

  Les alias de l'en-tête permettent à Obsidian de résoudre les liens. Le graphe d'Obsidian et ses plugins 3D marchent donc tout de suite.
- Les entités et faits `tres_prive` ne sont **jamais** écrits dans le dossier.
- Les pages d'entités disparues sont supprimées. Les fichiers non générés et non listés comme manuels sont déplacés dans `_archive/` lors de la migration.

### 6. API graphe (pour la future 3D)

- `GET /api/memory/graph` renvoie des nœuds (id, nom, type, importance, mention_count) et des arêtes (source, cible, relation, poids), sans le `tres_prive`.
- On ajoute les modèles dans `packages/shared/jarvis_shared/rest_models.py` et on régénère les types TypeScript (`codegen.py` → `web/src/types/generated.ts`).
- Aucune interface web dans ce chantier.

### 7. Migration de l'existant

- Une commande CLI ponctuelle `jarvis memory migrate` dans `cli.py` :
  1. elle fait d'abord une sauvegarde (`backup.py`) ;
  2. elle repasse les 70 faits actifs dans la résolution d'entités ;
  3. elle lance un ménage complet ;
  4. elle fusionne `préférences.md`, `regles.md`, `santé.md` et `projets.md` dans le nouveau dossier et met les originaux dans `_archive/`.
- Elle est idempotente et peut être relancée sans effet.
- `import_legacy.py` reste intact.

## Laissé au builder (mes choix par défaut)
- Les seuils exacts de similarité pour la résolution d'entités : à calibrer sur les 70 faits réels (cas Heartbeat).
- Le plafond d'appels nocturnes, par défaut 30 entités par nuit.
- Le format exact du JSON d'extraction et le texte des prompts, en français.

## Fichiers principaux
- `packages/core/jarvis_core/memory/schema.py` (migration, accès aux entités et liens)
- `packages/core/jarvis_core/memory/engine.py` (extraction, résolution, contexte, ménage)
- `packages/core/jarvis_core/memory/storage.py` (requêtes sur les entités et liens)
- `packages/core/jarvis_core/memory/wiki.py` (génération du dossier Obsidian)
- `packages/core/jarvis_core/tools/standard.py` (les outils mémoire passent par l'engine)
- `packages/core/jarvis_core/api/server.py` (ménage asynchrone, `/api/memory/graph`, routes des faits)
- `packages/shared/jarvis_shared/rest_models.py`, `models.py`, `codegen.py`
- `packages/core/jarvis_core/cli.py` (`memory migrate`)

## Vérification
- Tests unitaires, nouveaux ou étendus (`tests/test_memory_*.py`) :
  - résolution d'alias (« heartbeat » = « Heartbeat Monitoring ») ;
  - remplacement d'un chemin contradictoire ;
  - archivage du bruit ;
  - contexte sous le budget ;
  - absence de `tres_prive` dans le dossier et dans l'API graphe ;
  - idempotence de la migration ;
  - outils `memory_save` et `memory_search` passant par l'engine.

  Les tests du modèle utilisent un faux routeur qui renvoie du JSON fixe.
- `pytest` complet, plus les évaluations existantes (`evals/harness.py`) pour vérifier qu'il n'y a pas de régression de comportement.
- Sur une copie de `jarvis-data/` :
  1. lancer `jarvis memory migrate` ;
  2. vérifier qu'il ne reste qu'une entité Heartbeat avec un seul chemin actif ;
  3. ouvrir `wiki/` dans Obsidian et constater que le graphe est relié ;
  4. appeler `GET /api/memory/graph`.
- Conversation réelle : dire une info, la corriger, puis vérifier que Jarvis donne la valeur corrigée et voit les liens au tour suivant.
