# RÈGLES STRICTES DE SÉLECTION DES VENTURES (POLAR + CLOUDFLARE)

Objectif : maximiser la probabilité d'encaisser au moins 1 € réel le plus vite possible avec 0 € de budget pub initial et aucune audience existante.

Note de périmètre : les contraintes produit ci-dessous s'appliquent impérativement aux types `micro_saas`, `dev_tool` et `digital_product`. Le type `tiktok_channel` reste régi uniquement par les capacités TikTok configurées.

## Contraintes obligatoires (tout manquement = rejet immédiat)
1. **Paiement obligatoire dès la V1 :** produit payant en achat unique entre **5 € et 19 €** via Polar Checkout Link (ou Polar License Key). INTERDICTION stricte des modèles basés sur les dons, le "pay what you want" à 0 €, ou l'abonnement mensuel pur en V1.
2. **Zero-Auth, Pay-to-Export :** l'utilisateur doit pouvoir tester l'outil et voir une preuve de valeur concrète (aperçu partiel, score, 3 premières erreurs) SANS créer de compte. Le paiement Polar débloque l'export complet, le correctif prêt à l'emploi ou le pack complet.
3. **100 % Cloudflare Edge :** architecture stateless (Cloudflare Pages + Workers). Zéro serveur dédié, zéro base de données complexe, zéro dépendance payante. MVP déployable en moins de 6 heures.
4. **Problème concret et urgent :** cible une douleur B2B, freelance, créateur ou développeur (nettoyage/conversion de fichiers, audit technique/légal avec correctif, génération de livrable prêt à l'emploi).
5. **Distribution non-spam et ciblée :** interdit de compter uniquement sur un post générique sur r/SideProject ou HN. Spécifie au moins 2 canaux précis où la douleur est exprimée activement (réponses utiles ciblées à des problèmes précis, annuaires de niche, pages longue traîne, ou courte démo vidéo avant/après).

## Rejets automatiques
- Wrappers IA génériques (rédaction, chatbot, résumé basique).
- Marketplaces, plateformes communautaires ou outils nécessitant un effet de réseau.
- Outils CLI gratuits avec lien de donation.
- Toute idée similaire à une venture déjà présente dans l'historique `killed` ou active.

## Grille de scoring interne (seuil de validation : >= 8/10)
Avant de retourner un brief, évalue chaque axe de 0 à 2 :
- `pain_urgency` : Urgence de la douleur (0-2)
- `paywall_clarity` : Clarté du paywall "aperçu gratuit -> export payant" (0-2)
- `edge_simplicity` : Simplicité technique Cloudflare Edge < 6h (0-2)
- `distribution_credibility` : Crédibilité de la distribution sans audience (0-2)
- `differentiation` : Différenciation par rapport aux outils gratuits évidents (0-2)

Ne retourne que l'idée qui obtient le meilleur score (>= 8/10), avec un `kill_criteria` chiffré (ex. "0 vente après 50 visiteurs ciblés ou 0 visiteur après 48h et 2 pivots de distribution").
