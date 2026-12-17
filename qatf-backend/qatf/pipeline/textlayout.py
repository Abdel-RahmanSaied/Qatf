"""Text measurement and caption-line layout.

Pure. No ASS knowledge, no ffmpeg, no timing — it answers "how wide is this
word" and "where does each word sit on the line", and nothing else.

It exists because the pill caption style positions every word absolutely. That
is not a stylistic choice: libass starts a new bidi run wherever an override tag
causes an actual style change, so highlighting one word inside a multi-word
`Dialogue` line scrambles RTL word order (measured — see captions.py). Giving
each word its own event removes the multi-word run entirely, and the price is
that libass stops laying out the line for us.
"""

from __future__ import annotations

import re
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, runtime_checkable

#: Codepoint ranges whose script is written right-to-left. Moved here from
#: captions.py: direction is a property of text, and the layout solver is the
#: thing that acts on it. `captions.is_rtl` re-exports so existing callers and
#: the checks written against them keep working.
_RTL_RANGES = (
    (0x0590, 0x05FF),   # Hebrew
    (0x0600, 0x06FF),   # Arabic
    (0x0700, 0x074F),   # Syriac
    (0x0750, 0x077F),   # Arabic Supplement
    (0x0780, 0x07BF),   # Thaana
    (0x07C0, 0x07FF),   # N'Ko
    (0x0800, 0x083F),   # Samaritan
    (0x08A0, 0x08FF),   # Arabic Extended-A
    (0xFB1D, 0xFB4F),   # Hebrew presentation forms
    (0xFB50, 0xFDFF),   # Arabic presentation forms-A
    (0xFE70, 0xFEFF),   # Arabic presentation forms-B
)


def is_rtl(text: str) -> bool:
    """True if the text contains any right-to-left character.

    One RTL character is enough: a mixed line still gets bidi-reordered, so it
    hits the same layout question as a fully RTL one."""
    return any(any(lo <= ord(ch) <= hi for lo, hi in _RTL_RANGES) for ch in text)


#: Unicode embedding marks: open right-to-left, open left-to-right, close.
#: libass skips all three when it draws, so they take no width.
_RLE, _LRE, _PDF = "\u202b", "\u202a", "\u202c"

_NOT_RTL = "[^\\s" + "".join(f"{chr(lo)}-{chr(hi)}" for lo, hi in _RTL_RANGES) + "]+"
#: a stretch of non-RTL text, spaces inside it included ("Visual Studio Code")
_LTR_RUN = re.compile(rf"{_NOT_RTL}(?:\s+{_NOT_RTL})*")
#: marks that close a sentence, so they belong to the line and not to the word
_SENTENCE_MARKS = ".,:;!?\u2026"


def embed_rtl(text: str) -> str:
    """`text` marked as part of a right-to-left line, for libass to draw.

    **libass lays every event out as a LEFT-to-right paragraph.** Punctuation
    has no direction of its own and takes the paragraph's, so a full stop after
    an Arabic word was drawn on the word's right (`؟` hid the bug: Unicode
    classes it as an Arabic letter). Joined words had it worse — الـAPI came out
    with its halves swapped, and so did a whole mixed line on the `pop` style.

    Only the caller knows the line's direction: "Python." closing an Arabic
    sentence looks left-to-right on its own, which is why asking libass to guess
    per event (`\\fe-1`) does not fix it.

    Latin runs are embedded back as left-to-right, because the plain right-to-
    left rule moves their symbols too and draws C++ as ++C. Their closing
    punctuation stays outside, with the line.

    For DRAWING only. Measure the bare text; these marks are not glyphs."""
    def keep_ltr(run: re.Match[str]) -> str:
        whole = run.group()
        core = whole.rstrip(_SENTENCE_MARKS)
        if not any(ch.isalnum() for ch in core):
            return whole                       # a lone dash, say: the line's own
        return _LRE + core + _PDF + whole[len(core):]

    return _RLE + _LTR_RUN.sub(keep_ltr, text) + _PDF


