import type { CSSProperties } from "react";
import { FAMILIES, type AgentFamily } from "../../lib/agentDisplay";

/** Légende des familles ; un clic cadre la famille sur la carte. */
export function FamilyBar({
  families,
  onPick,
}: {
  families: AgentFamily[];
  onPick(f: AgentFamily): void;
}) {
  return (
    <div className="family-bar" role="group" aria-label="Aller à une famille d'agents">
      {families.map((family) => (
        <button
          key={family}
          type="button"
          className="family-bar__item"
          style={{ "--hue": FAMILIES[family].hue } as CSSProperties}
          onClick={() => onPick(family)}
        >
          <span className="family-bar__dot" aria-hidden="true" />
          {FAMILIES[family].label}
        </button>
      ))}
    </div>
  );
}
