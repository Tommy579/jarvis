import { memo, useCallback, useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { apiClient } from "../api/client";
import { GoalTrackerCard } from "../components/GoalTrackerCard";
import { Icon } from "../components/Icon";
import { JarvisLogo } from "../components/JarvisLogo";
import { RichText } from "../components/RichText";
import { SlashCommandMenu } from "../components/SlashCommandMenu";
import { QueryErrorBanner } from "../components/QueryErrorBanner";
import { EmptyState, PageHeader, Skeleton } from "../components/ui";
import { formatModelLabel } from "../lib/modelLabels";
import { useSlashComposer } from "../lib/useSlashComposer";
import { useJarvisStore } from "../store/useJarvisStore";
import { errorMessage, toast } from "../store/useToastStore";
import type { ChatMessage } from "../types/generated";

const SUITE_RE = /\s*(?:\.\.\.|…)?\s*(?:\[suite\]|\(suite\)|suite\.\.\.)\s*$/i;

interface ChatMessageItemProps {
  msg: ChatMessage;
  isQueued: boolean;
  showSuiteBtn: boolean;
  onSendSuite: () => void;
  onCopy: (text: string) => void;
}

const ChatMessageItem = memo(function ChatMessageItem({
  msg,
  isQueued,
  showSuiteBtn,
  onSendSuite,
  onCopy,
}: ChatMessageItemProps) {
  const isUser = msg.role === "user";
  const cleanContent = isUser ? msg.content : msg.content.replace(SUITE_RE, "").trimEnd();

  return (
    <article
      className={`msg ${isUser ? "msg--user" : "msg--assistant"}${isQueued ? " msg--queued" : ""}`}
      data-testid={`msg-${msg.id}`}
      aria-busy={isQueued || undefined}
    >
      <div className="msg__meta">
        {!isUser && <JarvisLogo size={16} className="msg__avatar" />}
        <span className="msg__author">{isUser ? "Vous" : "Jarvis"}</span>
        <time dateTime={msg.created_at}>
          {new Date(msg.created_at).toLocaleTimeString("fr-FR", {
            hour: "2-digit",
            minute: "2-digit",
          })}
        </time>
        {isQueued && (
          <span
            className="msg__queued"
            data-testid={`queued-${msg.id}`}
            title="Message en file : il sera traité après le tour en cours."
          >
            En attente
          </span>
        )}
        {!isUser && cleanContent && (
          <button
            type="button"
            className="msg__copy"
            aria-label="Copier la réponse"
            title="Copier"
            onClick={() => onCopy(cleanContent)}
          >
            Copier
          </button>
        )}
      </div>

      <div className="msg__content">
        {isUser ? cleanContent : <RichText content={cleanContent} />}
      </div>

      {showSuiteBtn && (
        <div>
          <button type="button" className="btn btn--ghost btn--sm" onClick={onSendSuite}>
            Suite
          </button>
        </div>
      )}

      {msg.tools && msg.tools.length > 0 && (
        <div className="stack" style={{ width: "100%" }}>
          {msg.tools.map((tool) => (
            <details key={tool.id} className="tool">
              <summary>
                <Icon name="chevron" size={14} />
                <span className="tool__name">{tool.name}</span>
                <span className={`badge ${tool.ok ? "badge--ok" : "badge--danger"}`}>
                  niveau {tool.risk} · {tool.ok ? "réussi" : "erreur"}
                </span>
              </summary>
              <div className="tool__body">
                <div>{tool.summary}</div>
                <pre>{JSON.stringify(tool.args, null, 2)}</pre>
              </div>
            </details>
          ))}
        </div>
      )}

      {msg.usage && (
        <div className="msg__usage" title={msg.usage.model}>
          {formatModelLabel(msg.usage.model)} · {msg.usage.tokens_in} → {msg.usage.tokens_out} jetons · $
          {msg.usage.cost.toFixed(4)}
        </div>
      )}
    </article>
  );
});

interface ConversationPageProps {
  onSendText?: (text: string) => Promise<void> | void;
  onOpenGoals?: () => void;
}

export function ConversationPage({ onSendText, onOpenGoals }: ConversationPageProps) {
  const qc = useQueryClient();
  const messages = useJarvisStore((s) => s.messages);
  const queuedMessageIds = useJarvisStore((s) => s.queuedMessageIds);
  const streamingText = useJarvisStore((s) => s.streamingText);
  const setMessages = useJarvisStore((s) => s.setMessages);
  const goalsMap = useJarvisStore((s) => s.goals);
  const goalMode = useJarvisStore((s) => s.goalMode);
  const setGoalMode = useJarvisStore((s) => s.setGoalMode);
  const [draft, setDraft] = useState("");
  const [sending, setSending] = useState(false);
  const [goalExpanded, setGoalExpanded] = useState(false);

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
  const queuedSet = useMemo(() => new Set(queuedMessageIds), [queuedMessageIds]);
  const bottomRef = useRef<HTMLDivElement | null>(null);
  const inputRef = useRef<HTMLTextAreaElement | null>(null);

  const query = useQuery({
    queryKey: ["messages"],
    queryFn: apiClient.getMessages,
  });

  useEffect(() => {
    if (query.data) {
      setMessages(query.data);
    }
  }, [query.data, setMessages]);

  useEffect(() => {
    const doc = document.documentElement;
    const distFromBottom = doc.scrollHeight - (window.scrollY + window.innerHeight);
    if (distFromBottom < 220 || !streamingText) {
      bottomRef.current?.scrollIntoView({
        behavior: streamingText ? "auto" : "smooth",
        block: "end",
      });
    }
  }, [messages.length, streamingText]);

  const handleCopyMessage = useCallback(async (text: string) => {
    try {
      if (!navigator.clipboard) throw new Error("Clipboard unavailable");
      await navigator.clipboard.writeText(text);
      toast.ok("Message copié.");
    } catch {
      toast.error("Impossible de copier dans le presse-papiers.");
    }
  }, []);

  const handleSendSuite = useCallback(() => {
    onSendText?.("Donne la suite.");
  }, [onSendText]);

  useEffect(() => {
    const el = inputRef.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, 160)}px`;
  }, [draft]);

  const sendDirect = async (text: string) => {
    if (!text || sending) return;
    setSending(true);
    setDraft("");
    resetSlashMenu();
    try {
      if (onSendText) {
        await onSendText(text);
      } else {
        await apiClient.sendMessage(text);
        await qc.invalidateQueries({ queryKey: ["messages"] });
        const res = await query.refetch();
        if (res.data) setMessages(res.data);
      }
      bottomRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
    } catch (err) {
      toast.error(errorMessage(err));
    } finally {
      setSending(false);
    }
  };

  const submit = async (rawText = draft) => {
    const text = rawText.trim();
    if (!text || sending) return;
    await sendDirect(text);
  };

  const {
    slashItems,
    activeSlashIndex,
    setSlashIndex,
    resetSlashMenu,
    selectSlashItem,
    handleKeyDown,
  } = useSlashComposer({
    value: draft,
    setValue: setDraft,
    inputRef,
    onSubmitText: (text) => void submit(text),
    onExecuteCommand: (cmd) => void sendDirect(cmd),
  });

  const handleSend = (e: FormEvent) => {
    e.preventDefault();
    void submit();
  };

  return (
    <section className="page page--narrow" aria-label="Historique de conversation">
      <PageHeader
        title="Conversation"
        description="Échanges complets avec Jarvis, appels d'outils tracés et consommation par modèle."
        actions={
          <button
            type="button"
            className="btn"
            onClick={async () => {
              const res = await query.refetch();
              if (res.data) setMessages(res.data);
            }}
          >
            <Icon name="refresh" size={16} />
            Actualiser
          </button>
        }
      />

      {query.isLoading && messages.length === 0 && (
        <div className="card">
          <Skeleton lines={4} />
        </div>
      )}

      <QueryErrorBanner
        query={query}
        fallback="Impossible de charger l'historique de conversation."
      />

      {messages.length === 0 && !query.isLoading && !query.isError && !streamingText && (
        <div className="card">
          <EmptyState title="Aucun échange enregistré pour le moment.">
            Écrivez un message ci-dessous pour démarrer une discussion avec Jarvis.
          </EmptyState>
        </div>
      )}

      {(messages.length > 0 || streamingText) && (
        <div className="chat">
          {messages.map((msg, idx) => {
            const isUser = msg.role === "user";
            const isQueued = queuedSet.has(msg.id);
            const hasSuite = !isUser && SUITE_RE.test(msg.content);
            return (
              <ChatMessageItem
                key={msg.id}
                msg={msg}
                isQueued={isQueued}
                showSuiteBtn={hasSuite && idx === messages.length - 1 && !sending && Boolean(onSendText)}
                onSendSuite={handleSendSuite}
                onCopy={(text) => void handleCopyMessage(text)}
              />
            );
          })}

          {streamingText && (
            <article className="msg msg--assistant msg--streaming">
              <div className="msg__meta">
                <JarvisLogo size={16} className="msg__avatar" />
                <span className="msg__author">Jarvis</span>
                <span>en cours…</span>
              </div>
              <div className="msg__content">
                <span className="text-wave" data-wave="true">
                  {streamingText
                    .replace(/\s*(?:\.\.\.|…)?\s*(?:\[suite\]|\(suite\)|suite\.\.\.)\s*$/i, "")
                    .trimEnd()}
                </span>
              </div>
            </article>
          )}
          <div ref={bottomRef} />
        </div>
      )}

      {activeGoal && (
        <div className="home-goal-banner stack">
          <div className="goal-inline-bar">
            <div className="goal-inline-bar__info">
              <span className="dot" aria-hidden="true" />
              <span className="goal-inline-bar__title">{activeGoal.title}</span>
              {activeGoal.subtasks.length > 0 && (
                <span className="goal-widget__pips" aria-hidden="true">
                  {activeGoal.subtasks.slice(0, 6).map((sub) => (
                    <span
                      key={sub.id}
                      className="goal-widget__pip"
                      data-status={sub.status}
                    />
                  ))}
                </span>
              )}
              <span className="badge badge--info">{activeGoal.progress_pct}%</span>
            </div>
            <div className="goal-inline-bar__actions">
              {onOpenGoals && (
                <button
                  type="button"
                  className="btn btn--ghost btn--sm"
                  onClick={onOpenGoals}
                  title="Ouvrir le graphe d'orchestration"
                >
                  <Icon name="gitBranch" size={13} />
                  Graphe
                </button>
              )}
              <button
                type="button"
                className="btn btn--ghost btn--sm"
                aria-expanded={goalExpanded}
                onClick={() => setGoalExpanded((v) => !v)}
              >
                {goalExpanded ? "Réduire" : "Développer"}
              </button>
            </div>
          </div>
          {goalExpanded && (
            <GoalTrackerCard goal={activeGoal} compact onOpenGoals={onOpenGoals} />
          )}
        </div>
      )}

      <form className="composer chat-dock" onSubmit={handleSend} noValidate>
        <SlashCommandMenu
          items={slashItems}
          selectedIndex={activeSlashIndex}
          onHover={setSlashIndex}
          onSelect={(item) => selectSlashItem(item, false)}
        />
        <button
          type="button"
          className={`composer-tools__btn ${goalMode ? "composer-tools__btn--active" : ""}`}
          aria-pressed={goalMode}
          title="Mode Objectif autonome (orchestration multi-agents jusqu'à vérification)"
          aria-label={goalMode ? "Désactiver le mode Objectif" : "Activer le mode Objectif"}
          onClick={() => setGoalMode(!goalMode)}
        >
          <Icon name="target" size={17} />
          {goalMode && <span className="composer-tools__dot" aria-hidden="true" />}
        </button>
        <textarea
          ref={inputRef}
          rows={1}
          className="composer__input"
          placeholder={
            goalMode
              ? "Décris l'objectif autonome que Jarvis doit atteindre…"
              : "Écrire un message à Jarvis ou / pour les commandes…"
          }
          aria-label="Nouveau message"
          value={draft}
          onChange={(e) => {
            setDraft(e.target.value);
            resetSlashMenu();
          }}
          onKeyDown={handleKeyDown}
          disabled={sending}
        />
        <button
          type="submit"
          className="btn btn--primary send-btn"
          aria-label="Envoyer"
          disabled={sending || !draft.trim()}
        >
          <Icon name="send" size={17} />
        </button>
      </form>
    </section>
  );
}