def visual_order(words: list[str], base_rtl: bool) -> list[int]:
    """Indices of `words` in the order they appear on screen, left to right.

    A DELIBERATE SIMPLIFICATION of the Unicode Bidi Algorithm, not an
    implementation of it. Words are grouped into maximal same-direction runs;
    the runs are ordered by the base direction, and a run whose own direction is
    RTL has its words reversed inside it.

    That is correct for one level of embedding, which covers the real cases: an
    all-Arabic line, an all-Latin line, and a Latin phrase or number quoted
    inside Arabic. Deeply nested mixed-direction text is out of scope, and is
    documented as such rather than left looking solved — a half-implemented bidi
    fails by being subtly wrong in a way only a native reader notices.

    Reversing every word instead would be the obvious shortcut and is wrong: it
    reads an embedded "Python is" back to front."""
    if not words:
        return []

    runs: list[tuple[bool, list[int]]] = []
    for i, w in enumerate(words):
        rtl = is_rtl(w)
        if runs and runs[-1][0] == rtl:
            runs[-1][1].append(i)
        else:
            runs.append((rtl, [i]))

    if base_rtl:
        runs.reverse()

    out: list[int] = []
    for rtl, idx in runs:
        out.extend(reversed(idx) if rtl else idx)
    return out


#: Seconds to wait for fontconfig. Mirrors captions.FC_LIST_TIMEOUT — this sits
#: on the render path, where a hang is worse than a skipped style.
FC_MATCH_TIMEOUT = 5.0


@runtime_checkable
class Measurer(Protocol):
    """Anything that can answer how wide a shaped string is, in pixels.

    A protocol rather than a class so the checks can inject a fake and run on a
    host with no uharfbuzz. That is not a convenience: the fallback path is only
    testable if the suite can simulate the dependency being absent."""

    line_height: float
    ascender: float          # px above the baseline, from the font's line box

    def advance(self, text: str) -> float: ...

    def ink_extents(self, text: str) -> tuple[float, float]:
        """(top, bottom) in pixels relative to the baseline, y-up.

        `top` is positive and `bottom` is normally negative; visual height is
        `top - bottom`. This is the ink the text actually puts on screen, as
        opposed to `line_height`, which is the font's reserved line box and is
        routinely far taller — Noto Sans Arabic reserves room for diacritics
        most words never carry."""
        ...


#: Successes only — see `font_file`'s docstring for why a miss is never cached
#: here the way `captions.installed_fonts` caches for the life of the process.
_font_file_cache: dict[tuple[str, bool], Path] = {}


def _fc_escape(family: str) -> str:
    """Escape a family name for a fontconfig PATTERN.

    `family` is caller-supplied, and in a pattern `:` starts a property and `,`
    separates values — unescaped, `Arial:weight=0` would ask fontconfig for a
    property the caller should not control, and measure a face libass is never
    told to draw. Backslash first, so the escapes it adds are not re-escaped."""
    for ch in ("\\", "-", ":", ","):
        family = family.replace(ch, "\\" + ch)
    return family


def font_file(family: str, bold: bool = False) -> Path | None:
    """The file fontconfig resolves this family to, or None.

    None means "cannot tell", never "missing" — the same rule
    `captions.installed_fonts` follows. fc-match always returns SOMETHING (that
    is the silent-fallback behaviour being worked around), so the caller must
    still confirm the family it got is the family it asked for; that check lives
    in `load_measurer`.

    **Only a resolved path is memoised.** `installed_fonts` caches a miss for
    the life of the process too, and that is fine there: a stale "not
    installed" costs one spurious or missing log line under a font set that
    cannot change without a new Docker image anyway. A miss here is different
    in kind, not just in cost — `resolve_style` reads `load_measurer`
    returning `None` as "fall back to `pop`", and a `None` cached forever
    turns one transient failure (the 5s `fc-match` timeout under load, a cold
    subprocess-spawn burst) into every later job losing the `youtube` style
    for the rest of the process, recoverable only by a restart. So a success
    is cached; a failure is re-derived on the next call, at the cost of
    re-running `fc-match` on every miss — cheap next to what a wrong cached
    answer would cost.

    **`bold` must match the Style line's Bold flag.** The caption style draws
    Bold, and libass asks fontconfig for the bold face; measuring the regular
    file instead put every advance ~10% short of what was drawn (فشلت: 79px
    regular against 89px bold, at the same size). A family with no bold face
    still resolves — fontconfig returns the regular file, which is also what
    libass then synthesises bold from."""
    key = (family, bold)
    if key in _font_file_cache:
        return _font_file_cache[key]
    pattern = _fc_escape(family) + (":bold" if bold else "")
    try:
        out = subprocess.run(
            ["fc-match", "-f", "%{file}\t%{family}", pattern],
            capture_output=True, text=True, timeout=FC_MATCH_TIMEOUT)
    except (OSError, subprocess.SubprocessError, ValueError):
        # ValueError: `family` is caller-supplied (see CLAUDE.md's trust-boundary
        # table) and a null byte in it makes both os.fsencode (POSIX) and
        # CreateProcess (Windows) refuse the argument with "embedded null
        # character/byte" — a ValueError, not an OSError. Same "cannot tell,
        # never missing" rule as a missing or hanging fc-match.
        return None
    if out.returncode != 0 or "\t" not in out.stdout:
        return None
    path_s, families = out.stdout.split("\t", 1)
    # fc-match substitutes silently. If it handed back a different family, we
    # would be measuring one face and libass would draw another — every capsule
    # would sit off its word. Refuse rather than measure the wrong font.
    wanted = family.casefold()
    if not any(a.strip().casefold() == wanted for a in families.split(",")):
        return None
    p = Path(path_s.strip())
    try:
        # Inside the try, not after it: `Path.is_file()` swallows ENOENT but
        # propagates other OSErrors (EACCES, say) — this function's contract,
        # like `load_measurer`'s, is to never raise.
        exists = p.is_file()
    except OSError:
        return None
    if not exists:
        return None
    _font_file_cache[key] = p
    return p


