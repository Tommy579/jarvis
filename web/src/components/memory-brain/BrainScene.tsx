import { useEffect, useMemo, useRef, type RefObject } from "react";
import { Canvas, useFrame, useThree, type ThreeEvent } from "@react-three/fiber";
import * as THREE from "three";
import type { ResolvedScheme } from "../../lib/colorScheme";
import { nodeRadius, sampleBrainShell, type Vec3 } from "../../lib/brainLayout";
import type { MemoryGraph, MemoryGraphNode } from "../../types/generated";
import { scenePalette, typeColor } from "./brainPalette";

export interface BrainSceneProps {
  graph: MemoryGraph;
  positions: Map<string, Vec3>;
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
  dragging: boolean;
  moved: boolean;
  pointerInside: boolean;
  lastX: number;
  lastY: number;
}

const SHELL_POINTS = 5200;
const MIN_DIST = 2.1;
const MAX_DIST = 6;

function nearestAngle(current: number, target: number): number {
  const twoPi = Math.PI * 2;
  return target + Math.round((current - target) / twoPi) * twoPi;
}

function damp(current: number, target: number, rate: number, dt: number): number {
  return current + (target - current) * (1 - Math.exp(-rate * dt));
}

function Shell({ scheme, reducedMotion }: { scheme: ResolvedScheme; reducedMotion: boolean }) {
  const geometry = useMemo(() => {
    const g = new THREE.BufferGeometry();
    g.setAttribute("position", new THREE.BufferAttribute(sampleBrainShell(SHELL_POINTS), 3));
    return g;
  }, []);
  const material = useRef<THREE.PointsMaterial>(null);
  const palette = scenePalette(scheme);
  useEffect(() => () => geometry.dispose(), [geometry]);
  useFrame((_, dt) => {
    const m = material.current;
    if (!m) return;
    m.opacity = reducedMotion
      ? palette.shellOpacity
      : damp(m.opacity, palette.shellOpacity, 1.6, dt);
  });
  return (
    <points geometry={geometry} raycast={() => null}>
      <pointsMaterial
        ref={material}
        color={palette.shell}
        size={0.016}
        sizeAttenuation
        transparent
        opacity={reducedMotion ? palette.shellOpacity : 0}
        depthWrite={false}
      />
    </points>
  );
}

function Edges({
  graph,
  positions,
  visibleIds,
  selectedId,
  scheme,
}: Pick<BrainSceneProps, "graph" | "positions" | "visibleIds" | "selectedId" | "scheme">) {
  const palette = scenePalette(scheme);
  const { idle, active } = useMemo(() => {
    const idlePts: number[] = [];
    const activePts: number[] = [];
    for (const e of graph.edges) {
      if (!visibleIds.has(e.source) || !visibleIds.has(e.target)) continue;
      const a = positions.get(e.source);
      const b = positions.get(e.target);
      if (!a || !b) continue;
      const incident = selectedId !== null && (e.source === selectedId || e.target === selectedId);
      (incident ? activePts : idlePts).push(...a, ...b);
    }
    const toGeometry = (pts: number[]) => {
      const g = new THREE.BufferGeometry();
      g.setAttribute("position", new THREE.Float32BufferAttribute(pts, 3));
      return g;
    };
    return { idle: toGeometry(idlePts), active: toGeometry(activePts) };
  }, [graph.edges, positions, visibleIds, selectedId]);
  useEffect(
    () => () => {
      idle.dispose();
      active.dispose();
    },
    [idle, active],
  );
  return (
    <>
      <lineSegments geometry={idle} raycast={() => null}>
        <lineBasicMaterial
          color={palette.edge}
          transparent
          opacity={selectedId ? 0.1 : 0.32}
          depthWrite={false}
        />
      </lineSegments>
      <lineSegments geometry={active} raycast={() => null}>
        <lineBasicMaterial color={palette.edgeActive} transparent opacity={0.95} depthWrite={false} />
      </lineSegments>
    </>
  );
}

const SPHERE = new THREE.SphereGeometry(1, 20, 14);

function NodeMesh({
  node,
  position,
  scheme,
  state,
  reducedMotion,
  controls,
  onSelect,
  onHover,
}: {
  node: MemoryGraphNode;
  position: Vec3;
  scheme: ResolvedScheme;
  state: "selected" | "hovered" | "lit" | "normal" | "dim";
  reducedMotion: boolean;
  controls: RefObject<Controls>;
  onSelect: (id: string | null) => void;
  onHover: (id: string | null) => void;
}) {
  const mesh = useRef<THREE.Mesh>(null);
  const halo = useRef<THREE.Mesh>(null);
  const radius = nodeRadius(node);
  const color = typeColor(node.type, scheme);
  const targetScale =
    radius * (state === "selected" ? 1.55 : state === "hovered" ? 1.3 : state === "dim" ? 0.8 : 1);
  const targetOpacity = state === "dim" ? 0.18 : 1;
  const haloOpacity = state === "selected" ? 0.22 : state === "hovered" || state === "lit" ? 0.12 : 0;

  useFrame((_, dt) => {
    const m = mesh.current;
    const h = halo.current;
    if (!m || !h) return;
    const s = reducedMotion ? targetScale : damp(m.scale.x, targetScale, 9, dt);
    m.scale.setScalar(s);
    h.scale.setScalar(s * 1.8);
    const mat = m.material as THREE.MeshBasicMaterial;
    mat.opacity = reducedMotion ? targetOpacity : damp(mat.opacity, targetOpacity, 8, dt);
    const hm = h.material as THREE.MeshBasicMaterial;
    hm.opacity = reducedMotion ? haloOpacity : damp(hm.opacity, haloOpacity, 8, dt);
  });

  return (
    <group position={position}>
      <mesh
        ref={mesh}
        geometry={SPHERE}
        scale={reducedMotion ? targetScale : 0.0001}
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
        <meshBasicMaterial color={color} transparent opacity={targetOpacity} />
      </mesh>
      <mesh ref={halo} geometry={SPHERE} raycast={() => null}>
        <meshBasicMaterial
          color={color}
          transparent
          opacity={0}
          depthWrite={false}
          blending={THREE.AdditiveBlending}
        />
      </mesh>
    </group>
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
    c.targetDistance = Math.min(c.targetDistance, 3.1);
  }, [selectedId, positions, controls]);

  useFrame((_, dt) => {
    const c = controls.current;
    const g = root.current;
    if (!c || !g) return;
    if (!reducedMotion && !c.dragging && !c.pointerInside && !selectedId) {
      c.targetY += dt * 0.09;
    }
    if (reducedMotion) {
      c.rotY = c.targetY;
      c.rotX = c.targetX;
      c.distance = c.targetDistance;
    } else {
      c.rotY = damp(c.rotY, c.targetY, 5, dt);
      c.rotX = damp(c.rotX, c.targetX, 5, dt);
      c.distance = damp(c.distance, c.targetDistance, 6, dt);
    }
    g.rotation.set(c.rotX, c.rotY, 0);
    camera.position.set(0, 0.1 * c.distance, c.distance);
    camera.lookAt(0, 0, 0);
  });
  return null;
}

