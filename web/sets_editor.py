"""Editing ``data/sets.json`` from the browser, and re-deriving what it changes.

The registry is the highest-leverage file in the project and the only one a
human is expected to edit by hand: **5,415 of 11,256 live listings carry no set
code**, and the majority of them are one missing registry entry away from being
grouped, priced against 54 other shops and comparable. Phase 5's review queue
fixes those one row at a time; one entry here fixes them by the hundred.

Which is exactly why the write is fussy. Four rules, and each one is a real way
the registry can be broken from a form:

**The file is git-tracked reference data, not application state.** It is
committed by hand, reviewed in a diff, and shared with the scraper fleet. So the
serialiser is *canonical and stable* — fixed key order, sets ordered by
``(game, code)``, ``indent=2``, ``ensure_ascii=False``, one trailing newline —
and :func:`dumps` over the committed file reproduces it **byte for byte**
(``tests/test_insights.py::test_the_serialiser_round_trips_the_committed_file``).
Adding one set must produce a one-hunk diff, not a 108-entry reformat. Note what
is *not* sorted: the alias lists inside an entry keep their order, because
sorting them would rewrite 40-odd entries the first time anyone saves.

**The write is atomic.** A temp file in the same directory, ``fsync``, then
``os.replace``. The scraper fleet reads this file at the start of every run
(``runner.run`` → :func:`scraper.classify.load_registry`, every five minutes),
and a partially-written JSON there is a crashed run across all 55 sites. There
is no lock and none is needed: ``os.replace`` is atomic within a filesystem, so
a concurrent reader sees the old file or the new one and never a half of either.

**Validation is the classifier's, not a second opinion.** A code must survive
:func:`scraper.classify._normalise_registry_code` unchanged — otherwise the
index is keyed under a spelling nothing in the file says — and a name alias must
pass :func:`scraper.classify._alias_is_safe`, which is what refuses "151". Both
are imported rather than restated; a validator that re-derived these rules would
accept entries the classifier then ignores, which is the worst of both.

**A registry edit is inert until the rows are re-derived.** ``record_run``
re-classifies a listing only when its title moved or ``CLASSIFIER_VERSION`` is
stale, so a new set reaches the 11k rows already recorded through
:func:`scraper.history.reclassify` + :func:`~scraper.history.remap` — which is
what the "Reclassifier maintenant" button runs, in the background: see
:class:`Reclassification`.
"""

from __future__ import annotations

import json
import logging
import os
import stat
import tempfile
import threading
import time
from pathlib import Path

from scraper import classify, history, models, products

logger = logging.getLogger(__name__)

#: The games a set may belong to. Derived from :data:`scraper.models.Game` and
#: filtered through :func:`scraper.classify._game_key`, which is the function
#: that actually decides whether a title's game can reach the set index at all —
#: ``Game.OTHER`` never can, so a set filed under it would be unreachable data.
GAMES = tuple(
    game.value for game in models.Game if classify._game_key(game) is not None
)

#: The languages a set *name* may be filed under. The same vocabulary the
#: override form offers (:data:`scraper.history.LANGUAGES`), so a curator cannot
#: type a language into one screen that the other refuses.
LANGUAGES = history.LANGUAGES

#: Every key of a registry entry, in the order they are written. Fixed rather
#: than derived from the entry being saved: a dict built from a form has
#: whatever order the form had, and the git diff would move every line.
ENTRY_KEYS = ("game", "code", "code_aliases", "regional_codes", "region", "names", "year")

#: Keys written only when the entry carries them. ``region`` ("this set is
#: printed only in that language family", read by
#: :func:`scraper.classify.load_registry`) exists on a minority of entries, and
#: writing ``"region": null`` into the other hundred-odd would turn every set
#: added from the browser into a whole-file diff.
OPTIONAL_KEYS = frozenset({"region"})

#: A plausible release year. Not a hard fact about the games, just a guard
#: against a typo landing "2062" in a file nobody re-reads.
YEAR_MIN, YEAR_MAX = 1996, 2100


class RegistryError(ValueError):
    """A refused edit. Carries the French sentence the screen shows."""


