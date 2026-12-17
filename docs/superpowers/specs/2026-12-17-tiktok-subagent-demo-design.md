# Sous-agent TikTok — phase 1 : carte de publication pour la démo TikTok

Date : 2026-12-17

## Intention

Tom veut publier ses vidéos « blocky » sur TikTok **depuis le PC** (pas depuis le téléphone, dont la SIM française pousserait les vidéos vers la FYP française alors que la cible est anglophone). Cela passe par la Content Posting API en publication directe (`video.publish`), qui exige une validation de l'app par TikTok. Cette validation demande une vidéo de démo montrant, dans la vraie interface, la connexion TikTok et la publication conforme aux Content Sharing Guidelines.

La phase 1 construit ce qu'il faut pour cette démo, sous la forme voulue à terme : un **sous-agent TikTok** dans la carte des agents de Jarvis. La phase 2 (hors périmètre ici) ajoutera dans ce même panneau un bouton « Publier maintenant » qui fait créer la vidéo dans Blender par Claude Code, orchestré par `gemini-4-neon` (medium), relue par `gemini-4-neon` (medium) avec repli sur `gemini-4-hydrogen`, puis présente la carte de publication.

## Objectifs

- Un agent système « TikTok » visible dans la carte des agents, à côté de Mémoire, Vision, etc.
- Son panneau de détails permet : connecter / déconnecter le compte TikTok, voir le compte connecté, choisir une vidéo du dossier « prêtes à publier », la publier via une carte conforme aux règles TikTok, suivre l'état de la publication.
- Une publication directe ne part **que** sur clic explicite de l'utilisateur dans cette carte.

## Non-objectifs

- La chaîne de création Blender / Claude Code / Gemini (phase 2).
- La programmation horaire des publications (phase 2 ou plus tard).
- L'envoi en brouillon (`video.upload`) : retiré de la demande de validation.
- La publication de photos (carrousels).

## Anti-objectifs (échec même si « ça marche »)

