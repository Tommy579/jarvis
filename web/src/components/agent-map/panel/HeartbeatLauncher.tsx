import { useState, type FormEvent } from "react";
import type { HeartbeatOrchestratorStatus } from "../../../lib/agentScene";
import { Icon } from "../../Icon";

export type HeartbeatDomain =
  | "ops"
  | "business"
  | "engineering"
  | "growth_support"
  | "full_audit";

const DEFAULT_MISSIONS: Record<HeartbeatDomain, string> = {
  ops: "Vérifier la santé web/worker, les incidents ouverts et les notifications en échec.",
  business: "Faire un bilan des KPIs SaaS, comptes Pro/past_due et événements Stripe.",
  engineering: "Vérifier l'état du repo Heartbeat (typecheck et tests Vitest/PGlite).",
  growth_support: "Trier les demandes support récentes et préparer les brouillons.",
  full_audit: "Lancer un audit complet 360° du SaaS Heartbeat.",
};

export interface HeartbeatLauncherProps {
  heartbeatStatus?: HeartbeatOrchestratorStatus | null;
  actionBusy?: boolean;
  onLaunchHeartbeat: (payload: {
    mission: string;
    domain: HeartbeatDomain;
    env: "prod" | "local";
  }) => Promise<void>;
}

export function HeartbeatLauncher({
  heartbeatStatus,
  actionBusy = false,
  onLaunchHeartbeat,
}: HeartbeatLauncherProps) {
  const [domain, setDomain] = useState<HeartbeatDomain>("ops");
  const [env, setEnv] = useState<"prod" | "local">(heartbeatStatus?.default_env ?? "prod");
  const [mission, setMission] = useState("");

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    const text = mission.trim() || DEFAULT_MISSIONS[domain];
    await onLaunchHeartbeat({ mission: text, domain, env });
    setMission("");
  };

  return (
    <form className="agent-panel__section" onSubmit={handleSubmit}>
      <h4 className="agent-panel__label">Piloter Heartbeat</h4>
      <div className="agent-panel__hb-row">
        <select
          className="select select--sm"
          aria-label="Domaine Heartbeat"
          value={domain}
          onChange={(e) => setDomain(e.target.value as HeartbeatDomain)}
          disabled={actionBusy}
        >
          <option value="ops">Ops &amp; Monitoring</option>
          <option value="business">Business &amp; Billing</option>
          <option value="engineering">Engineering</option>
          <option value="growth_support">Support &amp; Croissance</option>
          <option value="full_audit">Audit 360°</option>
        </select>
        <select
          className="select select--sm"
          aria-label="Environnement Heartbeat"
          value={env}
          onChange={(e) => setEnv(e.target.value as "prod" | "local")}
          disabled={actionBusy}
        >
          <option value="prod">Prod</option>
          <option value="local">Local</option>
        </select>
      </div>
      <input
        type="text"
        className="input input--sm"
        placeholder="Mission Heartbeat (optionnel, défaut selon le domaine)…"
        value={mission}
        onChange={(e) => setMission(e.target.value)}
        disabled={actionBusy}
      />
      <div>
        <button type="submit" className="btn btn--primary btn--sm" disabled={actionBusy}>
          <Icon name="play" size={13} />
          Lancer Heartbeat
        </button>
      </div>
    </form>
  );
}
