import { useEffect, useMemo, useRef, useState, type RefObject } from "react";
import { Canvas, useFrame, useThree } from "@react-three/fiber";
import * as THREE from "three";
import { RoomEnvironment } from "three/examples/jsm/environments/RoomEnvironment.js";
import type { ArtifactPalette } from "../components/VisualArtifactWindow";
import type { VisualArtifactPayload, VisualElementPayload } from "../types/generated";
import { ComponentModel } from "./ComponentModel";
import {
  connectionText,
  isConnection,
  isWirelessLink,
  labelPosition,
  layoutElements,
  resolvePort,
  type PlacedElement,
} from "./componentModels";

/** Place occupee par l'en-tete et le bandeau d'etape, en pixels. */
const INSET_TOP = 74;
const INSET_BOTTOM = 132;

interface Orbit {
  theta: number;
  phi: number;
  zoom: number;
}

interface Link {
  conn: VisualElementPayload;
  curve: THREE.CubicBezierCurve3;
  wireless: boolean;
}

function buildLink(
  conn: VisualElementPayload,
  layout: Map<string, PlacedElement>
): Link | null {
  const from = conn.from_id ? layout.get(conn.from_id) : undefined;
  const to = conn.to_id ? layout.get(conn.to_id) : undefined;
  if (!from || !to || from === to) return null;
  const a = resolvePort(from, to, [conn.from_pin, conn.label]);
  const b = resolvePort(to, from, [conn.to_pin, conn.label]);
  const p0 = new THREE.Vector3(...a.p);
  const p3 = new THREE.Vector3(...b.p);
  const dist = p0.distanceTo(p3);
  const wireless = isWirelessLink(conn);
  const reach = Math.min(2, Math.max(0.35, dist * 0.42));
  const lift = wireless ? dist * 0.38 : dist * 0.1;
  const p1 = p0.clone().addScaledVector(new THREE.Vector3(...a.d), reach);
  const p2 = p3.clone().addScaledVector(new THREE.Vector3(...b.d), reach);
  p1.y = Math.max(0.05, p1.y + lift);
  p2.y = Math.max(0.05, p2.y + lift);
  return { conn, curve: new THREE.CubicBezierCurve3(p0, p1, p2, p3), wireless };
}

function StudioEnvironment({ intensity }: { intensity: number }) {
  const { gl, scene } = useThree();
  useEffect(() => {
    const pmrem = new THREE.PMREMGenerator(gl);
    const room = new RoomEnvironment();
    const target = pmrem.fromScene(room, 0.04);
    scene.environment = target.texture;
    room.dispose();
    return () => {
      scene.environment = null;
      target.dispose();
      pmrem.dispose();
    };
  }, [gl, scene]);
  useEffect(() => {
    scene.environmentIntensity = intensity;
  }, [scene, intensity]);
  return null;
}

