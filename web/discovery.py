"""Which product lines the registry is still missing, read off the catalogue.

``data/products.json`` closed the gap for three families — Illustration Box,
Premium Card Collection, Collection Illustration Premiers Partenaires — and left
the obvious question open: *which are the next three?* Today that is answered by
reading 5,198 ungrouped titles by eye, which is why it does not get answered.

This module answers it mechanically. It takes the listings that no registry
reaches — no set code, no line key, not grouped — and looks for **wording that
recurs across shops**. A phrase eighteen different retailers put in a title is
not a coincidence and is not one shop's house style; it is a product, and the
registry does not know its name.

Four rules, and each one is a way the naive version fails on this catalogue.

**A candidate must clear the vocabulary the project already has.** The first
sweep's top hits were "one piece" (44 shops), "collection premium" (34) and
"mini tin" (27) — the game, a shelf label and a *type*. So a shingle has to
carry at least two words that are not already a keyword, a game word or a
product type: :data:`NOISE` is built from ``config`` and
:class:`scraper.classify.ProductType` rather than hand-listed, so it cannot
drift away from what the rest of the fleet means by those words.

**Every listing gets exactly one home.** Ranking shingles directly returned the
same product five times over — "mega amphinobi", "amphinobi ex", "mega amphinobi
ex", "premium mega amphinobi", "collection premium mega amphinobi ex" are one
coffret, and a board that lists all five is a board nobody can work through. So
the direction is inverted: each listing picks the *longest* phrase from its own
title that still reaches :data:`MIN_SHOPS`, and the candidates are what the
listings vote for. Longest rather than most-frequent because frequency prefers
the short, generic phrase, which is exactly the one that pools two products.

**Volumes are folded out of the name.** "tin pack set vol 1" and "tin pack set
vol 2" are one line at two volumes, not two lines — the same statement
``data/products.json`` makes by having no ``"optional"`` ordinal. The number
comes out of the title *before* the windowing, because a volume sitting inside a
title otherwise welds itself into the proposed alias ("gem pack vol 1 cbb1c",
ten of them live), and is read back off the member titles afterwards with
:mod:`scraper.products`' own regex, so this board and the matcher it feeds cannot
disagree about what a volume looks like. What a candidate proposes is the name
without the number, plus the volumes seen — which are the evidence that the
seeding form should mark the ordinal ``required``.

**A refused candidate hands its listings back.** A phrase five shops write can
still collect only two voters, because the other three had something more
specific to say; the leftover is two shops calling two different things by a
generic name and is refused. But its listings were merely outbid, and usually
match a shorter phrase too — so the vote re-runs with the refused aliases struck
off, until nothing more is refused. Stopping at the first round discarded 492
live listings, a fifth of the board's own coverage, and could hide a real line
outright.

Read-only, computed per request (~180 ms over 4,200 rows), and materialising
nothing — for :mod:`web.insights`' reason: a rollup is a second copy of these
rules that goes stale the next time someone edits either registry.
"""

from __future__ import annotations

import collections
import hashlib
import re
from typing import NamedTuple

import config
from scraper import classify
from scraper import products as product_lines
from scraper.filters import normalize

#: How many *distinct shops* must use a phrase before it is worth a human's
#: attention. Three, and the unit is shops rather than listings on purpose: one
#: shop that lists a product four times (a pre-order page, a restock page, two
#: languages) says nothing about whether anyone else calls it the same thing,
#: and cross-shop agreement is the entire signal being mined here.
MIN_SHOPS = 3

#: The longest phrase considered, in words. Five covers "collection premium mega
#: amphinobi ex"; going further mostly produces one shop's whole title, which by
#: construction never reaches :data:`MIN_SHOPS` and only costs time.
MAX_WORDS = 5

#: How many candidates a page shows.
PER_PAGE = 25

#: Joins the two halves of a candidate's handle. See :attr:`Candidate.token`.
TOKEN_SEP = "~"