def _libass_height(face) -> float:
    """The font-unit height libass maps an ASS `Fontsize` onto — see
    `_libass_metrics`, which this is the second half of."""
    return _libass_metrics(face)[1]


def _libass_metrics(face) -> tuple[float, float]:
    """(ascender, line height) in font units, as libass lays a line out.

    **The ascender must come from the same table as the height.** libass
    places the baseline with the very metrics it sizes with. Taking the height
    from OS/2 win and the ascender from hhea agrees only on a face whose tables
    agree — Noto Sans Arabic's are identical (1374/738 in all three), which is
    how the mismatch shipped. Tajawal's are not: win 1065/411 against hhea
    643/-357, so every pill sat 18px too high at size 144 and the text hung out
    of its bottom edge, seen on a real 4K render.

    The height half:

    **ASS `Fontsize` is NOT the em.** libass (like VSFilter before it) sizes a

    **ASS `Fontsize` is NOT the em.** libass (like VSFilter before it) sizes a
    face so its full line height — OS/2 `usWinAscent + usWinDescent`, falling
    back to the typo metrics, then hhea — equals `Fontsize` pixels. Scaling by
    `size / upem` instead made every measurement 2112/1000 = 2.1x too large on
    Noto Sans Arabic: on a real 4K render each capsule was about twice its
    word's width, short words became circles, and the gaps between words were
    as wide as the words. Measured by rendering through ffmpeg/libass with the
    Bold face — `size / 2112` predicted every Arabic word's ink width to 1px
    (فشلت 89.1 vs 89, بتعلمك 95.1 vs 95, حاجة 63.0 vs 62).

    Read in libass's order (`set_font_metrics`): win, then typo, then hhea,
    then the em as a last resort. Values are read as libass reads them — win
    metrics as SIGNED shorts, a quirk it inherited and that a font with a
    negative-looking usWinDescent depends on."""
    import struct

    def table(tag: str) -> bytes:
        try:
            return bytes(face.reference_table(tag).data)
        except Exception:                              # noqa: BLE001
            return b""

    os2 = table("OS/2")
    if len(os2) >= 78:
        win_a, win_d = struct.unpack(">hh", os2[74:78])
        if win_a + win_d > 0:
            return float(win_a), float(win_a + win_d)
        typo_a, typo_d = struct.unpack(">hh", os2[68:72])
        if typo_a - typo_d > 0:
            return float(typo_a), float(typo_a - typo_d)
    hhea = table("hhea")
    if len(hhea) >= 8:
        hh_a, hh_d = struct.unpack(">hh", hhea[4:8])
        if hh_a - hh_d > 0:
            return float(hh_a), float(hh_a - hh_d)
    # Last resort: the em box, ascender split evenly across it since nothing
    # tells us the real split.
    return float(face.upem) / 2.0, float(face.upem)


