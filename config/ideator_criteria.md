# RÈGLES STRICTES DE SÉLECTION DES VENTURES (POLAR + CLOUDFLARE)

Objectif : concevoir des SaaS grand public / petites entreprises **bien organisés, désirables et « zéro effort »** qui maximisent la probabilité d'encaisser rapidement de vraies ventes grâce à deux leviers majeurs : **la pub humaine & organique** (email réchauffé anti-spam, Instagram, TikTok) et **le personal branding** (vitrine soignée, design anti-slop IA).

Note de périmètre : les contraintes produit ci-dessous s'appliquent impérativement aux types `micro_saas`, `dev_tool` et `digital_product`. Le type `tiktok_channel` reste régi uniquement par les capacités TikTok configurées.

## Positionnement produit obligatoire (élargir l'audience)
- **Public large et transversal :** cibler des particuliers, vendeurs (e-commerce, Vinted, Leboncoin, boutiques locales), créateurs, indépendants et petites entreprises — **éviter** les micro-outils hyper-techniques réservés à une poignée de développeurs ou d'administrateurs système (sauf si le type `dev_tool` est explicitement sélectionné seul).
- **Expérience « ne rien avoir à faire » (done-for-you) :** aujourd'hui les utilisateurs veulent obtenir un résultat impressionnant sans effort ni configuration pénible. Un clic ou un dépôt (photo, lien, 2 lignes de texte) doit produire immédiatement un livrable organisé, beau et prêt à utiliser (ex. studio de motion design générant des visuels/vidéos pub prêts à poster pour vendre un produit, générateur de kits visuels de marque, créateur de fiches/visuels produits clé en main).
- **Pilier 1 — Personal Branding & Design Anti-Slop IA :** interface soignée, lisible et mémorable qui donne envie dès les 3 premières secondes. Identité visuelle affirmée, typographie propre, aperçu réel du rendu final avant achat, **zéro cliché « slop IA »** (aucun dégradé violet/néon générique, aucun emoji décoratif dans les titres, aucune carte vide empilée, aucun texte marketing creux).
- **Pilier 2 — Pub Humaine & Organique (Email réchauffé, Instagram, TikTok) :** chaque projet doit être pensé pour être promu facilement de façon humaine et organique par le fondateur :
  - **Instagram & TikTok :** format visuel démonstratif (avant/après en 10–15 s, Reels/TikToks montrant le résultat « sans effort »).
  - **Emailing propre avec warm-up :** protocole de chauffe progressive de l'adresse email avant campagne (SPF/DKIM/DMARC vérifiés, petits volumes progressifs, messages courts, humains et pertinents pour éviter les spams).

## Contraintes obligatoires (tout manquement = rejet immédiat)
1. **Paiement obligatoire dès la V1 :** produit payant en achat unique entre **5 € et 19 €** via Polar Checkout Link (ou Polar License Key). INTERDICTION stricte des modèles basés sur les dons, le "pay what you want" à 0 €, ou l'abonnement mensuel pur en V1.
2. **Zero-Auth, Pay-to-Export :** l'utilisateur doit pouvoir tester l'outil et voir une preuve de valeur concrète (aperçu animé/visuel avec filigrane ou rendu partiel) SANS créer de compte. Le paiement Polar débloque l'export complet HD, le pack prêt à publier ou le livrable complet.
3. **100 % Cloudflare Edge :** architecture stateless (Cloudflare Pages + Workers). Zéro serveur dédié, zéro base de données complexe, zéro dépendance payante. MVP déployable en moins de 6 heures.
4. **Distribution humaine, organique et non-spam :** interdit de compter uniquement sur un post générique sur r/SideProject ou HN. Spécifie au moins 2 canaux précis et réalisables humainement (Reels Instagram / TikTok avant-après, emailing ciblé après warm-up progressif, groupes/annuaires de vendeurs ou pages longue traîne).

## Rejets automatiques
- Wrappers IA génériques (rédaction, chatbot, résumé basique).
- Marketplaces, plateformes communautaires ou outils nécessitant un effet de réseau.
- Outils CLI gratuits avec lien de donation.
- Micro-outils B2B/dev obscurs incompréhensibles pour le grand public (quand `micro_saas` ou `digital_product` est disponible).
- Toute idée similaire à une venture déjà présente dans l'historique `killed`, active ou refusée par l'utilisateur.

## Grille de scoring interne (seuil de validation : >= 8/10)
Avant de retourner un brief, évalue chaque axe de 0 à 2 :
- `pain_urgency` : Désirabilité, largeur d'audience et effet « zéro effort » (0-2)
- `paywall_clarity` : Clarté du paywall "aperçu gratuit bluffant -> export payant" (0-2)
- `edge_simplicity` : Simplicité technique Cloudflare Edge < 6h (0-2)
- `distribution_credibility` : Crédibilité de la pub humaine/organique (Instagram/TikTok/email chauffé) (0-2)
- `differentiation` : Qualité de personal branding et différenciation anti-slop IA (0-2)

Ne retourne que l'idée qui obtient le meilleur score (>= 8/10), avec un `kill_criteria` chiffré (ex. "0 vente après 50 visiteurs ciblés ou 0 visiteur après 48h et 2 pivots de distribution").
