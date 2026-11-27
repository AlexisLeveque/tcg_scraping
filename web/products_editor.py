"""Editing ``data/products.json`` from the browser.

The counterpart of :mod:`web.sets_editor`, on the same terms and for the same
reason: the registry is the shortest lever there is — 5,198 listings are
ungrouped and a good number of them are one entry away from being comparable —
and a lever that needs an SSH session does not get pulled.

Everything :mod:`web.sets_editor` says about *how* applies here unchanged and is
not re-argued: no ``json.dump`` in a route handler, the write is temp-file +
``fsync`` + ``os.replace`` in the registry's own directory, the file mode is
preserved so an atomic write cannot quietly make a world-readable registry
private, and the edit is validated against the parsed payload **before** the
disk is touched, so a refused edit leaves the file exactly as it was.

What differs is *what* is being validated, and the difference is the point.

**The validation is the matcher's own.** An alias is refused unless
:func:`scraper.classify._alias_is_safe` accepts it — the same floor that refuses
"151" in ``data/sets.json`` — and the whole payload is recompiled through
:func:`scraper.products.load_registry` before it is written, so a file this
module produces is a file the fleet can load. That last check is not belt and
braces: ``load_registry`` raises on a duplicate id, a bad requirement word and an
unsafe alias, and every one of those would otherwise reach the box as a scrape
that records 11k products with no classification at all.

**An alias another line already claims is refused.** The `SV11` rule, one level
down: an alias that cannot name *one* product is not an alias. Where sets_editor
guards two expansions sharing a name, here it is two lines — and the check has
to run across every line *and* every variant of the same game, because
:func:`scraper.products.load_registry` flattens them into one per-game table and
resolves a collision by span, not by whose it was.

**The ordinal is `required` or absent.** ``data/products.json`` has no
``"optional"`` and this module will not write one: a volume that is in the key
when a shop spells it out and absent when the next shop does not is one SKU in
two groups. The form offers the two honest answers.
"""

from __future__ import annotations

import json
import logging
import os
import re
import stat
import tempfile
from pathlib import Path

from scraper import classify, products
from scraper.filters import normalize

logger = logging.getLogger(__name__)

#: The games a line may belong to, in the spelling ``scraper.products`` keys on.
GAMES = ("pokemon", "one_piece")

#: The key order of a ``lines`` entry, and of a ``variants`` entry. Fixed here
#: rather than taken from the payload so :func:`dumps` reproduces the committed
#: file byte for byte — the property the "the owner commits this by hand"
#: workflow rests on, exactly as in :mod:`web.sets_editor`.
LINE_KEYS = ("game", "id", "display_name", "aliases", "codes",
             "ordinal", "bare_ordinal", "variant", "variants", "type")
#: Keys that are written only when the entry carries them (``type`` is declared
#: by the few lines that are one physical object; the rest omit it, and writing
#: ``"type": null`` into every entry would rewrite lines nobody touched).
OPTIONAL_LINE_KEYS = frozenset({"type"})
VARIANT_KEYS = ("id", "display_name", "aliases", "ordinal")

#: What may go in an ``ordinal`` field. Mirrors
#: :data:`scraper.products.REQUIREMENTS`, minus nothing — that tuple is already
#: the two honest answers, and deriving it here keeps the form from offering a
#: value the loader would reject.
REQUIREMENTS = products.REQUIREMENTS

#: A line id: the stable half of every ``product_key``, so it has to survive
#: being read back out of a key that uses ``#`` as its separator.
_ID_RE = re.compile(r"^[A-Z][A-Z0-9]*(-[A-Z0-9]+)*$")

#: A variant id, and the segment shape ``scraper.history._PRODUCT_KEY_RE``
#: accepts between the ``#``s.
_VARIANT_ID_RE = re.compile(r"^[a-z0-9]+([._-][a-z0-9]+)*$")

#: A code prefix — ``IB`` for ``IB-07``. Letters only, which is what
#: :func:`scraper.products._code_pattern` requires.
_CODE_RE = re.compile(r"^[A-Za-z]{1,4}$")


class RegistryError(ValueError):
    """A refused edit. Carries the French sentence the screen shows."""


# --- reading and writing the file --------------------------------------------


