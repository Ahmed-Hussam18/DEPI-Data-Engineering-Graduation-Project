"""Offline tests for src/common/cleaning.py (tasks 3.3, 3.4, 3.5)."""

from decimal import Decimal

import pytest

from src.common.cleaning import (
    clean_text,
    normalize_arabic_text,
    parse_quantity,
    to_number,
    translate_digits,
    unit_price,
)


# ---------------------------------------------------- 3.3 digits and prices

@pytest.mark.parametrize("text, expected", [
    ("41.99", Decimal("41.99")),
    (" 32.5  LE", Decimal("32.5")),
    ("37.5 LE", Decimal("37.5")),
    ("1,234.5", Decimal("1234.5")),
    ("EGP 99", Decimal(99)),
    ("٠١٢", Decimal(12)),              # Arabic-Indic digits
    ("٤١.٩٩", Decimal("41.99")),
    ("۱۲۳", Decimal(123)),             # Eastern Arabic-Indic digits
    ("٤٥ LE", Decimal(45)),
    ("-5", Decimal(-5)),               # negative survives cleaning; validate rejects
    ("0", Decimal(0)),
    ("1,234", Decimal(1234)),
])
def test_to_number_accepts(text, expected):
    assert to_number(text) == expected


@pytest.mark.parametrize("text", ["", "   ", None, "abc", "13.3%", "32,5x",
                                  "٤١٫٩٩", "--5", "1.2.3"])
def test_to_number_rejects(text):
    assert to_number(text) is None  # never zero, never a guess


def test_translate_digits_only_touches_digits():
    assert translate_digits("٤١.٩٩ LE") == "41.99 LE"
    assert translate_digits("Al Doha") == "Al Doha"


# ------------------------------------------------------- 3.4 Arabic text

def test_clean_text_trims_and_collapses_whitespace():
    assert clean_text("  Al   Doha  ") == "Al Doha"
    assert clean_text("a\u00A0\u2003b") == "a b"   # nbsp + em space -> one space
    assert clean_text(None) is None
    assert clean_text("   ") is None


def test_clean_text_removes_tatweel_and_diacritics():
    assert clean_text("عا\u0640\u0640\u0640يز") == "عايز"
    assert clean_text("شَاي") == "شاي"
    assert clean_text("مُنتَج") == "منتج"


def test_normalize_arabic_text_unifies_alef_and_ya():
    assert normalize_arabic_text("أرز") == normalize_arabic_text("ارز")
    assert normalize_arabic_text("شاى العروسة") == normalize_arabic_text("شاي العروسة")
    assert normalize_arabic_text("آمنة") == "امنة"   # alef unified; ة is kept
    assert normalize_arabic_text("Al Doha Fine Flour - 1Kg") == \
        "Al Doha Fine Flour - 1Kg"          # English names untouched
    assert normalize_arabic_text(None) is None


# ------------------------------------------------- 3.5 units and unit_price

@pytest.mark.parametrize("name, unit, qty, base", [
    ("Al Doha Fine Flour - 1Kg", "kg", Decimal(1), Decimal(1)),
    ("Rehana White Sugar - 1kg", "kg", Decimal(1), Decimal(1)),
    ("Whole Chicken - 1Kg", "kg", Decimal(1), Decimal(1)),
    ("Spaghetti 400g", "g", Decimal(400), Decimal("0.4")),
    ("Lentil - 500 g", "g", Decimal(500), Decimal("0.5")),
    ("Alexandria Ghee - 450g", "g", Decimal(450), Decimal("0.45")),
    ("Milk Tetra - 1L", "l", Decimal(1), Decimal(1)),
    ("Juice - 1 l", "l", Decimal(1), Decimal(1)),
    ("Water - 600ml", "ml", Decimal(600), Decimal("0.6")),
    ("ماء ٥٠٠ مل", "ml", Decimal(500), Decimal("0.5")),
    ("أرز ١كجم", "kg", Decimal(1), Decimal(1)),
    ("Metro Eggs White - 30Pc", "pc", Decimal(30), None),
    ("Eggs - 12 pcs", "pc", Decimal(12), None),
])
def test_parse_quantity_supported(name, unit, qty, base):
    assert parse_quantity(name) == (unit, qty, base)


@pytest.mark.parametrize("name", [
    "Twinings Earl Grey Tea - 25 Bags",   # countable, not supported
    "Pasta 1.6mm",                        # mm is not a supported unit
    "Regina Spaghetti Pasta 1.6mm --- 400gX",  # malformed tail
    "Just A Product",                     # no size at all
    "kg without a number",
    None,
    "",
])
def test_parse_quantity_unknown_returns_none(name):
    assert parse_quantity(name) is None


def test_parse_quantity_last_match_wins():
    assert parse_quantity("Bottle 1L box of 6 pcs") == \
        ("pc", Decimal(6), None)
    assert parse_quantity("200g pack plus 100g refill") == \
        ("g", Decimal(100), Decimal("0.1"))


@pytest.mark.parametrize("price, base, expected", [
    ("50", Decimal("0.5"), Decimal(100)),        # 50 EGP / 0.5 kg = 100 EGP/kg
    (Decimal("25.99"), Decimal("0.4"), Decimal("64.975")),
    (Decimal(54), Decimal(1), Decimal(54)),
    (Decimal(10), None, None),                   # pc / unknown -> no unit_price
    (None, Decimal(1), None),                    # missing price -> None
    (Decimal(10), Decimal(0), None),             # never divide by zero
    (Decimal(10), Decimal("0.001"), Decimal(10000)),
])
def test_unit_price(price, base, expected):
    result = unit_price(price, base)
    assert result == expected or (result is None and expected is None)


def test_unit_price_is_exact_decimal():
    assert unit_price(Decimal("41.99"), Decimal("0.45")) == \
        Decimal("41.99") / Decimal("0.45")
