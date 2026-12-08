# JARVIS 2.0 (Open Mind Interface)

Assistant personnel local compose d'un service central Python (`jarvis-core`), d'une interface web React/TypeScript (`web/`) et d'une couche bureautique (`jarvis-desktop`).

**Installation guidee (Linux, Windows, executable) : [INSTALL.md](INSTALL.md)** — **Depannage : [docs/FAQ.md](docs/FAQ.md)**

## Apercu

| Accueil | Conversation |
|---|---|
| ![Accueil](docs/screenshots/accueil.png) | ![Conversation](docs/screenshots/conversation.png) |

| Configuration | Mobile |
|---|---|
| ![Configuration](docs/screenshots/configuration.png) | ![Mobile](docs/screenshots/mobile.png) |

Captures generees depuis le serveur de simulation : `cd web && node scripts/capture-screenshots.mjs`.

## Architecture

- `packages/shared/` : modeles Pydantic v2, protocole WebSocket (`jarvis_shared.ws_protocol`) et generateur de types TypeScript.
- `packages/core/` : API FastAPI + WebSocket, runtime d'execution (`jarvis_core.runtime`), memoire SQLite unifiee (`jarvis.db` + FTS5) + wiki Markdown, boucle agent en streaming, approbations de risque, routeur multi-modeles (OpenRouter, Gemini, Ollama), objectifs supervises et routines planifiees (`jarvis_core.scheduler`).
- `packages/desktop/` : integration bureau Linux/Windows, capture camera/ecran et pipeline vocal.
- `web/` : application React/Vite avec sphere vocale 3D (`VoiceSphere` en chargement differe) et repli Canvas 2D.
- `evals/` : banc d'essai reproductible (`EvalHarness`).

## Installation

```bash
make install        # uv sync (Python 3.12) + npm install
make install-full   # ajoute les extras voice (faster-whisper, onnxruntime) et memory (fastembed)
```

Les dependances sont declarees dans les trois `pyproject.toml` du workspace : une installation
neuve n'a besoin d'aucun autre fichier de dependances.

Pour construire l'executable Windows (`dist\JARVIS\`) : voir `BUILD.md` (prerequis Python,
Node, MSVC, Rust, puis `scripts\build_windows.ps1`).

## Configuration

Creez un fichier `.env` a la racine (ou copiez `.env.example`) et renseignez au moins une cle LLM :

```bash
OPENROUTER_API_KEY=...
# ou GEMINI_API_KEY=...
```

Le service exige un jeton d'acces (`JARVIS_API_TOKEN`) : sans lui il refuse de demarrer, sauf si
`JARVIS_ALLOW_INSECURE=1` est defini explicitement pour un usage local sur loopback.
`scripts/launch_jarvis_v2.sh` genere automatiquement le jeton, l'ecrit dans `.env` et l'injecte
dans l'interface, qui le memorise ensuite pour la session du navigateur. Pour un lancement manuel
sans ce script, l'interface affiche un ecran de saisie du jeton au premier appel refuse (401).

## Demarrage local

Tout-en-un (service + fenetre Chromium) :

```bash
make run
```

Backend seul (`jarvis-core`) :

```bash
PYTHONPATH=packages/shared:packages/core:packages/desktop:. .venv/bin/python -m uvicorn jarvis_core.api.server:app --host 127.0.0.1 --port 8765
```

Interface web en developpement :

```bash
cd web && npm run dev
```

Interface en ligne de commande :

```bash
jarvis eval --save
jarvis chat --model deepseek/deepseek-v4.1-flash-1017
```

## Tests et qualite

```bash
PYTHONPATH=packages/shared:packages/core:packages/desktop:. .venv/bin/python -m pytest tests -q
PYTHONPATH=packages/shared:packages/core:packages/desktop:. .venv/bin/python -m pytest tests -q \
    --cov=jarvis_core --cov=jarvis_shared --cov=jarvis_desktop --cov-report=term --cov-fail-under=65
env -u PYTHONPATH .venv/bin/python -m ruff check packages tests evals
env -u PYTHONPATH .venv/bin/python -m ruff format --check packages tests evals
PYTHONPATH=packages/shared:packages/core:packages/desktop:. .venv/bin/python -m mypy
make security   # bandit (moyenne+), pip-audit, npm audit
cd web && npm run build && npx vitest run && npx playwright test
```

La CI ajoute un job d'installation propre : les paquets sont installes dans un venv vierge avec
leurs seules dependances declarees, puis `jarvis_core.api.server` doit s'importer. Un job
`docker` construit l'image de production et verifie `/api/health`.

## État du produit

