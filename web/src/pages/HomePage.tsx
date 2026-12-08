import {
  Suspense,
  lazy,
  useEffect,
  useMemo,
  useRef,
  useState,
  type FormEvent,
} from "react";
import { useQuery } from "@tanstack/react-query";
import { apiClient } from "../api/client";
import { GoalTrackerCard } from "../components/GoalTrackerCard";
import { Icon } from "../components/Icon";
import { RichText } from "../components/RichText";
import { SlashCommandMenu } from "../components/SlashCommandMenu";
import { formatModelLabel, LLM_PROVIDER_OPTIONS, MODELS_BY_PROVIDER } from "../lib/modelLabels";
import { spherePillLabel } from "../lib/stateLabel";
import { useSlashComposer } from "../lib/useSlashComposer";
import { useJarvisStore, type ThinkingMode } from "../store/useJarvisStore";
import type { SensorName } from "../types/generated";
import { AudioEngine } from "../sphere/AudioEngine";
import { SphereFallback2D } from "../sphere/SphereFallback2D";

const VoiceSphere = lazy(() =>
  import("../sphere/VoiceSphere").then((m) => ({ default: m.VoiceSphere }))
);

/** Recherche la séquence ASCII ``\r\n\r\n`` dans un tampon binaire. */
function findHeaderEnd(buf: Uint8Array, from = 0): number {
  for (let i = from; i <= buf.length - 4; i += 1) {
    if (buf[i] === 13 && buf[i + 1] === 10 && buf[i + 2] === 13 && buf[i + 3] === 10) {
      return i;
    }
  }
  return -1;
}

interface HomePageProps {
  audioEngine: AudioEngine;
  onSendText: (text: string) => void;
  onToggleSensor: (sensor: SensorName, paused: boolean) => void;
  onSelectModel: (model: string, provider?: string) => void;
  onSelectThinking: (mode: ThinkingMode) => void;
  onInterrupt: () => void;
  onOpenGoals?: () => void;
}

const QUICK_MODELS = [
  "qwen3.5:2b",
  "qwen3.5:0.8b",
  "gemma4:31b-cloud",
  "nemotron-3-ultra:cloud",
  "minimax-m3:cloud",
  "gemini-4-hydrogen",
  "gemini-4-argon",
  "gemini-4-carbon",
  "gemini-3.5-flash-lite",
  "gemini-3-flash-preview",
  "gemini-3.1-pro-preview",
  "deepseek/deepseek-v4.1-flash-1017",
  "z-ai/glm-5.3",
  "minimax/minimax-m3",
  "moonshotai/kimi-k3",
];

const THINKING_OPTIONS: { value: ThinkingMode; label: string }[] = [
  { value: "auto", label: "Auto" },
  { value: "off", label: "Off" },
  { value: "low", label: "Léger" },
  { value: "medium", label: "Moyen" },
  { value: "high", label: "Profond" },
];

function buildTimeGreeting(name?: string | null): string {
  const hour = new Date().getHours();
  const salutation =
    hour >= 5 && hour < 18
      ? "Bonjour"
      : hour >= 18 && hour < 22
        ? "Bonsoir"
        : "Bonne nuit";
  const cleanName = (name || "").trim();
  return cleanName ? `${salutation}, ${cleanName}` : salutation;
}

