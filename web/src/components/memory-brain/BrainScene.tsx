import { useEffect, useMemo, useRef, type RefObject } from "react";
import { Canvas, useFrame, useThree, type ThreeEvent } from "@react-three/fiber";
import * as THREE from "three";
import type { ResolvedScheme } from "../../lib/colorScheme";
import {
  brainGyriFactor,
  brainNormal,
  fractalRevealFactor,
  nodeRadius,
  sampleBrainShell,
  type FractalNodeMeta,
  type FractalSpore,
  type Vec3,
} from "../../lib/brainLayout";
import type { MemoryGraph, MemoryGraphNode } from "../../types/generated";
import { Icon } from "../Icon";
import { scenePalette, typeColor } from "./brainPalette";
import {
  brainEdgeFragmentShader,
  brainEdgeVertexShader,
  brainGlowFragmentShader,
  brainGlowVertexShader,
  brainOrbFragmentShader,
  brainOrbVertexShader,
  brainShellFragmentShader,
  brainShellVertexShader,
} from "./brainShaders";

export interface BrainSceneProps {
  graph: MemoryGraph;
  positions: Map<string, Vec3>;
  hierarchy: Map<string, FractalNodeMeta>;
  spores: FractalSpore[];
  scheme: ResolvedScheme;
  visibleIds: Set<string>;
  selectedId: string | null;
  hoveredId: string | null;
  /** Fiches mises en avant par la recherche (null : pas de recherche). */
  matchIds: Set<string> | null;
  neighborIds: Set<string>;
  labelIds: string[];
  labelLayer: RefObject<HTMLDivElement | null>;
  reducedMotion: boolean;
  onSelect: (id: string | null) => void;
  onHover: (id: string | null) => void;
}

interface Controls {
  rotY: number;
  rotX: number;
  targetY: number;
  targetX: number;
  distance: number;
  targetDistance: number;
  /** Decalage de la cible de la camera (deplacement lateral), en unites monde. */
  panX: number;
  panY: number;
  targetPanX: number;
  targetPanY: number;
  dragging: boolean;
  /** Glisser deplace la vue au lieu de la faire tourner (clic droit, Maj ou deux doigts). */
  panning: boolean;
  moved: boolean;
  pointerInside: boolean;
  lastX: number;
  lastY: number;
  downX: number;
  downY: number;
}

interface NodeRuntimeState {
  reveal: number;
  pos: Vec3;
  /** Rayon affiche (unites monde), pour poser l'etiquette juste au-dessus de la sphere. */
  radius: number;
}

const MIN_DIST = 0.4;
const MAX_DIST = 4.6;
const HOME_DIST = 3.0;
const FOV = 42;
const TAN_HALF_FOV = Math.tan(((FOV / 2) * Math.PI) / 180);

/** Plus on est pres, plus on peut s'eloigner du centre du cerveau. */
function panLimit(distance: number): number {
  return 1.15 * Math.max(0.12, Math.min(1, (3.4 - distance) / 1.9));
}

function clampPan(c: Controls) {
  const lim = panLimit(c.targetDistance);
  c.targetPanX = Math.max(-lim, Math.min(lim, c.targetPanX));
  c.targetPanY = Math.max(-lim, Math.min(lim, c.targetPanY));
}

/**
 * Zoome en gardant fixe le point sous le curseur (ndc en [-1, 1]).
 * La camera regarde toujours droit vers -z : le point vise sur le plan cible est
 * pan + ndc * demi-hauteur visible, et il doit rester sous le curseur apres zoom.
 */
function zoomAt(c: Controls, factor: number, ndcX: number, ndcY: number, aspect: number) {
  const d = c.targetDistance;
  const next = Math.max(MIN_DIST, Math.min(MAX_DIST, d * factor));
  const k = next / d;
  const halfH = d * TAN_HALF_FOV;
  const px = c.targetPanX + ndcX * halfH * aspect;
  const py = c.targetPanY + ndcY * halfH;
  c.targetPanX = px + (c.targetPanX - px) * k;
  c.targetPanY = py + (c.targetPanY - py) * k;
  c.targetDistance = next;
  clampPan(c);
}

function effectiveDepthOf(
  id: string,
  hierarchy: Map<string, FractalNodeMeta>,
  visibleIds: Set<string>,
): 0 | 1 | 2 {
  const meta = hierarchy.get(id);
  if (!meta || meta.parentId === null || !visibleIds.has(meta.parentId)) return 0;
  return meta.depth;
}

function nearestAngle(current: number, target: number): number {
  const twoPi = Math.PI * 2;
  return target + Math.round((current - target) / twoPi) * twoPi;
}

function damp(current: number, target: number, rate: number, dt: number): number {
  return current + (target - current) * (1 - Math.exp(-rate * dt));
}

const SHELL_POINTS = 9600;

function Shell({ scheme, reducedMotion }: { scheme: ResolvedScheme; reducedMotion: boolean }) {
  const palette = scenePalette(scheme);
  const { gl } = useThree();
  const geometry = useMemo(() => {
    const positions = sampleBrainShell(SHELL_POINTS);
    const count = positions.length / 3;
    const normals = new Float32Array(positions.length);
    const gyri = new Float32Array(count);
    const seeds = new Float32Array(count);
    for (let i = 0; i < count; i++) {
      const p: Vec3 = [positions[i * 3], positions[i * 3 + 1], positions[i * 3 + 2]];
      const n = brainNormal(p);
      normals[i * 3] = n[0];
      normals[i * 3 + 1] = n[1];
      normals[i * 3 + 2] = n[2];
      gyri[i] = brainGyriFactor(p);
      // Graine deterministe sans allocation pour le scintillement lent.
      seeds[i] = (((i * 2654435761) >>> 0) % 10000) / 10000;
    }
    const g = new THREE.BufferGeometry();
    g.setAttribute("position", new THREE.BufferAttribute(positions, 3));
    g.setAttribute("aNormal", new THREE.BufferAttribute(normals, 3));
    g.setAttribute("aGyri", new THREE.BufferAttribute(gyri, 1));
    g.setAttribute("aSeed", new THREE.BufferAttribute(seeds, 1));
    return g;
  }, []);

  const material = useMemo(
    () =>
      new THREE.ShaderMaterial({
        vertexShader: brainShellVertexShader,
        fragmentShader: brainShellFragmentShader,
        transparent: true,
        depthWrite: false,
        blending: THREE.NormalBlending,
        uniforms: {
          uTime: { value: 0 },
          uPointScale: { value: palette.shellPointScale },
          uPixelRatio: { value: gl.getPixelRatio() },
          uReducedMotion: { value: reducedMotion ? 1 : 0 },
          uColorSulcus: { value: new THREE.Color(palette.shellSulcus) },
          uColorGyrus: { value: new THREE.Color(palette.shell) },
          uOpacity: { value: reducedMotion ? palette.shellOpacity : 0 },
        },
      }),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [],
  );

  useEffect(() => {
    material.uniforms.uColorSulcus.value.set(palette.shellSulcus);
    material.uniforms.uColorGyrus.value.set(palette.shell);
    material.uniforms.uPointScale.value = palette.shellPointScale;
    material.uniforms.uReducedMotion.value = reducedMotion ? 1 : 0;
  }, [material, palette, reducedMotion]);

  useEffect(
    () => () => {
      geometry.dispose();
      material.dispose();
    },
    [geometry, material],
  );

  useFrame((state, dt) => {
    material.uniforms.uTime.value = state.clock.elapsedTime;
    material.uniforms.uPixelRatio.value = gl.getPixelRatio();
    material.uniforms.uOpacity.value = reducedMotion
      ? palette.shellOpacity
      : damp(material.uniforms.uOpacity.value, palette.shellOpacity, 1.8, dt);
  });

  return <points geometry={geometry} material={material} renderOrder={-1} raycast={() => null} />;
}