#: Product types that are never a product line, excluded from the population
#: rather than filtered out of the results.
#:
#: ``single`` and ``accessory`` are not a judgement call here: a PSA-graded
#: "Roronoa Zoro (Pre-Release Winner)" and a "Ultra Pro 65 Sleeves" are neither
#: of them a sealed product any registry entry could name, and together they
#: contributed 1,026 rows whose most distinctive wording is a *character* or a
#: *brand* — "monkey d luffy", "ultra pro", "pokemon trading card game classic".
#: Every one of those was a top-20 candidate before this filter, and every one
#: of them is a trap: seeded as a line they would pull real sealed products into
#: an accessory's group.
UNGROUPABLE_TYPES = frozenset({
    classify.ProductType.SINGLE.value,
    classify.ProductType.ACCESSORY.value,
    classify.ProductType.MERCH.value,
})

#: The volume words, at the end of a candidate phrase. The number is optional
#: and that is the load-bearing part: the phrase is a *window* over the title, so
#: "Tin Pack Set Vol.1 One Piece …" yields the five-word "tin pack set vol 1" —
#: which only two shops write — and the four-word "tin pack set vol", which four
#: of them do and which therefore wins. A rule that only stripped "vol <n>" left
#: that dangling "vol" in the alias, and proposed a line nobody could ever spell.
#:
#: Anchored to the end, because "vol 3" *mid*-phrase is part of how a shop writes
#: the product and only a trailing one can be lifted off to leave the line's own
#: name behind.
_TRAILING_ORDINAL = re.compile(
    r"\s+(?:volumes?|vols?|series?|parts?)(?:\s*\d{1,2})?$"
)

#: Where the volumes themselves are read from: the member *titles*, with
#: :mod:`scraper.products`' own regex, so this board and the matcher it feeds
#: cannot disagree about what a volume looks like. Reading them off the phrase
#: instead would see only the ones that survived the window.
_ORDINAL_IN_TITLE = product_lines._ORDINAL_RE

#: A set-code-shaped token — "sv5k", "sv4k", "op16". A candidate carrying one is
#: almost certainly an expansion the *other* registry has never been taught:
#: those are real findings and real work (the JP families are the known gap
#: CLAUDE.md records), but they belong to ``data/sets.json`` and to
#: ``/admin/sets``, and seeded here they would become a line whose key competes
#: with the set route for the same listings. Flagged rather than hidden, because
#: a screen that silently dropped the evidence would make the gap harder to find.
#:
#: Two letters minimum, so a shop's "V3" or "T2" is not read as an expansion, and
#: matched anywhere in the phrase rather than only at its head — the shop's own
#: type word routinely comes first ("booster sv5k wild force").
_SET_CODE_TOKEN = re.compile(r"^[a-z]{2,3}\d{1,3}[a-z]?$")

_WORD = re.compile(r"[a-z0-9]+")


def looks_like_set_code(alias: str) -> bool:
    """Whether a phrase carries a set-code-shaped token. See :data:`_SET_CODE_TOKEN`.

    A function rather than an expression repeated twice, because the board's
    warning and the write path's refusal have to agree exactly: a banner that
    said one thing while the POST allowed another is how a curator learns to
    ignore the banner.
    """
    return any(_SET_CODE_TOKEN.match(word) for word in str(alias or "").split())


def _noise() -> frozenset[str]:
    """Words that cannot, on their own, distinguish one product from another.

    Assembled from what the fleet already declares rather than written out here:
    the tracking keywords, the per-game words, and every ``ProductType`` value.
    A hand-kept copy would answer "is *display* a type word?" differently from
    :mod:`scraper.classify` the first time either changed.

    The literal block is the residue — French articles and prepositions, the
    packaging nouns the type enum spells differently ("boite", "coffrets"), and
    the shelf words shops put in titles ("precommande", "scelle"). They earn
    their place by having appeared in the top 40 of the first sweep.
    """
    words = set()
    for keyword in getattr(config, "KEYWORDS", ()):
        words.update(_WORD.findall(normalize(keyword)))
    for keywords in getattr(config, "GAME_KEYWORDS", {}).values():
        for keyword in keywords:
            words.update(_WORD.findall(normalize(keyword)))
    for kind in classify.ProductType:
        # The coffret kinds are *named* with ordinary words ("illustration",
        # "premium", "pin", "ex"): a product line is routinely built out of
        # them ("Illustration Box", "Premium Card Collection"), and a noise word
        # cannot be part of a candidate. Their generic nouns are already in the
        # literal block below.
        if kind in classify.COFFRET_FAMILY:
            continue
        words.update(_WORD.findall(normalize(kind.value)))
    words.update("""
        precommande preco precommandes nouveau nouveaute edition version
        francaise anglaise japonaise fr en jp de du la le les des un une et ou
        avec pour sur par boite boites coffret coffrets display displays booster
        boosters bundle pack packs deck decks tin tins blister blisters carton
        case lot lots box pokemon piece card game games cartes carte jeu jeux
        collection collections officiel officielle scelle scellee neuf sous
        disponible stock
    """.split())
    return frozenset(words)


