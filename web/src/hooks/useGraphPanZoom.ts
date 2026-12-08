import { useCallback, useEffect, useRef, useState, type RefObject } from "react";

export interface PanZoomTransform {
  panX: number;
  panY: number;
  zoom: number;
}

export interface WorldBounds {
  minX: number;
  minY: number;
  maxX: number;
  maxY: number;
}

interface UseGraphPanZoomOptions {
  viewportRef: RefObject<HTMLDivElement | null>;
  worldRef: RefObject<HTMLDivElement | null>;
  gridRef?: RefObject<HTMLDivElement | null>;
  viewportWidth: number;
  viewportHeight: number;
  bounds: WorldBounds;
  defaultCenter?: { x: number; y: number };
  minZoom?: number;
  maxZoom?: number;
  fitPadding?: number;
}

function clamp(value: number, min: number, max: number): number {
  return Math.min(max, Math.max(min, value));
}

function prefersReducedMotion(): boolean {
  if (typeof window === "undefined" || typeof window.matchMedia !== "function") {
    return false;
  }
  return window.matchMedia("(prefers-reduced-motion: reduce)").matches;
}

function deriveZoomLevel(zoom: number): "far" | "mid" | "near" {
  if (zoom < 0.7) return "far";
  if (zoom > 1.3) return "near";
  return "mid";
}

/**
 * Gère le déplacement libre (drag-to-pan), le pincement tactile, le zoom Ctrl+Molette,
 * l'ajustement automatique à la boîte englobante et la caméra animée à 60fps.
 */