export function HomePage({
  audioEngine,
  onSendText,
  onToggleSensor,
  onSelectModel,
  onSelectThinking,
  onInterrupt,
  onOpenGoals,
}: HomePageProps) {
  const sphereState = useJarvisStore((s) => s.sphereState);
  const activity = useJarvisStore((s) => s.activity);
  const theme = useJarvisStore((s) => s.theme);
  const partialTranscript = useJarvisStore((s) => s.partialTranscript);
  const finalTranscript = useJarvisStore((s) => s.finalTranscript);
  const streamingText = useJarvisStore((s) => s.streamingText);
  const streamingMessageId = useJarvisStore((s) => s.streamingMessageId);
  const streamingStepBoundary = useJarvisStore((s) => s.streamingStepBoundary);
  const streamingStepCount = useJarvisStore((s) => s.streamingStepCount);
  const messages = useJarvisStore((s) => s.messages);
  const sensors = useJarvisStore((s) => s.sensors);
  const activeModel = useJarvisStore((s) => s.activeModel);
  const activeProvider = useJarvisStore((s) => s.activeProvider);
  const thinkingMode = useJarvisStore((s) => s.thinkingMode);
  const lastInterruptedAt = useJarvisStore((s) => s.lastInterruptedAt);
  const sessionStartedAt = useJarvisStore((s) => s.sessionStartedAt);
  const goalsMap = useJarvisStore((s) => s.goals);
  const goalMode = useJarvisStore((s) => s.goalMode);
  const setGoalMode = useJarvisStore((s) => s.setGoalMode);
  const terminalMode = useJarvisStore((s) => s.terminalMode);
  const toggleTerminalMode = useJarvisStore((s) => s.toggleTerminalMode);
  const voiceMode = useJarvisStore((s) => s.voiceMode);
  const wakeWordEnabled = useJarvisStore((s) => s.wakeWordEnabled);
  const workspace = useJarvisStore((s) => s.workspace);
  const liveSubagents = useJarvisStore((s) => s.liveSubagents);
  const pendingTools = useJarvisStore((s) => s.pendingTools);

  const hasPendingDelegation = Object.values(pendingTools).some(
    (t) => t.name === "delegate_subagent" || t.name === "delegate_subagents"
  );
  const hasActiveSubagent =
    Object.values(liveSubagents).some(
      (w) => w.status === "running" || w.status === "retrying"
    ) || hasPendingDelegation;
  const delegatedInBackground =
    hasActiveSubagent && (streamingStepBoundary || !streamingText || hasPendingDelegation);
  const homeSphereState =
    (delegatedInBackground && (sphereState === "thinking" || sphereState === "speaking")) ||
    (sphereState === "thinking" && hasActiveSubagent)
      ? "idle"
      : sphereState;
  const effectiveStreamingText = delegatedInBackground ? "" : streamingText;

  const activeGoal = useMemo(
    () =>
      Object.values(goalsMap)
        .filter((g) =>
          ["planning", "running", "verifying", "waiting_user", "waiting_approval", "paused_budget"].includes(
            g.status
          )
        )
        .sort((a, b) => b.updated_at.localeCompare(a.updated_at))[0],
    [goalsMap]
  );

  const [input, setInput] = useState("");
  const [expandedPreview, setExpandedPreview] = useState(false);
  // Aperçu caméra : flux MJPEG temps réel à la fréquence native de la caméra
  // dessiné sur un <canvas> (zéro re-render React par image ; l'analyse reste à 1 Hz).
  const [cameraLive, setCameraLive] = useState(false);
  const [cameraFps, setCameraFps] = useState<number | null>(null);
  const cameraCanvasRef = useRef<HTMLCanvasElement | null>(null);
  const [modelPopoverOpen, setModelPopoverOpen] = useState(false);
  const [goalExpanded, setGoalExpanded] = useState(false);
  const [composerMenuOpen, setComposerMenuOpen] = useState(false);
  const inputRef = useRef<HTMLTextAreaElement | null>(null);
  const popoverRef = useRef<HTMLDivElement | null>(null);
  const goalWidgetRef = useRef<HTMLDivElement | null>(null);
  const composerMenuRef = useRef<HTMLDivElement | null>(null);
  const popoverPanelRef = useRef<HTMLDivElement | null>(null);
  const modelTriggerRef = useRef<HTMLButtonElement | null>(null);
  const popoverWasOpenRef = useRef(false);
  const inputFromVoiceRef = useRef(false);
  const prevStreamingIdRef = useRef<string | null>(null);

  const cameraSensor = sensors.find((s) => s.sensor === "camera");
  const cameraActive = Boolean(cameraSensor && !cameraSensor.paused && cameraSensor.active);
  const cameraEnabled = Boolean(cameraSensor && !cameraSensor.paused);
  const screenSensor = sensors.find((s) => s.sensor === "screen");
  const screenEnabled = Boolean(screenSensor && !screenSensor.paused);
  const micSensor = sensors.find((s) => s.sensor === "mic");
  const micEnabled = Boolean(micSensor && !micSensor.paused);
  const hasSpecialComposerOption = goalMode || terminalMode === "ask" || cameraEnabled;

  // Fermeture du popover modèle au clic extérieur
  useEffect(() => {
    if (!modelPopoverOpen) return;
    const onDown = (e: MouseEvent) => {
      if (popoverRef.current && !popoverRef.current.contains(e.target as Node)) {
        setModelPopoverOpen(false);
      }
    };
    window.addEventListener("mousedown", onDown);
    return () => {
      window.removeEventListener("mousedown", onDown);
    };
  }, [modelPopoverOpen]);

  // Fermeture des menus Objectif et Options au clic extérieur ou Échap
  useEffect(() => {
    if (!goalExpanded && !composerMenuOpen) return;
    const onDown = (e: MouseEvent) => {
      const target = e.target as Node;
      if (goalExpanded && goalWidgetRef.current && !goalWidgetRef.current.contains(target)) {
        setGoalExpanded(false);
      }
      if (composerMenuOpen && composerMenuRef.current && !composerMenuRef.current.contains(target)) {
        setComposerMenuOpen(false);
      }
    };
    const onKey = (e: globalThis.KeyboardEvent) => {
      if (e.key === "Escape") {
        setGoalExpanded(false);
        setComposerMenuOpen(false);
      }
    };
    window.addEventListener("mousedown", onDown);
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("mousedown", onDown);
      window.removeEventListener("keydown", onKey);
    };
  }, [goalExpanded, composerMenuOpen]);

  // Popover modèle : piège de focus clavier (Tab / Shift+Tab) + fermeture par Échap
  useEffect(() => {
    if (!modelPopoverOpen) return;
    const panel = popoverPanelRef.current;

    const getFocusables = (): HTMLElement[] => {
      if (!panel) return [];
      const selector =
        'button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';
      return Array.from(panel.querySelectorAll<HTMLElement>(selector)).filter(
        (el) => el.getAttribute("aria-hidden") !== "true"
      );
    };

    // Focus initial sur le premier élément focusable du popover
    const initial = getFocusables()[0];
    initial?.focus();

    const onKey = (e: globalThis.KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        e.stopPropagation();
        setModelPopoverOpen(false);
        return;
      }
      if (e.key !== "Tab") return;
      // Isole la navigation clavier du popover des raccourcis globaux de l'app
      // (Maj+Tab bascule sinon le mode terminal, Tab doit rester dans le dialogue).
      e.stopPropagation();
      const items = getFocusables();
      if (items.length === 0) {
        e.preventDefault();
        return;
      }
      const firstEl = items[0];
      const lastEl = items[items.length - 1];
      const active = document.activeElement as HTMLElement | null;
      const inside = Boolean(active && panel && panel.contains(active));
      if (e.shiftKey) {
        if (!inside || active === firstEl) {
          e.preventDefault();
          lastEl.focus();
        }
      } else if (!inside || active === lastEl) {
        e.preventDefault();
        firstEl.focus();
      }
    };

    window.addEventListener("keydown", onKey, true);
    return () => {
      window.removeEventListener("keydown", onKey, true);
    };
  }, [modelPopoverOpen]);

  // Restitution du focus au bouton déclencheur à la fermeture du popover
  useEffect(() => {
    if (modelPopoverOpen) {
      popoverWasOpenRef.current = true;
      return;
    }
    if (popoverWasOpenRef.current) {
      popoverWasOpenRef.current = false;
      modelTriggerRef.current?.focus();
    }
  }, [modelPopoverOpen]);

  useEffect(() => {
    if (!cameraActive) {
      setCameraLive(false);
      setCameraFps(null);
      return;
    }

    let cancelled = false;
    let streamController: AbortController | null = null;
    let retryTimer: number | null = null;
    let consecutiveFailures = 0;
    let pendingJpeg: Uint8Array<ArrayBuffer> | null = null;
    let decoding = false;
    const headerDecoder = new TextDecoder("ascii");

    const drawLatestFrame = async () => {
      if (decoding) return;
      decoding = true;
      try {
        while (!cancelled && pendingJpeg !== null) {
          const bytes = pendingJpeg;
          pendingJpeg = null;
          const canvas = cameraCanvasRef.current;
          if (!canvas) continue;
          const ctx = canvas.getContext("2d");
          if (!ctx) continue;
          try {
            const blob = new Blob([bytes], { type: "image/jpeg" });
            if (typeof createImageBitmap === "function") {
              const bitmap = await createImageBitmap(blob);
              try {
                if (cancelled) return;
                if (canvas.width !== bitmap.width || canvas.height !== bitmap.height) {
                  canvas.width = bitmap.width;
                  canvas.height = bitmap.height;
                }
                ctx.drawImage(bitmap, 0, 0);
              } finally {
                bitmap.close();
              }
            }
            setCameraLive((prev) => (prev ? prev : true));
          } catch {
            // Image corrompue isolée : on passe directement à la suivante.
          }
        }
      } finally {
        decoding = false;
      }
    };

    const enqueueJpeg = (jpeg: Uint8Array<ArrayBuffer>) => {
      pendingJpeg = jpeg;
      void drawLatestFrame();
    };

    const scheduleReconnect = () => {
      if (cancelled || document.hidden) return;
      const delay = Math.min(500 * 2 ** Math.max(0, consecutiveFailures - 1), 5000);
      if (retryTimer !== null) window.clearTimeout(retryTimer);
      retryTimer = window.setTimeout(() => {
        retryTimer = null;
        void startStream();
      }, delay);
    };

    const startStream = async () => {
      if (cancelled || document.hidden) return;
      streamController?.abort();
      const controller = new AbortController();
      streamController = controller;

      try {
        const resp = await apiClient.openCameraStream(controller.signal);
        if (cancelled) return;
        const rawFps = Number(resp.headers.get("X-Camera-Fps"));
        if (Number.isFinite(rawFps) && rawFps > 0) {
          setCameraFps(Math.round(rawFps));
        }
        const reader = resp.body?.getReader();
        if (!reader) {
          throw new Error("Flux MJPEG indisponible");
        }
        consecutiveFailures = 0;

        let buffer = new Uint8Array(0);
        while (!cancelled) {
          const { done, value } = await reader.read();
          if (done || cancelled) break;
          if (!value || value.byteLength === 0) continue;

          const merged = new Uint8Array(buffer.byteLength + value.byteLength);
          merged.set(buffer, 0);
          merged.set(value, buffer.byteLength);
          buffer = merged;

          // Extraction des trames MJPEG délimitées par Content-Length.
          while (true) {
            const headerEnd = findHeaderEnd(buffer);
            if (headerEnd === -1) {
              // Garde-fou mémoire si aucun en-tête valide n'arrive
              if (buffer.byteLength > 2 * 1024 * 1024) {
                buffer = new Uint8Array(0);
              }
              break;
            }
            const headerText = headerDecoder.decode(buffer.subarray(0, headerEnd));
            const lenMatch = /content-length:\s*(\d+)/i.exec(headerText);
            if (!lenMatch) {
              buffer = buffer.slice(headerEnd + 4);
              continue;
            }
            const contentLength = Number(lenMatch[1]);
            if (!Number.isFinite(contentLength) || contentLength <= 0 || contentLength > 10 * 1024 * 1024) {
              buffer = buffer.slice(headerEnd + 4);
              continue;
            }
            const bodyStart = headerEnd + 4;
            const bodyEnd = bodyStart + contentLength;
            if (buffer.byteLength < bodyEnd) break;

            const jpeg = buffer.slice(bodyStart, bodyEnd);
            buffer = buffer.slice(bodyEnd);
            enqueueJpeg(jpeg);
          }
        }
      } catch {
        if (cancelled || controller.signal.aborted) return;
        consecutiveFailures += 1;
      }

      if (!cancelled && !document.hidden) {
        if (consecutiveFailures === 0) consecutiveFailures = 1;
        scheduleReconnect();
      }
    };

    const onVisibilityChange = () => {
      if (cancelled) return;
      if (document.hidden) {
        streamController?.abort();
        streamController = null;
        if (retryTimer !== null) {
          window.clearTimeout(retryTimer);
          retryTimer = null;
        }
      } else {
        consecutiveFailures = 0;
        void startStream();
      }
    };

    document.addEventListener("visibilitychange", onVisibilityChange);
    void startStream();

    return () => {
      cancelled = true;
      streamController?.abort();
      document.removeEventListener("visibilitychange", onVisibilityChange);
      if (retryTimer !== null) {
        window.clearTimeout(retryTimer);
        retryTimer = null;
      }
      pendingJpeg = null;
      setCameraLive(false);
      setCameraFps(null);
    };
  }, [cameraActive]);

  // Synchronise en direct la transcription vocale dans le champ de saisie
  useEffect(() => {
    if (partialTranscript) {
      inputFromVoiceRef.current = true;
      setInput(partialTranscript);
    } else if (finalTranscript) {
      inputFromVoiceRef.current = true;
      setInput(finalTranscript);
    }
  }, [partialTranscript, finalTranscript]);

  // Hauteur automatique du champ de saisie
  useEffect(() => {
    const el = inputRef.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, 160)}px`;
  }, [input]);

  const providerModels = MODELS_BY_PROVIDER[activeProvider] ?? QUICK_MODELS;
  const modelOptions = providerModels.includes(activeModel)
    ? providerModels
    : [activeModel, ...providerModels];

  const lastAssistant = [...messages]
    .reverse()
    .find((m) => m.role === "assistant" && (!m.created_at || m.created_at >= sessionStartedAt));
  const lastAssistantId = lastAssistant?.id;
  const prevAssistantIdRef = useRef<string | undefined>(lastAssistantId);

  // Dès qu'on coupe la parole à Jarvis (barge-in ou interruption), le prompt précédent est immédiatement écrasé
  useEffect(() => {
    if (lastInterruptedAt) {
      inputFromVoiceRef.current = false;
      setInput("");
      useJarvisStore.getState().clearTranscripts();
    }
  }, [lastInterruptedAt]);

  // Efface le prompt vocal une seule fois au debut d'une reponse, sans ecraser la saisie manuelle en cours
  useEffect(() => {
    if (streamingMessageId && streamingMessageId !== prevStreamingIdRef.current) {
      prevStreamingIdRef.current = streamingMessageId;
      if (inputFromVoiceRef.current) {
        inputFromVoiceRef.current = false;
        setInput("");
      }
      useJarvisStore.getState().clearTranscripts();
    }
  }, [streamingMessageId]);

  useEffect(() => {
    if (lastAssistantId && lastAssistantId !== prevAssistantIdRef.current) {
      prevAssistantIdRef.current = lastAssistantId;
      if (inputFromVoiceRef.current) {
        inputFromVoiceRef.current = false;
        setInput("");
      }
      useJarvisStore.getState().clearTranscripts();
    }
  }, [lastAssistantId]);

  let who: string | null = null;
  let liveLine = "";
  if (effectiveStreamingText) {
    who = "Jarvis";
    liveLine = effectiveStreamingText;
  } else if (homeSphereState === "thinking") {
    who = "Jarvis";
    liveLine = "Jarvis réfléchit…";
  } else if (lastAssistant?.content) {
    who = "Jarvis";
    liveLine = lastAssistant.content;
  }
  const onboardingQuery = useQuery({
    queryKey: ["onboarding-status"],
    queryFn: apiClient.getOnboardingStatus,
    retry: false,
    staleTime: 60_000,
  });
  // Le selecteur de fournisseur ne propose que les fournisseurs configures (cle active).
  const providersQuery = useQuery({
    queryKey: ["model_providers"],
    queryFn: apiClient.getModelProviders,
    retry: false,
    staleTime: 60_000,
  });
  const providerOptions = useMemo(() => {
    const active = new Set((providersQuery.data?.providers ?? []).map((p) => p.id));
    if (active.size === 0) return LLM_PROVIDER_OPTIONS;
    return LLM_PROVIDER_OPTIONS.filter((opt) => active.has(opt.value));
  }, [providersQuery.data]);

  const preferredName = useMemo(() => {
    for (const mod of onboardingQuery.data?.modules ?? []) {
      const q = mod.questions.find((item) => item.field_key === "preferred_name");
      if (q?.known_value?.trim()) return q.known_value.trim();
    }
    return null;
  }, [onboardingQuery.data]);

  const greetingText = buildTimeGreeting(preferredName);

  const isPlaceholder = !liveLine;
  if (isPlaceholder) {
    liveLine =
      sphereState === "offline"
        ? "Le service jarvis-core ne répond pas. Les messages passeront par l'API dès son retour."
        : greetingText;
  }

  const TRUNCATE_LIMIT = 240;
  const SUITE_MARKER_RE = /\s*(?:\.\.\.|…)?\s*(?:\[suite\]|\(suite\)|suite\.\.\.)\s*$/i;
  const hasSuiteMarker = !isPlaceholder && SUITE_MARKER_RE.test(liveLine);
  const cleanLine = isPlaceholder ? liveLine : liveLine.replace(SUITE_MARKER_RE, "").trimEnd();
  const isStructured =
    !isPlaceholder &&
    (/(?:^|\n)\|.+\|\s*\n\|?[\s:-]+\|/.test(cleanLine) ||
      /(?:^|\n)#{1,3}\s+/.test(cleanLine) ||
      /(?:^|\n)\s*(?:[-•]|\d+\.)\s+/.test(cleanLine) ||
      cleanLine.includes("```"));
  const isTruncatable = !isStructured && cleanLine.length > TRUNCATE_LIMIT && !isPlaceholder;
  const displayLine =
    isTruncatable && !expandedPreview
      ? `${cleanLine.slice(0, TRUNCATE_LIMIT).trimEnd()}…`
      : cleanLine;
  const isBusy =
    homeSphereState === "thinking" ||
    homeSphereState === "speaking" ||
    Boolean(effectiveStreamingText);
  const isWaveActive = Boolean(effectiveStreamingText);
  const showSuiteBtn = isTruncatable || (hasSuiteMarker && !isBusy);

  useEffect(() => {
    setExpandedPreview(false);
  }, [streamingMessageId, streamingStepCount]);

  const submit = (rawText = input) => {
    const trimmed = rawText.trim();
    if (!trimmed) {
      inputRef.current?.focus();
      return;
    }
    onSendText(trimmed);
    inputFromVoiceRef.current = false;
    setInput("");
    resetSlashMenu();
    useJarvisStore.getState().clearTranscripts();
  };

  const {
    slashItems,
    activeSlashIndex,
    setSlashIndex,
    resetSlashMenu,
    selectSlashItem,
    handleKeyDown,
  } = useSlashComposer({
    value: input,
    setValue: (next) => {
      inputFromVoiceRef.current = false;
      setInput(next);
    },
    inputRef,
    onSubmitText: (text) => submit(text),
    onExecuteCommand: (cmd) => {
      inputFromVoiceRef.current = false;
      setInput("");
      useJarvisStore.getState().clearTranscripts();
      onSendText(cmd);
    },
  });

  const handleSubmit = (e: FormEvent) => {
    e.preventDefault();
    submit();
  };

  const currentThinkingLabel =
    THINKING_OPTIONS.find((t) => t.value === thinkingMode)?.label ?? thinkingMode;
  // Le badge doit refleter le travail reel : un objectif ou une tache autonome
  // tourne sans evenement "state", donc sphereState reste "idle" pendant ce temps.
  const workingInBackground = (activity?.working ?? false) || hasActiveSubagent;
  const queuedTurns = useJarvisStore((s) => s.queuedTurns);
  const basePillLabel = spherePillLabel(homeSphereState, voiceMode, activity, hasActiveSubagent);
  const hasGoal = Boolean(activeGoal) || goalMode;
  const pillBaseWithGoal = hasGoal ? `${basePillLabel} - objectif en cours` : basePillLabel;
  const pillLabel =
    queuedTurns > 0 ? `${pillBaseWithGoal} · ${queuedTurns} en attente` : pillBaseWithGoal;
  const pillDetail = sphereState === "idle" && workingInBackground ? activity?.label ?? "" : "";

  return (
    <section className="home" data-sphere-state={homeSphereState} aria-label="Accueil vocal">
      <div className="home__top">
        <div className="state-pill-wrap" ref={goalWidgetRef}>
          <button
            type="button"
            className="state-pill"
            data-state={homeSphereState}
            data-voice-mode={voiceMode}
            data-working={workingInBackground ? "true" : undefined}
            data-has-goal={hasGoal ? "true" : undefined}
            title={pillDetail || (hasGoal ? "Cliquer pour afficher l'objectif en cours" : undefined)}
            aria-expanded={goalExpanded}
            aria-controls="home-goal-popover"
            data-testid="sphere-state-badge"
            onClick={() => setGoalExpanded((v) => !v)}
          >
            <span className="dot" aria-hidden="true" />
            {pillLabel}
          </button>

          {goalExpanded && (
            <div
              id="home-goal-popover"
              className="goal-popover"
              role="dialog"
              aria-label="Mode Objectif"
            >
              <div className="goal-popover__head">
                <span className="goal-popover__title">Mode Objectif autonome</span>
                <button
                  type="button"
                  className="goal-popover__toggle"
                  aria-pressed={goalMode}
                  onClick={() => setGoalMode(!goalMode)}
                >
                  {goalMode ? "Activé" : "Désactivé"}
                </button>
              </div>
              <p className="goal-popover__hint">
                Chaque message lance un objectif supervisé avec sous-agents et vérification finale.
              </p>
              {activeGoal && (
                <GoalTrackerCard
                  goal={activeGoal}
                  compact
                  onOpenGoals={
                    onOpenGoals
                      ? () => {
                          setGoalExpanded(false);
                          onOpenGoals();
                        }
                      : undefined
                  }
                />
              )}
              {!activeGoal && onOpenGoals && (
                <button
                  type="button"
                  className="btn btn--sm"
                  onClick={() => {
                    setGoalExpanded(false);
                    onOpenGoals();
                  }}
                >
                  <Icon name="target" size={14} />
                  Ouvrir la page Agents
                </button>
              )}
            </div>
          )}
        </div>

        <div className="home__controls">
          <div className="home__model-wrap" ref={popoverRef}>
            <button
              ref={modelTriggerRef}
              type="button"
              className="model-trigger"
              aria-expanded={modelPopoverOpen}
              aria-haspopup="dialog"
              aria-controls="model-popover-panel"
              onClick={() => setModelPopoverOpen((v) => !v)}
            >
              <span className="model-trigger__name">{formatModelLabel(activeModel)}</span>
              <span className="model-trigger__sep" aria-hidden="true">·</span>
              <span className="model-trigger__think">{currentThinkingLabel}</span>
              <Icon name="chevron" size={13} className="model-trigger__chev" />
            </button>
            <span className="home__workspace-hint" title={workspace || "Aucun workspace actif"}>
              Workspace : {workspace || "aucun"}
            </span>

            {modelPopoverOpen && (
              <div
                ref={popoverPanelRef}
                id="model-popover-panel"
                className="model-popover"
                role="dialog"
                aria-modal="false"
                aria-label="Paramètres du modèle actif"
                tabIndex={-1}
              >
                <label className="model-popover__field">
                  <span>Fournisseur</span>
                  <select
                    aria-label="Fournisseur agent actif"
                    className="select select--sm"
                    value={activeProvider}
                    onChange={(e) => {
                      const nextProvider = e.target.value;
                      const list = MODELS_BY_PROVIDER[nextProvider] ?? QUICK_MODELS;
                      const nextModel = list.includes(activeModel)
                        ? activeModel
                        : (list[0] ?? activeModel);
                      onSelectModel(nextModel, nextProvider);
                    }}
                  >
                    {providerOptions.map((opt) => (
                      <option key={opt.value} value={opt.value}>
                        {opt.label}
                      </option>
                    ))}
                    {!providerOptions.some((opt) => opt.value === activeProvider) && (
                      <option value={activeProvider}>{activeProvider}</option>
                    )}
                  </select>
                </label>

                <label className="model-popover__field">
                  <span>Modèle actif</span>
                  <select
                    aria-label="Modèle agent actif"
                    className="select select--sm"
                    value={activeModel}
                    onChange={(e) => onSelectModel(e.target.value, activeProvider)}
                  >
                    {modelOptions.map((m) => (
                      <option key={m} value={m}>
                        {formatModelLabel(m)}
                      </option>
                    ))}
                  </select>
                </label>

                <div className="model-popover__field">
                  <span>Raisonnement</span>
                  <div className="model-popover__pills" role="radiogroup" aria-label="Mode de raisonnement du modèle">
                    {THINKING_OPTIONS.map((opt) => (
                      <button
                        key={opt.value}
                        type="button"
                        role="radio"
                        aria-checked={thinkingMode === opt.value}
                        className="model-popover__pill"
                        onClick={() => onSelectThinking(opt.value)}
                      >
                        {opt.label}
                      </button>
                    ))}
                  </div>
                </div>
              </div>
            )}
          </div>
        </div>
      </div>

      {cameraActive && (
        <figure
          className="camera-preview"
          data-loading={cameraLive ? "false" : "true"}
        >
          <div className="camera-preview__viewport">
            {!cameraLive && (
              <div className="camera-preview__shimmer" aria-hidden="true">
                <span className="camera-preview__shimmer-bar" />
                <span className="camera-preview__shimmer-bar" />
                <span className="camera-preview__shimmer-bar" />
              </div>
            )}
            <canvas
              ref={cameraCanvasRef}
              className="camera-preview__img"
              data-active={cameraLive ? "true" : "false"}
              aria-label="Flux caméra en direct"
            />
            <span
              className="camera-preview__badge"
              data-live={cameraLive ? "true" : "false"}
            >
              <span className="camera-preview__badge-dot" aria-hidden="true" />
              {cameraLive ? (cameraFps ? `Live ${cameraFps}fps` : "Live") : "Connexion…"}
            </span>
          </div>
          <figcaption className="sr-only">
            Aperçu caméra en direct à fréquence native (analyse à 1 Hz)
          </figcaption>
        </figure>
      )}

      <div className="home__stage">
        <div className="sphere-stage" data-state={homeSphereState}>
          <div className="sphere-orbit" aria-hidden="true" />
          <Suspense
            fallback={
              <div
                className="sphere-wrapper"
                data-testid="jarvis-sphere"
                data-sphere-state={homeSphereState}
                data-renderer="canvas2d"
              >
                <SphereFallback2D
                  sphereState={homeSphereState}
                  theme={theme}
                  amplitude={0.12}
                  reducedMotion={false}
                />
              </div>
            }
          >
            <VoiceSphere audioEngine={audioEngine} sphereStateOverride={homeSphereState} />
          </Suspense>
        </div>

        <div className="live-line-wrap">
          {isStructured ? (
            <div
              className="live-line live-line--rich"
              aria-live="polite"
              data-testid="live-subtitles"
              data-placeholder={isPlaceholder}
              data-wave={isWaveActive ? "true" : "false"}
            >
              {who && <span className="live-line__who">{who}</span>}
              {isWaveActive ? (
                <div className="text-wave">
                  <RichText content={cleanLine} />
                </div>
              ) : (
                <RichText content={cleanLine} />
              )}
            </div>
          ) : (
            <div
              className="live-line"
              aria-live="polite"
              data-testid="live-subtitles"
              data-placeholder={isPlaceholder}
              data-expanded={expandedPreview}
              data-wave={isWaveActive ? "true" : "false"}
            >
              {who && <span className="live-line__who">{who}</span>}
              {isPlaceholder ? (
                displayLine
              ) : isWaveActive ? (
                <div className="text-wave">
                  <RichText content={displayLine} />
                </div>
              ) : (
                <RichText content={displayLine} />
              )}
            </div>
          )}
          {showSuiteBtn && (
            <button
              type="button"
              className="btn btn--ghost btn--sm"
              style={{ alignSelf: "center", fontSize: "var(--fs-xs)", padding: "2px 8px" }}
              onClick={() => {
                if (isTruncatable && !expandedPreview) {
                  setExpandedPreview(true);
                } else if (hasSuiteMarker) {
                  onSendText("Donne la suite.");
                } else {
                  setExpandedPreview(false);
                }
              }}
            >
              {isTruncatable && expandedPreview && !hasSuiteMarker ? "Réduire" : "Suite"}
            </button>
          )}
        </div>
      </div>

      <div className="composer-dock">
        <form className="composer" onSubmit={handleSubmit} noValidate>
          <SlashCommandMenu
            items={slashItems}
            selectedIndex={activeSlashIndex}
            onHover={setSlashIndex}
            onSelect={(item) => selectSlashItem(item, false)}
          />
          <div className="composer-tools" ref={composerMenuRef}>
            <button
              type="button"
              className={`composer-tools__btn ${hasSpecialComposerOption ? "composer-tools__btn--active" : ""}`}
              aria-expanded={composerMenuOpen}
              aria-haspopup="menu"
              aria-label="Options et capteurs"
              title="Options et capteurs"
              onClick={() => setComposerMenuOpen((v) => !v)}
            >
              <Icon name="sliders" size={17} />
              {hasSpecialComposerOption && <span className="composer-tools__dot" aria-hidden="true" />}
            </button>

            {composerMenuOpen && (
              <div className="composer-popover" role="menu" aria-label="Options et capteurs">
                <button
                  type="button"
                  role="menuitemcheckbox"
                  aria-checked={goalMode}
                  aria-pressed={goalMode}
                  className="composer-popover__row"
                  onClick={() => setGoalMode(!goalMode)}
                >
                  <span className="composer-popover__text">
                    <span className="composer-popover__title">Mode Objectif</span>
                    <span className="composer-popover__meta">Orchestration autonome</span>
                  </span>
                  <span className="composer-popover__pill">{goalMode ? "Actif" : "Off"}</span>
                </button>

                <button
                  type="button"
                  role="menuitemcheckbox"
                  aria-checked={terminalMode === "ask"}
                  aria-pressed={terminalMode === "ask"}
                  className="composer-popover__row"
                  onClick={() => toggleTerminalMode()}
                >
                  <span className="composer-popover__text">
                    <span className="composer-popover__title">Terminal</span>
                    <span className="composer-popover__meta">Maj+Tab · niveau 3+</span>
                  </span>
                  <span className="composer-popover__pill">
                    {terminalMode === "ask" ? "Demande" : "Auto"}
                  </span>
                </button>

                {screenSensor && (
                  <button
                    type="button"
                    role="menuitemcheckbox"
                    aria-checked={screenEnabled}
                    aria-pressed={screenEnabled}
                    className="composer-popover__row"
                    onClick={() => onToggleSensor("screen", screenEnabled)}
                  >
                    <span className="composer-popover__text">
                      <span className="composer-popover__title">Écran</span>
                      <span className="composer-popover__meta">{screenSensor.detail}</span>
                    </span>
                    <span className="composer-popover__pill">{screenEnabled ? "Actif" : "Pause"}</span>
                  </button>
                )}

                {cameraSensor && (
                  <button
                    type="button"
                    role="menuitemcheckbox"
                    aria-checked={cameraEnabled}
                    aria-pressed={cameraEnabled}
                    className="composer-popover__row"
                    onClick={() => onToggleSensor("camera", cameraEnabled)}
                  >
                    <span className="composer-popover__text">
                      <span className="composer-popover__title">Caméra</span>
                      <span className="composer-popover__meta">{cameraSensor.detail}</span>
                    </span>
                    <span className="composer-popover__pill">{cameraEnabled ? "Actif" : "Pause"}</span>
                  </button>
                )}
              </div>
            )}
          </div>
          <textarea
            ref={inputRef}
            rows={1}
            className="composer__input"
            placeholder={
              goalMode
                ? "Décris l'objectif autonome que Jarvis doit atteindre jusqu'au bout…"
                : voiceMode === "standby"
                  ? "Dites « Jarvis » pour parler, ou écrivez ici…"
                  : voiceMode === "active" && wakeWordEnabled
                    ? "À l'écoute… Dites « coupe le record » pour mettre en veille"
                    : "Écrire à Jarvis ou / pour les commandes…"
            }
            aria-label="Message pour Jarvis"
            value={input}
            onChange={(e) => {
              inputFromVoiceRef.current = false;
              setInput(e.target.value);
              resetSlashMenu();
            }}
            onKeyDown={handleKeyDown}
          />
          <button
            type="button"
            className="mic-btn"
            aria-pressed={micEnabled}
            aria-label={micEnabled ? "Couper le micro" : "Activer le micro"}
            title={micEnabled ? "Micro actif — cliquer pour couper" : "Activer le micro"}
            onClick={() => onToggleSensor("mic", micEnabled)}
          >
            <Icon name="mic" size={17} />
          </button>
          {isBusy ? (
            <button
              type="button"
              className="btn btn--danger send-btn cancel-btn"
              onClick={onInterrupt}
              aria-label="Annuler la réflexion"
              title="Annuler (Échap)"
            >
              <Icon name="stop" size={17} />
              <span className="cancel-label">Annuler</span>
            </button>
          ) : (
            <button
              type="submit"
              className="btn btn--primary send-btn"
              aria-label="Envoyer"
              disabled={!input.trim()}
            >
              <Icon name="send" size={17} />
            </button>
          )}
        </form>
      </div>
    </section>
  );
}