# --- reading and writing the file --------------------------------------------


def load(path) -> dict:
    """The raw payload, as JSON. Distinct from :func:`classify.load_registry`.

    That one builds the compiled matcher the classifier uses and throws the file
    away; this one keeps the file, because an editor has to give back what it
    was given.
    """
    path = Path(path)
    try:
        with open(path, encoding="utf-8") as handle:
            payload = json.load(handle)
    except FileNotFoundError:
        # Deliberately not "start a fresh one". ``data/sets.json`` is committed
        # reference data that is always there; a path that resolves to nothing
        # is a misconfigured app, and inventing an empty registry beside the
        # real one is how the editor ends up writing into a file the fleet never
        # reads — the same argument :func:`web.db.connect_write` makes about not
        # creating a database.
        raise RegistryError(f"registre introuvable : {path}") from None
    except json.JSONDecodeError as exc:
        raise RegistryError(f"registre illisible : {exc}") from None
    if not isinstance(payload, dict) or not isinstance(payload.get("sets"), list):
        raise RegistryError("registre illisible : il manque la liste « sets ».")
    return payload


def dumps(payload: dict) -> str:
    """The canonical text of a registry payload.

    Byte-identical to the committed ``data/sets.json`` when given its contents,
    which is the property the whole "the owner commits this by hand" workflow
    rests on.
    """
    entries = []
    for entry in payload.get("sets", []):
        written = {}
        for key in ENTRY_KEYS:
            value = entry.get(key)
            if key in OPTIONAL_KEYS and not value:
                continue
            if key in ("regional_codes", "names"):
                value = {
                    name: list(values)
                    for name, values in sorted((value or {}).items())
                }
            elif key == "code_aliases":
                # Order preserved on purpose: sorting rewrites entries nobody
                # touched, and the order carries no meaning to defend.
                value = list(value or [])
            written[key] = value
        entries.append(written)
    entries.sort(key=lambda entry: (str(entry["game"]), str(entry["code"])))
    body = {"version": payload.get("version", 1), "sets": entries}
    return json.dumps(body, indent=2, ensure_ascii=False) + "\n"


def save(path, payload: dict) -> None:
    """Write ``payload`` over ``path``, atomically.

    The temp file is created **in the same directory** — ``os.replace`` is only
    atomic within one filesystem, and ``/tmp`` is routinely a different one — and
    is ``fsync``'d before the rename so a power cut cannot leave a valid-looking
    empty file where the registry was.
    """
    path = Path(path)
    text = dumps(payload)
    handle = tempfile.NamedTemporaryFile(
        "w", encoding="utf-8", dir=str(path.parent),
        prefix=path.name + ".", suffix=".tmp", delete=False,
    )
    try:
        with handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        # ``NamedTemporaryFile`` creates at 0600 and ``os.replace`` carries that
        # mode onto the destination — so an atomic write would quietly turn a
        # world-readable registry private. The fleet re-reads this file at the
        # start of every run, and anything not running as the web app's own user
        # (a differently-owned cron, a backup job) would start failing on a run
        # that used to work, with nothing on the page saying so. Keep the mode
        # the file already had; fall back to the usual 0644 for a new one.
        try:
            os.chmod(handle.name, stat.S_IMODE(os.stat(path).st_mode))
        except FileNotFoundError:
            os.chmod(handle.name, 0o644)
        os.replace(handle.name, path)
    except Exception:
        # A failed write leaves the old file untouched *and* no debris.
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