const EDGE_CURVE_SEGMENTS = 20;
const BRAIN_CENTER = new THREE.Vector3(0, 0.05, 0);
const EDGE_BOW = 0.22;

/** Milieu de la courbe d'un lien (meme arc que le trace dans `Edges`). */
function edgeMidpoint(a: Vec3, b: Vec3, out: THREE.Vector3): THREE.Vector3 {
  const mx = (a[0] + b[0]) / 2;
  const my = (a[1] + b[1]) / 2;
  const mz = (a[2] + b[2]) / 2;
  let ox = mx - BRAIN_CENTER.x;
  let oy = my - BRAIN_CENTER.y;
  let oz = mz - BRAIN_CENTER.z;
  const len = Math.hypot(ox, oy, oz);
  if (len < 1e-2) {
    ox = 0;
    oy = 1;
    oz = 0;
  } else {
    ox /= len;
    oy /= len;
    oz /= len;
  }
  // Point t = 0.5 d'une Bezier quadratique : 0.25 a + 0.5 c + 0.25 b = milieu + c/2 decale.
  const bow = Math.hypot(a[0] - b[0], a[1] - b[1], a[2] - b[2]) * EDGE_BOW * 0.5;
  return out.set(mx + ox * bow, my + oy * bow, mz + oz * bow);
}

// Les relations sont stockees sans accents (snake_case) : on les rend lisibles.
const RELATION_WORDS: Record<string, string> = {
  connait: "connaît",
  frequente: "fréquente",
  etudie: "étudie",
  pere: "père",
  enfant: "enfant",
  reside: "réside",
  cree: "crée",
  developpe: "développe",
  possede: "possède",
  apprecie: "apprécie",
  meme: "même",
  age: "âge",
  inspire: "inspiré",
  rattache: "rattaché",
  gere: "gère",
  reunit: "réunit",
  petit: "petit",
};

export function relationLabel(relation: string): string {
  return relation
    .split("_")
    .filter(Boolean)
    .map((w, i, all) => (w === "a" && i === all.length - 1 ? "à" : (RELATION_WORDS[w] ?? w)))
    .join(" ");
}

function Edges({
  graph,
  positions,
  hierarchy,
  visibleIds,
  selectedId,
  hoveredId,
  scheme,
  reducedMotion,
}: Pick<
  BrainSceneProps,
  "graph" | "positions" | "hierarchy" | "visibleIds" | "selectedId" | "hoveredId" | "scheme" | "reducedMotion"
>) {
  const palette = scenePalette(scheme);
  const nodeTypeById = useMemo(() => {
    const m = new Map<string, string>();
    for (const n of graph.nodes) m.set(n.id, n.type);
    return m;
  }, [graph.nodes]);

  const focusId = selectedId ?? hoveredId;

  const geometry = useMemo(() => {
    const validEdges: Array<{ a: Vec3; b: Vec3; typeA: string; typeB: string; active: number }> = [];
    for (const e of graph.edges) {
      if (!visibleIds.has(e.source) || !visibleIds.has(e.target)) continue;
      // Presque tout est relie a « Toi » : ces liens ne s'affichent qu'autour de la fiche en focus.
      const touchesSelf = nodeTypeById.get(e.source) === "soi" || nodeTypeById.get(e.target) === "soi";
      if (touchesSelf && e.source !== focusId && e.target !== focusId) continue;
      if (
        effectiveDepthOf(e.source, hierarchy, visibleIds) !== 0 ||
        effectiveDepthOf(e.target, hierarchy, visibleIds) !== 0
      ) {
        continue;
      }
      const a = positions.get(e.source);
      const b = positions.get(e.target);
      if (!a || !b) continue;
      const active = focusId !== null && (e.source === focusId || e.target === focusId) ? 1 : 0;
      validEdges.push({
        a,
        b,
        typeA: nodeTypeById.get(e.source) ?? "sujet",
        typeB: nodeTypeById.get(e.target) ?? "sujet",
        active,
      });
    }

    const totalVerts = validEdges.length * EDGE_CURVE_SEGMENTS * 2;
    const pos = new Float32Array(totalVerts * 3);
    const prog = new Float32Array(totalVerts);
    const act = new Float32Array(totalVerts);
    const col = new Float32Array(totalVerts * 3);

    const vA = new THREE.Vector3();
    const vB = new THREE.Vector3();
    const mid = new THREE.Vector3();
    const outDir = new THREE.Vector3();
    const ctrl = new THREE.Vector3();
    const p0 = new THREE.Vector3();
    const p1 = new THREE.Vector3();
    const cA = new THREE.Color();
    const cB = new THREE.Color();
    const cMix = new THREE.Color();

    let ptr = 0;
    for (const edge of validEdges) {
      vA.set(edge.a[0], edge.a[1], edge.a[2]);
      vB.set(edge.b[0], edge.b[1], edge.b[2]);
      mid.copy(vA).add(vB).multiplyScalar(0.5);
      outDir.copy(mid).sub(BRAIN_CENTER);
      if (outDir.lengthSq() < 1e-4) outDir.set(0, 1, 0);
      outDir.normalize();
      ctrl.copy(mid).addScaledVector(outDir, vA.distanceTo(vB) * EDGE_BOW);

      const curve = new THREE.QuadraticBezierCurve3(vA, ctrl, vB);
      cA.set(typeColor(edge.typeA, scheme));
      cB.set(typeColor(edge.typeB, scheme));

      for (let i = 0; i < EDGE_CURVE_SEGMENTS; i++) {
        const t0 = i / EDGE_CURVE_SEGMENTS;
        const t1 = (i + 1) / EDGE_CURVE_SEGMENTS;
        curve.getPoint(t0, p0);
        curve.getPoint(t1, p1);

        pos[ptr * 3] = p0.x;
        pos[ptr * 3 + 1] = p0.y;
        pos[ptr * 3 + 2] = p0.z;
        prog[ptr] = t0;
        act[ptr] = edge.active;
        cMix.copy(cA).lerp(cB, t0);
        col[ptr * 3] = cMix.r;
        col[ptr * 3 + 1] = cMix.g;
        col[ptr * 3 + 2] = cMix.b;
        ptr++;

        pos[ptr * 3] = p1.x;
        pos[ptr * 3 + 1] = p1.y;
        pos[ptr * 3 + 2] = p1.z;
        prog[ptr] = t1;
        act[ptr] = edge.active;
        cMix.copy(cA).lerp(cB, t1);
        col[ptr * 3] = cMix.r;
        col[ptr * 3 + 1] = cMix.g;
        col[ptr * 3 + 2] = cMix.b;
        ptr++;
      }
    }

    const g = new THREE.BufferGeometry();
    g.setAttribute("position", new THREE.BufferAttribute(pos, 3));
    g.setAttribute("aProgress", new THREE.BufferAttribute(prog, 1));
    g.setAttribute("aActive", new THREE.BufferAttribute(act, 1));
    g.setAttribute("aColor", new THREE.BufferAttribute(col, 3));
    return g;
  }, [graph.edges, positions, hierarchy, visibleIds, focusId, nodeTypeById, scheme]);

  const material = useMemo(
    () =>
      new THREE.ShaderMaterial({
        vertexShader: brainEdgeVertexShader,
        fragmentShader: brainEdgeFragmentShader,
        transparent: true,
        depthWrite: false,
        uniforms: {
          uTime: { value: 0 },
          uBaseOpacity: { value: palette.edgeBaseOpacity },
          uActiveOpacity: { value: palette.edgeActiveOpacity },
          uPulseSpeed: { value: 0.55 },
          uPulseStrength: { value: palette.edgePulseStrength },
          uReducedMotion: { value: reducedMotion ? 1 : 0 },
        },
      }),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [],
  );

  useEffect(() => {
    material.blending = palette.isDark ? THREE.AdditiveBlending : THREE.NormalBlending;
    material.uniforms.uBaseOpacity.value = focusId ? palette.edgeDimOpacity : palette.edgeBaseOpacity;
    material.uniforms.uActiveOpacity.value = palette.edgeActiveOpacity;
    material.uniforms.uPulseStrength.value = palette.edgePulseStrength;
    material.uniforms.uReducedMotion.value = reducedMotion ? 1 : 0;
    material.needsUpdate = true;
  }, [material, palette, focusId, reducedMotion]);

  useEffect(
    () => () => {
      geometry.dispose();
      material.dispose();
    },
    [geometry, material],
  );

  useFrame((state) => {
    material.uniforms.uTime.value = state.clock.elapsedTime;
  });

  return <lineSegments geometry={geometry} material={material} raycast={() => null} />;
}