/** Place les etiquettes HTML au-dessus des fiches, sans re-rendu React a chaque image. */
function LabelProjector({
  root,
  positions,
  labelIds,
  labelLayer,
}: {
  root: RefObject<THREE.Group | null>;
  positions: Map<string, Vec3>;
  labelIds: string[];
  labelLayer: RefObject<HTMLDivElement | null>;
}) {
  const { camera, size } = useThree();
  const v = useMemo(() => new THREE.Vector3(), []);
  useFrame(() => {
    const layer = labelLayer.current;
    const g = root.current;
    if (!layer || !g) return;
    for (const id of labelIds) {
      const el = layer.querySelector<HTMLElement>(`[data-label-id="${CSS.escape(id)}"]`);
      const p = positions.get(id);
      if (!el || !p) continue;
      v.set(p[0], p[1], p[2]);
      g.localToWorld(v);
      const depth = v.distanceTo(camera.position);
      v.project(camera);
      const x = (v.x * 0.5 + 0.5) * size.width;
      const y = (-v.y * 0.5 + 0.5) * size.height;
      el.style.transform = `translate(${x.toFixed(1)}px, ${y.toFixed(1)}px)`;
      const near = Math.max(0.35, Math.min(1, 1.6 - (depth - 2) * 0.35));
      el.style.opacity = v.z > 1 ? "0" : near.toFixed(2);
    }
  });
  return null;
}

export function BrainScene(props: BrainSceneProps) {
  const {
    graph,
    positions,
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
  const controls = useRef<Controls>({
    rotY: -1.2,
    rotX: 0.08,
    targetY: -1.2,
    targetX: 0.08,
    distance: 4.2,
    targetDistance: 3.6,
    dragging: false,
    moved: false,
    pointerInside: false,
    lastX: 0,
    lastY: 0,
  });

  useEffect(() => {
    const el = container.current;
    if (!el) return;
    const onWheel = (e: WheelEvent) => {
      e.preventDefault();
      const c = controls.current;
      c.targetDistance = Math.max(
        MIN_DIST,
        Math.min(MAX_DIST, c.targetDistance * Math.exp(e.deltaY * 0.0012)),
      );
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
      onPointerDown={(e) => {
        const c = controls.current;
        c.dragging = true;
        c.moved = false;
        c.lastX = e.clientX;
        c.lastY = e.clientY;
        (e.currentTarget as HTMLDivElement).setPointerCapture?.(e.pointerId);
      }}
      onPointerMove={(e) => {
        const c = controls.current;
        if (!c.dragging) return;
        const dx = e.clientX - c.lastX;
        const dy = e.clientY - c.lastY;
        if (Math.abs(dx) + Math.abs(dy) > 3) c.moved = true;
        c.lastX = e.clientX;
        c.lastY = e.clientY;
        c.targetY += dx * 0.008;
        c.targetX = Math.max(-0.9, Math.min(0.9, c.targetX + dy * 0.006));
      }}
      onPointerUp={() => {
        controls.current.dragging = false;
      }}
      onPointerEnter={() => {
        controls.current.pointerInside = true;
      }}
      onPointerLeave={() => {
        controls.current.pointerInside = false;
        controls.current.dragging = false;
      }}
    >
      <Canvas
        dpr={[1, 2]}
        camera={{ fov: 42, position: [0, 0.7, 4.2], near: 0.1, far: 50 }}
        gl={{ antialias: true, alpha: true }}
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
        <group ref={root}>
          <Shell scheme={scheme} reducedMotion={reducedMotion} />
          <Edges
            graph={graph}
            positions={positions}
            visibleIds={visibleIds}
            selectedId={selectedId}
            scheme={scheme}
          />
          {graph.nodes
            .filter((n) => visibleIds.has(n.id) && positions.has(n.id))
            .map((n) => (
              <NodeMesh
                key={n.id}
                node={n}
                position={positions.get(n.id)!}
                scheme={scheme}
                state={stateOf(n.id)}
                reducedMotion={reducedMotion}
                controls={controls}
                onSelect={onSelect}
                onHover={onHover}
              />
            ))}
        </group>
        <LabelProjector
          root={root}
          positions={positions}
          labelIds={labelIds}
          labelLayer={labelLayer}
        />
      </Canvas>
    </div>
  );
}
