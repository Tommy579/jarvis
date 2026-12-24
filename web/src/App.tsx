import { Suspense, lazy, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { MotionConfig, motion } from "motion/react";
import { apiClient } from "./api/client";
import { CommandPalette, type CommandItem } from "./components/CommandPalette";
import { HeartbeatIndicator } from "./components/HeartbeatIndicator";
import { Icon, type IconName } from "./components/Icon";
import { JarvisLogo } from "./components/JarvisLogo";
import { ErrorBanner, Skeleton, Toaster } from "./components/ui";
import { describeApiError } from "./lib/apiErrors";
import { setSchemePreference, useColorScheme } from "./lib/colorScheme";
import { getAuthToken } from "./lib/authToken";
import { formatModelLabel } from "./lib/modelLabels";
import { SLASH_COMMANDS } from "./lib/slashCommands";
import { prefetchPresetUsageSummaries } from "./lib/usageQuery";
import {
  extractWakeWord,
  isStopRecordCommand,
  shouldAutoStopVoiceRecord,
  shouldUseClientFallbackTts,
} from "./lib/voiceCommands";
import { HomePage } from "./pages/HomePage";
import { AudioEngine } from "./sphere/AudioEngine";
import { useJarvisStore, type ThinkingMode } from "./store/useJarvisStore";
import { toast } from "./store/useToastStore";
import type { SensorName, VisualArtifactPayload } from "./types/generated";
import { JarvisWsClient } from "./ws/client";

const AlertsApprovalsPage = lazy(() =>
  import("./pages/AlertsApprovalsPage").then((m) => ({ default: m.AlertsApprovalsPage }))
);
const ConfigPage = lazy(() =>
  import("./pages/ConfigPage").then((m) => ({ default: m.ConfigPage }))
);
const ConversationPage = lazy(() =>
  import("./pages/ConversationPage").then((m) => ({ default: m.ConversationPage }))
);
const GoalsPage = lazy(() =>
  import("./pages/GoalsPage").then((m) => ({ default: m.GoalsPage }))
);
const MemoryOnboardingPage = lazy(() =>
  import("./pages/MemoryOnboardingPage").then((m) => ({ default: m.MemoryOnboardingPage }))
);
const NotFoundPage = lazy(() =>
  import("./pages/NotFoundPage").then((m) => ({ default: m.NotFoundPage }))
);
const UsagePage = lazy(() =>
  import("./pages/UsagePage").then((m) => ({ default: m.UsagePage }))
);
// three.js ne doit pas entrer dans le bundle initial : la fenetre n'est chargee qu'a l'usage.
const VisualArtifactWindow = lazy(() =>
  import("./components/VisualArtifactWindow").then((m) => ({
    default: m.VisualArtifactWindow,
  }))
);

type AppRoute = "/" | "/conversation" | "/goals" | "/alerts" | "/memory" | "/usage" | "/config" | "/visual" | "/not-found";

const VISUAL_CHANNEL_NAME = "jarvis_visual_channel";

type VisualSyncMessage =
  | { type: "artifact:open"; artifact: VisualArtifactPayload }
  | {
      type: "artifact:sync";
      artifact: VisualArtifactPayload | null;
      stepIndex: number;
      playing: boolean;
      viewMode: "2d" | "3d";
    }
  | { type: "artifact:ready" }
  | {
      type: "artifact:control";
      stepIndex?: number;
      playing?: boolean;
      viewMode?: "2d" | "3d";
    }
  | { type: "artifact:user_closed" }
  | { type: "artifact:close" };

interface RouteMeta {
  path: Exclude<AppRoute, "/not-found">;
  label: string;
  /** Libellé de la barre mobile, où sept entrées se partagent la largeur. */
  shortLabel?: string;
  icon: IconName;
  title: string;
  description: string;
}

const ROUTES: RouteMeta[] = [
  {
    path: "/",
    label: "Accueil",
    icon: "home",
    title: "Jarvis | Accueil vocal",
    description: "Sphère vocale réactive, transcription en direct et capteurs de Jarvis.",
  },
  {
    path: "/conversation",
    label: "Conversation",
    shortLabel: "Fil",
    icon: "chat",
    title: "Jarvis | Conversation",
    description: "Historique complet des échanges, outils appelés et coût par modèle.",
  },
  {
    path: "/goals",
    label: "Agents",
    icon: "workflow",
    title: "Jarvis | Agents",
    description: "Carte en direct des agents, des orchestrateurs et de leurs sous-agents.",
  },
  {
    path: "/alerts",
    label: "Alertes",
    icon: "bell",
    title: "Jarvis | Alertes et approbations",
    description: "Validation des actions à risque et historique des alertes envoyées.",
  },
  {
    path: "/memory",
    label: "Mémoire",
    icon: "memory",
    title: "Jarvis | Mémoire",
    description: "Cerveau 3D des fiches mémoire, faits, wiki personnel, proches et questionnaire de profil.",
  },
  {
    path: "/usage",
    label: "Utilisation",
    shortLabel: "Usage",
    icon: "chart",
    title: "Jarvis | Utilisation",
    description: "Suivi des jetons, coûts et activité par fournisseur et par modèle.",
  },
  {
    path: "/config",
    label: "Configuration",
    shortLabel: "Réglages",
    icon: "sliders",
    title: "Jarvis | Configuration",
    description: "Apparence, modèles, coûts, intégrations, règles d'attention et capteurs.",
  },
];

const SENSOR_LABELS: Record<string, string> = { screen: "écran", mic: "micro", camera: "caméra" };

/**
 * Sections chargees au montage. Chacune dispose de son propre etat d'erreur :
 * une panne reseau sur une section n'empeche plus les autres de s'afficher et
 * ne se traduit plus par une liste vide silencieuse.
 */
type BootstrapSection = "approvals" | "alerts" | "sensors" | "models" | "goals";

const BOOTSTRAP_SECTIONS: BootstrapSection[] = [
  "approvals",
  "alerts",
  "sensors",
  "models",
  "goals",
];

const SECTION_ERROR_FALLBACKS: Record<BootstrapSection, string> = {
  approvals: "Impossible de charger les approbations en attente.",
  alerts: "Impossible de charger le journal des alertes.",
  sensors: "Impossible de charger l'état des capteurs.",
  models: "Impossible de charger la configuration des modèles.",
  goals: "Impossible de charger les objectifs autonomes.",
};

/**
 * Pages qui consomment la section SANS requete propre : le bandeau de section
 * n'apparait que la. Les pages qui interrogent elles-memes l'API (Objectifs,
 * Alertes, Configuration) affichent leur propre bandeau via QueryErrorBanner,
 * ce qui evite tout doublon.
 */
const SECTION_ROUTES: Record<BootstrapSection, AppRoute[]> = {
  approvals: [],
  alerts: [],
  sensors: ["/"],
  models: ["/"],
  goals: ["/", "/conversation"],
};

type SectionErrors = Partial<Record<BootstrapSection, string>>;

function resolveRoute(pathname: string): AppRoute {
  const clean = pathname !== "/" && pathname.endsWith("/") ? pathname.slice(0, -1) : pathname;
  if (clean === "" || clean === "/") return "/";
  if (clean === "/visual") return "/visual";
  if (clean === "/agents") return "/goals";
  const match = ROUTES.find((r) => r.path === clean);
  return match ? match.path : "/not-found";
}

function getRouteMeta(route: AppRoute): { title: string; description: string } {
  if (route === "/visual") {
    return {
      title: "Jarvis | Studio visuel",
      description: "Fenêtre des schémas 2D et modèles 3D synchronisés à la voix.",
    };
  }
  const found = ROUTES.find((r) => r.path === route);
  if (found) return { title: found.title, description: found.description };
  return {
    title: "Jarvis | Page introuvable",
    description: "L'écran demandé n'existe pas dans l'interface.",
  };
}

function isEditableTarget(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false;
  const tag = target.tagName;
  if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || tag === "BUTTON") {
    return true;
  }
  return target.isContentEditable;
}

function isValidVisualArtifact(v: unknown): v is VisualArtifactPayload {
  if (!v || typeof v !== "object" || Array.isArray(v)) return false;
  const obj = v as Record<string, unknown>;
  return (
    typeof obj.id === "string" &&
    obj.id.length > 0 &&
    Array.isArray(obj.elements) &&
    Array.isArray(obj.steps)
  );
}

