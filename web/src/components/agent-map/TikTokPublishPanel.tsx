import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { apiClient, type TikTokCreatorInfo } from "../../api/client";
import type { TikTokPublishRequest, TikTokReadyVideo } from "../../types/generated";

type Privacy = TikTokPublishRequest["privacy_level"];

const PRIVACY_LABELS: Record<Privacy, string> = {
  PUBLIC_TO_EVERYONE: "Tout le monde",
  MUTUAL_FOLLOW_FRIENDS: "Amis",
  FOLLOWER_OF_CREATOR: "Abonnés",
  SELF_ONLY: "Moi uniquement",
};
const MUSIC_URL = "https://www.tiktok.com/legal/page/global/music-usage-confirmation/en";
const BRANDED_URL = "https://www.tiktok.com/legal/page/global/bc-policy/en";
const POLL_MS = 3_000;
const POLL_LIMIT_MS = 5 * 60_000;

function formatDuration(sec: number | null | undefined): string {
  if (sec == null) return "durée inconnue";
  const s = Math.round(sec);
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

function errorText(err: unknown): string {
  return err instanceof Error ? err.message : String(err);
}

export function TikTokPublishPanel() {
  const queryClient = useQueryClient();
  const statusQuery = useQuery({
    queryKey: ["tiktok-status"],
    queryFn: apiClient.getTikTokStatus,
    retry: false,
  });
  const connected = Boolean(statusQuery.data?.connected);
  const videosQuery = useQuery({
    queryKey: ["tiktok-videos"],
    queryFn: apiClient.getTikTokVideos,
    enabled: connected,
    retry: false,
  });
  const [selected, setSelected] = useState<string | null>(null);
  const [accountBusy, setAccountBusy] = useState(false);
  const [accountError, setAccountError] = useState<string | null>(null);

  const connect = async () => {
    setAccountBusy(true);
    setAccountError(null);
    try {
      const { url } = await apiClient.getIntegrationOAuthUrl("tiktok", "/goals");
      window.location.assign(url);
    } catch (err) {
      setAccountError(errorText(err));
      setAccountBusy(false);
    }
  };

  const disconnect = async () => {
    setAccountBusy(true);
    setAccountError(null);
    try {
      const res = await apiClient.disconnectTikTok();
      setSelected(null);
      if (res.revoke_error) {
        setAccountError(
          `Déconnecté de Jarvis, mais TikTok n'a pas retiré l'autorisation : ${res.revoke_error}`
        );
      }
      await queryClient.invalidateQueries({ queryKey: ["tiktok-status"] });
    } catch (err) {
      setAccountError(errorText(err));
    } finally {
      setAccountBusy(false);
    }
  };

  if (statusQuery.isLoading) {
    return <p className="goal-inspector__text">Chargement du compte TikTok…</p>;
  }
  const status = statusQuery.data;
  const video = videosQuery.data?.find((v) => v.name === selected) ?? null;

  return (
    <div className="tiktok-panel">
      <div className="goal-inspector__block">
        <span className="goal-inspector__label">Compte TikTok</span>
        {!status?.client_configured ? (
          <p className="goal-inspector__text">
            Renseignez le Client key et le Client secret de l'app TikTok dans Config &gt;
            Intégrations.
          </p>
        ) : connected ? (
          <div className="tiktok-panel__row">
            <span>Compte : {status.display_name || "connecté"}</span>
            <button
              type="button"
              className="btn btn--ghost btn--sm"
              onClick={disconnect}
              disabled={accountBusy}
            >
              Déconnecter
            </button>
          </div>
        ) : (
          <button
            type="button"
            className="btn btn--primary btn--sm"
            onClick={connect}
            disabled={accountBusy}
          >
            Connecter TikTok
          </button>
        )}
        {accountError && <p className="tiktok-panel__error">{accountError}</p>}
      </div>

      {connected && (
        <div className="goal-inspector__block">
          <span className="goal-inspector__label">Vidéos prêtes à publier</span>
          {videosQuery.data && videosQuery.data.length === 0 && (
            <p className="goal-inspector__text">Aucune vidéo dans jarvis-data/tiktok/pretes/.</p>
          )}
          {videosQuery.data?.map((v) => (
            <label key={v.name} className="tiktok-panel__video">
              <input
                type="radio"
                name="tiktok-video"
                checked={selected === v.name}
                onChange={() => setSelected(v.name)}
              />
              <span>
                {v.name} · {formatDuration(v.duration_sec)} · {(v.size_bytes / 1e6).toFixed(0)} Mo
              </span>
            </label>
          ))}
        </div>
      )}

      {connected && video && <PublishCard key={video.name} video={video} />}
    </div>
  );
}

function PublishCard({ video }: { video: TikTokReadyVideo }) {
  const queryClient = useQueryClient();
  const creatorQuery = useQuery({
    queryKey: ["tiktok-creator-info"],
    queryFn: apiClient.getTikTokCreatorInfo,
    retry: false,
  });
  const creator: TikTokCreatorInfo | undefined = creatorQuery.data;

  const [caption, setCaption] = useState(video.caption);
  const [privacy, setPrivacy] = useState<Privacy | "">("");
  const [allowComment, setAllowComment] = useState(false);
  const [allowDuet, setAllowDuet] = useState(false);
  const [allowStitch, setAllowStitch] = useState(false);
  const [isAigc, setIsAigc] = useState(video.is_aigc);
  const [disclose, setDisclose] = useState(false);
  const [yourBrand, setYourBrand] = useState(false);
  const [brandedContent, setBrandedContent] = useState(false);
  const [sending, setSending] = useState(false);
  const sendingRef = useRef(false);
  const [error, setError] = useState<string | null>(null);
  const [publishId, setPublishId] = useState<string | null>(null);
  const [phase, setPhase] = useState<string | null>(null);

  const brandedActive = disclose && brandedContent;
  const tooLong =
    creator?.max_video_post_duration_sec != null &&
    video.duration_sec != null &&
    video.duration_sec > creator.max_video_post_duration_sec;
  const blocked = creatorQuery.isError || tooLong;
  const canPublish =
    !blocked &&
    !sending &&
    !publishId &&
    privacy !== "" &&
    (!disclose || yourBrand || brandedContent) &&
    !(brandedActive && privacy === "SELF_ONLY");

  useEffect(() => {
    if (!publishId) return;
    const started = Date.now();
    let stopped = false;
    const tick = async () => {
      if (stopped) return;
      try {
        const st = await apiClient.getTikTokPublishStatus(publishId);
        if (st.done) {
          setPhase("Publiée ✓");
          await queryClient.invalidateQueries({ queryKey: ["tiktok-videos"] });
          return;
        }
        if (st.failed) {
          setPhase(`Échec : ${st.fail_reason || st.status}`);
          return;
        }
        setPhase("Traitement par TikTok…");
      } catch (err) {
        setPhase(`Suivi impossible : ${errorText(err)}`);
        return;
      }
      if (Date.now() - started > POLL_LIMIT_MS) {
        setPhase("Toujours en traitement : vérifiez sur TikTok.");
        return;
      }
      window.setTimeout(tick, POLL_MS);
    };
    const first = window.setTimeout(tick, POLL_MS);
    return () => {
      stopped = true;
      window.clearTimeout(first);
    };
  }, [publishId, queryClient]);

  const publish = async () => {
    if (!canPublish || sendingRef.current) return;
    sendingRef.current = true;
    setSending(true);
    setError(null);
    try {
      const res = await apiClient.publishTikTok({
        video_name: video.name,
        caption,
        privacy_level: privacy,
        allow_comment: allowComment,
        allow_duet: allowDuet,
        allow_stitch: allowStitch,
        is_aigc: isAigc,
        brand_content_toggle: brandedActive,
        brand_organic_toggle: disclose && yourBrand,
      });
      setPublishId(res.publish_id);
      setPhase("Envoi terminé.");
    } catch (err) {
      setError(errorText(err));
    } finally {
      sendingRef.current = false;
      setSending(false);
    }
  };

  return (
    <div className="tiktok-card">
      <span className="goal-inspector__label">Carte de publication</span>
      <video className="tiktok-card__preview" controls src={apiClient.tiktokVideoUrl(video.name)} />
      {creatorQuery.isLoading && <p className="goal-inspector__text">Lecture du compte…</p>}
      {creator && <p className="tiktok-card__account">Publié sur : {creator.creator_nickname}</p>}
      {creatorQuery.isError && (
        <p className="tiktok-panel__error">
          TikTok refuse la publication pour l'instant : {errorText(creatorQuery.error)}
        </p>
      )}
      {tooLong && (
        <p className="tiktok-panel__error">
          Vidéo trop longue : TikTok accepte {creator?.max_video_post_duration_sec} s maximum pour
          ce compte.
        </p>
      )}

      <label className="field">
        <span className="field__label">Légende</span>
        <textarea
          className="textarea"
          maxLength={2200}
          rows={3}
          value={caption}
          onChange={(e) => setCaption(e.target.value)}
        />
      </label>

      <label className="field">
        <span className="field__label">Confidentialité</span>
        <select
          className="select"
          aria-label="Confidentialité"
          value={privacy}
          onChange={(e) => setPrivacy(e.target.value as Privacy | "")}
        >
          <option value="">Choisir…</option>
          {(creator?.privacy_level_options ?? []).map((opt) => (
            <option
              key={opt}
              value={opt}
              disabled={opt === "SELF_ONLY" && brandedActive}
            >
              {PRIVACY_LABELS[opt] ?? opt}
            </option>
          ))}
        </select>
      </label>

      <fieldset className="tiktok-card__group">
        <legend className="field__label">Les spectateurs peuvent</legend>
        <label>
          <input
            type="checkbox"
            checked={allowComment}
            disabled={Boolean(creator?.comment_disabled)}
            onChange={(e) => setAllowComment(e.target.checked)}
          />
          Autoriser les commentaires
        </label>
        <label>
          <input
            type="checkbox"
            checked={allowDuet}
            disabled={Boolean(creator?.duet_disabled)}
            onChange={(e) => setAllowDuet(e.target.checked)}
          />
          Autoriser les duos
        </label>
        <label>
          <input
            type="checkbox"
            checked={allowStitch}
            disabled={Boolean(creator?.stitch_disabled)}
            onChange={(e) => setAllowStitch(e.target.checked)}
          />
          Autoriser les collages
        </label>
      </fieldset>

      <label className="tiktok-card__check">
        <input type="checkbox" checked={isAigc} onChange={(e) => setIsAigc(e.target.checked)} />
        Contenu généré par IA
      </label>

      <fieldset className="tiktok-card__group">
        <label>
          <input
            type="checkbox"
            role="switch"
            checked={disclose}
            onChange={(e) => setDisclose(e.target.checked)}
          />
          Divulguer un contenu commercial
        </label>
        {disclose && (
          <>
            <label>
              <input
                type="checkbox"
                checked={yourBrand}
                onChange={(e) => setYourBrand(e.target.checked)}
              />
              Votre marque
            </label>
            <label>
              <input
                type="checkbox"
                checked={brandedContent}
                onChange={(e) => setBrandedContent(e.target.checked)}
              />
              Contenu de marque
            </label>
            {yourBrand && !brandedContent && (
              <p className="goal-inspector__text">
                Votre vidéo sera étiquetée "Contenu promotionnel".
              </p>
            )}
            {brandedContent && (
              <p className="goal-inspector__text">
                Votre vidéo sera étiquetée "Partenariat rémunéré".
              </p>
            )}
            {!yourBrand && !brandedContent && (
              <p className="tiktok-panel__error">
                Indiquez si la vidéo promeut votre marque, un tiers, ou les deux.
              </p>
            )}
          </>
        )}
      </fieldset>

      <p className="tiktok-card__consent">
        {brandedActive ? (
          <>
            En publiant, vous acceptez la{" "}
            <a href={BRANDED_URL} target="_blank" rel="noreferrer">
              Branded Content Policy
            </a>{" "}
            et la{" "}
            <a href={MUSIC_URL} target="_blank" rel="noreferrer">
              Music Usage Confirmation
            </a>{" "}
            de TikTok.
          </>
        ) : (
          <>
            En publiant, vous acceptez la{" "}
            <a href={MUSIC_URL} target="_blank" rel="noreferrer">
              Music Usage Confirmation
            </a>{" "}
            de TikTok.
          </>
        )}
      </p>

      {error && <p className="tiktok-panel__error">{error}</p>}
      {publishId && (
        <p className="goal-inspector__text">
          Publication envoyée. Elle peut mettre quelques minutes à apparaître sur TikTok.
          {phase ? ` ${phase}` : ""}
        </p>
      )}

      <button
        type="button"
        className="btn btn--primary"
        onClick={publish}
        disabled={!canPublish}
      >
        {sending ? "Envoi…" : "Publier"}
      </button>
    </div>
  );
}