class _HarfBuzzMeasurer:
    """Advances from HarfBuzz — the engine libass itself shapes with.

    Scale is set to the face's units-per-em and converted to pixels in float,
    rather than scaling HarfBuzz straight to whole pixels. Integer-truncating
    each word's advance accumulates error along the line, and by the last word
    the capsule sits visibly off its word. The px-per-unit factor is libass's,
    not the em's — see `_libass_height`."""

    def __init__(self, path: Path, size: float) -> None:
        import uharfbuzz as hb

        self._hb = hb
        blob = hb.Blob.from_file_path(str(path))
        face = hb.Face(blob)
        self._font = hb.Font(face)
        self._upem = face.upem
        self._font.scale = (self._upem, self._upem)
        ascender, line_height = _libass_metrics(face)
        self._px = size / line_height
        self.line_height = line_height * self._px
        self.ascender = ascender * self._px

    def advance(self, text: str) -> float:
        buf = self._hb.Buffer()
        buf.add_str(text)
        buf.guess_segment_properties()
        self._hb.shape(self._font, buf)
        return sum(p.x_advance for p in buf.glyph_positions) * self._px

    def ink_extents(self, text: str) -> tuple[float, float]:
        """(top, bottom) in pixels relative to the baseline, y-up.

        Shapes `text`, then unions each glyph's ink extents. HarfBuzz reports
        `y_bearing` as the top edge (positive up) and `height` as NEGATIVE,
        extending downward, so a glyph's bottom is `y_bearing + height` — both
        relative to where the glyph is actually PLACED, not to the baseline.
        For most glyphs that is the same thing, but a mark (an Arabic harakat,
        say) is placed via `glyph_positions[i].y_offset`, and a shaping font
        that pushes a mark up or down moves its ink with it. Reading
        `y_bearing` alone — the glyph's extents in its own local space — and
        ignoring the offset that places it is how a mark ends up outside the
        capsule this method sizes: harmless when the offset happens to be
        small relative to the glyph, wrong in general, and wrong in exactly
        the direction (marks placed higher than their own box) that matters
        for Arabic diacritics.

        A glyph with no ink — a space, or a font that reports nothing for a
        codepoint — comes back with all fields zero rather than raising, so it
        is excluded from the union explicitly. If NO glyph contributes ink
        (an empty string, an all-space chunk, or an exotic font), the line box
        is returned instead of a zero-height pill — today's behaviour, not a
        new failure mode."""
        buf = self._hb.Buffer()
        buf.add_str(text)
        buf.guess_segment_properties()
        self._hb.shape(self._font, buf)

        top: float | None = None
        bottom: float | None = None
        for info, pos in zip(buf.glyph_infos, buf.glyph_positions, strict=True):
            ext = self._font.get_glyph_extents(info.codepoint)
            if ext.width == 0 and ext.height == 0:
                continue                  # no ink: a space, or nothing reported
            g_top = ext.y_bearing + pos.y_offset
            g_bottom = ext.y_bearing + ext.height + pos.y_offset
            top = g_top if top is None else max(top, g_top)
            bottom = g_bottom if bottom is None else min(bottom, g_bottom)

        if top is None or bottom is None:
            return self.ascender, self.ascender - self.line_height
        return top * self._px, bottom * self._px


def load_measurer(family: str, size: float, bold: bool = True) -> Measurer | None:
    """A measurer for this family at this size, or None if one is not possible.

    `bold` defaults to True because the caption Style line draws Bold (`-1`);
    see `font_file` for what measuring the regular face cost.

    **Returns None, never raises.** A missing wheel or an unresolvable font must
    degrade to the `pop` caption style, not fail a job that has already spent
    twenty minutes in stage 2. That is the `font_warning` policy, not the
    `--device cuda` policy: there is a correct alternative here to fall back to."""
    path = font_file(family, bold=bold)
    if path is None:
        return None
    try:
        return _HarfBuzzMeasurer(path, size)
    except ImportError:
        return None                      # uharfbuzz not installed
    except Exception:                    # noqa: BLE001 — a corrupt or exotic face
        return None


#: `/healthz` asked `load_measurer` inline, and on a host without the default
#: font that is an `fc-match` spawn per request — `font_file` deliberately does
#: not cache a miss. Measured on CI: the serial floor went from under 5ms to
#: 6.2-7.5ms, the exact subprocess-per-request regression `ffmpeg_available`
#: was built to remove. Same cure, same reasoning (see `core.utils`): primed
#: at startup, served stale while a daemon thread refreshes. Only the health
#: flag is cached — `resolve_style` still asks `load_measurer` fresh per job,
#: so a stale answer here can misreport readiness for 30s, never cost a job
#: its style.
PILL_PROBE_TTL = 30.0
_pill_probe: dict[tuple[str, float], tuple[float, bool]] = {}
_pill_refreshing: set[tuple[str, float]] = set()
_pill_lock = threading.Lock()