def clean_code(value) -> str:
    """A set code, in the exact spelling the index will key it under.

    :func:`scraper.classify._normalise_registry_code` is what builds that key
    (``me5`` → ``ME05``), so the test is that the code *is already* its own
    normalised form. Refusing "ME5" rather than silently storing "ME05" is the
    point: the file is read by humans, and a code that does not say what it means
    is how "I added it and nothing happened" starts.
    """
    text = str(value or "").strip().upper()
    if not text:
        raise RegistryError("le code de l'extension est obligatoire.")
    # Two separate questions, and checking only the second is how "ZZZZZZ" got
    # in. ``_normalise_registry_code`` returns ``code.upper()`` *unchanged* when
    # the token is not a code at all, so the round-trip below is vacuously true
    # for anything that is not a near-miss: "EV0O5" (letter O for zero), "ME06."
    # and "HELLO WORLD" all passed it. First ask whether the matcher could ever
    # produce this token — ``extract_set`` only ever looks up spellings that
    # ``_CODE_TOKEN_RE`` matched, so one that does not is an entry nothing can
    # reach: the exact "I added it and nothing happened" this validator exists
    # to prevent.
    if classify._CODE_TOKEN_RE.fullmatch(classify.normalize(text)) is None:
        raise RegistryError(
            f"{text} n'a pas la forme d'un code d'extension "
            "(lettres puis chiffres, comme ME05, EV10.5 ou OP16)."
        )
    normalised = classify._normalise_registry_code(text)
    if normalised != text:
        raise RegistryError(
            f"code non canonique : {text} s'indexe sous {normalised}. "
            f"Écrivez {normalised}."
        )
    return text


def clean_name(value) -> str:
    """A set *name* alias, checked against the rule the matcher applies.

    :func:`scraper.classify._alias_is_safe` refuses anything under two words and
    eight characters, which is what keeps "151" — the real name of EV03.5 — from
    matching every card number in the catalogue. A form that accepted it would
    write an entry the classifier then throws away at load time, silently.
    """
    text = " ".join(str(value or "").split())
    if not text:
        raise RegistryError("le nom est vide.")
    if not classify._alias_is_safe(text):
        raise RegistryError(
            f"nom trop court pour être un indice fiable : {text!r}. "
            "Il faut au moins deux mots ou huit caractères — « 151 » se confond "
            "avec un numéro de carte."
        )
    # Stored **normalised**, because that is what every other name in the file
    # already is and what ``_alias_pattern`` is handed at load time. Writing
    # "Évolution Céleste" beside "evolution celeste" compiles to the identical
    # pattern and reads, in a diff, as a second set name that is not one.
    return classify.normalize(text)


def _clean_year(value) -> int:
    try:
        year = int(str(value or "").strip())
    except ValueError:
        raise RegistryError(f"année invalide : {value!r}") from None
    if not YEAR_MIN <= year <= YEAR_MAX:
        raise RegistryError(f"année hors limites : {year}")
    return year


def _clean_language(value) -> str:
    language = str(value or "").strip().lower()
    if language not in LANGUAGES:
        raise RegistryError(f"langue inconnue : {value!r}")
    return language


def find(payload: dict, game: str, code: str):
    """The entry for ``(game, code)``, or ``None``. Exact match on the code."""
    for entry in payload.get("sets", []):
        if entry.get("game") == game and entry.get("code") == code:
            return entry
    return None


def _spellings(entry) -> list[str]:
    """Every code this entry answers to, as index keys."""
    codes = [entry.get("code"), *(entry.get("code_aliases") or [])]
    for family in (entry.get("regional_codes") or {}).values():
        codes.extend(family)
    return [classify._normalise_registry_code(str(code)) for code in codes if code]


def _owner_of(payload: dict, game: str, key: str):
    """Which entry already claims the index key ``key``, if any.

    ``load_registry`` resolves a collision with ``setdefault`` — first writer
    wins — and its comment says why that is not a feature: a code listed under
    two sets is a registry bug, and letting the later one lose *silently* hides
    it. So the editor refuses the collision at the door instead of adding a
    line that will never fire.
    """
    for entry in payload.get("sets", []):
        if entry.get("game") != game:
            continue
        if key in _spellings(entry):
            return entry
    return None


# --- the three edits ----------------------------------------------------------


