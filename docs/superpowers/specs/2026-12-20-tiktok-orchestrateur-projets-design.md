# Orchestrateur TikTok : un sous-agent par projet

Date : 2026-12-20
Suite de : `2026-12-17-tiktok-subagent-demo-design.md` (dont ce document réalise la phase 2 et retire la phase 1 : connexion et publication TikTok).
Statut : approche A validée par Tom le 2026-12-20, avec retrait de l'API TikTok.

Les points marqués **[choix]** sont des propositions du concepteur, pas des demandes de Tom.

## Intention

Tom dirige une chaîne TikTok (Blocky Studio) et en ajoutera d'autres. Il veut donner un ordre, « crée la vidéo suivante », et recevoir une vidéo déjà contrôlée, sans lancer Claude Code lui-même ni inspecter chaque rendu. L'agent TikTok de Jarvis devient l'orchestrateur de ces projets.

## Objectifs

- Un sous-agent par projet, associé à son dossier. Ajouter un projet = ajouter un dossier, sans toucher au code.
- Sur ordre de Tom, Claude Code est lancé dans le dossier du projet et crée la vidéo suivante en suivant le `CLAUDE.md` / `AGENTS.md` du projet.
- Le HOCS regarde la vidéo finale et vérifie qu'elle est valide : textures, aberrations visuelles, etc.
- Chaque projet peut avoir une création automatique programmée.
- Si l'ordinateur était éteint à l'heure prévue, Jarvis demande confirmation au rallumage, puis crée la vidéo.

## Non-objectifs

- Publier sur TikTok ou se connecter à un compte : Tom publie lui-même, hors de Jarvis.
- Décider du contenu : histoire, style et pipeline appartiennent au projet.
- Créer le squelette d'un nouveau projet.

## Retrait de l'API TikTok (décidé par Tom)

L'agent TikTok devient uniquement un orchestrateur. Sont retirés : la connexion au compte depuis son panneau, la carte de publication, les routes et outils d'agent associés, et le code d'envoi de vidéos. **[choix]** L'intégration TikTok de la page Config reste, en lecture seule côté Jarvis : le Venture Studio s'en sert pour ses statistiques, sans lien avec ce sous-agent. Les vidéos déjà présentes dans `jarvis-data/tiktok/` et les clés du `.env` de Tom ne sont pas touchées.

## Anti-objectifs (échec même si « ça marche »)

- Dépenser des crédits ElevenLabs sans ordre, programmation active ou confirmation de Tom.
- Présenter comme validée une vidéo que le HOCS n'a pas réellement regardée.
- Contrôler par erreur l'ancienne vidéo parce que la nouvelle n'a pas été produite.

## Contraintes constatées

- Les projets sont dans `~/Documents/projets/tiktok/`.
- Un rendu Blocky dure 25 à 50 min ; l'outil CLI actuel (`run_cli_subagent`) est plafonné à 900 s.
- Le HOCS actuel n'a que des outils texte. `GeminiProvider.analyze_media` sait déjà envoyer une vidéo à Gemini.
- Les demandes d'approbation de Jarvis expirent après 120 s par défaut : inutilisables pour une confirmation qui doit attendre Tom.
- Le planificateur actuel ne rattrape pas une heure manquée pendant que Jarvis était arrêté.
- Un processus lancé dans son propre groupe peut survivre à un arrêt brutal de Jarvis.

## Approches

- **A. Chaîne fixe dans Jarvis, Gemini Neon pour le jugement — choisie par Tom.** Le code enchaîne création, contrôle, correction et livraison. Neon regarde la vidéo, rend le verdict et rédige la consigne de correction. Prévisible, testable, et aucun risque que le modèle saute le contrôle ou relance une création payante. Moins souple si un projet veut un enchaînement différent.
- **B. Réutiliser les objectifs autonomes** (`GoalOrchestrator`). Un modèle pilote librement chaque étape. Réutilise l'existant, mais ses délais de surveillance sont prévus pour des tâches courtes et le modèle pourrait improviser ou relancer une création.
- **C. Un script par projet**, lancé par Jarvis. Très simple, mais le contrôle et les corrections seraient à réécrire dans chaque projet.

## Conception

### Projets

- Tout sous-dossier direct de `~/Documents/projets/tiktok/` contenant `CLAUDE.md` ou `AGENTS.md` est un projet. Racine modifiable par variable d'environnement. Les liens symboliques sortant de la racine sont ignorés.
- Fichier facultatif `jarvis.json` dans le projet : `name` (nom affiché), `min_duration_s`, `max_duration_s`, `checks` (points de contrôle visuel propres au projet). Sans lui : nom du dossier, format vertical 9:16, durée supérieure à 5 s.
- La liste est relue à chaque affichage : un nouveau dossier apparaît sans redémarrage.

### Une création

États : `en attente → création → contrôle → (correction → contrôle)* → prête`, ou `refusée`, `échec`, `arrêtée`, `interrompue`.

