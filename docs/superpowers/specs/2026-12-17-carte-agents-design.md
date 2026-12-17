# Carte vivante des agents : design

Référence visuelle : [`2026-12-17-carte-agents-maquette.html`](2026-12-17-carte-agents-maquette.html), la maquette 5 validée par Tom, avec des données fictives. Elle fait foi pour l'aspect et les mouvements. Ce document fait foi pour les données, les cas limites et les fonctions à conserver. Le code de la maquette est jetable : on en reprend les réglages, pas la structure.

Les points marqués **[choix]** n'ont pas été discutés avec Tom et sont à valider à la relecture.

## Contexte et pourquoi

Tom veut une page Agents « plus moderne, compréhensible et réactive », « à la fois esthétique, épurée et accessible (facile à comprendre) ». Constats sur la page actuelle (`web/src/pages/GoalsPage.tsx`, route `/goals`) :

- Tous les agents ont le même poids visuel, y compris les inactifs.
- Le panneau de droite est ouvert par défaut, même vide. Il recouvre des agents et le bouton « Envoyer ».
- Le vocabulaire est technique : HOCS, MCP, DAG, Orchestrateur.
- Sur mobile, la carte est coupée et largement masquée par le panneau.

## Ce que Tom a décidé

1. La carte est la vue principale, avec beaucoup d'agents affichés et la possibilité de s'y déplacer.
2. Un style sobre et professionnel. La maquette 2, trop brillante et colorée, lui paraissait « un peu enfantine ».
3. Des traits droits et basiques entre les agents, sans effet de corde.
4. Les animations de survol de la maquette 2.
5. Une inertie quand on bouge la carte : les nœuds principaux restent presque en place, les petits suivent avec une « gravité » proportionnelle à la force du geste.

## Objectifs, non-objectifs, anti-objectifs

**Objectifs**
- Savoir en quelques secondes ce que fait Jarvis et s'il attend quelque chose de Tom.
- Explorer la carte de façon fluide, à la souris, au toucher et au clavier.
- Conserver toutes les fonctions de la page actuelle (voir le tableau plus bas).

**Non-objectifs**
- Modifier le backend, les API ou le format des missions.
- Changer les autres pages, dont la mini-constellation de l'accueil et `GoalTrackerCard`.
- Enregistrer une disposition personnalisée : un agent déplacé revient à sa place.

**Anti-objectifs** (échec même si ça « marche »)
- Perdre une fonction existante ou la rendre introuvable.
- Une carte qui se réorganise ou se recadre seule pendant que Tom l'explore.
- Un statut compréhensible uniquement par sa couleur.
- Faire saisir un secret en clair dans le champ de message.

## Approches considérées

| Approche | Avantage | Inconvénient |
|---|---|---|
| Liste d'abord, carte en second | La plus lisible | Moins visuelle, écartée par Tom |
| Carte simplifiée et fixe (maquette 1) | Tient toujours à l'écran | Peu d'agents, pas d'exploration, écartée par Tom |
| **Grande carte explorable (maquettes 2 à 5)** | Visuelle, vivante, montre tout l'écosystème | Demande un placement automatique soigné |

Tom a choisi la troisième, dans le style de la maquette 5.

Côté rendu **[choix]** : les liens, halos et impulsions sont dessinés sur un canvas, et les agents sont de vrais boutons HTML au-dessus. Le tout-SVG actuel oblige à mettre à jour chaque lien dans le DOM à chaque image. Un rendu tout-canvas ou 3D ferait perdre le clavier et les lecteurs d'écran. Aucune dépendance n'est ajoutée.

## L'écran

```
Agents                                   [Journal] [Historique]
2 agents travaillent pour toi.
[• Capacités • Mission • Business • Vidéo • Heartbeat • Trading]

                    (la carte, plein cadre)

┌ Comparer trois hébergeurs   54 %  [Pause] [⋯] ┐
│ [ Ajouter une consigne…          ] [Envoyer]  │   [−] [Tout voir] [+]
└───────────────────────────────────────────────┘
```

