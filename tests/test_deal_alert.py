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


def test_pokemon_upc_under_threshold():
    assert is_deal_alert(
        _p(game=Game.POKEMON, name="Ultra Premium Collection Dracaufeu", price="149,90 €"),
        RULES,
    )
    # Capped at 160 € (2026-11-18, was 280 €): only near-MSRP UPCs alert.
    assert is_deal_alert(
        _p(game=Game.POKEMON, name="UPC Dracaufeu", price="159,90 €"), RULES
    )


def test_pokemon_upc_at_or_over_threshold_excluded():
    # 160 is not "under 160" — the same strict comparison every rule uses.
    assert not is_deal_alert(
        _p(game=Game.POKEMON, name="UPC Dracaufeu", price="160,00 €"), RULES
    )
    assert not is_deal_alert(
        _p(game=Game.POKEMON, name="UPC Dracaufeu", price="199,00 €"), RULES
    )


def test_pokemon_upc_without_a_price_no_longer_qualifies():
    """Regression guard for the cap's one side effect.

    The rule used to be ``("upc", None)``, and an uncapped rule returns True
    before it ever looks at the price — so a UPC listed with no price at all
    (or an unparseable one) reached the channel. With a ceiling it cannot:
    there is nothing to compare. That is how every other capped rule already
    behaves; it is recorded here so the change is deliberate rather than
    discovered later from a missing alert.
    """
    assert not is_deal_alert(
        _p(game=Game.POKEMON, name="UPC Dracaufeu", price=None), RULES
    )