def prime_pill_probe(family: str, size: float) -> bool:
    """Run the check once, synchronously. Call at startup, off the request path."""
    ok = load_measurer(family, size) is not None
    _pill_probe[(family, size)] = (time.monotonic(), ok)
    return ok


def _refresh_pill(key: tuple[str, float]) -> None:
    try:
        prime_pill_probe(*key)
    finally:
        with _pill_lock:
            _pill_refreshing.discard(key)


def pill_ready(family: str, size: float, max_age: float = PILL_PROBE_TTL) -> bool:
    """Whether a measurer can be built for this face. Never blocks once primed."""
    key = (family, size)
    cached = _pill_probe.get(key)
    if cached is None or max_age <= 0:
        return prime_pill_probe(family, size)
    if time.monotonic() - cached[0] < max_age:
        return cached[1]
    with _pill_lock:
        if key not in _pill_refreshing:
            _pill_refreshing.add(key)
            threading.Thread(target=_refresh_pill, args=(key,),
                             name="qatf-pill-probe", daemon=True).start()
    return cached[1]


@dataclass(frozen=True)
class Box:
    """One word's slot on the line, in PlayRes pixels. `x` is the LEFT edge."""

    text: str
    x: float
    width: float


@dataclass(frozen=True)
class Line:
    """A solved caption line. `boxes` is in LOGICAL order, not visual order.

    Logical, deliberately: the caller pairs boxes with `Word` objects to get
    timings, and a list that silently reorders itself on RTL is a list every
    consumer has to remember to un-reorder. Position lives in `Box.x`, which is
    where the visual order already is."""

    boxes: list[Box]
    width: float
    height: float


def solve_line(words: list[str], m: Measurer, usable: float,
               base_rtl: bool, min_gap: float = 0.0) -> Line:
    """Place each word on one centred line.

    The line's total width is order-independent — it is the words plus the
    measured inter-word spaces — so only the x assignment depends on direction.

    A line wider than `usable` is centred anyway and allowed to overflow. That
    only happens for a single word too wide to break, which `chunk_by_width`
    cannot chunk away; clipping it symmetrically is more honest than silently
    dropping it.

    `min_gap` is a floor on the space between words, for a caller that draws
    something wider than the word over it — the pill reaches `PILL_PAD_X` past
    each side of its word, and one measured space (~15px at size 64) is less
    than that, so the active capsule covered the start of its neighbour. Must
    be the same value `chunk_by_width` was given, or a line it judged to fit
    overflows here."""
    if not words:
        return Line([], 0.0, m.line_height)

    widths = [m.advance(w) for w in words]
    space = max(m.advance(" "), min_gap)
    total = sum(widths) + space * (len(words) - 1)

    x = (usable - total) / 2.0
    placed: dict[int, float] = {}
    for i in visual_order(words, base_rtl):
        placed[i] = x
        x += widths[i] + space

    return Line([Box(words[i], placed[i], widths[i]) for i in range(len(words))],
                total, m.line_height)


def chunk_by_width(texts: list[str], m: Measurer, usable: float,
                   max_words: int, min_gap: float = 0.0) -> list[list[int]]:
    """Group word indices into lines that fit, by MEASURED width.

    This replaces `captions.CAPTION_MAX_CHARS` on the pill path. That constant
    is only ever a proxy for width — its own comment warns it must be recomputed
    whenever FONT_SIZE moves, from an estimate of "900px usable, ~half the em".
    Measuring makes the proxy unnecessary. It stays in use for the `pop` path.

    A word wider than `usable` on its own still gets a chunk: refusing to emit
    it would delete speech from the captions."""
    out: list[list[int]] = []
    cur: list[int] = []
    cur_w = 0.0
    space = max(m.advance(" "), min_gap)        # same floor as solve_line
    for i, t in enumerate(texts):
        w = m.advance(t)
        projected = cur_w + (space if cur else 0.0) + w
        if cur and (len(cur) >= max_words or projected > usable):
            out.append(cur)
            cur, cur_w = [], 0.0
            projected = w
        cur.append(i)
        cur_w = projected
    if cur:
        out.append(cur)
    return out