- **Phrase de résumé.** Une seule phrase, choisie dans cet ordre : arrêt d'urgence actif, connexion perdue, Jarvis attend Tom, mission en pause, agents au travail, mission terminée récemment, calme.
- **Barre des familles.** Elle sert de légende et de navigation : un clic cadre la famille.
- **Barre de mission.** Titre, avancement, Pause ou Reprendre, menu « Plus d'actions ». Elle n'apparaît que s'il y a une mission. S'il y en a plusieurs, le titre devient un sélecteur.
- **Journal et Historique [choix].** Absents de la maquette 5, ils restent accessibles par deux boutons discrets en haut à droite.
- **Panneau de détail.** Fermé par défaut. Il s'ouvre au clic sur un agent, et la caméra se décale pour que l'agent reste visible à côté. Sur mobile, il monte du bas et occupe au plus 52 % de la hauteur.

## Les agents

### Tailles

| Niveau | Rayon | Qui |
|---|---|---|
| 0 | 58 | Jarvis |
| 1 | 40 | Responsables : chef de mission, Projets business, TikTok, Heartbeat, Trading |
| 2 | 30 | Tous les autres |

À l'écran, le rayon ne descend pas sous 18 px (niveaux 0 et 1) ou 14 px (niveau 2). La zone cliquable fait toujours au moins 44 × 44 px **[choix]**.

### Noms et familles

La teinte est une valeur OKLCH très désaturée au repos. Les identifiants internes ne changent pas.

| Identifiant ou rôle | Nom affiché | Famille (teinte) |
|---|---|---|
| `__main_agent__` | Jarvis | Jarvis (228) |
| `agent:memory` | Mémoire | Capacités (178) |
| `agent:vision` | Vision | Capacités |
| `agent:voice` | Voix | Capacités |
| `agent:triage` | Alertes | Capacités |
| `agent:deep` | Réflexion | Capacités |
| `agent:mcp` | Outils connectés | Capacités |
| Orchestrateur central | Chef de mission, ou le titre s'il y a plusieurs missions | Mission (258) |
| `research`, `browser`, `coder`, `writer`, `cli_agent` | Recherche, Navigateur, Codeur, Rédaction, Terminal | Mission |
| HOCS (`agent:hocs` et contrôle de mission) | Vérification | Mission |
| `orchestrator:general_subagent` | Renfort (niveau 2) | Mission |
| `orchestrator:ceo` | Projets business | Business (305) |
| `subrole:ceo_portfolio`, `ceo:venture:*` | Portefeuille, ou le nom du projet | Business |
| `agent:tiktok` | TikTok | Vidéo (350) |
| `orchestrator:heartbeat`, `heartbeat_ops` | Heartbeat, Santé du service | Heartbeat (48) |
| `orchestrator:trading` et son sous-agent | Trading, Résultats | Trading (98) |

Une étape de mission affiche le **nom du rôle** et, en statut, ce qu'elle fait. Son titre complet est dans le panneau. Si deux étapes d'une mission ont le même rôle, elles affichent leur titre, coupé à 24 caractères **[choix]**.

`agent:hocs` n'existe aujourd'hui que sans mission. Il se place au bout de la branche Mission, à l'endroit où apparaît ensuite la vérification de la mission.

### États

| État affiché | Vient de | Aspect |
|---|---|---|
| Au travail | `running`, `retrying` | Contour et icône bleu accent, anneau de progression si elle est connue |
| À toi d'agir | Voir la liste ci-dessous | Point orange et texte orange |
| Bloqué | `stalled`, `failed` | Point rouge et texte « Bloqué » ou « Échec » **[choix]** |
| Terminé | `completed` | Coche verte |
| À venir, Ignoré | `pending`, `skipped` dans une mission | Comme « Prêt », texte différent |
| Prêt | `potential` | Contour fin, icône dans la teinte de la famille |
| Non configuré | Réglage manquant | Contour pointillé, lien pointillé, texte gris |
| En pause, Arrêté | Pause ou arrêt d'urgence | Contour pointillé et texte exact, jamais « Non configuré » |

Le bleu accent est réservé à l'activité et aux boutons principaux, l'orange à ce qui attend Tom.