export function App() {
  const [route, setRoute] = useState<AppRoute>(() =>
    typeof window !== "undefined" ? resolveRoute(window.location.pathname) : "/"
  );
  const [paletteOpen, setPaletteOpen] = useState(false);

  const audioEngine = useMemo(() => new AudioEngine(), []);
  const wsClientRef = useRef<JarvisWsClient | null>(null);
  const ttsReceivedRef = useRef(false);
  const serverTtsActiveRef = useRef(false);
  const voiceTurnQueueRef = useRef<boolean[]>([]);
  const spokenPrefixRef = useRef("");
  const artifactEmittedThisTurnRef = useRef(false);
  const visualWindowRef = useRef<Window | null>(null);
  const visualChannelRef = useRef<BroadcastChannel | null>(null);
  const closedByRemoteRef = useRef(false);
  const isVisualRoute = route === "/visual";
  const [mainSynced, setMainSynced] = useState(false);
  const { resolved: resolvedScheme, system: systemScheme } = useColorScheme();

  const wsConnected = useJarvisStore((s) => s.wsConnected);
  const activeArtifact = useJarvisStore((s) => s.activeArtifact);
  const artifactStepIndex = useJarvisStore((s) => s.artifactStepIndex);
  const artifactPlaying = useJarvisStore((s) => s.artifactPlaying);
  const artifactViewMode = useJarvisStore((s) => s.artifactViewMode);
  const sphereState = useJarvisStore((s) => s.sphereState);
  const activeModel = useJarvisStore((s) => s.activeModel);
  const workspace = useJarvisStore((s) => s.workspace);
  const wakeWordEnabled = useJarvisStore((s) => s.wakeWordEnabled);
  const wakeWordThreshold = useJarvisStore((s) => s.wakeWordThreshold);
  const voiceMode = useJarvisStore((s) => s.voiceMode);
  const theme = useJarvisStore((s) => s.theme);
  const sensors = useJarvisStore((s) => s.sensors);
  const pendingApprovalsCount = useJarvisStore(
    (s) => s.approvals.filter((a) => a.status === "pending").length
  );
  const activeGoalsCount = useJarvisStore((s) =>
    Object.values(s.goals).filter((g) =>
      ["planning", "running", "verifying", "waiting_user", "waiting_approval", "paused_budget"].includes(
        g.status
      )
    ).length
  );
  const lastError = useJarvisStore((s) => s.lastError);

  const micSensor = sensors.find((s) => s.sensor === "mic");
  const micActive = Boolean(micSensor && !micSensor.paused);
  const micActiveRef = useRef(micActive);
  micActiveRef.current = micActive;
  const startMicListeningRef = useRef<() => void>(() => undefined);
  const lastRecognizedSpeechAtRef = useRef<number>(Date.now());
  const isTranscribingRef = useRef(false);
  const wasInterruptedRef = useRef(false);

  const queryClient = useQueryClient();
  const setTheme = useJarvisStore((s) => s.setTheme);
  const setWsConnected = useJarvisStore((s) => s.setWsConnected);
  const setSphereState = useJarvisStore((s) => s.setSphereState);
  const setActivity = useJarvisStore((s) => s.setActivity);
  const setQueuedTurns = useJarvisStore((s) => s.setQueuedTurns);
  const setActiveModel = useJarvisStore((s) => s.setActiveModel);
  const setActiveProvider = useJarvisStore((s) => s.setActiveProvider);
  const setThinkingMode = useJarvisStore((s) => s.setThinkingMode);
  const setMessages = useJarvisStore((s) => s.setMessages);
  const setApprovals = useJarvisStore((s) => s.setApprovals);
  const setAlerts = useJarvisStore((s) => s.setAlerts);
  const setSensors = useJarvisStore((s) => s.setSensors);
  const setError = useJarvisStore((s) => s.setError);
  const setVoiceMode = useJarvisStore((s) => s.setVoiceMode);
  const resolveApprovalLocal = useJarvisStore((s) => s.resolveApprovalLocal);
  const ackAlertLocal = useJarvisStore((s) => s.ackAlertLocal);
  const appendUserMessage = useJarvisStore((s) => s.appendUserMessage);
  const interruptSpeech = useJarvisStore((s) => s.interruptSpeech);
  const handleServerEvent = useJarvisStore((s) => s.handleServerEvent);

  const [sidebarCollapsed, setSidebarCollapsed] = useState<boolean>(() => {
    if (typeof window === "undefined") return false;
    return window.localStorage.getItem("jarvis_sidebar_collapsed") === "1";
  });

  const toggleSidebar = useCallback((collapsed?: boolean) => {
    setSidebarCollapsed((prev) => {
      const next = typeof collapsed === "boolean" ? collapsed : !prev;
      if (typeof window !== "undefined") {
        window.localStorage.setItem("jarvis_sidebar_collapsed", next ? "1" : "0");
      }
      return next;
    });
  }, []);

  const navigate = useCallback((targetPath: string) => {
    const resolved = resolveRoute(targetPath);
    setRoute(resolved);
    if (typeof window !== "undefined" && window.location.pathname !== targetPath) {
      window.history.pushState(null, "", targetPath);
    }
    window.scrollTo({ top: 0 });
  }, []);

  // Erreurs de chargement isolees par section : une panne reseau sur une section
  // n'efface plus les autres et ne produit plus de liste vide trompeuse.
  const [sectionErrors, setSectionErrors] = useState<SectionErrors>({});
  const [retryingSections, setRetryingSections] = useState<
    Partial<Record<BootstrapSection, boolean>>
  >({});
  const bootstrapActiveRef = useRef(true);

  const loadBootstrapSection = useCallback(
    async (section: BootstrapSection): Promise<void> => {
      setRetryingSections((prev) => ({ ...prev, [section]: true }));
      try {
        switch (section) {
          case "approvals": {
            const list = await apiClient.getApprovals();
            if (!bootstrapActiveRef.current) return;
            if (useJarvisStore.getState().approvals.length === 0) {
              setApprovals(list);
            }
            break;
          }
          case "alerts": {
            const list = await apiClient.getAlerts();
            if (!bootstrapActiveRef.current) return;
            if (useJarvisStore.getState().alerts.length === 0) {
              setAlerts(list);
            }
            break;
          }
          case "sensors": {
            const cfg = await apiClient.getSensorsBlacklist();
            if (!bootstrapActiveRef.current) return;
            if (cfg.sensors.length > 0) {
              setSensors(cfg.sensors);
            }
            break;
          }
          case "models": {
            const roles = await apiClient.getModels();
            if (!bootstrapActiveRef.current) return;
            const agentCfg = roles.find((m) => m.role === "agent") ?? roles[0];
            if (agentCfg?.model) {
              setActiveModel(agentCfg.model);
            }
            if (agentCfg?.provider) {
              setActiveProvider(agentCfg.provider);
            }
            if (agentCfg?.thinking_mode) {
              setThinkingMode(agentCfg.thinking_mode);
            }
            break;
          }
          case "goals": {
            const list = await apiClient.getGoals(30);
            if (!bootstrapActiveRef.current) return;
            useJarvisStore.getState().setGoals(list);
            break;
          }
        }
        if (!bootstrapActiveRef.current) return;
        setSectionErrors((prev) => {
          if (!(section in prev)) return prev;
          const next = { ...prev };
          delete next[section];
          return next;
        });
      } catch (err) {
        if (!bootstrapActiveRef.current) return;
        setSectionErrors((prev) => ({
          ...prev,
          [section]: describeApiError(err, SECTION_ERROR_FALLBACKS[section]),
        }));
      } finally {
        if (bootstrapActiveRef.current) {
          setRetryingSections((prev) => ({ ...prev, [section]: false }));
        }
      }
    },
    [setActiveModel, setActiveProvider, setAlerts, setApprovals, setSensors, setThinkingMode]
  );

  const retrySection = useCallback(
    (section: BootstrapSection) => {
      void loadBootstrapSection(section);
    },
    [loadBootstrapSection]
  );

  /** Sections en erreur qui concernent reellement la page affichee. */
  const visibleSectionErrors = useMemo(
    () =>
      BOOTSTRAP_SECTIONS.filter(
        (section) => Boolean(sectionErrors[section]) && SECTION_ROUTES[section].includes(route)
      ).map((section) => ({ section, message: sectionErrors[section] as string })),
    [route, sectionErrors]
  );

  useEffect(() => {
    const onPopState = () => {
      setRoute(resolveRoute(window.location.pathname));
    };
    window.addEventListener("popstate", onPopState);
    return () => window.removeEventListener("popstate", onPopState);
  }, []);

  useEffect(() => {
    const meta = getRouteMeta(route);
    document.title = pendingApprovalsCount > 0 ? `(${pendingApprovalsCount}) ${meta.title}` : meta.title;
    let tag = document.querySelector('meta[name="description"]');
    if (!tag) {
      tag = document.createElement("meta");
      tag.setAttribute("name", "description");
      document.head.appendChild(tag);
    }
    tag.setAttribute("content", meta.description);
  }, [route, pendingApprovalsCount]);

  useEffect(() => {
    let active = true;
    bootstrapActiveRef.current = true;
    const token = getAuthToken() || undefined;
    const protocol = window.location.protocol === "https:" ? "wss" : "ws";
    const envWs = import.meta.env.VITE_WS_URL as string | undefined;
    const wsUrl = envWs && envWs.length > 0 ? envWs : `${protocol}://${window.location.host}/ws`;

    const openOrFocusVisualWindow = () => {
      const existing = visualWindowRef.current;
      if (existing && !existing.closed) {
        existing.focus();
        return;
      }
      const win = window.open(
        "/visual",
        "jarvis_visual_artifact",
        "popup=yes,width=980,height=660"
      );
      if (win) {
        visualWindowRef.current = win;
        win.focus();
      } else {
        void apiClient.openVisualArtifactWindow().catch(() => undefined);
      }
    };

    let micRestartTimer: number | null = null;
    const goalRefreshTimers = new Map<string, number>();
    const scheduleGoalRefresh = (goalId: string) => {
      if (!goalId || isVisualRoute) return;
      const prevTimer = goalRefreshTimers.get(goalId);
      if (prevTimer !== undefined) {
        window.clearTimeout(prevTimer);
      }
      const timer = window.setTimeout(() => {
        goalRefreshTimers.delete(goalId);
        if (!active) return;
        void apiClient
          .getGoal(goalId)
          .then((full) => {
            if (active) {
              useJarvisStore.getState().upsertGoal(full);
            }
          })
          .catch(() => undefined);
      }, 180);
      goalRefreshTimers.set(goalId, timer);
    };

    const client = new JarvisWsClient({
      url: wsUrl,
      token,
      onEvent: (ev) => {
        if (!active) return;
        if (ev.type === "state" && ev.payload.value === "thinking") {
          ttsReceivedRef.current = false;
          serverTtsActiveRef.current = voiceTurnQueueRef.current.shift() ?? false;
          spokenPrefixRef.current = "";
          artifactEmittedThisTurnRef.current = false;
        }
        if (ev.type === "visual.artifact") {
          artifactEmittedThisTurnRef.current = true;
          closedByRemoteRef.current = false;
          handleServerEvent(ev);
          if (!isVisualRoute) {
            visualChannelRef.current?.postMessage({
              type: "artifact:open",
              artifact: ev.payload,
            } satisfies VisualSyncMessage);
            openOrFocusVisualWindow();
          }
          return;
        }
        if (ev.type === "visual.artifact.close") {
          if (useJarvisStore.getState().activeArtifact) {
            audioEngine.stopPlayback();
          }
          handleServerEvent(ev);
          if (!isVisualRoute) {
            visualChannelRef.current?.postMessage({ type: "artifact:close" } satisfies VisualSyncMessage);
            const popup = visualWindowRef.current;
            if (popup && !popup.closed) {
              popup.close();
            }
            visualWindowRef.current = null;
          } else {
            closedByRemoteRef.current = true;
            window.close();
          }
          return;
        }
        handleServerEvent(ev);
        if (ev.type === "goal.updated" || ev.type === "goal.intervention") {
          scheduleGoalRefresh(ev.payload.goal_id);
        }
        if (isVisualRoute) {
          return;
        }
        if (
          ev.type === "tool.call" &&
          !spokenPrefixRef.current &&
          shouldUseClientFallbackTts({
            ttsChunkReceived: ttsReceivedRef.current,
            ttsStreamedByServer: false,
            serverTtsActive: serverTtsActiveRef.current,
            artifactNarrating: false,
          })
        ) {
          const streamed = useJarvisStore.getState().streamingText.trim();
          if (streamed.length >= 12) {
            spokenPrefixRef.current = streamed;
            void audioEngine.speakText(streamed, apiClient.speakVoice);
          }
        }
        if (ev.type === "alert" && ev.payload.message && ev.payload.urgency >= 2) {
          void audioEngine.speakText(ev.payload.message, apiClient.speakVoice);
        }
        if (ev.type === "assistant.done") {
          const artifactNarrating =
            artifactEmittedThisTurnRef.current && useJarvisStore.getState().artifactPlaying;
          if (
            shouldUseClientFallbackTts({
              ttsChunkReceived: ttsReceivedRef.current,
              ttsStreamedByServer: Boolean(ev.payload.tts_streamed),
              serverTtsActive: serverTtsActiveRef.current,
              artifactNarrating,
            })
          ) {
            const msgs = useJarvisStore.getState().messages;
            const lastAssistant = [...msgs].reverse().find((m) => m.role === "assistant");
            const fullText = lastAssistant?.content?.trim() ?? "";
            if (fullText && fullText !== spokenPrefixRef.current) {
              const remainder =
                spokenPrefixRef.current && fullText.startsWith(spokenPrefixRef.current)
                  ? fullText.slice(spokenPrefixRef.current.length).trim()
                  : fullText;
              if (remainder) {
                audioEngine.speakText(remainder, apiClient.speakVoice);
              }
            } else if (!fullText && micActiveRef.current) {
              if (micRestartTimer !== null) window.clearTimeout(micRestartTimer);
              micRestartTimer = window.setTimeout(() => {
                micRestartTimer = null;
                if (active && micActiveRef.current) {
                  startMicListeningRef.current();
                }
              }, 500);
            }
          }
          ttsReceivedRef.current = false;
          serverTtsActiveRef.current = false;
        }
      },
      onConnectionChange: (connected) => {
        if (!connected) {
          voiceTurnQueueRef.current = [];
          serverTtsActiveRef.current = false;
        }
        if (active) setWsConnected(connected);
      },
      onTtsChunk: (audioBase64) => {
        if (!active || isVisualRoute) return;
        ttsReceivedRef.current = true;
        audioEngine.cancelPendingSpeak();
        // Texte en cours de lecture : permet au moteur audio de reconnaitre son propre echo.
        const streamed = useJarvisStore.getState().streamingText;
        if (streamed) {
          audioEngine.setSpokenText(streamed);
        }
        audioEngine.playTtsChunk(audioBase64);
      },
    });
    wsClientRef.current = client;
    client.connect();

    if (!isVisualRoute) {
      // Chargement initial : chaque section gere son propre echec. allSettled reste
      // la ceinture de securite si un loader laissait echapper une exception.
      void Promise.allSettled(
        BOOTSTRAP_SECTIONS.map((section) => loadBootstrapSection(section))
      );
    }

    return () => {
      active = false;
      bootstrapActiveRef.current = false;
      if (micRestartTimer !== null) {
        window.clearTimeout(micRestartTimer);
        micRestartTimer = null;
      }
      for (const timer of goalRefreshTimers.values()) {
        window.clearTimeout(timer);
      }
      goalRefreshTimers.clear();
      client.disconnect();
      wsClientRef.current = null;
      audioEngine.dispose();
    };
  }, [
    audioEngine,
    handleServerEvent,
    isVisualRoute,
    loadBootstrapSection,
    setActiveModel,
    setAlerts,
    setApprovals,
    setMessages,
    setSensors,
    setThinkingMode,
    setWsConnected,
  ]);

  // Synchronisation inter-fenetres (fenetre principale <-> /visual)
  useEffect(() => {
    if (typeof BroadcastChannel === "undefined") {
      visualChannelRef.current = null;
      return;
    }
    const ch = new BroadcastChannel(VISUAL_CHANNEL_NAME);
    visualChannelRef.current = ch;

    ch.onmessage = (ev: MessageEvent<VisualSyncMessage>) => {
      const msg = ev.data;
      if (!msg || typeof msg !== "object") return;
      if (!isVisualRoute) {
        if (msg.type === "artifact:ready") {
          const st = useJarvisStore.getState();
          ch.postMessage({
            type: "artifact:sync",
            artifact: st.activeArtifact,
            stepIndex: st.artifactStepIndex,
            playing: st.artifactPlaying,
            viewMode: st.artifactViewMode,
          } satisfies VisualSyncMessage);
        } else if (msg.type === "artifact:control") {
          if (msg.stepIndex !== undefined || msg.playing !== undefined) {
            audioEngine.stopPlayback();
          }
          const st = useJarvisStore.getState();
          if (typeof msg.stepIndex === "number" && Number.isInteger(msg.stepIndex) && msg.stepIndex >= 0) {
            st.setArtifactStepIndex(msg.stepIndex);
          }
          if (typeof msg.playing === "boolean") st.setArtifactPlaying(msg.playing);
          if (msg.viewMode === "2d" || msg.viewMode === "3d") st.setArtifactViewMode(msg.viewMode);
        } else if (msg.type === "artifact:user_closed") {
          if (useJarvisStore.getState().activeArtifact) {
            audioEngine.stopPlayback();
          }
          useJarvisStore.getState().closeArtifact();
          visualWindowRef.current = null;
          void apiClient.closeVisualArtifact().catch(() => undefined);
        }
        return;
      }

      if (msg.type === "artifact:open") {
        if (!isValidVisualArtifact(msg.artifact)) return;
        setMainSynced(true);
        closedByRemoteRef.current = false;
        handleServerEvent({ type: "visual.artifact", payload: msg.artifact });
      } else if (msg.type === "artifact:sync") {
        setMainSynced(true);
        const st = useJarvisStore.getState();
        if (msg.artifact !== null && !isValidVisualArtifact(msg.artifact)) return;
        if (msg.artifact && st.activeArtifact?.id !== msg.artifact.id) {
          st.setActiveArtifact(msg.artifact);
        } else if (!msg.artifact && st.activeArtifact) {
          st.closeArtifact();
        }
        if (msg.artifact) {
          if (typeof msg.stepIndex === "number" && Number.isInteger(msg.stepIndex) && msg.stepIndex >= 0) {
            st.setArtifactStepIndex(msg.stepIndex);
          }
          if (typeof msg.playing === "boolean") st.setArtifactPlaying(msg.playing);
          if (msg.viewMode === "2d" || msg.viewMode === "3d") st.setArtifactViewMode(msg.viewMode);
        }
      } else if (msg.type === "artifact:close") {
        closedByRemoteRef.current = true;
        audioEngine.stopPlayback();
        useJarvisStore.getState().closeArtifact();
        window.close();
      }
    };

    if (isVisualRoute) {
      try {
        const raw = window.localStorage.getItem("jarvis_active_artifact");
        if (raw && !useJarvisStore.getState().activeArtifact) {
          const parsed: unknown = JSON.parse(raw);
          if (isValidVisualArtifact(parsed)) {
            useJarvisStore.getState().setActiveArtifact(parsed);
          }
        }
      } catch {
        // ignore
      }
      void apiClient
        .getActiveVisualArtifact()
        .then((res) => {
          const st = useJarvisStore.getState();
          if (res.artifact && st.activeArtifact?.id !== res.artifact.id) {
            st.setActiveArtifact(res.artifact);
          } else if (!res.artifact && st.activeArtifact) {
            st.closeArtifact();
          }
        })
        .catch(() => undefined);
      ch.postMessage({ type: "artifact:ready" } satisfies VisualSyncMessage);

      const handlePageHide = () => {
        if (!closedByRemoteRef.current && useJarvisStore.getState().activeArtifact) {
          ch.postMessage({ type: "artifact:user_closed" } satisfies VisualSyncMessage);
          useJarvisStore.getState().closeArtifact();
          void apiClient.closeVisualArtifact({ keepalive: true }).catch(() => undefined);
        }
      };
      window.addEventListener("pagehide", handlePageHide);
      return () => {
        window.removeEventListener("pagehide", handlePageHide);
        ch.close();
        visualChannelRef.current = null;
      };
    }

    return () => {
      ch.close();
      visualChannelRef.current = null;
    };
  }, [audioEngine, handleServerEvent, isVisualRoute]);

  // Diffusion de l'etat de lecture vers /visual depuis la fenetre principale
  useEffect(() => {
    if (isVisualRoute || !visualChannelRef.current) return;
    visualChannelRef.current.postMessage({
      type: "artifact:sync",
      artifact: activeArtifact,
      stepIndex: artifactStepIndex,
      playing: artifactPlaying,
      viewMode: artifactViewMode,
    } satisfies VisualSyncMessage);
  }, [activeArtifact, artifactPlaying, artifactStepIndex, artifactViewMode, isVisualRoute]);

  // Narration vocale synchronisee depuis la fenetre principale (evite les doublons d'echo)
  useEffect(() => {
    if (isVisualRoute || !activeArtifact || !artifactPlaying || activeArtifact.steps.length === 0) {
      return;
    }
    const step = activeArtifact.steps[artifactStepIndex];
    if (!step) {
      useJarvisStore.getState().setArtifactPlaying(false);
      return;
    }
    let cancelled = false;
    void audioEngine
      .speakText(step.spoken_text, apiClient.speakVoice, { fallbackSilentWait: true })
      .then((completed) => {
        if (cancelled) return;
        const st = useJarvisStore.getState();
        if (!completed) {
          st.setArtifactPlaying(false);
          return;
        }
        if (artifactStepIndex < activeArtifact.steps.length - 1) {
          st.setArtifactStepIndex(artifactStepIndex + 1);
        } else {
          st.setArtifactPlaying(false);
        }
      });
    return () => {
      cancelled = true;
    };
  }, [activeArtifact, artifactPlaying, artifactStepIndex, audioEngine, isVisualRoute]);

  const handleSelectModel = useCallback(
    (model: string, provider?: string) => {
      setActiveModel(model);
      if (provider) {
        setActiveProvider(provider);
      }
      wsClientRef.current?.send({
        type: "settings.model",
        payload: { role: "agent", model, provider: provider ?? null, thinking_mode: null },
      });
      apiClient
        .updateRoleModel("agent", model, undefined, undefined, provider)
        .then((updated) => {
          setActiveProvider(updated.provider);
          return queryClient.invalidateQueries({ queryKey: ["models"] });
        })
        .catch((err) => toast.error(describeApiError(err, "Le modèle n'a pas été enregistré.")));
    },
    [queryClient, setActiveModel, setActiveProvider]
  );

  const handleSelectThinking = useCallback(
    (mode: ThinkingMode) => {
      setThinkingMode(mode);
      apiClient
        .updateThinkingMode(mode)
        .then(() => queryClient.invalidateQueries({ queryKey: ["models"] }))
        .catch((err) =>
          toast.error(describeApiError(err, "Le mode de raisonnement n'a pas été enregistré."))
        );
    },
    [queryClient, setThinkingMode]
  );

  const handleSendText = useCallback(
    async (text: string) => {
      audioEngine.unlock();
      ttsReceivedRef.current = false;
      setError(null);
      const overwrite = wasInterruptedRef.current;
      wasInterruptedRef.current = false;
      useJarvisStore.getState().clearTranscripts();

      let outgoingText = text.trim();
      const store = useJarvisStore.getState();

      // Interception des commandes slash (compatibles MoA + /goal Jarvis)
      if (outgoingText.startsWith("/")) {
        const spaceIdx = outgoingText.indexOf(" ");
        const cleanCmd = (spaceIdx === -1 ? outgoingText : outgoingText.slice(0, spaceIdx)).toLowerCase();
        const cleanArg = spaceIdx === -1 ? "" : outgoingText.slice(spaceIdx + 1).trim();

        if (cleanCmd === "/clear" || cleanCmd === "/new") {
          store.clearMessagesLocal();
          void queryClient.invalidateQueries({ queryKey: ["messages"] });
          apiClient.clearMessages().catch(() => undefined);
          toast.ok("Nouvelle conversation démarrée (contexte vidé).");
          return;
        }

        if (cleanCmd === "/context" || cleanCmd === "/ctx") {
          try {
            const info = await apiClient.getContextBreakdown();
            const rows = info.sections
              .map((sec) => {
                const pct =
                  info.total_tokens > 0
                    ? `${((sec.tokens / info.total_tokens) * 100).toFixed(1)}%`
                    : "0.0%";
                return `| ${sec.label} | ${sec.tokens.toLocaleString("fr-FR")} | ${pct} | ${sec.items} |`;
              })
              .join("\n");
            const lastInLine =
              info.last_prompt_tokens > 0
                ? ` · Dernier appel : **${info.last_prompt_tokens.toLocaleString("fr-FR")}** tokens_in`
                : "";
            store.appendSystemMessage(
              `### Répartition du contexte\n\n` +
                `Modèle : \`${info.model}\` (\`${info.thinking_mode}\`) · ` +
                `Total estimé : **${info.total_tokens.toLocaleString("fr-FR")}** / ${info.context_window.toLocaleString("fr-FR")} jetons (**${info.usage_pct}%**) · ` +
                `Historique RAM : **${info.history_count}** msg (budget ${info.history_budget.toLocaleString("fr-FR")})${lastInLine}\n\n` +
                `| Section | Jetons | Part | Éléments |\n` +
                `| --- | ---: | ---: | ---: |\n` +
                rows
            );
          } catch {
            store.appendSystemMessage("Impossible de récupérer la répartition du contexte.");
          }
          return;
        }

        if (cleanCmd === "/compact") {
          try {
            const res = await apiClient.compactContext();
            const summaryPart = res.summary ? `\n\n${res.summary}` : "";
            store.appendSystemMessage(
              `### Contexte compacté\n\n` +
                `${res.messages_before} → **${res.messages_after}** messages · ` +
                `${res.tokens_before.toLocaleString("fr-FR")} → **${res.tokens_after.toLocaleString("fr-FR")}** jetons ` +
                `(**-${res.tokens_saved.toLocaleString("fr-FR")}** jetons)${summaryPart}`
            );
            toast.ok(`Contexte compacté (-${res.tokens_saved.toLocaleString("fr-FR")} jetons).`);
          } catch {
            store.appendSystemMessage("Impossible de compacter le contexte.");
          }
          return;
        }

        if (cleanCmd === "/skills" || cleanCmd === "/skill") {
          navigate("/config#skills");
          return;
        }

        if (cleanCmd === "/settings" || cleanCmd === "/config") {
          navigate("/config");
          return;
        }

        if (cleanCmd === "/tint" || cleanCmd === "/theme") {
          const nextTheme = store.theme === "amber" ? "jarvis-blue" : "amber";
          setTheme(nextTheme);
          toast.ok(nextTheme === "amber" ? "Accent laiton activé." : "Accent bleu Jarvis activé.");
          return;
        }

        if (cleanCmd === "/workspace") {
          if (!cleanArg) {
            store.appendSystemMessage(
              store.workspace
                ? `Workspace actif : ${store.workspace}\nUtilisez /workspace <dossier> pour changer ou /workspace reset pour désactiver.`
                : "Aucun workspace actif. Tapez /workspace <dossier> pour définir le dossier de travail."
            );
            return;
          }
          if (["reset", "clear", "off"].includes(cleanArg.toLowerCase())) {
            store.setWorkspace(null);
            store.appendSystemMessage("Workspace réinitialisé : mode standard actif.");
            return;
          }
          const argSpace = cleanArg.indexOf(" ");
          const targetWs = argSpace === -1 ? cleanArg : cleanArg.slice(0, argSpace).trim();
          const promptAfter = argSpace === -1 ? "" : cleanArg.slice(argSpace + 1).trim();
          let resolvedWs = targetWs;
          try {
            const resolved = await apiClient.resolveWorkspace(targetWs);
            if (!resolved.found || !resolved.display) {
              store.appendSystemMessage(
                `Dossier introuvable : \`${targetWs}\`. Indique un chemin existant (ex. : \`~/Documents/marges\`).`
              );
              return;
            }
            resolvedWs = resolved.display;
          } catch {
            // Passerelle hors ligne : conserver le chemin saisi tel quel
          }
          store.setWorkspace(resolvedWs);
          if (!promptAfter) {
            store.appendSystemMessage(`Workspace actif défini sur : ${resolvedWs}`);
            return;
          }
          outgoingText = promptAfter;
        } else if (cleanCmd === "/local" || cleanCmd === "/council" || cleanCmd === "/moa") {
          const targetModel = cleanCmd === "/local" ? "qwen3.5:2b" : "gemini-3.1-pro-preview";
          try {
            if (store.activeModel !== "qwen3.5:2b" && store.activeModel !== "gemini-3.1-pro-preview") {
              window.localStorage.setItem("jarvis_auto_model", store.activeModel);
            }
          } catch {
            // stockage indisponible
          }
          handleSelectModel(targetModel);
          if (!cleanArg) {
            store.appendSystemMessage(
              cleanCmd === "/local"
                ? `Modèle local activé (${targetModel}).`
                : `Mode conseil avancé activé (${targetModel}).`
            );
            return;
          }
          outgoingText = cleanArg;
        } else if (cleanCmd === "/ask") {
          if (!cleanArg) {
            store.appendSystemMessage(
              "Usage : `/ask <demande>` — active les notifications d'approbation pour les commandes terminal à partir du niveau 3."
            );
            return;
          }
          if (/^\/goal(?:\s+|$)/i.test(cleanArg)) {
            const goalRest = cleanArg.replace(/^\/goal\s*/i, "").trim();
            outgoingText = goalRest ? `/goal /ask ${goalRest}` : "/goal";
          }
        } else if (cleanCmd === "/auto") {
          let defaultModel = "deepseek/deepseek-v4.1-flash-1017";
          try {
            defaultModel = window.localStorage.getItem("jarvis_auto_model") || defaultModel;
          } catch {
            // stockage indisponible
          }
          handleSelectModel(defaultModel);
          store.appendSystemMessage(`Routage automatique rétabli (modèle : ${defaultModel}).`);
          return;
        } else if (cleanCmd === "/status") {
          const activeSensors = store.sensors
            .map((s) => `${s.sensor} (${s.paused ? "pause" : s.active ? "actif" : "inactif"})`)
            .join(", ");
          try {
            const [health, activity] = await Promise.all([
              apiClient.getHealth().catch(() => null),
              apiClient.getActivity().catch(() => null),
            ]);
            const activityLabel = activity
              ? activity.label
              : "indisponible";
            store.appendSystemMessage(
              `### État des services\n\n` +
                `| Service | État |\n` +
                `| --- | --- |\n` +
                `| Passerelle | ${health?.status === "ok" ? "En ligne" : "Hors ligne"} |\n` +
                `| WebSocket | ${store.wsConnected ? "Connecté" : "Déconnecté"} |\n` +
                `| Modèle actif | \`${store.activeModel}\` |\n` +
                `| Raisonnement | \`${store.thinkingMode}\` |\n` +
                `| Workspace | ${store.workspace ? `\`${store.workspace}\`` : "aucun"} |\n` +
                `| Capteurs | ${activeSensors} |\n` +
                `| Activité | ${activityLabel} |`
            );
          } catch {
            store.appendSystemMessage("Impossible de récupérer l'état complet des services.");
          }
          return;
        } else if (cleanCmd === "/model" || cleanCmd === "/models") {
          try {
            const roles = await apiClient.getModels();
            const rows = roles.map((r) => `| ${r.role} | \`${r.model}\` |`).join("\n");
            store.appendSystemMessage(
              `### Configuration des modèles\n\n` +
                `Modèle actif : \`${store.activeModel}\` · Raisonnement : \`${store.thinkingMode}\`\n\n` +
                `| Rôle | Modèle |\n` +
                `| --- | --- |\n` +
                rows
            );
          } catch {
            store.appendSystemMessage(`Modèle actif : \`${store.activeModel}\``);
          }
          return;
        } else if (cleanCmd === "/usage" || cleanCmd === "/tokens") {
          const fmtTokens = (n: number): string => {
            if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(1)}M`;
            if (n >= 1_000) return `${(n / 1_000).toFixed(1)}k`;
            return String(n);
          };
          try {
            const [daily, budget] = await Promise.all([
              apiClient.getDailyUsage(),
              apiClient.getDailyBudget().catch(() => ({ daily_budget_usd: 0 })),
            ]);
            const byModelMap = new Map<
              string,
              { model: string; tokens_in: number; tokens_out: number; cost: number }
            >();
            for (const d of daily) {
              const prev = byModelMap.get(d.model) ?? {
                model: d.model,
                tokens_in: 0,
                tokens_out: 0,
                cost: 0,
              };
              prev.tokens_in += d.tokens_in || 0;
              prev.tokens_out += d.tokens_out || 0;
              prev.cost += d.cost || 0;
              byModelMap.set(d.model, prev);
            }
            const aggregated = Array.from(byModelMap.values()).sort(
              (a, b) => b.cost - a.cost || b.tokens_in + b.tokens_out - (a.tokens_in + a.tokens_out)
            );
            const totalIn = aggregated.reduce((acc, item) => acc + item.tokens_in, 0);
            const totalOut = aggregated.reduce((acc, item) => acc + item.tokens_out, 0);
            const totalCost = aggregated.reduce((acc, item) => acc + item.cost, 0);

            const header =
              `### Usage IA du jour\n\n` +
              `Total : **${fmtTokens(totalIn)}** → **${fmtTokens(totalOut)}** jetons · ` +
              `**$${totalCost.toFixed(2)}** / $${budget.daily_budget_usd.toFixed(2)}`;

            if (aggregated.length === 0) {
              store.appendSystemMessage(`${header}\n\nAucune consommation enregistrée aujourd'hui.`);
            } else {
              const rows = aggregated
                .map(
                  (d) =>
                    `| \`${d.model}\` | ${fmtTokens(d.tokens_in)} | ${fmtTokens(d.tokens_out)} | $${d.cost.toFixed(4)} |`
                )
                .join("\n");
              store.appendSystemMessage(
                `${header}\n\n| Modèle | Entrée | Sortie | Coût |\n| --- | ---: | ---: | ---: |\n${rows}`
              );
            }
          } catch {
            store.appendSystemMessage("Impossible de récupérer les statistiques d'usage.");
          }
          return;
        } else if (cleanCmd === "/help" || cleanCmd === "/aide") {
          const rows = SLASH_COMMANDS.map((c) => {
            const signature = c.arg ? `\`${c.cmd} ${c.arg}\`` : `\`${c.cmd}\``;
            const aliases = c.aliases?.length ? ` (${c.aliases.join(", ")})` : "";
            return `| ${signature}${aliases} | ${c.desc} |`;
          }).join("\n");
          store.appendSystemMessage(
            `### Commandes disponibles\n\n| Commande | Description |\n| --- | --- |\n${rows}`
          );
          return;
        }
      }

      appendUserMessage(outgoingText, overwrite);

      const isAskMode = useJarvisStore.getState().terminalMode === "ask";
      const isSlashGoal = /^\/goal(?:\s+|$)/i.test(outgoingText);
      if (isSlashGoal || useJarvisStore.getState().goalMode) {
        let goalPrompt = isSlashGoal ? outgoingText.replace(/^\/goal\s*/i, "").trim() : outgoingText;
        if (!goalPrompt) {
          setError("Précise l'objectif à lancer après /goal.");
          return;
        }
        if (isAskMode && !/^\/ask(?:\s|$)/i.test(goalPrompt)) {
          goalPrompt = `/ask ${goalPrompt}`;
        }
        try {
          const created = await apiClient.createGoal({
            goal: goalPrompt,
            notify_on_finish: true,
          });
          useJarvisStore.getState().upsertGoal(created);
          return;
        } catch (err) {
          setError(err instanceof Error ? err.message : "Impossible de lancer l'objectif.");
          return;
        }
      }

      const activeWorkspace = useJarvisStore.getState().workspace;
      const effectiveOutgoing =
        isAskMode && !/^\/ask(?:\s|$)/i.test(outgoingText) ? `/ask ${outgoingText}` : outgoingText;
      const payloadText = activeWorkspace
        ? `[Workspace actif : ${activeWorkspace}]\n${effectiveOutgoing}`
        : effectiveOutgoing;

      if (wsClientRef.current && useJarvisStore.getState().wsConnected) {
        const voiceOn =
          micActiveRef.current || useJarvisStore.getState().voiceMode !== "off";
        voiceTurnQueueRef.current.push(voiceOn);
        wsClientRef.current.send({
          type: "user.text",
          payload: { text: payloadText, voice: voiceOn },
        });
        return;
      }
      setSphereState("thinking");
      try {
        const saved = await apiClient.sendMessage(payloadText);
        const latest = await apiClient.getMessages();
        setMessages(latest);
        if (saved?.content) {
          audioEngine.speakText(saved.content, apiClient.speakVoice);
        }
      } catch (err) {
        setError(err instanceof Error ? err.message : "Échec de l'envoi du message.");
      } finally {
        setSphereState("idle");
      }
    },
    [appendUserMessage, audioEngine, handleSelectModel, navigate, setError, setMessages, setSphereState, setTheme]
  );

  const handleToggleSensor = useCallback(
    async (sensor: SensorName, paused: boolean) => {
      if (sensor === "mic" && !paused) {
        audioEngine.unlock();
      }
      setError(null);
      try {
        const cfg = await apiClient.toggleSensor(sensor, paused);
        setSensors(cfg.sensors);
      } catch (err) {
        setError(err instanceof Error ? err.message : `Impossible de modifier le capteur ${sensor}.`);
        apiClient
          .getSensorsBlacklist()
          .then((cfg) => setSensors(cfg.sensors))
          .catch(() => undefined);
      }
    },
    [setError, setSensors]
  );

  const stopActiveVoiceRecord = useCallback(
    (reasonMessage: string) => {
      const st = useJarvisStore.getState();
      audioEngine.playChime("sleep");
      useJarvisStore.getState().clearTranscripts();
      if (st.wakeWordEnabled) {
        audioEngine.setStandbyMode(true);
        setVoiceMode("standby");
        setSphereState(st.wsConnected ? "idle" : "offline");
      } else {
        void handleToggleSensor("mic", true);
      }
      toast.info(reasonMessage);
    },
    [audioEngine, handleToggleSensor, setSphereState, setVoiceMode]
  );

  const startMicListening = useCallback(() => {
    if (!micActiveRef.current) return;
    audioEngine.stopPlayback();
    const useStandby = useJarvisStore.getState().wakeWordEnabled;
    audioEngine.setWakeWordThreshold(useJarvisStore.getState().wakeWordThreshold);
    audioEngine.setStandbyMode(useStandby);
    setVoiceMode(useStandby ? "standby" : "active");
    if (useStandby) {
      const st = useJarvisStore.getState();
      setSphereState(st.wsConnected ? "idle" : "offline");
    } else {
      lastRecognizedSpeechAtRef.current = Date.now();
      setSphereState("listening");
    }

    const restoreMicSphereState = () => {
      const st = useJarvisStore.getState();
      if (!audioEngine.isPlaying()) {
        const activeListening = micActiveRef.current && st.voiceMode === "active";
        setSphereState(activeListening ? "listening" : st.wsConnected ? "idle" : "offline");
      }
    };

    audioEngine
      .startMicrophone({
        onBargeIn: () => {
          wasInterruptedRef.current = true;
          voiceTurnQueueRef.current = [];
          serverTtsActiveRef.current = false;
          lastRecognizedSpeechAtRef.current = Date.now();
          audioEngine.stopPlayback();
          interruptSpeech();
          const st = useJarvisStore.getState();
          setSphereState(st.voiceMode === "active" ? "listening" : st.wsConnected ? "idle" : "offline");
        },
        onLiveTranscript: (text) => {
          if (useJarvisStore.getState().voiceMode !== "active") return;
          useJarvisStore.getState().handleServerEvent({
            type: "transcript.partial",
            payload: { text, speaker: "user" },
          });
        },
        onUtterance: (wavBase64, mimeType) => {
          if (isTranscribingRef.current) return;
          const storeNow = useJarvisStore.getState();
          const inStandby = storeNow.voiceMode === "standby" && storeNow.wakeWordEnabled;
          isTranscribingRef.current = true;

          if (inStandby) {
            apiClient
              .wakeCheckVoice(wavBase64, mimeType, storeNow.wakeWordThreshold)
              .catch(() => apiClient.transcribeVoice(wavBase64, mimeType))
              .then(({ text }) => {
                isTranscribingRef.current = false;
                const { triggered, query } = extractWakeWord(text);
                if (!triggered) return;
                lastRecognizedSpeechAtRef.current = Date.now();
                audioEngine.playChime("wake");
                audioEngine.setStandbyMode(false);
                setVoiceMode("active");
                if (query) {
                  useJarvisStore.getState().handleServerEvent({
                    type: "transcript.final",
                    payload: { text: query, speaker: "user" },
                  });
                  void handleSendText(query);
                } else {
                  setSphereState("listening");
                  toast.info("À l'écoute — dites « coupe le record » pour mettre en veille.");
                }
              })
              .catch(() => {
                isTranscribingRef.current = false;
              });
            return;
          }

          setSphereState("thinking");
          apiClient
            .transcribeVoice(wavBase64, mimeType)
            .then(({ text }) => {
              isTranscribingRef.current = false;
              const cleaned = text.trim();
              if (!cleaned) {
                restoreMicSphereState();
                return;
              }
              lastRecognizedSpeechAtRef.current = Date.now();
              if (useJarvisStore.getState().wakeWordEnabled && isStopRecordCommand(cleaned)) {
                stopActiveVoiceRecord("Mise en veille vocale — dites « Jarvis » pour reprendre.");
                return;
              }
              useJarvisStore.getState().handleServerEvent({
                type: "transcript.final",
                payload: { text: cleaned, speaker: "user" },
              });
              void handleSendText(cleaned);
            })
            .catch((err) => {
              isTranscribingRef.current = false;
              setError(err instanceof Error ? err.message : "Échec de la transcription vocale.");
              restoreMicSphereState();
            });
        },
      })
      .then((ok) => {
        if (!ok) {
          setVoiceMode("off");
          const st = useJarvisStore.getState();
          setSphereState(st.wsConnected ? "idle" : "offline");
        }
      })
      .catch(() => {
        setVoiceMode("off");
        const st = useJarvisStore.getState();
        setSphereState(st.wsConnected ? "idle" : "offline");
      });
  }, [
    audioEngine,
    handleSendText,
    interruptSpeech,
    setError,
    setSphereState,
    setVoiceMode,
    stopActiveVoiceRecord,
  ]);
  startMicListeningRef.current = startMicListening;

  useEffect(() => {
    audioEngine.setWakeWordThreshold(wakeWordThreshold);
  }, [audioEngine, wakeWordThreshold]);

  useEffect(() => {
    let keepaliveTimer: number | null = null;
    const syncDucking = (playing: boolean) => {
      if (keepaliveTimer !== null) {
        window.clearInterval(keepaliveTimer);
        keepaliveTimer = null;
      }
      if (playing) {
        if (!useJarvisStore.getState().audioDuckingEnabled) return;
        void apiClient.setAudioDucking(true).catch(() => undefined);
        keepaliveTimer = window.setInterval(() => {
          if (audioEngine.isPlaying() && useJarvisStore.getState().audioDuckingEnabled) {
            void apiClient.setAudioDucking(true).catch(() => undefined);
          }
        }, 12_000);
      } else {
        void apiClient.setAudioDucking(false).catch(() => undefined);
      }
    };

    audioEngine.onPlaybackStateChange = syncDucking;
    audioEngine.onPlaybackEnded = () => {
      lastRecognizedSpeechAtRef.current = Date.now();
      const st = useJarvisStore.getState();
      if (st.sphereState === "speaking") {
        const activeListening = micActiveRef.current && st.voiceMode === "active";
        setSphereState(activeListening ? "listening" : st.wsConnected ? "idle" : "offline");
      }
    };
    const restoreOnUnload = () => {
      if (audioEngine.isPlaying()) {
        void apiClient.setAudioDucking(false, 0.22, { keepalive: true }).catch(() => undefined);
      }
    };
    window.addEventListener("beforeunload", restoreOnUnload);
    return () => {
      window.removeEventListener("beforeunload", restoreOnUnload);
      if (keepaliveTimer !== null) window.clearInterval(keepaliveTimer);
      audioEngine.onPlaybackStateChange = undefined;
      audioEngine.onPlaybackEnded = undefined;
      void apiClient.setAudioDucking(false).catch(() => undefined);
    };
  }, [audioEngine, setSphereState]);

  // Activite reelle du serveur : objectifs et taches autonomes tournent hors du tour
  // WebSocket, donc sans evenement "state". Sans ce sondage, le badge affiche
  // « En veille » alors que Jarvis travaille en arriere-plan.
  useEffect(() => {
    let active = true;
    const refresh = () => {
      if (typeof document !== "undefined" && document.hidden) return;
      apiClient
        .getActivity()
        .then((a) => {
          if (active) setActivity(a);
        })
        .catch(() => undefined);
    };
    const onVis = () => {
      if (!document.hidden) refresh();
    };
    refresh();
    const timer = window.setInterval(refresh, 4000);
    document.addEventListener("visibilitychange", onVis);
    return () => {
      active = false;
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", onVis);
    };
  }, [setActivity]);

  useEffect(() => {
    if (voiceMode !== "active") return;
    lastRecognizedSpeechAtRef.current = Date.now();
    const timer = window.setInterval(() => {
      const st = useJarvisStore.getState();
      const playing = audioEngine.isPlaying();
      if (!isTranscribingRef.current && (playing || st.sphereState === "speaking" || st.sphereState === "thinking")) {
        lastRecognizedSpeechAtRef.current = Date.now();
        return;
      }
      if (
        shouldAutoStopVoiceRecord({
          voiceMode: st.voiceMode,
          sphereState: st.sphereState,
          isTranscribing: isTranscribingRef.current,
          isPlayingAudio: playing,
          lastRecognizedAtMs: lastRecognizedSpeechAtRef.current,
          nowMs: Date.now(),
        })
      ) {
        stopActiveVoiceRecord(
          st.wakeWordEnabled
            ? "Aucune voix reconnue depuis 10 s — mise en veille vocale."
            : "Aucune voix reconnue depuis 10 s — micro coupé."
        );
      }
    }, 500);
    return () => window.clearInterval(timer);
  }, [voiceMode, audioEngine, stopActiveVoiceRecord]);

  useEffect(() => {
    if (isVisualRoute) return;
    if (micActive) {
      startMicListening();
    } else {
      audioEngine.stopMicrophone();
      audioEngine.setStandbyMode(false);
      setVoiceMode("off");
      const st = useJarvisStore.getState();
      if (st.sphereState === "listening") {
        setSphereState(st.wsConnected ? "idle" : "offline");
      }
    }
  }, [isVisualRoute, micActive, wakeWordEnabled, startMicListening, audioEngine, setSphereState, setVoiceMode]);

  const handleInterrupt = useCallback(() => {
    wasInterruptedRef.current = true;
    voiceTurnQueueRef.current = [];
    serverTtsActiveRef.current = false;
    audioEngine.stopPlayback();
    interruptSpeech();
    // Interruption explicite : le serveur vide la file, on remet le compteur a zero.
    setQueuedTurns(0);
    if (wsClientRef.current && useJarvisStore.getState().wsConnected) {
      wsClientRef.current.send({ type: "user.interrupt", payload: { reason: "user_cancel" } });
    }
    const st = useJarvisStore.getState();
    const activeListening = micActiveRef.current && st.voiceMode === "active";
    setSphereState(activeListening ? "listening" : st.wsConnected ? "idle" : "offline");
  }, [audioEngine, interruptSpeech, setSphereState]);

  const handleApproveAction = useCallback(
    async (id: string, approved: boolean) => {
      // Le serveur fait foi : une demande expirée ou un échec réseau ne doit jamais
      // s'afficher comme approuvé. La route REST diffuse aussi l'évènement WebSocket.
      await apiClient.decideApproval(id, approved);
      resolveApprovalLocal(id, approved);
    },
    [resolveApprovalLocal]
  );

  const handleAckAlert = useCallback(
    async (id: string, tooNoisy = false) => {
      if (tooNoisy) {
        await apiClient.markAlertTooNoisy(id);
      } else {
        await apiClient.ackAlert(id);
      }
      ackAlertLocal(id, tooNoisy);
    },
    [ackAlertLocal]
  );

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      // Maj+Tab ne bascule le mode terminal que depuis un champ de saisie de message :
      // partout ailleurs il doit garder son rôle de navigation clavier arrière.
      if (
        e.shiftKey &&
        e.key === "Tab" &&
        e.target instanceof HTMLElement &&
        e.target.classList.contains("composer__input")
      ) {
        e.preventDefault();
        const nextMode = useJarvisStore.getState().toggleTerminalMode();
        toast.ok(
          nextMode === "ask"
            ? "Mode Ask activé (approbation terminal niveau 3+)."
            : "Mode Auto activé (commandes terminal sans approbation)."
        );
        return;
      }
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setPaletteOpen((prev) => !prev);
        return;
      }
      if (e.key === "Escape") {
        if (paletteOpen) {
          setPaletteOpen(false);
        } else {
          handleInterrupt();
        }
        return;
      }
      if (e.code === "Space" && !e.repeat && !paletteOpen && !isEditableTarget(e.target)) {
        e.preventDefault();
        const mic = sensors.find((s) => s.sensor === "mic");
        if (mic) {
          void handleToggleSensor("mic", !mic.paused);
        }
      }
    };

    window.addEventListener("keydown", onKeyDown);
    return () => {
      window.removeEventListener("keydown", onKeyDown);
    };
  }, [handleInterrupt, handleToggleSensor, paletteOpen, sensors]);

  const commands = useMemo<CommandItem[]>(() => {
    const navCommands: CommandItem[] = ROUTES.map((r) => ({
      id: `nav_${r.path}`,
      label: `Aller à ${r.label}`,
      hint: "Navigation",
      icon: r.icon,
      action: () => navigate(r.path),
    }));
    const sensorCommands: CommandItem[] = sensors.map((s) => ({
      id: `sensor_${s.sensor}`,
      label: `${s.paused ? "Activer" : "Mettre en pause"} le capteur ${SENSOR_LABELS[s.sensor] ?? s.sensor}`,
      hint: "Capteur",
      icon: s.sensor === "mic" ? "mic" : s.sensor === "camera" ? "camera" : "monitor",
      action: () => handleToggleSensor(s.sensor, !s.paused),
    }));
    const nextScheme = resolvedScheme === "dark" ? "light" : "dark";
    return [
      ...navCommands,
      {
        id: "toggle_scheme",
        label: nextScheme === "dark" ? "Passer en mode sombre" : "Passer en mode clair",
        hint: "Apparence",
        icon: nextScheme === "dark" ? "moon" : "sun",
        // Revenir au choix du systeme plutot que de figer une valeur identique.
        action: () => setSchemePreference(nextScheme === systemScheme ? "system" : nextScheme),
      },
      {
        id: "toggle_accent",
        label: theme === "amber" ? "Accent bleu" : "Accent laiton",
        hint: "Apparence",
        icon: "sliders",
        action: () => setTheme(theme === "amber" ? "jarvis-blue" : "amber"),
      },
      {
        id: "interrupt_voice",
        label: "Couper la parole de Jarvis",
        hint: "Échap",
        icon: "stop",
        action: handleInterrupt,
      },
      ...sensorCommands,
    ];
  }, [handleInterrupt, handleToggleSensor, navigate, resolvedScheme, sensors, setTheme, systemScheme, theme]);

  const prefetchRoute = useCallback(
    (path: AppRoute) => {
      switch (path) {
        case "/conversation":
          void import("./pages/ConversationPage");
          break;
        case "/goals":
          void import("./pages/GoalsPage");
          break;
        case "/alerts":
          void import("./pages/AlertsApprovalsPage");
          break;
        case "/memory":
          void import("./pages/MemoryOnboardingPage");
          break;
        case "/usage":
          void import("./pages/UsagePage");
          prefetchPresetUsageSummaries(queryClient);
          break;
        case "/config":
          void import("./pages/ConfigPage");
          break;
        default:
          break;
      }
    },
    [queryClient]
  );

  if (isVisualRoute) {
    return (
      <MotionConfig reducedMotion="user">
        <div
          className="artifact-standalone-app"
          data-testid="visual-standalone-app"
          data-scheme={resolvedScheme}
        >
          {activeArtifact ? (
            <Suspense fallback={null}>
              <VisualArtifactWindow
                audioEngine={audioEngine}
                standalone
                voiceSyncEnabled={!mainSynced}
                onControlChange={(ctrl) => {
                  visualChannelRef.current?.postMessage({
                    type: "artifact:control",
                    ...ctrl,
                  } satisfies VisualSyncMessage);
                }}
                onCloseWindow={() => {
                  closedByRemoteRef.current = true;
                  audioEngine.stopPlayback();
                  visualChannelRef.current?.postMessage({
                    type: "artifact:user_closed",
                  } satisfies VisualSyncMessage);
                  useJarvisStore.getState().closeArtifact();
                  void apiClient.closeVisualArtifact().catch(() => undefined);
                  window.close();
                }}
              />
            </Suspense>
          ) : (
            <div className="artifact-empty-state">
              <p className="muted">Aucun visuel actif.</p>
              <button type="button" className="btn btn--sm" onClick={() => window.close()}>
                Fermer la fenêtre
              </button>
            </div>
          )}
          <Toaster />
        </div>
      </MotionConfig>
    );
  }

  return (
    <MotionConfig reducedMotion="user">
      <div
        className="app"
        data-sidebar-collapsed={sidebarCollapsed ? "true" : "false"}
        data-sphere-state={sphereState}
      >
        <a className="skip-link" href="#main-content">
          Aller au contenu principal
        </a>
        <aside className="sidebar">
          <div className="sidebar__header">
            <div className="sidebar__top">
              <div className="brand">
                <JarvisLogo size={28} />
                <span>JARVIS</span>
              </div>
              <button
                type="button"
                className="icon-btn icon-btn--sm sidebar__toggle"
                aria-label={sidebarCollapsed ? "Ouvrir le panneau de gauche" : "Fermer le panneau de gauche"}
                title={sidebarCollapsed ? "Ouvrir le panneau de gauche" : "Fermer le panneau de gauche"}
                aria-expanded={!sidebarCollapsed}
                onClick={() => toggleSidebar(!sidebarCollapsed)}
              >
                <Icon name="panelLeft" size={16} />
              </button>
            </div>
            <HeartbeatIndicator
              status={wsConnected ? "online" : "offline"}
              label={wsConnected ? "Connecté" : "Hors ligne"}
              detail={wsConnected ? undefined : "Service injoignable"}
              size="sm"
              testId="ws-status-badge"
            />
          </div>

          <button
            type="button"
            className="sidebar__search"
            aria-label="Rechercher"
            title="Rechercher (Ctrl K)"
            onClick={() => setPaletteOpen(true)}
          >
            <Icon name="search" size={16} />
            <span>Rechercher</span>
            <span className="kbd">Ctrl K</span>
          </button>

          <nav className="nav" aria-label="Navigation principale">
            {ROUTES.map((item) => {
              const isCurrent = route === item.path;
              return (
                <button
                  key={item.path}
                  type="button"
                  className="nav__item"
                  aria-current={isCurrent ? "page" : undefined}
                  title={sidebarCollapsed ? item.label : undefined}
                  onClick={() => navigate(item.path)}
                  onMouseEnter={() => prefetchRoute(item.path)}
                  onFocus={() => prefetchRoute(item.path)}
                >
                  <Icon name={item.icon} size={18} />
                  <span className="nav__label">{item.label}</span>
                  <span className="nav__label-short" aria-hidden="true">
                    {item.shortLabel ?? item.label}
                  </span>
                  {item.path === "/goals" && activeGoalsCount > 0 && (
                    <span
                      className="nav__badge nav__badge--accent"
                      data-testid="nav-active-goals-count"
                      aria-label={`${activeGoalsCount} objectif(s) actif(s)`}
                    >
                      {activeGoalsCount}
                    </span>
                  )}
                  {item.path === "/alerts" && pendingApprovalsCount > 0 && (
                    <span
                      className="nav__badge"
                      data-testid="nav-pending-count"
                      aria-label={`${pendingApprovalsCount} en attente`}
                    >
                      {pendingApprovalsCount}
                    </span>
                  )}
                </button>
              );
            })}
          </nav>

          <div className="sidebar__footer">
            <div className="sidebar__model" title={activeModel}>
              <span className="sidebar__model-label">Modèle actif</span>
              <span className="sidebar__model-value">{formatModelLabel(activeModel)}</span>
            </div>
            {workspace && (
              <p className="sidebar__workspace" title={workspace}>
                Workspace : {workspace}
              </p>
            )}
            <p className="sidebar__privacy">
              Données enregistrées sur cette machine
            </p>
          </div>
        </aside>

        <main className="main" id="main-content" tabIndex={-1}>
          {(lastError || visibleSectionErrors.length > 0) && (
            <div className="app__banners" style={{ maxWidth: 1080, margin: "0 auto 16px" }}>
              {lastError && (
                <ErrorBanner
                  message={lastError}
                  onDismiss={() => setError(null)}
                  testId="global-error-banner"
                />
              )}
              {visibleSectionErrors.map(({ section, message }) => (
                <ErrorBanner
                  key={section}
                  message={message}
                  onRetry={() => retrySection(section)}
                  retrying={Boolean(retryingSections[section])}
                  testId={`section-error-${section}`}
                />
              ))}
            </div>
          )}

          <motion.div
            key={route}
            initial={{ opacity: 0, y: 3 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: 0.1, ease: [0.22, 1, 0.36, 1] }}
          >
            <Suspense
              fallback={
                <section className="page">
                  <div className="card">
                    <Skeleton lines={5} />
                  </div>
                </section>
              }
            >
              {route === "/" && (
                <HomePage
                  audioEngine={audioEngine}
                  onSendText={handleSendText}
                  onToggleSensor={handleToggleSensor}
                  onSelectModel={handleSelectModel}
                  onSelectThinking={handleSelectThinking}
                  onInterrupt={handleInterrupt}
                  onOpenGoals={() => navigate("/goals")}
                />
              )}
              {route === "/conversation" && (
                <ConversationPage
                  onSendText={handleSendText}
                  onOpenGoals={() => navigate("/goals")}
                />
              )}
              {route === "/goals" && (
                <GoalsPage
                  onOpenVault={() => {
                    navigate("/config");
                    window.setTimeout(() => {
                      document.getElementById("coffre")?.scrollIntoView({ behavior: "smooth" });
                    }, 120);
                  }}
                />
              )}
              {route === "/alerts" && (
                <AlertsApprovalsPage
                  onApproveAction={handleApproveAction}
                  onAckAlert={handleAckAlert}
                />
              )}
              {route === "/memory" && <MemoryOnboardingPage />}
              {route === "/usage" && <UsagePage />}
              {route === "/config" && <ConfigPage onOpenGoals={() => navigate("/goals")} />}
              {route === "/not-found" && <NotFoundPage onGoHome={() => navigate("/")} />}
            </Suspense>
          </motion.div>
        </main>

        <CommandPalette
          open={paletteOpen}
          onClose={() => setPaletteOpen(false)}
          commands={commands}
        />
        <Toaster />
      </div>
    </MotionConfig>
  );
}

export default App;