NOISE = _noise()


def _edge_noise() -> frozenset[str]:
    """Words that may be trimmed off the *ends* of a proposed alias.

    Deliberately **much** narrower than :data:`NOISE`, and the difference is the
    whole rule. ``NOISE`` answers "does this phrase carry any information?" and a
    *type* word carries none — but an alias is a different question, because a
    type word is routinely part of a product's name. One Piece's "Tin Pack Set"
    is three packaging nouns end to end; trimming them leaves "set", and the line
    that eleven shops sell becomes unproposable.

    So only two families are trimmed: the **game's own name** (no product is
    called "One Piece", every title says it, and an alias carrying it misses
    every shop that words its shelf differently) and the **shelf and language
    words** a shop wraps a title in. Everything else — including every type word
    — is left for the human, in an editable box, because the machine genuinely
    cannot tell "Coffret Méga-Amphinobi" (a shop describing) from "Tin Pack Set"
    (a product named).
    """
    words = set()
    for keywords in getattr(config, "GAME_KEYWORDS", {}).values():
        for keyword in keywords:
            words.update(_WORD.findall(normalize(keyword)))
    words.update("""
        pokemon piece card game games cartes carte jeu jeux tcg cg jcc
        precommande preco precommandes nouveau nouveaute version francaise
        anglaise japonaise fr en jp fra ang vf vo de du la le les des un une
        et ou avec pour sur par officiel officielle scelle scellee neuf sous
        disponible stock lot lots
        jpn jap eng ang esp ita ger deu kor chn cn kr it es ptbr br us uk gb
        anglais anglaise japonais japonaise coreen coreenne chinois chinoise
        allemand allemande italien italienne espagnol espagnole simplifie
    """.split())
    return frozenset(words)


EDGE_NOISE = _edge_noise()


class Candidate(NamedTuple):
    """One phrase the catalogue repeats, and what the registry could do with it."""

    game: str
    #: The phrase as it would be written into ``aliases`` — volume stripped.
    alias: str
    #: The phrase as the titles actually carry it, volume and all. What the
    #: board prints, so a reader can recognise it in a title they have seen.
    phrase: str
    #: True when a trailing volume was lifted off to make ``alias``, i.e. the
    #: seeder should declare ``"ordinal": "required"``.
    has_ordinal: bool
    #: Volumes seen, sorted. Evidence for the reader: two or more is proof the
    #: ordinal belongs in the key.
    ordinals: tuple[int, ...]
    n_shops: int
    n_listings: int
    #: True when the phrase opens with something shaped like a set code, which
    #: means this belongs in ``data/sets.json`` instead.
    looks_like_set: bool
    #: A few member listings, newest-seen first, for the "is this really one
    #: product?" glance the board exists to support.
    examples: tuple

    @property
    def token(self) -> str:
        """The handle a form posts back and a URL carries. ``game~alias``.

        Not the id of anything: candidates are recomputed from scratch on every
        request, so there is no row to point at, and a positional index would
        mean the button a human clicked did something else by the time they
        clicked it.

        ``~`` because it is unreserved in a URL path *and* cannot occur in
        either half — a game is ``[a-z_]+`` and an alias has been through
        :func:`scraper.filters.normalize`, which leaves letters, digits and
        spaces. A separator that needed percent-encoding would have to survive
        one round-trip through a form and another through a path segment, and
        only ever be right by luck.
        """
        return f"{self.game}{TOKEN_SEP}{self.alias}"

    @property
    def handle(self) -> str:
        """The same candidate as a **CSS-selector-safe** id. See :func:`make_handle`."""
        return make_handle(self.token)