def add_set(payload: dict, *, game, code, year, name="", language="fr",
            aliases="") -> dict:
    """Add a new set. Returns the entry it created.

    ``name`` is optional but is the half that pays: a code alone attributes the
    titles that print the code, and **half the catalogue prints no code at all**
    (5,884 of 11,236 titles), so those are reached by the name and only by it.
    """
    game = _clean_game(game)
    code = clean_code(code)
    year = _clean_year(year)
    if find(payload, game, code) is not None:
        raise RegistryError(f"{code} existe déjà pour ce jeu.")
    owner = _owner_of(payload, game, classify._normalise_registry_code(code))
    if owner is not None:
        raise RegistryError(
            f"{code} est déjà revendiqué par {owner['code']} "
            "(alias de code). Retirez-le de là d'abord."
        )
    entry = {
        "game": game, "code": code, "code_aliases": [],
        "regional_codes": {}, "names": {}, "year": year,
    }
    payload.setdefault("sets", []).append(entry)
    if name.strip():
        add_name(payload, game=game, code=code, language=language, name=name)
    for alias in [part for part in str(aliases or "").split(",") if part.strip()]:
        add_code_alias(payload, game=game, code=code, alias=alias)
    return entry


def add_code_alias(payload: dict, *, game, code, alias) -> dict:
    """Teach an existing set another code spelling (``SV10`` for ``EV10``).

    The collision check is the whole value of doing this from a form: the JP
    ``SV*`` → ``EV*`` aliases attribute 394 live rows, and the one that must
    never be added is an alias naming *two* sets — ``SV11`` covers both Black
    Bolt and White Flare, and adding it would merge 205 rows across 14 groups.
    This cannot detect *that* (nothing in the file says so), but it does refuse
    the mechanical half: a spelling another entry already answers to.
    """
    game = _clean_game(game)
    code = clean_code(code)
    alias = clean_code(alias)
    entry = find(payload, game, code)
    if entry is None:
        raise RegistryError(f"{code} n'existe pas pour ce jeu.")
    key = classify._normalise_registry_code(alias)
    owner = _owner_of(payload, game, key)
    if owner is not None:
        if owner is entry:
            raise RegistryError(f"{alias} est déjà un code de {code}.")
        raise RegistryError(
            f"{alias} est déjà revendiqué par {owner['code']} : "
            "un alias qui désigne deux extensions les fusionnerait."
        )
    entry.setdefault("code_aliases", []).append(alias)
    return entry


def _name_owner_of(payload: dict, game: str, name: str):
    """The entry that already answers to this set *name*, in any language.

    Game-scoped and language-blind, matching how ``classify.load_registry``
    builds the alias table; compared on :func:`scraper.filters.normalize` rather
    than ``.lower()`` because that is the form the matcher keys on — ".lower()"
    catches "Ciel Écarlate" against "ciel écarlate" but not against the
    accent-stripped "ciel ecarlate" the file actually stores.
    """
    wanted = classify.normalize(name)
    for entry in payload.get("sets", []):
        if entry.get("game") != game:
            continue
        for names in entry.get("names", {}).values():
            for existing in names:
                if classify.normalize(str(existing)) == wanted:
                    return entry
    return None


def add_name(payload: dict, *, game, code, language, name) -> dict:
    """Teach an existing set one of its names, in one language."""
    game = _clean_game(game)
    code = clean_code(code)
    language = _clean_language(language)
    name = clean_name(name)
    entry = find(payload, game, code)
    if entry is None:
        raise RegistryError(f"{code} n'existe pas pour ce jeu.")
    # The collision check ``add_code_alias`` has, for the other half of the
    # index — and the reason it cannot be scoped to this language. Names are
    # compiled **per game, flattened across every language**
    # (``classify.load_registry``), so "clash des rebelles" filed under EB01 in
    # any language collides with the same name under EB02. Worse, it does so
    # invisibly: both aliases compile to the identical pattern and match the
    # *same span*, so ``extract_set``'s two-set guard — which fires on
    # *disjoint* matches — never sees a conflict and simply returns whichever
    # entry sorted first. One form post plus "Reclassifier maintenant" then
    # moves every name-attributed listing of a real set into the wrong group,
    # with no error and nothing in the log.
    owner = _name_owner_of(payload, game, name)
    if owner is not None:
        if owner is entry:
            raise RegistryError(f"{code} porte déjà ce nom.")
        raise RegistryError(
            f"« {name} » est déjà un nom de {owner['code']} : "
            "un nom qui désigne deux extensions volerait ses annonces."
        )
    entry.setdefault("names", {}).setdefault(language, []).append(name)
    return entry


