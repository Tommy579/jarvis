import { useCallback, useEffect, useRef, type RefObject } from "react";
import type { PanZoomTransform } from "./useGraphPanZoom";

export interface ReactiveGraphNode {
  id: string;
  x: number;
  y: number;
  /** Multiplicateur de réactivité (0 = fixe, 1 = réactivité maximale des sous-agents). */
  weight: number;
}

export interface ReactiveGraphEdge {
  id: string;
  fromId: string;
  toId: string;
  buildPath: (from: { x: number; y: number }, to: { x: number; y: number }) => string;
}

interface SmoothOffset {
  dx: number;
  dy: number;
}

interface UsePointerReactiveGraphOptions {
  planeRef: RefObject<HTMLDivElement | null>;
  worldRef?: RefObject<HTMLDivElement | null>;
  spotlightRef?: RefObject<HTMLDivElement | null>;
  transformRef?: RefObject<PanZoomTransform>;
  nodes: ReactiveGraphNode[];
  edges: ReactiveGraphEdge[];
  width: number;
  height: number;
  maxDisplacement?: number;
}

function prefersReducedMotion(): boolean {
  if (typeof window === "undefined" || typeof window.matchMedia !== "function") {
    return false;
  }
  return window.matchMedia("(prefers-reduced-motion: reduce)").matches;
}

/**
 * Réactivité subtile, organique et sans rebond parasite (interpolation exponentielle lisse C1)
 * compatible avec le déplacement et le zoom de la carte.
 */
