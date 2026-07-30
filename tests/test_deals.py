import config
from scraper.deals import (
    DealInfo,
    deal_info,
    format_price,
    is_implausible_deal,
    pack_count,
    parse_price,
)
from scraper.events import Event, EventType
from scraper.models import Game, Product
from scraper.notify.discord import DEAL_COLOR, DiscordNotifier

DEFAULTS = config.DEAL_PACK_DEFAULTS
THRESHOLDS = config.GREAT_DEAL_THRESHOLD


def _p(**kw):
    base = dict(id="1", name="X", url="https://x/p", site="s")
    base.update(kw)
    return Product(**base)


# --- parse_price -----------------------------------------------------------

def test_parse_price_formats():
    assert parse_price("149,90 €") == (149.90, "EUR")
    assert parse_price("1 799,00 €") == (1799.0, "EUR")   # space thousands sep
    assert parse_price("179.99 €") == (179.99, "EUR")     # Shopify dot decimal
    assert parse_price("120.00 CHF") == (120.0, "CHF")
    assert parse_price("1.799,00 €") == (1799.0, "EUR")   # dot thousands sep
    assert parse_price("114.99 USD") == (114.99, "USD")   # US import stores
    assert parse_price("$114.99") == (114.99, "USD")


def test_parse_price_no_usable_value():
    assert parse_price(None) is None
    assert parse_price("") is None
    assert parse_price("0,00 €") is None
    assert parse_price("Prix Bientôt Disponible") is None


# --- pack_count ------------------------------------------------------------

def test_pack_count_explicit_number():
    assert pack_count(_p(name="Boîte de 24 boosters"), DEFAULTS) == (24, False)
    assert pack_count(_p(name="Boîte de 10 boosters Labubu"), DEFAULTS) == (10, False)


def test_pack_count_carton_multiplies_boxes_by_boosters():
    p = _p(name="CARTON de 12 Boîtes de 24 Boosters Set 1 2nde Edition - Naruto")
    assert pack_count(p, DEFAULTS) == (288, False)


def test_pack_count_word_tokens():
    assert pack_count(_p(name="Duopack Dracaufeu"), DEFAULTS) == (2, False)
    assert pack_count(_p(name="Heros Transcendants - Tri-Pack"), DEFAULTS) == (3, False)


def test_pack_count_single_recognised():
    # A literal "1 booster" is caught by the numeric rule (not a word token).
    assert pack_count(_p(name="1 Booster de 6 cartes Labubu"), DEFAULTS) == (1, False)


def test_pack_count_word_single_does_not_suppress_table():
    # "Single Strike" is a set name — the word must NOT force count 1 and skip
    # the display table (regression for the dropped "single" token).
    p = _p(name="Display Pokémon Single Strike Master FR", game=Game.POKEMON)
    assert pack_count(p, DEFAULTS) == (36, True)


def test_pack_count_does_not_multiply_unrelated_boxes():
    # Storage boxes mentioned after the boosters must not multiply the count.
    p = _p(name="Coffret 4 boosters + 2 boîtes de rangement", game=Game.POKEMON)
    assert pack_count(p, DEFAULTS) == (4, False)


def test_pack_count_ignores_set_codes():
    # Set codes are digits glued to a prefix ("OP09", "EB12", "SV03"). They are
    # not pack counts: reading them as one divides a single ~€5 booster's price
    # by the set number and fires a false great-deal flag.
    for name in ("ONE PIECE : OP09 BOOSTER",
                 "ONE PIECE : OP05 BOOSTER",
                 "Pokémon écarlate et violet SV03 booster",
                 "ONE PIECE - PRB02 booster",
                 "Starter Deck ST23 booster"):
        assert pack_count(_p(name=name), DEFAULTS) is None, name


def test_pack_count_ignores_set_code_adjacent_to_category():
    # The type often arrives via the appended `category`, which is what makes
    # "eb12" and "booster" adjacent in the matched text — the original trigger.
    p = _p(name="Pokemon booster Tempête Argentée EB12", category="Booster")
    assert pack_count(p, DEFAULTS) is None


def test_pack_count_multiplier_notation_still_counts():
    # A lone "x" multiplier is a real count and must survive the set-code guard
    # (several sites write it this way).
    assert pack_count(_p(name="Display x4boosters"), DEFAULTS) == (4, False)
    assert pack_count(_p(name="Lot x 30 Boosters"), DEFAULTS) == (30, False)
    assert pack_count(_p(name="Coffret x1 Booster"), DEFAULTS) == (1, False)


def test_pack_count_set_code_falls_through_to_table():
    # A display whose name carries a set code must still get its type default,
    # not the set number.
    p = _p(name="ONE PIECE : OP09 - DISPLAY", game=Game.ONE_PIECE)
    assert pack_count(p, DEFAULTS) == (24, True)