- Une publication directe déclenchée sans clic humain dans la carte (outil d'agent, tâche planifiée, etc.) : contraire aux règles TikTok, risque de révocation de l'app.
- Une valeur de confidentialité pré-sélectionnée, ou des cases commentaires/duo/collage pré-cochées.
- Un comportement visible dans la démo qui ne correspond pas à la description soumise à TikTok.

## Contraintes

- Règles TikTok (Content Sharing Guidelines, publication directe) :
  1. Afficher le pseudo du compte cible (`creator_nickname` de `creator_info`).
  2. Si `creator_info` indique que le compte ne peut pas publier pour l'instant, bloquer et l'expliquer.
  3. Refuser une vidéo plus longue que `max_video_post_duration_sec`.
  4. Légende modifiable par l'utilisateur.
  5. Confidentialité : liste issue de `privacy_level_options`, **sans valeur par défaut** ; l'utilisateur doit choisir.
  6. Interactions : cases « Autoriser les commentaires / duos / collages », **non cochées par défaut**, désactivées si `comment_disabled` / `duet_disabled` / `stitch_disabled`.
  7. Divulgation de contenu commercial : interrupteur désactivé par défaut ; activé, il faut cocher « Votre marque » et/ou « Contenu de marque » ; « Contenu de marque » interdit la confidentialité « Moi uniquement ». Afficher le libellé résultant (« Contenu promotionnel » / « Partenariat rémunéré »).
  8. Mention de consentement près du bouton : « En publiant, vous acceptez la Music Usage Confirmation de TikTok » (lien), complétée de la Branded Content Policy si « Contenu de marque ».
  9. Aperçu de la vidéo avant publication.
  10. Après envoi, indiquer que la publication peut prendre quelques minutes, puis afficher l'état.
- Tant que l'app n'est pas validée, TikTok n'accepte que les publications privées : l'erreur correspondante doit être affichée clairement.
- La démo doit montrer un domaine cohérent avec l'URL déclarée (`tommy579.github.io/blocky-studio`) ; la connexion passe par le tunnel HTTPS (adresse de retour enregistrée sur le portail et dans `TIKTOK_REDIRECT_URI`).
- Interface en français, comme le reste de Jarvis.

## Approches envisagées

- **A. Agent système « TikTok » dans la carte des agents, carte de publication dans son panneau** — retenue par Tom. Colle à ce qu'il veut (un sous-agent) et accueille la phase 2 au même endroit.
- B. Demande d'approbation dans la page Alertes et approbations — réutilise un circuit existant, mais ce n'est pas un sous-agent et la carte TikTok y est trop spécifique.
- C. Vrai sous-agent IA autonome dès maintenant — prématuré : la démo n'a besoin que de la carte, et l'autonomie est le sujet de la phase 2.

## Conception

### Dossier « prêtes à publier » (décidé par Tom)

- `jarvis-data/tiktok/pretes/` : vidéos prêtes (`.mp4`, `.mov`, `.webm`). Une vidéo peut avoir un fichier compagnon `<nom>.json` avec la légende proposée et le label IA (`{"caption": "...", "is_aigc": true}`).
- `jarvis-data/tiktok/publiees/` : la vidéo et son compagnon y sont déplacés quand la publication est terminée, avec un compagnon enrichi (`publish_id`, confidentialité, date).
- Les dossiers sont créés au démarrage s'ils n'existent pas.
- Pour la démo : copier `~/Téléchargements/final.mp4` dans `pretes/`.

### Backend

Routes, toutes authentifiées comme le reste de l'API :

- `GET /api/tiktok/status` : connecté ou non, et le compte (`open_id`, `display_name`).
- `POST /api/tiktok/disconnect` : efface les jetons TikTok (env et état de l'intégration).
- `GET /api/tiktok/videos` : vidéos de `pretes/` (nom, taille, durée, légende et label IA du compagnon).
- `GET /api/tiktok/videos/{nom}/file` : le fichier vidéo pour l'aperçu (nom validé contre le contenu du dossier, pas de chemin arbitraire).
- `GET /api/tiktok/creator-info` : `creator_info` tel que renvoyé par TikTok.
- `POST /api/tiktok/publish` : publie une vidéo de `pretes/` avec légende, confidentialité, interactions, divulgation commerciale et label IA. Rejette une confidentialité absente ou hors `privacy_level_options`, et « Contenu de marque » + « Moi uniquement ». Renvoie `publish_id`.
- `GET /api/tiktok/publish/{publish_id}` : état de la publication ; à l'état final réussi, déplace la vidéo dans `publiees/`.

Connecteur (`tiktok.py`) : `publish_video` accepte en plus `brand_content_toggle` et `brand_organic_toggle`.

OAuth :
- Retirer `video.upload` des autorisations demandées (`TIKTOK_OAUTH_SCOPES`).
- Le lancement de la connexion accepte une page de retour (chemin relatif de l'app, liste blanche) pour revenir sur la carte des agents au lieu de la page Config.

Outils de l'agent IA :
- `tiktok_publish_video` et `tiktok_upload_draft` sont retirés.
- Nouvel outil `tiktok_prepare_post` : écrit le compagnon `.json` (légende, label IA) d'une vidéo de `pretes/`. Il ne publie rien.
- `tiktok_creator_info` et `tiktok_publish_status` restent.

### Interface

Nouvel agent système `agent:tiktok` dans la carte des agents (icône vidéo, ton rose ou cyan), disponible si les clés TikTok sont configurées, actif pendant une publication.

Panneau de détails :

```
TikTok — Publication
Compte : @Noopie                         [Déconnecter]
(ou, non connecté : [Connecter TikTok])

Vidéos prêtes à publier
  ( ) final.mp4   1:09 · 33 Mo

┌ Carte de publication ───────────────────────────┐
│ [aperçu vidéo]                                   │
│ Publié sur : Noopie                              │
│ Légende  [...............................]       │
│ Confidentialité [ Choisir…           v]          │
│ ☐ Autoriser les commentaires                    │
│ ☐ Autoriser les duos   ☐ Autoriser les collages │
│ ☑ Contenu généré par IA                         │
│ Divulguer un contenu commercial  (○ off)         │
│ En publiant, vous acceptez la Music Usage        │
│ Confirmation de TikTok.                          │
│                                   [ Publier ]    │
└──────────────────────────────────────────────────┘
État : Envoi… → Traitement par TikTok… → Publiée ✓
```

- Le bouton « Publier » reste désactivé tant qu'aucune confidentialité n'est choisie, ou que la divulgation commerciale est activée sans case cochée.
- « Contenu généré par IA » est coché par défaut (honnêteté sur des vidéos faites par IA ; ce n'est pas un des réglages que TikTok interdit de pré-remplir) et reste modifiable.
- La légende est pré-remplie avec celle du compagnon si elle existe.
- Les erreurs TikTok (dont « app non validée : publications privées uniquement ») s'affichent en clair dans la carte.

## Laissé au constructeur

- Le découpage exact des composants React et des modèles Pydantic partagés (et la régénération des types TS).
- L'intervalle de suivi de l'état (quelques secondes) et le délai maximal.
- La lecture de la durée vidéo (ffprobe si présent, sinon inconnue et la vérification de durée est laissée à TikTok).
- Les tests : backend (routes, validation, déplacement vers `publiees/`, retrait des outils de publication) et frontend (carte sans défaut de confidentialité, bouton désactivé, règle contenu de marque).