interface BranchSegment {
  a: string;
  b: string;
}

function buildBranchGeometry(count: number): THREE.BufferGeometry {
  const g = new THREE.BufferGeometry();
  const attr = new THREE.BufferAttribute(new Float32Array(count * 6), 3);
  attr.setUsage(THREE.DynamicDrawUsage);
  g.setAttribute("position", attr);
  return g;
}

function writeBranchPositions(
  geometry: THREE.BufferGeometry,
  segments: BranchSegment[],
  positions: Map<string, Vec3>,
  runtimeState: RefObject<Map<string, NodeRuntimeState>>,
) {
  const attr = geometry.getAttribute("position") as THREE.BufferAttribute | undefined;
  if (!attr) return;
  const arr = attr.array as Float32Array;
  const stateMap = runtimeState.current;
  for (let i = 0; i < segments.length; i++) {
    const { a, b } = segments[i];
    const sa = stateMap.get(a);
    const sb = stateMap.get(b);
    const pa = sa?.pos ?? positions.get(a);
    const pb = sb?.pos ?? positions.get(b);
    const ra = sa?.reveal ?? 1;
    const rb = sb?.reveal ?? 1;
    const base = i * 6;
    if (!pa || !pb || Math.min(ra, rb) < 0.01) {
      const anchor = pa ?? pb;
      if (anchor) {
        arr[base] = anchor[0];
        arr[base + 1] = anchor[1];
        arr[base + 2] = anchor[2];
        arr[base + 3] = anchor[0];
        arr[base + 4] = anchor[1];
        arr[base + 5] = anchor[2];
      }
      continue;
    }
    arr[base] = pa[0];
    arr[base + 1] = pa[1];
    arr[base + 2] = pa[2];
    arr[base + 3] = pb[0];
    arr[base + 4] = pb[1];
    arr[base + 5] = pb[2];
  }
  attr.needsUpdate = true;
}

function FractalBranches({
  graph,
  positions,
  hierarchy,
  visibleIds,
  selectedId,
  scheme,
  runtimeState,
}: Pick<
  BrainSceneProps,
  "graph" | "positions" | "hierarchy" | "visibleIds" | "selectedId" | "scheme"
> & {
  runtimeState: RefObject<Map<string, NodeRuntimeState>>;
}) {
  const palette = scenePalette(scheme);
  const { idleSegments, activeSegments } = useMemo(() => {
    const seen = new Set<string>();
    const idle: BranchSegment[] = [];
    const active: BranchSegment[] = [];
    const pushPair = (a: string, b: string) => {
      if (a === b || !positions.has(a) || !positions.has(b)) return;
      const key = a < b ? `${a}|${b}` : `${b}|${a}`;
      if (seen.has(key)) return;
      seen.add(key);
      const incident = selectedId !== null && (a === selectedId || b === selectedId);
      (incident ? active : idle).push({ a, b });
    };

    for (const e of graph.edges) {
      if (!visibleIds.has(e.source) || !visibleIds.has(e.target)) continue;
      if (
        effectiveDepthOf(e.source, hierarchy, visibleIds) === 0 &&
        effectiveDepthOf(e.target, hierarchy, visibleIds) === 0
      ) {
        continue;
      }
      pushPair(e.source, e.target);
    }

    for (const id of visibleIds) {
      const meta = hierarchy.get(id);
      if (!meta || !meta.parentId || !visibleIds.has(meta.parentId)) continue;
      if (effectiveDepthOf(id, hierarchy, visibleIds) === 0) continue;
      pushPair(meta.parentId, id);
    }

    return { idleSegments: idle, activeSegments: active };
  }, [graph.edges, positions, hierarchy, visibleIds, selectedId]);

  const idleGeo = useMemo(() => buildBranchGeometry(idleSegments.length), [idleSegments]);
  const activeGeo = useMemo(() => buildBranchGeometry(activeSegments.length), [activeSegments]);

  useEffect(
    () => () => {
      idleGeo.dispose();
      activeGeo.dispose();
    },
    [idleGeo, activeGeo],
  );

  useFrame(() => {
    if (idleSegments.length > 0) writeBranchPositions(idleGeo, idleSegments, positions, runtimeState);
    if (activeSegments.length > 0) {
      writeBranchPositions(activeGeo, activeSegments, positions, runtimeState);
    }
  });

  if (idleSegments.length === 0 && activeSegments.length === 0) return null;

  return (
    <>
      {idleSegments.length > 0 && (
        <lineSegments geometry={idleGeo} frustumCulled={false} raycast={() => null}>
          <lineBasicMaterial
            color={palette.branchEdge}
            transparent
            opacity={selectedId ? 0.16 : 0.34}
            depthWrite={false}
          />
        </lineSegments>
      )}
      {activeSegments.length > 0 && (
        <lineSegments geometry={activeGeo} frustumCulled={false} raycast={() => null}>
          <lineBasicMaterial color={palette.branchActive} transparent opacity={0.85} depthWrite={false} />
        </lineSegments>
      )}
    </>
  );
}