def test_pack_count_table_fallback_when_no_number():
    poke = _p(name="Display - Pokémon - Rivalités Destinées FR", game=Game.POKEMON)
    assert pack_count(poke, DEFAULTS) == (36, True)
    op = _p(name="Display One Piece OP-11", game=Game.ONE_PIECE)
    assert pack_count(op, DEFAULTS) == (24, True)
    etb = _p(name="ETB - ME05 Nuit Noire", game=Game.POKEMON)
    assert pack_count(etb, DEFAULTS) == (9, True)


def test_pack_count_tin_defaults():
    tin = _p(name="Pokémon - Mega Forces - Tin Mega Darkrai ex - EN", game=Game.POKEMON)
    assert pack_count(tin, DEFAULTS) == (4, True)
    # "mini tin" must win over "tin" (it appears first in the table), and the
    # win must survive any separator between "mini" and "tin" — otherwise the
    # bare "tin" rule would mis-count a mini tin as a 4-pack.
    for name in ("Pokémon - Poké Ball Mini Tin",
                 "Pokémon - Poké Ball Mini-Tin",
                 "Pokémon - Poké Ball Mini  Tin"):
        assert pack_count(_p(name=name, game=Game.POKEMON), DEFAULTS) == (2, True), name


def test_pack_count_tin_word_boundary_no_false_positive():
    # "tin" is a word boundary match, so set names that merely contain the
    # substring must not be counted as tins.
    assert pack_count(_p(name="Pokémon - Platinum Collection", game=Game.POKEMON),
                      DEFAULTS) is None
    assert pack_count(_p(name="Pokémon - Destined Rivals Promo", game=Game.POKEMON),
                      DEFAULTS) is None


def test_pack_count_none_when_untracked_or_unknown():
    # Numberless display for a non-tracked game -> no table rule matches.
    assert pack_count(_p(name="Display Lorcana", game=Game.OTHER), DEFAULTS) is None
    # A coffret with no number and no matching default rule.
    assert pack_count(_p(name="Coffret Premium Méga Amphinobi", game=Game.POKEMON),
                      DEFAULTS) is None


# --- deal_info -------------------------------------------------------------

def test_deal_info_great_deal_exact_count():
    p = _p(name="One Piece OP17 Display 24 boosters", game=Game.ONE_PIECE,
           price="138.00 €")
    info = deal_info(p, THRESHOLDS, DEFAULTS)
    assert info.pack_count == 24 and info.estimated is False
    assert round(info.price_per_pack, 2) == 5.75
    assert info.currency == "EUR" and info.is_great_deal is True


def test_deal_info_estimated_count_and_great_flag():
    p = _p(name="Display - Pokémon - Rivalités Destinées FR", game=Game.POKEMON,
           price="149,90 €")
    info = deal_info(p, THRESHOLDS, DEFAULTS)
    assert info.pack_count == 36 and info.estimated is True
    assert round(info.price_per_pack, 2) == 4.16 and info.is_great_deal is True


def test_deal_info_not_a_deal_above_threshold():
    p = _p(name="Display - Pokémon - Coûteux FR", game=Game.POKEMON, price="300,00 €")
    info = deal_info(p, THRESHOLDS, DEFAULTS)
    assert info.pack_count == 36 and info.is_great_deal is False


def test_deal_info_chf_uses_chf_threshold():
    p = _p(name="Boîte de 24 boosters", game=Game.ONE_PIECE, price="120.00 CHF")
    info = deal_info(p, THRESHOLDS, DEFAULTS)
    assert info.currency == "CHF" and info.price_per_pack == 5.0
    assert info.is_great_deal is True


FLOORS = config.GREAT_DEAL_MIN


def test_deal_info_floor_discards_implausible_per_booster():
    # A bundle mis-parsed as a 288-booster carton: 149,90 / 288 = 0,52 €/booster,
    # well below the 4,5 € floor -> not flagged, but the DealInfo (and its line)
    # is still returned so the miscalc stays visible.
    p = _p(name="12 boîtes de 24 boosters", game=Game.ONE_PIECE, price="149,90 €")
    info = deal_info(p, THRESHOLDS, DEFAULTS, FLOORS)
    assert info is not None and info.pack_count == 288
    assert round(info.price_per_pack, 2) == 0.52
    assert info.is_great_deal is False
    assert info.implausible is True


def test_deal_info_floor_keeps_plausible_deal():
    # 120 CHF / 24 = 5,00 €/booster: below threshold and above the floor -> great.
    p = _p(name="Boîte de 24 boosters", game=Game.ONE_PIECE, price="120.00 CHF")
    info = deal_info(p, THRESHOLDS, DEFAULTS, FLOORS)
    assert info.price_per_pack == 5.0 and info.is_great_deal is True
    assert info.implausible is False