def load(path) -> dict:
    """The raw payload, as JSON. Distinct from :func:`products.load_registry`.

    That one builds the compiled matcher and throws the file away; this one
    keeps the file, because an editor has to give back what it was given.
    """
    path = Path(path)
    try:
        with open(path, encoding="utf-8") as handle:
            payload = json.load(handle)
    except FileNotFoundError:
        # Not "start a fresh one", for :func:`web.sets_editor.load`'s reason:
        # a path resolving to nothing is a misconfigured app, and inventing an
        # empty registry beside the real one is how an editor ends up writing
        # into a file the fleet never reads.
        raise RegistryError(f"registre introuvable : {path}") from None
    except json.JSONDecodeError as exc:
        raise RegistryError(f"registre illisible : {exc}") from None
    if not isinstance(payload, dict) or not isinstance(payload.get("lines"), list):
        raise RegistryError("registre illisible : il manque la liste « lines ».")
    return payload


def dumps(payload: dict) -> str:
    """The canonical text of a registry payload.

    Byte-identical to the committed ``data/products.json`` when given its
    contents, so adding one line is a one-hunk diff the owner reads in a glance
    rather than a whole-file rewrite they have to take on trust.
    """
    lines = []
    for entry in payload.get("lines", []):
        written = {}
        for key in LINE_KEYS:
            if key in OPTIONAL_LINE_KEYS and entry.get(key) is None:
                continue
            value = entry.get(key)
            if key == "variants":
                value = [
                    {name: variant[name]
                     for name in VARIANT_KEYS if name in variant}
                    for variant in (value or [])
                ]
            elif key in ("aliases", "codes"):
                # Order preserved: sorting rewrites entries nobody touched, and
                # the order carries no meaning to defend. (Match length is what
                # resolves a nested alias, and that is computed at load time.)
                value = list(value or [])
            written[key] = value
        lines.append(written)
    lines.sort(key=lambda entry: (str(entry["game"]), str(entry["id"])))
    body = {"version": payload.get("version", 1), "lines": lines}
    return json.dumps(body, indent=2, ensure_ascii=False) + "\n"


def save(path, payload: dict) -> None:
    """Write ``payload`` over ``path``, atomically — and only if it loads.

    The recompile is the half :mod:`web.sets_editor` does not need: a set
    registry that fails to build costs the site its pretty names, while a
    product registry that fails to build makes ``runner`` record every product
    with no ``product_key`` and un-groups the lot. So the payload is proved
    loadable *before* it replaces a file that works.
    """
    path = Path(path)
    text = dumps(payload)

    check = tempfile.NamedTemporaryFile(
        "w", encoding="utf-8", dir=str(path.parent),
        prefix=path.name + ".check.", suffix=".tmp", delete=False,
    )
    try:
        with check:
            check.write(text)
        try:
            products.load_registry(check.name)
        except products.RegistryError as exc:
            raise RegistryError(f"registre invalide, rien n'a été écrit : {exc}") from None
    finally:
        try:
            os.unlink(check.name)
        except OSError:
            pass

    handle = tempfile.NamedTemporaryFile(
        "w", encoding="utf-8", dir=str(path.parent),
        prefix=path.name + ".", suffix=".tmp", delete=False,
    )
    try:
        with handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        # Keep the mode the file already had — see web/sets_editor.py:save.
        try:
            os.chmod(handle.name, stat.S_IMODE(os.stat(path).st_mode))
        except FileNotFoundError:
            os.chmod(handle.name, 0o644)
        os.replace(handle.name, path)
    except Exception:
        try:
            os.unlink(handle.name)
        except OSError:
            pass
        raise


# --- validation ---------------------------------------------------------------


def _clean_game(value) -> str:
    game = str(value or "").strip().lower()
    if game not in GAMES:
        raise RegistryError(f"jeu inconnu : {value!r}")
    return game


def clean_id(value) -> str:
    """A line id: upper-case, dash-separated, no ``#``.

    ``#`` is the ``product_key`` separator, so an id containing one would build
    a key that reads back as a different line and a variant that does not exist.
    """
    text = str(value or "").strip().upper().replace(" ", "-")
    if not text:
        raise RegistryError("identifiant manquant.")
    if len(text) > 48 or not _ID_RE.match(text):
        raise RegistryError(
            f"identifiant invalide : {value!r} — lettres, chiffres et tirets, "
            "sans « # »."
        )
    return text


def clean_variant_id(value) -> str:
    text = str(value or "").strip().lower().replace(" ", "-")
    if not text:
        raise RegistryError("identifiant de variante manquant.")
    if len(text) > 48 or not _VARIANT_ID_RE.match(text):
        raise RegistryError(f"identifiant de variante invalide : {value!r}")
    return text


def clean_alias(value) -> str:
    """One alias, normalised the way the matcher will read it.

    Stored pre-normalised, exactly as ``data/sets.json`` stores set names, so
    the file holds the form the index keys on rather than a prettier one that
    would silently never match.
    """
    text = normalize(str(value or "").strip())
    if not text:
        raise RegistryError("alias vide.")
    if not classify._alias_is_safe(text):
        raise RegistryError(
            f"« {value} » est trop court pour être un alias sûr : "
            "il faut au moins deux mots ou huit caractères."
        )
    return text