/** Cadre les composants visibles entre l'en-tete et le bandeau, un peu plus pres du sujet. */
function CameraRig({
  visible,
  focused,
  orbit,
}: {
  visible: PlacedElement[];
  focused: PlacedElement[];
  orbit: Orbit;
}) {
  const { camera, size } = useThree();
  const look = useRef<THREE.Vector3 | null>(null);
  const reach = useRef(12);
  const scratch = useMemo(
    () => ({ box: new THREE.Box3(), v: new THREE.Vector3(), t: new THREE.Vector3() }),
    []
  );

  useFrame((_, delta) => {
    const cam = camera as THREE.PerspectiveCamera;
    const sin = Math.sin(orbit.phi);
    const back = new THREE.Vector3(
      sin * Math.sin(orbit.theta),
      Math.cos(orbit.phi),
      sin * Math.cos(orbit.theta)
    );
    const right = new THREE.Vector3(Math.cos(orbit.theta), 0, -Math.sin(orbit.theta));
    const up = back.clone().cross(right);
    const usable = Math.max(0.3, 1 - (INSET_TOP + INSET_BOTTOM) / Math.max(1, size.height));
    const tanV = Math.tan((cam.fov * Math.PI) / 360);
    const tanH = tanV * (size.width / Math.max(1, size.height)) * 0.92;

    const fit = (items: PlacedElement[]) => {
      const { box, v } = scratch;
      box.makeEmpty();
      for (const p of items) {
        box.expandByPoint(v.set(p.x - p.w / 2 - 0.35, p.y, p.z - p.d / 2));
        box.expandByPoint(v.set(p.x + p.w / 2 + 0.35, p.y + p.h, p.z + p.d / 2 + 0.6));
      }
      const center = box.getCenter(new THREE.Vector3());
      let dist = 4;
      for (const p of items) {
        for (let i = 0; i < 8; i += 1) {
          v.set(
            p.x + (i & 1 ? 1 : -1) * (p.w / 2 + 0.35),
            p.y + (i & 2 ? p.h : 0),
            p.z + (i & 4 ? p.d / 2 + 0.6 : -p.d / 2)
          ).sub(center);
          dist = Math.max(
            dist,
            Math.abs(v.dot(right)) / tanH + v.dot(back),
            Math.abs(v.dot(up)) / (tanV * usable) + v.dot(back)
          );
        }
      }
      return { center, dist };
    };
    if (visible.length === 0) return;
    const all = fit(visible);
    let { center, dist } = all;
    if (focused.length > 0) {
      const near = fit(focused);
      center = all.center.clone().lerp(near.center, 0.12);
      dist = THREE.MathUtils.lerp(all.dist, near.dist, 0.12);
    }
    dist *= orbit.zoom;
    const alpha = look.current ? Math.min(1, delta * 4.5) : 1;
    if (!look.current) look.current = center.clone();
    look.current.lerp(center, alpha);
    reach.current += (dist - reach.current) * alpha;
    cam.position.copy(look.current).addScaledVector(back, reach.current);
    cam.lookAt(look.current);
    const shift = Math.round((INSET_BOTTOM - INSET_TOP) / 2);
    if (cam.view?.fullHeight !== size.height || cam.view?.fullWidth !== size.width) {
      cam.setViewOffset(size.width, size.height, 0, shift, size.width, size.height);
    }
  });
  return null;
}

/** Suit les objets de la scene avec de vraies etiquettes HTML, nettes et lisibles. */
function LabelProjector({
  anchors,
  nodes,
}: {
  anchors: Map<string, THREE.Vector3>;
  nodes: RefObject<Map<string, HTMLElement>>;
}) {
  const v = useMemo(() => new THREE.Vector3(), []);
  useFrame(({ camera, size }) => {
    for (const [id, anchor] of anchors) {
      const node = nodes.current.get(id);
      if (!node) continue;
      v.copy(anchor).project(camera);
      node.style.visibility = v.z < 1 ? "visible" : "hidden";
      node.style.transform = `translate(${((v.x + 1) / 2) * size.width}px, ${((1 - v.y) / 2) * size.height}px) translate(-50%, 0)`;
    }
  });
  return null;
}

function Cable({ link, color, isActive }: { link: Link; color: string; isActive: boolean }) {
  const pulse = useRef<THREE.Group | null>(null);
  const { curve, wireless } = link;
  const geometry = useMemo(
    () => (wireless ? null : new THREE.TubeGeometry(curve, 48, 0.042, 10, false)),
    [curve, wireless]
  );
  useEffect(() => () => geometry?.dispose(), [geometry]);
  const count = wireless ? Math.max(8, Math.round(curve.getLength() / 0.2)) : isActive ? 4 : 0;

  useFrame(({ clock }) => {
    const group = pulse.current;
    if (!group) return;
    const flow = isActive ? clock.getElapsedTime() * 0.22 : 0;
    group.children.forEach((dot, i) => curve.getPoint((i / count + flow) % 1, dot.position));
  });

  return (
    <group>
      {geometry && (
        <mesh geometry={geometry} castShadow>
          <meshStandardMaterial color={color} roughness={0.5} metalness={0} />
        </mesh>
      )}
      {!wireless &&
        [curve.v0, curve.v3].map((end, i) => (
          <mesh key={i} position={end} castShadow>
            <sphereGeometry args={[0.062, 14, 12]} />
            <meshStandardMaterial color={color} roughness={0.5} />
          </mesh>
        ))}
      <group ref={pulse}>
        {Array.from({ length: count }, (_, i) => (
          <mesh key={i}>
            <sphereGeometry args={[wireless ? 0.04 : 0.066, 10, 8]} />
            <meshBasicMaterial color={wireless ? color : "#ffffff"} />
          </mesh>
        ))}
      </group>
    </group>
  );
}

