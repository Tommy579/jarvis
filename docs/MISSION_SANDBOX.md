# Sandbox de mission autonome (`docker-compose.mission.yml`)

Ce profil isole JARVIS lorsqu'une mission financière (`earn`) utilise `--allow-shell` (`write_file` / `run_command` auto-approuvés).

## Lancement

1. Créez un dossier local `./secrets/` (hors image Docker et hors workdir de mission) contenant les fichiers `JARVIS_API_TOKEN`, `OPENROUTER_API_KEY` et `GEMINI_API_KEY`.
2. Démarrez le conteneur isolé :

```bash
docker compose -f docker-compose.mission.yml up -d --build
```

3. Lancez la mission côté humain :

```bash
jarvis mission earn --allow-shell --max-spend-eur 0 --stop-loss-usd 15
```

## Ce qui est protégé

- **Workdir isolé** : pour une mission `kind == "earn"`, `default_workdir()` pointe vers `<JARVIS_DATA_DIR>/missions/<goal_id>/`. `write_file`, `edit_file` et `run_command(cwd=...)` refusent toute cible hors de ce dossier : le code source de Jarvis n'est plus modifiable par la mission.
- **Image et système en lecture seule** : `read_only: true`, `cap_drop: ALL`, `no-new-privileges:true`, limites CPU/RAM/PIDs (`2.0` CPUs, `2g`, `256` PIDs), `tmpfs` dédiés pour `/tmp` et `/data/missions`.
- **Pas de `env_file: .env`** : `.dockerignore` exclut `.env*` et `*.db` de l'image ; les secrets sont montés via Docker `secrets:` dans `CREDENTIALS_DIRECTORY` (`/run/credentials/jarvis-core.service`).
- **Filtrage `run_command` (meilleur effort)** : bloque les commandes visant `.env*`, `/proc/*/environ`, `CREDENTIALS_DIRECTORY`, les dossiers privés Jarvis (`JARVIS_DATA_DIR`, `~/.local/share/jarvis`, `jarvis.db`), et les appels vers l'API locale (`127.0.0.1:8765` / `localhost:8765`) en contexte de mission.
- **Garde `--allow-shell`** : `write_file` et `run_command` sont retirés de `DEFAULT_EARN_AUTO_APPROVE_TOOLS` et refusés (HTTP 409) si `JARVIS_SANDBOXED=1` n'est pas actif.

## Risques résiduels (honnêteté)

- **Contournement de motifs shell** : le blocage par expressions régulières dans `run_command` reste une défense en profondeur meilleur effort ; une commande obfusquée (ex. `base64 < .e""nv` ou variables construites dynamiquement en Python) n'est pas interceptée par les regex.
- **Même UID dans le conteneur** : `run_command` s'exécute sous le même `uid` que `jarvis-core`. Si `JARVIS_API_TOKEN` ou une clé reste dans l'environnement du processus core (ou si un fichier de `CREDENTIALS_DIRECTORY` est lisible par cet `uid`), un sous-processus Python/shell arbitraire peut contourner les regex.
- **Pistes ultérieures** : exécuter `run_command` sous un `uid` distinct sans accès à `CREDENTIALS_DIRECTORY`, ou déporter `run_command` dans un conteneur frère dédié sans réseau interne ni secrets.
