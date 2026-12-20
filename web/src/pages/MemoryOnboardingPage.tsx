import { useEffect, useState, type FormEvent } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { apiClient } from "../api/client";
import { Icon } from "../components/Icon";
import { QueryErrorBanner } from "../components/QueryErrorBanner";
import { BrainView } from "../components/memory-brain/BrainView";
import { ConfirmButton, EmptyState, Segmented, Skeleton } from "../components/ui";
import { errorMessage, toast } from "../store/useToastStore";
import type {
  MemoryArchiveImportJobStatus,
  MemoryArchiveImportRequest,
  MemoryArchiveImportResult,
  SensitivityLevel,
} from "../types/generated";

const ARCHIVE_PHASE_LABELS: Record<string, string> = {
  extraction: "Extraction des messages de l'archive",
  style: "Apprentissage du style d'expression",
  analyse: "Analyse par le modèle (entités, habitudes, liens)",
  obsidian: "Génération des fiches Obsidian",
  termine: "Terminé",
  annule: "Annulé",
  erreur: "Erreur",
};

function formatDurationFr(seconds: number | null | undefined): string {
  if (seconds == null || !Number.isFinite(seconds) || seconds < 0) return "Calcul en cours...";
  const total = Math.round(seconds);
  if (total < 60) return `${total} s`;
  const mins = Math.floor(total / 60);
  const secs = total % 60;
  return `${mins} min ${secs < 10 ? "0" : ""}${secs} s`;
}

type TabId = "brain" | "facts" | "wiki" | "people" | "review" | "import" | "onboarding";

const CATEGORY_LABELS: Record<string, string> = {
  general: "Général",
  identite: "Identité",
  travail: "Travail",
  rythme: "Rythme",
  gouts: "Goûts",
  preferences: "Préférences",
  habitudes: "Habitudes",
  relations: "Relations",
  famille: "Famille",
  projet: "Projets",
  projets: "Projets",
  personnalite: "Personnalité",
  education: "Éducation",
  lieux: "Lieux",
  organisations: "Organisations",
  sante: "Santé",
  finances: "Finances",
};

function sensitivityBadgeClass(sens: string): string {
  const low = sens.toLowerCase();
  if (low === "très privé" || low === "tres_prive") return "badge badge--danger";
  if (low === "privé" || low === "prive") return "badge badge--warn";
  return "badge";
}

function isGeneratedWikiPage(content: string): boolean {
  return content.slice(0, 400).includes("generated: jarvis");
}

function stripWikiFrontmatter(content: string): string {
  if (!content.startsWith("---")) return content;
  const lines = content.split("\n");
  let idx = 1;
  while (idx < lines.length && lines[idx].trim() !== "---") {
    idx += 1;
  }
  if (idx >= lines.length) return content;
  return lines
    .slice(idx + 1)
    .join("\n")
    .replace(/^\s*\n/, "");
}

