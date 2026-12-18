import { useEffect, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  apiClient,
  type DoctorReport,
  type ModelProvidersResponse,
  type SubagentModelsResponse,
} from "../api/client";
import { Icon } from "../components/Icon";
import { VoiceProfilesCard } from "../components/VoiceProfilesCard";
import { QueryErrorBanner } from "../components/QueryErrorBanner";
import { PageHeader, Segmented } from "../components/ui";
import { setSchemePreference, useColorScheme, type SchemePreference } from "../lib/colorScheme";
import { formatModelLabel, LLM_PROVIDER_OPTIONS, MODELS_BY_PROVIDER } from "../lib/modelLabels";
import { isSafeHttpUrl, sanitizeUrlParamText } from "../lib/safeUrl";
import { useJarvisStore, type JarvisTheme, type ThinkingMode } from "../store/useJarvisStore";
import { errorMessage, toast } from "../store/useToastStore";
import type { RoleModelConfig } from "../types/generated";

const ROLE_LABELS: Record<string, string> = {
  agent: "Agent principal",
  browser: "Navigateur (Browser)",
  orchestrator: "Orchestrateur",
  hocs: "HOCS (Head of Common Sense)",
  triage: "Triage",
  vision: "Vision",
  memory: "Mémoire",
  deep: "Raisonnement profond",
};

const THINKING_OPTIONS: { value: ThinkingMode; label: string }[] = [
  { value: "auto", label: "Raisonnement : Auto" },
  { value: "off", label: "Raisonnement : Off" },
  { value: "low", label: "Raisonnement : Léger" },
  { value: "medium", label: "Raisonnement : Moyen" },
  { value: "high", label: "Raisonnement : Profond" },
];

type ConfigTab = "appearance" | "models" | "skills" | "autonomy" | "integrations" | "alerts";

const CONFIG_TABS: { value: ConfigTab; label: string }[] = [
  { value: "appearance", label: "Apparence & Système" },
  { value: "models", label: "Modèles" },
  { value: "skills", label: "Skills" },
  { value: "autonomy", label: "Autonomie" },
  { value: "integrations", label: "Intégrations" },
  { value: "alerts", label: "Alertes, Voix & Capteurs" },
];

const HASH_TO_TAB: Record<string, ConfigTab> = {
  "#apparence": "appearance",
  "#personnalite": "appearance",
  "#systeme": "appearance",
  "#modeles": "models",
  "#cles-api": "models",
  "#skills": "skills",
  "#couts": "models",
  "#autonomie": "autonomy",
  "#integrations": "integrations",
  "#attention": "alerts",
  "#notifications": "alerts",
  "#voix": "alerts",
  "#capteurs": "alerts",
};

interface ConfigPageProps {
  onOpenGoals?: () => void;
}