#: The edits the screen offers, mapped to the function that performs them. A
#: whitelist, because the action arrives in a form field.
ACTIONS = {
    "set": add_set,
    "code": add_code_alias,
    "nom": add_name,
}


def apply(path, action: str, fields: dict) -> dict:
    """Read, edit, write — the whole mutation, in one place.

    Read-modify-write of a file the fleet also reads, and deliberately *not* a
    read-modify-write of one it also **writes**: nothing but this screen ever
    changes ``data/sets.json``, so the only concurrency to survive is a reader
    mid-parse, which :func:`save`'s atomic replace already handles.

    The edit is applied to the parsed payload and validated *before* anything
    touches the disk, so a refused edit leaves the file exactly as it was — the
    same contract the override writes have.
    """
    if action not in ACTIONS:
        raise RegistryError(f"action inconnue : {action!r}")
    payload = load(path)
    entry = ACTIONS[action](payload, **fields)
    save(path, payload)
    logger.info("registre des sets: %s %s/%s", action, entry["game"], entry["code"])
    return entry


# --- re-deriving the catalogue after an edit ----------------------------------


class Reclassification:
    """The "Reclassifier maintenant" job: 11k rows, off the request thread.

    Two problems, one answer. It takes **1.7 s** on the live catalogue (measured;
    ``reclassify`` 1.66 s + ``remap`` 0.06 s), which is not a thing to hold a
    browser on, and it grows with the catalogue. And cron writes this same
    database every five minutes from eight worker threads, so it must not be a
    long transaction.

    So: a daemon thread with its **own** read-write connection (SQLite handles
    are not shareable across threads), and *single-flight* — a second click
    while one is running is refused, not queued. Queuing would let a curator
    stack ten runs of an idempotent job; the second one has nothing to do by
    construction.

    The collision with cron is already handled *below* this class, and that is
    why the job can be this simple: :func:`scraper.history.reclassify` and
    :func:`~scraper.history.remap` commit in batches of 500 rows, each batch its
    own short ``BEGIN IMMEDIATE``. With WAL and a 5 s ``busy_timeout``, a scrape
    landing mid-job waits milliseconds for one batch, never for the job. Nothing
    here holds a transaction open across the 1.7 s.

    Status lives in memory and dies with the process, like the job itself. It is
    a progress note for the person who just clicked the button, not a record.
    """

    def __init__(self):
        self._lock = threading.Lock()
        self._thread = None
        self._running = False
        self._again = False
        self.etat = "jamais"
        self.message = ""
        self.demarre = None
        self.duree = None

    @property
    def en_cours(self) -> bool:
        """Whether a run owns this job right now.

        A flag the worker sets and clears **under the lock**, not
        ``thread.is_alive()``. The thread stays alive for a window after
        :meth:`_run` returns — it still has to unwind and release its tstate
        lock — and a ``start(rerun_if_busy=True)`` landing in that window would
        set ``_again`` on a thread that will never look at it again, dropping
        the seeded line's re-derivation while the page said it was launched.
        The flag closes that window because the same lock that clears it is the
        one ``start`` must hold to read it.
        """
        with self._lock:
            return self._running

    def join(self, timeout: float = 30.0) -> bool:
        """Wait for the in-flight run, if any. For tests and for shutdown.

        Not used by any route — a request must never wait on this — but a test
        that starts a job against a ``tmp_path`` database has to know when it is
        safe to read the result, and a daemon thread outliving its database file
        is how a suite gets flaky on someone else's machine.
        """
        thread = self._thread
        if thread is None:
            return True
        thread.join(timeout)
        return not thread.is_alive()

    def start(self, open_conn, registry_path, products_path=None, *,
              rerun_if_busy: bool = False) -> bool:
        """Kick off a run. ``False`` when one is already in flight.

        ``rerun_if_busy`` is for the caller that just **changed a registry
        file**, and it is the one case the single-flight refusal gets wrong.
        Refusing assumes the in-flight run will do the work anyway, which holds
        for a button clicked twice over an unchanged file — the job is
        idempotent and the second has nothing to do. It does not hold here:
        :meth:`_run` reads ``data/products.json`` when it *starts*, so a line
        seeded a moment later is missing from the index that run is using, and
        a plain refusal would drop that line's re-derivation on the floor with
        the page reporting success. With this set, the request is remembered and
        one more pass runs when the current one finishes. Still not a queue —
        the flag coalesces any number of requests into a single extra pass.

        ``open_conn`` is a *callable*, not a connection: the connection has to be
        created on the thread that uses it.

        ``products_path`` is ``data/products.json``, and a run **refuses** to
        start without it: :func:`scraper.history.reclassify` derives
        ``product_key`` from that file, so running with no registry does not
        leave the column alone — it rewrites every one of them to NULL, and the
        ``remap`` on the next line then empties every line group. That is the
        exact opposite of what this button is pressed to do. The refusal is
        reported through ``etat``/``message`` like any other failure, because an
        app configured without the setting must say so on the page rather than
        succeed at un-grouping the catalogue.
        """
        with self._lock:
            # ``self._running``, never ``self.en_cours`` — the property takes
            # this same non-reentrant lock, and reading it here would deadlock.
            if self._running:
                self._again = self._again or rerun_if_busy
                return False
            self._running = True
            # Cleared on the way in as well as on the way out: a request that
            # arrived while the *previous* run was unwinding would otherwise
            # leave the flag set and buy this run a spurious second pass.
            self._again = False
            self.etat = "en cours"
            self.message = "Reclassement en cours…"
            self.demarre = time.time()
            self.duree = None
            self._thread = threading.Thread(
                target=self._run, args=(open_conn, registry_path, products_path),
                name="reclassify", daemon=True,
            )
            self._thread.start()
            return True

    def _run(self, open_conn, registry_path, products_path=None):
        # One pass, then one more if a registry changed while this was running
        # (see ``rerun_if_busy``). A loop rather than a fresh thread so
        # ``en_cours`` stays true across the whole thing: a caller must never
        # see an idle job between two passes it is waiting on. A failed pass
        # stops here — the message reports it, and spinning on a broken
        # registry would only rewrite it into the log every 1.7 s.
        try:
            while True:
                ok = self._pass(open_conn, registry_path, products_path)
                with self._lock:
                    if not ok or not self._again:
                        # Ownership is released *here*, under the lock, and not
                        # by the thread eventually dying: that is what lets a
                        # ``start`` racing this moment either win the job or be
                        # remembered, and never neither.
                        self._running = False
                        self._again = False
                        return
                    self._again = False
                    self.etat = "en cours"
                    self.message = "Reclassement en cours…"
                    self.demarre = time.time()
                    self.duree = None
        except BaseException:
            # _pass catches everything it can report; anything reaching here is
            # the thread dying, and it must not leave the job marked busy for
            # the life of the process.
            with self._lock:
                self._running = False
                self._again = False
            raise

    def _pass(self, open_conn, registry_path, products_path=None) -> bool:
        started = time.time()
        try:
            if not products_path:
                raise ValueError(
                    "registre des lignes de produits non configuré "
                    "(config.PRODUCTS_REGISTRY_PATH) : reclasser sans lui "
                    "effacerait toutes les clés produit et dégrouperait les "
                    "produits identifiés par ligne."
                )
            index = classify.load_registry(registry_path)
            lines = products.load_registry(products_path)
            conn = open_conn()
            try:
                seen, updated = history.reclassify(conn, index, lines=lines)
                _, grouped, changed = history.remap(conn, lines=lines)
            finally:
                conn.close()
        except Exception as exc:  # noqa: BLE001 - reported, never raised at a thread
            logger.exception("reclassement échoué")
            self.etat = "échec"
            self.message = f"Échec : {exc}"
            self.duree = time.time() - started
            return False
        self.duree = time.time() - started
        self.etat = "terminé"
        self.message = (
            f"{seen} annonces relues, {updated} reclassées, "
            f"{changed} regroupées autrement ({grouped} groupées en tout) "
            f"en {self.duree:.1f} s."
        )
        logger.info("reclassement terminé: %s", self.message)
        return True