def test_uncapped_rule_still_alerts_at_any_price():
    """The ``max_price is None`` branch, kept covered without the config.

    No rule in ``config.DEAL_ALERT_RULES`` is uncapped since UPC gained its
    ceiling, so a test bound to ``RULES`` can no longer reach this branch. It is
    still live code and still a supported schema value (``float | None``, which
    ``status.py`` renders as "à tout prix"), and the owner can re-add an
    uncapped rule from the Discord status channel without touching code — so the
    coverage comes from a local table rather than from whatever config happens
    to hold today.
    """
    uncapped: dict[Game, list[tuple[str, float | None]]] = {
        Game.POKEMON: [("upc", None)],
    }
    assert is_deal_alert(
        _p(game=Game.POKEMON, name="UPC Dracaufeu", price="899,00 €"), uncapped
    )
    # And it short-circuits before the price is read, so an unpriced listing
    # qualifies too — the behaviour the capped rule above deliberately drops.
    assert is_deal_alert(
        _p(game=Game.POKEMON, name="UPC Dracaufeu", price=None), uncapped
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


# --- type keywords are tokens, not substrings ------------------------------

def test_upc_does_not_fire_inside_a_word():
    """"upc" sits inside "C(upc)anaille" — a 0,50 € single card that was
    qualifying under the then-280 € Ultra Premium rule."""
    assert not is_deal_alert(
        _p(game=Game.POKEMON,
           name="Cupcanaille 84/195 — EB12 – Tempête Argentée — Carte Pokémon française",
           price="0.50 €"),
        RULES,
    )


def test_plural_type_keyword_still_matches():
    """`keyword_pattern` anchors the front and leaves the back open, so the
    token fix must not cost the shops that write the plural."""
    assert is_deal_alert(
        _p(game=Game.POKEMON, name="Displays Pokémon ME03 - 36 boosters",
           price="199,90 €"),
        RULES,
    )


# --- an ETB is a "Coffret Dresseur d'Élite", not any "dresseur" -------------

def test_necessaire_du_dresseur_is_not_an_etb():
    """The Trainer's Toolkit is a different, cheaper product, so it clears the
    ETB cap by construction — nine shops' listings were reaching the channel."""
    for name in (
        "Nécessaire du dresseur 2025",
        "Pokémon JCC – Nécessaire du Dresseur – Kit de Construction 2025 – VF",
        "Kit du dresseur 2020 Pikachu & Evoli - Pokémon FR",
        "Pokémon - Deck du Dresseur Méga-Diancie",
    ):
        assert not is_deal_alert(
            _p(game=Game.POKEMON, name=name, price="39,90 €"), RULES
        ), name


def test_a_card_named_after_a_trainer_is_not_an_etb():
    assert not is_deal_alert(
        _p(game=Game.POKEMON,
           name="Dresseurs d'Arène 158/195 — EB12 – Tempête Argentée — Carte Pokémon française",
           price="0.50 €"),
        RULES,
    )


def test_both_apostrophe_spellings_of_the_etb_still_match():
    """`normalize` keeps a straight apostrophe and drops a curly one, so the
    keyword table must carry both shapes."""
    for name in (
        "Coffret Dresseur d'Élite ME03 : Équilibre Parfait",      # straight
        "Pokémon JCC – Coffret Dresseur d’Élite (ETB) ME03",      # curly
        "Coffret Dresseur d Elite - Méga-Évolution - Nuit Noire",  # spaced
        "Elite Trainer Box ME03",                                  # English
    ):
        assert is_deal_alert(
            _p(game=Game.POKEMON, name=name, price="59,90 €"), RULES
        ), name


# --- an accessory named *after* the type it protects ------------------------

def test_accessory_trailing_the_type_keyword_is_not_the_product():
    """English word order puts the container first, which the leading-accessory
    rule cannot see: both of these were qualifying at ~25-30 €."""
    assert not is_deal_alert(
        _p(game=Game.POKEMON, name="Phoenix Shield - Elite Trainer Box Protection Acrylique",
           price="29.99 €"),
        RULES,
    )
    assert not is_deal_alert(
        _p(game=Game.POKEMON, name="Phoenix Shield – Présentoir Acrylique 4-Slots – Boosters Pokémon",
           price="24.95 €"),
        RULES,
    )


def test_an_adjective_describing_the_product_is_not_an_accessory():
    """"Display 24 Boosters Sleeved" is a display whose boosters are sleeved."""
    assert is_deal_alert(
        _p(game=Game.ONE_PIECE,
           name="One Piece OP-10 Sang Royal – Display 24 Boosters Sleeved (Version Française)",
           price="139.90 €"),
        RULES,
    )


# --- a display holds boosters, and a full display's worth of them -----------

def test_display_of_tins_is_not_a_booster_display():
    """The type names the container while the cap prices its contents — the
    `case` failure one shelf down. Both word orders, since shops write both."""
    for name in (
        "Pokémon - Display de 10 Mini-Tin : Illumis (Juin 2026)",
        "Display de 10 Mini Tins - Pokébox Q4 Magnifique Paldéa - FR - Pokémon",
        "Pokemon ME 2.5 – Héros Transcendants – Mini tin display FR",
        "Display 10 Mini-Tin Pokébox - EV06.5 - Fable Nébuleuse - Pokémon",
        "Pokémon - Display / Case de 6 Pokéball Tin Ball (Décembre 2025)",
        "1 Display de 6 Boîtes Mystères Pokémon - Poket Bonsai Vol 02 - Re-ment",
    ):
        assert not is_deal_alert(
            _p(game=Game.POKEMON, name=name, price="149,90 €"), RULES
        ), name


def test_display_with_a_smaller_stated_count_is_excluded():
    """A half display spelled as a number, and the import displays that hold 30
    or 15 — all cheaper *because they are less*, so the cap can never see it."""
    for name, price in (
        ("Pokémon - Display de 18 boosters EV09 : Aventures Ensemble", "119.90 €"),
        ("Pokémon - Battle Partners - 30 Boosters Display", "99,95 €"),
        ("Pokémon - Dark Crystal Blaze - 15 Boosters Display", "49,95 €"),
        ("Pokémon Display (x10 Booster Packs) - csv9.5C : Terastal Gathering", "109.00 €"),
    ):
        assert not is_deal_alert(
            _p(game=Game.POKEMON, name=name, price=price), RULES
        ), name


def test_display_stating_a_full_count_still_matches():
    for name in (
        "Pokémon - Display de 36 boosters ME03 : Équilibre Parfait",
        "Display Equilibre Parfait ME03 x36 Booster FR",
        "Pokémon - ME05 - Display Boosters Nuit Noire (36) - FR",
    ):
        assert is_deal_alert(
            _p(game=Game.POKEMON, name=name, price="199,90 €"), RULES
        ), name


def test_display_typed_only_by_its_category_still_matches():
    """konobacards' title names no type at all — the shelf does, in the plural,
    which is the live case behind leaving `keyword_pattern`'s back end open."""
    assert is_deal_alert(
        _p(game=Game.POKEMON,
           name="Pokémon – Boîte de 36 boosters ME03 – Équilibre Parfait",
           category="Displays", price="195,00 €"),
        RULES,
    )


def test_one_piece_display_count_is_its_own():
    """24, not 36 — a One Piece display is a different size."""
    assert is_deal_alert(
        _p(game=Game.ONE_PIECE, name="One Piece - Display 24 boosters OP-12", price="149,90 €"),
        RULES,
    )
    assert not is_deal_alert(
        _p(game=Game.ONE_PIECE, name="One Piece - Display 12 boosters OP-12", price="79,90 €"),
        RULES,
    )


def test_full_display_size_agrees_with_the_pack_defaults():
    """Two copies of "how big is a display" that disagreed would judge one
    product against another's cap, so they are bound here. The pack table's
    estimate must be one of the accepted sizes — the set may hold more (One
    Piece's 20-booster PRB), never fewer."""
    from scraper.deal_alert import _FULL_DISPLAY

    for game, keywords, count in config.DEAL_PACK_DEFAULTS:
        if "display" in keywords and game in _FULL_DISPLAY:
            assert count in _FULL_DISPLAY[game], game


def test_one_piece_premium_booster_display_is_a_full_display():
    """PRB-01/PRB-02 hold 20 boosters and are the *dearer* per-booster SKU, not
    a fraction of the 24 — four French listings at 119,99-159,90 €, squarely
    what this channel is for. "Smaller" was never the test; "not a full display"
    is."""
    for name, price in (
        ("Display One piece PRB-02 - Boite de 20 boosters - Français", "119,99 €"),
        ('One Piece TCG – Display 20 Boosters Premium PRB01 "The Best" – VF', "159,90 €"),
        ("One Piece : PRB01 The Best Premium Display 20 Booster FR", "140,00 €"),
    ):
        assert is_deal_alert(
            _p(game=Game.ONE_PIECE, name=name, price=price), RULES
        ), name


def test_the_japanese_premium_booster_display_is_still_refused():
    """It holds 10, so it is refused for being an import — not for being small."""
    assert not is_deal_alert(
        _p(game=Game.ONE_PIECE,
           name="One Piece Card Game - Display 10 Boosters PRB01 Version Japonaise",
           price="99,00 €"),
        RULES,
    )


def test_a_bundled_freebies_count_is_not_the_displays_own():
    """`pack_count` returns the first booster number anywhere in the text, so a
    freebie past a `+` or a `(` was being read as the display's size — the very
    shape the accessory rule already carves out."""
    for name in (
        "Display ME03 Équilibre Parfait (+ 3 boosters offerts)",
        "Display ME05 Nuit Noire + 1 Tripack offert",
    ):
        assert is_deal_alert(
            _p(game=Game.POKEMON, name=name, price="199,90 €"), RULES
        ), name


def test_etb_written_without_the_apostrophe_still_matches():
    """Several shops write no "d" at all — 7 live titles, two of which carry no
    "ETB" either and so had nothing else to match on."""
    for name in (
        "Pokémon – Coffret Dresseur Élite ME04 – Chaos Ascendant",
        "Pokémon – Coffret Dresseur Elite EV6.5 Fables Nébuleuses",
    ):
        assert is_deal_alert(
            _p(game=Game.POKEMON, name=name, price="54,90 €"), RULES
        ), name


# --- language: the curated channel takes the stricter reading ---------------

def test_flag_emoji_and_korean_tag_are_not_french():
    """`filters.is_french` knows neither, so five 🇯🇵 displays and four Korean
    ones were qualifying as French."""
    assert not is_deal_alert(
        _p(game=Game.POKEMON, name="DISPLAY | Ninja Spinner (M4) 🇯🇵", price="109.90 €"),
        RULES,
    )
    assert not is_deal_alert(
        _p(game=Game.POKEMON,
           name="Display de 36 boosters Pokémon : The Glory of Team Rocket [SV10] - KO",
           price="99,00 €"),
        RULES,
    )


def test_french_flag_and_untagged_titles_still_qualify():
    assert is_deal_alert(
        _p(game=Game.POKEMON, name="ETB | Équilibre Parfait (ME03) 🇫🇷", price="59.90 €"),
        RULES,
    )
    assert is_deal_alert(
        _p(game=Game.POKEMON, name="Display ME03 - Equilibre Parfait", price="199,90 €"),
        RULES,
    )


def test_explicit_product_language_still_wins():
    """A scraper's own tag outranks anything read off the title."""
    assert not is_deal_alert(
        _p(game=Game.POKEMON, name="Display ME03 - Equilibre Parfait",
           price="199,90 €", language="jp"),
        RULES,
    )
    assert is_deal_alert(
        _p(game=Game.POKEMON, name="Display ME03 - Equilibre Parfait 🇯🇵",
           price="199,90 €", language="fr"),
        RULES,
    )