**À toi d'agir** s'applique dans ces cas :
- Jarvis, quand une mission est en `waiting_user`, `waiting_approval` ou `paused_budget`.
- TikTok, quand les clés existent mais que le compte n'est pas connecté.

**À corriger dans les données.** Aujourd'hui `inactive` mélange « terminé », « non configuré » et « arrêt d'urgence ». `computeAgentScene` doit produire un état d'affichage distinct. Heartbeat et Trading doivent aussi lire leur vrai drapeau `configured` : Heartbeat non configuré s'affiche aujourd'hui comme prêt.

## Le placement

Les positions de la maquette sont écrites à la main. La vraie carte doit accepter de 1 à 25 étapes par plan (parfois plus après un découpage), plusieurs missions et un nombre variable de projets.

- **Secteurs fixes** autour de Jarvis : capacités à gauche, mission à droite, business en haut à droite, TikTok en haut à gauche, trading et renfort en bas, Heartbeat en bas à droite.
- **Missions** : le chef de mission est à droite de Jarvis. Chaque vague forme une colonne vers la droite, de 5 étapes au plus. Au-delà, la vague continue dans la colonne suivante. La vérification ferme la marche.
- **Plusieurs missions** : empilées verticalement à droite. Les missions des projets business partent de Projets business, celles de Heartbeat partent de Heartbeat.
- **Stabilité** : même structure, mêmes positions. Un changement de statut ne déplace rien. Un nouvel agent apparaît depuis son parent et les voisins glissent vers leur nouvelle place.
- **Lisibilité** : en vue d'ensemble, aucun nom n'en recouvre un autre et aucun lien ne traverse un agent auquel il n'est pas relié. Le nom se place au-dessus ou en dessous, du côté le plus libre.

Le placement est une fonction pure, sans DOM, donc testable seule.

## Les liens

- Traits droits de 1,15 px, dans la teinte atténuée de l'agent enfant. Ils s'arrêtent au bord des disques.
- Pointillés vers un agent non configuré, en pause ou arrêté.
- Vers un agent au travail : trait bleu de 1,6 px, parcouru par un court reflet du parent vers l'enfant.
- Vers un agent terminé : trait bleu continu, sans mouvement.

## Les mouvements

Valeurs de départ, reprises de la maquette. Elles sont regroupées dans un seul fichier de réglages.

**Survol** (et focus clavier)
- L'agent grossit à 1,14 avec un ressort souple (raideur 260, amortissement 17), entouré d'un halo.
- Ses liens passent à 2,4 px dans la teinte vive de chaque famille.
- Une impulsion lumineuse part de lui vers chaque agent relié, en 0,6 s environ.
- Les agents non reliés passent à 38 % d'opacité.

**Inertie de la carte**

| Niveau | Part du mouvement | Raideur | Amortissement | Retard maximal |
|---|---|---|---|---|
| 0 | 0,05 | 170 | 24 | 5 px |
| 1 | 0,22 | 90 | 13 | 26 px |
| 2 | 0,62 | 40 | 7,2 | 78 px |

- Le retard dépend de la vitesse du geste et il est adouci à l'approche du maximum, sans butée visible.
- La raideur baisse avec la distance à Jarvis (facteur de 1,2 à 0,75), et chaque agent suit 50 % du retard de son parent. C'est ce qui crée la vague.
- Après un relâché rapide, la carte glisse encore, à 900 px/s au plus.
- Les déplacements automatiques de caméra donnent 30 % de l'effet. Le zoom n'en donne aucun.
- Tout revient à sa place exacte en 2 secondes au plus.

**Déplacer un agent.** Il suit le pointeur, ses enfants l'accompagnent à moitié, et tout revient sans rebond au relâché. Ce geste n'ouvre pas le panneau : un clic, c'est moins de 5 px de mouvement.

**Changements d'état.** Une onde fine autour de l'agent quand il démarre ou termine.

**Mouvement réduit.** Si le système le demande : ni inertie, ni impulsion, ni reflet, ni glissade. La caméra va directement à destination. Les statuts et la progression restent visibles.

## Navigation

