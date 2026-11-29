"""Search-text normalisation, version 1 (design.md section 15).

Rules, in order:
1. Unicode NFC.
2. Legacy Malayalam chillu sequences (consonant + VIRAMA + ZERO WIDTH JOINER) become the atomic
   chillu code points (U+0D7A-U+0D7F). NFC does not unify the two encodings of the same letter.
3. Format characters (Unicode category Cf: ZWJ, ZWNJ, ZERO WIDTH SPACE, SOFT HYPHEN, BOM, ...)
   are removed, so invisible characters never split or distinguish words.
4. Punctuation (P*) and separators/whitespace become a space.
5. Case folding, then NFC again (case folding can produce decomposed sequences).
6. Whitespace collapse.

Combining marks (Mn/Mc), which Indic scripts depend on, are kept.

Status: provisional. The Indic-script search spike (T1.1) owns the final rules and the shared
test vectors, which the device implementation must also pass. If the rules change,
``SEARCH_NORM_VERSION`` is bumped and stored rows are re-indexed through
``transcript_messages.search_norm_version``. Search itself is not implemented yet (T1.8).
"""

import unicodedata

SEARCH_NORM_VERSION = 1

_VIRAMA_ZWJ = "\u0d4d\u200d"
_LEGACY_CHILLU = {
    "\u0d23" + _VIRAMA_ZWJ: "\u0d7a",  # NNA -> CHILLU NN
    "\u0d28" + _VIRAMA_ZWJ: "\u0d7b",  # NA -> CHILLU N
    "\u0d30" + _VIRAMA_ZWJ: "\u0d7c",  # RA -> CHILLU RR
    "\u0d32" + _VIRAMA_ZWJ: "\u0d7d",  # LA -> CHILLU L
    "\u0d33" + _VIRAMA_ZWJ: "\u0d7e",  # LLA -> CHILLU LL
    "\u0d15" + _VIRAMA_ZWJ: "\u0d7f",  # KA -> CHILLU K
}


def normalize_search_text(value: str) -> str:
    composed = unicodedata.normalize("NFC", value)
    if _VIRAMA_ZWJ in composed:
        for legacy, atomic in _LEGACY_CHILLU.items():
            composed = composed.replace(legacy, atomic)
    kept: list[str] = []
    for char in composed:
        category = unicodedata.category(char)
        if category == "Cf":
            continue
        if category.startswith(("P", "Z")) or char.isspace():
            kept.append(" ")
        else:
            kept.append(char)
    folded = unicodedata.normalize("NFC", "".join(kept).casefold())
    return " ".join(folded.split())
