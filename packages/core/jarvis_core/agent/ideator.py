"""Generateur d'idees de ventures executable selon les capacites reelles du coffre."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Literal

from jarvis_shared.models import Message, Role
from jarvis_shared.rest_models import VentureRecord, VentureType
from pydantic import BaseModel, Field, model_validator

from jarvis_core.resources import resolve_base_root

_PRODUCT_VENTURE_TYPES: frozenset[str] = frozenset({"micro_saas", "dev_tool", "digital_product"})
_ALL_VENTURE_TYPES: tuple[VentureType, ...] = (
    "micro_saas",
    "dev_tool",
    "tiktok_channel",
    "digital_product",
)
_SCORE_AXES: tuple[str, ...] = (
    "pain_urgency",
    "paywall_clarity",
    "edge_simplicity",
    "distribution_credibility",
    "differentiation",
)
_FORBIDDEN_MONETIZATION_RE = re.compile(
    r"\b("
    r"donation|donations|don libre|dons|pay what you want|pwyw|prix libre|"
    r"0\s*(?:€|eur)|cli gratuit|abonnement mensuel|monthly subscription|pure subscription"
    r")\b",
    re.IGNORECASE,
)
_FORBIDDEN_CONCEPT_RE = re.compile(
    r"\b("
    r"wrapper ia|ai wrapper|chatbot g[eé]n[eé]rique|r[eé]sum[eé] basique|"
    r"marketplace|place de march[eé]|effet de r[eé]seau|plateforme communautaire|network effect"
    r")\b",
    re.IGNORECASE,
)
_GENERIC_SPAM_CHANNELS: frozenset[str] = frozenset(
    {
        "r/sideproject",
        "reddit r/sideproject",
        "sideproject",
        "hacker news",
        "hacker news show hn",
        "show hn",
        "hn",
    }
)

_DEFAULT_IDEATOR_CRITERIA = (
    "Contraintes produit (micro_saas, dev_tool, digital_product) : "
    "SaaS grand public / petites entreprises bien organise et 'zero effort' (l'utilisateur n'a presque rien a faire), "
    "personal branding soigne et design anti-slop IA, pub humaine et organique (Instagram/TikTok avant-apres + email apres warm-up anti-spam), "
    "achat unique 5 a 19 EUR via Polar Checkout Link / License Key (zero don, PWYW ou abonnement pur V1), "
    "Zero-Auth Pay-to-Export (apercu concret gratuit sans compte -> paiement Polar debloque export HD/pack complet), "
    "100% Cloudflare Edge stateless (Pages + Workers < 6h), >= 2 canaux cibles non-spam, "
    "rejet des wrappers IA generiques/marketplaces/CLI gratuits, score >= 8/10 et kill_criteria chiffre."
)


def load_ideator_criteria(criteria_path: Path | None = None) -> str:
    """Charge les criteres externes depuis config/ideator_criteria.md (fallback sur defaut integre)."""
    target = criteria_path or (resolve_base_root() / "config" / "ideator_criteria.md")
    try:
        if target.is_file():
            content = target.read_text(encoding="utf-8").strip()
            if content:
                return content
    except OSError:
        pass
    return _DEFAULT_IDEATOR_CRITERIA


_STOPWORDS: frozenset[str] = frozenset(
    {
        "de",
        "du",
        "des",
        "la",
        "le",
        "les",
        "un",
        "une",
        "et",
        "ou",
        "pour",
        "par",
        "avec",
        "sans",
        "sur",
        "dans",
        "en",
        "au",
        "aux",
        "the",
        "and",
        "for",
        "with",
        "from",
        "to",
        "of",
        "in",
        "on",
        "a",
        "an",
    }
)


def _tokenize(text: str) -> set[str]:
    words = re.findall(r"[a-z0-9]{3,}", (text or "").lower())
    return {w for w in words if w not in _STOPWORDS}


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    union = len(a | b)
    return len(a & b) / union if union else 0.0


class CapabilitySnapshot(BaseModel):
    has_stripe_live: bool = False
    has_polar: bool = False
    has_cloudflare: bool = False
    has_vercel: bool = False
    has_tiktok: bool = False
    has_porkbun: bool = False
    has_analytics: bool = False
    spending_mode: str = "ledger_only"
    spending_frozen: bool = False

    @property
    def can_monetize(self) -> bool:
        return self.has_stripe_live or self.has_polar

    @property
    def can_deploy(self) -> bool:
        return self.has_cloudflare or self.has_vercel

    @property
    def can_buy_domain(self) -> bool:
        return (
            self.spending_mode in ("prepaid_api", "virtual_card")
            and not self.spending_frozen
            and self.has_porkbun
        )


class VentureProposal(BaseModel):
    name: str = Field(min_length=3, max_length=120)
    venture_type: VentureType = "micro_saas"
    problem_statement: str = Field(min_length=10, max_length=600)
    target_audience: str = Field(default="", max_length=240)
    branding_direction: str = Field(default="", max_length=320)
    paid_offer_price_eur: float = Field(default=9.0, ge=0.0, le=500.0)
    billing_type: Literal["one_time", "recurring_monthly"] = "one_time"
    paywall_preview: str = Field(default="", max_length=300)
    edge_architecture: str = Field(default="Cloudflare Pages + Workers (stateless)", max_length=200)
    distribution_channels: list[str] = Field(default_factory=list)
    promo_kit_plan: list[str] = Field(default_factory=list)
    first_48h_plan: list[str] = Field(default_factory=list)
    kill_criteria: str = Field(
        default="0 vente apres 50 visiteurs cibles ou 0 visiteur apres 48h et 2 pivots de distribution.",
        max_length=400,
    )
    score_breakdown: dict[str, int] = Field(default_factory=dict)
    score: int = Field(default=0, ge=0, le=10)

    @model_validator(mode="after")
    def _normalize_lists(self) -> VentureProposal:
        self.distribution_channels = [
            str(c).strip() for c in self.distribution_channels if str(c).strip()
        ][:5]
        self.promo_kit_plan = [str(s).strip() for s in self.promo_kit_plan if str(s).strip()][:5]
        self.first_48h_plan = [str(s).strip() for s in self.first_48h_plan if str(s).strip()][:6]
        return self

    @property
    def effective_score(self) -> int:
        if all(axis in self.score_breakdown for axis in _SCORE_AXES):
            total = 0
            for axis in _SCORE_AXES:
                val = int(self.score_breakdown[axis])
                if val < 0 or val > 2:
                    return -1
                total += val
            return total
        return int(self.score)

    def to_thesis(self) -> str:
        channels = ", ".join(self.distribution_channels) or "organique"
        return (
            f"{self.problem_statement} | Offre: {self.paid_offer_price_eur:.2f} EUR "
            f"({self.billing_type}) | Canaux: {channels}"
        )


def validate_proposal(
    proposal: VentureProposal, caps: CapabilitySnapshot | None = None
) -> tuple[bool, str]:
    """Validation deterministe des contraintes Polar + Cloudflare + Zero-Auth + Score >= 8/10."""
    if proposal.venture_type == "tiktok_channel":
        if caps is not None and not caps.has_tiktok:
            return False, "tiktok_unconfigured"
        if not proposal.kill_criteria.strip():
            return False, "missing_kill_criteria"
        return True, "ok"

    if proposal.paid_offer_price_eur < 5.0 or proposal.paid_offer_price_eur > 19.0:
        return False, "price_out_of_bounds_5_to_19_eur"

    if proposal.billing_type != "one_time":
        return False, "billing_type_must_be_one_time_in_v1"

    combined_text = " ".join(
        [
            proposal.name,
            proposal.problem_statement,
            proposal.paywall_preview,
            proposal.edge_architecture,
            *proposal.first_48h_plan,
        ]
    )
    if _FORBIDDEN_MONETIZATION_RE.search(combined_text):
        return False, "forbidden_donation_free_or_subscription_model"

    if _FORBIDDEN_CONCEPT_RE.search(combined_text):
        return False, "forbidden_generic_ai_wrapper_or_marketplace"

    for axis, val in proposal.score_breakdown.items():
        if axis in _SCORE_AXES and (int(val) < 0 or int(val) > 2):
            return False, f"invalid_score_axis_{axis}"

    if proposal.effective_score < 8:
        return False, "score_below_8_of_10"

    if len(proposal.distribution_channels) < 2:
        return False, "need_at_least_2_targeted_channels"

    non_generic = [
        ch
        for ch in proposal.distribution_channels
        if ch.strip().lower() not in _GENERIC_SPAM_CHANNELS
    ]
    if not non_generic:
        return False, "only_generic_hn_or_sideproject_channels"

    if not re.search(r"\d", proposal.kill_criteria):
        return False, "kill_criteria_must_be_quantified"

    return True, "ok"


_FALLBACK_IDEAS: list[dict[str, Any]] = [
    {
        "name": "MotionAds Studio",
        "venture_type": "micro_saas",
        "problem_statement": (
            "Studio de motion design 'zero effort' pour petites entreprises, createurs et particuliers "
            "vendant un produit : deposez 1 photo et un prix, choisissez une ambiance, et obtenez "
            "en 1 clic des visuels et courtes animations pub pretes pour Instagram, TikTok et stories."
        ),
        "target_audience": "Petites entreprises, vendeurs e-commerce/Vinted/boutiques locales et particuliers vendant un produit.",
        "branding_direction": (
            "Direction editoriale haut de gamme sur fond ardoise/creme, typographie geometrique nette, "
            "demonstration animee reelle des l'arrivee, zero degrade violet ni cliche slop IA."
        ),
        "paid_offer_price_eur": 12.0,
        "billing_type": "one_time",
        "paywall_preview": (
            "Apercu anime temps reel gratuit avec filigrane sans compte ; Polar 12 EUR debloque "
            "l'export HD sans filigrane aux formats 9:16 (TikTok/Reels), 1:1 et 4:5."
        ),
        "edge_architecture": "Cloudflare Pages + Worker stateless + rendu Canvas/WebM cote client",
        "distribution_channels": [
            "Reels Instagram et TikTok organiques avant/apres (1 photo simple -> pub animee en 10s)",
            "Emailing humain cible vers boutiques locales/createurs apres warm-up progressif anti-spam",
            "Pages longue traine 'creer pub video produit sans logiciel'",
        ],
        "promo_kit_plan": [
            "Protocole warm-up email 7 jours (SPF/DKIM/DMARC, 5 -> 20 envois humains/jour) + 3 emails courts non-spam.",
            "3 scripts Reels Instagram / TikTok organiques avant/apres montrant une photo produit transformee en pub.",
        ],
        "first_48h_plan": [
            "Deployer l'atelier MotionAds Studio (upload 1 photo + 5 templates motion design soignes) sur Cloudflare Pages.",
            "Brancher Polar Checkout Link achat unique 12 EUR pour l'export HD sans filigrane.",
            "Generer PROMO_KIT.md (warm-up email + scripts Reels/TikTok organiques) et publier 2 demos avant/apres.",
        ],
        "kill_criteria": "0 vente apres 50 visiteurs cibles ou 0 visiteur apres 48h et 2 pivots de distribution.",
        "score_breakdown": {
            "pain_urgency": 2,
            "paywall_clarity": 2,
            "edge_simplicity": 2,
            "distribution_credibility": 2,
            "differentiation": 2,
        },
        "score": 10,
    },
    {
        "name": "VendeurExpress Pack Visuel",
        "venture_type": "micro_saas",
        "problem_statement": (
            "Transforme sans effort une simple photo prise au telephone en galerie produit professionnelle "
            "(fond studio propre, recadrage multi-plateformes, mise en scene prix/badges) prete a poster "
            "pour vendre plus vite sur Vinted, Leboncoin, Shopify ou Instagram."
        ),
        "target_audience": "Particuliers, vendeurs Vinted/Leboncoin, artisans et petites boutiques en ligne.",
        "branding_direction": (
            "Vitrine claire facon studio photo minimaliste (blanc casse, noir encre, accent terracotta), "
            "comparateur avant/apres interactif, zero surcharge visuelle IA."
        ),
        "paid_offer_price_eur": 9.0,
        "billing_type": "one_time",
        "paywall_preview": (
            "Apercu avant/apres gratuit sur 1 photo sans inscription ; Polar 9 EUR debloque le pack "
            "HD complet (carrousel 5 visuels + story promo + miniature)."
        ),
        "edge_architecture": "Cloudflare Pages + Worker stateless + traitement image client-side",
        "distribution_channels": [
            "Videos courtes TikTok/Instagram avant/apres sur de vrais objets du quotidien",
            "Emailing cible vers artisans et petits commercants apres warm-up d'adresse",
            "Groupes vendeurs et pages longue traine 'ameliorer photo produit vente en ligne'",
        ],
        "promo_kit_plan": [
            "Checklist warm-up email progressif anti-spam + 3 messages personnels pour boutiques/artisans.",
            "Scripts TikTok & Reels organiques filmables au telephone en 20 secondes.",
        ],
        "first_48h_plan": [
            "Deployer le studio photo produit en 1 clic sur Cloudflare Pages avec comparateur avant/apres.",
            "Configurer Polar Checkout Link achat unique 9 EUR pour l'export du pack HD complet.",
            "Produire PROMO_KIT.md (email warm-up + idees Reels/TikTok) et partager 2 demos concretes.",
        ],
        "kill_criteria": "0 vente apres 50 visiteurs cibles ou 0 visiteur apres 48h et 2 pivots de distribution.",
        "score_breakdown": {
            "pain_urgency": 2,
            "paywall_clarity": 2,
            "edge_simplicity": 2,
            "distribution_credibility": 2,
            "differentiation": 1,
        },
        "score": 9,
    },
    {
        "name": "BrandKit Instant",
        "venture_type": "digital_product",
        "problem_statement": (
            "Genere en 2 clics une identite visuelle coherente et prete a l'emploi (palette, duo de polices, "
            "bannieres Instagram/TikTok/LinkedIn, carte de visite et en-tete site) pour toute personne "
            "qui veut une image de marque pro sans rien connaitre au design."
        ),
        "target_audience": "Independants, createurs, coaches, petites entreprises et porteurs de projet.",
        "branding_direction": (
            "Presentation galerie de marque facon agence de design suisse, exemples reels interactifs, "
            "hierarchie typographique stricte, aucun cliché slop IA."
        ),
        "paid_offer_price_eur": 11.0,
        "billing_type": "one_time",
        "paywall_preview": (
            "Previsualisation en direct de votre marque sur 4 supports sans compte ; Polar 11 EUR "
            "debloque le ZIP complet (SVG/PNG haute definition + guide PDF + variables CSS)."
        ),
        "edge_architecture": "Cloudflare Pages + Worker stateless",
        "distribution_channels": [
            "Carrousels Instagram et Reels TikTok 'refonte de marque en 30 secondes'",
            "Emailing organique chauffe aupres de jeunes independants et commercants",
            "Pages longue traine 'creer kit identite visuelle marque rapidement'",
        ],
        "promo_kit_plan": [
            "Plan de warm-up email anti-spam + sequences humaines courtes axees valeur.",
            "3 formats Reels/TikTok organiques de relooking express d'une marque locale.",
        ],
        "first_48h_plan": [
            "Deployer le generateur BrandKit Instant sur Cloudflare Pages avec apercu live.",
            "Brancher Polar Checkout Link achat unique 11 EUR pour le telechargement du pack complet.",
            "Rediger PROMO_KIT.md (warm-up email + scripts Instagram/TikTok) et publier 2 exemples reels.",
        ],
        "kill_criteria": "0 vente apres 50 visiteurs cibles ou 0 visiteur apres 48h et 2 pivots de distribution.",
        "score_breakdown": {
            "pain_urgency": 2,
            "paywall_clarity": 2,
            "edge_simplicity": 2,
            "distribution_credibility": 2,
            "differentiation": 1,
        },
        "score": 9,
    },
    {
        "name": "PubOrganique Shorts",
        "venture_type": "tiktok_channel",
        "problem_statement": (
            "Chaine TikTok & Reels organique montrant des transformations visuelles avant/apres "
            "de produits du quotidien en publicites professionnelles en 15 secondes, avec lien bio vers l'outil."
        ),
        "target_audience": "Grand public, createurs, petits commercants et vendeurs en ligne.",
        "branding_direction": "Montage rythme, sobre et ultra-lisible, focus 100% sur le resultat visuel.",
        "paid_offer_price_eur": 9.0,
        "billing_type": "one_time",
        "distribution_channels": ["TikTok organique", "Instagram Reels", "Lien bio vers checkout"],
        "first_48h_plan": [
            "Produire 3 scripts courts avant/apres a forte retention et publier la premiere video.",
            "Mesurer les vues initiales via get_funnel_metrics et ajuster le hook visuel.",
        ],
        "kill_criteria": "Moyenne sous 200 vues apres 4 jours et 0 clic sortant.",
        "score": 8,
    },
    {
        "name": "LaunchPage Polish Kit",
        "venture_type": "dev_tool",
        "problem_statement": (
            "Audit express anti-slop IA et refonte instantanee de page d'accueil produit (contraste, "
            "hierarchie visuelle, vitesse, personal branding) avec apercu avant/apres sans compte "
            "et export du bundle HTML/CSS pret pour Cloudflare Pages."
        ),
        "target_audience": "Createurs de produits, freelances et petites equipes lancant un site vitrine.",
        "branding_direction": "Interface editoriale sobre, avant/apres cote a cote, zero surcharge.",
        "paid_offer_price_eur": 9.0,
        "billing_type": "one_time",
        "paywall_preview": (
            "Score personal branding + 3 corrections visuelles gratuites sans compte ; Polar 9 EUR "
            "debloque la section hero refondue et les tokens CSS prets a deployer."
        ),
        "edge_architecture": "Cloudflare Pages + Worker stateless",
        "distribution_channels": [
            "Reels Instagram / TikTok avant-apres sur des sites vitrines courants",
            "Emailing cible apres warm-up vers fondateurs et independants",
            "Pages longue traine 'ameliorer design landing page conversion'",
        ],
        "promo_kit_plan": [
            "Protocole warm-up email progressif anti-spam + 3 messages d'audit bienveillants.",
            "2 demos video courtes avant/apres montrant le passage d'un site generique a une vitrine soignee.",
        ],
        "first_48h_plan": [
            "Deployer l'auditeur visuel anti-slop et comparateur avant/apres sur Cloudflare Pages.",
            "Ajouter Polar Checkout Link achat unique 9 EUR pour l'export du kit CSS/HTML complet.",
            "Preparer PROMO_KIT.md et publier 2 demonstrations avant/apres.",
        ],
        "kill_criteria": "0 vente apres 50 visiteurs cibles ou 0 visiteur apres 48h et 2 pivots de distribution.",
        "score_breakdown": {
            "pain_urgency": 2,
            "paywall_clarity": 2,
            "edge_simplicity": 2,
            "distribution_credibility": 2,
            "differentiation": 1,
        },
        "score": 9,
    },
]


class StrategicIdeator:
    """Genere des propositions de ventures filtrees par capacites reelles et anti-doublon."""

    def __init__(
        self,
        *,
        router: Any = None,
        secret_vault: Any = None,
        secret_store: Any = None,
        spending_provider: Any = None,
    ) -> None:
        self.router = router
        self.secret_vault = secret_vault
        self.secret_store = secret_store
        self.spending_provider = spending_provider

    def _has_secret(self, vault_key: str, env_key: str) -> str:
        if self.secret_vault is not None:
            try:
                val = self.secret_vault.get_secret_value(vault_key)
                if val:
                    return str(val).strip()
                val = self.secret_vault.get_secret_value(env_key)
                if val:
                    return str(val).strip()
            except Exception:
                pass
        if self.secret_store is not None:
            try:
                val = self.secret_store.get_secret(env_key, default="")
                if val:
                    return str(val).strip()
            except Exception:
                pass
        return ""

    def inspect_capabilities(self) -> CapabilitySnapshot:
        """Lit uniquement la disponibilite des integrations (sans jamais exposer les secrets)."""
        stripe_key = self._has_secret("stripe_api_key", "STRIPE_API_KEY")
        has_stripe_live = bool(
            stripe_key
            and not stripe_key.startswith("sk_test_")
            and not stripe_key.startswith("rk_test_")
        )
        has_polar = bool(self._has_secret("polar_access_token", "POLAR_ACCESS_TOKEN"))
        has_cloudflare = bool(
            self._has_secret("cloudflare_api_token", "CLOUDFLARE_API_TOKEN")
            and self._has_secret("cloudflare_account_id", "CLOUDFLARE_ACCOUNT_ID")
        )
        has_vercel = bool(self._has_secret("vercel_token", "VERCEL_TOKEN"))
        has_tiktok = bool(self._has_secret("tiktok_access_token", "TIKTOK_ACCESS_TOKEN"))
        has_porkbun = bool(
            self._has_secret("porkbun_api_key", "PORKBUN_API_KEY")
            and self._has_secret("porkbun_secret_key", "PORKBUN_SECRET_KEY")
        )
        has_analytics = bool(
            (
                self._has_secret("plausible_api_key", "PLAUSIBLE_API_KEY")
                and self._has_secret("plausible_site_id", "PLAUSIBLE_SITE_ID")
            )
            or (
                self._has_secret("cloudflare_analytics_token", "CLOUDFLARE_ANALYTICS_TOKEN")
                and self._has_secret("cloudflare_account_id", "CLOUDFLARE_ACCOUNT_ID")
            )
        )
        spending_mode = "ledger_only"
        spending_frozen = False
        if self.spending_provider is not None and hasattr(self.spending_provider, "get_policy"):
            try:
                pol = self.spending_provider.get_policy()
                spending_mode = str(getattr(pol, "mode", "ledger_only"))
                spending_frozen = bool(getattr(pol, "frozen", False))
            except Exception:
                pass

        return CapabilitySnapshot(
            has_stripe_live=has_stripe_live,
            has_polar=has_polar,
            has_cloudflare=has_cloudflare,
            has_vercel=has_vercel,
            has_tiktok=has_tiktok,
            has_porkbun=has_porkbun,
            has_analytics=has_analytics,
            spending_mode=spending_mode,
            spending_frozen=spending_frozen,
        )

    @staticmethod
    def eligible_venture_types(
        allowed_types: list[VentureType] | None,
        caps: CapabilitySnapshot,
    ) -> list[VentureType]:
        requested: list[VentureType] = list(allowed_types or _ALL_VENTURE_TYPES)
        eligible: list[VentureType] = []
        for vt in requested:
            if vt == "tiktok_channel" and not caps.has_tiktok:
                continue
            if vt in _PRODUCT_VENTURE_TYPES and not caps.can_monetize:
                continue
            if vt not in eligible:
                eligible.append(vt)
        return eligible

    @staticmethod
    def _is_duplicate(
        proposal: VentureProposal,
        existing_ventures: list[VentureRecord],
        lessons: list[str],
    ) -> bool:
        prop_name_norm = re.sub(r"[^a-z0-9]+", " ", proposal.name.lower()).strip()
        prop_tokens = _tokenize(f"{proposal.name} {proposal.problem_statement}")
        for v in existing_ventures:
            v_name_norm = re.sub(r"[^a-z0-9]+", " ", v.name.lower()).strip()
            if prop_name_norm and prop_name_norm == v_name_norm:
                return True
            v_tokens = _tokenize(f"{v.name} {v.thesis}")
            if _jaccard(prop_tokens, v_tokens) >= 0.55:
                return True
        for lesson in lessons:
            l_tokens = _tokenize(lesson)
            if _jaccard(prop_tokens, l_tokens) >= 0.65:
                return True
        return False

    @staticmethod
    def _sanitize_proposal_for_capabilities(
        proposal: VentureProposal,
        caps: CapabilitySnapshot,
    ) -> VentureProposal:
        if not caps.can_buy_domain:
            filtered_plan = [
                step
                for step in proposal.first_48h_plan
                if not re.search(
                    r"\b(porkbun|register_domain|acheter un domaine|nom de domaine)\b", step, re.I
                )
            ]
            if not filtered_plan:
                filtered_plan = [
                    "Deployer sur sous-domaine Cloudflare Pages / Vercel sans achat de domaine.",
                    "Creer le lien de paiement live et lancer la distribution organique.",
                ]
            proposal.first_48h_plan = filtered_plan
        return proposal

    async def _call_llm(self, prompt: str) -> str:
        if self.router is None:
            return ""
        messages = [Message(role=Role.USER, content=prompt)]
        for role in ("orchestrator", "agent"):
            try:
                delta = await self.router.complete(role=role, messages=messages, temperature=0.35)
                if getattr(delta, "text", ""):
                    return str(delta.text)
            except Exception:
                continue
        return ""

    @staticmethod
    def _parse_llm_proposals(raw_text: str) -> list[VentureProposal]:
        if not raw_text:
            return []
        match = re.search(r"\[.*\]", raw_text, re.DOTALL)
        if not match:
            match_obj = re.search(r"\{.*\}", raw_text, re.DOTALL)
            if not match_obj:
                return []
            raw_json = f"[{match_obj.group(0)}]"
        else:
            raw_json = match.group(0)
        try:
            items = json.loads(raw_json)
        except json.JSONDecodeError:
            return []
        if not isinstance(items, list):
            return []
        parsed: list[VentureProposal] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            try:
                parsed.append(VentureProposal.model_validate(item))
            except Exception:
                continue
        return parsed

    @staticmethod
    def validate_proposal(
        proposal: VentureProposal, caps: CapabilitySnapshot | None = None
    ) -> tuple[bool, str]:
        return validate_proposal(proposal, caps)

    async def generate_proposals(
        self,
        *,
        count: int = 1,
        allowed_types: list[VentureType] | None = None,
        existing_ventures: list[VentureRecord] | None = None,
        lessons: list[str] | None = None,
        capabilities: CapabilitySnapshot | None = None,
    ) -> list[VentureProposal]:
        caps = capabilities or self.inspect_capabilities()
        eligible_types = self.eligible_venture_types(allowed_types, caps)
        if not eligible_types or count <= 0:
            return []

        ventures = list(existing_ventures or [])
        lesson_list = list(lessons or [])
        active_counts: dict[str, int] = {vt: 0 for vt in eligible_types}
        for v in ventures:
            if v.status not in ("killed", "paused") and v.venture_type in active_counts:
                active_counts[v.venture_type] += 1

        # Priorite aux types les moins representes pour diversifier le portefeuille
        preferred_types = sorted(eligible_types, key=lambda vt: active_counts.get(vt, 0))
        criteria_text = load_ideator_criteria()

        candidates: list[VentureProposal] = []
        if self.router is not None:
            avoid_names = [v.name for v in ventures[-20:]]
            prompt = (
                "Tu es le stratege d'un Venture Studio autonome oriente grand public, createurs et petites entreprises. "
                f"Propose {min(3, count + 1)} idees de SaaS rentables, bien organises et 'zero effort' "
                "(l'utilisateur n'a presque rien a faire pour obtenir un resultat qui donne envie, ex. studio de motion design "
                "creant des visuels pub produit) en JSON strict (liste d'objets).\n"
                f"Types autorises UNIQUEMENT : {', '.join(preferred_types)}.\n"
                f"Capacites actives : stripe_live={caps.has_stripe_live}, polar={caps.has_polar}, "
                f"cloudflare={caps.has_cloudflare}, vercel={caps.has_vercel}, tiktok={caps.has_tiktok}, "
                f"can_buy_domain={caps.can_buy_domain}.\n\n"
                f"{criteria_text}\n\n"
                + (
                    f"Projets existants, tues ou refuses a NE PAS repeter : {', '.join(avoid_names)}.\n"
                    if avoid_names
                    else ""
                )
                + (f"Lecons passees : {'; '.join(lesson_list[-8:])}.\n" if lesson_list else "")
                + "Champs JSON requis par objet : name, venture_type, problem_statement, "
                "target_audience (audience large, pas une micro-niche obscure), "
                "branding_direction (identite visuelle soignee, anti-slop IA), "
                "paid_offer_price_eur (entre 5.0 et 19.0 pour produits), billing_type ('one_time'), "
                "paywall_preview, edge_architecture ('Cloudflare Pages + Workers (stateless)'), "
                "distribution_channels (liste >= 2 canaux humains/organiques : Instagram, TikTok, email apres warm-up anti-spam...), "
                "promo_kit_plan (liste d'actions concretes de pub humaine/organique + warm-up email), "
                "first_48h_plan (liste), kill_criteria (chiffre), "
                "score_breakdown ({pain_urgency, paywall_clarity, edge_simplicity, "
                "distribution_credibility, differentiation} chacun 0..2), score (0..10, >= 8)."
            )
            raw = await self._call_llm(prompt)
            candidates.extend(self._parse_llm_proposals(raw))

        for item in _FALLBACK_IDEAS:
            try:
                candidates.append(VentureProposal.model_validate(item))
            except Exception:
                continue

        selected: list[VentureProposal] = []
        seen_pool = list(ventures)

        # Favoriser la diversification de type, puis le meilleur score (>= 8/10)
        def _sort_key(prop: VentureProposal) -> tuple[int, int, int]:
            in_eligible = 0 if prop.venture_type in eligible_types else 1
            return (in_eligible, active_counts.get(prop.venture_type, 99), -prop.effective_score)

        for prop in sorted(candidates, key=_sort_key):
            if len(selected) >= count:
                break
            if prop.venture_type not in eligible_types:
                continue
            cleaned = self._sanitize_proposal_for_capabilities(prop, caps)
            ok, _reason = self.validate_proposal(cleaned, caps)
            if not ok:
                continue
            if self._is_duplicate(cleaned, seen_pool, lesson_list):
                continue
            selected.append(cleaned)
            active_counts[cleaned.venture_type] = active_counts.get(cleaned.venture_type, 0) + 1
            seen_pool.append(
                VentureRecord(
                    id="tmp",
                    name=cleaned.name,
                    venture_type=cleaned.venture_type,
                    status="ideating",
                    thesis=cleaned.to_thesis(),
                    created_at="",
                    updated_at="",
                )
            )

        return selected
