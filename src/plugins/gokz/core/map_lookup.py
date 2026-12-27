from collections.abc import Iterable
from difflib import SequenceMatcher

from src.plugins.gokz.core.config import MAP_TIERS

MAX_MAP_CHOICES = 5
_MIN_SUGGESTION = 0.70
_MIN_AUTOSELECT = 0.80
_CLOSE_TO_LEADER = 0.10


def resolve_map_name(
    query: str, catalog: Iterable[str] | None = None
) -> tuple[str | None, list[str]]:
    """Prefer literal matches, then offer only credible spelling corrections."""
    query = query.strip().casefold()
    if not query:
        return None, []

    names = [(name, name.casefold()) for name in (MAP_TIERS if catalog is None else catalog)]
    exact = [name for name, full in names if full == query]
    if exact:
        return exact[0], []

    basenames = [(name, full.split("_", 1)[-1]) for name, full in names]
    literal = [name for name, base in basenames if base == query]
    if not literal:
        literal = [name for name, full in names if query in full]
        literal.sort(key=lambda name: (len(name), name))
    if literal:
        if len(literal) == 1:
            return literal[0], []
        return None, literal[:MAX_MAP_CHOICES]

    # Short fragments provide too little evidence for spelling correction.
    # An explicitly typed prefix narrows the pool without inflating the score.
    prefix, separator, tail = query.partition("_")
    if separator and any(full.startswith(prefix + "_") for _, full in names):
        basenames = [(name, base) for name, base in basenames
                     if name.casefold().startswith(prefix + "_")]
        query = tail
    if len(query) < 4:
        return None, []

    ranked = sorted(
        ((SequenceMatcher(None, query, base).ratio(), name) for name, base in basenames),
        key=lambda item: (-item[0], item[1]),
    )
    if not ranked:
        return None, []
    best, leader = ranked[0]
    if best >= _MIN_AUTOSELECT and (
        len(ranked) == 1 or best - ranked[1][0] > _CLOSE_TO_LEADER
    ):
        return leader, []
    cutoff = max(_MIN_SUGGESTION, best - _CLOSE_TO_LEADER)
    return None, [name for score, name in ranked[:MAX_MAP_CHOICES] if score >= cutoff]