function roundedRect(w: number, d: number, r: number): THREE.Shape {
  const x = w / 2;
  const y = d / 2;
  return new THREE.Shape()
    .moveTo(-x + r, -y)
    .lineTo(x - r, -y)
    .quadraticCurveTo(x, -y, x, -y + r)
    .lineTo(x, y - r)
    .quadraticCurveTo(x, y, x - r, y)
    .lineTo(-x + r, y)
    .quadraticCurveTo(-x, y, -x, y - r)
    .lineTo(-x, -y + r)
    .quadraticCurveTo(-x, -y, -x + r, -y);
}

/** Forme simple : composant absent du catalogue. */
function PlainShape({ item, color }: { item: PlacedElement; color: string }) {
  const { el, w, h, d } = item;
  const r = Math.min(w, d) * 0.45;
  return (
    <mesh position={[0, el.kind === "sphere" ? r : h / 2, 0]} castShadow receiveShadow>
      {el.kind === "sphere" ? (
        <sphereGeometry args={[r, 32, 24]} />
      ) : el.kind === "cylinder" ? (
        <cylinderGeometry args={[r, r, h, 40]} />
      ) : (
        <boxGeometry args={[w, h, d]} />
      )}
      <meshStandardMaterial color={color} roughness={0.55} metalness={0.05} />
    </mesh>
  );
}

function Part({
  item,
  color,
  isHighlighted,
  isPowered,
  palette,
}: {
  item: PlacedElement;
  color: string;
  isHighlighted: boolean;
  isPowered: boolean;
  palette: ArtifactPalette;
}) {
  const halo = useMemo(
    () => roundedRect(item.w + 0.44, item.d + 0.44, 0.2),
    [item.w, item.d]
  );
  const plain = <PlainShape item={{ ...item, scale: 1 }} color={color} />;
  return (
    <group position={[item.x, item.y, item.z]}>
      {isHighlighted && (
        <mesh rotation={[-Math.PI / 2, 0, 0]} position={[0, 0.006, 0]}>
          <shapeGeometry args={[halo]} />
          <meshBasicMaterial color={palette.highlightRing} transparent opacity={0.18} />
        </mesh>
      )}
      {item.model ? (
        <group scale={item.scale}>
          <ComponentModel
            model={item.model}
            tint={color}
            powered={isPowered}
            fallback={<group scale={1 / item.scale}>{plain}</group>}
          />
        </group>
      ) : (
        plain
      )}
      {isPowered && (
        <pointLight position={[0, item.h, 0]} color={color} intensity={3} distance={4} />
      )}
    </group>
  );
}