| Geste | Effet |
|---|---|
| Glisser le fond | Se déplacer |
| Molette, ou pincer | Zoomer vers le pointeur, de 0,3 à 2,2 |
| Clic sur un agent | Ouvrir son détail et centrer la caméra |
| Clic sur le fond, Échap | Fermer le détail |
| Tabulation, flèches | Passer d'un agent à l'autre, la caméra suit si besoin |
| `+`, `-`, `0` | Zoomer, dézoomer, tout voir |

La molette zoome sans Ctrl, car la carte occupe tout le cadre et la page ne défile pas. Ctrl + molette continue de fonctionner.

**Cadrage automatique** : à l'ouverture, et après une action explicite de Tom (famille, « Tout voir », lien du journal, mission choisie ou lancée). Jamais à cause d'une mise à jour des données.

**Vue initiale** : tout l'écosystème si le zoom reste supérieur à 0,5. Sinon, la mission en cours, ou Jarvis et ses capacités s'il n'y en a pas.

**Selon le zoom** : sous 0,46, seuls Jarvis, les responsables et les agents au travail ou en attente gardent leur nom. Au-dessus de 0,8, tous affichent aussi leur statut.

## Le champ de message

| Situation | Texte du champ | Effet |
|---|---|---|
| Pas de mission | Confier une mission à Jarvis… | `createGoal`, avec les mêmes réglages que `/goal` |
| Mission active | Ajouter une consigne… | `steerGoal` sur la mission affichée |
| Question de Jarvis | Ta réponse… | `steerGoal`. La question (`pause_reason`) est affichée au-dessus |
| Budget atteint | Consigne facultative | Montant à ajouter et bouton « Ajouter et reprendre » |
| Secret demandé | Champ masqué | La raison, et un bouton vers « Coffre & Monétisation » dans Configuration |
| Archive ouverte | Pas de champ | Bandeau « Revenir au direct » |

- Les mots tapés ne sont effacés qu'après un envoi réussi. En cas d'erreur, ils restent et un message l'indique.
- Quand une mission est active, « Nouvelle mission » dans le menu permet d'en lancer une autre **[choix]**.
- **Secret** : une fois le secret enregistré dans le coffre, Tom revient et clique sur « Reprendre ». Aujourd'hui, rien sur cette page n'empêche de taper le secret dans la consigne.

## Où vont les fonctions actuelles

| Fonction | Nouvel emplacement |
|---|---|
| Pause, reprise | Barre de mission |
| Arrêter l'objectif, actualiser | Menu « Plus d'actions » |
| Arrêt d'urgence, avec confirmation | Menu « Plus d'actions », dès qu'une mission est active **[choix]**. Aujourd'hui, il en faut deux |
| Rallonge de budget | Barre de mission, quand le budget est atteint |
| Choix de la mission affichée | Titre de la barre de mission |
| Ventes, déploiements, offres, gel des dépenses | Panneau du chef de mission |
| Coût, jetons, modèles, raisonnement, tentatives | « Détails techniques », replié, dans chaque panneau |
| Consigne, résultat, erreur, tâches parallèles | Panneau de l'agent, sous « En ce moment » |
| Critères de validation | Panneau de Vérification |
| Publication TikTok (`TikTokPublishPanel`) | Panneau TikTok, inchangée |
| Lancement Heartbeat | Panneau Heartbeat |
| Pilotage CEO, plafonds, projets | Panneaux Projets business et de chaque projet |
| Journal d'un agent, avec ses filtres | Onglet Journal de son panneau |
| Journal global | Bouton « Journal » |
| Historique et lecture seule | Bouton « Historique », tiroir actuel conservé |
| Retour de connexion TikTok (`?provider=tiktok`) | Ouvre toujours le panneau TikTok |

Les composants TikTok, Heartbeat et CEO gardent leur comportement. Seul leur habillage suit le nouveau panneau.

## Cas limites

- **Chargement** : la carte s'affiche dès que les missions ont répondu. Les réglages encore inconnus montrent « Vérification… », pas « Non configuré ».
- **Erreur de l'API des missions** : le bandeau actuel avec « Réessayer ». La dernière carte connue reste visible si elle existe.
- **Connexion perdue** : la phrase de résumé le dit, et les animations d'activité s'arrêtent. Le rafraîchissement toutes les 4 secondes continue.
- **Agent sélectionné qui disparaît** : le panneau se ferme et le focus revient sur la carte.
- **Plusieurs missions qui attendent Tom** : la phrase donne leur nombre, et la plus ancienne est affichée en premier **[choix]**.

