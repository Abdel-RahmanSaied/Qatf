"""Arabic spelling keys — what makes two spellings the SAME word.

Pure text, imports nothing of ours. The spelling guard in `pipeline/enhance.py`
uses it to let a model tidy `كفايه` -> `كفاية` while refusing `من` -> `مين`: a fix
is allowed only when both spellings share a key.
"""

from __future__ import annotations

import unicodedata

#: Tanween fath, the vowel marks, dagger alef and tatweel: all dropped from a key.
_DROPPED = {chr(c) for c in range(0x064B, 0x0653)} | {"\u0670", "\u0640"}

#: Letter variants that Arabic spelling treats as one.
_FOLD = str.maketrans({
    "أ": "ا", "إ": "ا", "آ": "ا", "ٱ": "ا",
    "ؤ": "و", "ئ": "ي", "ة": "ه", "ى": "ي",
})

#: Vowel marks a fix may not add. U+064B (tanween fath) is exempt: it is how
#: `دايمًا` is ordinarily written, and dagger alef U+0670 is outside this range.
_MARKS = tuple(chr(c) for c in range(0x064C, 0x0653))


def spelling_key(text: str) -> str:
    """Normalised form: NFC, casefolded, marks and tatweel dropped, letter
    variants folded. Punctuation is kept."""
    text = unicodedata.normalize("NFC", text).casefold()
    return "".join(c for c in text if c not in _DROPPED).translate(_FOLD)


def token_key(token: str) -> str:
    """`spelling_key` with punctuation stripped from both edges."""
    key = spelling_key(token)
    start, end = 0, len(key)
    while start < end and unicodedata.category(key[start]).startswith("P"):
        start += 1
    while end > start and unicodedata.category(key[end - 1]).startswith("P"):
        end -= 1
    return key[start:end]


def adds_vowel_marks(was: str, text: str) -> bool:
    """True when `text` holds more of any vowel mark than `was` does."""
    return any(text.count(m) > was.count(m) for m in _MARKS)