def _clean_requirement(value, *, field: str) -> str:
    text = str(value or "none").strip().lower()
    if text not in REQUIREMENTS:
        raise RegistryError(
            f"{field} doit valoir {' ou '.join(REQUIREMENTS)}, pas {value!r}"
        )
    return text


def clean_type(value):
    """A declared product type, or ``None`` for "this line has no single type"."""
    text = str(value or "").strip().lower()
    if not text:
        return None
    if text not in {kind.value for kind in classify.ProductType}:
        raise RegistryError(f"type de produit inconnu : {value!r}")
    return text


def clean_code(value) -> str:
    text = str(value or "").strip().upper()
    if not _CODE_RE.match(text):
        raise RegistryError(f"préfixe de code invalide : {value!r}")
    return text


def find(payload: dict, line_id: str):
    """The entry with this id, or ``None``. Ids are global, not per game."""
    for entry in payload.get("lines", []):
        if str(entry.get("id")) == line_id:
            return entry
    return None


def _alias_tokens(alias) -> tuple[str, ...]:
    r"""The word sequence an alias compiles to — what a *collision* really is.

    Compared on tokens rather than on the normalised string because that is what
    :func:`scraper.classify._alias_pattern` keys on: it splits on
    ``[^a-z0-9]+`` and rejoins with ``\W*``, so ``"illustration-box"`` and
    ``"illustration box"`` compile to the **identical** regex. A string
    comparison sees two different aliases and lets the second one in; the
    matcher then has two lines answering to one pattern and resolves it by span,
    which means it silently answers with whichever it happened to try first.

    Verified before this fix: adding ``illustration-box`` as a new line was
    accepted, and every "Illustration Box Vol.7" listing in the catalogue
    re-keyed onto it — volume dropped, twenty shops' price board gone.
    """
    return tuple(t for t in re.split(r"[^a-z0-9]+", normalize(str(alias))) if t)


def alias_owner(payload: dict, game: str, alias: str):
    """What already answers to this alias in this game — line *or* variant.

    Returns ``(entry, variant_or_None)``, or ``None``.

    Both halves are searched because :func:`scraper.products.load_registry`
    compiles line aliases into one per-game table and variant aliases into a
    per-line one, and a phrase claimed on both sides is resolved by *span
    overlap* rather than by ownership — so the collision does not raise, it just
    quietly answers with whichever matched. That is the failure this refuses.
    """
    wanted = _alias_tokens(alias)
    for entry in payload.get("lines", []):
        if entry.get("game") != game:
            continue
        for existing in entry.get("aliases", ()):
            if _alias_tokens(existing) == wanted:
                return entry, None
        for variant in entry.get("variants", ()):
            for existing in variant.get("aliases", ()):
                if _alias_tokens(existing) == wanted:
                    return entry, variant
    return None


def _refuse_taken(payload, game, alias, *, entry=None):
    owner = alias_owner(payload, game, alias)
    if owner is None:
        return
    other, variant = owner
    where = f"{other['id']}/{variant['id']}" if variant else str(other["id"])
    if entry is not None and other is entry and variant is None:
        raise RegistryError(f"{entry['id']} porte déjà l'alias « {alias} ».")
    raise RegistryError(
        f"« {alias} » est déjà revendiqué par {where} : "
        "un alias qui désigne deux produits les fusionnerait."
    )


# --- the three edits ----------------------------------------------------------


def add_line(payload: dict, *, game, line_id, display_name, alias, aliases="",
             ordinal="none", bare_ordinal=False, codes="", type=None) -> dict:
    """Add a new product line. Returns the entry it created.

    ``alias`` is the one that pays and is required: a line with an id and no
    alias matches nothing at all, which the loader also refuses — better to say
    so on the form than to write a file that will not load.
    """
    game = _clean_game(game)
    line_id = clean_id(line_id)
    if find(payload, line_id) is not None:
        raise RegistryError(f"{line_id} existe déjà.")

    wanted = [clean_alias(alias)]
    for extra in str(aliases or "").split(","):
        if extra.strip():
            wanted.append(clean_alias(extra))
    # Deduplicate before the collision check, so "a, a" reads as one alias
    # rather than as a line colliding with itself.
    seen, cleaned = set(), []
    for item in wanted:
        key = _alias_tokens(item)
        if key not in seen:
            seen.add(key)
            cleaned.append(item)
    for item in cleaned:
        _refuse_taken(payload, game, item)

    entry = {
        "game": game,
        "id": line_id,
        "display_name": str(display_name or "").strip() or line_id,
        "aliases": cleaned,
        "codes": [clean_code(c) for c in str(codes or "").split(",") if c.strip()],
        "ordinal": _clean_requirement(ordinal, field="ordinal"),
        "bare_ordinal": bool(bare_ordinal),
        # A new line has no variants, so it cannot require one: the loader
        # refuses ``variant="required"`` with none declared, and offering the
        # choice on a creation form would only be a way to write a file that
        # will not load.
        "variant": "none",
        "variants": [],
    }
    declared = clean_type(type)
    if declared is not None:
        entry["type"] = declared
    payload.setdefault("lines", []).append(entry)
    return entry


