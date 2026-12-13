# Sandbox de mission autonome (`docker-compose.mission.yml`)

Ce profil isole JARVIS lorsqu'une mission financière (`earn`) utilise `--allow-shell` (`write_file` / `run_command` auto-approuvés).

## Architecture d'isolation

1. **`jarvis-mission` (core)** :
   - Reçoit uniquement `JARVIS_API_TOKEN_HASH` (condensat SHA-256 hexadécimal du jeton API, jamais le jeton en clair dans `env` ni `.env`) ; les requêtes entrantes sont vérifiées en temps constant (`hmac.compare_digest`).
   - Les clés LLM sont montées via Docker `secrets:` dans `CREDENTIALS_DIRECTORY` (`/run/credentials/jarvis-core.service`).
   - Délègue `run_command` au conteneur frère via `JARVIS_SANDBOX_URL=unix:///run/jarvis-sandbox/sandbox.sock` sans aucun repli local si la sandbox est injoignable.
   - Attaché uniquement au réseau Docker `core_net`.
2. **`mission-sandbox` (conteneur frère, [Dockerfile.sandbox](../Dockerfile.sandbox))** :
   - Utilisateur non-root (`uid 1000`), socket Unix `0o600`, `read_only: true`, `cap_drop: ALL`, `no-new-privileges:true`, limites `1.0` CPU / `512m` RAM / `128` PIDs.
   - **Zéro secret** dans son environnement, aucun montage du code source Jarvis ni du coffre.
   - Attaché uniquement au réseau Docker `sandbox_egress` (aucune route DNS/IP vers `jarvis-mission:8765`).
   - Partage le volume nommé persistant `jarvis_missions_data` monté sur `/data/missions` (survit aux redémarrages sur des missions multi-jours).

## Workflow automatisé en 3 commandes

1. **Initialiser l'environnement (`init-sandbox`)** :
   - Génère `~/.config/jarvis/mission_client_token` (`0o600`), écrit son condensat SHA-256 `JARVIS_API_TOKEN_HASH` dans `.env.mission`, prépare `./secrets/` et vérifie les prérequis `RevenueOracle` live (`self_emails` + clé Stripe/Polar live).

```bash
jarvis mission init-sandbox
# ou : make mission-init
```

2. **Exécuter le smoke test Docker réel (`preflight`)** :
   - Démarre `docker-compose.mission.yml`, attend `/api/health`, et valide 6 contrôles : `auth_hash` (401 sans jeton / 200 avec jeton), `sandbox_exec` (UID non-root + écriture `/data/missions`), `zero_secrets` (aucune variable sensible dans `mission-sandbox`), `network_isolation`, `volume_persistence` (pas de `tmpfs`), et `oracle_live`.

```bash
jarvis mission preflight
# option --teardown pour arreter la stack apres verification
# ou : make mission-preflight
```

3. **Lancer la mission en une commande (`launch`)** :
   - Exécute automatiquement `preflight` (sauf `--skip-preflight`), refuse le démarrage si un check critique ou `oracle_live` échoue, puis appelle `POST /api/missions/earn` avec `max_spend_eur=0.0`, `stop_loss_usd=5.0`, `target_eur=1.0` et la stratégie par défaut [config/mission_earn_default.txt](../config/mission_earn_default.txt).

```bash
jarvis mission launch --strategy-file config/mission_earn_default.txt
# ou : make mission-launch
```

## Profils navigateur persistants (`jarvis_browser_profiles`)

- **Chemin** : `JARVIS_BROWSER_PROFILES_DIR` (défaut : `<JARVIS_DATA_DIR>/browser_profiles`, soit `/data/browser_profiles` dans `docker-compose.mission.yml`).
- **Persistance** : monté exclusivement sur `jarvis-mission` via le volume nommé persistant `jarvis_browser_profiles:/data/browser_profiles` (jamais dans un `tmpfs` ni dans le `workdir` `/data/missions/<goal_id>` de la mission).
- **Isolation** : `mission-sandbox` (`sandbox_runner.py`) n'a aucun montage ni accès vers `/data/browser_profiles`. Les noms de profils sont validés par regex stricte `^[a-zA-Z0-9_-]{1,40}$` pour empêcher toute traversée de répertoire, et les outils fichiers/upload interdisent la lecture ou l'envoi depuis `browser_profiles`.

## Risques résiduels

- **Réseau sortant** : `mission-sandbox` conserve l'accès réseau sortant sur `sandbox_egress` pour installer des paquets ou publier une offre ; un durcissement ultérieur peut filtrer les destinations via proxy HTTP/egress.
- **Même volume `/data/missions`** : les fichiers écrits par la mission dans `/data/missions/<goal_id>` sont partagés entre `jarvis-mission` et `mission-sandbox`, mais isolés du code source `/app` et des secrets `/run/credentials`.
