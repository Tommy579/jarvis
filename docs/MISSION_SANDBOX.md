# Sandbox de mission autonome (`docker-compose.mission.yml`)

Ce profil isole JARVIS lorsqu'une mission financière (`earn`) utilise `--allow-shell` (`write_file` / `run_command` auto-approuvés).

## Architecture d'isolation

1. **`jarvis-mission` (core)** :
   - Reçoit uniquement `JARVIS_API_TOKEN_HASH` (condensat SHA-256 hexadécimal du jeton API, jamais le jeton en clair dans `env` ni `.env`) ; les requêtes entrantes sont vérifiées en temps constant (`hmac.compare_digest`).
   - Les clés LLM et Stripe/Polar sont montées via Docker `secrets:` dans `CREDENTIALS_DIRECTORY` (`/run/credentials/jarvis-core.service`).
   - Délègue `run_command` au conteneur frère via `JARVIS_SANDBOX_URL=unix:///run/jarvis-sandbox/sandbox.sock` sans aucun repli local si la sandbox est injoignable.
2. **`mission-sandbox` (conteneur frère, [Dockerfile.sandbox](../Dockerfile.sandbox))** :
   - Utilisateur non-root (`uid 1001`), `read_only: true`, `cap_drop: ALL`, `no-new-privileges:true`, limites `1.0` CPU / `512m` RAM / `128` PIDs.
   - **Zéro secret** dans son environnement, aucun montage du code source Jarvis ni du coffre.
   - Partage le volume nommé persistant `jarvis_missions_data` monté sur `/data/missions` (survit aux redémarrages sur des missions multi-jours).

## Lancement

1. Générez le hash SHA-256 de votre jeton API :

```bash
export JARVIS_API_TOKEN="votre-jeton-secret"
export JARVIS_API_TOKEN_HASH=$(printf '%s' "$JARVIS_API_TOKEN" | sha256sum | awk '{print $1}')
```

2. Créez `./secrets/OPENROUTER_API_KEY` et `./secrets/GEMINI_API_KEY`, puis démarrez :

```bash
docker compose -f docker-compose.mission.yml up -d --build
jarvis mission earn --allow-shell --max-spend-eur 0 --stop-loss-usd 15
```

## Risques résiduels

- **Réseau sortant** : `mission-sandbox` conserve l'accès réseau sortant par défaut du conteneur pour installer des paquets ou publier une offre ; un durcissement ultérieur peut filtrer les destinations via proxy HTTP/egress.
- **Même volume `/data/missions`** : les fichiers écrits par la mission dans `/data/missions/<goal_id>` sont partagés entre `jarvis-mission` et `mission-sandbox`, mais isolés du code source `/app` et des secrets `/run/credentials`.
