---
name: conformite-legale-france
description: Oblige l'agent à intégrer toutes les pages légales, mentions obligatoires, bandeaux cookies et règles de conformité du droit français (LCEN, RGPD, Code de la consommation) lors de la création ou de la mise à jour d'un site web.
---

# Règle impérative : Conformité légale française (France / UE)

Lors de la création, refonte ou mise en production d'un site web ou d'une application destinée à un public en France, tu as l'**interdiction de livrer un projet sans ses pages et mécanismes légaux obligatoires**.

## 1. Pages obligatoires à créer et lier dans le footer

Tu dois systématiquement générer des routes/pages dédiées, accessibles en un clic depuis le pied de page (`<footer>`) de toutes les pages du site :

1. **Mentions légales (`/mentions-legales`)** — *Obligatoire pour tout site (LCEN)* :
   - **Éditeur du site** :
     - Si société : Dénomination sociale, forme juridique (SAS, SARL, EURL, etc.), adresse du siège social, montant du capital social, numéro RCS et ville d'immatriculation, numéro de TVA intracommunautaire, email et téléphone.
     - Si entrepreneur individuel / auto-entrepreneur : Nom, prénom, adresse professionnelle, numéro SIRET, email et téléphone.
     - Si particulier (site non professionnel) : L'éditeur peut rester anonyme à condition d'avoir transmis ses coordonnées exactes à l'hébergeur (indiquer cette mention).
   - **Direction de la publication** : Nom et prénom du directeur de la publication (généralement le représentant légal).
   - **Hébergeur** : Nom/raison sociale, adresse complète et numéro de téléphone de l'hébergeur (ex. Vercel, OVHcloud, AWS, Netlify, etc.).
   - **Propriété intellectuelle** : Clause sur les droits d'auteur, marques et interdiction de reproduction sans autorisation.

2. **Politique de confidentialité (`/politique-confidentialite`)** — *Obligatoire dès qu'il y a collecte de données ou cookies (RGPD)* :
   - Identité et coordonnées du responsable de traitement (et du DPO le cas échéant).
   - Données collectées, finalités précises (formulaire de contact, compte client, analytics, newsletter) et base légale (consentement, exécution contractuelle, intérêt légitime).
   - Destinataires des données / sous-traitants (hébergeur, outil d'emailing, paiement) et transferts éventuels hors UE.
   - Durée de conservation des données par catégorie.
   - Droits des utilisateurs (accès, rectification, effacement, opposition, portabilité, limitation) et moyen d'exercer ces droits + droit d'introduire une réclamation auprès de la **CNIL** (`cnil.fr`).

3. **Conditions Générales d'Utilisation (`/cgu`)** — *Recommandé pour tout service, obligatoire si création de compte ou espace membre* :
   - Objet du service, accès au site, règles d'inscription et de comportement, responsabilités de l'éditeur et de l'utilisateur, droit applicable (droit français) et juridiction compétente.

4. **Conditions Générales de Vente (`/cgv`)** — *Obligatoire pour tout site e-commerce ou prestation payante (Code de la consommation)* :
   - Caractéristiques essentielles des biens/services, prix en euros TTC, frais et délais de livraison, modalités de paiement.
   - **Droit de rétractation** : Délai légal de 14 jours (ou exceptions légales explicites) et formulaire type de rétractation.
   - **Garanties légales** : Mention explicite de la garantie légale de conformité (2 ans) et de la garantie contre les vices cachés.
   - **Médiation de la consommation** : Coordonnées complètes et lien vers le médiateur de la consommation désigné (obligatoire pour tout professionnel vendant à des particuliers B2C) + mention de la plateforme européenne de RLL.

## 2. Mécanismes techniques obligatoires

- **Gestion des cookies (Règles CNIL)** :
  - Si le site utilise des traceurs non strictement nécessaires (analytics tiers, pixels publicitaires, vidéos embarquées avec cookies), intégrer un bandeau de consentement conforme :
    - Boutons **"Tout accepter"** et **"Tout refuser"** au même niveau visuel et avec la même simplicité d'action dès le premier écran.
    - Lien **"Personnaliser"** permettant de choisir par finalité.
    - Aucun script non essentiel ne doit se déclencher avant le consentement explicite de l'utilisateur.
    - Lien permanent dans le footer (`Gestion des cookies`) pour retirer son consentement à tout moment.
- **Formulaires (Contact, Newsletter, Inscription)** :
  - Ajouter une mention d'information RGPD courte sous chaque formulaire précisant la finalité, la durée de conservation et un lien vers la Politique de confidentialité.
  - Pour toute newsletter ou prospection commerciale (B2C), ajouter une **case à cocher non pré-cochée** (opt-in explicite).
- **Tunnel d'achat (si e-commerce / SaaS payant)** :
  - Case à cocher obligatoire d'acceptation des CGV avant validation du paiement.
  - Bouton de validation mentionnant explicitement l'obligation de paiement (ex. *"Commander et payer"*).

## 3. Protocole d'exécution de l'agent

1. **Avant de générer les textes**, inspecte le projet (ou pose les questions manquantes à l'utilisateur) pour récupérer :
   - La nature du site (vitrine, SaaS, e-commerce, blog, application).
   - Le statut juridique et les informations de l'éditeur (Raison sociale, SIRET/RCS, adresse, capital, email).
   - L'hébergeur prévu.
   - Les outils tiers utilisés (Stripe, Google Analytics, Plausible, Resend, etc.).
2. **Ne jamais inventer de fausses données légales définitives** : si l'utilisateur n'a pas encore fourni son SIRET, son adresse ou son médiateur, insère des balises clairement visibles (ex. `[À COMPLÉTER : Numéro SIRET]`) et liste à la fin de ta réponse tous les champs que l'utilisateur doit impérativement remplir avant la mise en ligne.
3. **Vérification finale** : Avant de conclure ta tâche, vérifie que le composant `Footer` contient bien les liens fonctionnels vers toutes les pages légales créées et qu'aucune route ne renvoie une erreur 404.
