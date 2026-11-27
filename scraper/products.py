"""Recognise a standalone product *line* in a title: which line, which volume.

:mod:`scraper.classify` answers "which expansion is this?" — and for most of the
catalogue that is the whole identity: a display of ME05 is a display of ME05 at
any of 55 shops. A whole family of products has no expansion to point at:
promos and named collections that ship on their own. One Piece's *Illustration
Box*, its *Premium Card Collection*, Pokémon's *Collection Illustration Premiers
Partenaires*. Three failures stack on those titles:

* **there is no set**, so :func:`scraper.classify.extract_set` correctly returns
  nothing and the row is a singleton for ever;
* **the ordinal is the identity** — Vol.1 and Vol.6 are different products at
  different prices — and ``(game, set_code, product_type, language)`` has no
  slot for it;
* **the type is not stable across shops**. The same Illustration Box Vol.7 is
  ``coffret`` at poke_geek, ``other`` at gamesavenue and ``booster`` at play-in,
  so a key containing ``product_type`` cannot survive one of these products.

So this module derives a *second* identity, out of a second registry
(``data/products.json``): a ``product_key`` such as
``OP-ILLUSTRATION-BOX#07`` or ``OP-PREMIUM-CARD-COLLECTION#live-action-edition#02``.
When a title has one it **is** the identity — see
:func:`scraper.history.canonical_key`, which then puts NULL in the set and type
columns of the canonical row.

Written to the same discipline as :mod:`scraper.classify`, whose helpers it
reuses rather than re-deriving (``_alias_pattern``, ``_alias_is_safe``,
``_game_key``, ``_attr``, and :func:`scraper.filters.normalize`): pure, no
``config`` import, no file I/O outside :func:`load_registry`, and the registry
is loaded once by the caller and passed in.

The five matching rules are :mod:`scraper.classify`'s, one for one, because the
ways the live catalogue lies are the same ways:

1. **Game-scoped.** A line never matches outside its declared game. Pokémon's
   "Coffret Illustration Amphinobi" and One Piece's "Coffret Illustration Vol.3"
   share an alias and are unrelated products; only the game separates them.
2. **Longest alias first**, and every alias must clear
   :func:`scraper.classify._alias_is_safe` — enforced at *load* time, loudly, so
   a one-word alias is a startup error and not a silent mis-grouping. ("uta" is
   the live example: as a token it is three characters and appears inside titles
   that are not the Uta Set.)
3. **A required part that is missing means no identity at all.** This is the
   ``SV11`` precedent from CLAUDE.md — an alias that cannot name *one* product
   is not an alias. outpost lists "One Piece Card Game - Premium Card Collection
   - Best Selection - EN" and genuinely does not say which volume; guessing one
   merges a 30 € Vol.1 into a 90 € Vol.6 and nobody ever finds out.
4. **Two lines, two variants or two ordinals in one title means nothing.** Same
   precedent as the two-set duopack: destocktcg's "Lot Illustration Box Vol.5 &
   Vol.6" is two products, and picking a half puts a joint listing on one real
   product's price board. Resolved on *span disjointness*, exactly like
   :func:`scraper.classify.extract_set`, so a nested alias ("live action" inside
   "live action edition") is the longest-first winner rather than a conflict.
5. **Never guess.** Unknown is NULL, and NULL is review-queue fodder.

There is deliberately **no default variant.** "One Piece Card Game Premium Card
Collection VOL5" is almost certainly Best Selection Vol.5, and mapping a bare
ordinal onto the line's usual variant would group it — along with, silently,
"Premium Card Collection Base Shop Limited Vol.01", which is a different product
that spells its volume the same way. Four listings stay singletons instead. That
is the asymmetry this whole phase is built on: a missing group costs a human one
click, a wrong one corrupts every comparison that touches it.

**Versioning is :data:`scraper.classify.CLASSIFIER_VERSION`.** A rule change
here needs that constant bumped, not a second counter: the derivation runs on
the same trigger (insert, title change, stale version), is written to the same
row in the same statement, and two counters over one trigger can only drift
apart into a state where half a row is stale.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

from .classify import ProductType, _alias_is_safe, _alias_pattern, _attr, _game_key
from .filters import normalize

#: How a registry entry may declare that it needs a part. ``"required"`` refuses
#: to answer without it (rule 3); ``"none"`` ignores it even when the title
#: carries one — an ordinal on a variant that has no volumes is a year or a card
#: number, not an identity.
#:
#: There is deliberately no third, "take it when the title states it" setting.
#: It reads like the tolerant choice and is the opposite: it makes one SKU into
#: two groups the moment two shops disagree about spelling out the volume.
#: ``leader-collection`` was declared that way and split three listings of one
#: product across ``OP-PREMIUM-CARD-COLLECTION#leader-collection`` (shop-tcg,
#: snooop) and ``…#leader-collection#01`` (japondemande) — a price board that
#: answers a different number depending on which half you land on. Either the
#: volume is part of the identity, in which case a title that omits it has not
#: named the product and must stay a singleton, or it is not, in which case it
#: does not belong in the key at all. Those are the only two honest answers,
#: and they are the two values below.
REQUIREMENTS = ("required", "none")

# "Vol.7", "Vol. 7", "VOL5", "Vol.05", "Volume 6", "Série 2", "Serie 2",
# "Series 3", "Part 2". Read off the *normalised* title, so accents are already
# gone and "Série" is "serie".
#
# There is no ``\b`` after the keyword, and that is the whole point: royaltcg
# writes "Premium Card Collection VOL5" with nothing in between, and a word
# boundary there matches only when a separator exists. The alternation is
# ordered longest-first so "volume 6" is read by ``volumes?`` and not by
# ``vols?`` (which would then need ``\W`` to match "ume ").
#
# ``\W{0,3}`` rather than ``\W*`` keeps the keyword and its number adjacent:
# "Série 1 - FR - Pokémon [ME01] 2" must not read the 2. And the two-digit cap
# is what stops a year ("One Piece Day 2024") from becoming volume 20.
_ORDINAL_RE = re.compile(r"\b(?:volumes?|vols?|series?|parts?)\W{0,3}(\d{1,2})(?!\d)")

# The bare form: a number sitting immediately after the line's own name, with
# nothing but punctuation in between — "Illustration Box 03 – EN",
# "One Piece Illustration Box 05 (EN)", "Illustration Box 07
# (Rayleigh/Shakuyaku)". 20 live listings write it this way and no other.
#
# Opt-in per line (``"bare_ordinal": true``) because it is the loosest rule in
# the file: it is safe for a line whose name is always followed by its volume
# and nothing else, and it is a trap for one whose name is followed by its
# contents. The negative lookahead covers the near miss anyway — a count of what
# is *inside* the box is not the box's number.
_BARE_ORDINAL_RE = re.compile(
    r"^\W{0,3}(\d{1,2})(?!\d)"
    r"(?!\s*(?:boosters?|cartes?|cards?|packs?|boites?|displays?|coffrets?|pcs?|x\b))"
)


@dataclass(frozen=True)
class Variant:
    """A non-numbered sibling within a line ("Best Selection", "Uta Set")."""

    id: str
    display_name: str
    ordinal: str


@dataclass(frozen=True)
class Line:
    """One product line, as ``data/products.json`` declares it."""

    id: str
    game: str
    display_name: str
    ordinal: str
    bare_ordinal: bool
    variant: str
    variants: dict[str, Variant]
    #: Compiled ``PREFIX-NN`` matchers, one per declared code prefix. ``IB-07``
    #: supplies the line *and* the ordinal in one token, which is how half the
    #: Illustration Box catalogue writes it.
    code_patterns: tuple[re.Pattern[str], ...]
    #: The :class:`scraper.classify.ProductType` value this line *is*, when the
    #: registry says so (``"tin"`` for a tin pack set). ``None`` for a line that
    #: has no single physical form. :func:`scraper.history.canonical_key` uses it
    #: to admit exactly that type through its line-route refusal list.
    type: str | None = None


@dataclass(frozen=True)
class LineIndex:
    """Lookup tables built once from ``data/products.json``.

    Keyed by game first, for the same reason :class:`scraper.classify.SetIndex`
    is: an alias means one thing in one game's catalogue and something else in
    the other's.
    """

    #: game -> [(line, compiled alias matcher)], longest alias first
    aliases: dict[str, list[tuple[Line, re.Pattern[str]]]]
    #: line id -> [(variant, compiled alias matcher)], longest alias first
    variant_aliases: dict[str, list[tuple[Variant, re.Pattern[str]]]]
    #: line id -> the line, for callers that want to name a key
    lines: dict[str, Line]


@dataclass(frozen=True)
class LineMatch:
    """What one title says about a product line. Every part may be absent."""

    line_id: str
    variant_id: str | None
    ordinal: int | None
    key: str
    display_name: str


class RegistryError(ValueError):
    """A registry that cannot be trusted to match anything correctly."""


def _requirement(entry: dict, field: str, where: str) -> str:
    value = str(entry.get(field, "none")).strip().lower()
    if value not in REQUIREMENTS:
        raise RegistryError(
            f"{where}: {field} must be one of {REQUIREMENTS}, not {value!r}"
        )
    return value


def _compile_aliases(aliases, where: str) -> list[tuple[str, re.Pattern[str]]]:
    """Compile an alias list, refusing anything too short to be evidence.

    Loud, and at load time: an alias that cannot clear
    :func:`scraper.classify._alias_is_safe` would either never fire or fire from
    inside unrelated titles, and both failures are invisible once the fleet is
    running. The same floor guards ``data/sets.json`` — where it is what refuses
    "151" — so the two registries cannot disagree about what counts as a name.
    """
    compiled = []
    for alias in aliases or ():
        if not _alias_is_safe(alias):
            raise RegistryError(f"{where}: alias {alias!r} is too short to be safe")
        compiled.append((alias, _alias_pattern(alias)))
    if not compiled:
        raise RegistryError(f"{where}: no aliases")
    return compiled


def _code_pattern(prefix: str) -> re.Pattern[str]:
    """``"IB"`` -> a matcher for ``IB-07`` / ``IB07`` / ``IB 07``.

    Same shape, and the same boundary guards, as
    :data:`scraper.classify._CODE_TOKEN_RE`: the prefix must start at a token
    boundary and the digits must end at one, so ``IB07X`` is not read as
    ``IB07``.
    """
    token = normalize(prefix)
    if not token.isalpha():
        raise RegistryError(f"code prefix {prefix!r} is not a letter token")
    return re.compile(rf"(?<![a-z0-9]){re.escape(token)}[\s\-.]?(\d{{1,2}})(?![a-z0-9])")


def _sorted_by_alias_length(pairs):
    """Longest alias first — the tie-break that resolves a nested alias.

    "live action edition" must be tried before "live action", or every Live
    Action title reads as the shorter alias and the two can never be told
    apart. Identical to :func:`scraper.classify.load_registry`'s ordering.
    """
    return [
        (owner, pattern)
        for owner, alias, pattern in sorted(
            pairs, key=lambda item: len(item[1]), reverse=True
        )
    ]


def load_registry(path) -> LineIndex:
    """Read ``data/products.json`` and build the lookup tables.

    Call this **once** per process and pass the result down; it re-reads the
    file and recompiles every alias on each call.

    Raises :class:`RegistryError` on anything it cannot match safely — an alias
    below the safety floor, a duplicated line or variant id, a bad requirement
    word. A registry that half-loads is worse than one that does not load: the
    caller (``scraper/runner.py``) logs the failure and records the products
    unclassified, which is visible, whereas a silently dropped alias is not.
    """
    with open(Path(path), encoding="utf-8") as handle:
        payload = json.load(handle)
    if not isinstance(payload, dict) or not isinstance(payload.get("lines"), list):
        raise RegistryError("registry has no 'lines' list")

    aliases: dict[str, list] = {}
    variant_aliases: dict[str, list[tuple[Variant, re.Pattern[str]]]] = {}
    lines: dict[str, Line] = {}

    for entry in payload["lines"]:
        line_id = str(entry.get("id") or "").strip()
        if not line_id:
            raise RegistryError("a line has no id")
        if line_id in lines:
            raise RegistryError(f"duplicate line id {line_id!r}")
        game = _game_key(entry.get("game"))
        if game is None:
            raise RegistryError(f"{line_id}: unknown game {entry.get('game')!r}")

        variants: dict[str, Variant] = {}
        variant_pairs = []
        for raw in entry.get("variants", ()):
            variant_id = str(raw.get("id") or "").strip()
            if not variant_id:
                raise RegistryError(f"{line_id}: a variant has no id")
            if variant_id in variants:
                raise RegistryError(f"{line_id}: duplicate variant id {variant_id!r}")
            variant = Variant(
                id=variant_id,
                display_name=str(raw.get("display_name") or variant_id),
                ordinal=_requirement(raw, "ordinal", f"{line_id}/{variant_id}"),
            )
            variants[variant_id] = variant
            variant_pairs += [
                (variant, alias, pattern)
                for alias, pattern in _compile_aliases(
                    raw.get("aliases"), f"{line_id}/{variant_id}"
                )
            ]

        declared_type = entry.get("type")
        if declared_type is not None:
            declared_type = str(declared_type).strip().lower()
            if declared_type not in {kind.value for kind in ProductType}:
                raise RegistryError(
                    f"{line_id}: unknown product type {entry.get('type')!r}"
                )

        line = Line(
            id=line_id,
            game=game,
            display_name=str(entry.get("display_name") or line_id),
            ordinal=_requirement(entry, "ordinal", line_id),
            bare_ordinal=bool(entry.get("bare_ordinal")),
            variant=_requirement(entry, "variant", line_id),
            variants=variants,
            code_patterns=tuple(
                _code_pattern(code) for code in entry.get("codes", ())
            ),
            type=declared_type,
        )
        if line.variant == "required" and not variants:
            raise RegistryError(f"{line_id}: variant is required but none are declared")

        lines[line_id] = line
        variant_aliases[line_id] = _sorted_by_alias_length(variant_pairs)
        aliases.setdefault(game, []).extend(
            (line, alias, pattern)
            for alias, pattern in _compile_aliases(entry.get("aliases"), line_id)
        )

    return LineIndex(
        aliases={
            game: _sorted_by_alias_length(pairs) for game, pairs in aliases.items()
        },
        variant_aliases=variant_aliases,
        lines=lines,
    )


def _pick(candidates):
    """The longest-alias winner, or ``None`` when the title names two things.

    ``candidates`` is a **non-empty** ``[(owner_id, owner, start, end)]`` in
    longest-alias-first order — "nothing matched" is the caller's business, and
    conflating it with "two things matched" here is how an *optional* variant
    would start refusing every title that simply does not name one.

    The winner is the first; a *different* owner whose span is disjoint from the
    winner's is a genuine second subject and the answer becomes "no idea" (rule
    4). A different owner whose span *overlaps* the winner's is the nested alias
    longest-first already resolved — "live action" inside "live action edition".
    Lifted from :func:`scraper.classify.extract_set`, which resolves the two-set
    duopack the same way.
    """
    winner_id, winner, start, end = candidates[0]
    for owner_id, _, other_start, other_end in candidates[1:]:
        if owner_id != winner_id and (other_end <= start or other_start >= end):
            return None
    return winner, start, end


def _ordinals(text_norm: str, line: Line, alias_end: int) -> set[int] | None:
    """Every volume number the title states, or ``None`` if they disagree.

    Three ways a shop writes it, and a title may use two of them for the same
    number ("Illustration Box Vol.7 IB-07"), which is why this collects a *set*
    rather than the first hit: agreement is not a conflict, and two different
    numbers are.
    """
    found = {int(match.group(1)) for match in _ORDINAL_RE.finditer(text_norm)}
    for pattern in line.code_patterns:
        found.update(int(match.group(1)) for match in pattern.finditer(text_norm))
    if line.bare_ordinal:
        bare = _BARE_ORDINAL_RE.match(text_norm[alias_end:])
        if bare:
            found.add(int(bare.group(1)))
    if len(found) > 1:
        return None
    return found


def build_key(line_id: str, variant_id: str | None, ordinal: int | None) -> str:
    """The stable identity string: ``LINE[#variant][#NN]``.

    Zero-padded on purpose, for the same reason
    :func:`scraper.classify._canonical_code` pads a set code: ``#7`` and ``#07``
    are the same volume and must not be two groups. Deterministic given the
    registry, so ``--reclassify`` re-derives the identical string and nothing
    is regrouped for free.
    """
    parts = [line_id]
    if variant_id:
        parts.append(variant_id)
    if ordinal is not None:
        parts.append(f"{ordinal:02d}")
    return "#".join(parts)


def identify(product_like, index: LineIndex) -> LineMatch | None:
    """Which product line one listing names, or ``None``.

    ``product_like`` is anything carrying ``name`` and ``game`` — a
    :class:`~scraper.models.Product`, a ``sqlite3.Row`` from ``products``, or a
    plain dict. Unlike :func:`scraper.classify.classify` the ``category`` is not
    consulted at all: a shop's shelf name ("Coffrets", "Précommandes") never
    names a product line, and letting it vote is the trap
    :class:`~scraper.models.Product`'s ``category`` has sprung before.
    """
    game = _game_key(_attr(product_like, "game", None))
    if game is None:
        return None
    text_norm = normalize(str(_attr(product_like, "name")))

    found = [
        (line.id, line, match.start(), match.end())
        for line, pattern in index.aliases.get(game, ())
        for match in (pattern.search(text_norm),)
        if match
    ]
    if not found:
        return None
    picked = _pick(found)
    if picked is None:
        return None
    line = picked[0]
    # The *latest* end among this line's own aliases, not the winning alias's.
    # ``_pick`` ranks by length, and the longest alias is not always the one
    # that finishes last: "One Piece Coffret Illustration Box 05" matches both
    # "coffret illustration" (longer, ends before the number) and "illustration
    # box" (shorter, ends right on it). ``bare_ordinal`` anchors immediately
    # after ``alias_end``, so taking the winner's end read the "05" as part of a
    # title it had not finished parsing and answered ``None``. Only this line's
    # matches count — another line's alias ending later says nothing about where
    # this one's volume number starts.
    alias_end = max(end for line_id, _, _, end in found if line_id == line.id)

    variant = None
    candidates = [
        (candidate.id, candidate, match.start(), match.end())
        for candidate, pattern in index.variant_aliases.get(line.id, ())
        for match in (pattern.search(text_norm),)
        if match
    ]
    if candidates:
        chosen = _pick(candidates)
        if chosen is None:
            # Two different variants, disjointly named. "ONE PIECE DAY 25th
            # Anniversary" is either the One Piece Day set or the 25th Edition,
            # and a coin flip between them is a wrong price board.
            return None
        variant = chosen[0]
    if line.variant == "required" and variant is None:
        return None

    requirement = variant.ordinal if variant is not None else line.ordinal
    ordinals = _ordinals(text_norm, line, alias_end)
    if ordinals is None:
        return None
    ordinal = min(ordinals) if ordinals else None
    if requirement == "none":
        ordinal = None
    elif requirement == "required" and ordinal is None:
        return None

    variant_id = variant.id if variant is not None else None
    return LineMatch(
        line_id=line.id,
        variant_id=variant_id,
        ordinal=ordinal,
        key=build_key(line.id, variant_id, ordinal),
        display_name=_label(line, variant, ordinal),
    )


def _label(line: Line, variant: Variant | None, ordinal: int | None) -> str:
    parts = [line.display_name]
    if variant is not None:
        parts.append(variant.display_name)
    if ordinal is not None:
        parts.append(f"vol. {ordinal}")
    return " ".join(parts)


def describe(product_key, index: LineIndex | None) -> str | None:
    """A readable label for a ``product_key``, or ``None`` if unreadable.

    The counterpart of :func:`build_key`, and the reason
    :func:`scraper.history.canonical_display_name` can keep deriving a group's
    name from its key alone: the key carries the ids, the registry carries the
    words. A key naming a line the registry no longer has returns ``None``, and
    the caller falls back to printing the key — which is ugly but true, and
    better than a group that renders as an empty cell.
    """
    if not product_key or index is None:
        return None
    parts = str(product_key).split("#")
    line = index.lines.get(parts[0])
    if line is None:
        return None
    ordinal = None
    if len(parts) > 1 and parts[-1].isdigit():
        ordinal = int(parts[-1])
        parts = parts[:-1]
    variant = line.variants.get(parts[1]) if len(parts) > 1 else None
    return _label(line, variant, ordinal)