def make_token(game: str, alias: str) -> str:
    """The same handle, for a caller that has no :class:`Candidate` — the
    dismissed list, which is two columns out of the database."""
    return f"{str(game).strip().lower()}{TOKEN_SEP}{str(alias).strip()}"


def make_handle(token: str) -> str:
    """A DOM id for one candidate, safe to put in a CSS selector.

    :attr:`Candidate.token` cannot be one. It is ``game~alias``, and an alias is
    always at least two words — so the id reads ``cand-one_piece~tin pack set``,
    which HTML5 forbids outright (an ``id`` may not contain ASCII whitespace)
    and which, as a selector, silently parses as *four* combined selectors and
    matches nothing at all. It does not raise; it simply never finds the card.
    That is exactly how it shipped broken: htmx resolved the target to nothing,
    fired ``htmx:targetError`` and issued no request, so both buttons on every
    card did nothing in any browser with JavaScript on — while the test suite,
    which only asserted the id *string* appeared in the HTML, stayed green.

    A digest rather than a slug because the safety has to be structural: the
    obvious "replace spaces with dashes" collides across the ``~``
    (``game="one"`` + ``alias="piece tin pack set"`` and ``game="one_piece"`` +
    ``alias="tin pack set"`` slugify identically), and a scheme that is only
    correct because of which games happen to exist today is one new game away
    from two cards sharing an id. Short, since it only has to be unique within
    one page.
    """
    digest = hashlib.blake2s(str(token).encode("utf-8"), digest_size=6)
    return f"cand-{digest.hexdigest()}"


def parse_token(token: str) -> tuple[str, str]:
    """``token`` back into ``(game, alias)``. Raises ``ValueError`` on junk."""
    game, sep, alias = str(token or "").strip().partition(TOKEN_SEP)
    if not sep or not game or not alias:
        raise ValueError(f"candidat invalide : {token!r}")
    return game, alias


def _says_something(words) -> bool:
    """Whether a run of words could name a product. See :func:`_phrases`.

    Applied twice, and the second time is not redundant. A window qualifies, wins
    its listings' vote, and is then trimmed — and trimming can leave something
    that would never have qualified in the first place: "pokemon mini tin 2"
    passes as a four-word window and trims to "mini tin", which is a *type* at 14
    shops and names nothing. Holding the trimmed alias to the same bar is what
    keeps the board's own output honest.
    """
    unknown = sum(1 for word in words if word not in NOISE and not word.isdigit())
    return unknown >= 2 or (unknown >= 1 and len(words) >= 3)


def _phrases(name: str) -> list[str]:
    """Every 2-to-:data:`MAX_WORDS`-word phrase in one title worth considering.

    The volume is **removed from the title first**, and that is not tidiness.
    :func:`_trim` can only lift a volume off the *end* of a phrase, so a title
    carrying anything after the number — a code, a language, the shop's own
    suffix — leaves a window spanning it, and the number is welded into the
    alias. Live, that is what produced "gem pack vol 1 cbb1c" and nine like it:
    seeded, each would be a "line" matching exactly one volume and missing every
    other. Stripping first costs nothing, since the volume never belongs in an
    alias and is read back off the titles themselves (see :func:`candidates`).

    It does not make those titles *one* candidate — the per-volume **code** does
    that, and nothing here merges those. Deciding they are one line is the
    human's call on the board; what this guarantees is only that the name they
    are offered is not pinned to a single volume.

    The bar for keeping a window has two rungs, because one did not work. Two
    words the fleet's vocabulary does not know is the ordinary case. But a real
    line can be built *entirely* out of packaging nouns — One Piece's "Tin Pack
    Set" is three of them — so three-or-more words carrying one unknown word
    qualify as well. Two-word windows keep the stricter bar, which is what still
    refuses "mini tin", "coffret premium" and "ultra premium": each was a top-30
    hit in the first sweep and none of them names a product.
    """
    words = _WORD.findall(_ORDINAL_IN_TITLE.sub(" ", normalize(name)))
    found = []
    for size in range(2, MAX_WORDS + 1):
        for start in range(len(words) - size + 1):
            window = words[start:start + size]
            if _says_something(window):
                found.append(" ".join(window))
    return found