const SPHERE = new THREE.SphereGeometry(1, 32, 22);
const HITBOX = new THREE.SphereGeometry(1, 10, 8);
const SPORE_SPHERE = new THREE.SphereGeometry(1, 10, 8);
const GLOW_QUAD = new THREE.PlaneGeometry(2, 2);

function NodeMesh({
  node,
  position,
  parentPosition,
  meta,
  effectiveDepth,
  scheme,
  state,
  selectedId,
  reducedMotion,
  root,
  controls,
  runtimeState,
  onSelect,
  onHover,
}: {
  node: MemoryGraphNode;
  position: Vec3;
  parentPosition: Vec3 | undefined;
  meta: FractalNodeMeta | undefined;
  effectiveDepth: 0 | 1 | 2;
  scheme: ResolvedScheme;
  state: "selected" | "hovered" | "lit" | "normal" | "dim";
  selectedId: string | null;
  reducedMotion: boolean;
  root: RefObject<THREE.Group | null>;
  controls: RefObject<Controls>;
  runtimeState: RefObject<Map<string, NodeRuntimeState>>;
  onSelect: (id: string | null) => void;
  onHover: (id: string | null) => void;
}) {
  const group = useRef<THREE.Group>(null);
  const hitbox = useRef<THREE.Mesh>(null);
  const mesh = useRef<THREE.Mesh>(null);
  const glow = useRef<THREE.Mesh>(null);
  const tmpVec = useMemo(() => new THREE.Vector3(), []);
  const { camera } = useThree();

  const radius = nodeRadius(node, effectiveDepth);
  const color = typeColor(node.type, scheme);
  const palette = scenePalette(scheme);
  const targetScale =
    radius * (state === "selected" ? 1.5 : state === "hovered" ? 1.28 : state === "dim" ? 0.82 : 1);
  const targetOpacity = state === "dim" ? 0.24 : 1;
  const targetIntensity =
    state === "selected" ? 1.45 : state === "hovered" ? 1.25 : state === "lit" ? 1.12 : state === "dim" ? 0.75 : 0.95;
  const targetGlowOpacity =
    state === "selected"
      ? 0.62
      : state === "hovered"
        ? 0.36
        : state === "lit"
          ? 0.22
          : state === "dim"
            ? 0
            : node.type === "soi"
              ? 0.26
              : 0.08;
  const pulseAmp = state === "selected" || node.type === "soi" ? 0.08 : 0;
  const parentSelected = Boolean(meta?.parentId && selectedId === meta.parentId);
  const forcedVisible =
    state === "selected" || state === "hovered" || state === "lit" || parentSelected;

  const revealRef = useRef(effectiveDepth === 0 || forcedVisible ? 1 : 0);
  const scaleRef = useRef(targetScale);

  const orbMaterial = useMemo(
    () =>
      new THREE.ShaderMaterial({
        vertexShader: brainOrbVertexShader,
        fragmentShader: brainOrbFragmentShader,
        transparent: true,
        uniforms: {
          uColor: { value: new THREE.Color(color) },
          uIntensity: { value: targetIntensity },
          uOpacity: { value: targetOpacity },
          uTime: { value: 0 },
          uPulseAmp: { value: pulseAmp },
          uReducedMotion: { value: reducedMotion ? 1 : 0 },
        },
      }),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [],
  );

  const glowMaterial = useMemo(
    () =>
      new THREE.ShaderMaterial({
        vertexShader: brainGlowVertexShader,
        fragmentShader: brainGlowFragmentShader,
        transparent: true,
        depthWrite: false,
        uniforms: {
          uColor: { value: new THREE.Color(color) },
          uOpacity: { value: 0 },
          uScale: { value: targetScale * 2.5 },
        },
      }),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [],
  );

  useEffect(() => {
    orbMaterial.uniforms.uColor.value.set(color);
    orbMaterial.uniforms.uPulseAmp.value = pulseAmp;
    orbMaterial.uniforms.uReducedMotion.value = reducedMotion ? 1 : 0;
    glowMaterial.uniforms.uColor.value.set(color);
    glowMaterial.blending = palette.isDark ? THREE.AdditiveBlending : THREE.NormalBlending;
    glowMaterial.needsUpdate = true;
  }, [orbMaterial, glowMaterial, color, pulseAmp, reducedMotion, palette.isDark]);

  useEffect(
    () => () => {
      orbMaterial.dispose();
      glowMaterial.dispose();
    },
    [orbMaterial, glowMaterial],
  );

  useFrame((frameState, dt) => {
    const g = group.current;
    const hb = hitbox.current;
    const m = mesh.current;
    const glw = glow.current;
    const rGroup = root.current;
    if (!g || !hb || !m || !glw) return;

    let targetReveal = 1;
    if (effectiveDepth > 0 && !forcedVisible) {
      const anchor = parentPosition ?? position;
      if (rGroup) {
        tmpVec.set(anchor[0], anchor[1], anchor[2]);
        rGroup.localToWorld(tmpVec);
        const worldDist = tmpVec.distanceTo(camera.position);
        targetReveal = fractalRevealFactor(effectiveDepth, worldDist);
      } else {
        targetReveal = 0;
      }
      if (effectiveDepth === 2 && meta?.parentId) {
        const parentReveal = runtimeState.current.get(meta.parentId)?.reveal ?? 1;
        targetReveal = Math.min(targetReveal, parentReveal);
      }
    }

    const reveal = reducedMotion ? targetReveal : damp(revealRef.current, targetReveal, 8, dt);
    revealRef.current = reveal;

    let curX = position[0];
    let curY = position[1];
    let curZ = position[2];
    if (effectiveDepth > 0 && parentPosition) {
      const t = 0.25 + 0.75 * reveal;
      curX = parentPosition[0] + (position[0] - parentPosition[0]) * t;
      curY = parentPosition[1] + (position[1] - parentPosition[1]) * t;
      curZ = parentPosition[2] + (position[2] - parentPosition[2]) * t;
    }
    g.position.set(curX, curY, curZ);

    const existing = runtimeState.current.get(node.id);
    const shownRadius = scaleRef.current * reveal;
    if (existing) {
      existing.radius = shownRadius;
      existing.reveal = reveal;
      existing.pos[0] = curX;
      existing.pos[1] = curY;
      existing.pos[2] = curZ;
    } else {
      runtimeState.current.set(node.id, { reveal, pos: [curX, curY, curZ], radius: shownRadius });
    }

    hb.visible = reveal > 0.35;
    const baseScale = reducedMotion ? targetScale : damp(scaleRef.current, targetScale, 9, dt);
    scaleRef.current = baseScale;
    const s = baseScale * reveal;

    const visibleMesh = reveal > 0.005;
    m.visible = visibleMesh;
    m.scale.setScalar(Math.max(0.0001, s));

    orbMaterial.uniforms.uTime.value = frameState.clock.elapsedTime;
    const nextOp = reducedMotion
      ? targetOpacity * reveal
      : damp(orbMaterial.uniforms.uOpacity.value, targetOpacity * reveal, 8, dt);
    orbMaterial.uniforms.uOpacity.value = nextOp;
    orbMaterial.depthWrite = nextOp >= 0.98;
    orbMaterial.uniforms.uIntensity.value = reducedMotion
      ? targetIntensity
      : damp(orbMaterial.uniforms.uIntensity.value, targetIntensity, 9, dt);

    const nextGlow = reducedMotion
      ? targetGlowOpacity * reveal
      : damp(glowMaterial.uniforms.uOpacity.value, targetGlowOpacity * reveal, 8, dt);
    glowMaterial.uniforms.uOpacity.value = nextGlow;
    glowMaterial.uniforms.uScale.value = Math.max(0.0001, s) * (state === "selected" ? 3.2 : 2.5);
    glw.visible = visibleMesh && nextGlow > 0.005;
  });

  const hitboxScale = Math.max(targetScale * 2.2, 0.034);

  return (
    <group ref={group} position={position}>
      <mesh
        ref={hitbox}
        geometry={HITBOX}
        scale={hitboxScale}
        onPointerOver={(e: ThreeEvent<PointerEvent>) => {
          e.stopPropagation();
          onHover(node.id);
        }}
        onPointerOut={() => onHover(null)}
        onClick={(e: ThreeEvent<MouseEvent>) => {
          e.stopPropagation();
          if (controls.current?.moved) return;
          onSelect(node.id);
        }}
      >
        <meshBasicMaterial transparent opacity={0} depthWrite={false} />
      </mesh>
      <mesh
        ref={mesh}
        geometry={SPHERE}
        material={orbMaterial}
        scale={reducedMotion ? targetScale * (effectiveDepth === 0 ? 1 : 0.0001) : 0.0001}
        raycast={() => null}
      />
      <mesh ref={glow} geometry={GLOW_QUAD} material={glowMaterial} raycast={() => null} />
    </group>
  );
}