def test_deal_info_floor_is_inclusive_lower_bound():
    # Exactly at the floor (3,00 €/booster) still counts as a great deal.
    p = _p(name="Boîte de 24 boosters", game=Game.ONE_PIECE, price="72,00 €")
    info = deal_info(p, THRESHOLDS, DEFAULTS, FLOORS)
    assert info.price_per_pack == 3.0 and info.is_great_deal is True


def test_deal_info_none_for_single_or_no_price():
    single = _p(name="1 Booster de 6 cartes", game=Game.POKEMON, price="5,00 €")
    assert deal_info(single, THRESHOLDS, DEFAULTS) is None            # count < 2
    no_price = _p(name="Boîte de 24 boosters", game=Game.ONE_PIECE, price=None)
    assert deal_info(no_price, THRESHOLDS, DEFAULTS) is None


# --- is_implausible_deal ---------------------------------------------------

def test_is_implausible_deal_reads_the_flag():
    # An implausibly-cheap "deal" (over-derived count) is kept out of the curated
    # channels; a genuine one and a product with no DealInfo are not.
    p = _p(name="12 boîtes de 24 boosters", game=Game.ONE_PIECE, price="149,90 €")
    p.raw["deal"] = deal_info(p, THRESHOLDS, DEFAULTS, config.GREAT_DEAL_MIN)
    assert is_implausible_deal(p) is True

    good = _p(name="Boîte de 24 boosters", game=Game.ONE_PIECE, price="120.00 CHF")
    good.raw["deal"] = deal_info(good, THRESHOLDS, DEFAULTS, config.GREAT_DEAL_MIN)
    assert is_implausible_deal(good) is False

    # No DealInfo attached (e.g. a single / non-pack product) -> nothing to judge.
    assert is_implausible_deal(_p(name="Sleeves Pokémon", price="9,90 €")) is False


# --- format_price ----------------------------------------------------------

def test_format_price():
    assert format_price(4.163, "EUR") == "4,16 €"
    assert format_price(5.0, "CHF") == "5.00 CHF"
    assert format_price(5.0, "USD") == "$5.00"


# --- discord rendering -----------------------------------------------------

def test_embed_shows_deal_field_and_marks_great_deal():
    p = _p(name="Display Pokémon Rivalités FR", game=Game.POKEMON,
           category="Pokémon", price="149,90 €", site="ludiworld")
    p.raw["deal"] = DealInfo(price_per_pack=4.163, currency="EUR", pack_count=36,
                             estimated=True, is_great_deal=True)
    embed = DiscordNotifier(None)._embed(Event(EventType.NEW, p))

    field = next(f for f in embed["fields"] if f["name"] == "💰 Prix / booster")
    assert field["value"] == "**4,16 €** / booster (≈ est.) 🔥 **BON PLAN**"
    assert embed["title"].startswith("🔥 ")
    assert embed["color"] == DEAL_COLOR


def test_embed_no_deal_field_when_absent():
    p = _p(name="Sleeves Pokémon", game=Game.POKEMON, price="9,90 €")
    embed = DiscordNotifier(None)._embed(Event(EventType.NEW, p))
    assert all(f["name"] != "💰 Prix / booster" for f in embed["fields"])
    assert not embed["title"].startswith("🔥")


# --- half displays ---------------------------------------------------------

def test_demi_display_counts_eighteen_not_thirty_six():
    """"Demi Display" precedes "display" in the defaults, so the specific wins.

    A half display's name also contains "display"; at 36 it would read as half
    its real per-booster price, which is what the great-deal flag is computed
    from.
    """
    p = _p(game=Game.POKEMON, name="Demi Display EB08 - Poing de Fusion [FR]")
    assert pack_count(p, DEFAULTS) == (18, True)


def test_demi_display_hyphenated_also_counts_eighteen():
    p = _p(game=Game.POKEMON, name="Demi-Display EB08")
    assert pack_count(p, DEFAULTS) == (18, True)


def test_english_half_display_counts_eighteen():
    """Kept in step with deal_alert's rule, which is type-keyed and so applies
    to both spellings and both games."""
    p = _p(game=Game.POKEMON, name="Half Display EB08")
    assert pack_count(p, DEFAULTS) == (18, True)


def test_one_piece_half_display_counts_twelve():
    p = _p(game=Game.ONE_PIECE, name="Demi Display OP09")
    assert pack_count(p, DEFAULTS) == (12, True)


def test_one_piece_full_display_still_counts_twenty_four():
    p = _p(game=Game.ONE_PIECE, name="Display OP09")
    assert pack_count(p, DEFAULTS) == (24, True)


def test_full_display_still_counts_thirty_six():
    p = _p(game=Game.POKEMON, name="Display EB12 - Tempête Argentée [FR]")
    assert pack_count(p, DEFAULTS) == (36, True)


def test_explicit_count_still_beats_the_demi_default():
    # An explicit number in the name outranks every default (precedence 1).
    p = _p(game=Game.POKEMON, name="Demi Display 18 Boosters EB08")
    assert pack_count(p, DEFAULTS) == (18, False)