def add_alias(payload: dict, *, line_id, alias) -> dict:
    """Teach an existing line another spelling."""
    line_id = clean_id(line_id)
    entry = find(payload, line_id)
    if entry is None:
        raise RegistryError(f"{line_id} n'existe pas.")
    alias = clean_alias(alias)
    _refuse_taken(payload, str(entry["game"]), alias, entry=entry)
    entry.setdefault("aliases", []).append(alias)
    return entry


def add_variant(payload: dict, *, line_id, variant_id, display_name, alias,
                ordinal="none") -> dict:
    """Add a variant to an existing line — the Premium Card Collection shape.

    Declaring the first variant flips the line's own ``variant`` to
    ``"required"``: a line that has variants and does not require one answers
    with the bare line for any title naming none, which is the same
    one-SKU-two-groups split ``"optional"`` ordinals caused.
    """
    line_id = clean_id(line_id)
    entry = find(payload, line_id)
    if entry is None:
        raise RegistryError(f"{line_id} n'existe pas.")
    variant_id = clean_variant_id(variant_id)
    if any(str(v.get("id")) == variant_id for v in entry.get("variants", ())):
        raise RegistryError(f"{line_id} a déjà une variante « {variant_id} ».")
    alias = clean_alias(alias)
    _refuse_taken(payload, str(entry["game"]), alias)
    entry.setdefault("variants", []).append({
        "id": variant_id,
        "display_name": str(display_name or "").strip() or variant_id,
        "aliases": [alias],
        "ordinal": _clean_requirement(ordinal, field="ordinal"),
    })
    entry["variant"] = "required"
    return entry


#: The edits the screen offers, mapped to the function that performs them. A
#: whitelist, because the action arrives in a form field.
ACTIONS = {
    "ligne": add_line,
    "alias": add_alias,
    "variante": add_variant,
}


def apply(path, action: str, fields: dict) -> dict:
    """Read, edit, write — the whole mutation, in one place.

    Same shape and same reasoning as :func:`web.sets_editor.apply`: nothing but
    this screen writes ``data/products.json``, so the only concurrency to
    survive is a reader mid-parse, which :func:`save`'s atomic replace handles.
    """
    if action not in ACTIONS:
        raise RegistryError(f"action inconnue : {action!r}")
    payload = load(path)
    entry = ACTIONS[action](payload, **fields)
    save(path, payload)
    logger.info("registre des lignes: %s %s/%s", action, entry["game"], entry["id"])
    return entry


#: The longest id :func:`clean_id` will accept. Repeated here because
#: :func:`suggest_id` has to stay *under* it rather than discover it by raising.
_ID_MAX = 48


def suggest_id(game: str, alias: str) -> str:
    """A line id proposed from a candidate phrase — ``"tin pack set"`` →
    ``"OP-TIN-PACK-SET"``.

    A default for the form, never a decision: the human sees it in an editable
    box, because the id is what every ``product_key`` carries for ever and the
    machine has no idea whether this line is going to need distinguishing from
    the next one.

    **This function may not raise.** It is a Jinja global called once per card
    while the discovery board renders, so an exception here is not a bad
    suggestion in one box — it is a 500 on the whole page, and on the page after
    it, for every reader, until someone edits the catalogue. That is not
    hypothetical: of 406 live candidates, "coffret pokemon collection speciale
    dracaufeu" proposes a 54-character id and took page 13 of the board down.
    So words are dropped from the end until the id fits, and a phrase that
    cannot produce one at all falls back to the bare game prefix.
    """
    prefix = "OP" if game == "one_piece" else "PKM"
    words = [w for w in re.findall(r"[a-z0-9]+", normalize(alias)) if w][:5]
    while words:
        candidate = "-".join([prefix, *words])
        if len(candidate) <= _ID_MAX:
            try:
                return clean_id(candidate)
            except RegistryError:
                pass
        words.pop()
    return prefix
