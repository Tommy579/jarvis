import { Component, lazy, Suspense, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";
import { apiClient } from "../../api/client";
import { useColorScheme } from "../../lib/colorScheme";
import { layoutBrainGraphWithHierarchy } from "../../lib/brainLayout";
import type { MemoryGraph, MemoryGraphNode } from "../../types/generated";
import { Icon } from "../Icon";
import { QueryErrorBanner } from "../QueryErrorBanner";
import { EmptyState, Skeleton } from "../ui";
import { ENTITY_TYPES, TYPE_LABELS, typeColor, typeLabel } from "./brainPalette";

const BrainScene = lazy(() => import("./BrainScene").then((m) => ({ default: m.BrainScene })));

function hasWebGL(): boolean {
  if (typeof window === "undefined") return false;
  if (new URLSearchParams(window.location.search).get("fallback2d") === "1") return false;
  try {
    const canvas = document.createElement("canvas");
    const gl = canvas.getContext("webgl2") || canvas.getContext("webgl");
    if (!gl) return false;
    gl.getExtension("WEBGL_lose_context")?.loseContext();
    return true;
  } catch {
    return false;
  }
}

function prefersReducedMotion(): boolean {
  return typeof window !== "undefined" && !!window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
}

class SceneBoundary extends Component<{ fallback: ReactNode; children: ReactNode }, { failed: boolean }> {
  state = { failed: false };
  static getDerivedStateFromError() {
    return { failed: true };
  }
  render() {
    return this.state.failed ? this.props.fallback : this.props.children;
  }
}

function normalize(s: string): string {
  return s
    .normalize("NFD")
    .replace(/[̀-ͯ]/g, "")
    .toLowerCase()
    .trim();
}

function relationText(relation: string): string {
  return relation.replace(/_/g, " ");
}

function neighborsOf(graph: MemoryGraph, id: string | null): Set<string> {
  const out = new Set<string>();
  if (!id) return out;
  for (const e of graph.edges) {
    if (e.source === id) out.add(e.target);
    if (e.target === id) out.add(e.source);
  }
  return out;
}

function TypeDot({ type }: { type: string }) {
  const { resolved } = useColorScheme();
  return <span className="brain-dot" style={{ background: typeColor(type, resolved) }} aria-hidden="true" />;
}

function EntityCard({ id, onOpen, onClose }: { id: string; onOpen: (id: string) => void; onClose: () => void }) {
  const card = useQuery({
    queryKey: ["memory-entity", id],
    queryFn: () => apiClient.getMemoryEntity(id),
  });
  const outgoing = card.data?.links.filter((l) => l.direction === "out") ?? [];
  const incoming = card.data?.links.filter((l) => l.direction === "in") ?? [];

  return (
    <div className="brain-card">
      <button type="button" className="btn btn--ghost btn--sm brain-card__back" onClick={onClose}>
        <Icon name="chevron" size={14} style={{ transform: "rotate(180deg)" }} />
        Toutes les fiches
      </button>
      <QueryErrorBanner query={card} fallback="Impossible d'ouvrir cette fiche." />
      {card.isLoading && <Skeleton lines={4} />}
      {card.data && (
        <>
          <header className="brain-card__head">
            <h3 className="brain-card__name">{card.data.name}</h3>
            <p className="brain-card__type">
              <TypeDot type={card.data.type} />
              <span>
                {typeLabel(card.data.type)}
                {card.data.aliases.length > 0 && `, aussi appelé ${card.data.aliases.join(", ")}`}
              </span>
            </p>
          </header>
          {card.data.summary && <p className="brain-card__summary">{card.data.summary}</p>}

          <section aria-label="Ce que Jarvis sait">
            <h4 className="brain-card__subhead">Ce que Jarvis sait</h4>
            {card.data.facts.length === 0 ? (
              <p className="brain-card__empty">Aucun fait sur cette fiche pour l'instant.</p>
            ) : (
              <ul className="brain-card__facts">
                {card.data.facts.map((f) => (
                  <li key={f.id}>{f.text}</li>
                ))}
              </ul>
            )}
          </section>

          {(outgoing.length > 0 || incoming.length > 0) && (
            <section aria-label="Liens">
              <h4 className="brain-card__subhead">Liens</h4>
              <ul className="brain-card__links">
                {outgoing.map((l) => (
                  <li key={`o-${l.relation}-${l.entity_id}`}>
                    <span className="brain-card__rel">{relationText(l.relation)}</span>
                    <button type="button" className="brain-link" onClick={() => onOpen(l.entity_id)}>
                      <TypeDot type={l.type} />
                      {l.name}
                    </button>
                  </li>
                ))}
                {incoming.map((l) => (
                  <li key={`i-${l.relation}-${l.entity_id}`}>
                    <button type="button" className="brain-link" onClick={() => onOpen(l.entity_id)}>
                      <TypeDot type={l.type} />
                      {l.name}
                    </button>
                    <span className="brain-card__rel">{relationText(l.relation)} cette fiche</span>
                  </li>
                ))}
              </ul>
            </section>
          )}
        </>
      )}
    </div>
  );
}

function EntityIndex({
  nodes,
  onOpen,
  onHover,
}: {
  nodes: MemoryGraphNode[];
  onOpen: (id: string) => void;
  onHover: (id: string | null) => void;
}) {
  if (nodes.length === 0) {
    return <p className="brain-card__empty">Aucune fiche ne correspond. Essaie un autre nom ou réactive un type.</p>;
  }
  return (
    <div className="brain-index">
      {ENTITY_TYPES.map((type) => {
        const group = nodes.filter((n) => n.type === type);
        if (group.length === 0) return null;
        return (
          <section key={type} aria-label={TYPE_LABELS[type].many}>
            <h4 className="brain-card__subhead">
              {TYPE_LABELS[type].many}
              <span className="brain-index__count">{group.length}</span>
            </h4>
            <ul>
              {group.map((n) => (
                <li key={n.id}>
                  <button
                    type="button"
                    className="brain-link"
                    onClick={() => onOpen(n.id)}
                    onMouseEnter={() => onHover(n.id)}
                    onMouseLeave={() => onHover(null)}
                    onFocus={() => onHover(n.id)}
                    onBlur={() => onHover(null)}
                  >
                    <TypeDot type={n.type} />
                    {n.name}
                  </button>
                </li>
              ))}
            </ul>
          </section>
        );
      })}
    </div>
  );
}

export function BrainView() {
  const { resolved } = useColorScheme();
  const graphQuery = useQuery({
    queryKey: ["memory-graph"],
    queryFn: () => apiClient.getMemoryGraph(),
  });
  const [webgl] = useState(hasWebGL);
  const [reducedMotion] = useState(prefersReducedMotion);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [hoveredId, setHoveredId] = useState<string | null>(null);
  const [search, setSearch] = useState("");
  const [hiddenTypes, setHiddenTypes] = useState<Set<string>>(new Set());
  const labelLayer = useRef<HTMLDivElement>(null);

  const graph = graphQuery.data;
  const layout = useMemo(() => (graph ? layoutBrainGraphWithHierarchy(graph) : null), [graph]);
  const positions = useMemo(() => layout?.positions ?? new Map(), [layout]);
  const hierarchy = useMemo(() => layout?.hierarchy ?? new Map(), [layout]);
  const spores = useMemo(() => layout?.spores ?? [], [layout]);
  const presentTypes = useMemo(
    () => ENTITY_TYPES.filter((t) => graph?.nodes.some((n) => n.type === t)),
    [graph],
  );
  const visibleNodes = useMemo(
    () =>
      (graph?.nodes ?? [])
        .filter((n) => !hiddenTypes.has(n.type) || n.id === selectedId)
        .sort((a, b) => a.name.localeCompare(b.name, "fr")),
    [graph, hiddenTypes, selectedId],
  );
  const visibleIds = useMemo(() => new Set(visibleNodes.map((n) => n.id)), [visibleNodes]);
  const query = normalize(search);
  const matchIds = useMemo(() => {
    if (!query) return null;
    return new Set(visibleNodes.filter((n) => normalize(n.name).includes(query)).map((n) => n.id));
  }, [visibleNodes, query]);
  const listed = matchIds ? visibleNodes.filter((n) => matchIds.has(n.id)) : visibleNodes;
  const neighborIds = useMemo(() => (graph ? neighborsOf(graph, selectedId) : new Set<string>()), [graph, selectedId]);

  const labelIds = useMemo(() => {
    if (!graph) return [];
    const ids = new Set<string>();
    for (const n of graph.nodes) if (n.type === "soi") ids.add(n.id);
    if (selectedId) {
      ids.add(selectedId);
      for (const id of neighborIds) ids.add(id);
      for (const [id, meta] of hierarchy) {
        if (meta.parentId === selectedId) ids.add(id);
      }
    } else if (matchIds) {
      for (const id of [...matchIds].slice(0, 14)) ids.add(id);
    } else {
      const topPrimary = graph.nodes
        .filter(
          (n) =>
            (hierarchy.get(n.id)?.depth ?? 0) === 0 &&
            (n.type === "projet" || n.type === "personne"),
        )
        .sort(
          (a, b) =>
            b.importance * 4 +
            b.fact_count +
            b.mention_count -
            (a.importance * 4 + a.fact_count + a.mention_count) || a.id.localeCompare(b.id),
        )
        .slice(0, 20);
      for (const n of topPrimary) ids.add(n.id);
      for (const n of graph.nodes) {
        const meta = hierarchy.get(n.id);
        if (meta && meta.depth > 0 && meta.parentId && visibleIds.has(meta.parentId)) {
          ids.add(n.id);
        }
      }
    }
    if (hoveredId) ids.add(hoveredId);
    return [...ids].filter((id) => visibleIds.has(id));
  }, [graph, hierarchy, selectedId, neighborIds, matchIds, hoveredId, visibleIds]);
  const nameOf = useMemo(() => new Map((graph?.nodes ?? []).map((n) => [n.id, n])), [graph]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setSelectedId(null);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const toggleType = (type: string) =>
    setHiddenTypes((prev) => {
      const next = new Set(prev);
      if (next.has(type)) next.delete(type);
      else next.add(type);
      return next;
    });

  if (graphQuery.isLoading) return <Skeleton lines={6} />;
  if (graphQuery.isError || !graph) {
    return <QueryErrorBanner query={graphQuery} fallback="Impossible de charger le cerveau de Jarvis." />;
  }
  if (graph.nodes.length === 0) {
    return (
      <EmptyState title="Le cerveau est encore vide">
        Parle à Jarvis de tes projets, des outils que tu utilises et des gens qui comptent : chaque fiche apparaîtra ici,
        reliée aux autres.
      </EmptyState>
    );
  }

  const listFallback = (
    <p className="brain-stage__note">
      La vue 3D n'est pas disponible sur cet appareil. Les fiches restent consultables dans la liste.
    </p>
  );

  return (
    <div className={`brain${webgl ? "" : " brain--flat"}`}>
      <div className="brain__toolbar">
        <label className="brain__search">
          <Icon name="search" size={15} aria-hidden="true" />
          <input
            type="search"
            className="input"
            placeholder="Chercher une fiche"
            aria-label="Chercher une fiche"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
          />
        </label>
        <div className="brain__types" role="group" aria-label="Types de fiches affichés">
          {presentTypes.map((t) => (
            <button
              key={t}
              type="button"
              className="brain-chip"
              aria-pressed={!hiddenTypes.has(t)}
              onClick={() => toggleType(t)}
            >
              <TypeDot type={t} />
              {TYPE_LABELS[t].many}
            </button>
          ))}
        </div>
      </div>

      <div className="brain__body">
        {webgl && (
          <div className="brain-stage">
            <SceneBoundary fallback={listFallback}>
              <Suspense fallback={<div className="brain-stage__loading" aria-hidden="true" />}>
                <BrainScene
                  graph={graph}
                  positions={positions}
                  hierarchy={hierarchy}
                  spores={spores}
                  scheme={resolved}
                  visibleIds={visibleIds}
                  selectedId={selectedId}
                  hoveredId={hoveredId}
                  matchIds={matchIds}
                  neighborIds={neighborIds}
                  labelIds={labelIds}
                  labelLayer={labelLayer}
                  reducedMotion={reducedMotion}
                  onSelect={setSelectedId}
                  onHover={setHoveredId}
                />
              </Suspense>
            </SceneBoundary>
            <div className="brain-labels" ref={labelLayer} aria-hidden="true">
              {labelIds.map((id) => {
                const n = nameOf.get(id);
                if (!n) return null;
                const isSub = (hierarchy.get(id)?.depth ?? 0) > 0;
                return (
                  <span
                    key={id}
                    data-label-id={id}
                    className={`brain-label${id === selectedId ? " is-selected" : ""}${n.type === "soi" ? " is-self" : ""}${isSub ? " is-sub" : ""}`}
                  >
                    {n.name}
                  </span>
                );
              })}
            </div>
            <p className="brain-stage__legend">
              {graph.nodes.length} fiches, {graph.edges.length} liens. Glisser pour tourner, clic droit ou Maj pour
              déplacer, molette ou double-clic pour zoomer vers un endroit et déployer ses sous-nœuds.
            </p>
          </div>
        )}

        <aside className="brain-panel" aria-label={selectedId ? "Fiche" : "Liste des fiches"}>
          {!webgl && listFallback}
          {selectedId ? (
            <EntityCard id={selectedId} onOpen={setSelectedId} onClose={() => setSelectedId(null)} />
          ) : (
            <EntityIndex nodes={listed} onOpen={setSelectedId} onHover={setHoveredId} />
          )}
        </aside>
      </div>
    </div>
  );
}