function FractalSpores({
  spores,
  positions,
  visibleIds,
  selectedId,
  scheme,
  reducedMotion,
  root,
  runtimeState,
}: {
  spores: FractalSpore[];
  positions: Map<string, Vec3>;
  visibleIds: Set<string>;
  selectedId: string | null;
  scheme: ResolvedScheme;
  reducedMotion: boolean;
  root: RefObject<THREE.Group | null>;
  runtimeState: RefObject<Map<string, NodeRuntimeState>>;
}) {
  const palette = scenePalette(scheme);
  const visibleSpores = useMemo(
    () => spores.filter((s) => visibleIds.has(s.parentId) && positions.has(s.parentId)),
    [spores, visibleIds, positions],
  );
  const count = visibleSpores.length;

  const meshRef = useRef<THREE.InstancedMesh>(null);
  const stemGeo = useMemo(() => buildBranchGeometry(count), [count]);
  const revealsRef = useRef<Float32Array>(new Float32Array(count));
  const dummy = useMemo(() => new THREE.Object3D(), []);
  const tmpVec = useMemo(() => new THREE.Vector3(), []);
  const tmpColor = useMemo(() => new THREE.Color(), []);
  const distCache = useMemo(() => new Map<string, number>(), []);
  const { camera } = useThree();

  useEffect(() => {
    revealsRef.current = new Float32Array(count);
  }, [count]);

  useEffect(() => () => stemGeo.dispose(), [stemGeo]);

  useEffect(() => {
    const mesh = meshRef.current;
    if (!mesh || count === 0) return;
    for (let i = 0; i < count; i++) {
      tmpColor.set(typeColor(visibleSpores[i].type, scheme));
      mesh.setColorAt(i, tmpColor);
    }
    if (mesh.instanceColor) mesh.instanceColor.needsUpdate = true;
  }, [visibleSpores, count, scheme, tmpColor]);

  useFrame((_, dt) => {
    const mesh = meshRef.current;
    const rGroup = root.current;
    if (!mesh || count === 0) return;

    const stemAttr = stemGeo.getAttribute("position") as THREE.BufferAttribute | undefined;
    const stemArr = stemAttr ? (stemAttr.array as Float32Array) : null;
    const reveals = revealsRef.current;
    const stateMap = runtimeState.current;
    distCache.clear();

    for (let i = 0; i < count; i++) {
      const s = visibleSpores[i];
      const pState = stateMap.get(s.parentId);
      const pPos = pState?.pos ?? positions.get(s.parentId)!;
      const pReveal = pState?.reveal ?? 1;

      let dist = distCache.get(s.parentId);
      if (dist === undefined) {
        if (rGroup) {
          tmpVec.set(pPos[0], pPos[1], pPos[2]);
          rGroup.localToWorld(tmpVec);
          dist = tmpVec.distanceTo(camera.position);
        } else {
          dist = 10;
        }
        distCache.set(s.parentId, dist);
      }

      const rawTarget = selectedId === s.parentId ? 1 : fractalRevealFactor(2, dist);
      const targetReveal = rawTarget * pReveal;
      const r = reducedMotion ? targetReveal : damp(reveals[i], targetReveal, 8, dt);
      reveals[i] = r;

      const t = 0.3 + 0.7 * r;
      const cx = pPos[0] + (s.position[0] - pPos[0]) * t;
      const cy = pPos[1] + (s.position[1] - pPos[1]) * t;
      const cz = pPos[2] + (s.position[2] - pPos[2]) * t;

      dummy.position.set(cx, cy, cz);
      dummy.scale.setScalar(r < 0.01 ? 0 : s.radius * r);
      dummy.updateMatrix();
      mesh.setMatrixAt(i, dummy.matrix);

      if (stemArr) {
        const base = i * 6;
        if (r < 0.01) {
          stemArr[base] = pPos[0];
          stemArr[base + 1] = pPos[1];
          stemArr[base + 2] = pPos[2];
          stemArr[base + 3] = pPos[0];
          stemArr[base + 4] = pPos[1];
          stemArr[base + 5] = pPos[2];
        } else {
          stemArr[base] = pPos[0];
          stemArr[base + 1] = pPos[1];
          stemArr[base + 2] = pPos[2];
          stemArr[base + 3] = cx;
          stemArr[base + 4] = cy;
          stemArr[base + 5] = cz;
        }
      }
    }

    mesh.instanceMatrix.needsUpdate = true;
    if (stemAttr) stemAttr.needsUpdate = true;
  });

  if (count === 0) return null;

  return (
    <>
      <lineSegments geometry={stemGeo} frustumCulled={false} raycast={() => null}>
        <lineBasicMaterial color={palette.branchEdge} transparent opacity={0.28} depthWrite={false} />
      </lineSegments>
      <instancedMesh
        key={count}
        ref={meshRef}
        args={[SPORE_SPHERE, undefined, count]}
        frustumCulled={false}
        raycast={() => null}
      >
        <meshBasicMaterial transparent opacity={0.85} depthWrite={false} />
      </instancedMesh>
    </>
  );
}