1. **Ordre.** Bouton du projet, demande à Jarvis, ou programmation. Une seule création à la fois pour tous les projets ; les autres attendent. Un projet ne peut pas avoir deux créations en cours ou en attente.
2. **Création.** Claude Code est lancé dans le dossier avec une consigne courte et fixe : créer la vidéo suivante selon les instructions du projet, aller jusqu'au rendu final, ne rien publier, puis rendre le chemin de la vidéo, la légende et le commentaire à épingler dans un format structuré. Sans demande d'autorisation, limite de 3 h.
3. **Preuve de nouveauté.** Le fichier rendu doit être dans le dossier du projet et avoir été écrit après le début de la création. Sinon : `échec`.
4. **Contrôle technique** (ffprobe / ffmpeg). Bloquant : fichier illisible, mauvais format, durée hors limites, piste audio absente. Transmis au HOCS comme indices, non bloquant : passages noirs, figés ou silencieux, car certains sont voulus (carton final).
5. **Contrôle visuel HOCS.** Gemini Neon, réflexion « medium », repli sur Hydrogen. Il reçoit la vidéo entière et des images nettes extraites de chaque plan. Il cherche : textures manquantes ou cassées, objets ou personnages qui se traversent, membres déformés, scintillements, sous-titres illisibles ou coupés, plans vides, plus les `checks` du projet. Verdict structuré : PASS / FAIL et liste de défauts (minutage, gravité, description). Seuls les défauts graves font échouer.
6. **Correction.** En cas de FAIL, la même session Claude reprend avec la liste des défauts : corriger la même vidéo, ne pas en commencer une autre, ne pas régénérer la voix sauf si elle est en cause. Deux corrections au maximum, puis `refusée`.
7. **Livraison.** La vidéo est copiée dans `jarvis-data/tiktok/pretes/` sous un nom unique contenant le projet, avec son compagnon `.json` (légende, projet, commentaire à épingler). Notification à Tom. Le panneau permet de regarder la vidéo et de copier la légende.

Si le HOCS est injoignable, la vidéo n'est ni validée ni refusée : Jarvis réessaie, puis affiche « contrôle impossible » avec un bouton pour relancer le contrôle seul.

Une vidéo refusée reste dans son projet. Le panneau montre ses défauts et propose « Valider quand même » **[choix]**, pour les fausses alertes.

### Programmation

- Réglée dans le panneau de chaque projet : activée ou non (désactivée par défaut), heure, jours de la semaine (tous par défaut). Conservée par Jarvis, pas dans le dossier du projet.
- Jarvis allumé à l'heure prévue : la création part sans confirmation, car la programmation vaut accord.
- Heure manquée de plus de 10 min (ordinateur éteint ou en veille, ou Jarvis fermé) : au retour, Jarvis demande « La vidéo de Blocky Studio prévue à 18 h n'a pas été créée. Je la crée maintenant ? ».
  - Demande visible dans le panneau, en notification et sur Telegram avec deux boutons.
  - Elle n'expire pas et survit à un redémarrage. Sans réponse, rien n'est créé.
  - Plusieurs jours manqués = une seule demande par projet, donc une seule vidéo.
  - « Non » : on attend la prochaine heure prévue. Une nouvelle échéance atteinte à l'heure remplace la demande en attente.
- L'activation de la programmation ne déclenche jamais de rattrapage pour une heure antérieure à l'activation.
- Échéance atteinte alors qu'une création de ce projet est déjà en cours : elle est sautée et signalée.

### Interruption

- « Arrêter » et l'arrêt d'urgence tuent Claude et tous ses processus enfants (Blender compris).
- L'arrêt normal de Jarvis fait de même. Au démarrage, une création restée « en cours » est marquée `interrompue`, et ses processus encore vivants sont arrêtés après vérification de leur identité.
- Une création interrompue n'est jamais relancée seule. Le panneau propose « Reprendre », qui continue la même session Claude pour ne pas repayer la voix.

### Interface

Dans la carte des agents, « TikTok » devient orchestrateur et chaque projet est un nœud enfant avec son état. Le panneau TikTok liste les projets, leur état et la file d'attente. Panneau d'un projet :

```
Blocky Studio                         ● Contrôle
Vidéo en cours : depuis 42 min          [Arrêter]
  ✓ Création   ▸ Contrôle   · Livraison

[Créer la vidéo suivante]

Création automatique   [ ○ ]   18:00   L M M J V S D

⚠ Vidéo d'hier 18:00 manquée. La créer maintenant ?
                              [Créer]  [Ignorer]

Dernières créations
  #7  prête     20 déc.    [Voir] [Copier la légende]
  #6  refusée   2 défauts  [Voir]
```

### Commandes par Jarvis

Outils : lister les projets et leur état ; créer la vidéo suivante d'un projet ; arrêter une création. La création passe par l'approbation habituelle de Jarvis, pour qu'un texte malveillant lu par l'agent ne puisse pas dépenser de crédits. Le bouton du panneau n'en demande pas. La programmation ne se règle que dans le panneau **[choix]**.

### Sécurité

- Claude Code tourne sans demande d'autorisation, donc avec les droits de Tom, au-delà du dossier du projet. C'est nécessaire pour travailler sans surveillance.
- Les secrets de Jarvis (TikTok, Telegram, clés d'IA) sont retirés de l'environnement transmis à Claude, qui utilise la connexion Claude Code de Tom. Le projet lit son propre `.env`.
- Les identifiants de projet reçus par l'API sont comparés à la liste des projets détectés, jamais utilisés comme chemins.
- Le texte rendu par Claude et par le HOCS est traité comme une donnée, pas comme une instruction.

## Laissé au constructeur

- Découpage des modules, stockage (SQLite de préférence), modèles partagés et types TS.
- Nombre et taille des images extraites, seuils de détection.
- Délais de commandes de Claude Code relevés par variables d'environnement au lancement. Tom confirme que Claude tient déjà tout le processus de création ; pas de test préalable dédié.

## Tests

- Automatiques, avec un faux Claude et un faux Gemini : détection des projets, file d'attente, preuve de nouveauté, boucle de correction, HOCS injoignable, arrêt, interruption, échéance à l'heure, manquée, multiple, refusée.
- HOCS sur de vraies vidéos : une version archivée de Blocky, et une copie volontairement abîmée qui doit être refusée.
- Une vraie création complète seulement avec l'accord de Tom, car elle consomme des crédits.
