import { projectStatusLabel } from "../../../lib/tiktokStudio";
import type { TikTokProject } from "../../../types/generated";

export function TikTokStudioPanel({
  projects,
  onSelect,
}: {
  projects: TikTokProject[];
  onSelect: (projectId: string) => void;
}) {
  return (
    <section className="agent-panel__section">
      <h4 className="agent-panel__label">Projets</h4>
      {projects.length === 0 && (
        <p className="agent-panel__text">
          Aucun projet. Ajoute un dossier avec un CLAUDE.md ou un AGENTS.md dans
          Documents/projets/tiktok.
        </p>
      )}
      {projects.map((project) => (
        <button
          key={project.id}
          type="button"
          className="tiktok-studio__project"
          onClick={() => onSelect(project.id)}
        >
          <span>{project.name}</span>
          <span className="tiktok-studio__muted">{projectStatusLabel(project)}</span>
        </button>
      ))}
    </section>
  );
}