/** Fait tourner le cerveau (glisser, molette, rotation lente au repos) et vise la fiche choisie. */
function Rig({
  controls,
  root,
  positions,
  selectedId,
  reducedMotion,
}: {
  controls: RefObject<Controls>;
  root: RefObject<THREE.Group | null>;
  positions: Map<string, Vec3>;
  selectedId: string | null;
  reducedMotion: boolean;
}) {
  const { camera } = useThree();
  useEffect(() => {
    const c = controls.current;
    const p = selectedId ? positions.get(selectedId) : undefined;
    if (!c || !p) return;
    c.targetY = nearestAngle(c.rotY, -Math.atan2(p[0], p[2]));
    c.targetX = Math.max(-0.5, Math.min(0.5, Math.atan2(p[1], 1.6) * 0.6));
    c.targetDistance = Math.min(c.targetDistance, 2.35);
    c.targetPanX = 0;
    c.targetPanY = 0;
  }, [selectedId, positions, controls]);

  useFrame((_, dt) => {
    const c = controls.current;
    const g = root.current;
    if (!c || !g) return;
    const atHome =
      c.targetDistance > 2.6 && Math.abs(c.targetPanX) < 0.05 && Math.abs(c.targetPanY) < 0.05;
    if (!reducedMotion && !c.dragging && !c.pointerInside && !selectedId && atHome) {
      c.targetY += dt * 0.09;
    }
    if (reducedMotion) {
      c.rotY = c.targetY;
      c.rotX = c.targetX;
      c.distance = c.targetDistance;
      c.panX = c.targetPanX;
      c.panY = c.targetPanY;
    } else {
      c.rotY = damp(c.rotY, c.targetY, 5, dt);
      c.rotX = damp(c.rotX, c.targetX, 5, dt);
      c.distance = damp(c.distance, c.targetDistance, 7, dt);
      c.panX = damp(c.panX, c.targetPanX, 7, dt);
      c.panY = damp(c.panY, c.targetPanY, 7, dt);
    }
    g.rotation.set(c.rotX, c.rotY, 0);
    camera.position.set(c.panX, c.panY + 0.1 * c.distance, c.distance);
    camera.lookAt(c.panX, c.panY, 0);
  });
  return null;
}

/** Place les etiquettes HTML au-dessus des fiches, sans re-rendu React a chaque image. */
function LabelProjector({
  root,
  positions,
  hierarchy,
  visibleIds,
  selectedId,
  hoveredId,
  matchIds,
  labelIds,
  labelLayer,
  runtimeState,
}: {
  root: RefObject<THREE.Group | null>;
  positions: Map<string, Vec3>;
  hierarchy: Map<string, FractalNodeMeta>;
  visibleIds: Set<string>;
  selectedId: string | null;
  hoveredId: string | null;
  matchIds: Set<string> | null;
  labelIds: string[];
  labelLayer: RefObject<HTMLDivElement | null>;
  runtimeState: RefObject<Map<string, NodeRuntimeState>>;
}) {
  const { camera, size } = useThree();
  const v = useMemo(() => new THREE.Vector3(), []);
  const labelElements = useRef<Map<string, { el: HTMLElement; w: number; h: number }>>(new Map());
  const placed = useMemo<{ x0: number; y0: number; x1: number; y1: number }[]>(() => [], []);
  const candidates = useMemo<
    { id: string; el: HTMLElement; x: number; y: number; w: number; h: number; prio: number; alpha: number }[]
  >(() => [], []);

  useEffect(() => {
    const layer = labelLayer.current;
    const next = new Map<string, { el: HTMLElement; w: number; h: number }>();
    if (layer) {
      for (const id of labelIds) {
        const el = layer.querySelector<HTMLElement>(`[data-label-id="${CSS.escape(id)}"]`);
        // Mesure une seule fois : le texte ne change pas entre deux rendus React.
        if (el) next.set(id, { el, w: el.offsetWidth, h: el.offsetHeight });
      }
    }
    labelElements.current = next;
  }, [labelIds, labelLayer]);

  useFrame(() => {
    const g = root.current;
    if (!g) return;
    const els = labelElements.current;
    const stateMap = runtimeState.current;
    // Pixels par unite monde a distance 1 : sert a convertir le rayon des spheres.
    const pxPerUnit = size.height / (2 * TAN_HALF_FOV);
    candidates.length = 0;
    for (const id of labelIds) {
      const entry = els.get(id);
      const state = stateMap.get(id);
      const p = state?.pos ?? positions.get(id);
      if (!entry || !p) continue;
      const { el } = entry;

      const eDepth = effectiveDepthOf(id, hierarchy, visibleIds);
      const reveal = state?.reveal ?? (eDepth === 0 ? 1 : 0);
      const highlighted = id === selectedId || id === hoveredId || Boolean(matchIds?.has(id));

      v.set(p[0], p[1], p[2]);
      g.localToWorld(v);
      const depth = v.distanceTo(camera.position);
      v.project(camera);

      if (v.z > 1 || (eDepth > 0 && !highlighted && (reveal <= 0.65 || depth >= 2.0))) {
        el.style.opacity = "0";
        continue;
      }

      const x = (v.x * 0.5 + 0.5) * size.width;
      const screenR = ((state?.radius ?? 0.02) * pxPerUnit) / depth;
      const y = (-v.y * 0.5 + 0.5) * size.height - screenR - 5;
      const near = Math.max(0.45, Math.min(1, 1.6 - (depth - 2) * 0.35));
      const fade = eDepth > 0 && !highlighted ? Math.min(1, (reveal - 0.65) / 0.35) : reveal;
      const alpha = near * Math.max(0, Math.min(1, fade));
      const prio =
        (id === selectedId ? 1e4 : 0) +
        (id === hoveredId ? 5e3 : 0) +
        (highlighted ? 1e3 : 0) +
        (eDepth === 0 ? 200 : 0) +
        screenR * 4 -
        depth * 40;
      candidates.push({ id, el, x, y, w: entry.w, h: entry.h, prio, alpha });
    }

    // Les etiquettes prioritaires (choisie, survolee, proches) passent d'abord ; une
    // etiquette qui en recouvrirait une autre est masquee au lieu de s'empiler.
    candidates.sort((a, b) => b.prio - a.prio);
    placed.length = 0;
    const pad = 3;
    for (const c of candidates) {
      const clampedX = Math.max(c.w / 2 + 8, Math.min(size.width - c.w / 2 - 8, c.x));
      const clampedY = Math.max(c.h + 8, Math.min(size.height - 8, c.y));
      const box = {
        x0: clampedX - c.w / 2 - pad,
        x1: clampedX + c.w / 2 + pad,
        y0: clampedY - c.h - pad,
        y1: clampedY + pad,
      };
      const forced = c.prio >= 1e3;
      const hit = !forced && placed.some((b) => box.x0 < b.x1 && box.x1 > b.x0 && box.y0 < b.y1 && box.y1 > b.y0);
      if (hit || c.alpha < 0.05) {
        c.el.style.opacity = "0";
        continue;
      }
      placed.push(box);
      c.el.style.transform = `translate(${clampedX.toFixed(1)}px, ${clampedY.toFixed(1)}px)`;
      c.el.style.opacity = c.alpha.toFixed(2);
    }
  });
  return null;
}

