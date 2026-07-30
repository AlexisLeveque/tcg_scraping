import config
from scraper.deal_alert import is_deal_alert
from scraper.models import Availability, Game, Product

RULES = config.DEAL_ALERT_RULES


def _p(**kw):
    base = dict(
        id="1",
        name="X",
        url="https://x/p",
        site="s",
        availability=Availability.PREORDER,
    )
    base.update(kw)
    return Product(**base)


# --- Pokémon rules ---------------------------------------------------------

def test_pokemon_display_under_threshold():
    assert is_deal_alert(
        _p(game=Game.POKEMON, name="Display Pokémon EV08", price="199,90 €"), RULES
    )


def test_pokemon_display_at_or_over_threshold_excluded():
    # 210 is not "under 210".
    assert not is_deal_alert(
        _p(game=Game.POKEMON, name="Display Pokémon EV08", price="210,00 €"), RULES
    )
    assert not is_deal_alert(
        _p(game=Game.POKEMON, name="Display Pokémon EV08", price="229,90 €"), RULES
    )


def test_pokemon_etb_under_threshold():
    assert is_deal_alert(
        _p(game=Game.POKEMON, name="Coffret Dresseur d'Élite (ETB) EV08", price="59,90 €"),
        RULES,
    )


def test_pokemon_etb_french_name_without_english_token():
    # Native French name, no "ETB"/"Elite Trainer" token (curly apostrophe too).
    assert is_deal_alert(
        _p(game=Game.POKEMON, name="Pokémon : Coffret Dresseur d’élite Méga-Evolution",
           price="54,90 €"),
        RULES,
    )


def test_pokemon_upc_any_price():
    assert is_deal_alert(
        _p(game=Game.POKEMON, name="Ultra Premium Collection Dracaufeu", price="149,90 €"),
        RULES,
    )
    # Even an expensive UPC qualifies (no max price on that rule).
    assert is_deal_alert(
        _p(game=Game.POKEMON, name="UPC Dracaufeu", price="299,00 €"), RULES
    )


def test_pokemon_six_booster_pack():
    assert is_deal_alert(
        _p(game=Game.POKEMON, name="Pokémon EV08 - Lot de 6 boosters", price="29,90 €"),
        RULES,
    )
    # Unnumbered "Booster Bundle" (the standard 6-pack) also qualifies.
    assert is_deal_alert(
        _p(game=Game.POKEMON, name="Pokémon 151 Booster Bundle", price="26,90 €"), RULES
    )
    assert not is_deal_alert(
        _p(game=Game.POKEMON, name="Pokémon EV08 - Lot de 6 boosters", price="39,90 €"),
        RULES,
    )
    # A full display must NOT read as a 6-booster pack (no explicit count -> no match
    # on the booster6 rule; here priced above the display threshold so no match at all).
    assert not is_deal_alert(
        _p(game=Game.POKEMON, name="Display Pokémon EV08", price="219,00 €"), RULES
    )


# --- One Piece rules -------------------------------------------------------

def test_one_piece_display_under_threshold():
    assert is_deal_alert(
        _p(game=Game.ONE_PIECE, name="One Piece OP-09 Display", price="149,90 €"), RULES
    )


def test_one_piece_display_over_threshold_excluded():
    assert not is_deal_alert(
        _p(game=Game.ONE_PIECE, name="One Piece OP-09 Display", price="169,90 €"), RULES
    )


def test_one_piece_duopack_under_threshold():
    assert is_deal_alert(
        _p(game=Game.ONE_PIECE, name="One Piece OP-09 Duopack", price="9,90 €"), RULES
    )
    assert not is_deal_alert(
        _p(game=Game.ONE_PIECE, name="One Piece OP-09 Duopack", price="14,90 €"), RULES
    )


def test_one_piece_double_pack_naming():
    # The real-world One Piece naming for a 2-booster pack is "Double Pack".
    assert is_deal_alert(
        _p(game=Game.ONE_PIECE, name="One Piece OP16 : Booster Double Pack FR",
           price="9,90 €"),
        RULES,
    )
    assert not is_deal_alert(
        _p(game=Game.ONE_PIECE, name="One Piece OP16 : Booster Double Pack FR",
           price="13,90 €"),
        RULES,
    )


def test_one_piece_etb_not_a_rule():
    # One Piece has no ETB rule -> not routed even if cheap.
    assert not is_deal_alert(
        _p(game=Game.ONE_PIECE, name="One Piece Elite Trainer Box", price="20,00 €"),
        RULES,
    )


# --- cross-cutting gates ---------------------------------------------------

def test_currency_compared_one_to_one():
    # CHF judged against the EUR threshold 1:1 (no FX).
    assert is_deal_alert(
        _p(game=Game.POKEMON, name="Display Pokémon EV08", price="199.90 CHF"), RULES
    )
    assert not is_deal_alert(
        _p(game=Game.POKEMON, name="Display Pokémon EV08", price="215.00 CHF"), RULES
    )


def test_only_orderable():
    for avail in (Availability.PREORDER, Availability.IN_STOCK):
        assert is_deal_alert(
            _p(game=Game.POKEMON, name="Display EV08", price="199,90 €", availability=avail),
            RULES,
        )
    for avail in (
        Availability.COMING_SOON,
        Availability.OUT_OF_STOCK,
        Availability.UNKNOWN,
    ):
        assert not is_deal_alert(
            _p(game=Game.POKEMON, name="Display EV08", price="199,90 €", availability=avail),
            RULES,
        )