export function MemoryOnboardingPage() {
  const qc = useQueryClient();
  const [tab, setTab] = useState<TabId>("brain");
  const [search, setSearch] = useState("");
  const [categoryFilter, setCategoryFilter] = useState("");
  const [sensitivityFilter, setSensitivityFilter] = useState("");
  const [newFactText, setNewFactText] = useState("");
  const [newFactCat, setNewFactCat] = useState("general");
  const [newFactSens, setNewFactSens] = useState<SensitivityLevel>("normal");
  const [editingFactId, setEditingFactId] = useState<string | null>(null);
  const [editingFactText, setEditingFactText] = useState("");
  const [editingFactSens, setEditingFactSens] = useState<SensitivityLevel>("normal");
  const [factsLimit, setFactsLimit] = useState(40);
  const [selectedSlug, setSelectedSlug] = useState("Tom");
  const [wikiSearch, setWikiSearch] = useState("");
  const [wikiDraft, setWikiDraft] = useState<string | null>(null);
  const [wikiPreview, setWikiPreview] = useState(true);
  const [onboardingDrafts, setOnboardingDrafts] = useState<Record<string, string>>({});
  const [expandedModules, setExpandedModules] = useState<Record<string, boolean>>({});
  const [personName, setPersonName] = useState("");
  const [personRelation, setPersonRelation] = useState("");
  const [personBirthday, setPersonBirthday] = useState("");
  const [personContact, setPersonContact] = useState("");
  const [personNotes, setPersonNotes] = useState("");
  const [personSearch, setPersonSearch] = useState("");
  const [peopleLimit, setPeopleLimit] = useState(40);
  const [archiveFile, setArchiveFile] = useState<File | null>(null);
  const [archiveLocalPath, setArchiveLocalPath] = useState("");
  const [archiveSource, setArchiveSource] =
    useState<NonNullable<MemoryArchiveImportRequest["source"]>>("auto");
  const [archiveOwner, setArchiveOwner] = useState("Tom");
  const [archiveMaxChunks, setArchiveMaxChunks] = useState(40);
  const [archiveUseLlm, setArchiveUseLlm] = useState(true);
  const [archiveDryRun, setArchiveDryRun] = useState(false);
  const [archiveBusy, setArchiveBusy] = useState(false);
  const [archiveJob, setArchiveJob] = useState<MemoryArchiveImportJobStatus | null>(null);
  const [archiveResult, setArchiveResult] = useState<MemoryArchiveImportResult | null>(null);

  const factsQuery = useQuery({
    queryKey: ["facts", search, categoryFilter, sensitivityFilter],
    queryFn: () =>
      apiClient.getFacts({
        q: search || undefined,
        category: categoryFilter || undefined,
        sensitivity: sensitivityFilter || undefined,
      }),
  });

  const reviewQuery = useQuery({
    queryKey: ["facts-review"],
    queryFn: apiClient.getWeeklyReviewFacts,
    enabled: tab === "review",
  });

  const wikiQuery = useQuery({
    queryKey: ["wiki-list"],
    queryFn: apiClient.listWiki,
    enabled: tab === "wiki",
  });

  const peopleQuery = useQuery({
    queryKey: ["people"],
    queryFn: apiClient.getPeople,
    enabled: tab === "people",
  });

  const onboardingQuery = useQuery({
    queryKey: ["onboarding"],
    queryFn: apiClient.getOnboardingStatus,
    enabled: tab === "onboarding",
  });

  const handleAddFact = async (e: FormEvent) => {
    e.preventDefault();
    if (!newFactText.trim()) {
      toast.error("Saisissez le texte du fait avant de l'ajouter.");
      return;
    }
    try {
      await apiClient.createFact({
        subject: "Tom",
        predicate: "note_manuelle",
        object: newFactText.trim().slice(0, 80),
        text: newFactText.trim(),
        category: newFactCat,
        confidence: 0.95,
        source: "web_ui",
        sensitivity: newFactSens,
      });
      setNewFactText("");
      toast.ok("Fait ajouté à la mémoire.");
      await qc.invalidateQueries({ queryKey: ["facts"] });
    } catch (err) {
      toast.error(errorMessage(err));
    }
  };

  const handleExport = async (format: "json" | "md") => {
    try {
      const data = await apiClient.exportMemory();
      const content = format === "json" ? JSON.stringify(data, null, 2) : data.markdown_bundle;
      const blob = new Blob([content], {
        type: format === "json" ? "application/json" : "text/markdown",
      });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `jarvis-memory.${format}`;
      a.click();
      URL.revokeObjectURL(url);
      toast.ok(`Export ${format.toUpperCase()} téléchargé.`);
    } catch (err) {
      toast.error(errorMessage(err));
    }
  };

  useEffect(() => {
    if (!archiveJob || archiveJob.status !== "running") return;
    let cancelled = false;
    const timer = window.setInterval(() => {
      void (async () => {
        try {
          const next = await apiClient.getMemoryArchiveImportStatus(archiveJob.job_id);
          if (cancelled) return;
          setArchiveJob(next);
          if (next.status !== "running") {
            setArchiveBusy(false);
            if (next.result) {
              setArchiveResult(next.result);
            }
            if (next.status === "completed") {
              if (next.result?.dry_run) {
                toast.ok(`Simulation terminée : ${next.messages_loaded} messages détectés.`);
              } else {
                toast.ok(
                  `Import terminé : ${next.facts_created} faits créés, ${next.style_samples} échantillons de style.`
                );
                await Promise.all([
                  qc.invalidateQueries({ queryKey: ["facts"] }),
                  qc.invalidateQueries({ queryKey: ["wiki-list"] }),
                  qc.invalidateQueries({ queryKey: ["people"] }),
                  qc.invalidateQueries({ queryKey: ["memory-graph"] }),
                ]);
              }
            } else if (next.status === "cancelled") {
              toast.ok("Analyse annulée.");
            } else if (next.status === "failed") {
              toast.error(next.error || "Échec de l'analyse.");
            }
          }
        } catch (err) {
          if (!cancelled) {
            setArchiveBusy(false);
            toast.error(errorMessage(err));
          }
        }
      })();
    }, 1000);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [archiveJob, qc]);

  const handleImportArchive = async (e: FormEvent) => {
    e.preventDefault();
    if (!archiveFile && !archiveLocalPath.trim()) {
      toast.error("Sélectionne un fichier/ZIP ou indique un chemin local.");
      return;
    }
    setArchiveBusy(true);
    setArchiveResult(null);
    setArchiveJob(null);
    try {
      let content_base64: string | undefined;
      let filename: string | undefined;
      if (archiveFile) {
        const buf = await archiveFile.arrayBuffer();
        const bytes = new Uint8Array(buf);
        let binary = "";
        const chunkSize = 0x8000;
        for (let i = 0; i < bytes.length; i += chunkSize) {
          binary += String.fromCharCode(...bytes.subarray(i, i + chunkSize));
        }
        content_base64 = btoa(binary);
        filename = archiveFile.name;
      }
      const job = await apiClient.startMemoryArchiveImport({
        filename: filename ?? null,
        content_base64: content_base64 ?? null,
        local_path: !archiveFile ? archiveLocalPath.trim() : null,
        source: archiveSource,
        owner: archiveOwner.trim() || "Tom",
        max_chunks: archiveMaxChunks,
        use_llm: archiveUseLlm,
        dry_run: archiveDryRun,
      });
      setArchiveJob(job);
    } catch (err) {
      setArchiveBusy(false);
      toast.error(errorMessage(err));
    }
  };

  const handleCancelArchive = async () => {
    if (!archiveJob || archiveJob.status !== "running") return;
    try {
      const updated = await apiClient.cancelMemoryArchiveImport(archiveJob.job_id);
      setArchiveJob(updated);
      setArchiveBusy(false);
      toast.ok("Analyse annulée.");
    } catch (err) {
      toast.error(errorMessage(err));
    }
  };

  const activeWikiPage =
    wikiQuery.data?.find((w) => w.slug === selectedSlug) ??
    wikiQuery.data?.find((w) => w.slug === "Tom") ??
    wikiQuery.data?.[0];
  const effectiveWikiText = wikiDraft ?? activeWikiPage?.content ?? "";
  const isActiveWikiGenerated = isGeneratedWikiPage(effectiveWikiText);

  const allFacts = factsQuery.data ?? [];
  const availableCategories = Array.from(
    new Set([
      ...Object.keys(CATEGORY_LABELS),
      ...allFacts.map((f) => f.category).filter(Boolean),
    ])
  ).sort((a, b) => (CATEGORY_LABELS[a] ?? a).localeCompare(CATEGORY_LABELS[b] ?? b, "fr"));
  const visibleFacts = allFacts.slice(0, factsLimit);

  const allPeople = peopleQuery.data ?? [];
  const filteredPeople = personSearch.trim()
    ? allPeople.filter((p) => {
        const q = personSearch.trim().toLowerCase();
        return (
          p.name.toLowerCase().includes(q) ||
          p.relation.toLowerCase().includes(q) ||
          (p.contact_ref ?? "").toLowerCase().includes(q)
        );
      })
    : allPeople;
  const visiblePeople = filteredPeople.slice(0, peopleLimit);

  return (
    <section className="page" aria-label="Mémoire et Onboarding">
      <div className="tabs-bar">
        <Segmented<TabId>
          label="Sections de la mémoire"
          value={tab}
          onChange={setTab}
          options={[
            { value: "brain", label: "Cerveau" },
            { value: "facts", label: "Faits" },
            { value: "wiki", label: "Wiki Markdown" },
            { value: "people", label: "Personnes" },
            { value: "review", label: "Revue hebdomadaire" },
            { value: "import", label: "Importer" },
            { value: "onboarding", label: "Questionnaire" },
          ]}
        />
        <div className="cluster">
          <button type="button" className="btn" onClick={() => handleExport("json")}>
            <Icon name="download" size={15} />
            Export JSON
          </button>
          <button
            type="button"
            className="btn btn--primary"
            onClick={() => handleExport("md")}
          >
            <Icon name="download" size={15} />
            Export Markdown
          </button>
        </div>
      </div>

      {tab === "brain" && <BrainView />}

      {tab === "facts" && (
        <div className="stack">
          <div className="card stack">
            <div className="card__subhead">Ajouter un fait</div>
            <form className="add-fact" onSubmit={handleAddFact}>
              <input
                type="text"
                className="input"
                placeholder="Ex : Préfère les réponses concises le matin"
                aria-label="Nouveau fait"
                value={newFactText}
                onChange={(e) => setNewFactText(e.target.value)}
              />
              <select
                className="select"
                aria-label="Catégorie du nouveau fait"
                value={newFactCat}
                onChange={(e) => setNewFactCat(e.target.value)}
              >
                <option value="general">Général</option>
                <option value="identite">Identité</option>
                <option value="travail">Travail</option>
                <option value="gouts">Goûts</option>
                <option value="sante">Santé</option>
                <option value="finances">Finances</option>
              </select>
              <select
                className="select"
                aria-label="Sensibilité du nouveau fait"
                value={newFactSens}
                onChange={(e) => setNewFactSens(e.target.value as SensitivityLevel)}
              >
                <option value="normal">Normal</option>
                <option value="privé">Privé</option>
                <option value="très privé">Très privé</option>
              </select>
              <button type="submit" className="btn btn--primary" disabled={!newFactText.trim()}>
                <Icon name="plus" size={16} />
                Ajouter
              </button>
            </form>
          </div>

          <div className="card card--flush">
            <div className="card__toolbar">
              <div className="filters">
                <input
                  type="search"
                  className="input input--sm"
                  placeholder="Rechercher un fait…"
                  aria-label="Rechercher un fait"
                  value={search}
                  onChange={(e) => {
                    setSearch(e.target.value);
                    setFactsLimit(40);
                  }}
                />
                <select
                  className="select select--sm"
                  aria-label="Filtrer par catégorie"
                  value={categoryFilter}
                  onChange={(e) => {
                    setCategoryFilter(e.target.value);
                    setFactsLimit(40);
                  }}
                >
                  <option value="">Toutes catégories</option>
                  {availableCategories.map((cat) => (
                    <option key={cat} value={cat}>
                      {CATEGORY_LABELS[cat] ?? cat}
                    </option>
                  ))}
                </select>
                <select
                  className="select select--sm"
                  aria-label="Filtrer par sensibilité"
                  value={sensitivityFilter}
                  onChange={(e) => {
                    setSensitivityFilter(e.target.value);
                    setFactsLimit(40);
                  }}
                >
                  <option value="">Toute sensibilité</option>
                  <option value="normal">Normal</option>
                  <option value="privé">Privé</option>
                  <option value="très privé">Très privé</option>
                </select>
              </div>
              <span className="mono muted" style={{ fontSize: "var(--fs-xs)" }}>
                {allFacts.length} fait{allFacts.length > 1 ? "s" : ""}
              </span>
            </div>
            <QueryErrorBanner
              query={factsQuery}
              fallback="Impossible de charger les faits mémorisés."
            />
            {factsQuery.isLoading && <Skeleton lines={4} />}
            {!factsQuery.isLoading && !factsQuery.isError && allFacts.length === 0 && (
              <EmptyState title="Aucun fait enregistré pour ces critères.">
                Ajoutez un fait ci-dessus ou élargissez la recherche.
              </EmptyState>
            )}
            {visibleFacts.length > 0 && (
              <>
                <ul className="list">
                  {visibleFacts.map((fact) => {
                    const isEditing = editingFactId === fact.id;
                    return (
                      <li key={fact.id} className="row">
                        <div className="row__body">
                          {isEditing ? (
                            <form
                              className="cluster"
                              style={{ flexWrap: "wrap" }}
                              onSubmit={async (e) => {
                                e.preventDefault();
                                if (editingFactText.trim()) {
                                  try {
                                    await apiClient.updateFact(fact.id, {
                                      text: editingFactText.trim(),
                                      sensitivity: editingFactSens,
                                    });
                                    setEditingFactId(null);
                                    toast.ok("Fait modifié.");
                                    qc.invalidateQueries({ queryKey: ["facts"] });
                                    qc.invalidateQueries({ queryKey: ["facts-review"] });
                                  } catch (err) {
                                    toast.error(errorMessage(err));
                                  }
                                }
                              }}
                            >
                              <input
                                type="text"
                                className="input input--sm"
                                style={{ flex: 1, minWidth: 220 }}
                                value={editingFactText}
                                onChange={(e) => setEditingFactText(e.target.value)}
                                autoFocus
                              />
                              <select
                                className="select select--sm"
                                aria-label="Sensibilité du fait"
                                value={editingFactSens}
                                onChange={(e) =>
                                  setEditingFactSens(e.target.value as SensitivityLevel)
                                }
                              >
                                <option value="normal">Normal</option>
                                <option value="privé">Privé</option>
                                <option value="très privé">Très privé</option>
                              </select>
                              <button type="submit" className="btn btn--primary btn--sm">
                                Enregistrer
                              </button>
                              <button
                                type="button"
                                className="btn btn--ghost btn--sm"
                                onClick={() => setEditingFactId(null)}
                              >
                                Annuler
                              </button>
                            </form>
                          ) : (
                            <div>{fact.text}</div>
                          )}
                          <div className="row__meta">
                            <span className="badge">
                              {CATEGORY_LABELS[fact.category] ?? fact.category}
                            </span>
                            <span className={sensitivityBadgeClass(fact.sensitivity)}>
                              {fact.sensitivity}
                            </span>
                            <span className="mono">
                              confiance {Math.round(fact.confidence * 100)}%
                            </span>
                          </div>
                        </div>
                        {!isEditing && (
                          <div className="row__actions">
                            <button
                              type="button"
                              className="btn btn--ghost btn--sm"
                              onClick={() => {
                                setEditingFactId(fact.id);
                                setEditingFactText(fact.text);
                                setEditingFactSens(fact.sensitivity);
                              }}
                            >
                              Éditer
                            </button>
                            <ConfirmButton
                              onConfirm={async () => {
                                try {
                                  await apiClient.deleteFact(fact.id);
                                  toast.ok("Fait archivé.");
                                  qc.invalidateQueries({ queryKey: ["facts"] });
                                  qc.invalidateQueries({ queryKey: ["facts-review"] });
                                } catch (err) {
                                  toast.error(errorMessage(err));
                                }
                              }}
                            />
                          </div>
                        )}
                      </li>
                    );
                  })}
                </ul>
                {allFacts.length > visibleFacts.length && (
                  <div
                    style={{
                      padding: "var(--sp-3)",
                      display: "flex",
                      justifyContent: "center",
                      borderTop: "1px solid var(--line)",
                    }}
                  >
                    <button
                      type="button"
                      className="btn btn--sm"
                      onClick={() => setFactsLimit((n) => n + 40)}
                    >
                      Afficher 40 faits de plus ({allFacts.length - visibleFacts.length} restants)
                    </button>
                  </div>
                )}
              </>
            )}
          </div>
        </div>
      )}

      {tab === "wiki" && (
        <QueryErrorBanner
          query={wikiQuery}
          fallback="Impossible de charger le wiki personnel."
        />
      )}

      {tab === "wiki" && (() => {
        const pages = wikiQuery.data ?? [];
        const q = wikiSearch.trim().toLowerCase();
        const filteredPages = q
          ? pages.filter(
              (p) =>
                p.slug.toLowerCase().includes(q) || p.title.toLowerCase().includes(q)
            )
          : pages;
        const grouped = new Map<string, typeof pages>();
        for (const p of filteredPages) {
          const folder = p.slug.includes("/") ? p.slug.split("/")[0] : "Racine";
          const list = grouped.get(folder) ?? [];
          list.push(p);
          grouped.set(folder, list);
        }
        const displayedWikiText =
          wikiPreview && isActiveWikiGenerated
            ? stripWikiFrontmatter(effectiveWikiText)
            : effectiveWikiText;

        return (
          <div className="wiki">
            <div className="wiki__pages" role="tablist" aria-label="Pages du wiki">
              <input
                type="search"
                className="input input--sm"
                placeholder={`Filtrer (${pages.length} fiches)…`}
                aria-label="Filtrer les fiches wiki"
                value={wikiSearch}
                onChange={(e) => setWikiSearch(e.target.value)}
                style={{ marginBottom: "var(--sp-2)" }}
              />
              {wikiQuery.isLoading && <Skeleton lines={3} />}
              {Array.from(grouped.entries()).map(([folder, items]) => (
                <div key={folder} className="stack" style={{ gap: 2 }}>
                  <div className="wiki__group-label">
                    {folder} ({items.length})
                  </div>
                  {items.map((p) => {
                    const current = (activeWikiPage?.slug ?? selectedSlug) === p.slug;
                    const shortLabel = p.slug.includes("/")
                      ? p.slug.slice(p.slug.indexOf("/") + 1)
                      : p.slug;
                    return (
                      <button
                        key={p.slug}
                        type="button"
                        className="wiki__page"
                        aria-current={current ? "true" : undefined}
                        title={`${p.slug}.md`}
                        onClick={() => {
                          setSelectedSlug(p.slug);
                          setWikiDraft(p.content);
                          if (isGeneratedWikiPage(p.content)) {
                            setWikiPreview(true);
                          }
                        }}
                      >
                        {shortLabel}.md
                      </button>
                    );
                  })}
                </div>
              ))}
            </div>

            <div className="card stack">
              <div className="card__head" style={{ marginBottom: 0, flexWrap: "wrap", gap: "var(--sp-2)" }}>
                <div className="cluster">
                  <label htmlFor="wiki-editor" className="card__title">
                    {activeWikiPage?.slug ?? selectedSlug}.md
                  </label>
                  {isActiveWikiGenerated && (
                    <span className="badge">Générée par Jarvis (lecture seule)</span>
                  )}
                </div>
                <div className="cluster">
                  {!isActiveWikiGenerated && (
                    <>
                      <button
                        type="button"
                        className="btn btn--sm"
                        onClick={() => setWikiPreview((v) => !v)}
                      >
                        {wikiPreview ? "Éditer" : "Aperçu"}
                      </button>
                      <button
                        type="button"
                        className="btn btn--primary btn--sm"
                        onClick={async () => {
                          const slug = activeWikiPage?.slug ?? selectedSlug;
                          try {
                            await apiClient.putWiki(slug, effectiveWikiText);
                            setWikiDraft(null);
                            toast.ok(`Page ${slug}.md enregistrée.`);
                            qc.invalidateQueries({ queryKey: ["wiki-list"] });
                          } catch (err) {
                            toast.error(errorMessage(err));
                          }
                        }}
                      >
                        Enregistrer la page
                      </button>
                    </>
                  )}
                  {isActiveWikiGenerated && (
                    <button
                      type="button"
                      className="btn btn--sm"
                      onClick={() => setWikiPreview((v) => !v)}
                    >
                      {wikiPreview ? "Voir source YAML" : "Aperçu propre"}
                    </button>
                  )}
                </div>
              </div>

              {wikiPreview ? (
                <pre
                  style={{
                    margin: 0,
                    padding: "var(--sp-4)",
                    borderRadius: "var(--r-md)",
                    background: "var(--surface-2)",
                    whiteSpace: "pre-wrap",
                    fontFamily: "var(--font-sans)",
                    lineHeight: 1.6,
                  }}
                >
                  {displayedWikiText}
                </pre>
              ) : (
                <textarea
                  id="wiki-editor"
                  className="textarea wiki__editor"
                  rows={16}
                  readOnly={isActiveWikiGenerated}
                  value={effectiveWikiText}
                  onChange={(e) => setWikiDraft(e.target.value)}
                />
              )}
            </div>
          </div>
        );
      })()}

      {tab === "people" && (
        <div className="stack">
          <form
            className="card stack"
            onSubmit={async (e) => {
              e.preventDefault();
              const cleanName = personName.trim();
              if (!cleanName) {
                toast.error("Saisissez un nom avant d'ajouter une personne.");
                return;
              }
              try {
                await apiClient.createPerson({
                  name: cleanName,
                  relation: personRelation.trim() || "ami",
                  birthday: personBirthday.trim() || null,
                  contact_ref: personContact.trim() || null,
                  notes: personNotes.trim(),
                });
                setPersonName("");
                setPersonRelation("");
                setPersonBirthday("");
                setPersonContact("");
                setPersonNotes("");
                toast.ok(`${cleanName} ajouté aux proches.`);
                qc.invalidateQueries({ queryKey: ["people"] });
              } catch (err) {
                toast.error(errorMessage(err));
              }
            }}
          >
            <h2 className="card__title">Ajouter un proche</h2>
            <div className="grid-2">
              <input
                type="text"
                className="input"
                placeholder="Nom complet"
                aria-label="Nom complet"
                value={personName}
                onChange={(e) => setPersonName(e.target.value)}
              />
              <input
                type="text"
                className="input"
                placeholder="Relation (ex : ami, famille, collegue)"
                aria-label="Relation"
                value={personRelation}
                onChange={(e) => setPersonRelation(e.target.value)}
              />
              <input
                type="text"
                className="input mono"
                placeholder="Anniversaire (YYYY-MM-DD, optionnel)"
                aria-label="Anniversaire"
                value={personBirthday}
                onChange={(e) => setPersonBirthday(e.target.value)}
              />
              <input
                type="text"
                className="input"
                placeholder="Contact (email / telephone)"
                aria-label="Contact"
                value={personContact}
                onChange={(e) => setPersonContact(e.target.value)}
              />
            </div>
            <div className="cluster">
              <input
                type="text"
                className="input"
                style={{ flex: 1 }}
                placeholder="Notes"
                aria-label="Notes"
                value={personNotes}
                onChange={(e) => setPersonNotes(e.target.value)}
              />
              <button type="submit" className="btn btn--primary">
                <Icon name="plus" size={16} />
                Ajouter
              </button>
            </div>
          </form>

          <QueryErrorBanner
            query={peopleQuery}
            fallback="Impossible de charger les personnes enregistrées."
          />
          <div className="card__toolbar" style={{ padding: 0, border: 0 }}>
            <input
              type="search"
              className="input input--sm"
              style={{ maxWidth: 320 }}
              placeholder="Rechercher un proche…"
              aria-label="Rechercher un proche"
              value={personSearch}
              onChange={(e) => {
                setPersonSearch(e.target.value);
                setPeopleLimit(40);
              }}
            />
            <span className="mono muted" style={{ fontSize: "var(--fs-xs)" }}>
              {filteredPeople.length} contact{filteredPeople.length > 1 ? "s" : ""}
            </span>
          </div>
          {peopleQuery.isLoading && <Skeleton lines={3} />}
          <div className="grid-2">
            {visiblePeople.map((person) => (
              <div key={person.id} className="card stack">
                <div className="cluster" style={{ justifyContent: "space-between" }}>
                  <strong>{person.name}</strong>
                  <div className="cluster">
                    <span className="badge">{person.relation}</span>
                    <ConfirmButton
                      onConfirm={async () => {
                        try {
                          await apiClient.deletePerson(person.id);
                          toast.ok(`${person.name} supprimé.`);
                          qc.invalidateQueries({ queryKey: ["people"] });
                        } catch (err) {
                          toast.error(errorMessage(err));
                        }
                      }}
                    />
                  </div>
                </div>
                {person.birthday && (
                  <div className="mono muted" style={{ fontSize: "0.82rem" }}>
                    Anniversaire : {person.birthday}
                  </div>
                )}
                {person.contact_ref && (
                  <div className="mono muted" style={{ fontSize: "0.82rem" }}>
                    {person.contact_ref}
                  </div>
                )}
                {person.notes && <div>{person.notes}</div>}
              </div>
            ))}
          </div>
          {filteredPeople.length > visiblePeople.length && (
            <div style={{ display: "flex", justifyContent: "center" }}>
              <button
                type="button"
                className="btn btn--sm"
                onClick={() => setPeopleLimit((n) => n + 40)}
              >
                Afficher 40 contacts de plus ({filteredPeople.length - visiblePeople.length} restants)
              </button>
            </div>
          )}
        </div>
      )}

      {tab === "review" && (
        <div className="card card--flush">
          <div className="card__head">
            <div>
              <h2 className="card__title">Revue hebdomadaire</h2>
              <p className="card__sub">
                Les 10 faits à la confiance la plus faible sont proposés pour confirmation ou
                suppression.
              </p>
            </div>
          </div>
          <QueryErrorBanner
            query={reviewQuery}
            fallback="Impossible de charger la revue hebdomadaire."
          />
          {(reviewQuery.data ?? []).length === 0 ? (
            reviewQuery.isError ? null : <EmptyState title="Aucun fait à réviser cette semaine." />
          ) : (
            <ul className="list">
              {(reviewQuery.data ?? []).map((fact) => (
                <li key={fact.id} className="row">
                  <div className="row__body">
                    <div>{fact.text}</div>
                    <div className="row__meta">
                      <span className="badge">
                        {CATEGORY_LABELS[fact.category] ?? fact.category}
                      </span>
                      <span className={sensitivityBadgeClass(fact.sensitivity)}>
                        {fact.sensitivity}
                      </span>
                      <span className="mono">
                        confiance {Math.round(fact.confidence * 100)}%
                      </span>
                    </div>
                  </div>
                  <div className="row__actions">
                    <button
                      type="button"
                      className="btn btn--ok btn--sm"
                      onClick={async () => {
                        try {
                          await apiClient.updateFact(fact.id, { confidence: 0.98 });
                          toast.ok("Fait confirmé.");
                          qc.invalidateQueries({ queryKey: ["facts-review"] });
                          qc.invalidateQueries({ queryKey: ["facts"] });
                        } catch (err) {
                          toast.error(errorMessage(err));
                        }
                      }}
                    >
                      Confirmer
                    </button>
                    {fact.sensitivity !== "très privé" && (
                      <button
                        type="button"
                        className="btn btn--ghost btn--sm"
                        onClick={async () => {
                          try {
                            await apiClient.updateFact(fact.id, { sensitivity: "très privé" });
                            toast.ok("Classé en très privé.");
                            qc.invalidateQueries({ queryKey: ["facts-review"] });
                            qc.invalidateQueries({ queryKey: ["facts"] });
                          } catch (err) {
                            toast.error(errorMessage(err));
                          }
                        }}
                      >
                        Très privé
                      </button>
                    )}
                    <ConfirmButton
                      onConfirm={async () => {
                        try {
                          await apiClient.deleteFact(fact.id);
                          toast.ok("Fait supprimé.");
                          qc.invalidateQueries({ queryKey: ["facts-review"] });
                          qc.invalidateQueries({ queryKey: ["facts"] });
                        } catch (err) {
                          toast.error(errorMessage(err));
                        }
                      }}
                    />
                  </div>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}

      {tab === "import" && (
        <div className="stack">
          <div className="card stack">
            <div className="card__subhead">Importer des messages & archives personnelles</div>
            <p className="muted" style={{ fontSize: "var(--fs-sm)", margin: 0 }}>
              Importe un export Instagram (JSON/ZIP), WhatsApp (.txt/.zip), iMessage (chat.db/JSON),
              ChatGPT/Claude (conversations.json) ou des notes (.md/.txt) pour enrichir ton profil
              de style et générer tes fiches Obsidian reliées (hors données très privées).
            </p>
            <form className="stack" onSubmit={handleImportArchive}>
              <div className="stack" style={{ gap: "var(--sp-1)" }}>
                <span style={{ fontSize: "var(--fs-sm)", fontWeight: 500 }}>
                  Fichier ou archive (.zip, .json, .txt, .md, .db — jusqu&apos;à 50 Mo)
                </span>
                <div
                  className="cluster"
                  style={{
                    justifyContent: "space-between",
                    padding: "var(--sp-3)",
                    borderRadius: "var(--radius-md, 10px)",
                    border: "1px dashed var(--line)",
                    background: "var(--surface-2, rgba(255,255,255,0.02))",
                    gap: "var(--sp-3)",
                  }}
                >
                  <div className="cluster" style={{ gap: "var(--sp-3)", minWidth: 0 }}>
                    <label className="btn btn--sm" style={{ cursor: "pointer", margin: 0 }}>
                      <Icon name="upload" size={14} />
                      {archiveFile ? "Changer de fichier" : "Choisir un fichier"}
                      <input
                        type="file"
                        accept=".zip,.json,.txt,.md,.db,.sqlite,.sqlite3"
                        style={{ display: "none" }}
                        onChange={(e) => {
                          const f = e.target.files?.[0] ?? null;
                          setArchiveFile(f);
                          if (f) setArchiveLocalPath("");
                        }}
                      />
                    </label>
                    <span
                      className={archiveFile ? "mono" : "muted"}
                      style={{
                        fontSize: "var(--fs-sm)",
                        overflow: "hidden",
                        textOverflow: "ellipsis",
                        whiteSpace: "nowrap",
                      }}
                    >
                      {archiveFile
                        ? `${archiveFile.name} (${(archiveFile.size / (1024 * 1024)).toFixed(1)} Mo)`
                        : "Aucun fichier sélectionné"}
                    </span>
                  </div>
                  {archiveFile && (
                    <button
                      type="button"
                      className="btn btn--ghost btn--sm"
                      onClick={() => setArchiveFile(null)}
                    >
                      Retirer
                    </button>
                  )}
                </div>
              </div>

              <label className="stack" style={{ gap: "var(--sp-1)" }}>
                <span style={{ fontSize: "var(--fs-sm)", fontWeight: 500 }}>
                  Ou chemin d&apos;un dossier / fichier local sur le PC (pour les gros exports)
                </span>
                <input
                  type="text"
                  className="input mono"
                  placeholder="/home/tom/Téléchargements/instagram-export"
                  value={archiveLocalPath}
                  onChange={(e) => {
                    setArchiveLocalPath(e.target.value);
                    if (e.target.value.trim()) setArchiveFile(null);
                  }}
                />
              </label>

              <div className="import-grid">
                <label className="stack" style={{ gap: "var(--sp-1)" }}>
                  <span style={{ fontSize: "var(--fs-xs)" }}>Source</span>
                  <select
                    className="select"
                    value={archiveSource}
                    onChange={(e) =>
                      setArchiveSource(
                        e.target.value as NonNullable<MemoryArchiveImportRequest["source"]>
                      )
                    }
                  >
                    <option value="auto">Auto-détection</option>
                    <option value="instagram">Instagram (Meta JSON)</option>
                    <option value="whatsapp">WhatsApp (.txt / .zip)</option>
                    <option value="imessage">iMessage (chat.db / JSON)</option>
                    <option value="chatgpt">ChatGPT (conversations.json)</option>
                    <option value="claude">Claude (conversations.json)</option>
                    <option value="notes">Notes (.md / .txt)</option>
                  </select>
                </label>

                <label className="stack" style={{ gap: "var(--sp-1)" }}>
                  <span style={{ fontSize: "var(--fs-xs)" }}>
                    Ton nom d&apos;expéditeur (séparé par virgule)
                  </span>
                  <input
                    type="text"
                    className="input"
                    value={archiveOwner}
                    onChange={(e) => setArchiveOwner(e.target.value)}
                    placeholder="Tom"
                  />
                </label>

                <label className="stack" style={{ gap: "var(--sp-1)" }}>
                  <span style={{ fontSize: "var(--fs-xs)" }}>Blocs max</span>
                  <input
                    type="number"
                    className="input"
                    min={1}
                    max={200}
                    value={archiveMaxChunks}
                    onChange={(e) =>
                      setArchiveMaxChunks(Math.max(1, Math.min(200, Number(e.target.value) || 40)))
                    }
                  />
                </label>
              </div>

              <div className="cluster" style={{ gap: "var(--sp-5)", flexWrap: "wrap" }}>
                <label className="cluster" style={{ gap: "var(--sp-2)", cursor: "pointer" }}>
                  <input
                    type="checkbox"
                    className="switch"
                    checked={archiveUseLlm}
                    onChange={(e) => setArchiveUseLlm(e.target.checked)}
                  />
                  <span style={{ fontSize: "var(--fs-sm)" }}>
                    Extraction intelligente par le modèle (entités, habitudes, liens)
                  </span>
                </label>
                <label className="cluster" style={{ gap: "var(--sp-2)", cursor: "pointer" }}>
                  <input
                    type="checkbox"
                    className="switch"
                    checked={archiveDryRun}
                    onChange={(e) => setArchiveDryRun(e.target.checked)}
                  />
                  <span style={{ fontSize: "var(--fs-sm)" }}>
                    Simulation (dry-run, ne rien enregistrer)
                  </span>
                </label>
              </div>

              <div className="cluster">
                <button type="submit" className="btn btn--primary" disabled={archiveBusy}>
                  {archiveBusy
                    ? "Analyse en cours..."
                    : archiveDryRun
                      ? "Simuler l'import"
                      : "Analyser et importer"}
                </button>
                {archiveJob?.status === "running" && (
                  <button
                    type="button"
                    className="btn btn--ghost"
                    onClick={() => void handleCancelArchive()}
                  >
                    Annuler l&apos;analyse
                  </button>
                )}
              </div>
            </form>

            {archiveJob && (
              <div
                className="card stack"
                style={{
                  background: "var(--surface-2, rgba(255,255,255,0.03))",
                  padding: "var(--sp-3)",
                }}
              >
                <div className="cluster" style={{ justifyContent: "space-between" }}>
                  <strong>
                    {ARCHIVE_PHASE_LABELS[archiveJob.phase] ?? archiveJob.phase} ({archiveJob.progress_pct} %)
                  </strong>
                  <span className="mono muted" style={{ fontSize: "var(--fs-xs)" }}>
                    {archiveJob.status === "running"
                      ? `Temps restant estimé : ${formatDurationFr(archiveJob.eta_seconds)}`
                      : `Durée : ${formatDurationFr(archiveJob.elapsed_seconds)}`}
                  </span>
                </div>
                <div className="progress" aria-label="Progression de l'analyse">
                  <span style={{ width: `${archiveJob.progress_pct}%` }} />
                </div>
                <div
                  className="cluster muted"
                  style={{ gap: "var(--sp-4)", flexWrap: "wrap", fontSize: "var(--fs-xs)" }}
                >
                  {archiveJob.chunks_total > 0 && (
                    <span>
                      Blocs : <strong>{archiveJob.chunks_processed}/{archiveJob.chunks_total}</strong>
                    </span>
                  )}
                  {archiveJob.messages_loaded > 0 && (
                    <span>
                      Messages lus : <strong>{archiveJob.messages_loaded}</strong>
                    </span>
                  )}
                  <span>
                    Faits créés : <strong>{archiveJob.facts_created}</strong>
                  </span>
                  <span>
                    Écoulé : <strong>{formatDurationFr(archiveJob.elapsed_seconds)}</strong>
                  </span>
                </div>
              </div>
            )}

            {archiveResult && (
              <div
                className="card"
                style={{
                  background: "var(--surface-2, rgba(255,255,255,0.03))",
                  padding: "var(--sp-3)",
                }}
              >
                <div style={{ fontWeight: 600, marginBottom: "var(--sp-2)" }}>
                  {archiveResult.dry_run ? "Résultat de la simulation" : "Résultat de l'import"}
                </div>
                <div className="cluster" style={{ gap: "var(--sp-4)", flexWrap: "wrap" }}>
                  <span>Messages lus : <strong>{archiveResult.messages_loaded}</strong></span>
                  <span>Tes messages : <strong>{archiveResult.owner_messages}</strong></span>
                  <span>Conversations : <strong>{archiveResult.conversations}</strong></span>
                  {archiveResult.dry_run ? (
                    <span>Blocs prévus : <strong>{archiveResult.chunks_planned}</strong></span>
                  ) : (
                    <>
                      <span>Style absorbé : <strong>{archiveResult.style_samples}</strong></span>
                      <span>Faits créés : <strong>{archiveResult.facts_created}</strong></span>
                      <span>Entités : <strong>{archiveResult.entities}</strong></span>
                      <span>Liens : <strong>{archiveResult.links}</strong></span>
                    </>
                  )}
                </div>
              </div>
            )}
          </div>
        </div>
      )}

      {tab === "onboarding" && (
        <QueryErrorBanner
          query={onboardingQuery}
          fallback="Impossible de charger le questionnaire de profil."
        />
      )}
      {tab === "onboarding" && onboardingQuery.isLoading && <Skeleton lines={4} />}
      {tab === "onboarding" && onboardingQuery.data && (
        <div className="stack">
          <div className="card stack">
            <div className="cluster" style={{ justifyContent: "space-between" }}>
              <div>
                <strong>
                  Progression : {onboardingQuery.data.completed_modules} /{" "}
                  {onboardingQuery.data.total_modules} modules complétés
                </strong>
              </div>
              {onboardingQuery.data.daily_question && (
                <span className="badge badge--accent">
                  Question du jour : {onboardingQuery.data.daily_question.prompt}
                </span>
              )}
            </div>
            <div className="progress" aria-hidden="true">
              <span
                style={{
                  width: `${
                    onboardingQuery.data.total_modules > 0
                      ? (onboardingQuery.data.completed_modules /
                          onboardingQuery.data.total_modules) *
                        100
                      : 0
                  }%`,
                }}
              />
            </div>
          </div>

          {[...onboardingQuery.data.modules]
            .sort((a, b) => Number(a.completed) - Number(b.completed))
            .map((mod) => {
              const isExpanded = expandedModules[mod.id] ?? !mod.completed;
              return (
                <div key={mod.id} className="card stack">
                  <div className="cluster" style={{ justifyContent: "space-between" }}>
                    <h2 className="card__title">{mod.title}</h2>
                    <div className="cluster">
                      <span className={`badge ${mod.completed ? "badge--ok" : ""}`}>
                        {mod.answered_count}/{mod.total_count} {mod.completed ? "· complet" : ""}
                      </span>
                      <button
                        type="button"
                        className="btn btn--ghost btn--sm"
                        onClick={() =>
                          setExpandedModules((prev) => ({
                            ...prev,
                            [mod.id]: !isExpanded,
                          }))
                        }
                      >
                        {isExpanded ? "Masquer" : "Afficher"}
                      </button>
                    </div>
                  </div>
                  <p className="card__sub">{mod.description}</p>
                  {isExpanded && (
                    <>
                      {mod.questions.map((q) => (
                        <label key={q.id} className="field">
                          <span className="field__label">
                            {q.prompt}{" "}
                            {q.already_known && (
                              <span className="badge mono">déjà connu : {q.known_value}</span>
                            )}
                          </span>
                          <input
                            type="text"
                            className="input"
                            placeholder={q.placeholder}
                            value={onboardingDrafts[q.field_key] ?? q.known_value ?? ""}
                            onChange={(e) =>
                              setOnboardingDrafts((prev) => ({
                                ...prev,
                                [q.field_key]: e.target.value,
                              }))
                            }
                          />
                        </label>
                      ))}
                      <div>
                        <button
                          type="button"
                          className="btn btn--primary"
                          onClick={async () => {
                            const answers: Record<string, string> = {};
                            for (const q of mod.questions) {
                              const val = onboardingDrafts[q.field_key];
                              if (val && val.trim()) answers[q.field_key] = val.trim();
                            }
                            try {
                              await apiClient.answerOnboarding(mod.id, answers);
                              toast.ok(`Module ${mod.title} enregistré.`);
                              qc.invalidateQueries({ queryKey: ["onboarding"] });
                            } catch (err) {
                              toast.error(errorMessage(err));
                            }
                          }}
                        >
                          Enregistrer ce module
                        </button>
                      </div>
                    </>
                  )}
                </div>
              );
            })}
        </div>
      )}
    </section>
  );
}
