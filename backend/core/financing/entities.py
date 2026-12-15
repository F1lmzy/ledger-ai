"""Entity identity matching requiring deliberate decisions on ambiguous names."""

from __future__ import annotations

import re
from difflib import SequenceMatcher
from uuid import UUID

from .models import HolderIdentity


def normalize_entity_name(name: str) -> str:
    return " ".join(re.findall(r"[^\W_]+", name.casefold()))


def match_holder_identity(
    raw_name: str,
    known_holders: list[str] | tuple[str, ...],
    decisions: dict[str, tuple[str, UUID]] | None = None,
) -> HolderIdentity:
    """Require an exact match or a deliberate decision; never auto-alias ambiguous names."""
    norm = normalize_entity_name(raw_name)
    exact = [k for k in known_holders if norm and normalize_entity_name(k) == norm]
    if len(exact) == 1:
        return HolderIdentity(
            canonical_name=exact[0], raw_name=raw_name, match_state="exact"
        )
    if decisions and (resolved := decisions.get(norm) or decisions.get(raw_name)):
        target, decision_id = resolved
        return HolderIdentity(
            canonical_name=target,
            raw_name=raw_name,
            match_state="resolved_decision",
            decision_id=decision_id,
        )
    candidates = [
        k
        for k in known_holders
        if SequenceMatcher(None, norm, normalize_entity_name(k)).ratio() >= 0.72
        or (norm and (norm in normalize_entity_name(k) or normalize_entity_name(k) in norm))
    ]
    if candidates or not norm:
        return HolderIdentity(
            canonical_name=raw_name,
            raw_name=raw_name,
            match_state="ambiguous",
            candidate_names=sorted(dict.fromkeys(candidates)),
        )
    return HolderIdentity(canonical_name=raw_name, raw_name=raw_name, match_state="exact")