## Accessibilité

- Chaque agent est un bouton dont le nom lu contient l'agent et son statut.
- Ouvrir le panneau y place le focus. Le fermer le rend à l'agent d'origine.
- Les changements importants (démarrage, fin, échec, attente de Tom) sont annoncés par groupes, pas les pourcentages.
- Contraste de 4,5:1 au moins pour les textes, en thème clair et sombre. Un agent estompé au survol retrouve son contraste dès que le survol cesse.
- Le zoom et « Tout voir » ont des boutons : aucun geste n'est obligatoire.

## Performance

- 55 images par seconde au moins pendant un déplacement, avec 60 agents, sur le poste de Tom.
- Les mouvements ne passent pas par l'état React : React gère le contenu, une boucle d'animation gère les positions.
- La boucle s'arrête quand plus rien ne bouge ou que l'onglet est caché. La maquette, elle, tourne en continu.

## Découpage du code

Dans `web/src/components/agent-map/` et `web/src/lib/` :

| Partie | Rôle |
|---|---|
| `lib/agentScene.ts` | Garde la construction de la scène. Ajoute l'état d'affichage, la famille et les noms |
| `lib/agentLayout.ts` (nouveau) | Placement, fonction pure |
| `lib/agentMotion.ts` (nouveau) | Réglages et physique, sans DOM |
| `hooks/useAgentMap.ts` (nouveau) | Caméra, gestes, boucle d'animation |
| `GraphCanvas.tsx`, `AgentNode.tsx` | Réécrits : canvas pour les liens, boutons pour les agents |
| `MissionDock.tsx`, `FamilyBar.tsx` (nouveaux) | Barre de mission et familles, sortis de `GoalsPage.tsx` |
| `SidePanel.tsx` | Découpé : en-tête, détail, journal, sections spécifiques |

Après vérification qu'ils ne servent plus ailleurs, `AgentEdge.tsx`, `useGraphPanZoom.ts`, `usePointerReactiveGraph.ts` et leurs styles dans `theme.css` sont supprimés. `goalTopology.ts` reste : `GoalTrackerCard` l'utilise.

## Vérifications

**Tests unitaires**
- Placement : 1, 5, 12 et 25 étapes, 3 missions simultanées, 10 projets. Aucun recouvrement, aucun lien traversant, positions identiques quand seuls les statuts changent.
- Mouvement : retard croissant avec la vitesse et du niveau 0 au niveau 2, plafonds respectés, retour exact à zéro, aucun effet en mouvement réduit.
- États : chaque ligne du tableau, dont arrêt d'urgence, TikTok non connecté et Heartbeat non configuré.
- Champ de message : chaque situation du tableau, dont le secret, jamais transmis par `steerGoal`.

**Tests de bout en bout**
- Les parcours de `web/tests/app.spec.ts` restent couverts : carte, ouverture d'un agent, absence de débordement à 375 px, arrêt d'une mission, historique, bandeau d'erreur. On garde les `data-testid` existants.
- Nouveaux : glisser la carte, déplacer un agent, parcours complet au clavier, lancement d'une mission.

Les tests de `agentScene.test.tsx` liés à l'ancien placement, aux anciens noms ou à l'ancien affichage sont adaptés. Ceux qui protègent une fonction (journal filtré, critères, tâches parallèles, TikTok) sont conservés.

**Contrôle visuel** : captures aux tailles 1440 × 900, 1280 × 720 et 390 × 844, en thème clair et sombre, comparées à la maquette. Le zoom à deux doigts est à essayer sur un vrai téléphone, car il n'a jamais été testé.

## Laissé au réalisateur

- L'algorithme exact de placement, tant que les règles ci-dessus sont tenues.
- L'ajustement fin des ressorts, si le ressenti reste celui de la maquette.
- L'ordre de réalisation et la découpe des livraisons.
