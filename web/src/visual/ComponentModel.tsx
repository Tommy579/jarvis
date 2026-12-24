import { useEffect, useMemo, useState, type ReactNode } from "react";
import * as THREE from "three";
import { GLTFLoader } from "three/examples/jsm/loaders/GLTFLoader.js";
import { modelUrl } from "./componentModels";

const cache = new Map<string, Promise<THREE.Group>>();

function loadModel(model: string): Promise<THREE.Group> {
  let pending = cache.get(model);
  if (!pending) {
    pending = new GLTFLoader().loadAsync(modelUrl(model)).then((gltf) => gltf.scene);
    // Un echec reseau ne doit pas condamner le modele jusqu'au rechargement.
    pending.catch(() => cache.delete(model));
    cache.set(model, pending);
  }
  return pending;
}

/** Modele 3D du catalogue ; `fallback` reste affiche si le fichier manque. */
export function ComponentModel({
  model,
  tint,
  powered,
  fallback,
}: {
  model: string;
  tint: string;
  powered: boolean;
  fallback: ReactNode;
}) {
  const [source, setSource] = useState<THREE.Group | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let alive = true;
    setSource(null);
    setFailed(false);
    loadModel(model).then(
      (scene) => alive && setSource(scene),
      () => alive && setFailed(true)
    );
    return () => {
      alive = false;
    };
  }, [model]);

  // Geometrie partagee entre instances ; seul le materiau « tint » (LED) est propre a chacune.
  const { object, tinted } = useMemo(() => {
    const clone = source?.clone(true) ?? null;
    const own: THREE.MeshStandardMaterial[] = [];
    clone?.traverse((node) => {
      if (!(node instanceof THREE.Mesh)) return;
      node.castShadow = true;
      node.receiveShadow = true;
      const material = node.material as THREE.MeshStandardMaterial;
      if (material.name.startsWith("tint")) {
        const copy = material.clone();
        node.material = copy;
        own.push(copy);
      }
    });
    return { object: clone, tinted: own };
  }, [source]);

  useEffect(() => () => tinted.forEach((m) => m.dispose()), [tinted]);
  useEffect(() => {
    for (const material of tinted) {
      material.color.set(tint);
      material.emissive.set(tint);
      material.emissiveIntensity = powered ? 1.5 : 0.08;
    }
  }, [tinted, tint, powered]);

  if (failed) return <>{fallback}</>;
  return object ? <primitive object={object} dispose={null} /> : null;
}
