# Construire le binaire JARVIS 2.0 (Windows)

Ce document décrit la préparation et la construction de l'exécutable Windows avec
PyInstaller. Il complète `INSTALL.md` (installation) et `CONTRIBUTING.md` (développement).

Deux specs sont disponibles :

| Spec | Sortie | Usage |
|---|---|---|
| `packaging/jarvis_core.spec` | `dist/JARVIS/` (dossier + `jarvis.exe`) | livraison officielle, utilisée par `scripts/build_windows.ps1` et la CI |
| `jarvis.spec` (racine) | `dist/jarvis.exe` (fichier unique) | test rapide / clé USB |

Les deux partagent la même logique (`packaging/spec_common.py`) : imports cachés, `datas`
(`web/dist`, `config/`, `.env.example`) et binaires natifs Rust optionnels.

---

## 1. Prérequis

PyInstaller ne produit **pas** d'exécutable Windows depuis Linux : la construction doit se
faire sur Windows 10/11 (ou sur un runner `windows-latest` GitHub Actions).

### Python 3.12 (64 bits)

- Installateur : <https://www.python.org/downloads/windows/> — cocher
  « Add python.exe to PATH ».
- Vérification : `python --version` doit afficher `Python 3.12.x`.
- Le build installe les paquets du workspace en mode éditable et PyInstaller :

```powershell
python -m pip install --upgrade pip
python -m pip install -e packages\shared -e packages\core -e packages\desktop pyinstaller
```

`uv` fonctionne aussi (`uv sync --python 3.12`), mais `scripts/build_windows.ps1` utilise
`.venv\Scripts\python.exe` s'il existe, sinon le `python` du `PATH`.

### Node.js 22 LTS (frontend)

- `winget install OpenJS.NodeJS.LTS` ou <https://nodejs.org/>.
- Le dépôt utilise **npm** (`web/package-lock.json` est versionné et `npm ci` est utilisé
  par le script et la CI). `pnpm` n'est pas supporté par le lockfile actuel : ne pas
  l'utiliser pour produire `web/dist`.

```powershell
cd web
npm ci
npm run build      # tsc -b && vite build -> web/dist/
```

`web/dist/index.html` doit exister avant l'empaquetage : le script s'arrête sinon.

### MSVC Build Tools (chaîne C/C++)

Requis pour les roues natives (numpy, opencv, sounddevice, onnxruntime…) qui n'ont pas
toujours de wheel, et pour compiler le module Rust.

```powershell
winget install Microsoft.VisualStudio.2022.BuildTools --override "--wait --passive --add Microsoft.VisualStudio.Workload.VCTools --includeRecommended"
```

Vérification dans un terminal **nouveau** :

```powershell
where cl        # doit trouver cl.exe
```

Sans `cl.exe`, `pip install` échoue sur les paquets compilés et `cargo build` échoue avec
`linker link.exe not found`.

### Rust stable (module `src-rust/`)

- <https://rustup.rs/> puis `rustup default stable` et `rustup target add x86_64-pc-windows-msvc`.
- Vérification : `cargo --version` et `cargo build --release --manifest-path src-rust\Cargo.toml --target x86_64-pc-windows-msvc`.

Le crate `jarvis_rust_core` est configuré en `crate-type = ["cdylib", "rlib"]` et produit
`jarvis_rust_core.dll` sous Windows. `scripts/build_windows.ps1` le compile automatiquement
avant l'étape PyInstaller (si `cargo` est disponible) et `packaging/spec_common.py` l'embarque
dans le bundle ; `jarvis_core.resources.resolve_rust_binary()` le résout à l'exécution via
`sys._MEIPASS` (mode gelé) ou `src-rust/target/` (mode dev).

### Optionnel

- `upx` : désactivé dans les specs (faux positifs antivirus).
- Chrome ou Edge : `packaging/launcher.py` ouvre l'interface en mode application ; à défaut
  il retombe sur le navigateur par défaut.

---

## 2. Construire

Depuis la racine du dépôt, dans PowerShell :

```powershell
powershell -ExecutionPolicy Bypass -File scripts\build_windows.ps1
```

Le script enchaîne 6 étapes :