def test_french_only():
    assert not is_deal_alert(
        _p(game=Game.POKEMON, name="Display Pokémon EV08 (EN)", price="199,90 €"), RULES
    )
    assert not is_deal_alert(
        _p(game=Game.ONE_PIECE, name="One Piece OP-09 Display JAP", price="149,90 €"),
        RULES,
    )


def test_other_game_never_routed():
    assert not is_deal_alert(
        _p(game=Game.OTHER, name="Magic Display", price="99,90 €"), RULES
    )


def test_display_needs_a_parseable_price():
    # Orderable but no usable price -> a priced rule can't match.
    assert not is_deal_alert(
        _p(game=Game.POKEMON, name="Display Pokémon EV08", price=None), RULES
    )


# --- accessories named after the product they protect ----------------------

def test_accessory_named_after_a_display_is_not_a_display():
    """"Protection acrylique Display" is an empty box at ~19 €: it matches the
    display keyword and undercuts every target price, so without the guard it
    outshouts every genuine deal in the curated channel."""
    assert not is_deal_alert(
        _p(game=Game.POKEMON, name="Protection acrylique Display", price="18.90 €"),
        RULES,
    )
    assert not is_deal_alert(
        _p(game=Game.POKEMON, name="Protection Acrylique pour Elite Trainer Box",
           price="22.90 €"),
        RULES,
    )
    assert not is_deal_alert(
        _p(game=Game.POKEMON,
           name="Protection acrylique Dracaufeu Ultra Premium", price="34.90 €"),
        RULES,
    )
    assert not is_deal_alert(
        _p(game=Game.ONE_PIECE,
           name="Protection souple - Display one piece - Pack de 5", price="9.90 €"),
        RULES,
    )
    assert not is_deal_alert(
        _p(game=Game.ONE_PIECE,
           name="Arkane Shield - Acrylic Display Protection One Piece",
           price="14.90 €"),
        RULES,
    )


def test_real_product_with_an_accessory_bundled_still_qualifies():
    """Word order is the discriminator: the thing being sold comes first, so a
    display sold *with* a protector is still a display."""
    assert is_deal_alert(
        _p(game=Game.POKEMON, name="Display 36 boosters - EB05 (+acrylique)",
           price="199.90 €"),
        RULES,
    )
    assert is_deal_alert(
        _p(game=Game.POKEMON,
           name="ETB (Coffret dresseur d'élite) - Necrozma - SL05 - Français (+ acrylique)",
           price="59.90 €"),
        RULES,
    )
    assert is_deal_alert(
        _p(game=Game.ONE_PIECE,
           name='One Piece Card Game - Display EB03 "Heroines Edition" + Protection Acrylic ! Francais',
           price="149.90 €"),
        RULES,
    )
    assert is_deal_alert(
        _p(game=Game.ONE_PIECE,
           name="One Piece OP-10 Sang Royal – Display 24 Boosters Sleeved (Version Française)",
           price="139.90 €"),
        RULES,
    )


# --- partial (fractional) product types ------------------------------------

def test_demi_display_does_not_match_the_display_rule():
    """A half display under the full-display cap is not the deal the cap prices.

    119,90 € for 18 boosters is the per-booster price of a 239,80 € display —
    over the 210 € target, so it must not reach the curated channel.
    """
    assert not is_deal_alert(
        _p(game=Game.POKEMON, name="Demi Display ME04 - Chaos Ascendant [FR]",
           price="119,90 €"),
        RULES,
    )


def test_a_full_display_mentioning_a_bundled_half_one_still_matches():
    """Position decides, as it does for accessories.

    Only the *qualified* occurrence is discounted, so the genuine display this
    listing is selling still reaches the curated channel.
    """
    assert is_deal_alert(
        _p(game=Game.POKEMON,
           name="Display EB12 - Tempête Argentée (+ Demi Display EB07 offert)",
           price="199,90 €"),
        RULES,
    )


def test_a_demi_elsewhere_in_the_name_does_not_disqualify():
    """"demi" only counts directly before the type keyword."""
    assert is_deal_alert(
        _p(game=Game.POKEMON, name="Display ME04 - Demi-Dieux [FR]",
           price="199,90 €"),
        RULES,
    )


def test_english_half_display_also_excluded():
    assert not is_deal_alert(
        _p(game=Game.POKEMON, name="Half Display ME04", price="119,90 €"),
        RULES,
    )


def test_demi_display_hyphenated_also_excluded():
    assert not is_deal_alert(
        _p(game=Game.POKEMON, name="Demi-Display ME04 [FR]", price="119,90 €"),
        RULES,
    )


def test_partial_phrase_only_disqualifies_the_type_it_qualifies():
    """The phrase must not blanket-disqualify an unrelated type.

    An ETB sold alongside a half display still matches the ETB rule.
    """
    assert is_deal_alert(
        _p(game=Game.POKEMON,
           name="Coffret Dresseur d'Élite ME04 (+ Demi Display offert)",
           price="59,90 €"),
        RULES,
    )


def test_full_display_still_matches_the_display_rule():
    assert is_deal_alert(
        _p(game=Game.POKEMON, name="Display EB12 - Tempête Argentée [FR]",
           price="199,90 €"),
        RULES,
    )
