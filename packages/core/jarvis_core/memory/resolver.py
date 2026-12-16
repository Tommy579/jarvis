"""Resolution d'entites canoniques par alias normalise et similarite vectorielle."""

from __future__ import annotations

from jarvis_shared.models import Entity, EntityType, Sensitivity

from .embeddings import EmbeddingEngine
from .entities import EntityStore, normalize_name
from .schema import utc_now_iso

_SENSITIVITY_ORDER: dict[Sensitivity, int] = {
    Sensitivity.NORMAL: 0,
    Sensitivity.PRIVATE: 1,
    Sensitivity.HIGHLY_PRIVATE: 2,
}


def _max_sensitivity(a: Sensitivity, b: Sensitivity) -> Sensitivity:
    return a if _SENSITIVITY_ORDER[a] >= _SENSITIVITY_ORDER[b] else b


class EntityResolver:
    """Fait correspondre un nom ou alias a une entite canonique existante ou nouvelle."""

    def __init__(
        self,
        store: EntityStore,
        embedder: EmbeddingEngine,
        similarity_threshold: float = 0.88,
    ) -> None:
        self.store = store
        self.embedder = embedder
        self.similarity_threshold = similarity_threshold

    def _embed_entity(self, name: str, aliases: list[str]) -> list[float]:
        text = " ".join(part for part in [name, *aliases] if part and part.strip())
        return self.embedder.embed(text or name)

    def _merge_aliases(
        self, entity: Entity, extra_names: list[str], sensitivity: Sensitivity
    ) -> Entity:
        keep_norm = normalize_name(entity.name)
        seen = {keep_norm, *(normalize_name(a) for a in entity.aliases)}
        changed = False
        new_aliases = list(entity.aliases)
        for cand in extra_names:
            clean = cand.strip()
            norm = normalize_name(clean)
            if clean and norm and norm not in seen:
                seen.add(norm)
                new_aliases.append(clean)
                changed = True

        new_sens = _max_sensitivity(entity.sensitivity, sensitivity)
        if new_sens != entity.sensitivity:
            entity.sensitivity = new_sens
            changed = True

        if changed:
            entity.aliases = new_aliases
            entity.updated_at = utc_now_iso()
            emb = self._embed_entity(entity.name, entity.aliases)
            self.store.upsert(entity, emb)
        return entity

    def resolve(
        self,
        name: str,
        type: EntityType = "sujet",
        aliases: list[str] | None = None,
        sensitivity: Sensitivity = Sensitivity.NORMAL,
        escalate_sensitivity: bool = True,
    ) -> Entity:
        """`escalate_sensitivity=False` : la sensibilite ne sert qu'a la creation (cas d'un fait
        prive sur une fiche existante, qui ne doit pas masquer toute la fiche)."""
        merge_sens = sensitivity if escalate_sensitivity else Sensitivity.NORMAL
        clean_name = (name or "").strip() or "Inconnu"
        extra_aliases = [a.strip() for a in (aliases or []) if a and a.strip()]
        probe_names = [clean_name, *extra_aliases]

        # 1. Correspondance exacte sur nom ou alias normalise (tous types confondus)
        for cand in probe_names:
            norm = normalize_name(cand)
            if not norm:
                continue
            matches = self.store.find_by_normalized_name(norm)
            if matches:
                # Privilegier meme type si plusieurs
                chosen = next((m for m in matches if m.type == type), matches[0])
                chosen = self._merge_aliases(chosen, probe_names, merge_sens)
                self.store.touch(chosen.id)
                return self.store.get(chosen.id) or chosen

        # 2. Meilleure similarite cosinus >= seuil dans le meme type
        probe_emb = self._embed_entity(clean_name, extra_aliases)
        best_entity: Entity | None = None
        best_sim = 0.0
        for entity, emb in self.store.list_active():
            if entity.type != type or not emb:
                continue
            sim = self.embedder.cosine_similarity(probe_emb, emb)
            if sim > best_sim:
                best_sim = sim
                best_entity = entity

        if best_entity is not None and best_sim >= self.similarity_threshold:
            best_entity = self._merge_aliases(best_entity, probe_names, merge_sens)
            self.store.touch(best_entity.id)
            return self.store.get(best_entity.id) or best_entity

        # 3. Creation
        dedup_aliases: list[str] = []
        seen = {normalize_name(clean_name)}
        for a in extra_aliases:
            an = normalize_name(a)
            if an and an not in seen:
                seen.add(an)
                dedup_aliases.append(a)
        created = Entity(
            name=clean_name,
            type=type,
            aliases=dedup_aliases,
            sensitivity=sensitivity,
        )
        self.store.upsert(created, probe_emb)
        self.store.touch(created.id)
        return self.store.get(created.id) or created

    def ensure_self(self, name: str = "Tom") -> Entity:
        for entity, _ in self.store.list_active():
            if entity.type == "soi":
                return entity
        created = Entity(name=name, type="soi", importance=1.0)
        emb = self._embed_entity(created.name, [])
        self.store.upsert(created, emb)
        return created

    def candidates(self, text: str, limit: int = 6) -> list[Entity]:
        norm_text = normalize_name(text)
        active = self.store.list_active()
        if not active:
            return []

        selected: list[Entity] = []
        seen_ids: set[str] = set()

        # 1. Mention directe du nom ou d'un alias dans le texte
        if norm_text:
            padded_text = f" {norm_text} "
            for entity, _ in active:
                for cand in (entity.name, *entity.aliases):
                    cn = normalize_name(cand)
                    if len(cn) < 2:
                        continue
                    if f" {cn} " in padded_text:
                        selected.append(entity)
                        seen_ids.add(entity.id)
                        break
                if len(selected) >= limit:
                    return selected[:limit]

        # 2. Completion par similarite cosinus >= 0.5
        if norm_text:
            query_emb = self.embedder.embed(text)
            scored: list[tuple[float, Entity]] = []
            for entity, emb in active:
                if entity.id in seen_ids or not emb:
                    continue
                sim = self.embedder.cosine_similarity(query_emb, emb)
                if sim >= 0.5:
                    scored.append((sim, entity))
            scored.sort(key=lambda item: item[0], reverse=True)
            for _, entity in scored:
                selected.append(entity)
                seen_ids.add(entity.id)
                if len(selected) >= limit:
                    break

        return selected[:limit]
