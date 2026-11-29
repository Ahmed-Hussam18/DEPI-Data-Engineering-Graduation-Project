"""Cleaning helpers for R2 (tasks 3.3, 3.4, 3.5).

Pure functions only: no database, no network, no connector imports, so they
are easy to unit test and safe to import anywhere.

Numbers (3.3): to_number() accepts Western digits, Arabic-Indic digits
(U+0660..) and Eastern Arabic-Indic digits (U+06F0..), the separators that
the saved Metro pages actually show ("," as thousands, "." as decimal) and a
"LE"/"EGP" suffix. Anything unparsable returns None - never zero - so the
connector's validation can reject it with a clear reason. Returns Decimal
(exact); the connector converts to float at the edge so its record contract
stays the same as the other connectors (floats, like fx_gold).

Text (3.4): clean_text() is the conservative layer (Unicode NFKC, tatweel and
harakat removed, whitespace collapsed). normalize_arabic_text() additionally
applies the master-checklist task 3.4 unifications (أ إ آ -> ا, ى -> ي) so
that the same word always compares equal - spelling form only, never meaning.

Units (3.5): parse_quantity() reads the size from a product name using ONLY
the patterns evidenced by the 15 basket products and docs/sources.md
(kg / g / l / ml / pc and their Arabic equivalents). "1.6mm" or "25 Bags" are
NOT supported on purpose - unknown units return None instead of a guess.
unit_price is always per BASE unit (kg / l, staging.prices_clean
unit_price NUMERIC(12,4)); for pc there is no base unit, so it stays None.
"""
import re
import unicodedata
from decimal import Decimal, InvalidOperation

ARABIC_INDIC = "٠١٢٣٤٥٦٧٨٩"      # U+0660..U+0669
EASTERN_ARABIC = "۰۱۲۳۴۵۶۷۸۹"    # U+06F0..U+06F9
_DIGIT_MAP = {ord(c): str(i) for group in (ARABIC_INDIC, EASTERN_ARABIC)
              for i, c in enumerate(group)}

_TATWEEL_HARAKAT = re.compile(r"[\u0640\u064B-\u0652\u0670]")
_WHITESPACE = re.compile(r"\s+", re.UNICODE)

_ALEF_VARIANTS = "أإآٱ"

# unit -> (canonical unit, how much of the BASE unit (kg / l) one unit holds).
# Base factor None = countable unit without a kg / l base (pc).
_UNIT_SPECS = (
    (r"كجم|كيلوجرام|كيلو|kg", "kg", Decimal(1)),
    (r"جرام|جم|gr(?:am)?s?|g", "g", Decimal(1) / Decimal(1000)),
    (r"لتر|litre|liter|ltr|l", "l", Decimal(1)),
    (r"مل|ml", "ml", Decimal(1) / Decimal(1000)),
    (r"قطعة|pcs|pieces|piece|pc", "pc", None),
)
_QUANTITY_RE = re.compile(
    r"(\d+(?:\.\d+)?)\s*(" + "|".join(spec[0] for spec in _UNIT_SPECS) + r")"
    r"(?![A-Za-z\u0600-\u06FF])",
    re.IGNORECASE | re.UNICODE)


def translate_digits(text):
    """Arabic-Indic / Eastern Arabic-Indic digits -> Western digits."""
    return str(text).translate(_DIGIT_MAP) if text is not None else None


def to_number(text):
    """' 41.99  LE' / '٤١.٩٩' / '1,234.5' / '۰٫...' variants -> Decimal or None.

    Only the separators evidenced on the site are handled: "," (thousands)
    and "." (decimal). Invalid text returns None, never zero.
    """
    if text is None:
        return None
    cleaned = translate_digits(text)
    cleaned = re.sub(r"(?i)\b(le|egp)\b", " ", cleaned)
    cleaned = cleaned.replace(",", "").strip()
    if re.fullmatch(r"-?\d+(?:\.\d+)?", cleaned):
        try:
            return Decimal(cleaned)
        except InvalidOperation:
            return None
    return None


def clean_text(text):
    """Conservative text normalisation (task 3.4, safe layer).

    Unicode NFKC (also folds presentation forms like ﺍ), removes tatweel and
    harakat (decorative, never meaningful), collapses every Unicode
    whitespace run to one space and trims. Returns None for empty input.
    """
    if text is None:
        return None
    normalized = unicodedata.normalize("NFKC", str(text))
    normalized = _TATWEEL_HARAKAT.sub("", normalized)
    normalized = _WHITESPACE.sub(" ", normalized).strip()
    return normalized or None


def normalize_arabic_text(text):
    """Full normalisation for names/categories (task 3.4 + checklist rule).

    clean_text() plus the documented unifications أ إ آ ٱ -> ا and ى -> ي,
    so 'شاي' and 'شاى' (or 'أرز'/'ارز') are the same word for deduplication.
    """
    normalized = clean_text(text)
    if normalized is None:
        return None
    for variant in _ALEF_VARIANTS:
        normalized = normalized.replace(variant, "ا")
    return normalized.replace("ى", "ي")


def parse_quantity(text):
    """Read the pack size from a product name (task 3.5).

    Returns (unit, quantity, base_amount) where base_amount is the quantity
    expressed in the BASE unit (kg / l), or None for pc / unknown. Returns
    None when no supported pattern is found - never a guess. The LAST match
    in the string wins (sizes are written at the end of the name).
    """
    if text is None:
        return None
    haystack = _WHITESPACE.sub(" ", translate_digits(str(text)))
    best = None
    for match in _QUANTITY_RE.finditer(haystack):
        token = match.group(2).lower().replace(" ", "")
        for fragment, unit, base_factor in _UNIT_SPECS:
            if re.fullmatch(fragment, token, re.IGNORECASE | re.UNICODE):
                quantity = Decimal(match.group(1))
                base = quantity * base_factor if base_factor is not None else None
                best = (unit, quantity, base)
                break
    return best


def unit_price(price, base_amount):
    """Price per BASE unit (kg / l) with exact Decimal math (task 3.5).

    Returns None when the price or the base amount is unknown, or when the
    base amount is 0 - division by zero is never attempted.
    """
    if price is None or base_amount is None or base_amount == 0:
        return None
    try:
        return Decimal(str(price)) / base_amount
    except (InvalidOperation, ZeroDivisionError):
        return None
