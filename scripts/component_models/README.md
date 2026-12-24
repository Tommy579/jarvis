# Fabrication des modèles de composants

Régénère `web/public/models` et `web/src/visual/componentCatalog.json`. Inutile pour lancer Jarvis.

Prérequis : Blender 5, Node, et dans ce dossier
`npm i occt-import-js @gltf-transform/core @gltf-transform/functions @gltf-transform/extensions meshoptimizer sharp`.

1. Télécharger chaque ligne de `sources.txt` dans `work/step/<nom>.step`
   (`K` : dépôt KiCad kicad-packages3D, `A` : dépôt adafruit/Adafruit_CAD_Parts).
2. `node convert.mjs <nom>` pour chacun : STEP vers `work/glb`.
3. `THUMB=1 blender -b --factory-startup -P build.py -- [noms]` : assemble les modèles, relève la
   position des ports et rend les vignettes dans `work/raw`.
4. `node optimize.mjs work/raw ../../web/public/models ../../web/src/visual/componentCatalog.json`

Pour ajouter un composant : une fonction dans `build.py` (cotes en mm, `pt(...)` pour chaque port),
puis un motif dans `packages/core/jarvis_core/tools/component_catalog.py`.