| Domaine | État | Détail |
| --- | --- | --- |
| Installation Linux | prêt | archive précompilée + script, `GET /api/health` vérifié dans la CI |
| Installation Windows | prêt | exécutable PyInstaller, démarrage réel testé dans le workflow |
| Mises à jour | notifiées, non automatiques | `/api/updates/check` + carte « Version et sauvegardes » |
| Sauvegardes | prêt | API `sqlite3.backup`, rotation, restauration refusée sous un serveur actif |
| Diagnostic | prêt | `jarvis doctor`, rotation des journaux, `/api/version` |
| Mission persistante (`earn`) | prêt | `jarvis mission earn`, `POST /api/missions/earn`, stop-loss USD, `spend_money` plafonné (`LedgerOnlyProvider`) |
| Sécurité | auditée | 28 constats corrigés, CI `security` (bandit, pip-audit, npm audit) |
| Intégrité des releases | SHA-256 | `SHA256SUMS` joint à chaque release, vérifié à l'installation |
| Conteneur | prêt | image non-root, healthcheck, compose loopback |
| macOS | non supporté | ni build ni test |
| Signature des binaires | non | aucune clé de signature de release |
| Interface multilingue | non | français uniquement |
| Télémétrie / rapport de plantage | non | aucune donnée envoyée par défaut |

## Sécurité

Les audits par périmètre sont dans `docs/security/` (`carbon-report.md`, `neon-report.md`,
`opus-report.md`) et les briefs correspondants à la racine (`SECURITY_CARBON.md`,
`SECURITY_NEON.md`, `SECURITY_OPUS.md`).

```bash
make security   # bandit (severite moyenne+), pip-audit, npm audit
```

La CI exécute ces trois contrôles dans le job `security`, en plus des tests de non-régression
`tests/test_security_*.py`. Signaler une vulnérabilité : voir `docs/security/` pour le format
attendu (fichier:ligne, scénario, preuve, correctif).

## Exploitation : version, sauvegardes, diagnostic

- `GET /api/version` expose la version installee, la version du schema SQLite et l'uptime.
  L'ecran Config > Apparence affiche cette version et permet de verifier les mises a jour
  (`GET /api/updates/check`, derniere release GitHub, cache de 6 h).
- Sauvegardes : instantane SQLite coherent (API `backup`, compatible WAL) chaque nuit a 03:20,
  au demarrage si la derniere date de plus de 24 h, et a la demande.

```bash
jarvis backup now            # sauvegarde immediate
jarvis backup list           # 7 dernieres par defaut (JARVIS_BACKUP_KEEP)
jarvis backup restore <nom>  # service jarvis-core arrete ; l'ancienne base est copiee de cote
jarvis doctor                # python, venv, .env, cles, base, disque, port, interface
```

Les journaux vivent dans `~/.local/state/jarvis/` (`launch.log`, `jarvis-core.log`) et sont
rotationnes a 5 Mo par le lanceur, pour ne pas grossir indefiniment.

## Mission persistante

JARVIS permet de lancer côté humain une mission autonome orientée revenu (« gagne 1 € ») avec
droits scopés, coffre-fort de secrets (`{{vault:CLE}}`), dépenses plafonnées (`spend_money` via
`LedgerOnlyProvider` en attente d'un fournisseur de carte dédié) et reprise automatique jusqu'à
validation de l'oracle financier live (`stripe`, `polar`) ou atteinte du stop-loss :

```bash
# Sans ecriture/shell auto-approuves (mode par defaut)
jarvis mission earn --max-spend-eur 0 --stop-loss-usd 15

# Avec --allow-shell dans le conteneur isole (docker-compose.mission.yml, JARVIS_SANDBOXED=1)
jarvis mission earn --allow-shell --max-spend-eur 0 --stop-loss-usd 15 --self-email moi@exemple.fr
```

- **Isolation** : une mission `earn` exécute ses fichiers et commandes dans `<JARVIS_DATA_DIR>/missions/<goal_id>/`, jamais à la racine du dépôt. `write_file` et `run_command` ne sont auto-approuvés qu'avec `--allow-shell` **et** `JARVIS_SANDBOXED=1` (voir [docs/MISSION_SANDBOX.md](docs/MISSION_SANDBOX.md) et [docker-compose.mission.yml](docker-compose.mission.yml)).
- **Dépenses (`spend_money`)** : `LedgerOnlyProvider` enregistre les demandes en statut `pending` (`paid=False`, sans exposer de carte au LLM) et notifie Tom pour paiement et confirmation (`POST /api/spending/{ref}/confirm` ou `/reject` qui restitue le plafond).
- **Oracle financier durci** : requiert au moins un provider live au lancement (`STRIPE_API_KEY` `sk_live_` ou `POLAR_ACCESS_TOKEN`), mesure uniquement les encaissements nets créés depuis `since` (hors remboursements, litiges, `self_emails` et `self_card_fingerprints`), expose `collected_eur` et `paid_out_eur` (note : Stripe peut retarder les premiers versements bancaires de plusieurs jours si `--require-payout` est activé) et signale toute anomalie dans `suspicious`.
- **Pause et arrêt** : une pause utilisateur (`user_paused`) n'est jamais relancée automatiquement, `waiting_user` attend Tom (mot de passe, IBAN, KYC) et `emergency_stop` interrompt tout immédiatement.