def _trim(phrase: str) -> str:
    """The meaningful core of a winning phrase.

    A phrase qualifies on carrying two words the vocabulary does not know, which
    says nothing about the words at its *ends*: "coffret illustration deluxe one
    piece" qualifies and proposes an alias with the game's own name baked in.
    Since an alias is what the matcher will look for in every future title, that
    is not merely untidy — it would make the line miss every shop that words its
    shelf differently.

    Trimmed against :data:`EDGE_NOISE` rather than :data:`NOISE`, and only at the
    ends: an interior word is part of the name ("premiers partenaires **de** la
    ligue"), and a type word at either end may be too. Trailing volume words go
    with it — see :data:`_TRAILING_ORDINAL`.

    Two different winners trimming to the same core is not a collision, it is the
    point: they are the same product seen through two shops' wording.
    """
    words = phrase.split()
    while words and (words[0] in EDGE_NOISE or words[0].isdigit()):
        words.pop(0)
    while words and (words[-1] in EDGE_NOISE or words[-1].isdigit()):
        words.pop()
    trimmed = " ".join(words)
    previous = None
    while trimmed != previous:
        previous = trimmed
        trimmed = _TRAILING_ORDINAL.sub("", trimmed).strip()
    return trimmed


POPULATION_SQL = """
SELECT p.id, p.site, p.name, p.game, p.last_seen_at, p.url
FROM products p
WHERE p.canonical_id IS NULL
  AND p.canonical_locked = 0
  AND COALESCE(NULLIF(p.set_code_override, ''), NULLIF(p.set_code, '')) IS NULL
  AND COALESCE(NULLIF(p.product_key_override, ''), NULLIF(p.product_key, '')) IS NULL
  AND COALESCE(NULLIF(p.product_type_override, ''), NULLIF(p.product_type, ''), '')
      NOT IN ({types})
"""


def population(conn, game: str = ""):
    """The listings no registry reaches. The thing being mined.

    Deliberately *not* the review queue: a queued row may be there for a
    language nobody tagged, and its title is already attributed. What is wanted
    here is narrower and is the definition of "the registry has nothing to say
    about this" — no code from either half, not grouped, and not a type that
    could never be a line.

    The final ``COALESCE`` takes a third argument for SQL's three-valued logic:
    ``NULL NOT IN (…)`` is NULL, not TRUE, so a row with **no** effective
    product type would be dropped from the population rather than kept. That is
    reachable — ``record_run`` inserts with every derived column NULL when
    ``classify.load_registry`` fails, which the runner catches and logs — and it
    would blank this board for exactly the rows a broken ``data/sets.json``
    produced, with nothing on the page saying why.
    """
    placeholders = ", ".join("?" * len(UNGROUPABLE_TYPES))
    sql = POPULATION_SQL.format(types=placeholders)
    params = sorted(UNGROUPABLE_TYPES)
    if game:
        sql += " AND p.game = ?"
        params = [*params, game]
    return conn.execute(sql, params).fetchall()


def population_size(conn, game: str = "") -> int:
    """How many listings are in that population. The board's headline figure.

    A ``COUNT`` rather than ``len(population(conn))``: the board already pays
    for one full read of those rows inside :func:`candidates`, and reading them
    a second time to count them is the whole query again for a number.

    ``game`` is not optional in practice — the page prints this as the
    denominator of "N candidates covering M of these listings", and both of
    those are game-filtered. Without it, ``/admin/lignes?jeu=one_piece`` read
    "36 candidates … covering 250 of 4,177 listings", where the 4,177 is
    Pokémon and One Piece together.
    """
    placeholders = ", ".join("?" * len(UNGROUPABLE_TYPES))
    body = POPULATION_SQL.format(types=placeholders)
    params = sorted(UNGROUPABLE_TYPES)
    if game:
        body += " AND p.game = ?"
        params = [*params, game]
    return int(conn.execute(f"SELECT COUNT(*) FROM ({body})", params).fetchone()[0])