export function ConfigPage({ onOpenGoals }: ConfigPageProps = {}) {
  const qc = useQueryClient();
  const [activeTab, setActiveTab] = useState<ConfigTab>(() => {
    if (typeof window !== "undefined") {
      return HASH_TO_TAB[window.location.hash] ?? "appearance";
    }
    return "appearance";
  });
  const theme = useJarvisStore((s) => s.theme);
  const setTheme = useJarvisStore((s) => s.setTheme);
  const setActiveModel = useJarvisStore((s) => s.setActiveModel);
  const setActiveProvider = useJarvisStore((s) => s.setActiveProvider);
  const setThinkingMode = useJarvisStore((s) => s.setThinkingMode);
  const setSensors = useJarvisStore((s) => s.setSensors);
  const wakeWordEnabled = useJarvisStore((s) => s.wakeWordEnabled);
  const setWakeWordEnabled = useJarvisStore((s) => s.setWakeWordEnabled);
  const wakeWordThreshold = useJarvisStore((s) => s.wakeWordThreshold);
  const setWakeWordThreshold = useJarvisStore((s) => s.setWakeWordThreshold);
  const audioDuckingEnabled = useJarvisStore((s) => s.audioDuckingEnabled);
  const setAudioDuckingEnabled = useJarvisStore((s) => s.setAudioDuckingEnabled);
  const { preference: schemePref, system: systemScheme } = useColorScheme();

  const [speedDraft, setSpeedDraft] = useState<number | null>(null);
  const [newBlacklistApp, setNewBlacklistApp] = useState("");
  const [allowedDomainsDraft, setAllowedDomainsDraft] = useState("");
  const [domainsInit, setDomainsInit] = useState(false);
  const [editingIntId, setEditingIntId] = useState<string | null>(null);
  const [cfgToken, setCfgToken] = useState("");
  const [cfgUrl, setCfgUrl] = useState("");
  const [cfgCsv, setCfgCsv] = useState("");
  const [cfgClientId, setCfgClientId] = useState("");
  const [cfgClientSecret, setCfgClientSecret] = useState("");
  const [showManualToken, setShowManualToken] = useState(false);

  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const oauthStatus = params.get("oauth");
    if (!oauthStatus) return;
    if (oauthStatus === "success") {
      const provider = sanitizeUrlParamText(params.get("provider"), "OAuth");
      toast.ok(`Connexion ${provider} réussie.`);
      void qc.invalidateQueries({ queryKey: ["integrations"] });
    } else if (oauthStatus === "error") {
      const reason = sanitizeUrlParamText(params.get("reason"), "autorisation refusée");
      toast.error(`Échec OAuth : ${reason}`);
    }
    window.history.replaceState({}, "", window.location.pathname + window.location.hash);
  }, [qc]);

  const modelsQuery = useQuery({
    queryKey: ["models"],
    queryFn: apiClient.getModels,
    enabled: activeTab === "models",
  });
  const [doctorReport, setDoctorReport] = useState<DoctorReport | null>(null);
  const [customSubagentModel, setCustomSubagentModel] = useState("");
  const [refreshingProviders, setRefreshingProviders] = useState(false);
  const [apiKeyDrafts, setApiKeyDrafts] = useState<Record<string, string>>({});
  const [savingApiKey, setSavingApiKey] = useState<string | null>(null);
  const [skillSearch, setSkillSearch] = useState("");

  useEffect(() => {
    const onHash = () => {
      const next = HASH_TO_TAB[window.location.hash];
      if (next) setActiveTab(next);
    };
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);

  const subagentModelsQuery = useQuery({
    queryKey: ["subagent_models"],
    queryFn: apiClient.getSubagentModels,
    enabled: activeTab === "models",
  });
  const providersQuery = useQuery({
    queryKey: ["model_providers"],
    queryFn: apiClient.getModelProviders,
    enabled: activeTab === "models",
  });
  // Seuls les fournisseurs configures (cle active) sont proposes ; tant que la liste
  // n'est pas chargee on garde la liste statique pour ne pas bloquer l'interface.
  const activeProviderIds = (providersQuery.data?.providers ?? []).map((p) => p.id);
  const providerOptions =
    activeProviderIds.length > 0
      ? LLM_PROVIDER_OPTIONS.filter((opt) => activeProviderIds.includes(opt.value))
      : LLM_PROVIDER_OPTIONS;
  const apiKeysQuery = useQuery({
    queryKey: ["api_keys"],
    queryFn: apiClient.getApiKeys,
    enabled: activeTab === "models",
  });
  const skillsQuery = useQuery({
    queryKey: ["skills"],
    queryFn: apiClient.getSkills,
    enabled: activeTab === "skills",
  });
  const integrationsQuery = useQuery({
    queryKey: ["integrations"],
    queryFn: apiClient.getIntegrations,
    enabled: activeTab === "integrations",
  });
  const rulesQuery = useQuery({
    queryKey: ["rules"],
    queryFn: apiClient.getRules,
    enabled: activeTab === "alerts",
  });
  const policyQuery = useQuery({
    queryKey: ["notification_policy"],
    queryFn: apiClient.getNotificationPolicy,
    enabled: activeTab === "alerts",
  });
  const ordersQuery = useQuery({
    queryKey: ["notification_orders"],
    queryFn: () => apiClient.getNotificationOrders(true),
    enabled: activeTab === "alerts",
  });
  const blacklistQuery = useQuery({
    queryKey: ["blacklist"],
    queryFn: apiClient.getSensorsBlacklist,
    enabled: activeTab === "alerts",
  });
  const ttsQuery = useQuery({
    queryKey: ["tts_settings"],
    queryFn: apiClient.getTtsSettings,
    enabled: activeTab === "alerts",
  });
  const personaQuery = useQuery({
    queryKey: ["persona_settings"],
    queryFn: apiClient.getPersonaSettings,
    enabled: activeTab === "appearance",
  });
  const autostartQuery = useQuery({
    queryKey: ["autostart"],
    queryFn: apiClient.getAutostart,
    enabled: activeTab === "appearance",
  });
  const versionQuery = useQuery({
    queryKey: ["version"],
    queryFn: apiClient.getVersion,
    enabled: activeTab === "appearance",
    staleTime: 60_000,
  });
  const backupsQuery = useQuery({
    queryKey: ["backups"],
    queryFn: apiClient.getBackups,
    enabled: activeTab === "appearance",
  });
  const autonomyQuery = useQuery({
    queryKey: ["autonomy_policy"],
    queryFn: apiClient.getAutonomyPolicy,
    enabled: activeTab === "autonomy",
  });
  const tasksQuery = useQuery({
    queryKey: ["autonomous_tasks"],
    queryFn: () => apiClient.getAutonomousTasks(10),
    enabled: activeTab === "autonomy",
    refetchInterval: activeTab === "autonomy" ? 5000 : false,
  });
  const vaultSecretsQuery = useQuery({
    queryKey: ["vault_secrets"],
    queryFn: apiClient.getVaultSecrets,
    enabled: activeTab === "autonomy",
  });
  const sandboxStatusQuery = useQuery({
    queryKey: ["sandbox_status"],
    queryFn: apiClient.getSandboxStatus,
    enabled: activeTab === "autonomy",
    refetchInterval: (query) =>
      activeTab === "autonomy" && query.state.data?.status === "building" ? 3000 : false,
  });
  const browserProfilesQuery = useQuery({
    queryKey: ["browser_profiles"],
    queryFn: apiClient.getBrowserProfiles,
    enabled: activeTab === "autonomy",
  });
  const mailOtpStatusQuery = useQuery({
    queryKey: ["mail_otp_status"],
    queryFn: apiClient.getMailOtpStatus,
    enabled: activeTab === "autonomy",
  });
  const spendingPolicyQuery = useQuery({
    queryKey: ["spending_policy"],
    queryFn: apiClient.getSpendingPolicy,
    enabled: activeTab === "autonomy",
  });
  const virtualCardQuery = useQuery({
    queryKey: ["virtual_card"],
    queryFn: apiClient.getVirtualCardStatus,
    enabled: activeTab === "autonomy",
  });

  const [vaultDrafts, setVaultDrafts] = useState<Record<string, string>>({});
  const [vaultBusyKey, setVaultBusyKey] = useState<string | null>(null);
  const [verifyBusyProvider, setVerifyBusyProvider] = useState<string | null>(null);
  const [newProfileName, setNewProfileName] = useState("");
  const [profileBusy, setProfileBusy] = useState<string | null>(null);
  const [otpTestResult, setOtpTestResult] = useState<string | null>(null);

  const [spendPerTxDraft, setSpendPerTxDraft] = useState("5");
  const [spendDailyDraft, setSpendDailyDraft] = useState("10");
  const [spendMonthlyDraft, setSpendMonthlyDraft] = useState("30");
  const [spendMerchantsDraft, setSpendMerchantsDraft] = useState(
    "porkbun.com, cloudflare.com, stripe.com"
  );
  const [spendInit, setSpendInit] = useState(false);
  const [cardNumberDraft, setCardNumberDraft] = useState("");
  const [cardExpDraft, setCardExpDraft] = useState("");
  const [cardCvcDraft, setCardCvcDraft] = useState("");
  const [cardHolderDraft, setCardHolderDraft] = useState("");

  useEffect(() => {
    if (spendingPolicyQuery.data && !spendInit) {
      setSpendPerTxDraft(String(spendingPolicyQuery.data.per_tx_max_eur));
      setSpendDailyDraft(String(spendingPolicyQuery.data.daily_max_eur));
      setSpendMonthlyDraft(String(spendingPolicyQuery.data.global_monthly_max_eur));
      setSpendMerchantsDraft(spendingPolicyQuery.data.allowed_merchants.join(", "));
      setSpendInit(true);
    }
  }, [spendingPolicyQuery.data, spendInit]);

  useEffect(() => {
    if (autonomyQuery.data && !domainsInit) {
      setAllowedDomainsDraft(autonomyQuery.data.allowed_domains.join(", "));
      setDomainsInit(true);
    }
  }, [autonomyQuery.data, domainsInit]);

  const runMutation = async (fn: () => Promise<string | void>) => {
    try {
      const msg = await fn();
      if (msg) toast.ok(msg);
    } catch (err) {
      toast.error(errorMessage(err));
    }
  };

  return (
    <section className="page" aria-label="Modèles, intégrations, règles et capteurs">
      <PageHeader
        title="Modèles, Intégrations, Règles et Capteurs"
        description="Apparence de l'interface, routage des modèles, coûts, connecteurs et règles de confidentialité."
      />

      <div className="tabs-bar">
        <Segmented<ConfigTab>
          label="Catégories de configuration"
          value={activeTab}
          onChange={setActiveTab}
          options={CONFIG_TABS}
        />
      </div>

      <div className="settings__sections">
        {activeTab === "appearance" && (
          <>
            <QueryErrorBanner
              query={autostartQuery}
              fallback="Impossible de charger le statut du lancement automatique."
            />
            {/* Apparence */}
          <section id="apparence" className="settings__section">
            <h2>Apparence</h2>
            <p>
              Le thème suit automatiquement le réglage du système. Vous pouvez aussi forcer le
              mode clair ou sombre pour cet appareil.
            </p>
            <div className="card card--flush">
              <div className="setting">
                <div className="setting__text">
                  <div className="setting__label">Mode d'affichage</div>
                  <div className="setting__desc">
                    Actuellement synchronisé avec le système ({systemScheme === "dark" ? "sombre" : "clair"}).
                  </div>
                </div>
                <div className="setting__control">
                  <Segmented<SchemePreference>
                    label="Mode d'affichage"
                    value={schemePref}
                    onChange={setSchemePreference}
                    options={[
                      {
                        value: "system",
                        label: `Système (${systemScheme === "dark" ? "sombre" : "clair"})`,
                      },
                      {
                        value: "light",
                        label: (
                          <>
                            <Icon name="sun" size={14} /> Clair
                          </>
                        ),
                      },
                      {
                        value: "dark",
                        label: (
                          <>
                            <Icon name="moon" size={14} /> Sombre
                          </>
                        ),
                      },
                    ]}
                  />
                </div>
              </div>

              <div className="setting" style={{ borderTop: "1px solid var(--line)" }}>
                <div className="setting__text">
                  <div className="setting__label">Couleur d'accent et sphère</div>
                  <div className="setting__desc">
                    Teinte de la sphère 3D et des contrôles principaux.
                  </div>
                </div>
                <div className="setting__control">
                  <Segmented<JarvisTheme>
                    label="Couleur d'accent"
                    value={theme}
                    onChange={setTheme}
                    options={[
                      { value: "jarvis-blue", label: "Bleu Jarvis" },
                      { value: "amber", label: "Ambre et laiton" },
                    ]}
                  />
                </div>
              </div>
            </div>
          </section>

          {/* Personnalite */}
          <section id="personnalite" className="settings__section">
            <h2>Personnalité</h2>
            <p>
              Choisis si Jarvis te tutoie comme un pote et s'adapte discrètement à ta façon de parler.
            </p>
            <div className="card card--flush">
              <div className="setting">
                <div className="setting__text">
                  <div className="setting__label">Mode pote adaptatif</div>
                  <div className="setting__desc">
                    Tutoie l'utilisateur et apprend progressivement son style d'expression (hors
                    mémoire, impact minimal sur le contexte).
                  </div>
                </div>
                <div className="setting__control">
                  <Segmented<"on" | "off">
                    label="Mode pote adaptatif"
                    value={(personaQuery.data?.enabled ?? true) ? "on" : "off"}
                    onChange={(next) => {
                      const nextEnabled = next === "on";
                      void runMutation(async () => {
                        const updated = await apiClient.updatePersonaSettings({
                          enabled: nextEnabled,
                        });
                        qc.setQueryData(["persona_settings"], updated);
                        return nextEnabled ? "Mode pote activé." : "Mode pote désactivé.";
                      });
                    }}
                    options={[
                      { value: "on", label: "Activé" },
                      { value: "off", label: "Désactivé" },
                    ]}
                  />
                </div>
              </div>
            </div>
          </section>

          {/* Systeme */}
          <section id="systeme" className="settings__section">
            <h2>Système et démarrage</h2>
            <p>
              Contrôle le lancement automatique de Jarvis (backend et interface) à l'ouverture de
              session.
            </p>
            <div className="card card--flush">
              <div className="setting">
                <div className="setting__text">
                  <div className="setting__label">Lancement au démarrage du système</div>
                  <div className="setting__desc">
                    {autostartQuery.data
                      ? autostartQuery.data.detail ||
                        (autostartQuery.data.enabled
                          ? "Activé au démarrage de la session."
                          : "Désactivé au démarrage de la session.")
                      : autostartQuery.isError
                        ? "Statut de démarrage automatique indisponible sur cet environnement."
                        : "Chargement du statut de démarrage automatique…"}
                  </div>
                </div>
                <div className="setting__control">
                  {autostartQuery.data && (
                    <Segmented<"on" | "off">
                      label="Lancement au démarrage du système"
                      value={autostartQuery.data.enabled ? "on" : "off"}
                      onChange={(next) => {
                        if (!autostartQuery.data?.supported) return;
                        const nextEnabled = next === "on";
                        void runMutation(async () => {
                          await apiClient.updateAutostart(nextEnabled);
                          await qc.invalidateQueries({ queryKey: ["autostart"] });
                          return nextEnabled
                            ? "Lancement automatique activé."
                            : "Lancement automatique désactivé.";
                        });
                      }}
                      options={[
                        { value: "on", label: "Activé" },
                        { value: "off", label: "Désactivé" },
                      ]}
                    />
                  )}
                </div>
              </div>
            </div>

            <div className="card card--flush" style={{ marginTop: 12 }}>
              <div className="setting">
                <div className="setting__text">
                  <div className="setting__label">Version et sauvegardes</div>
                  <div className="setting__desc">
                    {versionQuery.data
                      ? `JARVIS ${versionQuery.data.version} · base v${versionQuery.data.schema_version} · ${
                          backupsQuery.data?.backups.length ?? 0
                        } sauvegarde(s)` +
                        (backupsQuery.data?.last_backup_at
                          ? ` · dernière : ${new Date(
                              backupsQuery.data.last_backup_at
                            ).toLocaleString()}`
                          : " · aucune sauvegarde")
                      : versionQuery.isError
                        ? "Informations de version indisponibles."
                        : "Chargement de la version…"}
                  </div>
                </div>
                <div
                  className="setting__control"
                  style={{ display: "flex", gap: 8, flexWrap: "wrap" }}
                >
                  <button
                    type="button"
                    className="btn btn--sm"
                    disabled={backupsQuery.isFetching}
                    onClick={() =>
                      void runMutation(async () => {
                        const result = await apiClient.createBackup();
                        qc.setQueryData(["backups"], result);
                        return "Sauvegarde créée.";
                      })
                    }
                  >
                    Sauvegarder maintenant
                  </button>
                  <button
                    type="button"
                    className="btn btn--ghost btn--sm"
                    onClick={() =>
                      void runMutation(async () => {
                        const update = await apiClient.checkUpdates();
                        if (update.update_available && update.latest_version) {
                          return `Version ${update.latest_version} disponible.`;
                        }
                        if (update.latest_version) {
                          return `À jour (${update.current_version}).`;
                        }
                        return update.detail || "Vérification impossible.";
                      })
                    }
                  >
                    Vérifier les mises à jour
                  </button>
                </div>
              </div>
            </div>

            <div className="card card--flush" style={{ marginTop: 12 }}>
              <div className="setting">
                <div className="setting__text">
                  <div className="setting__label">Diagnostic de l'installation</div>
                  <div className="setting__desc">
                    Vérifie Python, le venv, les permissions du .env, les clés LLM, la base SQLite,
                    le disque, le port et l'interface compilée.
                  </div>
                </div>
                <div className="setting__control">
                  <button
                    type="button"
                    className="btn btn--ghost btn--sm"
                    onClick={() =>
                      void runMutation(async () => {
                        const report = await apiClient.getDoctor();
                        setDoctorReport(report);
                        if (report.status === "fail") {
                          return "Diagnostic : des erreurs bloquent le démarrage.";
                        }
                        if (report.status === "warn") {
                          return "Diagnostic terminé avec des avertissements.";
                        }
                        return "Diagnostic complet : aucun problème.";
                      })
                    }
                  >
                    Lancer le diagnostic
                  </button>
                </div>
              </div>
              {doctorReport && (
                <div style={{ padding: "0 16px 16px" }}>
                  <ul
                    aria-label="Résultats du diagnostic"
                    style={{ margin: 0, paddingLeft: 18, display: "grid", gap: 6 }}
                  >
                    {doctorReport.checks.map((check) => (
                      <li key={check.name}>
                        <strong
                          style={{
                            color:
                              check.status === "fail"
                                ? "var(--danger)"
                                : check.status === "warn"
                                  ? "#f5a524"
                                  : "var(--ok)",
                          }}
                        >
                          {check.name}
                        </strong>
                        {" — "}
                        {check.detail}
                      </li>
                    ))}
                  </ul>
                </div>
              )}
            </div>
            </section>
          </>
        )}

        {activeTab === "autonomy" && (
          <>
            <QueryErrorBanner
              query={autonomyQuery}
              fallback="Impossible de charger la politique d'autonomie."
            />
            <QueryErrorBanner
              query={tasksQuery}
              fallback="Impossible de charger les tâches autonomes récentes."
            />
            {/* Autonomie */}
          <section id="autonomie" className="settings__section">
            <h2>Autonomie &amp; Contrôle PC</h2>
            <p>
              Autorise l'agent à interagir de façon autonome (niveaux 0 à 2) avec le navigateur et
              les applications sans captures d'écran, tout en bloquant le niveau 3.
            </p>
            <div className="card card--flush">
              <div className="setting">
                <div className="setting__text">
                  <div className="setting__label">Mode d'exécution</div>
                  <div className="setting__desc">
                    En mode autonome, les clics et saisies navigateur (niveau 2) sont approuvés
                    automatiquement sur les domaines autorisés.
                  </div>
                </div>
                <div className="setting__control">
                  {autonomyQuery.data ? (
                    <Segmented<"supervised" | "autonomous">
                      label="Mode d'exécution"
                      value={autonomyQuery.data.mode}
                      onChange={(nextMode) => {
                        void runMutation(async () => {
                          await apiClient.updateAutonomyPolicy({
                            mode: nextMode,
                            emergency_stop: false,
                          });
                          await qc.invalidateQueries({ queryKey: ["autonomy_policy"] });
                          return nextMode === "autonomous"
                            ? "Mode autonome activé."
                            : "Mode supervisé activé.";
                        });
                      }}
                      options={[
                        { value: "supervised", label: "Supervisé" },
                        { value: "autonomous", label: "Autonome" },
                      ]}
                    />
                  ) : autonomyQuery.isError ? (
                    <span className="badge">Indisponible</span>
                  ) : null}
                </div>
              </div>

              <div className="setting" style={{ borderTop: "1px solid var(--line)" }}>
                <div className="setting__text">
                  <div className="setting__label">Domaines autorisés (liste blanche)</div>
                  <div className="setting__desc">
                    Séparés par des virgules (vide = tous les domaines sauf liste noire).
                  </div>
                </div>
                <div className="setting__control" style={{ display: "flex", gap: "0.5rem" }}>
                  <input
                    className="input"
                    type="text"
                    placeholder="ex: moodle.univ.fr, quiz.example.com"
                    value={allowedDomainsDraft}
                    onChange={(e) => setAllowedDomainsDraft(e.target.value)}
                  />
                  <button
                    type="button"
                    className="btn"
                    onClick={() => {
                      const domains = allowedDomainsDraft
                        .split(",")
                        .map((d) => d.trim())
                        .filter(Boolean);
                      void runMutation(async () => {
                        await apiClient.updateAutonomyPolicy({ allowed_domains: domains });
                        await qc.invalidateQueries({ queryKey: ["autonomy_policy"] });
                        return "Liste blanche de domaines enregistrée.";
                      });
                    }}
                  >
                    Enregistrer
                  </button>
                </div>
              </div>

              <div className="setting" style={{ borderTop: "1px solid var(--line)" }}>
                <div className="setting__text">
                  <div className="setting__label">Arrêt d'urgence (Kill Switch)</div>
                  <div className="setting__desc">
                    {autonomyQuery.data?.emergency_stop
                      ? "Arrêt d'urgence ACTIF — toutes les tâches autonomes sont bloquées."
                      : "Stoppe immédiatement toutes les tâches autonomes en cours."}
                  </div>
                </div>
                <div className="setting__control" style={{ display: "flex", gap: "0.5rem" }}>
                  {autonomyQuery.data?.emergency_stop ? (
                    <button
                      type="button"
                      className="btn"
                      onClick={() => {
                        void runMutation(async () => {
                          await apiClient.updateAutonomyPolicy({ emergency_stop: false });
                          await qc.invalidateQueries({ queryKey: ["autonomy_policy"] });
                          return "Arrêt d'urgence levé.";
                        });
                      }}
                    >
                      Réactiver
                    </button>
                  ) : (
                    <button
                      type="button"
                      className="btn btn--danger"
                      onClick={() => {
                        void runMutation(async () => {
                          const res = await apiClient.triggerEmergencyStop();
                          await qc.invalidateQueries({ queryKey: ["autonomy_policy"] });
                          await qc.invalidateQueries({ queryKey: ["autonomous_tasks"] });
                          return `Arrêt d'urgence activé (${res.cancelled_tasks.length} tâche(s) annulée(s)).`;
                        });
                      }}
                    >
                      Arrêt d'urgence
                    </button>
                  )}
                </div>
              </div>
            </div>

            <p className="muted" style={{ marginTop: "0.75rem", fontSize: "var(--fs-sm)" }}>
              Les exécutions autonomes sont désormais supervisées dans{" "}
              <a
                href="/goals"
                onClick={(e) => {
                  if (onOpenGoals) {
                    e.preventDefault();
                    onOpenGoals();
                  }
                }}
              >
                Agents
              </a>
              .
            </p>

            {/* Coffre & Monétisation */}
            <section id="coffre" className="settings__section" style={{ marginTop: "1.25rem" }}>
              <h2>Coffre &amp; Monétisation</h2>
              <p>
                Clés stockées dans le coffre-fort chiffré (jamais exposées en clair). Utilisez
                uniquement des clés live pour les paiements réels.
              </p>
              <div className="card card--flush">
                {(
                  [
                    {
                      key: "stripe_api_key",
                      label: "Stripe (Live)",
                      desc: "Clé secrète live (sk_live_… / rk_live_…). Les clés sk_test_ sont refusées.",
                      domain: "stripe.com",
                      verifyProvider: "stripe",
                      placeholder: "sk_live_...",
                    },
                    {
                      key: "polar_access_token",
                      label: "Polar",
                      desc: "Jeton d'accès API Polar pour offres et vérification des commandes.",
                      domain: "polar.sh",
                      verifyProvider: "polar",
                      placeholder: "polar_oat_...",
                    },
                    {
                      key: "cloudflare_api_token",
                      label: "Cloudflare API Token",
                      desc: "Jeton pour déployer sur Cloudflare Pages / Workers.",
                      domain: "cloudflare.com",
                      verifyProvider: "cloudflare",
                      placeholder: "cf_token...",
                    },
                    {
                      key: "cloudflare_account_id",
                      label: "Cloudflare Account ID",
                      desc: "Identifiant du compte Cloudflare associé au déploiement et aux analytics.",
                      domain: "cloudflare.com",
                      verifyProvider: "cloudflare",
                      placeholder: "32 caractères hexadécimaux",
                    },
                    {
                      key: "vercel_token",
                      label: "Vercel Token",
                      desc: "Jeton personnel Vercel pour déploiement production.",
                      domain: "vercel.com",
                      verifyProvider: "vercel",
                      placeholder: "vercel_...",
                    },
                    {
                      key: "plausible_api_key",
                      label: "Plausible API Key (lecture seule)",
                      desc: "Clé Stats API Plausible pour mesurer le trafic des pages déployées.",
                      domain: "plausible.io",
                      verifyProvider: "plausible",
                      placeholder: "plausible_key...",
                    },
                    {
                      key: "plausible_site_id",
                      label: "Plausible Site ID",
                      desc: "Domaine suivi dans Plausible (ex: mon-outil.pages.dev).",
                      domain: "plausible.io",
                      verifyProvider: "plausible",
                      placeholder: "mon-outil.pages.dev",
                    },
                    {
                      key: "cloudflare_analytics_token",
                      label: "Cloudflare Web Analytics Token",
                      desc: "Jeton lecture seule GraphQL pour Cloudflare Web Analytics.",
                      domain: "cloudflare.com",
                      verifyProvider: "cloudflare_analytics",
                      placeholder: "cf_analytics_...",
                    },
                    {
                      key: "porkbun_api_key",
                      label: "Porkbun API Key",
                      desc: "Clé API Porkbun (compte prépayé pour achat de domaines).",
                      domain: "porkbun.com",
                      verifyProvider: "porkbun",
                      placeholder: "pk1_...",
                    },
                    {
                      key: "porkbun_secret_key",
                      label: "Porkbun Secret Key",
                      desc: "Clé secrète Porkbun associée à la clé API.",
                      domain: "porkbun.com",
                      verifyProvider: "porkbun",
                      placeholder: "sk1_...",
                    },
                  ] as const
                ).map((item, idx) => {
                  const configured = (vaultSecretsQuery.data ?? []).some(
                    (s) => s.key.toLowerCase() === item.key
                  );
                  const draft = vaultDrafts[item.key] ?? "";
                  return (
                    <div
                      key={item.key}
                      className="setting"
                      style={idx > 0 ? { borderTop: "1px solid var(--line)" } : undefined}
                    >
                      <div className="setting__text">
                        <div className="setting__label">
                          {item.label}{" "}
                          <span className={`badge ${configured ? "badge--ok" : ""}`}>
                            {configured ? "Configurée" : "Absente"}
                          </span>
                        </div>
                        <div className="setting__desc">{item.desc}</div>
                      </div>
                      <div
                        className="setting__control"
                        style={{ display: "flex", gap: "0.4rem", flexWrap: "wrap" }}
                      >
                        <input
                          className="input"
                          type="password"
                          autoComplete="off"
                          placeholder={configured ? "•••••••• (remplacer)" : item.placeholder}
                          value={draft}
                          onChange={(e) =>
                            setVaultDrafts((prev) => ({ ...prev, [item.key]: e.target.value }))
                          }
                        />
                        <button
                          type="button"
                          className="btn btn--sm"
                          disabled={vaultBusyKey === item.key || !draft.trim()}
                          onClick={() => {
                            const val = draft.trim();
                            if (
                              item.key === "stripe_api_key" &&
                              (val.toLowerCase().startsWith("sk_test_") ||
                                val.toLowerCase().startsWith("rk_test_"))
                            ) {
                              toast.error(
                                "Clé Stripe de test (sk_test_/rk_test_) refusée : utilisez une clé live."
                              );
                              return;
                            }
                            setVaultBusyKey(item.key);
                            void runMutation(async () => {
                              try {
                                await apiClient.putVaultSecret({
                                  key: item.key,
                                  value: val,
                                  category: "api_key",
                                  label: item.label,
                                  domain: item.domain,
                                });
                                setVaultDrafts((prev) => ({ ...prev, [item.key]: "" }));
                                await qc.invalidateQueries({ queryKey: ["vault_secrets"] });
                                return `${item.label} enregistrée dans le coffre.`;
                              } finally {
                                setVaultBusyKey(null);
                              }
                            });
                          }}
                        >
                          Enregistrer
                        </button>
                        <button
                          type="button"
                          className="btn btn--sm"
                          disabled={verifyBusyProvider === item.verifyProvider}
                          onClick={() => {
                            setVerifyBusyProvider(item.verifyProvider);
                            void runMutation(async () => {
                              try {
                                const res = await apiClient.verifyVaultProvider(
                                  item.verifyProvider
                                );
                                if (!res.ok) {
                                  throw new Error(res.detail);
                                }
                                return res.detail;
                              } finally {
                                setVerifyBusyProvider(null);
                              }
                            });
                          }}
                        >
                          Vérifier
                        </button>
                        {configured && (
                          <button
                            type="button"
                            className="btn btn--ghost btn--sm"
                            onClick={() => {
                              void runMutation(async () => {
                                await apiClient.deleteVaultSecret(item.key);
                                await qc.invalidateQueries({ queryKey: ["vault_secrets"] });
                                return `${item.label} supprimée.`;
                              });
                            }}
                          >
                            Supprimer
                          </button>
                        )}
                      </div>
                    </div>
                  );
                })}
              </div>
            </section>

            {/* Budget & Moyens de paiement */}
            <section id="budget-paiement" className="settings__section" style={{ marginTop: "1.25rem" }}>
              <h2>Budget &amp; Moyens de paiement</h2>
              <p>
                Plafonds durs appliqués côté serveur (jamais modifiables par l'agent). Toute dépense
                hors plafond ou hors liste blanche bascule en validation manuelle.
              </p>
              <div className="card card--flush">
                <div className="setting">
                  <div className="setting__text">
                    <div className="setting__label">
                      Kill-switch dépenses{" "}
                      <span
                        className={`badge ${
                          spendingPolicyQuery.data?.frozen ? "badge--danger" : "badge--ok"
                        }`}
                      >
                        {spendingPolicyQuery.data?.frozen ? "Gelées" : "Actives"}
                      </span>
                    </div>
                    <div className="setting__desc">
                      Gèle instantanément tout paiement autonome (API prépayées et carte virtuelle).
                    </div>
                  </div>
                  <div className="setting__control">
                    {spendingPolicyQuery.data?.frozen ? (
                      <button
                        type="button"
                        className="btn btn--sm"
                        onClick={() => {
                          void runMutation(async () => {
                            await apiClient.unfreezeSpending();
                            await qc.invalidateQueries({ queryKey: ["spending_policy"] });
                            return "Dépenses dégelées.";
                          });
                        }}
                      >
                        Dégeler les dépenses
                      </button>
                    ) : (
                      <button
                        type="button"
                        className="btn btn--danger btn--sm"
                        onClick={() => {
                          void runMutation(async () => {
                            await apiClient.freezeSpending();
                            await qc.invalidateQueries({ queryKey: ["spending_policy"] });
                            return "Toutes les dépenses sont gelées.";
                          });
                        }}
                      >
                        Geler toutes les dépenses
                      </button>
                    )}
                  </div>
                </div>

                <div className="setting" style={{ borderTop: "1px solid var(--line)" }}>
                  <div className="setting__text">
                    <div className="setting__label">Mode de paiement autonome</div>
                    <div className="setting__desc">
                      Manuel uniquement (validation humaine), API prépayées (Porkbun) ou Carte
                      virtuelle plafonnée à l'aveugle.
                    </div>
                  </div>
                  <div className="setting__control">
                    {spendingPolicyQuery.data && (
                      <Segmented<"ledger_only" | "prepaid_api" | "virtual_card">
                        label="Mode de paiement"
                        value={spendingPolicyQuery.data.mode}
                        onChange={(nextMode) => {
                          void runMutation(async () => {
                            await apiClient.updateSpendingPolicy({ mode: nextMode });
                            await qc.invalidateQueries({ queryKey: ["spending_policy"] });
                            return `Mode de paiement : ${nextMode}.`;
                          });
                        }}
                        options={[
                          { value: "ledger_only", label: "Manuel uniquement" },
                          { value: "prepaid_api", label: "API prépayées" },
                          { value: "virtual_card", label: "Carte virtuelle plafonnée" },
                        ]}
                      />
                    )}
                  </div>
                </div>

                <div
                  className="setting"
                  style={{
                    borderTop: "1px solid var(--line)",
                    flexDirection: "column",
                    alignItems: "stretch",
                    gap: "0.65rem",
                  }}
                >
                  <div className="setting__label">Plafonds durs (€) &amp; Marchands autorisés</div>
                  <div className="cluster" style={{ flexWrap: "wrap", gap: "0.5rem" }}>
                    <label className="cluster" style={{ gap: "0.35rem" }}>
                      <span className="muted" style={{ fontSize: "var(--fs-xs)" }}>
                        Max / tx (€)
                      </span>
                      <input
                        className="input"
                        type="number"
                        min={0}
                        step="0.5"
                        style={{ width: "5.5rem" }}
                        value={spendPerTxDraft}
                        onChange={(e) => setSpendPerTxDraft(e.target.value)}
                      />
                    </label>
                    <label className="cluster" style={{ gap: "0.35rem" }}>
                      <span className="muted" style={{ fontSize: "var(--fs-xs)" }}>
                        Max / jour (€)
                      </span>
                      <input
                        className="input"
                        type="number"
                        min={0}
                        step="1"
                        style={{ width: "5.5rem" }}
                        value={spendDailyDraft}
                        onChange={(e) => setSpendDailyDraft(e.target.value)}
                      />
                    </label>
                    <label className="cluster" style={{ gap: "0.35rem" }}>
                      <span className="muted" style={{ fontSize: "var(--fs-xs)" }}>
                        Max / mois (€)
                      </span>
                      <input
                        className="input"
                        type="number"
                        min={0}
                        step="1"
                        style={{ width: "5.5rem" }}
                        value={spendMonthlyDraft}
                        onChange={(e) => setSpendMonthlyDraft(e.target.value)}
                      />
                    </label>
                    <input
                      className="input"
                      type="text"
                      style={{ flex: 1, minWidth: "14rem" }}
                      placeholder="porkbun.com, cloudflare.com, stripe.com"
                      value={spendMerchantsDraft}
                      onChange={(e) => setSpendMerchantsDraft(e.target.value)}
                    />
                    <button
                      type="button"
                      className="btn btn--sm"
                      onClick={() => {
                        const perTx = Number.parseFloat(spendPerTxDraft) || 0;
                        const daily = Number.parseFloat(spendDailyDraft) || 0;
                        const monthly = Number.parseFloat(spendMonthlyDraft) || 0;
                        const merchants = spendMerchantsDraft
                          .split(",")
                          .map((m) => m.trim())
                          .filter(Boolean);
                        void runMutation(async () => {
                          await apiClient.updateSpendingPolicy({
                            per_tx_max_eur: perTx,
                            daily_max_eur: daily,
                            global_monthly_max_eur: monthly,
                            allowed_merchants: merchants,
                          });
                          await qc.invalidateQueries({ queryKey: ["spending_policy"] });
                          return "Plafonds et marchands enregistrés.";
                        });
                      }}
                    >
                      Enregistrer
                    </button>
                  </div>
                </div>

                <div
                  className="setting"
                  style={{
                    borderTop: "1px solid var(--line)",
                    flexDirection: "column",
                    alignItems: "stretch",
                    gap: "0.65rem",
                  }}
                >
                  <div className="cluster" style={{ justifyContent: "space-between" }}>
                    <div>
                      <div className="setting__label">
                        Carte virtuelle plafonnée (à l'aveugle){" "}
                        <span
                          className={`badge ${
                            virtualCardQuery.data?.configured ? "badge--ok" : ""
                          }`}
                        >
                          {virtualCardQuery.data?.configured
                            ? `•••• ${virtualCardQuery.data.last4} (${virtualCardQuery.data.exp})`
                            : "Non configurée"}
                        </span>
                      </div>
                      <div className="setting__desc">
                        Numéro et CVC ne sont jamais renvoyés à l'interface ni exposés au modèle.
                      </div>
                    </div>
                    {virtualCardQuery.data?.configured && (
                      <button
                        type="button"
                        className="btn btn--ghost btn--sm"
                        onClick={() => {
                          void runMutation(async () => {
                            await apiClient.deleteVirtualCard();
                            await qc.invalidateQueries({ queryKey: ["virtual_card"] });
                            return "Carte virtuelle supprimée.";
                          });
                        }}
                      >
                        Supprimer
                      </button>
                    )}
                  </div>

                  <div className="cluster" style={{ flexWrap: "wrap", gap: "0.45rem" }}>
                    <input
                      className="input"
                      type="password"
                      autoComplete="off"
                      placeholder="Numéro carte (16 chiffres)"
                      value={cardNumberDraft}
                      onChange={(e) => setCardNumberDraft(e.target.value)}
                    />
                    <input
                      className="input"
                      type="text"
                      autoComplete="off"
                      placeholder="MM/YY"
                      style={{ width: "5.5rem" }}
                      value={cardExpDraft}
                      onChange={(e) => setCardExpDraft(e.target.value)}
                    />
                    <input
                      className="input"
                      type="password"
                      autoComplete="off"
                      placeholder="CVC"
                      style={{ width: "4.5rem" }}
                      value={cardCvcDraft}
                      onChange={(e) => setCardCvcDraft(e.target.value)}
                    />
                    <input
                      className="input"
                      type="text"
                      autoComplete="off"
                      placeholder="Titulaire"
                      value={cardHolderDraft}
                      onChange={(e) => setCardHolderDraft(e.target.value)}
                    />
                    <button
                      type="button"
                      className="btn btn--sm"
                      disabled={
                        !cardNumberDraft.trim() ||
                        !cardExpDraft.trim() ||
                        !cardCvcDraft.trim() ||
                        !cardHolderDraft.trim()
                      }
                      onClick={() => {
                        void runMutation(async () => {
                          const saved = await apiClient.saveVirtualCard({
                            number: cardNumberDraft.trim(),
                            exp: cardExpDraft.trim(),
                            cvc: cardCvcDraft.trim(),
                            holder: cardHolderDraft.trim(),
                          });
                          setCardNumberDraft("");
                          setCardExpDraft("");
                          setCardCvcDraft("");
                          setCardHolderDraft("");
                          await qc.invalidateQueries({ queryKey: ["virtual_card"] });
                          return `Carte virtuelle enregistrée (•••• ${saved.last4}).`;
                        });
                      }}
                    >
                      Enregistrer la carte
                    </button>
                  </div>
                </div>
              </div>
            </section>

            {/* Sandbox isolé, Sessions navigateur persistantes & Auto-OTP */}
            <section id="sandbox-navigateur" className="settings__section" style={{ marginTop: "1.25rem" }}>
              <h2>Sandbox isolé, Sessions navigateur &amp; Auto-OTP</h2>
              <div className="card card--flush">
                <div className="setting">
                  <div className="setting__text">
                    <div className="setting__label">
                      Statut du Sandbox isolé{" "}
                      {(() => {
                        const st = sandboxStatusQuery.data?.status ?? "docker_unavailable";
                        const label =
                          st === "ready"
                            ? "Prêt"
                            : st === "building"
                              ? "Construction"
                              : st === "error"
                                ? "Erreur"
                                : "Docker inactif";
                        const cls =
                          st === "ready"
                            ? "badge--ok"
                            : st === "building"
                              ? "badge--warn"
                              : st === "error"
                                ? "badge--danger"
                                : "";
                        return <span className={`badge ${cls}`}>{label}</span>;
                      })()}
                    </div>
                    <div className="setting__desc">
                      {sandboxStatusQuery.data?.detail ||
                        "Exécute les commandes et builds de mission dans un conteneur isolé sans secrets."}
                    </div>
                  </div>
                  <div className="setting__control">
                    <button
                      type="button"
                      className="btn btn--sm"
                      onClick={() => {
                        void runMutation(async () => {
                          await apiClient.rebuildSandbox();
                          await qc.invalidateQueries({ queryKey: ["sandbox_status"] });
                          return "Reconstruction du sandbox déclenchée.";
                        });
                      }}
                    >
                      <Icon name="refresh" size={14} /> Reconstruire
                    </button>
                  </div>
                </div>

                <div className="setting" style={{ borderTop: "1px solid var(--line)" }}>
                  <div className="setting__text">
                    <div className="setting__label">
                      Auto-OTP mail{" "}
                      <span
                        className={`badge ${
                          mailOtpStatusQuery.data?.configured ? "badge--ok" : ""
                        }`}
                      >
                        {mailOtpStatusQuery.data?.provider
                          ? mailOtpStatusQuery.data.provider.toUpperCase()
                          : "Non configuré"}
                      </span>
                    </div>
                    <div className="setting__desc">
                      {otpTestResult ||
                        "Lit automatiquement les codes 2FA et magic links sans exposer le corps du mail."}
                    </div>
                  </div>
                  <div className="setting__control">
                    <button
                      type="button"
                      className="btn btn--sm"
                      onClick={() => {
                        void runMutation(async () => {
                          const res = await apiClient.testMailOtp();
                          setOtpTestResult(res.detail);
                          if (!res.ok) throw new Error(res.detail);
                          return res.detail;
                        });
                      }}
                    >
                      Tester la lecture mail
                    </button>
                  </div>
                </div>

                <div
                  className="setting"
                  style={{
                    borderTop: "1px solid var(--line)",
                    flexDirection: "column",
                    alignItems: "stretch",
                    gap: "0.75rem",
                  }}
                >
                  <div className="cluster" style={{ justifyContent: "space-between" }}>
                    <div>
                      <div className="setting__label">Sessions navigateur persistantes</div>
                      <div className="setting__desc">
                        Stockées hors tmpfs ({browserProfilesQuery.data?.root ?? "browser_profiles"}).
                      </div>
                    </div>
                    <div className="cluster">
                      <input
                        className="input"
                        type="text"
                        placeholder="Nom profil (ex: stripe_prod)"
                        value={newProfileName}
                        onChange={(e) => setNewProfileName(e.target.value)}
                      />
                      <button
                        type="button"
                        className="btn btn--sm"
                        disabled={!newProfileName.trim() || profileBusy !== null}
                        onClick={() => {
                          const target = newProfileName.trim();
                          if (!/^[a-zA-Z0-9_-]{1,40}$/.test(target)) {
                            toast.error("Nom invalide : uniquement a-z, A-Z, 0-9, _ et - (1-40).");
                            return;
                          }
                          setProfileBusy(target);
                          void runMutation(async () => {
                            try {
                              const res = await apiClient.openBrowserProfile(target);
                              setNewProfileName("");
                              await qc.invalidateQueries({ queryKey: ["browser_profiles"] });
                              return res.detail;
                            } finally {
                              setProfileBusy(null);
                            }
                          });
                        }}
                      >
                        Ouvrir / Créer
                      </button>
                    </div>
                  </div>

                  <ul className="list">
                    {(browserProfilesQuery.data?.profiles ?? []).map((prof) => (
                      <li
                        key={prof.name}
                        className="cluster"
                        style={{ justifyContent: "space-between", padding: "0.35rem 0" }}
                      >
                        <div className="cluster">
                          <strong className="mono">{prof.name}</strong>
                          <span className={`badge ${prof.exists ? "badge--ok" : ""}`}>
                            {prof.exists ? "Persistant" : "Initial"}
                          </span>
                        </div>
                        <div className="cluster">
                          <button
                            type="button"
                            className="btn btn--sm"
                            disabled={profileBusy === prof.name}
                            onClick={() => {
                              setProfileBusy(prof.name);
                              void runMutation(async () => {
                                try {
                                  const res = await apiClient.openBrowserProfile(prof.name);
                                  await qc.invalidateQueries({ queryKey: ["browser_profiles"] });
                                  return res.detail;
                                } finally {
                                  setProfileBusy(null);
                                }
                              });
                            }}
                          >
                            Ouvrir pour connexion manuelle
                          </button>
                          <button
                            type="button"
                            className="btn btn--ghost btn--sm"
                            disabled={profileBusy === prof.name}
                            onClick={() => {
                              setProfileBusy(prof.name);
                              void runMutation(async () => {
                                try {
                                  await apiClient.resetBrowserProfile(prof.name);
                                  await qc.invalidateQueries({ queryKey: ["browser_profiles"] });
                                  return `Profil '${prof.name}' réinitialisé.`;
                                } finally {
                                  setProfileBusy(null);
                                }
                              });
                            }}
                          >
                            Réinitialiser
                          </button>
                        </div>
                      </li>
                    ))}
                  </ul>
                </div>
              </div>
            </section>

            {(() => {
              const legacyTasks = (tasksQuery.data ?? []).filter((t) => t.id.startsWith("task_"));
              if (legacyTasks.length === 0) return null;
              return (
                <div className="card card--flush" style={{ marginTop: "0.75rem" }}>
                  <div className="card__head">
                    <h3 className="card__title">Tâches autonomes récentes</h3>
                  </div>
                  <ul className="list">
                    {legacyTasks.slice(0, 5).map((t) => (
                      <li key={t.id} className="setting">
                        <div className="setting__text">
                          <div className="setting__label">
                            [{t.status}] {t.goal.slice(0, 80)}
                          </div>
                          <div className="setting__desc">
                            {t.max_iterations > 0
                              ? `${t.iterations}/${t.max_iterations}`
                              : t.iterations}{" "}
                            étapes · ${t.cost_usd.toFixed(4)}
                            {t.current_step ? ` · ${t.current_step}` : ""}
                          </div>
                        </div>
                        {(t.status === "running" || t.status === "queued") && (
                          <button
                            type="button"
                            className="btn"
                            onClick={() => {
                              void runMutation(async () => {
                                await apiClient.cancelAutonomousTask(t.id);
                                await qc.invalidateQueries({ queryKey: ["autonomous_tasks"] });
                                return `Tâche ${t.id} annulée.`;
                              });
                            }}
                          >
                            Annuler
                          </button>
                        )}
                      </li>
                    ))}
                  </ul>
                </div>
              );
            })()}
            </section>
          </>
        )}

        {activeTab === "models" && (
          <>
            <QueryErrorBanner
              query={modelsQuery}
              fallback="Impossible de charger la configuration des modèles."
            />
            {/* Clés API */}
          <section id="cles-api" className="settings__section">
            <div>
              <h2>Clés API des fournisseurs</h2>
              <p>
                Ajoutez ou supprimez manuellement vos clés OpenRouter, Console Cloud et FreeLLM API.
                Les clés enregistrées restent toujours masquées.
              </p>
            </div>
            <div className="card card--flush">
              <ul className="list">
                {(apiKeysQuery.data?.keys ?? []).map((item) => {
                  const draft = apiKeyDrafts[item.provider] ?? "";
                  const busy = savingApiKey === item.provider;
                  return (
                    <li
                      key={item.provider}
                      className="apikey-row"
                      data-testid={`api-key-row-${item.provider}`}
                    >
                      <div className="apikey-row__meta">
                        <div className="apikey-row__head">
                          <span className="apikey-row__title">{item.label}</span>
                          <span className="badge mono">{item.env_var}</span>
                          <span className={`badge ${item.configured ? "badge--ok" : ""}`}>
                            {item.configured ? "Configurée" : "Non configurée"}
                          </span>
                        </div>
                        {item.configured && item.masked_key ? (
                          <code
                            className="apikey-row__preview"
                            data-testid={`api-key-masked-${item.provider}`}
                          >
                            {item.masked_key}
                          </code>
                        ) : (
                          <span className="apikey-row__preview apikey-row__preview--empty">
                            Aucune clé enregistrée
                          </span>
                        )}
                      </div>
                      <form
                        className="apikey-row__form"
                        onSubmit={(e) => {
                          e.preventDefault();
                          const trimmed = draft.trim();
                          if (!trimmed) return;
                          setSavingApiKey(item.provider);
                          void runMutation(async () => {
                            await apiClient.setApiKey(item.provider, trimmed);
                            setApiKeyDrafts((prev) => ({ ...prev, [item.provider]: "" }));
                            await Promise.all([
                              qc.invalidateQueries({ queryKey: ["api_keys"] }),
                              qc.invalidateQueries({ queryKey: ["model_providers"] }),
                              qc.invalidateQueries({ queryKey: ["models"] }),
                              qc.invalidateQueries({ queryKey: ["subagent_models"] }),
                            ]);
                            return `Clé ${item.label} enregistrée.`;
                          }).finally(() => setSavingApiKey(null));
                        }}
                      >
                        <input
                          type="password"
                          autoComplete="off"
                          spellCheck={false}
                          className="input mono"
                          aria-label={`Clé API ${item.label}`}
                          placeholder={
                            item.configured
                              ? "Nouvelle clé pour remplacer…"
                              : `Clé API ${item.label}…`
                          }
                          value={draft}
                          disabled={busy}
                          onChange={(e) =>
                            setApiKeyDrafts((prev) => ({
                              ...prev,
                              [item.provider]: e.target.value,
                            }))
                          }
                        />
                        <button
                          type="submit"
                          className="btn btn--primary btn--sm"
                          disabled={busy || !draft.trim()}
                        >
                          {item.configured ? "Remplacer" : "Ajouter"}
                        </button>
                        {item.configured && (
                          <button
                            type="button"
                            className="btn btn--ghost btn--danger btn--sm"
                            aria-label={`Supprimer la clé ${item.label}`}
                            disabled={busy}
                            onClick={() => {
                              setSavingApiKey(item.provider);
                              void runMutation(async () => {
                                await apiClient.deleteApiKey(item.provider);
                                setApiKeyDrafts((prev) => ({ ...prev, [item.provider]: "" }));
                                await Promise.all([
                                  qc.invalidateQueries({ queryKey: ["api_keys"] }),
                                  qc.invalidateQueries({ queryKey: ["model_providers"] }),
                                  qc.invalidateQueries({ queryKey: ["models"] }),
                                  qc.invalidateQueries({ queryKey: ["subagent_models"] }),
                                ]);
                                return `Clé ${item.label} supprimée.`;
                              }).finally(() => setSavingApiKey(null));
                            }}
                          >
                            Supprimer
                          </button>
                        )}
                      </form>
                    </li>
                  );
                })}
              </ul>
            </div>
          </section>
            {/* Modeles */}
          <section id="modeles" className="settings__section">
            <div className="cluster" style={{ justifyContent: "space-between", alignItems: "flex-end" }}>
              <div>
                <h2>Modèles par rôle</h2>
                <p>
                  Identifiants Ollama local, OpenRouter ou Gemini utilisés pour chaque rôle et chaîne de
                  repli.
                </p>
              </div>
              <button
                type="button"
                className="btn btn--sm"
                disabled={refreshingProviders}
                onClick={() => {
                  setRefreshingProviders(true);
                  void runMutation(async () => {
                    const res = await apiClient.refreshModelProviders();
                    qc.setQueryData<ModelProvidersResponse>(["model_providers"], res);
                    await Promise.all([
                      qc.invalidateQueries({ queryKey: ["models"] }),
                      qc.invalidateQueries({ queryKey: ["subagent_models"] }),
                    ]);
                    const activeCount = res.providers.filter((p) => p.available).length;
                    const orCredits = res.providers.find((p) => p.id === "openrouter")?.credits_remaining_usd;
                    const creditNote =
                      typeof orCredits === "number" ? ` · OpenRouter $${orCredits.toFixed(2)}` : "";
                    return `Fournisseurs actualisés (${activeCount} actif(s)${creditNote}).`;
                  }).finally(() => setRefreshingProviders(false));
                }}
              >
                {refreshingProviders ? "Actualisation…" : "Actualiser les fournisseurs"}
              </button>
            </div>
            {(providersQuery.data?.providers ?? []).length > 0 && (
              <div className="cluster" style={{ gap: "var(--sp-2)", flexWrap: "wrap" }}>
                {(providersQuery.data?.providers ?? []).map((p) => (
                  <span
                    key={p.id}
                    className={`badge ${p.available ? "badge--ok" : p.exhausted ? "badge--warn" : ""}`}
                    title={p.detail}
                    data-testid={`provider-status-${p.id}`}
                  >
                    {p.label} · {p.detail}
                  </span>
                ))}
              </div>
            )}
            <datalist id="jarvis-model-suggestions">
              <option value="qwen3.5:2b">Ollama local · Qwen 3.5 2B</option>
              <option value="qwen3.5:0.8b">Ollama local · Qwen 3.5 0.8B</option>
              <option value="gemma4:31b-cloud">Ollama · Gemma 4 31B</option>
              <option value="nemotron-3-ultra:cloud">Ollama · Nemotron 3 Ultra</option>
              <option value="minimax-m3:cloud">Ollama · MiniMax M3</option>
              <option value="gemini-4-hydrogen">Vertex AI · Gemini 4 Hydrogen</option>
              <option value="gemini-4-neon">Vertex AI · Gemini 4 Neon</option>
              <option value="gemini-4-argon">Vertex AI · Gemini 4 Argon</option>
              <option value="gemini-4-carbon">Vertex AI · Gemini 4 Carbon</option>
              <option value="gemini-3.5-flash-lite">Vertex AI · Gemini 3.5 Flash Lite</option>
              <option value="gemini-3-flash-preview">Vertex AI · Gemini 3 Flash Preview</option>
              <option value="gemini-3.1-pro-preview">Vertex AI · Gemini 3.1 Pro Preview</option>
              <option value="deepseek/deepseek-v4.1-flash-1017">OpenRouter · DeepSeek v4.1 Flash</option>
              <option value="z-ai/glm-5.3">OpenRouter · GLM 5.3</option>
              <option value="minimax/minimax-m3">OpenRouter · MiniMax M3</option>
              <option value="moonshotai/kimi-k3">OpenRouter · Kimi K3</option>
              <option value="auto">FreeLLM · Auto</option>
              <option value="fusion">FreeLLM · Fusion</option>
              <option value="claude-opus-4-5">FreeLLM · Claude Opus 4.5</option>
              <option value="claude-sonnet-4-5">FreeLLM · Claude Sonnet 4.5</option>
              <option value="claude-haiku-4-5">FreeLLM · Claude Haiku 4.5</option>
              <option value="gpt-oss-120b">FreeLLM · GPT-OSS 120B</option>
              <option value="llama-3.3-70b">FreeLLM · Llama 3.3 70B</option>
              <option value="qwen3.8-27b">FreeLLM · Qwen 3.8 27B</option>
              <option value="free-router">FreeLLM · Router</option>
            </datalist>
            {LLM_PROVIDER_OPTIONS.map((prov) => (
              <datalist key={prov.value} id={`jarvis-model-suggestions-${prov.value}`}>
                {(MODELS_BY_PROVIDER[prov.value] ?? []).map((id) => (
                  <option key={id} value={id}>
                    {prov.label} · {formatModelLabel(id)}
                  </option>
                ))}
              </datalist>
            ))}
            <div className="card card--flush">
              {!modelsQuery.isLoading && !modelsQuery.isError && (modelsQuery.data ?? []).length === 0 && (
                <div className="muted" style={{ fontSize: "var(--fs-sm)", padding: "var(--sp-4)" }}>
                  Aucun rôle de modèle configuré.
                </div>
              )}
              <ul className="list">
                {(modelsQuery.data ?? []).map((cfg) => (
                  <li key={cfg.role} className="model-row">
                    <div>
                      <div className="model-row__role">{ROLE_LABELS[cfg.role] ?? cfg.role}</div>
                      <span className="badge mono">{cfg.provider}</span>
                    </div>
                    <div className="model-row__controls">
                      <select
                        className="select select--sm"
                        aria-label={`Fournisseur pour le rôle ${cfg.role}`}
                        value={cfg.provider}
                        onChange={(e) => {
                          const nextProvider = e.target.value;
                          void runMutation(async () => {
                            const updated = await apiClient.updateRoleModel(
                              cfg.role,
                              cfg.model,
                              cfg.fallback,
                              cfg.thinking_mode,
                              nextProvider
                            );
                            qc.setQueryData<RoleModelConfig[]>(["models"], (prev) =>
                              prev?.map((item) => (item.role === updated.role ? updated : item))
                            );
                            if (cfg.role === "agent") setActiveProvider(updated.provider);
                            await qc.invalidateQueries({ queryKey: ["models"] });
                            return `Fournisseur ${cfg.role} mis à jour.`;
                          });
                        }}
                      >
                        {providerOptions.map((opt) => (
                          <option key={opt.value} value={opt.value}>
                            {opt.label}
                          </option>
                        ))}
                        {!providerOptions.some((opt) => opt.value === cfg.provider) && (
                          <option value={cfg.provider}>{cfg.provider}</option>
                        )}
                      </select>
                      <input
                        key={`${cfg.role}:${cfg.model}`}
                        type="text"
                        list={
                          MODELS_BY_PROVIDER[cfg.provider]
                            ? `jarvis-model-suggestions-${cfg.provider}`
                            : "jarvis-model-suggestions"
                        }
                        className="input mono"
                        aria-label={`Modèle pour le rôle ${cfg.role}`}
                        defaultValue={cfg.model}
                        onBlur={(e) => {
                          const val = e.target.value.trim();
                          if (val && val !== cfg.model) {
                            const autoInfer =
                              val.includes("/") || val.includes(":") || val.startsWith("gemini-");
                            void runMutation(async () => {
                              const updated = await apiClient.updateRoleModel(
                                cfg.role,
                                val,
                                cfg.fallback,
                                cfg.thinking_mode,
                                autoInfer ? undefined : cfg.provider
                              );
                              qc.setQueryData<RoleModelConfig[]>(["models"], (prev) =>
                                prev?.map((item) => (item.role === updated.role ? updated : item))
                              );
                              if (cfg.role === "agent") {
                                setActiveModel(updated.model);
                                setActiveProvider(updated.provider);
                              }
                              await qc.invalidateQueries({ queryKey: ["models"] });
                              return `Modèle ${cfg.role} mis à jour.`;
                            });
                          }
                        }}
                      />
                      <select
                        className="select select--sm"
                        aria-label={`Raisonnement pour le rôle ${cfg.role}`}
                        value={cfg.thinking_mode ?? "auto"}
                        onChange={(e) => {
                          const nextThinking = e.target.value as ThinkingMode;
                          void runMutation(async () => {
                            const updated = await apiClient.updateRoleModel(
                              cfg.role,
                              cfg.model,
                              cfg.fallback,
                              nextThinking,
                              cfg.provider
                            );
                            qc.setQueryData<RoleModelConfig[]>(["models"], (prev) =>
                              prev?.map((item) => (item.role === updated.role ? updated : item))
                            );
                            if (cfg.role === "agent") setThinkingMode(updated.thinking_mode);
                            await qc.invalidateQueries({ queryKey: ["models"] });
                            return `Raisonnement ${cfg.role} mis à jour.`;
                          });
                        }}
                      >
                        {THINKING_OPTIONS.map((opt) => (
                          <option key={opt.value} value={opt.value}>
                            {opt.label}
                          </option>
                        ))}
                      </select>
                    </div>
                    <div className="model-row__fallback mono">
                      Repli : {cfg.fallback.length > 0 ? cfg.fallback.join(" → ") : "aucun"}
                    </div>
                  </li>
                ))}
              </ul>
            </div>
          </section>

          {/* Modeles autorises pour les sous-agents (orchestrateurs) */}
          <section id="subagent-models" className="settings__section">
            <div className="cluster" style={{ justifyContent: "space-between", alignItems: "flex-end" }}>
              <div>
                <h2>Modèles des sous-agents (orchestrateurs)</h2>
                <p>
                  Active les modèles autorisés et définis leur ordre de priorité (1 = essayé en premier).
                  L&apos;orchestrateur répartit toujours chaque sous-tâche selon les benchmarks par domaine.
                </p>
              </div>
              <button
                type="button"
                className="btn btn--ghost btn--sm"
                onClick={() =>
                  void runMutation(async () => {
                    const updated = await apiClient.resetSubagentModels();
                    qc.setQueryData<SubagentModelsResponse>(["subagent_models"], updated);
                    return "Liste des sous-agents réinitialisée par défaut.";
                  })
                }
              >
                Réinitialiser
              </button>
            </div>
            <QueryErrorBanner
              query={subagentModelsQuery}
              fallback="Impossible de charger la liste des modèles de sous-agents."
            />
            {(() => {
              const allSubModels = subagentModelsQuery.data?.models ?? [];
              const enabledIds = allSubModels.filter((m) => m.enabled).map((m) => m.id);
              const saveOrder = (nextIds: string[], msg: string) =>
                void runMutation(async () => {
                  const updated = await apiClient.updateSubagentModels(nextIds);
                  qc.setQueryData<SubagentModelsResponse>(["subagent_models"], updated);
                  return msg;
                });

              return (
                <div className="card card--flush">
                  <ul className="list">
                    {allSubModels.map((m) => {
                      const enabledIdx = enabledIds.indexOf(m.id);
                      const isEnabled = enabledIdx !== -1;
                      const isOnlyEnabled = isEnabled && enabledIds.length <= 1;
                      const bench = Object.entries(m.domain_scores ?? {})
                        .filter(([, score]) => score > 0)
                        .slice(0, 4)
                        .map(([dom, score]) => `${dom.slice(0, 4)} ${score}`)
                        .join(" · ");

                      return (
                        <li
                          key={m.id}
                          className="model-row"
                          style={{ opacity: isEnabled ? 1 : 0.6 }}
                          data-testid={`subagent-model-${m.id}`}
                        >
                          <div className="cluster" style={{ gap: "var(--sp-2)", alignItems: "center" }}>
                            <input
                              type="checkbox"
                              checked={isEnabled}
                              disabled={isOnlyEnabled}
                              aria-label={`Autoriser ${m.id} pour les sous-agents`}
                              onChange={() => {
                                if (isEnabled) {
                                  if (enabledIds.length <= 1) return;
                                  saveOrder(
                                    enabledIds.filter((id) => id !== m.id),
                                    `${formatModelLabel(m.id)} retiré des sous-agents.`
                                  );
                                } else {
                                  saveOrder(
                                    [...enabledIds, m.id],
                                    `${formatModelLabel(m.id)} autorisé pour les sous-agents.`
                                  );
                                }
                              }}
                            />
                            <div>
                              <div className="model-row__role">
                                {isEnabled ? `#${enabledIdx + 1} · ` : ""}
                                {formatModelLabel(m.id)}
                              </div>
                              <div className="cluster" style={{ gap: "var(--sp-1)", marginTop: 2 }}>
                                <span className="badge mono">{m.provider}</span>
                                <span className="muted mono" style={{ fontSize: "var(--fs-xs)" }}>
                                  {m.id}
                                </span>
                                {!m.available && isEnabled && (
                                  <span className="badge badge--warn">fournisseur inactif</span>
                                )}
                              </div>
                            </div>
                          </div>
                          <div className="model-row__controls">
                            {bench && (
                              <span
                                className="muted mono"
                                style={{ fontSize: "var(--fs-xs)" }}
                                title={m.strengths}
                              >
                                {bench}
                              </span>
                            )}
                            {isEnabled && (
                              <div className="cluster" style={{ gap: 4 }}>
                                <button
                                  type="button"
                                  className="btn btn--ghost btn--sm"
                                  disabled={enabledIdx <= 0}
                                  aria-label={`Monter la priorité de ${m.id}`}
                                  title="Monter"
                                  onClick={() => {
                                    const next = [...enabledIds];
                                    [next[enabledIdx - 1], next[enabledIdx]] = [
                                      next[enabledIdx],
                                      next[enabledIdx - 1],
                                    ];
                                    saveOrder(next, `Priorité de ${formatModelLabel(m.id)} augmentée.`);
                                  }}
                                >
                                  ↑
                                </button>
                                <button
                                  type="button"
                                  className="btn btn--ghost btn--sm"
                                  disabled={enabledIdx >= enabledIds.length - 1}
                                  aria-label={`Baisser la priorité de ${m.id}`}
                                  title="Descendre"
                                  onClick={() => {
                                    const next = [...enabledIds];
                                    [next[enabledIdx], next[enabledIdx + 1]] = [
                                      next[enabledIdx + 1],
                                      next[enabledIdx],
                                    ];
                                    saveOrder(next, `Priorité de ${formatModelLabel(m.id)} abaissée.`);
                                  }}
                                >
                                  ↓
                                </button>
                              </div>
                            )}
                          </div>
                        </li>
                      );
                    })}
                  </ul>
                  <form
                    className="cluster"
                    style={{ padding: "var(--sp-3) var(--sp-4)", borderTop: "1px solid var(--line)" }}
                    onSubmit={(e) => {
                      e.preventDefault();
                      const val = customSubagentModel.trim();
                      if (!val) return;
                      if (enabledIds.includes(val)) {
                        toast.info(`${val} est déjà dans la liste.`);
                        return;
                      }
                      setCustomSubagentModel("");
                      saveOrder([...enabledIds, val], `${val} ajouté aux sous-agents.`);
                    }}
                  >
                    <input
                      type="text"
                      list="jarvis-model-suggestions"
                      className="input mono"
                      style={{ flex: 1, minWidth: 220 }}
                      placeholder="Ajouter un modèle (ex: gemini-4-argon, deepseek/deepseek-v4.1-flash-1017)"
                      aria-label="Ajouter un modèle pour les sous-agents"
                      value={customSubagentModel}
                      onChange={(e) => setCustomSubagentModel(e.target.value)}
                    />
                    <button
                      type="submit"
                      className="btn btn--sm"
                      disabled={!customSubagentModel.trim()}
                    >
                      Ajouter
                    </button>
                  </form>
                </div>
              );
            })()}
          </section>
          </>
        )}

        {activeTab === "skills" && (
          <>
            <QueryErrorBanner
              query={skillsQuery}
              fallback="Impossible de charger la liste des skills."
            />
            <section id="skills" className="settings__section">
              <div
                className="cluster"
                style={{ justifyContent: "space-between", alignItems: "flex-end" }}
              >
                <div>
                  <div className="cluster" style={{ gap: "var(--sp-2)", alignItems: "center" }}>
                    <h2>Skills chargés</h2>
                    <span className="badge badge--ok mono" data-testid="skills-count-badge">
                      {skillsQuery.data?.count ?? 0} skill(s)
                    </span>
                  </div>
                  <p className="mono muted" style={{ fontSize: "var(--fs-xs)" }}>
                    {skillsQuery.data?.skills_dir ?? "Dossier skills/"}
                  </p>
                </div>
                <button
                  type="button"
                  className="btn btn--sm"
                  disabled={skillsQuery.isFetching}
                  onClick={() => {
                    void skillsQuery.refetch();
                  }}
                >
                  {skillsQuery.isFetching ? "Actualisation…" : "Actualiser"}
                </button>
              </div>

              <input
                type="search"
                className="input"
                aria-label="Filtrer les skills"
                placeholder="Rechercher un skill par nom ou description…"
                value={skillSearch}
                onChange={(e) => setSkillSearch(e.target.value)}
              />

              {(() => {
                const allSkills = skillsQuery.data?.skills ?? [];
                const q = skillSearch.trim().toLowerCase();
                const filtered = q
                  ? allSkills.filter(
                      (s) =>
                        s.name.toLowerCase().includes(q) ||
                        s.description.toLowerCase().includes(q)
                    )
                  : allSkills;

                if (!skillsQuery.isLoading && !skillsQuery.isError && filtered.length === 0) {
                  return (
                    <div className="muted" style={{ fontSize: "var(--fs-sm)" }}>
                      {allSkills.length === 0
                        ? "Aucun skill local chargé."
                        : `Aucun skill ne correspond à « ${skillSearch.trim()} ».`}
                    </div>
                  );
                }

                return (
                  <div className="grid-2">
                    {filtered.map((skill) => (
                      <div key={skill.name} className="card stack" data-testid={`skill-card-${skill.name}`}>
                        <div className="cluster" style={{ justifyContent: "space-between" }}>
                          <strong className="mono">{skill.name}</strong>
                        </div>
                        <p className="muted" style={{ fontSize: "var(--fs-sm)", margin: 0 }}>
                          {skill.description || "Aucune description."}
                        </p>
                        <span
                          className="mono muted"
                          style={{
                            fontSize: "var(--fs-xs)",
                            marginTop: "auto",
                            wordBreak: "break-all",
                          }}
                        >
                          {skill.path}
                        </span>
                      </div>
                    ))}
                  </div>
                );
              })()}
            </section>
          </>
        )}

        {activeTab === "integrations" && (
          <>
            <QueryErrorBanner
              query={integrationsQuery}
              fallback="Impossible de charger les intégrations externes."
            />
            {/* Integrations */}
          <section id="integrations" className="settings__section">
            <h2>Intégrations externes</h2>
            <p>Connecteurs locaux synchronisés avec la mémoire d'JARVIS.</p>
            {!integrationsQuery.isLoading &&
              !integrationsQuery.isError &&
              (integrationsQuery.data ?? []).length === 0 && (
                <div className="muted" style={{ fontSize: "var(--fs-sm)" }}>
                  Aucune intégration disponible sur cette version de jarvis-core.
                </div>
              )}
            <div className="grid-2">
              {(integrationsQuery.data ?? []).map((item) => {
                const isEditing = editingIntId === item.id;
                const isOAuth = item.auth_type === "oauth";
                const isUrlAuth = item.auth_type === "url";
                const isFinance = item.auth_type === "csv" || item.id === "finance";
                const needsTokenWithUrl =
                  item.id === "home_assistant" || item.id === "health";
                const providerName =
                  item.oauth_provider === "google"
                    ? "Google"
                    : item.oauth_provider === "microsoft"
                      ? "Microsoft / Outlook"
                      : item.oauth_provider === "spotify"
                        ? "Spotify"
                        : item.oauth_provider === "tiktok"
                          ? "TikTok"
                          : item.name;
                const connectOAuth = () =>
                  void runMutation(async () => {
                    const res = await apiClient.getIntegrationOAuthUrl(item.id);
                    if (res.mode === "redirect" && res.url) {
                      if (!isSafeHttpUrl(res.url)) {
                        throw new Error("URL OAuth invalide (protocole non autorisé).");
                      }
                      window.location.href = res.url;
                      return;
                    }
                    if (res.url) {
                      if (!isSafeHttpUrl(res.url)) {
                        throw new Error("URL d'autorisation invalide (protocole non autorisé).");
                      }
                      window.open(res.url, "_blank", "noopener,noreferrer");
                      return `Lien ouvert pour ${item.name}.`;
                    }
                    setEditingIntId(item.id);
                    return `Renseigne d'abord le Client ID / Secret pour ${providerName}.`;
                  });
                return (
                  <div key={item.id} className="card stack">
                    <div className="cluster" style={{ justifyContent: "space-between" }}>
                      <div className="cluster">
                        <strong>{item.name}</strong>
                        <span className={`badge ${item.connected ? "badge--ok" : ""}`}>
                          {item.connected ? "Connecté" : "Non configuré"}
                        </span>
                      </div>
                      <input
                        type="checkbox"
                        className="switch"
                        aria-label={`Activer ${item.name}`}
                        checked={item.enabled}
                        onChange={() =>
                          void runMutation(async () => {
                            const updated = await apiClient.toggleIntegration(item.id);
                            qc.invalidateQueries({ queryKey: ["integrations"] });
                            return `${updated.name} ${updated.enabled ? "activé" : "désactivé"}.`;
                          })
                        }
                      />
                    </div>
                    <p className="muted" style={{ fontSize: "var(--fs-sm)" }}>
                      {item.description}
                    </p>
                    <div
                      className="cluster"
                      style={{ justifyContent: "space-between", marginTop: "auto" }}
                    >
                      <span className="mono muted" style={{ fontSize: "var(--fs-xs)" }}>
                        Priorité {item.priority} ·{" "}
                        {item.last_sync
                          ? new Date(item.last_sync).toLocaleString("fr-FR")
                          : "jamais synchronisé"}
                      </span>
                      <div className="cluster">
                        {isOAuth && !item.connected && (item.oauth_client_configured || item.authorize_url) && (
                          <button
                            type="button"
                            className="btn btn--primary btn--sm"
                            onClick={connectOAuth}
                          >
                            Connecter ({providerName})
                          </button>
                        )}
                        <button
                          type="button"
                          className="btn btn--sm"
                          onClick={() =>
                            void runMutation(async () => {
                              const updated = await apiClient.syncIntegration(item.id);
                              qc.invalidateQueries({ queryKey: ["integrations"] });
                              return `${updated.name} synchronisé.`;
                            })
                          }
                        >
                          Synchroniser
                        </button>
                        <button
                          type="button"
                          className="btn btn--ghost btn--sm"
                          onClick={() => {
                            setEditingIntId(isEditing ? null : item.id);
                            setCfgToken("");
                            setCfgUrl("");
                            setCfgCsv("");
                            setCfgClientId("");
                            setCfgClientSecret("");
                            setShowManualToken(false);
                          }}
                        >
                          {isEditing ? "Fermer" : "Configurer"}
                        </button>
                      </div>
                    </div>

                    {isEditing && (
                      <form
                        className="stack"
                        style={{
                          paddingTop: "var(--sp-3)",
                          borderTop: "1px solid var(--line)",
                        }}
                        onSubmit={(e) => {
                          e.preventDefault();
                          void runMutation(async () => {
                            const updated = await apiClient.configureIntegration(item.id, {
                              token: cfgToken,
                              url: cfgUrl,
                              csv_text: cfgCsv,
                              client_id: cfgClientId,
                              client_secret: cfgClientSecret,
                            });
                            setEditingIntId(null);
                            setCfgToken("");
                            setCfgUrl("");
                            setCfgCsv("");
                            setCfgClientId("");
                            setCfgClientSecret("");
                            setShowManualToken(false);
                            qc.invalidateQueries({ queryKey: ["integrations"] });
                            return `${updated.name} configuré et synchronisé.`;
                          });
                        }}
                      >
                        {isOAuth ? (
                          <>
                            <div className="cluster">
                              <button
                                type="button"
                                className="btn btn--primary btn--sm"
                                onClick={connectOAuth}
                              >
                                {item.connected
                                  ? `Reconnecter via ${providerName}`
                                  : `Connecter avec ${providerName}`}
                              </button>
                              <button
                                type="button"
                                className="btn btn--ghost btn--sm"
                                onClick={() => setShowManualToken((v) => !v)}
                              >
                                {showManualToken ? "Masquer saisie manuelle" : "Jeton manuel"}
                              </button>
                            </div>
                            {!item.oauth_client_configured && (
                              <div className="stack">
                                <span className="muted" style={{ fontSize: "var(--fs-xs)" }}>
                                  OAuth direct : renseigne une seule fois{" "}
                                  {item.oauth_provider === "tiktok" ? "Client Key" : "Client ID"} et
                                  Client Secret {providerName} (ou utilise le jeton manuel).
                                </span>
                                <input
                                  type="text"
                                  className="input input--sm mono"
                                  placeholder={`${item.oauth_provider === "tiktok" ? "Client Key" : "Client ID"} ${providerName}`}
                                  value={cfgClientId}
                                  onChange={(e) => setCfgClientId(e.target.value)}
                                />
                                <input
                                  type="password"
                                  className="input input--sm mono"
                                  placeholder={`Client Secret ${providerName}`}
                                  value={cfgClientSecret}
                                  onChange={(e) => setCfgClientSecret(e.target.value)}
                                />
                              </div>
                            )}
                            {item.oauth_provider === "tiktok" &&
                              (!item.oauth_client_configured || showManualToken) && (
                                <input
                                  type="url"
                                  className="input input--sm mono"
                                  placeholder="Redirect URI HTTPS TikTok (optionnel, ex : https://.../api/oauth/tiktok/callback)"
                                  value={cfgUrl}
                                  onChange={(e) => setCfgUrl(e.target.value)}
                                />
                              )}
                            {showManualToken && (
                              <input
                                type="password"
                                className="input input--sm mono"
                                placeholder="Jeton OAuth (optionnel)"
                                value={cfgToken}
                                onChange={(e) => setCfgToken(e.target.value)}
                              />
                            )}
                            {(!item.oauth_client_configured || showManualToken) && (
                              <button type="submit" className="btn btn--sm">
                                Enregistrer
                              </button>
                            )}
                          </>
                        ) : (
                          <>
                            {isSafeHttpUrl(item.authorize_url) && item.authorize_url && (
                              <div>
                                <a
                                  href={item.authorize_url}
                                  target="_blank"
                                  rel="noopener noreferrer"
                                  className="btn btn--ghost btn--sm"
                                >
                                  {isUrlAuth
                                    ? `Ouvrir ${item.name}`
                                    : item.id === "librefm"
                                      ? "Ouvrir Libre.fm"
                                      : `Obtenir la clé sur ${item.name}`}
                                </a>
                              </div>
                            )}
                            {isUrlAuth && (
                              <input
                                type="text"
                                className="input input--sm mono"
                                placeholder={
                                  item.id === "apple_calendar"
                                    ? "Lien .ics / webcal:// (ex : webcal://p12-caldav.icloud.com/...)"
                                    : item.id === "github_probes"
                                      ? "URLs à surveiller (séparées par virgule)"
                                      : "URL Home Assistant (ex : http://192.168.1.50:8123)"
                                }
                                value={cfgUrl}
                                onChange={(e) => setCfgUrl(e.target.value)}
                              />
                            )}
                            {item.id === "librefm" && (
                              <input
                                type="text"
                                className="input input--sm mono"
                                placeholder="Pseudo Libre.fm (celui utilisé dans Finale)"
                                value={cfgClientId}
                                onChange={(e) => setCfgClientId(e.target.value)}
                              />
                            )}
                            {isFinance ? (
                              <textarea
                                className="textarea mono"
                                rows={3}
                                placeholder={"date,label,amount\n2026-11-01,Courses,-45.20"}
                                value={cfgCsv}
                                onChange={(e) => setCfgCsv(e.target.value)}
                              />
                            ) : (
                              (!isUrlAuth || needsTokenWithUrl) &&
                              item.id !== "librefm" && (
                                <input
                                  type="password"
                                  className="input input--sm mono"
                                  placeholder="Jeton / Clé API (stocké dans .env local)"
                                  value={cfgToken}
                                  onChange={(e) => setCfgToken(e.target.value)}
                                />
                              )
                            )}
                            <button type="submit" className="btn btn--primary btn--sm">
                              Enregistrer et tester
                            </button>
                          </>
                        )}
                      </form>
                    )}
                  </div>
                );
              })}
            </div>
            </section>
          </>
        )}

        {activeTab === "alerts" && (
          <>
            <QueryErrorBanner
              query={rulesQuery}
              fallback="Impossible de charger les règles d'attention."
            />
            <QueryErrorBanner
              query={policyQuery}
              fallback="Impossible de charger la politique de notification."
            />
            <QueryErrorBanner
              query={ordersQuery}
              fallback="Impossible de charger les ordres de notification."
            />
            <QueryErrorBanner
              query={blacklistQuery}
              fallback="Impossible de charger la liste noire des capteurs."
            />
            {/* Regles d'attention */}
          {rulesQuery.data && (
            <section id="attention" className="settings__section">
              <h2>Règles d'attention</h2>
              <p>Plages horaires silencieuses et plafond quotidien d'interruptions.</p>
              <div className="card stack">
                <div className="grid-2">
                  <label className="field">
                    <span className="field__label">Début des heures calmes</span>
                    <input
                      key={`qs:${rulesQuery.data.quiet_start}`}
                      type="text"
                      className="input mono"
                      defaultValue={rulesQuery.data.quiet_start}
                      onBlur={(e) => {
                        const val = e.target.value.trim();
                        if (!val || val === rulesQuery.data!.quiet_start) return;
                        void runMutation(async () => {
                          await apiClient.updateRules({
                            ...rulesQuery.data!,
                            quiet_start: val,
                          });
                          qc.invalidateQueries({ queryKey: ["rules"] });
                          qc.invalidateQueries({ queryKey: ["notification_policy"] });
                          return "Heures calmes mises à jour.";
                        });
                      }}
                    />
                  </label>
                  <label className="field">
                    <span className="field__label">Fin des heures calmes</span>
                    <input
                      key={`qe:${rulesQuery.data.quiet_end}`}
                      type="text"
                      className="input mono"
                      defaultValue={rulesQuery.data.quiet_end}
                      onBlur={(e) => {
                        const val = e.target.value.trim();
                        if (!val || val === rulesQuery.data!.quiet_end) return;
                        void runMutation(async () => {
                          await apiClient.updateRules({
                            ...rulesQuery.data!,
                            quiet_end: val,
                          });
                          qc.invalidateQueries({ queryKey: ["rules"] });
                          qc.invalidateQueries({ queryKey: ["notification_policy"] });
                          return "Heures calmes mises à jour.";
                        });
                      }}
                    />
                  </label>
                </div>
                <div className="mono muted" style={{ fontSize: "var(--fs-xs)" }}>
                  Urgence minimale la nuit : Niveau {policyQuery.data?.quiet_allow_urgency ?? 4} ·
                  Contacts prioritaires :{" "}
                  {rulesQuery.data.vip_contacts.map((v) => v.name).join(", ") || "aucun"}
                </div>
              </div>
            </section>
          )}

          {/* Notifications, approbations et ordres persistants */}
          {policyQuery.data && (
            <section id="notifications" className="settings__section">
              <h2>Notifications, approbations et ordres persistants</h2>
              <p>
                Canaux d'alerte actifs (Interface Web, Voix locale, Telegram), délai d'approbation
                et consignes durables de notification.
              </p>

              <div className="card stack">
                <div className="cluster" style={{ justifyContent: "space-between" }}>
                  <div>
                    <strong>Notifications proactives</strong>
                    <div className="muted" style={{ fontSize: "var(--fs-xs)" }}>
                      Active ou suspend l'envoi des alertes et rappels proactifs.
                    </div>
                  </div>
                  <Segmented<"on" | "off">
                    label="Notifications proactives"
                    value={policyQuery.data.enabled ? "on" : "off"}
                    options={[
                      { value: "on", label: "Activées" },
                      { value: "off", label: "En pause" },
                    ]}
                    onChange={(val) => {
                      void runMutation(async () => {
                        await apiClient.updateNotificationPolicy({
                          enabled: val === "on",
                        });
                        qc.invalidateQueries({ queryKey: ["notification_policy"] });
                        return val === "on"
                          ? "Notifications proactives activées."
                          : "Notifications proactives en pause.";
                      });
                    }}
                  />
                </div>

                <div className="cluster" style={{ justifyContent: "space-between" }}>
                  <div>
                    <strong>Seuil pendant les heures calmes</strong>
                    <div className="muted" style={{ fontSize: "var(--fs-xs)" }}>
                      Niveau d'urgence minimal autorisé à vous interrompre la nuit.
                    </div>
                  </div>
                  <Segmented<"3" | "4">
                    label="Seuil pendant les heures calmes"
                    value={policyQuery.data.quiet_allow_urgency <= 3 ? "3" : "4"}
                    options={[
                      { value: "3", label: "Urgent & Critique (N3+)" },
                      { value: "4", label: "Critique uniquement (N4)" },
                    ]}
                    onChange={(val) => {
                      const urgency = parseInt(val, 10);
                      void runMutation(async () => {
                        await apiClient.updateNotificationPolicy({
                          quiet_allow_urgency: urgency,
                        });
                        qc.invalidateQueries({ queryKey: ["notification_policy"] });
                        return "Seuil nocturne mis à jour.";
                      });
                    }}
                  />
                </div>

                <div className="grid-2" style={{ marginTop: "var(--sp-2)" }}>
                  <label className="field">
                    <span className="field__label">Expiration approbations (secondes)</span>
                    <input
                      key={`ttl:${policyQuery.data.approval_ttl_seconds}`}
                      type="number"
                      min={60}
                      max={3600}
                      className="input mono"
                      defaultValue={policyQuery.data.approval_ttl_seconds}
                      onBlur={(e) => {
                        const num = parseInt(e.target.value, 10);
                        if (!isNaN(num) && num !== policyQuery.data!.approval_ttl_seconds) {
                          void runMutation(async () => {
                            await apiClient.updateNotificationPolicy({
                              approval_ttl_seconds: num,
                            });
                            qc.invalidateQueries({ queryKey: ["notification_policy"] });
                            return "Délai d'expiration mis à jour.";
                          });
                        }
                      }}
                    />
                  </label>
                </div>

                <div className="muted" style={{ fontSize: "var(--fs-xs)" }}>
                  Canaux de transmission actifs :{" "}
                  <code className="mono">Interface Web & Voix locale → Telegram</code>
                </div>
              </div>

              {/* Ordres actifs */}
              <div className="card stack" style={{ marginTop: "var(--sp-3)" }}>
                <h3>Ordres de notification actifs ({ordersQuery.data?.length ?? 0})</h3>
                <p style={{ fontSize: "var(--fs-xs)" }}>
                  Ordres formulés dans la conversation qui persistent après redémarrage.
                </p>

                {(!ordersQuery.data || ordersQuery.data.length === 0) ? (
                  <div className="muted" style={{ fontSize: "var(--fs-sm)" }}>
                    Aucun ordre persistant enregistré pour le moment.
                  </div>
                ) : (
                  <div className="stack" style={{ gap: "var(--sp-2)" }}>
                    {ordersQuery.data.map((order) => (
                      <div
                        key={order.id}
                        className="cluster"
                        style={{
                          justifyContent: "space-between",
                          padding: "var(--sp-2)",
                          background: "var(--bg-card)",
                          borderRadius: "var(--r-md)",
                          border: "1px solid var(--line)",
                        }}
                      >
                        <div>
                          <strong>{order.note || order.text_match || `${order.source_glob}:${order.event_type_glob}`}</strong>
                          <div className="muted mono" style={{ fontSize: "var(--fs-xs)" }}>
                            Urgence {order.min_urgency} · Déclenché {order.fired_count}{order.max_fires ? `/${order.max_fires}` : ""} fois
                            {order.expires_at ? ` · Expire : ${order.expires_at.slice(0, 10)}` : ""}
                          </div>
                        </div>
                        <button
                          type="button"
                          className="btn btn--sm"
                          onClick={() => {
                            void runMutation(async () => {
                              await apiClient.deleteNotificationOrder(order.id);
                              qc.invalidateQueries({ queryKey: ["notification_orders"] });
                              return "Ordre révoqué.";
                            });
                          }}
                        >
                          Révoquer
                        </button>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </section>
          )}

          {/* Capteurs et liste noire */}
          {blacklistQuery.data && (
            <section id="capteurs" className="settings__section">
              <div className="cluster" style={{ justifyContent: "space-between" }}>
                <div>
                  <h2 style={{ fontSize: "var(--fs-lg)" }}>Capteurs et liste noire</h2>
                </div>
                <button
                  type="button"
                  className="btn btn--primary"
                  onClick={() => {
                    const nextPaused = !blacklistQuery.data!.global_paused;
                    void runMutation(async () => {
                      const updated = await apiClient.updateSensorsBlacklist({
                        ...blacklistQuery.data!,
                        global_paused: nextPaused,
                        sensors: blacklistQuery.data!.sensors.map((s) => ({
                          ...s,
                          paused: nextPaused,
                          active: !nextPaused,
                        })),
                      });
                      setSensors(updated.sensors);
                      qc.invalidateQueries({ queryKey: ["blacklist"] });
                      return nextPaused ? "Capteurs mis en pause." : "Capteurs réactivés.";
                    });
                  }}
                >
                  {blacklistQuery.data.global_paused ? "Reactiver tout" : "Pause globale"}
                </button>
              </div>
              <p>
                Applications exclues de toute capture d'écran ou d'analyse contextuelle.
              </p>

              <div className="card card--flush">
                <div className="setting">
                  <div className="setting__text">
                    <div className="setting__label">Mot d'activation vocal (« Jarvis »)</div>
                    <div className="setting__desc">
                      En mode wake word, le micro attend « Jarvis » pour démarrer et « coupe le record » pour revenir en veille.
                    </div>
                  </div>
                  <div className="setting__control">
                    <Segmented<"wake" | "direct">
                      label="Mot d'activation vocal"
                      value={wakeWordEnabled ? "wake" : "direct"}
                      onChange={(mode) => {
                        const enabled = mode === "wake";
                        setWakeWordEnabled(enabled);
                        toast.ok(
                          enabled
                            ? "Wake word « Jarvis » activé."
                            : "Écoute directe activée (sans mot d'activation)."
                        );
                      }}
                      options={[
                        { value: "wake", label: "Wake word « Jarvis »" },
                        { value: "direct", label: "Écoute directe" },
                      ]}
                    />
                  </div>
                </div>

                <div className="setting" style={{ borderTop: "1px solid var(--line)" }}>
                  <div className="setting__text">
                    <div className="setting__label">
                      Seuil de détection du wake word ({Math.round(wakeWordThreshold * 100)} %)
                    </div>
                    <div className="setting__desc">
                      Plus le seuil est bas, plus Jarvis réagit facilement à voix basse ; plus il est haut, moins les bruits ambiants déclenchent l'écoute.
                    </div>
                  </div>
                  <div
                    className="setting__control stack"
                    style={{ alignItems: "flex-end", gap: "0.45rem" }}
                  >
                    <div className="cluster">
                      {[
                        { value: 0.22, label: "Sensible (22 %)" },
                        { value: 0.38, label: "Équilibré (38 %)" },
                        { value: 0.58, label: "Strict (58 %)" },
                      ].map((preset) => (
                        <button
                          key={preset.value}
                          type="button"
                          className={
                            Math.abs(wakeWordThreshold - preset.value) < 0.025
                              ? "btn btn--primary"
                              : "btn"
                          }
                          onClick={() => setWakeWordThreshold(preset.value)}
                        >
                          {preset.label}
                        </button>
                      ))}
                    </div>
                    <input
                      type="range"
                      min={0.15}
                      max={0.75}
                      step={0.02}
                      value={wakeWordThreshold}
                      aria-label="Seuil de détection du wake word"
                      style={{ width: "210px" }}
                      onChange={(e) => setWakeWordThreshold(Number(e.target.value))}
                    />
                  </div>
                </div>

                <div className="setting" style={{ borderTop: "1px solid var(--line)" }}>
                  <div className="setting__text">
                    <div className="setting__label">Atténuer les autres sons quand Jarvis parle</div>
                    <div className="setting__desc">
                      Baisse automatiquement le volume des autres applications (musique, vidéos, navigateur) pendant que Jarvis parle puis le rétablit juste après.
                    </div>
                  </div>
                  <div className="setting__control">
                    <Segmented<"on" | "off">
                      label="Atténuation audio pendant la parole de Jarvis"
                      value={audioDuckingEnabled ? "on" : "off"}
                      onChange={(next) => {
                        const enabled = next === "on";
                        setAudioDuckingEnabled(enabled);
                        if (!enabled) {
                          void apiClient.setAudioDucking(false).catch(() => undefined);
                        }
                        toast.ok(
                          enabled
                            ? "Atténuation des autres sons activée."
                            : "Atténuation des autres sons désactivée."
                        );
                      }}
                      options={[
                        { value: "on", label: "Activé" },
                        { value: "off", label: "Désactivé" },
                      ]}
                    />
                  </div>
                </div>
              </div>

              <div className="card stack">
                <div className="cluster">
                  {blacklistQuery.data.apps.map((appName) => (
                    <span key={appName} className="tag">
                      {appName}
                      <button
                        type="button"
                        className="icon-btn icon-btn--sm"
                        aria-label={`Retirer ${appName}`}
                        onClick={() => {
                          void runMutation(async () => {
                            const updated = await apiClient.updateSensorsBlacklist({
                              ...blacklistQuery.data!,
                              apps: blacklistQuery.data!.apps.filter((a) => a !== appName),
                            });
                            setSensors(updated.sensors);
                            qc.invalidateQueries({ queryKey: ["blacklist"] });
                            return `Application ${appName} retirée.`;
                          });
                        }}
                      >
                        <Icon name="x" size={12} />
                      </button>
                    </span>
                  ))}
                </div>

                <form
                  className="cluster"
                  onSubmit={(e) => {
                    e.preventDefault();
                    const val = newBlacklistApp.trim().toLowerCase();
                    if (!val) return;
                    void runMutation(async () => {
                      const nextApps = Array.from(new Set([...blacklistQuery.data!.apps, val]));
                      await apiClient.updateSensorsBlacklist({
                        ...blacklistQuery.data!,
                        apps: nextApps,
                      });
                      setNewBlacklistApp("");
                      qc.invalidateQueries({ queryKey: ["blacklist"] });
                      return `Application ${val} exclue.`;
                    });
                  }}
                >
                  <input
                    type="text"
                    className="input"
                    style={{ flex: 1 }}
                    placeholder="Application à exclure (ex : signal)"
                    aria-label="Application à exclure"
                    value={newBlacklistApp}
                    onChange={(e) => setNewBlacklistApp(e.target.value)}
                  />
                  <button type="submit" className="btn">
                    Exclure
                  </button>
                </form>
              </div>
            </section>
          )}

          {/* Voix de Jarvis */}
          <section id="voix-lecture" className="settings__section">
            <h2 style={{ fontSize: "var(--fs-lg)" }}>Voix de Jarvis</h2>
            <p>
              Vitesse de lecture de la synthèse vocale. Le réglage s'applique à la voix sur la GUI
              et sur Telegram, et reste enregistré après redémarrage.
            </p>
            <div className="card card--flush">
              <div className="setting">
                <div className="setting__text">
                  <div className="setting__label">Vitesse de lecture</div>
                  <div className="setting__desc">
                    {ttsQuery.isError
                      ? "Réglage indisponible (serveur injoignable)."
                      : `Débit actuel : ${(ttsQuery.data?.speed ?? speedDraft ?? 1.4).toFixed(2)}× (1.00 = normal).`}
                  </div>
                </div>
                <div className="setting__control" style={{ display: "flex", gap: "8px", alignItems: "center" }}>
                  <input
                    type="range"
                    min={0.5}
                    max={2}
                    step={0.05}
                    value={speedDraft ?? ttsQuery.data?.speed ?? 1.4}
                    aria-label="Vitesse de lecture de la voix"
                    onChange={(e) => setSpeedDraft(Number(e.target.value))}
                    style={{ width: "160px" }}
                  />
                  <output style={{ minWidth: "48px", fontVariantNumeric: "tabular-nums" }}>
                    {(speedDraft ?? ttsQuery.data?.speed ?? 1.4).toFixed(2)}×
                  </output>
                  <button
                    type="button"
                    className="btn btn--sm"
                    disabled={speedDraft === null || speedDraft === ttsQuery.data?.speed}
                    onClick={() =>
                      runMutation(async () => {
                        await apiClient.updateTtsSettings({ speed: speedDraft ?? undefined });
                        await qc.invalidateQueries({ queryKey: ["tts_settings"] });
                        setSpeedDraft(null);
                        return "Vitesse de lecture enregistrée.";
                      })
                    }
                  >
                    Appliquer
                  </button>
                </div>
              </div>
            </div>
          </section>

          {/* Voix reconnues */}
          <section id="voix" className="settings__section">
            <h2 style={{ fontSize: "var(--fs-lg)" }}>Voix reconnues</h2>
            <p>
              Ajoutez votre voix ainsi que celles de votre entourage (compagne, amis) pour que Jarvis
              ignore automatiquement toute autre source sonore.
            </p>
            <VoiceProfilesCard />
          </section>
          </>
        )}
      </div>
    </section>
  );
}