export interface FocusEdgeLabel {
  key: string;
  source: string;
  target: string;
  text: string;
}

function EdgeLabelProjector({
  root,
  positions,
  labels,
  layer,
}: {
  root: RefObject<THREE.Group | null>;
  positions: Map<string, Vec3>;
  labels: FocusEdgeLabel[];
  layer: RefObject<HTMLDivElement | null>;
}) {
  const { camera, size } = useThree();
  const v = useMemo(() => new THREE.Vector3(), []);
  useFrame(() => {
    const g = root.current;
    const el = layer.current;
    if (!g || !el) return;
    const placed: { x0: number; y0: number; x1: number; y1: number }[] = [];
    for (const label of labels) {
      const span = el.querySelector<HTMLElement>(`[data-edge-key="${CSS.escape(label.key)}"]`);
      const a = positions.get(label.source);
      const b = positions.get(label.target);
      if (!span || !a || !b) continue;
      edgeMidpoint(a, b, v);
      g.localToWorld(v);
      v.project(camera);
      const x = (v.x * 0.5 + 0.5) * size.width;
      const y = (-v.y * 0.5 + 0.5) * size.height;
      const w = span.offsetWidth;
      const h = span.offsetHeight;
      const box = { x0: x - w / 2 - 2, x1: x + w / 2 + 2, y0: y - h / 2 - 2, y1: y + h / 2 + 2 };
      const hit = placed.some((p) => box.x0 < p.x1 && box.x1 > p.x0 && box.y0 < p.y1 && box.y1 > p.y0);
      if (v.z > 1 || hit) {
        span.style.opacity = "0";
        continue;
      }
      placed.push(box);
      span.style.transform = `translate(${x.toFixed(1)}px, ${y.toFixed(1)}px)`;
      span.style.opacity = "1";
    }
  });
  return null;
}