def named_by_registry(index, row) -> bool:
    """True when ``data/products.json`` already recognises this listing's title.

    The population query cannot know this. It reads ``product_key`` **out of the
    database**, and that column is only re-derived on a title change or a stale
    ``CLASSIFIER_VERSION`` — neither of which adding a line to the registry
    causes. So between seeding a line and reclassifying, every listing it names
    still has a NULL key and the phrase a curator *just wrote down* heads the
    board again on the next render, asking to be added a second time.

    The test is the matcher's **own** compiled aliases rather than a second
    reading of the file, for the reason every other check on these screens is:
    a board that decided "already known" by its own rules would drift from the
    thing it is reporting a gap in.

    Deliberately not :func:`scraper.products.identify`, which answers a stricter
    question — it returns ``None`` when a required volume is missing, so a line
    declared with ``ordinal: required`` would read as unclaimed and come
    straight back. What is being asked here is "has the registry been taught
    this wording", not "can a key be built from this title".
    """
    if index is None:
        return False
    game = product_lines._game_key(row["game"])
    if game is None:
        return False
    text_norm = normalize(str(row["name"] or ""))
    return any(
        pattern.search(text_norm)
        for _line, pattern in index.aliases.get(game, ())
    )


def candidates(conn, *, min_shops: int = MIN_SHOPS, dismissed=(), game: str = "",
               examples: int = 3, known=None) -> list[Candidate]:
    """Every phrase reaching ``min_shops``, most shops first.

    ``dismissed`` is the set of ``(game, alias)`` a human has already ruled out
    — see :func:`scraper.history.dismissed_lines`. Filtered here rather than in
    SQL because a dismissal is about a *phrase*, and the phrases do not exist
    until this function has computed them.

    ``known`` is the loaded :class:`~scraper.products.LineIndex`. A listing the
    registry can already name is dropped **whole**, before it votes — not merely
    barred from proposing that one phrase. A row about to be keyed by the next
    reclassification is leaving this population, and letting it cast a vote for
    some shorter wording on its way out inflates a different candidate with
    listings that will not be there to support it.
    """
    rows = [row for row in population(conn, game) if not named_by_registry(known, row)]

    shops: dict[tuple[str, str], set] = collections.defaultdict(set)
    per_row: dict[int, list[str]] = {}
    for row in rows:
        found = _phrases(row["name"])
        per_row[row["id"]] = found
        for phrase in found:
            shops[(row["game"], phrase)].add(row["site"])

    # Each listing votes once, for the phrase in its own title that yields the
    # longest *alias* and is still cross-shop. See the module docstring: this is
    # what stops one product appearing as five candidates.
    #
    # Ranked on the trimmed form rather than on the raw window, because the
    # trimmed form is the thing being chosen. Two windows of equal width slide
    # over the same title — "one piece devil fruits collection" and "piece devil
    # fruits collection deluxe" — and trim to three words and four; picking on
    # raw width made that a coin flip decided by window position, and half the
    # time it dropped a real word off the product's name.
    trimmed: dict[str, str] = {}

    def alias_for(phrase: str) -> str:
        if phrase not in trimmed:
            trimmed[phrase] = _trim(phrase)
        return trimmed[phrase]

    def proposable(phrase: str) -> bool:
        """Whether this phrase's alias is one the board may offer at all."""
        alias = alias_for(phrase)
        # An alias that is only noise and a volume once trimmed ("serie 2" ->
        # "") never named anything. The floor is the registry's own, so the
        # board cannot propose a line its own editor would refuse.
        return bool(
            alias
            and classify._alias_is_safe(alias)
            and _says_something(alias.split())
        )

    # **A refused bucket hands its listings back.** A phrase can be written by
    # five shops and still collect only two *voters*, because the other three
    # had something more specific to vote for — so the leftover bucket is two
    # shops calling two different things by a generic name, and is refused. The
    # listings in it are not thereby uninteresting: they were simply outbid, and
    # each usually has a shorter phrase it also matches. Dropping the bucket and
    # stopping there discarded 492 of them on the live catalogue — a fifth of
    # everything the board claims to cover — and lost eight real candidates
    # outright, "combat rivalite" (4 shops) among them.
    #
    # So refused aliases are struck off and their rows re-vote, **one alias at a
    # time, most specific first**. Banning every refusal in a round at once is
    # wrong and was tried: a short fallback can itself be under-subscribed in the
    # round where it holds one voter, and banning it *then* starves it of the
    # very rows that were about to fall into it. Taking the longest alias first
    # means a fallback is only ever refused once nothing more can join it.
    #
    # Only the banned bucket's rows re-vote, never the whole population — an
    # assignment that already passed can only gain rows, so it can never later
    # be refused. That is what keeps this at ~180 ms rather than 645 ms.
    banned: set[tuple[str, str]] = set()
    buckets: dict[tuple[str, str], list] = collections.defaultdict(list)
    phrase_of: dict[tuple[str, str], str] = {}
    pending = list(rows)

    def vote(row):
        reaching = [
            phrase for phrase in per_row[row["id"]]
            if len(shops[(row["game"], phrase)]) >= min_shops
            and proposable(phrase)
            and (row["game"], alias_for(phrase)) not in banned
        ]
        if not reaching:
            return None
        return max(
            reaching,
            key=lambda phrase: (
                len(alias_for(phrase).split()),
                len(shops[(row["game"], phrase)]),
                phrase,
            ),
        )

    while True:
        for row in pending:
            pick = vote(row)
            if pick is None:
                continue
            # Folding "<line> vol 1" and "<line> vol 2" together happens here,
            # by keying on the trimmed alias: one line, two volumes.
            key = (row["game"], alias_for(pick))
            buckets[key].append(row)
            if len(pick) > len(phrase_of.get(key, "")):
                phrase_of[key] = pick

        refused = [
            key for key, rows_here in buckets.items()
            if len({r["site"] for r in rows_here}) < min_shops
        ]
        if not refused:
            break
        victim = max(refused, key=lambda key: (len(key[1].split()), len(key[1])))
        banned.add(victim)
        pending = buckets.pop(victim)

    merged = {
        key: {"phrase": phrase_of[key], "rows": rows_here}
        for key, rows_here in buckets.items()
    }

    dismissed = {(str(a), str(b)) for a, b in dismissed}
    out = []
    for (row_game, alias), bucket in merged.items():
        if (row_game, alias) in dismissed:
            continue
        rows_here = bucket["rows"]
        sites = {row["site"] for row in rows_here}
        if len(sites) < min_shops:  # pragma: no cover - the loop above settled it
            continue
        # Read off the titles, not off the phrase: the phrase is a window and
        # keeps only the volumes that fitted inside it.
        seen_ordinals = set()
        for row in rows_here:
            seen_ordinals.update(
                int(match.group(1))
                for match in _ORDINAL_IN_TITLE.finditer(normalize(row["name"]))
            )
        ordinals = tuple(sorted(seen_ordinals))
        shown = sorted(
            rows_here, key=lambda row: str(row["last_seen_at"] or ""), reverse=True
        )
        out.append(
            Candidate(
                game=row_game,
                alias=alias,
                phrase=bucket["phrase"],
                has_ordinal=bool(ordinals),
                ordinals=ordinals,
                n_shops=len(sites),
                n_listings=len(rows_here),
                looks_like_set=looks_like_set_code(alias),
                examples=tuple(shown[:examples]),
            )
        )
    out.sort(key=lambda c: (-c.n_shops, -c.n_listings, c.alias))
    return out


def find(conn, game: str, alias: str, *, min_shops: int = MIN_SHOPS,
         examples: int = 200, known=None) -> Candidate | None:
    """One candidate by ``(game, alias)``, with its members — or ``None``.

    What the "voir les annonces" view and the seeding POST both read, so the
    listings a human approves are the listings the same rules selected. Recomputed
    rather than cached for the reason the module docstring gives; at ~150 ms that
    is a price worth paying to never show a stale member list.

    ``known`` must be passed whatever the board was rendered with, or the two
    disagree. It is not only that a seeded candidate would still be reachable
    here: dropping listings changes which phrases clear :data:`MIN_SHOPS`, and
    the vote/ban loop then redistributes the rest — so a *neighbouring*
    candidate can win a different alias, and a lookup done over the unfiltered
    population answers ``None`` for a card the board is displaying right now.
    """
    for candidate in candidates(
        conn, min_shops=min_shops, game=game, examples=examples, known=known
    ):
        if candidate.alias == alias:
            return candidate
    return None