export function VisualScene3D({
  artifact,
  visibleIds,
  highlightedIds,
  activeConnIds,
  palette,
  safeColor,
}: {
  artifact: VisualArtifactPayload;
  visibleIds: Set<string>;
  highlightedIds: Set<string>;
  activeConnIds: Set<string>;
  palette: ArtifactPalette;
  safeColor: (value: string | null | undefined) => string;
}) {
  const [orbit, setOrbit] = useState<Orbit>({ theta: 0.22, phi: 0.82, zoom: 1 });
  const [interacted, setInteracted] = useState(false);
  const [tabVisible, setTabVisible] = useState(
    () => typeof document === "undefined" || !document.hidden
  );
  const drag = useRef<{ x: number; y: number } | null>(null);
  const labelNodes = useRef(new Map<string, HTMLElement>());

  useEffect(() => {
    const onVis = () => setTabVisible(!document.hidden);
    document.addEventListener("visibilitychange", onVis);
    return () => document.removeEventListener("visibilitychange", onVis);
  }, []);

  // Disposition et cables calcules sur l'ensemble : rien ne bouge d'une etape a l'autre.
  const { layout, links } = useMemo(() => {
    const map = layoutElements(artifact.elements);
    const all = artifact.elements
      .filter(isConnection)
      .map((conn) => buildLink(conn, map))
      .filter((link): link is Link => link !== null);
    return { layout: map, links: all };
  }, [artifact.elements]);

  const anchors = useMemo(() => {
    const map = new Map<string, THREE.Vector3>();
    for (const [id, p] of layout) {
      map.set(id, new THREE.Vector3(p.x, p.y, p.z + p.d / 2 + 0.12));
    }
    links.forEach(({ conn, curve }, i) => map.set(conn.id, curve.getPoint(labelPosition(i))));
    return map;
  }, [layout, links]);

  const visible = useMemo(
    () => [...layout.values()].filter((p) => visibleIds.has(p.el.id)),
    [layout, visibleIds]
  );
  const focused = visible.filter((p) => highlightedIds.has(p.el.id));
  const visibleLinks = links.filter((l) => visibleIds.has(l.conn.id));
  const register = (id: string) => (node: HTMLElement | null) => {
    if (node) labelNodes.current.set(id, node);
    else labelNodes.current.delete(id);
  };

  return (
    <div
      className="artifact-canvas artifact-canvas--3d"
      data-testid="artifact-3d-view"
      onPointerDown={(e) => {
        setInteracted(true);
        drag.current = { x: e.clientX, y: e.clientY };
        e.currentTarget.setPointerCapture?.(e.pointerId);
      }}
      onPointerMove={(e) => {
        if (!drag.current) return;
        const dx = e.clientX - drag.current.x;
        const dy = e.clientY - drag.current.y;
        drag.current = { x: e.clientX, y: e.clientY };
        setOrbit((prev) => ({
          ...prev,
          theta: prev.theta - dx * 0.007,
          phi: Math.max(0.12, Math.min(1.45, prev.phi - dy * 0.006)),
        }));
      }}
      onPointerUp={() => {
        drag.current = null;
      }}
      onPointerCancel={() => {
        drag.current = null;
      }}
      onWheel={(e) => {
        setInteracted(true);
        setOrbit((prev) => ({
          ...prev,
          zoom: Math.max(0.25, Math.min(2, prev.zoom * Math.exp(e.deltaY * 0.001))),
        }));
      }}
    >
      <Canvas
        shadows
        dpr={[1, 2]}
        frameloop={tabVisible ? "always" : "never"}
        camera={{ position: [3, 8, 10], fov: 34, near: 0.1, far: 200 }}
      >
        <color key={palette.sceneBg} attach="background" args={[palette.sceneBg]} />
        <StudioEnvironment intensity={palette.isLight ? 0.55 : 0.38} />
        <directionalLight
          position={[-5, 12, 6]}
          intensity={palette.isLight ? 1.7 : 1.45}
          castShadow
          shadow-mapSize={[2048, 2048]}
          shadow-bias={-0.0004}
          shadow-normalBias={0.02}
        >
          <orthographicCamera attach="shadow-camera" args={[-14, 14, 14, -14, 0.5, 40]} />
        </directionalLight>
        <mesh rotation={[-Math.PI / 2, 0, 0]} position={[0, -0.002, 0]} receiveShadow>
          <planeGeometry args={[120, 120]} />
          <shadowMaterial transparent opacity={palette.isLight ? 0.2 : 0.55} />
        </mesh>
        <gridHelper
          key={palette.scheme}
          args={[60, 60, palette.gridSecondary, palette.gridSecondary]}
          position={[0, -0.006, 0]}
        />

        <CameraRig visible={visible} focused={focused} orbit={orbit} />
        <LabelProjector anchors={anchors} nodes={labelNodes} />

        {visible.map((item) => (
          <Part
            key={item.el.id}
            item={item}
            color={safeColor(item.el.color)}
            isHighlighted={highlightedIds.has(item.el.id)}
            isPowered={
              item.el.kind === "led" || item.model === "led"
                ? highlightedIds.has(item.el.id) ||
                  visibleLinks.some(
                    ({ conn }) =>
                      activeConnIds.has(conn.id) &&
                      (conn.to_id === item.el.id || conn.from_id === item.el.id)
                  )
                : false
            }
            palette={palette}
          />
        ))}
        {visibleLinks.map((link) => (
          <Cable
            key={link.conn.id}
            link={link}
            color={safeColor(link.conn.color)}
            isActive={activeConnIds.has(link.conn.id) || highlightedIds.has(link.conn.id)}
          />
        ))}
      </Canvas>

      <div className="artifact-labels" aria-hidden="true">
        {visible.map(({ el }) => (
          <div
            key={el.id}
            ref={register(el.id)}
            className={`artifact-label ${highlightedIds.has(el.id) ? "is-active" : ""}`}
          >
            <strong>{el.label}</strong>
            {el.sublabel && <span>{el.sublabel}</span>}
          </div>
        ))}
        {visibleLinks
          .filter(({ conn }) => activeConnIds.has(conn.id) || highlightedIds.has(conn.id))
          .map(({ conn }) => (
            <div
              key={conn.id}
              ref={register(conn.id)}
              className="artifact-label artifact-label--link"
            >
              {connectionText(conn)}
            </div>
          ))}
      </div>
      {!interacted && (
        <div className="artifact-3d-hint">Glisser pour pivoter · Molette pour zoomer</div>
      )}
    </div>
  );
}