export function BrainScene(props: BrainSceneProps) {
  const {
    graph,
    positions,
    hierarchy,
    spores,
    scheme,
    visibleIds,
    selectedId,
    hoveredId,
    matchIds,
    neighborIds,
    labelIds,
    labelLayer,
    reducedMotion,
    onSelect,
    onHover,
  } = props;
  const root = useRef<THREE.Group>(null);
  const container = useRef<HTMLDivElement>(null);
  const edgeLabelLayer = useRef<HTMLDivElement>(null);
  const edgeFocusId = selectedId ?? hoveredId;
  const focusEdgeLabels = useMemo<FocusEdgeLabel[]>(() => {
    if (!edgeFocusId) return [];
    const out: FocusEdgeLabel[] = [];
    for (const e of graph.edges) {
      if (e.source !== edgeFocusId && e.target !== edgeFocusId) continue;
      if (!visibleIds.has(e.source) || !visibleIds.has(e.target)) continue;
      if (
        effectiveDepthOf(e.source, hierarchy, visibleIds) !== 0 ||
        effectiveDepthOf(e.target, hierarchy, visibleIds) !== 0
      ) {
        continue;
      }
      out.push({
        key: `${e.source}|${e.relation}|${e.target}`,
        source: e.source,
        target: e.target,
        text: relationLabel(e.relation),
      });
    }
    return out;
  }, [edgeFocusId, graph.edges, visibleIds, hierarchy]);
  const runtimeState = useRef<Map<string, NodeRuntimeState>>(new Map());
  const controls = useRef<Controls>({
    rotY: -1.05,
    rotX: 0.14,
    targetY: -1.05,
    targetX: 0.14,
    distance: 4.0,
    targetDistance: HOME_DIST,
    panX: 0,
    panY: 0,
    targetPanX: 0,
    targetPanY: 0,
    dragging: false,
    panning: false,
    moved: false,
    pointerInside: false,
    lastX: 0,
    lastY: 0,
    downX: 0,
    downY: 0,
  });

  useEffect(() => {
    const next = new Map<string, NodeRuntimeState>();
    for (const n of graph.nodes) {
      const p = positions.get(n.id);
      if (!p) continue;
      const prev = runtimeState.current.get(n.id);
      const eDepth = effectiveDepthOf(n.id, hierarchy, visibleIds);
      next.set(n.id, {
        reveal: prev ? prev.reveal : eDepth === 0 ? 1 : 0,
        pos: [p[0], p[1], p[2]],
        radius: prev ? prev.radius : nodeRadius(n, eDepth),
      });
    }
    runtimeState.current = next;
  }, [graph.nodes, positions, hierarchy, visibleIds]);

  const pointers = useRef<Map<number, { x: number; y: number }>>(new Map());
  const pinch = useRef<{ dist: number; midX: number; midY: number } | null>(null);

  const ndcOf = (clientX: number, clientY: number) => {
    const el = container.current;
    if (!el) return { x: 0, y: 0, aspect: 1 };
    const r = el.getBoundingClientRect();
    return {
      x: ((clientX - r.left) / r.width) * 2 - 1,
      y: -(((clientY - r.top) / r.height) * 2 - 1),
      aspect: r.width / Math.max(1, r.height),
    };
  };

  const zoomCenter = (factor: number) => {
    const el = container.current;
    const aspect = el ? el.clientWidth / Math.max(1, el.clientHeight) : 1;
    zoomAt(controls.current, factor, 0, 0, aspect);
  };

  const resetView = () => {
    const c = controls.current;
    c.targetDistance = HOME_DIST;
    c.targetPanX = 0;
    c.targetPanY = 0;
    c.targetX = 0.14;
  };

  useEffect(() => {
    const onPointerMove = (e: PointerEvent) => {
      const c = controls.current;
      if (pointers.current.has(e.pointerId)) {
        pointers.current.set(e.pointerId, { x: e.clientX, y: e.clientY });
      }
      // Deux doigts : pincer pour zoomer, glisser pour deplacer.
      if (pointers.current.size === 2) {
        const [a, b] = [...pointers.current.values()];
        const dist = Math.hypot(a.x - b.x, a.y - b.y);
        const midX = (a.x + b.x) / 2;
        const midY = (a.y + b.y) / 2;
        const prev = pinch.current;
        if (prev && dist > 0) {
          const n = ndcOf(midX, midY);
          zoomAt(c, prev.dist / dist, n.x, n.y, n.aspect);
          const el = container.current;
          const h = el?.clientHeight ?? 1;
          const unit = (2 * c.targetDistance * TAN_HALF_FOV) / h;
          c.targetPanX -= (midX - prev.midX) * unit;
          c.targetPanY += (midY - prev.midY) * unit;
          clampPan(c);
        }
        pinch.current = { dist, midX, midY };
        c.moved = true;
        return;
      }
      if (!c.dragging) return;
      if (Math.hypot(e.clientX - c.downX, e.clientY - c.downY) > 5) c.moved = true;
      const dx = e.clientX - c.lastX;
      const dy = e.clientY - c.lastY;
      c.lastX = e.clientX;
      c.lastY = e.clientY;
      if (c.panning) {
        const h = container.current?.clientHeight ?? 1;
        const unit = (2 * c.targetDistance * TAN_HALF_FOV) / h;
        c.targetPanX -= dx * unit;
        c.targetPanY += dy * unit;
        clampPan(c);
        return;
      }
      c.targetY += dx * 0.008;
      c.targetX = Math.max(-0.9, Math.min(0.9, c.targetX + dy * 0.006));
    };
    const onPointerUp = (e: PointerEvent) => {
      pointers.current.delete(e.pointerId);
      if (pointers.current.size < 2) pinch.current = null;
      if (pointers.current.size === 0) {
        controls.current.dragging = false;
        controls.current.panning = false;
      }
    };
    window.addEventListener("pointermove", onPointerMove);
    window.addEventListener("pointerup", onPointerUp);
    window.addEventListener("pointercancel", onPointerUp);
    return () => {
      window.removeEventListener("pointermove", onPointerMove);
      window.removeEventListener("pointerup", onPointerUp);
      window.removeEventListener("pointercancel", onPointerUp);
    };
  }, []);

  useEffect(() => {
    const el = container.current;
    if (!el) return;
    const onWheel = (e: WheelEvent) => {
      e.preventDefault();
      const r = el.getBoundingClientRect();
      const nx = ((e.clientX - r.left) / r.width) * 2 - 1;
      const ny = -(((e.clientY - r.top) / r.height) * 2 - 1);
      const unit = e.deltaMode === 1 ? 33 : 1;
      const delta = Math.max(-240, Math.min(240, e.deltaY * unit));
      const factor = Math.exp(delta * (e.ctrlKey ? 0.01 : 0.0015));
      zoomAt(controls.current, factor, nx, ny, r.width / Math.max(1, r.height));
    };
    el.addEventListener("wheel", onWheel, { passive: false });
    return () => el.removeEventListener("wheel", onWheel);
  }, []);

  const stateOf = (id: string): "selected" | "hovered" | "lit" | "normal" | "dim" => {
    if (id === selectedId) return "selected";
    if (id === hoveredId) return "hovered";
    if (selectedId) return neighborIds.has(id) ? "lit" : "dim";
    if (matchIds) return matchIds.has(id) ? "lit" : "dim";
    return "normal";
  };

  return (
    <div
      ref={container}
      className="brain-canvas"
      style={{ cursor: hoveredId ? "pointer" : "grab" }}
      onContextMenu={(e) => e.preventDefault()}
      onDoubleClick={(e) => {
        if ((e.target as HTMLElement).closest(".brain-zoom")) return;
        const n = ndcOf(e.clientX, e.clientY);
        zoomAt(controls.current, e.shiftKey ? 1.6 : 0.6, n.x, n.y, n.aspect);
      }}
      onPointerDown={(e) => {
        if ((e.target as HTMLElement).closest(".brain-zoom")) return;
        const c = controls.current;
        pointers.current.set(e.pointerId, { x: e.clientX, y: e.clientY });
        c.dragging = true;
        c.panning = e.button === 2 || e.button === 1 || e.shiftKey;
        if (pointers.current.size === 1) c.moved = false;
        c.lastX = e.clientX;
        c.lastY = e.clientY;
        c.downX = e.clientX;
        c.downY = e.clientY;
      }}
      onPointerEnter={() => {
        controls.current.pointerInside = true;
      }}
      onPointerLeave={() => {
        controls.current.pointerInside = false;
      }}
    >
      <Canvas
        dpr={[1, 2]}
        camera={{ fov: FOV, position: [0, 0.4, 4.0], near: 0.02, far: 50 }}
        gl={{
          antialias: true,
          alpha: true,
          toneMapping: THREE.ACESFilmicToneMapping,
          toneMappingExposure: 1.08,
        }}
        onPointerMissed={() => {
          if (!controls.current.moved) onSelect(null);
        }}
      >
        <Rig
          controls={controls}
          root={root}
          positions={positions}
          selectedId={selectedId}
          reducedMotion={reducedMotion}
        />
        <EdgeLabelProjector root={root} positions={positions} labels={focusEdgeLabels} layer={edgeLabelLayer} />
        <group ref={root}>
          <Shell scheme={scheme} reducedMotion={reducedMotion} />
          <Edges
            graph={graph}
            positions={positions}
            hierarchy={hierarchy}
            visibleIds={visibleIds}
            selectedId={selectedId}
            hoveredId={hoveredId}
            scheme={scheme}
            reducedMotion={reducedMotion}
          />
          <FractalBranches
            graph={graph}
            positions={positions}
            hierarchy={hierarchy}
            visibleIds={visibleIds}
            selectedId={selectedId}
            scheme={scheme}
            runtimeState={runtimeState}
          />
          <FractalSpores
            spores={spores}
            positions={positions}
            visibleIds={visibleIds}
            selectedId={selectedId}
            scheme={scheme}
            reducedMotion={reducedMotion}
            root={root}
            runtimeState={runtimeState}
          />
          {graph.nodes
            .filter((n) => visibleIds.has(n.id) && positions.has(n.id))
            .map((n) => {
              const meta = hierarchy.get(n.id);
              const eDepth = effectiveDepthOf(n.id, hierarchy, visibleIds);
              const parentPosition =
                eDepth > 0 && meta?.parentId ? positions.get(meta.parentId) : undefined;
              return (
                <NodeMesh
                  key={n.id}
                  node={n}
                  position={positions.get(n.id)!}
                  parentPosition={parentPosition}
                  meta={meta}
                  effectiveDepth={eDepth}
                  scheme={scheme}
                  state={stateOf(n.id)}
                  selectedId={selectedId}
                  reducedMotion={reducedMotion}
                  root={root}
                  controls={controls}
                  runtimeState={runtimeState}
                  onSelect={onSelect}
                  onHover={onHover}
                />
              );
            })}
        </group>
        <LabelProjector
          root={root}
          positions={positions}
          hierarchy={hierarchy}
          visibleIds={visibleIds}
          selectedId={selectedId}
          hoveredId={hoveredId}
          matchIds={matchIds}
          labelIds={labelIds}
          labelLayer={labelLayer}
          runtimeState={runtimeState}
        />
      </Canvas>
      <div className="brain-edge-labels" ref={edgeLabelLayer} aria-hidden="true">
        {focusEdgeLabels.map((l) => (
          <span key={l.key} data-edge-key={l.key} className="brain-edge-label">
            {l.text}
          </span>
        ))}
      </div>
      <div className="brain-zoom" role="group" aria-label="Zoom du cerveau">
        <button type="button" className="brain-zoom__btn" aria-label="Zoomer" title="Zoomer" onClick={() => zoomCenter(0.72)}>
          <span aria-hidden="true">+</span>
        </button>
        <button type="button" className="brain-zoom__btn" aria-label="Dézoomer" title="Dézoomer" onClick={() => zoomCenter(1.38)}>
          <span aria-hidden="true">−</span>
        </button>
        <button type="button" className="brain-zoom__btn" aria-label="Recentrer la vue" title="Recentrer la vue" onClick={resetView}>
          <Icon name="refresh" size={14} aria-hidden="true" />
        </button>
      </div>
    </div>
  );
}
