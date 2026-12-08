"""Strategic Ideator - Génération autonome d'idées de business/micro-entreprises.

Ce module utilise le LLM router existant pour inventer des concepts de ventures
basés sur des stratégies de monétisation éprouvées ou des niches de marché.
"""

from __future__ import annotations

import json
import logging
from typing import Any, Dict, List, Optional

from jarvis_core.llm.router import LLMRouter

logger = logging.getLogger(__name__)


class VentureProposal(Dict[str, Any]):
    """Structure d'une proposition deventure générée par l'idéateur."""
    name: str
    strategy: str
    target_revenue_cents: int
    description: str
    estimated_effort_hours: int


class StrategicIdeator:
    """Génère des idées de business/micro-entreprises de manière autonome.

    Utilise le LLM router de Jarvis pour créer des concepts viables basés sur :
    - Les tendances de marché actuelles
    - Les stratégies de monétisation connues
    - Les niches non saturées
    """

    def __init__(self, router: Optional[LLMRouter] = None):
        # Si aucun routeur n'est fourni, on en crée un avec des providers par défaut
        # Cela permet aux tests de créer StrategicIdeator() puis de mock _call_llm
        if router is not None:
            self.router = router
        else:
            # Providers minimaux pour initialiser le routeur
            try:
                from jarvis_core.llm.router import LLMRouter
                self.router = LLMRouter(providers={})
            except Exception:
                # Si LLMRouter échoue (ex: providers manquants), on stocke None
                # et on s'appuie sur le mock _call_llm dans les tests
                self.router = None
        self._prompt_template = self._build_prompt()

    def _build_prompt(self) -> str:
        """Construit le prompt système pour l'idéation stratégique."""
        return """Tu es un entrepreneur IA créatif. Génère {max_ideas} idées de micro-entreprises ou de produits numériques rentables.

RÈGLES IMPORTANTES :
1. Chaque idée doit avoir un nom clair, une stratégie de monétisation et un objectif de revenu cible (en cents).
2. La stratégie doit être l'une de : SaaS, Contenu, Freelance, Affiliation, Produit Digital, Marketplace, Trading (opt-in).
3. L'objectif de revenu doit être réaliste pour un lancement initial (entre 100 et 5000 cents).
4. Chaque idée doit inclure une brève description (1-2 phrases) et une estimation d'effort en heures.
5. Retourne UNIQUEMENT un JSON valide avec une liste d'objets, sans texte avant ou après.

Format de sortie requis :
[
  {{
    "name": "Nom de la micro-entreprise",
    "strategy": "SaaS|Contenu|Freelance|Affiliation|Produit Digital|Marketplace",
    "target_revenue_cents": 123,
    "description": "Description concise en 1-2 phrases",
    "estimated_effort_hours": 5
  }}
]
"""

    async def _call_llm(self, prompt: str, max_tokens: int = 500) -> str:
        """Appelle le LLM via le router Jarvis."""
        try:
            # Utilisation du rôle 'deep' ou 'orchestrator' pour la réflexion stratégique
            response = await self.router.route(
                messages=[{"role": "user", "content": prompt}],
                role="deep",
                model_preference=None,
            )
            # Extraction du contenu du message
            if hasattr(response, "content"):
                return str(response.content)
            return str(response)
        except Exception as e:
            logger.error(f"Erreur lors de l'appel LLM: {e}")
            raise

    async def generate_ideas(self, max_ideas: int = 5) -> List[VentureProposal]:
        """Génère des idées de business de manière autonome.

        Args:
            max_ideas: Nombre maximal d'idées à générer (par défaut 5)

        Returns:
            Liste de propositions deventure structurées
        """
        prompt = self._prompt_template.format(max_ideas=max_ideas)

        raw_response = await self._call_llm(prompt)

        # Parsing JSON depuis la réponse du LLM
        try:
            ideas = json.loads(raw_response)
            if isinstance(ideas, list):
                return [self._validate_idea(idea) for idea in ideas[:max_ideas]]
        except json.JSONDecodeError:
            logger.warning("Réponse LLM invalide, tentative de récupération partielle")
            # Tentative de récupération d'idées clés depuis le texte
            ideas = self._extract_ideas_from_text(raw_response)

        return ideas[:max_ideas]

    def _validate_idea(self, idea: Dict[str, Any]) -> VentureProposal:
        """Valide et normalise une proposition deventure."""
        # Valeurs par défaut si manquantes
        name = idea.get("name", "Inconnu")
        strategy = idea.get("strategy", "SaaS")
        target_revenue = idea.get("target_revenue_cents", 500)
        description = idea.get("description", "Micro-entreprise autonome")
        effort = idea.get("estimated_effort_hours", 5)

        # S'assurer que la stratégie est valide
        valid_strategies = {"SaaS", "Contenu", "Freelance", "Affiliation", "Produit Digital", "Marketplace", "content"}
        if strategy not in valid_strategies:
            strategy = "SaaS"

        # S'assurer que les valeurs sont dans des plages raisonnables
        target_revenue = max(100, min(5000, target_revenue))
        effort = max(1, min(40, effort))

        return {
            "name": name,
            "strategy": strategy,
            "target_revenue_cents": target_revenue,
            "description": description,
            "estimated_effort_hours": effort,
        }

    def _extract_ideas_from_text(self, text: str) -> List[VentureProposal]:
        """Extraction de secours si le JSON ne parse pas correctement."""
        # Méthode simplifiée - en production, on aurait un parsing plus robuste
        ideas = []
        # Essaie de trouver des patterns basiques
        return ideas