1. dépendances Python + PyInstaller (`pip install -e packages\... pyinstaller`) ;
2. `npm ci && npm run build` dans `web/` ;
3. `cargo build --release --manifest-path src-rust\Cargo.toml --target x86_64-pc-windows-msvc` ;
4. `python -m PyInstaller packaging\jarvis_core.spec --noconfirm --clean` ;
5. assemblage de `dist\JARVIS\` : copie de `config\`, `web\dist\`, `.env.example`, `jarvis_rust_core.dll`, icônes,
   README et génération de `JARVIS-debug.cmd` (lancement avec console visible) ;
6. archive `dist\JARVIS-windows-x64.zip`.

Options :

| Option | Effet |
|---|---|
| `-SkipInstall` | ne réinstalle pas les dépendances Python (CI, venv déjà prêt) |
| `-SkipFrontend` | réutilise `web\dist\` existant |
| `-SkipRust` | ignore la compilation Cargo du module Rust |
| `-RustTarget <triple>` | cible Cargo (par défaut `x86_64-pc-windows-msvc`) |
| `-NoZip` | ne crée pas l'archive ZIP |

Sortie attendue :

```
dist\JARVIS\jarvis.exe        binaire fenêtré (aucune console)
dist\JARVIS\config\           modèles, MCP, persona
dist\JARVIS\web\dist\         interface compilée
dist\JARVIS\.env.example      modèle de configuration
dist\JARVIS\JARVIS-debug.cmd  lancement console (diagnostic)
dist\JARVIS-windows-x64.zip
```

Variante fichier unique (test rapide, ressources extraites dans `sys._MEIPASS`) :

```powershell
python -m PyInstaller jarvis.spec --noconfirm --clean
# -> dist\jarvis.exe
```

---

## 3. Résolution des chemins à l'exécution

- La résolution est centralisée dans `jarvis_core.resources` (`resolve_base_root`,
  `resolve_bundled_root`, `resolve_web_dist`, `resolve_config_dir`, `resolve_rust_binary`) et
  utilisée par `jarvis_core.api.server`, `jarvis_core.cli`, `jarvis_core.doctor` et
  `packaging/launcher.py`.
- `packaging/launcher.py` calcule la racine applicative (`JARVIS_APP_ROOT`, sinon le dossier
  de l'exe), crée `.env` avec un `JARVIS_API_TOKEN` aléatoire, démarre uvicorn sur
  `127.0.0.1:8765` (ou un port libre), attend `/api/health` puis ouvre l'interface.
- Chaque ressource est résolue avec priorité au dossier de l'exe (`config/`, `web/dist/` —
  modifiables sans rebuild), puis repli sur `sys._MEIPASS` quand `getattr(sys, 'frozen', False)`
  est actif (et vice-versa pour le binaire Rust `jarvis_rust_core.dll` extrait dans `_MEIPASS`).
- En développement et en Docker, `getattr(sys, 'frozen', False)` vaut `False` et les chemins
  relatifs du dépôt sont utilisés sans changement.
- Surcharges utiles : `JARVIS_APP_ROOT`, `JARVIS_RESOURCE_ROOT`, `JARVIS_CONFIG_DIR`,
  `JARVIS_WEB_DIST`, `JARVIS_RUST_LIB`, `JARVIS_DATA_DIR`, `JARVIS_ENV_PATH`, `JARVIS_PORT`.

---

## 4. Vérifier le binaire

```powershell
$env:JARVIS_ALLOW_INSECURE = "1"
$env:JARVIS_DATA_DIR = "$env:TEMP\jarvis-check"
Start-Process dist\JARVIS\jarvis.exe
Invoke-WebRequest http://127.0.0.1:8765/api/health -UseBasicParsing   # 200 attendu
```

En cas d'échec silencieux (aucune fenêtre), lancer `dist\JARVIS\JARVIS-debug.cmd` et
consulter `dist\JARVIS\jarvis.log` puis `jarvis-startup.log`.

---

## 5. Dépannage

| Symptôme | Cause probable | Correction |
|---|---|---|
| `web\dist\index.html absent` | frontend non compilé | `cd web && npm ci && npm run build` |
| `ModuleNotFoundError` au lancement de l'exe | import dynamique manquant | l'ajouter à `EXPLICIT_HIDDENIMPORTS` dans `packaging/spec_common.py` |
| Interface blanche / 404 sur `/` | `web/dist` absent du bundle | vérifier `datas` (`collect_datas`) et relancer le build |
| `config\models.yaml` ignoré | `JARVIS_CONFIG_DIR` pointe ailleurs | laisser la variable vide ou pointer un dossier existant |
| `linker link.exe not found` | MSVC Build Tools absents | installer la charge de travail « C++ Build Tools » |
| `npm ci` échoue (lockfile) | version npm/Node trop ancienne | Node 22 LTS |
| exe bloqué par l'antivirus | binaire non signé + UPX | UPX est désactivé ; signer le binaire si diffusion large |

---

## 6. CI

- `.github/workflows/release-windows.yml` : sur tag `v*` ou lancement manuel, construit
  l'archive sur `windows-latest`, vérifie que `jarvis.exe` répond sur `/api/health`, publie
  `JARVIS-windows-x64.zip` + `SHA256SUMS.txt` et l'attache à la release.
- `.github/workflows/ci.yml` : lint, typage, tests backend, build frontend, Docker et audit
  de sécurité sur chaque push.

```bash
git tag v2.0.3 && git push origin v2.0.3
```