export function usePointerReactiveGraph({
  planeRef,
  worldRef,
  spotlightRef,
  transformRef,
  nodes,
  edges,
  width,
  height,
  maxDisplacement = 6,
}: UsePointerReactiveGraphOptions) {
  const nodeElsRef = useRef<Map<string, HTMLElement>>(new Map());
  const edgeElsRef = useRef<Map<string, SVGPathElement[]>>(new Map());
  const particleElsRef = useRef<Map<string, HTMLElement>>(new Map());
  const offsetsRef = useRef<Map<string, SmoothOffset>>(new Map());
  const lastNodeWriteRef = useRef<Map<string, string>>(new Map());
  const lastEdgeWriteRef = useRef<Map<string, string>>(new Map());
  const nodeRefCallbacksRef = useRef<Map<string, (el: HTMLElement | null) => void>>(new Map());
  const edgeRefCallbacksRef = useRef<Map<string, (el: SVGGElement | null) => void>>(new Map());
  const particleRefCallbacksRef = useRef<Map<string, (el: HTMLElement | null) => void>>(new Map());
  const pointerRef = useRef<{ x: number; y: number } | null>(null);
  const rectRef = useRef<{ left: number; top: number; width: number; height: number } | null>(null);
  const rafRef = useRef<number | null>(null);
  const lastTsRef = useRef<number>(0);

  const nodesRef = useRef(nodes);
  const edgesRef = useRef(edges);
  const sizeRef = useRef({ width, height, maxDisplacement });
  nodesRef.current = nodes;
  edgesRef.current = edges;
  sizeRef.current = { width, height, maxDisplacement };

  const applyFrameToDom = useCallback(() => {
    const offsets = offsetsRef.current;
    const lastNodeWrites = lastNodeWriteRef.current;
    const lastEdgeWrites = lastEdgeWriteRef.current;
    const nodeById = new Map<string, ReactiveGraphNode>();

    for (const node of nodesRef.current) {
      nodeById.set(node.id, node);
      const off = offsets.get(node.id);
      const el = nodeElsRef.current.get(node.id);
      if (el) {
        const dxStr = `${(off ? off.dx : 0).toFixed(2)}px`;
        const dyStr = `${(off ? off.dy : 0).toFixed(2)}px`;
        const sig = `${dxStr}|${dyStr}`;
        if (lastNodeWrites.get(node.id) !== sig) {
          lastNodeWrites.set(node.id, sig);
          el.style.setProperty("--dx", dxStr);
          el.style.setProperty("--dy", dyStr);
        }
      }
    }

    for (const edge of edgesRef.current) {
      const paths = edgeElsRef.current.get(edge.id);
      if (!paths || paths.length === 0) continue;
      const fromNode = nodeById.get(edge.fromId);
      const toNode = nodeById.get(edge.toId);
      if (!fromNode || !toNode) continue;
      const fromOff = offsets.get(edge.fromId);
      const toOff = offsets.get(edge.toId);
      const nextD = edge.buildPath(
        {
          x: fromNode.x + (fromOff?.dx ?? 0),
          y: fromNode.y + (fromOff?.dy ?? 0),
        },
        {
          x: toNode.x + (toOff?.dx ?? 0),
          y: toNode.y + (toOff?.dy ?? 0),
        }
      );
      if (lastEdgeWrites.get(edge.id) !== nextD) {
        lastEdgeWrites.set(edge.id, nextD);
        for (const pathEl of paths) {
          pathEl.setAttribute("d", nextD);
        }
        const particleEl = particleElsRef.current.get(edge.id);
        if (particleEl) {
          particleEl.style.offsetPath = `path("${nextD}")`;
        }
      }
    }
  }, []);

  const stepSmoothing = useCallback(
    (ts: number) => {
      rafRef.current = null;
      if (planeRef.current?.dataset.panning === "true") {
        lastTsRef.current = 0;
        return;
      }
      const prevTs = lastTsRef.current || ts;
      lastTsRef.current = ts;
      const dt = Math.min(0.05, Math.max(0.004, (ts - prevTs) / 1000));

      const { maxDisplacement: maxPush } = sizeRef.current;
      const isFarZoom = worldRef?.current?.dataset.zoomLevel === "far";
      const ptr = isFarZoom ? null : pointerRef.current;
      const radius = 250;
      // Lissage exponentiel doux (aucune oscillation, mouvement velouté et naturel)
      const alpha = 1 - Math.exp(-dt * 8.5);

      const offsets = offsetsRef.current;
      const targets = new Map<string, { tx: number; ty: number }>();

      for (const node of nodesRef.current) {
        let tx = 0;
        let ty = 0;
        if (ptr && node.weight > 0) {
          const rx = node.x - ptr.x;
          const ry = node.y - ptr.y;
          const dist = Math.hypot(rx, ry);
          if (dist > 0.01 && dist < radius) {
            const u = dist / radius;
            // Courbe en cloche C1 : nulle à u=0 et u=1, sommet doux à u=1/3, zéro saut
            const bell = 6.75 * u * (1 - u) * (1 - u);
            const strength = bell * maxPush * node.weight;
            tx = (rx / dist) * strength;
            ty = (ry / dist) * strength;
          }
        }
        targets.set(node.id, { tx, ty });
      }

      // Couplage léger le long des liens connectés
      for (const edge of edgesRef.current) {
        const fromT = targets.get(edge.fromId);
        const toT = targets.get(edge.toId);
        if (fromT && toT) {
          const fx = fromT.tx;
          const fy = fromT.ty;
          fromT.tx += toT.tx * 0.14;
          fromT.ty += toT.ty * 0.14;
          toT.tx += fx * 0.14;
          toT.ty += fy * 0.14;
        }
      }

      let moving = false;
      for (const node of nodesRef.current) {
        let off = offsets.get(node.id);
        if (!off) {
          off = { dx: 0, dy: 0 };
          offsets.set(node.id, off);
        }
        const t = targets.get(node.id) ?? { tx: 0, ty: 0 };
        off.dx += (t.tx - off.dx) * alpha;
        off.dy += (t.ty - off.dy) * alpha;

        if (Math.abs(t.tx - off.dx) > 0.04 || Math.abs(t.ty - off.dy) > 0.04) {
          moving = true;
        } else {
          off.dx = t.tx;
          off.dy = t.ty;
        }
      }

      applyFrameToDom();

      if (moving) {
        rafRef.current = window.requestAnimationFrame(stepSmoothing);
      } else {
        lastTsRef.current = 0;
      }
    },
    [applyFrameToDom, planeRef]
  );

  const ensureRunning = useCallback(() => {
    if (prefersReducedMotion()) return;
    if (rafRef.current === null) {
      lastTsRef.current = 0;
      rafRef.current = window.requestAnimationFrame(stepSmoothing);
    }
  }, [stepSmoothing]);

  useEffect(() => {
    const validIds = new Set(nodes.map((n) => n.id));
    for (const id of Array.from(offsetsRef.current.keys())) {
      if (!validIds.has(id)) {
        offsetsRef.current.delete(id);
      }
    }
    applyFrameToDom();
  }, [nodes, edges, applyFrameToDom]);

  useEffect(() => {
    const plane = planeRef.current;
    if (!plane) return;

    const updateRect = () => {
      const r = plane.getBoundingClientRect();
      rectRef.current = { left: r.left, top: r.top, width: r.width, height: r.height };
    };
    updateRect();

    let ro: ResizeObserver | null = null;
    if (typeof ResizeObserver !== "undefined") {
      ro = new ResizeObserver(updateRect);
      ro.observe(plane);
    }

    const onPointerMove = (e: PointerEvent) => {
      if (prefersReducedMotion() || plane.dataset.panning === "true") return;
      let rect = rectRef.current;
      if (!rect || rect.width <= 0 || rect.height <= 0) {
        updateRect();
        rect = rectRef.current;
      }
      if (!rect || rect.width <= 0 || rect.height <= 0) return;

      const localX = e.clientX - rect.left;
      const localY = e.clientY - rect.top;
      if (spotlightRef?.current) {
        spotlightRef.current.style.transform = `translate3d(${(localX - 260).toFixed(1)}px, ${(localY - 260).toFixed(1)}px, 0)`;
      }
      if (plane.dataset.pointerActive !== "true") {
        plane.dataset.pointerActive = "true";
      }

      const tf = transformRef?.current;
      if (tf) {
        pointerRef.current = {
          x: (localX - tf.panX) / tf.zoom,
          y: (localY - tf.panY) / tf.zoom,
        };
      } else {
        const { width: w, height: h } = sizeRef.current;
        pointerRef.current = {
          x: (localX / rect.width) * w,
          y: (localY / rect.height) * h,
        };
      }
      ensureRunning();
    };

    const settleOffsetsIfNeeded = () => {
      for (const off of offsetsRef.current.values()) {
        if (Math.abs(off.dx) > 0.01 || Math.abs(off.dy) > 0.01) {
          ensureRunning();
          return;
        }
      }
    };

    const onPointerLeave = () => {
      pointerRef.current = null;
      delete plane.dataset.pointerActive;
      settleOffsetsIfNeeded();
    };

    const onPointerFinish = () => {
      if (plane.dataset.panning === "true" || pointerRef.current !== null) {
        settleOffsetsIfNeeded();
      }
    };

    plane.addEventListener("pointermove", onPointerMove, { passive: true });
    plane.addEventListener("pointerleave", onPointerLeave, { passive: true });
    window.addEventListener("pointerup", onPointerFinish, { passive: true });
    window.addEventListener("pointercancel", onPointerFinish, { passive: true });
    window.addEventListener("scroll", updateRect, { passive: true });

    return () => {
      plane.removeEventListener("pointermove", onPointerMove);
      plane.removeEventListener("pointerleave", onPointerLeave);
      window.removeEventListener("pointerup", onPointerFinish);
      window.removeEventListener("pointercancel", onPointerFinish);
      window.removeEventListener("scroll", updateRect);
      ro?.disconnect();
      if (rafRef.current !== null) {
        window.cancelAnimationFrame(rafRef.current);
        rafRef.current = null;
      }
    };
  }, [planeRef, spotlightRef, transformRef, ensureRunning]);

  const registerNodeRef = useCallback((id: string) => {
    let cb = nodeRefCallbacksRef.current.get(id);
    if (!cb) {
      cb = (el: HTMLElement | null) => {
        if (el) {
          nodeElsRef.current.set(id, el);
          const off = offsetsRef.current.get(id);
          if (off) {
            const dxStr = `${off.dx.toFixed(2)}px`;
            const dyStr = `${off.dy.toFixed(2)}px`;
            lastNodeWriteRef.current.set(id, `${dxStr}|${dyStr}`);
            el.style.setProperty("--dx", dxStr);
            el.style.setProperty("--dy", dyStr);
          }
        } else {
          nodeElsRef.current.delete(id);
          lastNodeWriteRef.current.delete(id);
        }
      };
      nodeRefCallbacksRef.current.set(id, cb);
    }
    return cb;
  }, []);

  const registerEdgeGroupRef = useCallback((id: string) => {
    let cb = edgeRefCallbacksRef.current.get(id);
    if (!cb) {
      cb = (el: SVGGElement | null) => {
        if (el) {
          const paths = Array.from(el.querySelectorAll<SVGPathElement>("path"));
          edgeElsRef.current.set(id, paths);
        } else {
          edgeElsRef.current.delete(id);
          lastEdgeWriteRef.current.delete(id);
        }
      };
      edgeRefCallbacksRef.current.set(id, cb);
    }
    return cb;
  }, []);

  const registerParticleRef = useCallback((id: string) => {
    let cb = particleRefCallbacksRef.current.get(id);
    if (!cb) {
      cb = (el: HTMLElement | null) => {
        if (el) {
          particleElsRef.current.set(id, el);
          const cachedD = lastEdgeWriteRef.current.get(id);
          if (cachedD) {
            el.style.offsetPath = `path("${cachedD}")`;
          }
        } else {
          particleElsRef.current.delete(id);
        }
      };
      particleRefCallbacksRef.current.set(id, cb);
    }
    return cb;
  }, []);

  return { registerNodeRef, registerEdgeGroupRef, registerParticleRef };
}