export function useGraphPanZoom({
  viewportRef,
  worldRef,
  gridRef,
  viewportWidth,
  viewportHeight,
  bounds,
  defaultCenter,
  minZoom = 0.42,
  maxZoom = 2.4,
  fitPadding = 84,
}: UseGraphPanZoomOptions) {
  const centerX = defaultCenter?.x ?? 0;
  const centerY = defaultCenter?.y ?? 0;
  const transformRef = useRef<PanZoomTransform>({ panX: 0, panY: 0, zoom: 1 });
  const userMovedRef = useRef(false);
  const suppressClickRef = useRef(false);
  const animRafRef = useRef<number | null>(null);
  const [zoomPct, setZoomPct] = useState(100);
  const [isModified, setIsModified] = useState(false);
  const lastZoomPctRef = useRef(100);
  const lastZoomLevelRef = useRef<"far" | "mid" | "near">("mid");
  const lastGridSizeRef = useRef("");
  const isModifiedRef = useRef(false);

  const dimsRef = useRef({ viewportWidth, viewportHeight, bounds, fitPadding, minZoom, maxZoom });
  dimsRef.current = { viewportWidth, viewportHeight, bounds, fitPadding, minZoom, maxZoom };

  const stopAnimation = useCallback(() => {
    if (animRafRef.current !== null) {
      window.cancelAnimationFrame(animRafRef.current);
      animRafRef.current = null;
    }
  }, []);

  const applyTransform = useCallback(
    (next: PanZoomTransform, markModified: boolean) => {
      transformRef.current = next;
      const world = worldRef.current;
      const grid = gridRef?.current;
      if (world) {
        world.style.transform = `translate3d(${next.panX.toFixed(2)}px, ${next.panY.toFixed(2)}px, 0) scale(${next.zoom.toFixed(4)})`;
        const nextLevel = deriveZoomLevel(next.zoom);
        if (lastZoomLevelRef.current !== nextLevel) {
          lastZoomLevelRef.current = nextLevel;
          world.dataset.zoomLevel = nextLevel;
        }
      }
      if (grid) {
        const gridStep = Math.max(12, 26 * next.zoom);
        const gridSizeStr = `${gridStep.toFixed(2)}px ${gridStep.toFixed(2)}px`;
        if (lastGridSizeRef.current !== gridSizeStr) {
          lastGridSizeRef.current = gridSizeStr;
          grid.style.backgroundSize = gridSizeStr;
        }
        const modX = ((next.panX % gridStep) + gridStep) % gridStep;
        const modY = ((next.panY % gridStep) + gridStep) % gridStep;
        grid.style.transform = `translate3d(${modX.toFixed(2)}px, ${modY.toFixed(2)}px, 0)`;
      }
      const nextPct = Math.round(next.zoom * 100);
      if (lastZoomPctRef.current !== nextPct) {
        lastZoomPctRef.current = nextPct;
        setZoomPct(nextPct);
      }
      if (markModified) {
        userMovedRef.current = true;
        if (!isModifiedRef.current) {
          isModifiedRef.current = true;
          setIsModified(true);
        }
      }
    },
    [gridRef, worldRef]
  );

  const animateTo = useCallback(
    (target: PanZoomTransform, durationMs = 320, markModified = true) => {
      stopAnimation();
      if (prefersReducedMotion() || durationMs <= 0) {
        applyTransform(target, markModified);
        return;
      }
      const start = { ...transformRef.current };
      const startTs = performance.now();

      const tick = (now: number) => {
        const elapsed = now - startTs;
        const t = Math.min(1, elapsed / durationMs);
        // Ease-out exponentiel doux
        const ease = t === 1 ? 1 : 1 - Math.pow(2, -10 * t);
        applyTransform(
          {
            panX: start.panX + (target.panX - start.panX) * ease,
            panY: start.panY + (target.panY - start.panY) * ease,
            zoom: start.zoom + (target.zoom - start.zoom) * ease,
          },
          markModified
        );
        if (t < 1) {
          animRafRef.current = window.requestAnimationFrame(tick);
        } else {
          animRafRef.current = null;
        }
      };

      animRafRef.current = window.requestAnimationFrame(tick);
    },
    [applyTransform, stopAnimation]
  );

  const computeFitTransform = useCallback((customBounds?: WorldBounds): PanZoomTransform => {
    const { viewportWidth: vw, viewportHeight: vh, bounds: b, fitPadding: pad, minZoom: mn } =
      dimsRef.current;
    const targetBounds = customBounds ?? b;
    if (vw <= 0 || vh <= 0) {
      return { panX: 0, panY: 0, zoom: 1 };
    }
    const bw = Math.max(120, targetBounds.maxX - targetBounds.minX);
    const bh = Math.max(120, targetBounds.maxY - targetBounds.minY);
    const availW = Math.max(120, vw - pad * 2);
    const availH = Math.max(120, vh - pad * 2);
    const zoom = clamp(Math.min(availW / bw, availH / bh), mn, 1.08);
    const cx = (targetBounds.minX + targetBounds.maxX) / 2;
    const cy = (targetBounds.minY + targetBounds.maxY) / 2;
    return {
      panX: vw / 2 - cx * zoom,
      panY: vh / 2 - cy * zoom,
      zoom,
    };
  }, []);

  // Vue initiale par défaut à 100% centrée sur defaultCenter (Jarvis ou orchestrateur actif) tant que l'utilisateur n'a pas pris la main
  useEffect(() => {
    if (viewportWidth <= 0 || viewportHeight <= 0) return;
    if (!userMovedRef.current) {
      applyTransform(
        {
          panX: viewportWidth / 2 - centerX,
          panY: viewportHeight / 2 - centerY,
          zoom: 1,
        },
        false
      );
    } else {
      applyTransform(transformRef.current, true);
    }
  }, [
    viewportWidth,
    viewportHeight,
    bounds.minX,
    bounds.minY,
    bounds.maxX,
    bounds.maxY,
    centerX,
    centerY,
    applyTransform,
  ]);

  const fitBounds = useCallback(
    (customBounds?: WorldBounds, animate = true) => {
      userMovedRef.current = false;
      if (isModifiedRef.current) {
        isModifiedRef.current = false;
        setIsModified(false);
      }
      const next = computeFitTransform(customBounds);
      if (animate) {
        animateTo(next, 320, false);
      } else {
        applyTransform(next, false);
      }
    },
    [animateTo, applyTransform, computeFitTransform]
  );

  const focusPoint = useCallback(
    (worldX: number, worldY: number, minFocusZoom = 0.92) => {
      const { viewportWidth: vw, viewportHeight: vh, maxZoom: mx } = dimsRef.current;
      if (vw <= 0 || vh <= 0) return;
      const zoom = clamp(Math.max(transformRef.current.zoom, minFocusZoom), minZoom, mx);
      animateTo(
        {
          panX: vw / 2 - worldX * zoom,
          panY: vh / 2 - worldY * zoom,
          zoom,
        },
        320,
        true
      );
    },
    [animateTo, minZoom]
  );

  const zoomByFactor = useCallback(
    (factor: number, anchorX?: number, anchorY?: number) => {
      stopAnimation();
      const prev = transformRef.current;
      const nextZoom = clamp(prev.zoom * factor, minZoom, maxZoom);
      if (Math.abs(nextZoom - prev.zoom) < 0.0005) return;

      const { viewportWidth: vw, viewportHeight: vh } = dimsRef.current;
      const ax = anchorX ?? vw / 2;
      const ay = anchorY ?? vh / 2;

      const worldX = (ax - prev.panX) / prev.zoom;
      const worldY = (ay - prev.panY) / prev.zoom;
      const nextPanX = ax - worldX * nextZoom;
      const nextPanY = ay - worldY * nextZoom;

      applyTransform({ panX: nextPanX, panY: nextPanY, zoom: nextZoom }, true);
    },
    [applyTransform, maxZoom, minZoom, stopAnimation]
  );

  useEffect(() => {
    const viewport = viewportRef.current;
    if (!viewport) return;

    const activePointers = new Map<number, { x: number; y: number }>();
    let dragPointerId: number | null = null;
    let startClientX = 0;
    let startClientY = 0;
    let startPanX = 0;
    let startPanY = 0;
    let dragging = false;
    let pinchStartDist = 0;
    let pinchStartZoom = 1;
    let panRafId: number | null = null;
    let pendingPan: PanZoomTransform | null = null;

    const viewportRectRef = { current: null as { left: number; top: number } | null };
    const updateViewportRect = () => {
      const r = viewport.getBoundingClientRect();
      viewportRectRef.current = { left: r.left, top: r.top };
    };
    updateViewportRect();
    const ro = typeof ResizeObserver !== "undefined" ? new ResizeObserver(updateViewportRect) : null;
    ro?.observe(viewport);

    const flushPendingPan = () => {
      panRafId = null;
      if (pendingPan) {
        const next = pendingPan;
        pendingPan = null;
        applyTransform(next, true);
      }
    };

    const schedulePan = (next: PanZoomTransform) => {
      pendingPan = next;
      if (panRafId === null) {
        panRafId = window.requestAnimationFrame(flushPendingPan);
      }
    };

    const onWheel = (e: WheelEvent) => {
      if (!e.ctrlKey && !e.metaKey) return;
      e.preventDefault();
      updateViewportRect();
      const rect = viewportRectRef.current ?? viewport.getBoundingClientRect();
      const ax = e.clientX - rect.left;
      const ay = e.clientY - rect.top;
      const factor = Math.exp(-e.deltaY * 0.0022);
      zoomByFactor(factor, ax, ay);
    };

    const onPointerDown = (e: PointerEvent) => {
      if (e.button !== 0 && e.button !== 1) return;
      stopAnimation();
      updateViewportRect();
      activePointers.set(e.pointerId, { x: e.clientX, y: e.clientY });

      if (activePointers.size === 2) {
        const pts = Array.from(activePointers.values());
        pinchStartDist = Math.hypot(pts[1].x - pts[0].x, pts[1].y - pts[0].y) || 1;
        pinchStartZoom = transformRef.current.zoom;
        dragging = false;
        dragPointerId = null;
        return;
      }

      dragPointerId = e.pointerId;
      startClientX = e.clientX;
      startClientY = e.clientY;
      startPanX = transformRef.current.panX;
      startPanY = transformRef.current.panY;
      dragging = false;
      suppressClickRef.current = false;
    };

    const onPointerMove = (e: PointerEvent) => {
      if (activePointers.has(e.pointerId)) {
        activePointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
      }

      if (activePointers.size === 2) {
        const pts = Array.from(activePointers.values());
        const dist = Math.hypot(pts[1].x - pts[0].x, pts[1].y - pts[0].y);
        if (pinchStartDist > 0 && dist > 0) {
          const rect = viewportRectRef.current ?? viewport.getBoundingClientRect();
          const midX = (pts[0].x + pts[1].x) / 2 - rect.left;
          const midY = (pts[0].y + pts[1].y) / 2 - rect.top;
          const targetZoom = clamp((dist / pinchStartDist) * pinchStartZoom, minZoom, maxZoom);
          const factor = targetZoom / transformRef.current.zoom;
          zoomByFactor(factor, midX, midY);
        }
        return;
      }

      if (dragPointerId === null || e.pointerId !== dragPointerId) return;
      const dx = e.clientX - startClientX;
      const dy = e.clientY - startClientY;
      if (!dragging && Math.hypot(dx, dy) > 5) {
        dragging = true;
        suppressClickRef.current = true;
        viewport.dataset.panning = "true";
        try {
          viewport.setPointerCapture(e.pointerId);
        } catch {
          // ignore en environnement synthétique (jsdom)
        }
      }
      if (dragging) {
        schedulePan({
          panX: startPanX + dx,
          panY: startPanY + dy,
          zoom: transformRef.current.zoom,
        });
      }
    };

    const finishPointer = (e: PointerEvent) => {
      activePointers.delete(e.pointerId);
      if (dragPointerId !== null && e.pointerId === dragPointerId) {
        if (dragging) {
          if (panRafId !== null) {
            window.cancelAnimationFrame(panRafId);
            flushPendingPan();
          }
          delete viewport.dataset.panning;
          try {
            if (viewport.hasPointerCapture?.(e.pointerId)) {
              viewport.releasePointerCapture(e.pointerId);
            }
          } catch {
            // ignore
          }
        }
        dragPointerId = null;
        dragging = false;
      }
    };

    const onClickCapture = (e: MouseEvent) => {
      if (suppressClickRef.current) {
        suppressClickRef.current = false;
        e.stopPropagation();
        e.preventDefault();
      }
    };

    viewport.addEventListener("wheel", onWheel, { passive: false });
    viewport.addEventListener("pointerdown", onPointerDown);
    window.addEventListener("pointermove", onPointerMove, { passive: true });
    window.addEventListener("pointerup", finishPointer, { passive: true });
    window.addEventListener("pointercancel", finishPointer, { passive: true });
    viewport.addEventListener("click", onClickCapture, true);

    return () => {
      stopAnimation();
      if (panRafId !== null) window.cancelAnimationFrame(panRafId);
      ro?.disconnect();
      viewport.removeEventListener("wheel", onWheel);
      viewport.removeEventListener("pointerdown", onPointerDown);
      window.removeEventListener("pointermove", onPointerMove);
      window.removeEventListener("pointerup", finishPointer);
      window.removeEventListener("pointercancel", finishPointer);
      viewport.removeEventListener("click", onClickCapture, true);
    };
  }, [viewportRef, applyTransform, zoomByFactor, stopAnimation, minZoom, maxZoom]);

  return {
    transformRef,
    zoomPct,
    isModified,
    zoomIn: () => zoomByFactor(1.2),
    zoomOut: () => zoomByFactor(1 / 1.2),
    fitView: () => fitBounds(undefined, true),
    focusPoint,
  };
}
