"""Pure-pipeline checks. No HTTP, no ffmpeg, no GPU, no API key, no fastapi.

Everything here is a deterministic function whose behaviour was previously
verified by hand and recorded as a gotcha in CLAUDE.md. Pinning them means a
refactor cannot quietly undo a fix that cost a rendered frame to find.

    python tests/smoke_pipeline.py
"""

from __future__ import annotations

import hashlib
import http.server
import json as _json
import math
import os
import re
import select as _select
import socket
import subprocess
import sys
import tempfile
import threading
import time as _time
import types
from pathlib import Path

from _harness import check, raises, report, section

from qatf import pipeline
from qatf.core import config, errors, utils
from qatf.core.config import Settings
from qatf.core.constants import (
    CAPTION_MAX_CHARS,
    DEFAULT_FONT,
    TARGET_H,
    TARGET_W,
)
from qatf.core.constants import MOTION_IDLE_LIMIT as IDLE_CONST
from qatf.core.errors import (
    CaptionLanguageInvalid,
    DetectorNotAvailable,
    ModelResponseError,
    MotionFailed,
    MotionNotAvailable,
    MotionStopped,
    SeedTooLong,
    TranscriptStructureChanged,
    UnsupportedSourceUrl,
)
from qatf.core.types import Clip, Transcript, Word, clips_from_dicts, clips_to_dicts
from qatf.core.utils import mmss_to_seconds, slugify, ts_ass, ts_human
from qatf.pipeline import (
    asr,
    captions,
    cuts,
    edits,
    encode,
    fetch,
    fixups,
    motion,
    select,
    srt,
    subs,
    thumbnail,
)


def words(n: int = 100, step: float = 0.5) -> list[Word]:
    return [Word(f"w{i}", i * step, i * step + step * 0.9) for i in range(n)]


# A fake measurer is how every layout check runs on a host without uharfbuzz.
# Defined here, ahead of every section, because `build_ass(..., style="youtube")`
# is now exercised as early as the "caption cues must be disjoint" check below —
# it needs a measurer long before "textlayout: measurement" gets to introduce it.
class FakeMeasurer:
    line_height = 80.0
    ascender = 60.0

    def advance(self, text: str) -> float:
        return 10.0 * len(text)

    def ink_extents(self, text: str) -> tuple[float, float]:
        # Deliberately TEXT-SENSITIVE, and distinct from line_height (80). A
        # constant here would let a regression that calls ink_extents(box.text)
        # per word, instead of once per line on the joined line text, still
        # produce equal-height capsules — the "same height" check would stay
        # green while the constraint it exists to guard (ph computed once per
        # LINE) is broken. Found by review; see CLAUDE.md's own collection of
        # checks that read as verification and cannot fail for their claimed
        # reason.
        return (20.0 + len(text), -10.0 - len(text))


_M = FakeMeasurer()          # 10px per character, 80px line height, 50px ink


def _capture(kind, fn, *args):
    """The exception `fn` raises, for asserting on its MESSAGE.

    `raises` in the harness asserts the type and discards the instance, which is
    the right default — but "the message must not echo the caller's url back" is
    an assertion about the text, and it is the one a live server had to teach
    this project once already."""
    try:
        fn(*args)
    except kind as exc:
        return exc
    raise AssertionError(f"{fn.__name__} did not raise {kind.__name__}")


section("timestamps")
check("ts_ass basic", ts_ass(3661.5) == "1:01:01.50", ts_ass(3661.5))
check("ts_ass clamps negatives", ts_ass(-5) == "0:00:00.00", ts_ass(-5))
# 9.999 rounds to 100 centiseconds; without the spill fix this renders ".100"
check("ts_ass centisecond spill", ts_ass(9.999) == "0:00:10.00", ts_ass(9.999))
check("ts_ass spill across a minute", ts_ass(59.999) == "0:01:00.00", ts_ass(59.999))
check("ts_human", ts_human(125) == "02:05", ts_human(125))
check("mmss mm:ss", mmss_to_seconds("02:05") == 125.0)
check("mmss hh:mm:ss", mmss_to_seconds("1:02:05") == 3725.0)

section("slugify")
check("ascii title", slugify("Why This Works!") == "why-this-works")
check("non-latin falls back to 'clip'", slugify("ثاني مقطع") == "clip")
check("truncates", len(slugify("x" * 200)) <= 48)
check("never returns empty", slugify("!!!") == "clip")

section("caption grouping")
long_words = [Word("abcdefghijkl", i * 0.5, i * 0.5 + 0.4) for i in range(8)]
groups = captions.group_words(long_words, max_words=4, max_chars=CAPTION_MAX_CHARS)
check("char budget beats word count", all(len(g) < 4 for g in groups),
      str([len(g) for g in groups]))
check("every word kept", sum(len(g) for g in groups) == 8)
short = captions.group_words([Word("a", i, i + 0.4) for i in range(8)], max_words=4)
check("short words hit the word cap", [len(g) for g in short] == [4, 4],
      str([len(g) for g in short]))
# CAPTION_MAX_CHARS is a function of captions.FONT_SIZE: usable width is 1080
# minus two 90px margins, and the average advance is about half the em. If one
# moves without the other, lines either overflow the frame or waste half of it.
_fits = (TARGET_W - 180) / (captions.FONT_SIZE * 0.5)
check("the character budget still matches the font size",
      abs(CAPTION_MAX_CHARS - _fits) <= 3,
      f"budget {CAPTION_MAX_CHARS}, ~{_fits:.0f} fit at {captions.FONT_SIZE}px")
check("the stroke stays in the 3-4px range short-form editors settle on",
      3 <= captions.OUTLINE <= 4, str(captions.OUTLINE))

section("ass generation")
clip = Clip(0.0, 6.0, "t")
path = captions.build_ass(clip, words(12), Path("_tmp_check.ass"), font="Arial", style="pop")
body = path.read_text(encoding="utf-8")
check("WrapStyle is 0", "WrapStyle: 0" in body)
check("play res is 9:16", f"PlayResX: {TARGET_W}" in body and f"PlayResY: {TARGET_H}" in body)
check("highlight colour is BGR yellow", r"{\c&H00E0FF&}" in body)
check("font substituted", "Pop,Arial," in body)
braced = captions.build_ass(Clip(0.0, 2.0, "t"), [Word("{tag}", 0.0, 0.5)],
                            Path("_tmp_check2.ass"), style="pop")
events = braced.read_text(encoding="utf-8").split("[Events]")[1]
check("braces escaped to parens", "{tag}" not in events and "(tag)" in events)
check("cue never zero-length",
      all(float(line.split(",")[2].split(":")[-1]) > float(line.split(",")[1].split(":")[-1])
          for line in events.splitlines() if line.startswith("Dialogue")))


def cue_times(ass_body: str) -> list[tuple[float, float]]:
    """(start, end) per Dialogue line, in seconds."""
    def secs(t: str) -> float:
        h, m, rest = t.split(":")
        return int(h) * 3600 + int(m) * 60 + float(rest)
    out = []
    for line in ass_body.split("[Events]")[1].splitlines():
        if line.startswith("Dialogue"):
            f = line.split(",", 10)
            out.append((secs(f[1]), secs(f[2])))
    return out


# THE CHECK THAT DID NOT EXIST, which is why this shipped in every clip the
# tool has ever produced. LAST_WORD_HOLD was added to the end of every caption
# line with nothing clamping it against the next line's start, so on continuous
# speech two Dialogue events were live at once — 34 of 34 consecutive pairs in
# one real clip, 100% — and libass STACKS simultaneous events: for ~3 frames the
# viewer saw the upcoming caption sitting above the one still on screen.
#
# Invisible in the .ass file, which reads as entirely correct. Only a rendered
# frame or this assertion catches it.
section("caption cues must be disjoint")
# Per LINE, not per event. On the `youtube` style every word of a line is live
# simultaneously by design, at different x positions — that is the feature. The
# bug this check exists for is two LINES on screen at once, which libass stacks
# vertically, and that is still forbidden. Weakening it to "cues may overlap"
# would delete the check rather than update it.
def line_windows(body: str, style: str) -> list[tuple[float, float]]:
    cues = cue_times(body)
    if style == "pop":
        return cues
    # youtube: layer-0 events span the whole line, so the distinct layer-0
    # windows ARE the line windows.
    out = []
    for ln in body.split("[Events]")[1].splitlines():
        if ln.startswith("Dialogue: 0,"):
            f = ln.split(",", 10)
            def secs(t):
                h, m, rest = t.split(":")
                return int(h) * 3600 + int(m) * 60 + float(rest)
            w = (secs(f[1]), secs(f[2]))
            if w not in out:
                out.append(w)
    return out

for style in ("pop", "youtube"):
    for label, mk_words in (
        ("ltr", lambda: words(40)),
        ("rtl", lambda: [Word("مرحبا", i * 0.5, i * 0.5 + 0.45) for i in range(40)]),
        ("gapless speech", lambda: [Word("word", i * 0.3, i * 0.3 + 0.3)
                                    for i in range(40)]),
    ):
        _p = captions.build_ass(Clip(0.0, 30.0, "t"), mk_words(),
                                Path("_tmp_ov.ass"), style=style, measurer=_M)
        _w = line_windows(_p.read_text(encoding="utf-8"), style)
        _bad = [(a, b) for a, b in zip(_w, _w[1:], strict=False) if b[0] < a[1]]
        check(f"{style}/{label}: no two caption LINES are on screen together",
              not _bad, f"{len(_bad)} of {max(0, len(_w) - 1)} pairs overlap, "
                        f"e.g. {_bad[0] if _bad else ''}")
        check(f"{style}/{label}: every line still has a visible duration",
              all(e > s for s, e in _w), str([c for c in _w if c[1] <= c[0]][:3]))
        _p.unlink(missing_ok=True)

# The hold is what makes a caption linger past the last word; clamping must not
# silently delete it where there IS room. A trailing gap leaves the full hold.
_gapped = [Word("a", 0.0, 0.4), Word("b", 5.0, 5.4)]
_cues = cue_times(captions.build_ass(Clip(0.0, 8.0, "t"), _gapped,
                                     Path("_tmp_hold.ass"), per_line=1, style="pop")
                  .read_text(encoding="utf-8"))
check("the hold survives where the next line is far away",
      abs(_cues[0][1] - (0.4 + captions.LAST_WORD_HOLD)) < 1e-6, str(_cues[0]))
Path("_tmp_hold.ass").unlink(missing_ok=True)

section("textlayout: direction runs")
from qatf.pipeline import textlayout as tl  # noqa: E402

check("ltr line keeps logical order",
      tl.visual_order(["a", "b", "c"], base_rtl=False) == [0, 1, 2])
check("rtl line reverses word order",
      tl.visual_order(["واحد", "اثنين", "ثلاثة"], base_rtl=True) == [2, 1, 0])
# A Latin phrase inside Arabic: the RUN moves, the words inside it do not.
# Naive reversal would give [3, 2, 1, 0] and read "is Python" backwards.
check("latin run inside arabic keeps its internal order",
      tl.visual_order(["قال", "Python", "is", "الأفضل"], base_rtl=True) == [3, 1, 2, 0])
check("arabic run inside latin reverses internally",
      tl.visual_order(["The", "كتاب", "جديد", "is"], base_rtl=False) == [0, 2, 1, 3])
check("single word is a no-op in both directions",
      tl.visual_order(["x"], base_rtl=True) == [0]
      and tl.visual_order(["x"], base_rtl=False) == [0])
check("empty line does not crash", tl.visual_order([], base_rtl=True) == [])
check("is_rtl moved but is still importable from captions",
      captions.is_rtl is tl.is_rtl)

section("textlayout: measurement")

# font_file must not raise when fontconfig is absent — same "cannot tell, never
# missing" rule installed_fonts() follows.
_ff = tl.font_file("Noto Sans Arabic")
check("font_file returns a Path or None, never raises",
      _ff is None or _ff.suffix.lower() in (".ttf", ".otf", ".ttc"), str(_ff))

# The check above only ever exercises the "fc-match is missing" branch on a host
# with no fontconfig — it proves nothing about matching, refusing a substitution,
# a non-zero exit, or a resolved path that doesn't exist. Same pattern as
# _fake_fc below (which mocks captions.subprocess.run), aimed at
# tl.subprocess.run instead, so those branches run deterministically everywhere.
_real_run_tl = tl.subprocess.run
_real_path_tl = tl.Path
_here = Path(__file__)  # any real file on disk — font_file only checks p.is_file()


def _fake_fc_tl(stdout: str = "", returncode: int = 0, boom: Exception | None = None):
    """Swap in a fake fc-match for textlayout.font_file and clear its cache."""
    calls: list = []

    def fake(cmd, **kwargs):
        calls.append(cmd)
        if boom is not None:
            raise boom
        return types.SimpleNamespace(stdout=stdout, returncode=returncode)

    tl.subprocess.run = fake
    tl._font_file_cache.clear()
    return calls


_fake_fc_tl(f"{_here}\tTest Sans")
check("an exact family match resolves to the file fc-match named",
      tl.font_file("Test Sans") == _here, str(tl.font_file("Test Sans")))

# The Style line draws Bold, so the measurer must ask fontconfig for the bold
# face. Measuring Regular put every advance ~10% short of what libass drew
# (فشلت: 79px regular vs 89px bold at the same size, rendered and measured).
_calls = _fake_fc_tl(f"{_here}\tTest Sans")
tl.font_file("Test Sans", bold=True)
check("a bold lookup asks fontconfig for the bold face",
      _calls and _calls[-1][-1] == "Test Sans:bold", str(_calls[-1:]))
_calls = _fake_fc_tl(f"{_here}\tTest Sans")
tl.font_file("Test Sans")
check("a regular lookup does not", _calls[-1][-1] == "Test Sans", str(_calls[-1:]))
check("load_measurer defaults to bold, matching the Style line",
      __import__("inspect").signature(tl.load_measurer).parameters["bold"].default is True)
# `family` is caller-supplied. In a fontconfig pattern `:` starts a property,
# so an unescaped family could steer which face is measured.
_calls = _fake_fc_tl(f"{_here}\tTest Sans")
tl.font_file("Arial:weight=0", bold=True)
check("a ':' in the family is escaped, not read as a pattern property",
      _calls[-1][-1] == "Arial\\:weight=0:bold", str(_calls[-1:]))
check("backslash is escaped first, so added escapes are not doubled",
      tl._fc_escape("a\\b-c") == "a\\\\b\\-c", tl._fc_escape("a\\b-c"))

# ASS Fontsize is NOT the em: libass maps it onto win (then typo, then hhea)
# ascent+descent. `size / upem` made every capsule ~2.1x its word on Noto Sans
# Arabic (upem 1000, win 2112) — measured on a real 4K render.
import struct as _struct  # noqa: E402


class _FakeFace:
    def __init__(self, upem, win=None, typo=None, hhea=None):
        self.upem = upem
        os2 = bytearray(78)
        if typo:
            os2[68:72] = _struct.pack(">hh", *typo)
        if win:
            os2[74:78] = _struct.pack(">hh", *win)
        hh = bytearray(8)
        if hhea:
            hh[4:8] = _struct.pack(">hh", *hhea)
        self._t = {"OS/2": bytes(os2), "hhea": bytes(hh)}

    def reference_table(self, tag):
        return types.SimpleNamespace(data=self._t.get(tag, b""))


check("libass height is win ascent + descent when present",
      tl._libass_height(_FakeFace(1000, win=(1374, 738), typo=(1100, -400),
                                  hhea=(1200, -500))) == 2112.0)
check("falls back to typo when win is zero",
      tl._libass_height(_FakeFace(1000, typo=(1100, -400), hhea=(1200, -500))) == 1500.0)
check("then to hhea",
      tl._libass_height(_FakeFace(1000, hhea=(1200, -500))) == 1700.0)
check("and only then to the em",
      tl._libass_height(_FakeFace(3072)) == 3072.0)

# THE load-bearing case: fc-match always returns SOMETHING, so a caller asking
# for "Test Sans" and getting "Other Family" back must be refused rather than
# measured as if it were the font actually asked for — otherwise libass draws
# one face while HarfBuzz measured another, and every capsule sits off its word.
_fake_fc_tl(f"{_here}\tOther Family")
check("a substituted family is refused, not silently accepted",
      tl.font_file("Test Sans") is None)

_fake_fc_tl(f"{_here}\tTest Sans", returncode=1)
check("a non-zero fc-match exit is refused",
      tl.font_file("Test Sans") is None)

_fake_fc_tl("/no/such/path/does-not-exist.ttf\tTest Sans")
check("a resolved path that does not exist on disk is refused",
      tl.font_file("Test Sans") is None)

# A miss must NOT be memoised the way `installed_fonts` memoises for the life
# of the process: `captions.resolve_style` reads a `None` from `font_file` (via
# `load_measurer`) as "fall back to `pop`", so a transient fc-match failure — the
# 5s timeout, a cold-cache burst — cached forever would downgrade every later
# job for the rest of the process, recoverable only by a restart. Prove it by
# following a miss with a fake that would succeed, with NO intervening
# cache_clear: a cached `None` would keep returning `None` here regardless.
_fake_fc_tl(f"{_here}\tOther Family")
check("a substitution miss is not cached", tl.font_file("Test Sans") is None)
tl.subprocess.run = lambda cmd, **kwargs: types.SimpleNamespace(
    stdout=f"{_here}\tTest Sans", returncode=0)
check("the very next call re-derives instead of replaying a cached miss",
      tl.font_file("Test Sans") == _here, str(tl.font_file("Test Sans")))

# `Path.is_file()` swallows ENOENT but propagates other OSErrors (EACCES, say);
# `font_file`'s contract — like `load_measurer`'s — is to never raise, so that
# has to be caught explicitly rather than relying on `is_file()`'s own handling.
_fake_fc_tl(f"{_here}\tTest Sans")


class _BoomPath:
    """Stands in for a real path whose `is_file()` raises rather than returning
    False — e.g. a permissions error on the family fc-match resolved to."""

    def __init__(self, *args) -> None:
        pass

    def is_file(self) -> bool:
        raise PermissionError("EACCES (simulated)")


tl.Path = _BoomPath
check("an OSError from p.is_file() is swallowed, not propagated",
      tl.font_file("Test Sans") is None)
tl.Path = _real_path_tl

tl.subprocess.run = _real_run_tl
tl._font_file_cache.clear()

# The fallback is the load-bearing behaviour: it must be None, not an exception,
# because a missing wheel has to degrade to the `pop` style rather than fail a job.
check("load_measurer on a font that cannot exist returns None",
      tl.load_measurer("NoSuchFamily\u0000Ever", 64) is None)

# `/healthz` reads `pill_ready`, and a miss must not reach `load_measurer` (an
# fc-match spawn) per request — that is what broke load_api's serial budget on
# a CI host without the font. Count the calls rather than time them.
_real_lm, _lm_calls = tl.load_measurer, []
tl.load_measurer = lambda f, s: _lm_calls.append(f) or None
tl._pill_probe.clear()
_first = tl.pill_ready("NoSuchFamily", 64)
for _ in range(20):
    tl.pill_ready("NoSuchFamily", 64)
check("pill_ready reports a missing face as not ready", _first is False)
check("pill_ready serves a cached miss instead of re-probing per call",
      len(_lm_calls) == 1, str(len(_lm_calls)))
tl._pill_probe[("NoSuchFamily", 64)] = (0.0, False)     # expired entry
# no real refresh thread: it would race the call count
_real_thread, _started = tl.threading.Thread, []
tl.threading.Thread = lambda **kw: type("T", (), {"start": lambda self: _started.append(kw)})()
check("an expired pill_ready entry is served stale, not probed inline",
      tl.pill_ready("NoSuchFamily", 64) is False and len(_lm_calls) == 1,
      str(len(_lm_calls)))
check("an expired pill_ready entry schedules exactly one background refresh",
      len(_started) == 1 and tl.pill_ready("NoSuchFamily", 64) is False
      and len(_started) == 1, str(len(_started)))
tl.threading.Thread = _real_thread
tl._pill_refreshing.clear()
tl.load_measurer = _real_lm
tl._pill_probe.clear()


# FakeMeasurer and _M are defined near the top of this file, ahead of every
# section — see the comment there.
_fake = FakeMeasurer()
check("fake measurer satisfies the Measurer protocol",
      isinstance(_fake, tl.Measurer))

_m = tl.load_measurer(DEFAULT_FONT, 64)
if _m is None:
    check("SKIP real measurement (uharfbuzz or font unavailable)", True)
else:
    check("a longer word measures wider", _m.advance("hello") > _m.advance("hi"))
    check("the space has a real advance", _m.advance(" ") > 0)
    check("arabic measures non-zero", _m.advance("البرمجة") > 0)
    check("line height is positive and sane for 64px",
          40 < _m.line_height < 200, str(_m.line_height))

section("textlayout: line solving")

# Three 2-char words: 3*20 advance + 2 spaces of 10 = 80
_line = tl.solve_line(["ab", "cd", "ef"], _M, usable=900, base_rtl=False)
check("line width is words plus measured spaces", abs(_line.width - 80.0) < 1e-6,
      str(_line.width))
check("line height comes from the measurer", _line.height == 80.0)
check("boxes are returned in logical order", [b.text for b in _line.boxes] ==
      ["ab", "cd", "ef"])
check("ltr boxes ascend left to right",
      [b.x for b in _line.boxes] == sorted(b.x for b in _line.boxes))
check("the line is centred in the usable width",
      abs(_line.boxes[0].x - (900 - 80) / 2) < 1e-6, str(_line.boxes[0].x))

# RTL: boxes stay in LOGICAL order in the list, but the FIRST logical word must
# sit furthest RIGHT. Returning them pre-reversed would make every consumer
# guess which order it has.
#
# Real Arabic tokens, not ASCII filler: `visual_order` groups by the words' OWN
# direction, so Latin words in an rtl-base line correctly stay left-to-right and
# would not exercise this path at all. Each token is 2 characters, so the
# arithmetic matches the LTR line above exactly — 3 x 20 + 2 x 10 = 80.
_AR = ["من", "في", "ما"]
_rtl = tl.solve_line(_AR, _M, usable=900, base_rtl=True)
check("rtl keeps boxes in logical order in the list",
      [b.text for b in _rtl.boxes] == _AR)
check("rtl places the first logical word furthest right",
      _rtl.boxes[0].x > _rtl.boxes[-1].x,
      f"{_rtl.boxes[0].x} vs {_rtl.boxes[-1].x}")
check("rtl line is the same width as the ltr one",
      abs(_rtl.width - _line.width) < 1e-6)
check("no box escapes the usable width",
      all(b.x >= 0 and b.x + b.width <= 900 for b in _rtl.boxes))

# The bug this check exists for: an earlier version of this suite asserted that
# LATIN words in an rtl-base line get reversed. They must not — that assertion
# could only be satisfied by making visual_order reverse everything, which reads
# an embedded "Python is" backwards. Latin inside Arabic stays left-to-right.
_lat_in_rtl = tl.solve_line(["ab", "cd", "ef"], _M, usable=900, base_rtl=True)
check("latin words in an rtl-base line still run left to right",
      [b.x for b in _lat_in_rtl.boxes] == sorted(b.x for b in _lat_in_rtl.boxes),
      str([b.x for b in _lat_in_rtl.boxes]))

# Chunking by measured width replaces the character-count proxy.
_long = ["aaaaa"] * 12          # 50px each + 10px spaces => 5 fit in 300px
_chunks = tl.chunk_by_width(_long, _M, usable=300, max_words=8)
check("chunking respects measured width",
      all(sum(_M.advance(_long[i]) for i in c) + 10 * (len(c) - 1) <= 300
          for c in _chunks), str([len(c) for c in _chunks]))
check("chunking still honours the word cap",
      all(len(c) <= 8 for c in tl.chunk_by_width(["a"] * 30, _M, 900, 8)))
check("chunking loses no words",
      [i for c in _chunks for i in c] == list(range(len(_long))))

# A single word wider than the frame cannot be chunked away.
_huge = tl.chunk_by_width(["x" * 200], _M, usable=300, max_words=8)
check("an over-wide single word gets its own chunk rather than vanishing",
      _huge == [[0]], str(_huge))
_hl = tl.solve_line(["x" * 200], _M, usable=300, base_rtl=False)
check("an over-wide word is centred, overflowing symmetrically",
      abs(_hl.boxes[0].x - (300 - 2000) / 2) < 1e-6, str(_hl.boxes[0].x))

# The active capsule reaches PILL_PAD_X past each side of its word. With only
# a measured space between words it covered the start of the neighbour — seen
# on a real 4K Arabic render once the font scale stopped inflating every gap.
# Checked as geometry: no capsule may intersect any OTHER word's box.
from qatf.core.constants import PILL_PAD_X as _PAD  # noqa: E402

_gap = 2 * _PAD
for _base_rtl, _ws in ((False, ["ab", "cd", "ef", "gh"]), (True, _AR)):
    _ln = tl.solve_line(_ws, _M, usable=900, base_rtl=_base_rtl, min_gap=_gap)
    _hits = [(a.text, b.text) for a in _ln.boxes for b in _ln.boxes if a is not b
             and a.x - _PAD < b.x + b.width and b.x < a.x + a.width + _PAD]
    check(f"no pill reaches into a neighbouring word ({'rtl' if _base_rtl else 'ltr'})",
          not _hits, str(_hits))
_ln = tl.solve_line(["ab", "cd", "ef", "gh"], _M, usable=900, base_rtl=False)
check("...and the check can fail: one bare space lets the pill overlap",
      any(a.x - _PAD < b.x + b.width and b.x < a.x + a.width + _PAD
          for a in _ln.boxes for b in _ln.boxes if a is not b)
      or _M.advance(" ") >= _gap,
      f"space={_M.advance(' ')}")
# chunk_by_width must budget the same gap, or a line it judged to fit
# overflows when solve_line spaces it out.
_cw = ["abcd"] * 12
for _chunk in tl.chunk_by_width(_cw, _M, usable=300, max_words=12, min_gap=_gap):
    _sl = tl.solve_line([_cw[i] for i in _chunk], _M, usable=300, base_rtl=False,
                        min_gap=_gap)
    check(f"a chunk of {len(_chunk)} fits once spaced with the same gap",
          _sl.width <= 300 or len(_chunk) == 1, f"width={_sl.width}")

section("ass generation, continued")
for tmp in (path, braced):
    tmp.unlink(missing_ok=True)

section("font availability — the fc-list preflight warning")
# The rendering host is usually the Docker image, so a font the CALLER has and
# the server does not is the failure mode. libass substitutes silently, which is
# how fifty clips ship in the wrong typeface. None must mean "cannot tell".
_real_run = captions.subprocess.run


def _fake_fc(stdout: str = "", returncode: int = 0, boom: Exception | None = None):
    """Swap in a fake fc-list and clear the cache. Returns the recorded calls."""
    calls: list = []

    def fake(cmd, **kwargs):
        calls.append(cmd)
        if boom is not None:
            raise boom
        return types.SimpleNamespace(stdout=stdout, returncode=returncode)

    captions.subprocess.run = fake
    captions.installed_fonts.cache_clear()
    return calls


FAMILIES = "Geeza Pro,آل بيان\nDejaVu Sans\nNoto Naskh Arabic,نوتو نسخ\n"

_calls = _fake_fc(FAMILIES)
check("fc-list output is parsed into families",
      captions.installed_fonts() == frozenset({
          "geeza pro", "آل بيان", "dejavu sans", "noto naskh arabic", "نوتو نسخ"}),
      str(captions.installed_fonts()))
check("an installed family is found", captions.font_available("Geeza Pro") is True)
check("lookup ignores case", captions.font_available("geeza PRO") is True)
check("a comma-separated alias counts as installed",
      captions.font_available("نوتو نسخ") is True)
check("a missing family is reported missing",
      captions.font_available("Traditional Arabic") is False)
check("fc-list is spawned once per process, not once per lookup",
      len(_calls) == 1, str(_calls))

_fake_fc(FAMILIES)
check("an installed font produces no warning",
      captions.font_warning("Geeza Pro") is None)
_note = captions.font_warning("Traditional Arabic")
check("a missing font warns, names the face, and says libass will substitute",
      _note is not None and "Traditional Arabic" in _note and "fallback" in _note,
      str(_note))

# The lookup must ask about safe_font(name) — the string that actually reaches
# the Style: line — not the raw argument.
_fake_fc("Geeza Pro\n")
check("the sanitised name is what gets looked up, not the raw one",
      captions.font_available("Geeza Pro\nStyle: evil") is False
      and captions.font_available("  Geeza   Pro  ") is True)

# No fontconfig is NOT a missing font. Warning because the *checker* is absent
# is how a warning gets trained out of people.
_fake_fc(boom=FileNotFoundError("fc-list"))
check("no fontconfig means cannot tell", captions.installed_fonts() is None)
check("no fontconfig leaves availability unknown",
      captions.font_available("Traditional Arabic") is None)
check("no fontconfig emits NO warning — the check is skipped",
      captions.font_warning("Traditional Arabic") is None)

_fake_fc(returncode=1)
check("fc-list failing is cannot tell, not missing",
      captions.installed_fonts() is None
      and captions.font_warning("Traditional Arabic") is None)

_fake_fc(boom=captions.subprocess.TimeoutExpired("fc-list", captions.FC_LIST_TIMEOUT))
check("fc-list hanging is cannot tell, not missing",
      captions.installed_fonts() is None
      and captions.font_warning("Traditional Arabic") is None)

captions.subprocess.run = _real_run
captions.installed_fonts.cache_clear()

section("caption tracks — stage 2' parsing")
# A caption track gives ONE INSTANT PER TOKEN and no word ends. Everything here
# pins that distinction, because the whole safety of the feature rests on it:
# a bounded end treated as a measured one puts the cut 0.35s past the point the
# next word already started.
_CAP = (Path(__file__).parent / "fixtures" / "captions-ar.json3").read_text(encoding="utf-8")

_cap_words = subs.parse_json3(_CAP)          # parsed from TEXT, not a dict
check("blank segments and aAppend padding are dropped",
      [w.text for w in _cap_words] ==
      ["السلام", "عليكم", "يا", "أصدقاء", "واحد", "اثنين", "خلاص"],
      str([w.text for w in _cap_words]))
check("a first segment with no tOffsetMs means offset zero, not missing data",
      _cap_words[0].start == 1.0, str(_cap_words[0]))
check("offsets are relative to their event's start",
      _cap_words[1].start == 1.4 and _cap_words[2].start == 1.9,
      str([w.start for w in _cap_words[:3]]))
check("the window-definition event (no segs) contributes nothing",
      len(_cap_words) == 7, str(len(_cap_words)))

# The property the whole design turns on.
check("every word END is the NEXT word's start — a bound, never a measurement",
      all(_cap_words[i].end == _cap_words[i + 1].start
          for i in range(len(_cap_words) - 1)),
      str([(w.start, w.end) for w in _cap_words[:4]]))
check("the final token is the only guess, and it is bounded by LAST_TOKEN_SPAN",
      _cap_words[-1].end - _cap_words[-1].start == subs.LAST_TOKEN_SPAN
      and subs.LAST_TOKEN_SPAN <= 2.0)
check("no word has a zero or inverted span",
      all(w.end > w.start for w in _cap_words))

check("to_transcript brands the timings as captions",
      subs.to_transcript(_CAP, "ar").timing_source == "captions")
check("a caption transcript claims no device — it ran on none",
      subs.to_transcript(_CAP, "ar").device is None)

# A HAND-UPLOADED track is one segment per line with no offsets anywhere. It
# gives line-level timing, which stage 4 cannot cut on, and must be refused
# rather than imported as a transcript whose every word shares one instant.
_LINE_LEVEL = {"events": [
    {"tStartMs": 0, "dDurationMs": 2000, "segs": [{"utf8": "كلام كتير في سطر واحد"}]},
    {"tStartMs": 2000, "dDurationMs": 2000, "segs": [{"utf8": "وسطر تاني كمان"}]},
]}
check("an auto-generated track is recognised as word-level",
      subs.has_word_timings(_CAP) is True)
check("a hand-uploaded line-level track is refused",
      subs.has_word_timings(_LINE_LEVEL) is False)
check("an empty document parses to no words rather than raising",
      subs.parse_json3({"events": []}) == [])
check("a non-finite event start is skipped, not propagated",
      subs.parse_json3({"events": [
          {"tStartMs": float("nan"), "segs": [{"utf8": "x"}]},
          {"tStartMs": 500, "segs": [{"utf8": "y"}]}]}) ==
      [Word("y", 0.5, 0.5 + subs.LAST_TOKEN_SPAN)])

section("SRT text and audio alignment")
_srt = ("1\r\n00:00:01,200 --> 00:00:03,800\r\n<i>أهلًا</i>\r\nبكم\r\n\r\n"
        "2\r\n00:00:04.000 --> 00:00:05.250\r\nOne &amp; two.")
_cues = [srt.Cue(1.2, 3.8, "أهلًا بكم"), srt.Cue(4, 5.25, "One & two.")]
for _encoding in ("utf-8", "utf-8-sig", "utf-16"):
    check(f"SRT multiline text and formatting ({_encoding})",
          srt.parse(_srt.encode(_encoding)) == _cues)
for _why, _bad_srt in [
    ("empty", b""),
    ("encoding", b"\x80"),
    ("bad clock", b"1\n00:61:00,000 --> 00:62:00,000\nhey"),
    ("backwards", b"00:00:05,000 --> 00:00:02,000\nhey"),
    ("overlap", _srt.replace("00:00:04.", "00:00:03.").encode()),
    ("no text", b"00:00:05,000 --> 00:00:06,000\n<i></i>"),
    ("past the audio window", b"00:00:00,000 --> 00:00:31,000\nhey"),
    ("missing separator", _srt.replace("\r\n\r\n", "\r\n").encode()),
]:
    raises(f"SRT rejects {_why}", errors.InvalidSrt, srt.parse, _bad_srt)
raises("SRT has a separate byte limit", errors.UploadTooLarge, srt.parse,
       b"x" * (srt.MAX_BYTES + 1))
_aligned = [{"text": "أهلًا بكم", "words": [
    {"word": " أهلًا", "start": 1.48, "end": 1.98},
    {"word": " بكم", "start": 2.16, "end": 2.38},
]}]
check("SRT retains the measured acoustic gaps and unequal word spans",
      srt._words(_aligned, 1.2, 3.8) == [Word("أهلًا", 1.48, 1.98), Word("بكم", 2.16, 2.38)])
_aligned[0]["words"].pop()
raises("no silent loss of supplied words", errors.InvalidSrt, srt._words,
       _aligned, 1.2, 3.8)

section("the snap tail depends on where the timings came from")
# The single rule that keeps option C honest.
check("measured ends keep the full tail", cuts.tail_for("asr") == 0.35)
check("bounded ends get no tail at all", cuts.tail_for("captions") == 0.0)
check("an unknown or missing source is treated as measured — old cache rows "
      "predate the field and every one of them came from Whisper",
      cuts.tail_for(None) == 0.35 and cuts.tail_for("") == 0.35
      and cuts.tail_for("something-new") == 0.35)

_cw = [Word("a", 1.0, 2.0), Word("b", 2.0, 3.0), Word("c", 3.0, 4.0)]
_bounded = cuts.snap(Clip(1.2, 2.9, "t"), _cw, tail=cuts.tail_for("captions"))
_measured = cuts.snap(Clip(1.2, 2.9, "t"), _cw, tail=cuts.tail_for("asr"))
check("a bounded cut closes exactly on the boundary, not past it",
      _bounded.end == 3.0, str(_bounded))
check("a measured cut is allowed to run into the silence after the word",
      _measured.end == 3.35, str(_measured))
check("snap stays idempotent with a zero tail — the plan round trip re-snaps "
      "its own output and must not drift",
      cuts.snap(_bounded, _cw, tail=0.0) == _bounded
      and cuts.snap(cuts.snap(_bounded, _cw, tail=0.0), _cw, tail=0.0) == _bounded,
      str(cuts.snap(_bounded, _cw, tail=0.0)))

section("url sources — the fetch trust boundary")
# yt-dlp reads file:// and carries a thousand extractors, so an unvalidated URL
# out of a POST body is a local-file read AND an outbound-request primitive.
for _ok in ("https://youtu.be/j5HVqFaa2Ts",
            "https://www.youtube.com/watch?v=j5HVqFaa2Ts",
            "https://m.youtube.com/watch?v=x",
            "https://music.youtube.com/watch?v=x"):
    check(f"accepted: {_ok[:46]}", fetch.validate_url(_ok) == _ok)

for _bad, _why in [
    ("file:///etc/passwd", "file scheme"),
    ("http://youtube.com/watch?v=x", "plain http"),
    ("https://evil.example/x", "host not on the allowlist"),
    ("https://youtube.com@evil.example/x", "userinfo disguising the real host"),
    ("https://notyoutube.com/x", "prefix that merely looks like the allowlist"),
    ("https://youtube.com.evil.net/x", "suffix attack a .endswith check would pass"),
    ("https://youtube.com:8080/x", "a port aims the request elsewhere"),
    ("https://youtube.com/x\nHost: evil", "control character"),
    ("", "empty"),
]:
    raises(f"refused ({_why})", UnsupportedSourceUrl, fetch.validate_url, _bad)

check("a refusal never echoes the rejected url back",
      all("evil" not in str(exc) for exc in [
          _capture(UnsupportedSourceUrl, fetch.validate_url,
                   "https://youtube.com@evil.example/x"),
          _capture(UnsupportedSourceUrl, fetch.validate_url,
                   "https://evil.example/x")]))

check("is_url tells a URL from a path", fetch.is_url("https://youtu.be/x") is True)
check("a Windows drive letter is a PATH, not a scheme",
      fetch.is_url(r"C:\videos\talk.mov") is False)
check("a bare relative path is not a url", fetch.is_url("talks/keynote.mov") is False)

section("caption languages — yt-dlp fullmatches each entry as a REGEX, not a glob")
# yt-dlp's `orderedSet_from_options` runs `re.compile(val, re.I).fullmatch` over
# the available track list, so a glob-shaped entry is not a loose match — it is a
# crash inside `extract_info`, which takes the VIDEO download down with it, not
# just the captions. `*-orig` ("nothing to repeat at position 0") cost three
# failed jobs whose only report was "could not fetch the video: ValueError".
#
# The language-less branch is the one that had never executed: with a language
# given, both entries are literal strings that happen to be valid regexes, so
# every earlier end-to-end run took the working path.
_TRACKS = ["ar", "ar-orig", "en", "en-orig", "en-US", "fr", "es-419"]


def _compiles(pattern: str) -> bool:
    try:
        re.compile(pattern)
    except re.error:
        return False
    return True


def _yt_dlp_selects(langs: list[str], available: list[str]) -> list[str]:
    """What yt-dlp's `orderedSet_from_options(..., use_regex=True)` would keep."""
    return [t for L in langs for t in available if re.compile(L, re.I).fullmatch(t)]


for _lang, _want in [(None, "ar-orig"), ("ar", "ar-orig"), ("en", "en-orig")]:
    _langs = fetch.caption_languages(_lang)
    _bad = [L for L in _langs if not _compiles(L)]
    check(f"every entry for language={_lang!r} compiles as a regex",
          not _bad, f"{_langs} -> uncompilable: {_bad}")
    check(f"language={_lang!r} still selects the original ASR track",
          _want in _yt_dlp_selects(_langs, _TRACKS) if not _bad else False,
          str(_langs))

# The whole reason `-orig` is asked for first: YouTube publishes the ASR output
# as `ar-orig` alongside ~200 machine translations, one of which is also `ar`.
_any_orig = fetch.caption_languages(None)
check("with no language given, only ORIGINAL tracks match — never a translation",
      all(t.endswith("-orig") for t in _yt_dlp_selects(_any_orig, _TRACKS))
      if all(_compiles(L) for L in _any_orig) else False,
      str(_yt_dlp_selects(_any_orig, _TRACKS)) if all(
          _compiles(L) for L in _any_orig) else "did not compile")

# The API constrains `language` to a tag shape; the CLI does not, so a regex
# metacharacter reaches this function raw. It must be refused AS OUR OWN
# malformed request (422) and never dressed as the far end refusing us (502) —
# `caption_languages` is called while building the options dict, outside
# `download`'s blanket except, so the class survives to the caller.
for _meta in ("(", "*", "[", "a["):
    raises(f"a regex metacharacter in language is refused ({_meta!r})",
           CaptionLanguageInvalid, fetch.caption_languages, _meta)

# The QUIET half, and the worse one. These all compile, so a compile-only check
# waves them through: `.*` fullmatches every published track, so stage 2' would
# caption from one of ~200 machine translations instead of the original ASR —
# wrong words AND wrong cut points, with nothing in any log to say so.
for _wild in (".*", ".*-orig", "ar|en", "a.", "[a-z][a-z]"):
    raises(f"a language that would match tracks it should not is refused "
           f"({_wild!r})", CaptionLanguageInvalid, fetch.caption_languages, _wild)

for _tag in ("ar", "en", "pt-BR", "es-419", "zh-Hant"):
    check(f"a real language tag is still accepted ({_tag!r})",
          fetch.caption_languages(_tag) == [f"{_tag}-orig", _tag])

# One rule, one definition. The wire contract and the enforcement must not be
# able to drift apart: a schema LOOSER than the pipeline turns a documented,
# accepted value into a job that 202s and then dies on a worker thread, and a
# schema STRICTER than the pipeline refuses input the pipeline would have taken.
# Source text, not an import — smoke_pipeline.py may not pull in pydantic.
_SCHEMAS = (Path(__file__).resolve().parent.parent
            / "qatf" / "api" / "schemas.py").read_text(encoding="utf-8")
check("the language pattern is defined once, in core, and referenced by the schema",
      "LANGUAGE_TAG_PATTERN" in _SCHEMAS and "[A-Za-z]{2,3}" not in _SCHEMAS,
      "schemas.py has re-hardcoded the pattern instead of importing it")

check("the refusal names the allowed shape and never echoes the tag back",
      all(_meta not in str(_capture(CaptionLanguageInvalid,
                                    fetch.caption_languages, _meta))
          for _meta in ("(", "[")))

section("stage 0 download progress — the yt-dlp hook")
# A merged DASH fetch downloads the video stream and the audio stream as two
# SEPARATE files, and `downloaded_bytes` restarts at zero for the second. That
# is the whole reason this is a stateful hook rather than a dict lookup: a
# naive percentage runs 0->100 twice and reads as a bug.
_seen: list[fetch.FetchProgress] = []
_hook = fetch.progress_hook(_seen.append)

_hook({"status": "downloading", "filename": "source.f299.mp4",
       "downloaded_bytes": 1024, "total_bytes": 4096})
check("a downloading event reports bytes and total",
      (_seen[-1].downloaded_bytes, _seen[-1].total_bytes) == (1024, 4096),
      repr(_seen[-1]))
check("the first file is index 1, not 0", _seen[-1].file_index == 1)

_hook({"status": "downloading", "filename": "source.f299.mp4",
       "downloaded_bytes": 4096, "total_bytes": 4096})
check("more events for the same file do not advance the index",
      _seen[-1].file_index == 1, repr(_seen[-1]))

check("a downloading reading is not final", _seen[-1].final is False)

_hook({"status": "error", "filename": "source.f299.mp4"})
check("an error status reports nothing", len(_seen) == 2)

# The last `downloading` event before a file completes is usually dropped by the
# consumer's write throttle, so without this the job record would sit forever
# showing a stale "412 MB of 1.1 GB" on a download that finished. A stale number
# is worse than none: it looks authoritative.
_hook({"status": "finished", "filename": "source.f299.mp4",
       "downloaded_bytes": 4096, "total_bytes": 4096})
check("a finished event reports a closing reading",
      len(_seen) == 3 and _seen[-1].downloaded_bytes == 4096, repr(_seen[-1]))
check("and marks it final, so a throttle cannot drop it",
      _seen[-1].final is True, repr(_seen[-1]))
check("finishing a file does not advance the index past it",
      _seen[-1].file_index == 1, repr(_seen[-1]))

_hook({"status": "downloading", "filename": "source.f140.m4a",
       "downloaded_bytes": 512, "total_bytes": 3072})
check("the DASH audio file is index 2, so the byte reset is explained",
      (_seen[-1].file_index, _seen[-1].downloaded_bytes) == (2, 512),
      repr(_seen[-1]))

# The order a real captioned fetch produces — seen live on a 3.2 GB job: the
# caption track lands first and goes through this same hook. Counted, it made
# the video "file 2" and its few-KB total overwrote the video's on the record.
_cap: list[fetch.FetchProgress] = []
_cap_hook = fetch.progress_hook(_cap.append)
_cap_hook({"status": "downloading", "filename": "src/source.ar-orig.json3.part",
           "downloaded_bytes": 900, "total_bytes": 173_000})
_cap_hook({"status": "finished", "filename": "src/source.ar-orig.json3",
           "downloaded_bytes": 173_000, "total_bytes": 173_000})
check("a caption file reports no progress — it is not a part of the video",
      _cap == [], repr(_cap))
_cap_hook({"status": "downloading", "filename": "src/source.f571.mp4.part",
           "downloaded_bytes": 1024, "total_bytes": 3_409_306_830})
check("so the video after it is still file 1",
      len(_cap) == 1 and _cap[-1].file_index == 1, repr(_cap))
_cap_hook({"status": "downloading", "filename": "src/source.f140.m4a.part",
           "downloaded_bytes": 0, "total_bytes": 50_000_000})
check("and the audio stream file 2",
      _cap[-1].file_index == 2, repr(_cap[-1]))

_est: list[fetch.FetchProgress] = []
fetch.progress_hook(_est.append)({
    "status": "downloading", "filename": "a.mp4",
    "downloaded_bytes": 10, "total_bytes_estimate": 99.5})
check("an estimate stands in when total_bytes is absent",
      _est[-1].total_bytes == 99, repr(_est[-1]))

_none: list[fetch.FetchProgress] = []
fetch.progress_hook(_none.append)({
    "status": "downloading", "filename": "a.mp4", "downloaded_bytes": 10})
check("no size anywhere means total is None, never a guess",
      _none[-1].total_bytes is None, repr(_none[-1]))

# yt-dlp calls the hook INSIDE its download loop, so an exception raised here
# propagates and kills the fetch. A progress report must never cost the video.
def _explode(_reading):
    raise RuntimeError("the store is gone")

_boom = fetch.progress_hook(_explode)
try:
    _boom({"status": "downloading", "filename": "a.mp4", "downloaded_bytes": 1})
    _escaped: BaseException | None = None
except BaseException as _exc:                         # noqa: BLE001 — that IS the check
    _escaped = _exc
check("a failing callback cannot kill the download", _escaped is None, repr(_escaped))

section("thumbnails: bytes from a caller")
# A promo's end card shows a picture somebody uploaded or YouTube served, so
# nothing downstream may open the original: what is kept is qatf's own JPEG.
_PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 24
_JPG = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00" + b"\x00" * 24
_WEBP = b"RIFF\x24\x00\x00\x00WEBPVP8 " + b"\x00" * 24
check("the picture type is read from the bytes",
      [thumbnail.sniff(d) for d in (_PNG, _JPG, _WEBP)] == ["png", "jpeg", "webp"])
for _why, _junk in [("nothing", b""), ("text", b"#EXTM3U\nfile:///etc/passwd\n"),
                    ("an mp4", b"\x00\x00\x00\x20ftypisom" + b"\x00" * 24),
                    ("a wav, which is RIFF too", b"RIFF\x24\x00\x00\x00WAVEfmt "),
                    ("half a png signature", _PNG[:5])]:
    check(f"not a picture: {_why}", thumbnail.sniff(_junk) is None)

_dest = Path("d") / "out.jpg"
for _kind, _demuxer, _decoder in [("png", "png_pipe", "png"), ("jpeg", "jpeg_pipe", "mjpeg"),
                                  ("webp", "webp_pipe", "webp")]:
    _cmd = thumbnail.normalise_cmd(Path("in"), _dest, _kind)
    _in = _cmd[:_cmd.index("-i")]
    check(f"{_kind}: ffmpeg is told the format and may open files only",
          _in[_in.index("-f") + 1] == _demuxer and _in[_in.index("-c:v") + 1] == _decoder
          and _in[_in.index("-protocol_whitelist") + 1] == "file", str(_cmd))
    check(f"{_kind}: pixels, memory and time are all bounded before the input",
          {"-max_pixels", "-max_alloc", "-timelimit"} <= set(_in), str(_cmd))
_out = _cmd[_cmd.index("-i") + 2:]
_vf = _out[_out.index("-vf") + 1]
check("one frame, no metadata, a JPEG, written to dest",
      _out[_out.index("-frames:v") + 1] == "1"
      and _out[_out.index("-map_metadata") + 1] == "-1"
      and _out[_out.index("-f") + 1] == "mjpeg" and _cmd[-1] == str(_dest), str(_out))
check("scaled to fit the box and never up",
      "min(1280,iw)" in _vf and "min(720,ih)" in _vf
      and "force_original_aspect_ratio=decrease" in _vf, _vf)
check("transparency is put on black, then the JPEG pixel format",
      "premultiply=inplace=1" in _vf and _vf.endswith("format=yuvj420p"), _vf)


_said: list[str] = []


def _store(data: bytes, folder: Path, fake):
    """(result or exception, file names left) of one `store` with ffmpeg faked. What it
    logged is in `_said`."""
    _said.clear()
    saved_log, thumbnail.log = thumbnail.log, _said.append
    saved, thumbnail.run = thumbnail.run, fake
    try:
        result = thumbnail.store(data, folder)
    except Exception as exc:                          # noqa: BLE001 — returned to the check
        result = exc
    finally:
        thumbnail.run, thumbnail.log = saved, saved_log
    return result, sorted(p.name for p in folder.glob("*"))


def _ff_ok(cmd):
    check("ffmpeg reads the caller's bytes from a file of ours",
          Path(cmd[cmd.index("-i") + 1]).read_bytes() == _PNG)
    Path(cmd[-1]).write_bytes(b"new jpeg")


def _ff_fails(cmd):
    Path(cmd[-1]).write_bytes(b"half")                # ffmpeg can die part-way through
    raise errors.CommandFailed(f"command failed: {cmd}\nsecret stderr")


def _ff_missing(cmd):
    raise errors.FFmpegNotFound("ffmpeg not found on PATH")


def _ff_never(cmd):
    raise AssertionError("ffmpeg must not run")


with tempfile.TemporaryDirectory() as _td:
    _dir = Path(_td) / "source"
    check("no thumbnail yet", thumbnail.path_for(_dir) is None)
    _res, _left = _store(_PNG, _dir, _ff_ok)
    check("the folder is made, and only the JPEG stays in it",
          _res == _dir / "thumbnail.jpg" and _left == ["thumbnail.jpg"], f"{_res} {_left}")
    check("path_for finds it", thumbnail.path_for(_dir) == _dir / "thumbnail.jpg")
    for _why, _data, _fake, _kind in [
        ("ffmpeg failing", _PNG, _ff_fails, errors.ThumbnailInvalid),
        ("ffmpeg writing nothing", _PNG, lambda cmd: None, errors.ThumbnailInvalid),
        ("ffmpeg writing an empty file", _PNG,
         lambda cmd: Path(cmd[-1]).write_bytes(b""), errors.ThumbnailInvalid),
        ("ffmpeg missing, which is not the picture's fault", _PNG, _ff_missing,
         errors.FFmpegNotFound),
        ("not a picture", b"hello there", _ff_never, errors.ThumbnailInvalid),
        ("one byte too many", _PNG + b"\0" * (10 * 1024 * 1024 + 1 - len(_PNG)), _ff_never,
         errors.UploadTooLarge),
    ]:
        _res, _left = _store(_data, _dir, _fake)
        check(f"{_why}: {_kind.__name__}", type(_res) is _kind, repr(_res))
        check(f"{_why}: the good thumbnail stays and nothing else does",
              _left == ["thumbnail.jpg"]
              and (_dir / "thumbnail.jpg").read_bytes() == b"new jpeg", str(_left))
        check(f"{_why}: the message names no path, bytes or stderr",
              not any(t in str(_res) for t in (_td, "secret", "hello", "command")), str(_res))
    check("exactly the limit is accepted",
          _store(_PNG + b"\0" * (10 * 1024 * 1024 - len(_PNG)), _dir,
                 lambda cmd: Path(cmd[-1]).write_bytes(b"x"))[0] == _dir / "thumbnail.jpg")

    def _ff_says(stderr):
        def fake(cmd):
            raise errors.CommandFailed(f"command failed: ffmpeg -i {_td}\n{stderr}")
        return fake

    for _why, _stderr, _want in [
        ("its first line", "[png @ 0x5f] chunk too big\nsecond line", "chunk too big"),
        ("cut short", "y" * 5000, "yyy"),
        ("without control characters", "bad\x1b[2Jdata", "bad"),
        ("or that there is none", "", "no reason"),
    ]:
        _res, _ = _store(_PNG, _dir, _ff_says(_stderr))
        check(f"the operator is told ffmpeg's reason: {_why}",
              len(_said) == 1 and _want in _said[0] and len(_said[0]) < 300
              and _said[0].isprintable() and not any(
                  t in _said[0] for t in ("second", "0x5f", _td)), str(_said)[:400])
        check("and the caller only that it is no picture",
              str(_res) == "the thumbnail could not be read as a picture", str(_res))
    _store(_PNG, _dir, lambda cmd: None)
    check("a picture ffmpeg passes over in silence is a line too", len(_said) == 1, str(_said))

section("thumbnails: from stage 0")


def _fetch(files: list[str], written: list[str] = (), **kwargs):
    """`download` with yt-dlp faked: it leaves `files`, and reports `written` as
    the thumbnails it finished. Returns (Fetched or exception, options)."""
    seen: dict = {}

    class _YDL:
        def __init__(self, options):
            seen.update(options)

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def extract_info(self, url, download):
            folder = Path(seen["outtmpl"]).parent
            for name in files:
                (folder / name).write_bytes(b"x")
            return {"id": "v", "title": "t", "thumbnails": [
                {"id": "none"}, *({"filepath": str(folder / n)} for n in written)]}

    saved = fetch.ytdlp_module
    fetch.ytdlp_module = lambda: types.SimpleNamespace(YoutubeDL=_YDL)
    try:
        with tempfile.TemporaryDirectory() as td:
            return fetch.download("https://youtu.be/x", Path(td), **kwargs), seen
    except errors.SourceNotFetchable as exc:
        return exc, seen
    finally:
        fetch.ytdlp_module = saved


_got, _opts = _fetch(["source.mp4"])
check("a thumbnail is not asked for by default",
      "writethumbnail" not in _opts and _got.thumbnail is None)
for _ext in ("jpg", "png", "webp"):
    _files = [f"source.{_ext}", "source.ar-orig.json3", "source.webm"]
    _got, _opts = _fetch(_files, [f"source.{_ext}"], want_thumbnail=True)
    check(f"a .{_ext} thumbnail, the video and the captions are told apart",
          _opts.get("writethumbnail") is True
          and [p.name for p in (_got.thumbnail, _got.captions, _got.video)] == _files,
          str(_got))
_got, _ = _fetch(["source.mp4"], want_thumbnail=True)
check("a video whose thumbnail failed is still fetched",
      _got.video.name == "source.mp4" and _got.thumbnail is None)
_got, _ = _fetch(["source.mp4", "source.jpg", "source.webp"], ["source.webp"],
                 want_thumbnail=True)
check("a half-downloaded thumbnail is not taken for the finished one",
      _got.thumbnail.name == "source.webp")
_got, _ = _fetch(["source.image", "source.mp4"], ["source.image"], want_thumbnail=True)
check("a thumbnail with an extension we do not know is not taken for the video",
      getattr(_got, "video", Path("none")).name == "source.mp4", str(_got))
check("a thumbnail alone is not a video",
      isinstance(_fetch(["source.jpg"], ["source.jpg"], want_thumbnail=True)[0],
                 errors.SourceNotFetchable))

section("ffmpeg binary resolution")
# For hosts where ffmpeg exists but is not on PATH. Overriding the binary is
# safer than rewriting PATH: a bad PATH takes every other tool down with it.
_saved = {k: os.environ.get(k) for k in ("QATF_FFMPEG", "QATF_FFPROBE")}
# clear BOTH, or the result depends on whatever the caller's shell exports —
# this was silently environment-dependent until settings.local.json started
# setting QATF_FFPROBE and the assertion below began failing
for _k in _saved:
    os.environ.pop(_k, None)
check("bare name used when unset", utils.binary("ffmpeg") == "ffmpeg")
os.environ["QATF_FFMPEG"] = r"C:\tools\ffmpeg.exe"
check("override honoured", utils.binary("ffmpeg") == r"C:\tools\ffmpeg.exe")
check("only the overridden binary is rewritten",
      utils.binary("ffprobe") == "ffprobe" and utils.binary("python") == "python")
os.environ["QATF_FFMPEG"] = ""
check("empty override falls back to PATH lookup", utils.binary("ffmpeg") == "ffmpeg")
for k, v in _saved.items():
    if v is None:
        os.environ.pop(k, None)
    else:
        os.environ[k] = v

section("word fixups")
# Last-resort substitutions for errors the vocabulary will not take. The
# critical invariant: text changes, timing does not — otherwise a spelling fix
# would silently move a cut.
fx = fixups.parse("""
# comment
بايسون = بايثون
مسلا -> مثلا

blank line above, and this line has no separator
""")
check("parses = and -> forms", fx == {"بايسون": "بايثون", "مسلا": "مثلا"}, str(fx))
check("comments and junk ignored", "blank" not in " ".join(fx))

fw = [Word("بايسون", 1.0, 1.4), Word("مسلا.", 2.0, 2.4), Word("سليم", 3.0, 3.4)]
before = [(w.start, w.end) for w in fw]
fixed, n = fixups.apply(fw, fx)
check("substitution applied", fixed[0].text == "بايثون")
check("trailing punctuation preserved", fixed[1].text == "مثلا.", fixed[1].text)
check("untouched words left alone", fixed[2].text == "سليم")
check("count reported", n == 2, str(n))
check("TIMINGS UNCHANGED — a spelling fix must never move a cut",
      [(w.start, w.end) for w in fixed] == before)
check("empty mapping is a no-op", fixups.apply(fw, {})[1] == 0)

section("per-word corrections")
# The case fixups structurally cannot reach: `من` is correct almost everywhere
# it appears, so a global substitution to `مين` would wreck the file. Corrections
# are keyed by position instead. Same invariant as fixups, enforced harder —
# diff() refuses a submission that changes anything but text.
base = [Word("هو", 204.11, 204.29), Word("من", 204.29, 204.58),
        Word("قال", 204.58, 204.91), Word("من", 210.0, 210.3)]


def _copy(ws: list[Word]) -> list[Word]:
    return [Word(w.text, w.start, w.end) for w in ws]


corrected = _copy(base)
corrected[1].text = "مين"
found = edits.diff(base, corrected)
check("diff finds the one changed word",
      len(found) == 1 and found[0].index == 1, str(found))
check("diff records what it replaced, as a drift guard",
      found[0].was == "من" and found[0].text == "مين")
check("an identical submission produces no corrections", edits.diff(base, _copy(base)) == [])

raises("adding a word is refused", TranscriptStructureChanged,
       edits.diff, base, [*_copy(base), Word("x", 300.0, 300.5)])
raises("removing a word is refused", TranscriptStructureChanged,
       edits.diff, base, _copy(base)[:-1])
retimed = _copy(base)
retimed[1].start = 204.10
raises("MOVING A TIMING IS REFUSED — the core invariant, at the boundary",
       TranscriptStructureChanged, edits.diff, base, retimed)
# every comparison against NaN is False, so a difference test alone lets it
# through as "unchanged" — finiteness has to be checked first
nan_timed = _copy(base)
nan_timed[1].start = float("nan")
raises("a NaN timing is refused, not silently treated as unchanged",
       TranscriptStructureChanged, edits.diff, base, nan_timed)
inf_timed = _copy(base)
inf_timed[1].end = float("inf")
raises("an infinite timing is refused", TranscriptStructureChanged,
       edits.diff, base, inf_timed)

target = _copy(base)
timings_before = [(w.start, w.end) for w in target]
applied_words, applied, stale = edits.apply(target, found)
check("correction applied at its index", applied_words[1].text == "مين")
check("the same word elsewhere is untouched — this is why fixups cannot do it",
      applied_words[3].text == "من")
check("count reported", applied == 1 and stale == [])
check("TIMINGS UNCHANGED — a correction must never move a cut",
      [(w.start, w.end) for w in applied_words] == timings_before)

# the transcript moved underneath the overlay: re-transcribed at a different
# whisper size, indices shifted. Applying anyway would corrupt word 1 silently.
shifted = [Word("حاجة", 204.11, 204.29), Word("تانية", 204.29, 204.58)]
_, applied, stale = edits.apply(shifted, found)
check("a correction whose word moved goes stale, not applied",
      applied == 0 and len(stale) == 1 and shifted[1].text == "تانية")
_, _, stale = edits.apply(_copy(base), [edits.Edit(index=99, was="x", text="y")])
check("an out-of-range index goes stale rather than raising", len(stale) == 1)
check("re-applying is idempotent", edits.apply(applied_words, found)[1] == 0)
check("no corrections is a no-op", edits.apply(_copy(base), [])[1] == 0)

roundtrip = edits.from_dicts(edits.to_dicts(found))
check("overlay round trip is lossless", roundtrip == found)
check("bare list accepted too — the file is meant to be hand-edited",
      edits.from_dicts([{"index": 1, "text": "مين"}])[0].text == "مين")
check("junk entries skipped, not fatal", edits.from_dicts([{"nope": 1}]) == [])

section("cache path is not caller-controlled")
# `language` is a free-form field on a POST body and lands in the cache
# FILENAME. Unsanitised, "../../../x" escapes the work directory and write_cache
# mkdirs the parent and writes there — an arbitrary file write.
_work = Path("srv/data/job/.work").resolve()
for _lang in ["../../../../tmp/pwned", "a/../../b", "..\\..\\x", "/etc/cron.d/x"]:
    check(f"language {_lang!r} cannot escape the work dir",
          asr.cache_path(_work, "large-v3", _lang).resolve().is_relative_to(_work),
          str(asr.cache_path(_work, "large-v3", _lang)))
check("model size cannot escape either",
      asr.cache_path(_work, "../../evil", "ar").resolve().is_relative_to(_work))
check("a real language code still keys the same file — no cache invalidated",
      asr.cache_path(_work, "large-v3", "ar").name == "words-large-v3-ar.json",
      asr.cache_path(_work, "large-v3", "ar").name)
check("no language keys the plain name",
      asr.cache_path(_work, "large-v3", None).name == "words-large-v3-auto.json")
# WhisperModel takes a "size OR path": an unrecognised name is fetched from
# HuggingFace and its weights parsed by CTranslate2.
check("the default model is in the allowlist", "large-v3" in asr.MODEL_SIZES)
check("a repo id is not", "evil-user/backdoored-ct2" not in asr.MODEL_SIZES)

section("ass injection — caption text is not trusted input")
# `fixups` values arrive in a POST /jobs body and any word can be rewritten via
# PUT /jobs/{id}/transcript, so Word.text is caller-controlled. ASS is
# line-oriented: a newline ends the Dialogue: line and the remainder is parsed
# as a directive — including a [Fonts] block, which libass decodes and hands to
# the font engine.
payload = "hi\n[Fonts]\nfontname: evil.ttf\nAAAA"
esc = captions.escape(payload)
check("newlines neutralised in caption text", "\n" not in esc and "\r" not in esc, repr(esc))
check("the injected directive survives only as inert text",
      "[Fonts]" in esc and esc.count("\n") == 0)
check("carriage return neutralised too", "\r" not in captions.escape("a\rb"))
check("NUL removed, not passed through", "\x00" not in captions.escape("a\x00b"))
check("unicode line separators neutralised",
      "\u2028" not in captions.escape("a\u2028b")
      and "\u2029" not in captions.escape("a\u2029b"))
check("braces still escaped", captions.escape("{\\an8}") == "(\\an8)")

inject = Clip(0.0, 4.0, "t")
body = captions.build_ass(
    inject, [Word(payload, 0.5, 1.0), Word("ok", 1.2, 1.6)],
    Path(os.environ.get("TEMP", "/tmp")) / "qatf-inject.ass").read_text(encoding="utf-8")
events = body.split("[Events]")[1]
check("no injected section reached the rendered file",
      "\n[Fonts]" not in body and "\nfontname:" not in body)
cues = [line for line in events.splitlines()
        if line.strip() and not line.startswith("Format:")]
check("every event line is a Dialogue line — nothing broke out of a cue",
      cues and all(line.startswith("Dialogue:") for line in cues),
      str([x for x in cues if not x.startswith("Dialogue:")]))

# the Style: line is comma-delimited, so a comma shifts every field after it
check("comma in a font name cannot shift the Style fields",
      "," not in captions.safe_font("Evil,999,&H000000FF"),
      captions.safe_font("Evil,999,&H000000FF"))
check("newline in a font name cannot inject a directive",
      "\n" not in captions.safe_font("Arial\nStyle: Evil,Arial,999"))
check("font name length bounded", len(captions.safe_font("A" * 500)) == 64)
check("empty font falls back rather than producing a blank field",
      captions.safe_font("  ,,  ") == DEFAULT_FONT, captions.safe_font("  ,,  "))
# The default lived as a literal in six places and four of them were updated
# once, leaving `build_ass` and `safe_font` still emitting Arial into the Style
# line. One constant, and this asserts the callers actually read it.
import inspect as _inspect  # noqa: E402

from qatf.core.constants import PILL_FONT as K_PILL_FONT  # noqa: E402

_font_defaults = {
    "build_ass": _inspect.signature(captions.build_ass).parameters["font"].default,
    "render_all": _inspect.signature(encode.render_all).parameters["font"].default,
    "safe_font": captions.safe_font(""),
}
# Unset is now the rule rather than a literal: `build_ass` and `render_all`
# default to None, and `captions.font_for` alone decides what None means per
# style. That keeps ONE place for each default instead of six literals.
check("render paths default to unset, so the style decides the face",
      _font_defaults["build_ass"] is None and _font_defaults["render_all"] is None,
      str(_font_defaults))
check("safe_font's blank fallback is still the pop default",
      _font_defaults["safe_font"] == DEFAULT_FONT, str(_font_defaults))
check("unset font on the pill style is its own face (Tajawal)",
      captions.font_for("youtube", None) == K_PILL_FONT == "Tajawal")
check("unset font on pop stays on the face its numbers were measured with",
      captions.font_for("pop", None) == DEFAULT_FONT
      and captions.font_for("pop", "   ") == DEFAULT_FONT)
check("a font the caller names is honoured on both styles",
      captions.font_for("youtube", "Noto Kufi Arabic") == "Noto Kufi Arabic"
      and captions.font_for("pop", "Noto Kufi Arabic") == "Noto Kufi Arabic")
check("a normal font name is untouched",
      captions.safe_font("Traditional Arabic") == "Traditional Arabic")
styled = captions.build_ass(
    inject, [Word("hi", 0.5, 1.0)],
    Path(os.environ.get("TEMP", "/tmp")) / "qatf-font.ass",
    font="Arial\nStyle: Evil,Arial,999,&H000000FF").read_text(encoding="utf-8")
check("only one Style line in the rendered header",
      styled.count("\nStyle:") == 1, str(styled.count("\nStyle:")))

section("transcript cache key")
# A different prompt produces a different transcript, so it must be part of the
# key. Otherwise a cache hit serves the old wording and the prompt looks inert.
_w = Path("_tmp_work")
base = asr.cache_path(_w, "large-v3", "ar")
check("no prompt keeps the plain name", base.name == "words-large-v3-ar.json",
      base.name)
p1 = asr.cache_path(_w, "large-v3", "ar", "بايثون فلاتر")
p2 = asr.cache_path(_w, "large-v3", "ar", "different vocabulary")
check("prompt changes the key", p1 != base and p2 != base)
check("different prompts get different keys", p1 != p2)
check("same prompt is stable",
      p1 == asr.cache_path(_w, "large-v3", "ar", "بايثون فلاتر"))
check("empty prompt is treated as no prompt",
      asr.cache_path(_w, "large-v3", "ar", "") == base)
h1 = asr.cache_path(_w, "large-v3", "ar", None, "بايثون فلاتر")
check("hotwords change the key too", h1 != base)
check("hotwords and prompt are distinct axes", h1 != p1,
      "same text as prompt vs as hotwords must not collide")
check("no hotwords is the plain name",
      asr.cache_path(_w, "large-v3", "ar", None, "") == base)

# Whisper shares its 448-token context between the seed and decoding; overrun
# surfaces as an opaque "maximum decoding length must be > 0" from inside
# faster-whisper. Catch it here, where the message can name the cause.
check("a sane vocabulary passes",
      asr.check_seed_budget(None, "بايثون فلاتر جافا") is None)
raises("over-long vocabulary rejected up front", SeedTooLong,
       asr.check_seed_budget, None, "كلمة " * 200)
raises("over-long prompt rejected up front", SeedTooLong,
       asr.check_seed_budget, "x" * 900, None)
check("model and language still in the key",
      asr.cache_path(_w, "small", "ar") != base
      and asr.cache_path(_w, "large-v3", "en") != base)
check("cache_path is cache_key plus .json — one derivation, not two copies",
      asr.cache_path(Path("/w"), "large-v3", "ar", None, "بايثون").name
      == asr.cache_key("large-v3", "ar", None, "بايثون") + ".json")

section("transcript cache — SQLite")
_work = Path(tempfile.mkdtemp(prefix="qatf-tc-"))
_key = asr.cache_key("large-v3", "ar", None, "بايثون فلاتر")
check("the key is the filename stem the old cache used, so every rule already "
      "fought for carries over", _key.startswith("words-large-v3-ar-")
      and len(_key.split("-")[-1]) == 8, _key)
check("a miss is None, not an exception", asr.read_cache(_work, _key) is None)

_t = Transcript(words=[Word("مدار", 0.0, 0.4), Word("المحيطة", 0.4, 0.9)],
                language="ar", language_probability=1.0,
                device="cuda", compute_type="float16")
asr.write_cache(_work, _key, _t)
_back = asr.read_cache(_work, _key)
check("round trip keeps the words", [w.text for w in _back.words] == ["مدار", "المحيطة"])
check("round trip keeps the timings exactly",
      [(w.start, w.end) for w in _back.words] == [(0.0, 0.4), (0.4, 0.9)])
check("round trip keeps the provenance",
      (_back.language, _back.device, _back.compute_type) == ("ar", "cuda", "float16"))
check("a different language is a different key — the --language ar incident",
      asr.cache_key("large-v3", "en") != asr.cache_key("large-v3", "ar"))
check("a different vocabulary is a different key",
      asr.cache_key("large-v3", "ar", None, "x") != asr.cache_key("large-v3", "ar", None, "y"))
check("the database lands in the work directory, beside what it replaced",
      (_work / "qatf.db").exists())

section("device selection — GPU first, CPU fallback")
_real_count = asr.cuda_device_count

check("auto picks cuda when a device is visible",
      (setattr(asr, "cuda_device_count", lambda: 1),
       asr.resolve_device("auto"))[1] == "cuda")
check("auto falls back to cpu when none is",
      (setattr(asr, "cuda_device_count", lambda: 0),
       asr.resolve_device("auto"))[1] == "cpu")
check("explicit cuda is honoured even with no device",
      asr.resolve_device("cuda") == "cuda")
check("explicit cpu never probes", asr.resolve_device("cpu") == "cpu")
raises("unknown device rejected", ValueError, asr.resolve_device, "tpu")
check("compute type follows device",
      asr.compute_type_for("cuda") == "float16"
      and asr.compute_type_for("cpu") == "int8")
check("a broken ctranslate2 counts as no GPU, not a crash",
      _real_count() >= 0, str(_real_count()))

# transcribe(): availability and usability are different questions. The
# fallback wraps the WHOLE of _transcribe_on (construction AND consuming the
# segment generator), not just constructing WhisperModel — faster-whisper
# builds happily on a GPU whose CUDA libraries are missing and only fails once
# decoding actually starts (see _transcribe_on's own docstring on why
# construction and consumption are guarded together). So the fake below fails
# from .transcribe(), not __init__, to exercise that real, lazy failure shape
# — a construction-only guard (the now-deleted `load_model`, which this
# section used to test) would never see it.
class _FakeWhisper:
    """Raises once asked to actually transcribe on cuda; succeeds on cpu."""
    def __init__(self, size, device="cpu", compute_type="int8"):
        self.device = device

    def transcribe(self, *args, **kwargs):
        if self.device == "cuda":
            raise RuntimeError("no kernel image is available for execution")
        class _Info:
            language = "en"
            language_probability = 1.0
        return iter(()), _Info()


_fake_mod = types.ModuleType("faster_whisper")
_fake_mod.WhisperModel = _FakeWhisper
sys.modules["faster_whisper"] = _fake_mod
_fake_wav = Path("_fake_for_device_fallback_test.wav")  # never opened — WhisperModel is faked

asr.cuda_device_count = lambda: 1
_t_auto = asr.transcribe(_fake_wav, "large-v3", "auto", None)
check("auto-selected cuda that fails during transcription falls back to cpu",
      _t_auto.device == "cpu", _t_auto.device)
raises("explicitly requested cuda raises instead of silently degrading",
       RuntimeError, asr.transcribe, _fake_wav, "large-v3", "cuda", None)
asr.cuda_device_count = lambda: 0
_t_cpu = asr.transcribe(_fake_wav, "large-v3", "auto", None)
check("cpu-only path needs no fallback", _t_cpu.device == "cpu", _t_cpu.device)

del sys.modules["faster_whisper"]
asr.cuda_device_count = _real_count

section("RTL captions — libass run-splitting bug")
# libass starts a new bidi run wherever an override tag changes style, which
# scrambles RTL word order. Measured by rendering: the highlight swept LEFT to
# RIGHT on Arabic and Hebrew. So RTL lines must not carry per-word tags.
# This is `pop` alone, so it is asked for by name: the default look is positioned
# word by word, and draws wherever uharfbuzz and fontconfig are both present.
check("arabic detected as RTL", captions.is_rtl("القاعدة هي 3 كلمات"))
check("hebrew detected as RTL", captions.is_rtl("הכלל הוא 3 מילים"))
check("english not RTL", not captions.is_rtl("the rule is 3 words"))
check("digits/punctuation alone are not RTL", not captions.is_rtl("3 , . 42"))
check("one arabic word makes a mixed line RTL", captions.is_rtl("the API فقط"))

ar_words = [Word(t, i * 0.5, i * 0.5 + 0.4)
            for i, t in enumerate(["القاعدة", "هي", "3", "كلمات"])]
ar = captions.build_ass(Clip(0.0, 5.0, "t"), ar_words, Path("_tmp_ar.ass"), style="pop")
ar_body = ar.read_text(encoding="utf-8")
ar_events = ar_body.split("[Events]")[1]
check("RTL emits no highlight tag", captions.HILITE not in ar_events)
check("RTL emits one cue for the line, not one per word",
      ar_events.count("Dialogue") == 1, str(ar_events.count("Dialogue")))
check("RTL keeps every word", all(w.text in ar_events for w in ar_words))
# words run 0.0-1.9; the single cue covers all of it plus the last-word hold
ar_cue = next(ln for ln in ar_events.splitlines() if ln.startswith("Dialogue"))
check("RTL cue spans the whole line, not one word",
      ar_cue.split(",")[1] == "0:00:00.00" and ar_cue.split(",")[2] == "0:00:02.02",
      ",".join(ar_cue.split(",")[1:3]))

en_words = [Word(t, i * 0.5, i * 0.5 + 0.4)
            for i, t in enumerate(["the", "rule", "is", "words"])]
en = captions.build_ass(Clip(0.0, 5.0, "t"), en_words, Path("_tmp_en.ass"), style="pop")
en_events = en.read_text(encoding="utf-8").split("[Events]")[1]
check("LTR still highlights per word", captions.HILITE in en_events)
check("LTR still emits one cue per word",
      en_events.count("Dialogue") == 4, str(en_events.count("Dialogue")))

forced = captions.build_ass(Clip(0.0, 5.0, "t"), ar_words, Path("_tmp_force.ass"),
                            highlight=True, style="pop")
check("highlight=True forces per-word on RTL (to re-measure the bug)",
      forced.read_text(encoding="utf-8").split("[Events]")[1].count("Dialogue") == 4)
for tmp in (ar, en, forced):
    tmp.unlink(missing_ok=True)

section("RTL captions — the line's direction reaches libass")
# libass lays every event out as a LEFT-to-right paragraph, and punctuation has
# no direction of its own, so a full stop after an Arabic word was drawn on the
# word's right. Seen on a real 4K clip; `verify_render.py` fixture D renders it.
_RLE, _LRE, _PDF = "\u202b", "\u202a", "\u202c"


def _event_texts(words_, style):
    """The text of every non-drawing event, override tags removed."""
    p = captions.build_ass(Clip(0.0, 9.0, "t"),
                           [Word(t, i * 0.5, i * 0.5 + 0.4) for i, t in enumerate(words_)],
                           Path("_tmp_dir.ass"), style=style, measurer=_M)
    body_ = p.read_text(encoding="utf-8").split("[Events]")[1]
    p.unlink(missing_ok=True)
    return [re.sub(r"\{[^}]*\}", "", ln.split(",", 9)[9]) for ln in body_.splitlines()
            if ln.startswith("Dialogue") and "\\p1" not in ln]


_dir_box = _event_texts(["وربنا", "يكرمك.", "Python.", "C++", "الـAPI"], "box")
check("an arabic word and its full stop are one right-to-left run",
      f"{_RLE}يكرمك.{_PDF}" in _dir_box, ascii(_dir_box))
check("the highlighted copy carries the same direction as the word under it",
      _dir_box.count(f"{_RLE}يكرمك.{_PDF}") == 2, ascii(_dir_box))
check("a latin word ending an arabic sentence hands its full stop to the line",
      f"{_RLE}{_LRE}Python{_PDF}.{_PDF}" in _dir_box, ascii(_dir_box))
check("symbols that belong to a latin name stay with it (C++, not ++C)",
      f"{_RLE}{_LRE}C++{_PDF}{_PDF}" in _dir_box, ascii(_dir_box))
check("a word joining arabic to latin is right-to-left as a whole",
      f"{_RLE}الـ{_LRE}API{_PDF}{_PDF}" in _dir_box, ascii(_dir_box))

_dir_pop = _event_texts(["بنكتب", "Visual", "Studio", "كويس."], "pop")
check("pop: the whole arabic line is one right-to-left run, latin phrase intact",
      _dir_pop == [f"{_RLE}بنكتب {_LRE}Visual Studio{_PDF} كويس.{_PDF}"], ascii(_dir_pop))
check("a lone dash between arabic words is not mistaken for a latin run",
      _event_texts(["كده", "-", "يعني"], "pop") == [f"{_RLE}كده - يعني{_PDF}"])
for _style in ("box", "pop"):
    check(f"{_style}: an english line carries no direction marks at all",
          not any(ch in t for t in _event_texts(["that", "is", "it."], _style)
                  for ch in (_RLE, _LRE, _PDF)))


class _Recorder:
    """_M, remembering every string it was asked to measure."""
    line_height, ascender = _M.line_height, _M.ascender
    seen: list[str] = []

    def advance(self, text):
        self.seen.append(text)
        return _M.advance(text)

    def ink_extents(self, text):
        self.seen.append(text)
        return _M.ink_extents(text)


captions.build_ass(Clip(0.0, 2.0, "t"), [Word("يكرمك.", 0.0, 0.5)], Path("_tmp_dir.ass"),
                   style="box", measurer=_Recorder()).unlink(missing_ok=True)
check("direction marks are never measured as if they were glyphs",
      _Recorder.seen and not any(_RLE in t or _PDF in t for t in _Recorder.seen),
      ascii(_Recorder.seen))

section("filtergraph")
crop = pipeline.filtergraph("crop", None)
blur = pipeline.filtergraph("blur", None)
check("crop targets 9:16", f"scale={TARGET_W}:{TARGET_H}" in crop)
check("blur has background blur", "gblur=sigma=32" in blur)
check("no captions -> null passthrough", crop.endswith(";[v0]null[v]"))
graph = pipeline.filtergraph("crop", Path("C:/x/y/cap.ass"))
check("colon escaped for the ass filter", r"C\:/x/y/cap.ass" in graph, graph[-40:])
# the ONLY backslash left is the colon escape; separators become forward slashes
win = pipeline.filtergraph("crop", Path(r"C:\x\y\cap.ass")).split("ass='")[1]
check("windows separators normalised", win.startswith(r"C\:/x/y/cap.ass"), win)
check("no stray path backslashes", win.count("\\") == 1, win)

# libavfilter tokenizes filter args TWICE — graph parser, then the filter's own
# av_opt_set_from_string. The shell idiom `'\''` is correct for ONE level: it
# passes the parser and is then re-read as a quote by the second pass, which
# DELETES the apostrophe. `-o "Ahmed's clips/"` became `Ahmeds clips/` and every
# clip died at stage 5 with exit 234. Reproduced against ffmpeg 7.1.1, and the
# reason the escape carries three backslashes rather than one.
apos = pipeline.filtergraph("crop", Path("/out/Ahmed's clips/cap.ass")).split("ass='")[1]
check("apostrophe survives BOTH of libavfilter's tokenizer passes",
      r"Ahmed'\\\''s clips" in apos, apos[:40])
check("the single-level shell idiom is NOT what we emit — it truncates the path",
      r"Ahmed'\''s clips/" not in apos)
raises("unknown mode rejected", ValueError, pipeline.filtergraph, "zoom", None)

# Forcing a round 30 on NTSC-rate source (30000/1001) duplicates ~1 frame every
# 33s. Preserving the source rate is the default; -r only appears when asked.
_cmds = []
_real_run = pipeline.encode.run
pipeline.encode.run = lambda cmd, quiet=True: _cmds.append(cmd)
pipeline.encode.render(Path("in.mov"), Clip(0, 5, "t"), None, Path("o.mp4"), "crop")
check("no -r when fps is unset (source rate preserved)", "-r" not in _cmds[0])
pipeline.encode.render(Path("in.mov"), Clip(0, 5, "t"), None, Path("o.mp4"), "crop",
                       fps=30)
check("-r appears only when fps is given",
      "-r" in _cmds[1] and _cmds[1][_cmds[1].index("-r") + 1] == "30")
pipeline.encode.render(Path("in.mov"), Clip(0, 5, "t"), None, Path("o.mp4"), "crop",
                       crf=18)
check("crf is forwarded", _cmds[2][_cmds[2].index("-crf") + 1] == "18")

section("resolution and codec")
enc = pipeline.encode
check("named presets", enc.parse_resolution("4k") == (2160, 3840)
      and enc.parse_resolution("1080p") == (1080, 1920))
check("explicit WxH", enc.parse_resolution("1216x2160") == (1216, 2160))
check("odd dimensions rounded even (4:2:0 requires it)",
      enc.parse_resolution("1215x2161") == (1214, 2160))
check("source defers resolution", enc.parse_resolution("source") is None)
raises("garbage resolution rejected", ValueError, enc.parse_resolution, "huge")
# a 3840x2160 source cropped to 9:16 is 1215 wide -> 1214 even, full height
check("native crop size is the source slice",
      enc.native_size(3840, 2160, "crop") == (1214, 2160),
      str(enc.native_size(3840, 2160, "crop")))
check("native blur size is driven by full width",
      enc.native_size(3840, 2160, "blur") == (3840, 6826),
      str(enc.native_size(3840, 2160, "blur")))

_cmds.clear()
enc.render(Path("in.mov"), Clip(0, 5, "t"), None, Path("o.mp4"), "crop",
           codec="h265", width=1214, height=2160)
c = _cmds[0]
check("h265 uses libx265", c[c.index("-c:v") + 1] == "libx265")
check("h265 tagged hvc1 — without it QuickTime/iOS silently refuse the file",
      "-tag:v" in c and c[c.index("-tag:v") + 1] == "hvc1")
check("requested size reaches the filtergraph",
      "scale=1214:2160" in c[c.index("-filter_complex") + 1])
_cmds.clear()
enc.render(Path("in.mov"), Clip(0, 5, "t"), None, Path("o.mp4"), "crop",
           codec="h265", ten_bit=True)
c = _cmds[0]
check("10-bit selects the right pix_fmt and profile",
      c[c.index("-pix_fmt") + 1] == "yuv420p10le"
      and c[c.index("-profile:v") + 1] == "main10")
_cmds.clear()
enc.render(Path("in.mov"), Clip(0, 5, "t"), None, Path("o.mp4"), "crop")
c = _cmds[0]
# h265 is the default: ~40% smaller at equal quality, and the better archive.
# It must carry -tag:v hvc1 or Apple silently refuses the file.
check("h265 is the default and is hvc1-tagged",
      c[c.index("-c:v") + 1] == "libx265"
      and "-tag:v" in c and c[c.index("-tag:v") + 1] == "hvc1", str(c[:8]))
check("default preset is medium and reaches the command",
      c[c.index("-preset") + 1] == enc.DEFAULT_PRESET == "medium")
_cmds.clear()
enc.render(Path("in.mov"), Clip(0, 5, "t"), None, Path("o.mp4"), "crop",
           codec="h264")
check("explicit h264 still works and stays untagged",
      _cmds[0][_cmds[0].index("-c:v") + 1] == "libx264" and "-tag:v" not in _cmds[0])
_cmds.clear()
# -- the same encodes on the graphics card. No card here: `run` is a fake.
_real_probe = enc.gpu_encoder_works


def _encode_on(device, works=True, fail=(), **kw):
    """The encoders `render` ran, in order, and the last command."""
    ran = []

    def fake(cmd, quiet=True, on_output=None):
        ran.append(cmd)
        if cmd[cmd.index("-c:v") + 1] in fail:
            raise errors.CommandFailed("command failed: ffmpeg\nOpenEncodeSessionEx failed")

    os.environ["QATF_ENCODER"], enc.gpu_encoder_works = device, lambda: works
    enc.run, saved = fake, enc.run
    try:
        enc.render(Path("in.mov"), Clip(0, 5, "t"), None, Path("o.mp4"), "crop", **kw)
    finally:
        os.environ["QATF_ENCODER"], enc.gpu_encoder_works, enc.run = "cpu", _real_probe, saved
    return [x[x.index("-c:v") + 1] for x in ran], ran[-1]


_ran, c = _encode_on("auto")
check("auto encodes on the GPU when its encoder works", _ran == ["hevc_nvenc"])
check("the GPU runs at the CPU's quality: cq is crf + 6, and no bitrate cap",
      c[c.index("-cq") + 1] == "26" and c[c.index("-b:v") + 1] == "0"
      and "-crf" not in c)
check("a GPU H.265 clip is hvc1-tagged too", c[c.index("-tag:v") + 1] == "hvc1")
check("the output path is still last", c[-1] == "o.mp4")
check("auto without a working GPU encoder stays on the CPU",
      _encode_on("auto", works=False)[0] == ["libx265"])
check("cpu never touches the GPU", _encode_on("cpu")[0] == ["libx265"])
check("auto finishes the clip on the CPU when the GPU fails mid-job",
      _encode_on("auto", fail=("hevc_nvenc",))[0] == ["hevc_nvenc", "libx265"])
raises("gpu never falls back", errors.CommandFailed, _encode_on, "gpu", fail=("hevc_nvenc",))
raises("an unknown QATF_ENCODER is refused", errors.InvalidSetting, _encode_on, "cuda")
_ran, c = _encode_on("auto", ten_bit=True)
check("10-bit H.265 is main10 p010le on the GPU",
      _ran == ["hevc_nvenc"] and c[c.index("-pix_fmt") + 1] == "p010le"
      and c[c.index("-profile:v") + 1] == "main10")
check("10-bit H.264 goes to the CPU: the GPU has no such mode",
      _encode_on("auto", codec="h264", ten_bit=True)[0] == ["libx264"])
check("a frame taller than GPU H.264 takes goes to the CPU",
      _encode_on("auto", codec="h264", width=2592, height=4608)[0] == ["libx264"]
      and _encode_on("auto", codec="h264", width=2160, height=3840)[0] == ["h264_nvenc"])
_ran, c = _encode_on("auto", preset="ultrafast")
check("the fast presets stay fast on the GPU", c[c.index("-preset") + 1] == "p1")
# the one lever that measurably moves render time — veryfast measured 1.6x
# faster than medium on h265, so it must actually reach ffmpeg
enc.render(Path("in.mov"), Clip(0, 5, "t"), None, Path("o.mp4"), "crop",
           preset="veryfast")
check("an explicit preset reaches ffmpeg",
      _cmds[0][_cmds[0].index("-preset") + 1] == "veryfast")
raises("unknown preset rejected", ValueError, enc.render,
       Path("in.mov"), Clip(0, 5, "t"), None, Path("o.mp4"), "crop",
       preset="turbo")
raises("unknown codec rejected", ValueError, enc.render,
       Path("in.mov"), Clip(0, 5, "t"), None, Path("o.mp4"), "crop", 20, None,
       1080, 1920, "av1")

section("render progress — stage 5's -progress readings")
check("out_time_us is read as seconds",
      enc.progress_seconds("out_time_us=1500000") == 1.5)
check("the older out_time_ms name carries the same microseconds",
      enc.progress_seconds("out_time_ms=2000000") == 2.0)
check("N/A before the first frame is not a reading",
      enc.progress_seconds("out_time_us=N/A") is None)
check("other keys are not readings",
      enc.progress_seconds("progress=continue") is None
      and enc.progress_seconds("frame=12") is None)
check("a negative start offset reads as zero, not a backwards bar",
      enc.progress_seconds("out_time_us=-20000") == 0.0)

_prog_cmds, _seen = [], []


def _progress_run(cmd, quiet=True, on_output=None):
    _prog_cmds.append(cmd)
    for line in ("out_time_us=N/A", "out_time_us=2000000", "out_time_us=99000000"):
        on_output(line)


pipeline.encode.run = _progress_run
enc.render(Path("in.mov"), Clip(0, 5, "t"), None, Path("o.mp4"), "crop",
           on_progress=_seen.append)
check("with a listener, ffmpeg is asked for -progress on stdout",
      "-progress" in _prog_cmds[0]
      and _prog_cmds[0][_prog_cmds[0].index("-progress") + 1] == "pipe:1",
      str(_prog_cmds[0][-6:]))
check("the output path stays last, where callers read it",
      _prog_cmds[0][-1] == "o.mp4")
check("readings reach the listener, clamped to the clip's length",
      _seen == [2.0, 5.0], str(_seen))


def _boom(_s):
    raise RuntimeError("store is gone")


enc.render(Path("in.mov"), Clip(0, 5, "t"), None, Path("o.mp4"), "crop",
           on_progress=_boom)
check("a listener that raises cannot fail the encode", len(_prog_cmds) == 2)

_batch = []
with tempfile.TemporaryDirectory(prefix="qatf-render-") as _rw:
    enc.render_all(Path("in.mov"), [Clip(0, 5, "a"), Clip(10, 13, "b")], [], Path(_rw) / "out",
                   Path(_rw) / "work", captions=False,
                   on_progress=lambda i, n, s: _batch.append((i, n, s)))
check("render_all numbers each clip 1-based against the total",
      [(i, n) for i, n, _ in _batch] == [(1, 2), (1, 2), (2, 2), (2, 2)], str(_batch))
check("...and each clip clamps to its OWN length",
      [s for _, _, s in _batch] == [2.0, 5.0, 2.0, 3.0], str(_batch))
pipeline.encode.run = _real_run

section("snap — stage 4")
w = words(100)                              # word k spans [0.5k, 0.5k+0.45]
snapped = cuts.snap(Clip(10.2, 20.7, "t"), w)
check("start moved onto a word start minus lead", abs(snapped.start - (10.0 - 0.15)) < 1e-6,
      str(snapped.start))
check("end moved onto a word end plus tail", abs(snapped.end - (20.45 + 0.35)) < 1e-6,
      str(snapped.end))
check("start never negative", cuts.snap(Clip(0.0, 5.0, "t"), w).start >= 0.0)
check("inverted range collapses instead of exploding",
      cuts.snap(Clip(30.0, 5.0, "t"), w).duration >= 0)
check("empty transcript is a no-op", cuts.snap(Clip(1.0, 2.0, "t"), []).start == 1.0)
check("words_in excludes partial words",
      all(x.start >= 9.8 and x.end <= 20.9 for x in cuts.words_in(snapped, w)))
_mixed = [Clip(0, 5, "short"), Clip(0, 40, "ok"), Clip(0, 400, "long")]
check("a clip under min_len is labelled short",
      cuts.classify_duration(_mixed[0], 30, 75) == "short")
check("an in-range clip carries no label",
      cuts.classify_duration(_mixed[1], 30, 75) == "")
check("a clip over max_len is labelled long",
      cuts.classify_duration(_mixed[2], 30, 75) == "long")
check("report_durations returns the ones that missed, and only those",
      [c.title for c in cuts.report_durations(_mixed, 30, 75)] == ["short", "long"])
# THE REVERSAL, and the check that pins it: this used to be `within_duration`
# and it DELETED these clips. Six of eight on a real run were 24s shorts that
# were fine to publish, discarded unseen for missing 30s by four seconds.
check("nothing is removed — report_durations leaves the plan whole",
      [c.title for c in _mixed] == ["short", "ok", "long"],
      str([c.title for c in _mixed]))

# snap used to rewrite the clip it was given and hand back the same object. The
# first test written for the drift below could not see it: `before` and `after`
# were one object, so it compared a value with itself and reported no change.
_input = Clip(10.2, 20.7, "t")
_before = (_input.start, _input.end)
_out = cuts.snap(_input, w)
check("snap does not mutate the clip it is given",
      (_input.start, _input.end) == _before, f"{_before} -> {(_input.start, _input.end)}")
check("snap returns a new object", _out is not _input)
check("snap carries the rest of the clip across",
      _out.title == "t" and _out.score == _input.score)

# `--plan` and `PUT /jobs/{id}/plan` re-snap by default, so the documented
# hand-edit round trip runs snap over its own output. Each pass used to move the
# end onto the NEXT word — measured on real Arabic, five passes grew a clip from
# 56.70s to 59.21s, which is how a clip chosen to sit under 60s crosses it.
_once = cuts.snap(Clip(10.2, 20.7, "t"), w)
_twice = cuts.snap(_once, w)
check("snap is idempotent — a second pass changes nothing",
      (_twice.start, _twice.end) == (_once.start, _once.end),
      f"{(_once.start, _once.end)} -> {(_twice.start, _twice.end)}")
_many = _once
for _ in range(8):
    _many = cuts.snap(_many, w)
check("and stays put over eight hand-edit round trips",
      abs(_many.duration - _once.duration) < 1e-9,
      f"{_once.duration:.4f} -> {_many.duration:.4f}")
# the fixed point must be a REAL boundary, not just any value snap leaves alone
check("the idempotent value is still on a word boundary",
      any(abs(_once.start - max(0.0, x.start - 0.15)) < 1e-6 for x in w)
      and any(abs(_once.end - (x.end + 0.35)) < 1e-6 for x in w))

# `hi * 1.4` admitted 72.8s for --max-len 52, defeating the only reason anyone
# passes 52 (landing under the 60s Shorts ceiling once snapping has had its say)
check("a clip well over max-len is flagged, not excused by a 40% margin",
      cuts.classify_duration(Clip(0, 56.7, "the real clip 03"), 28, 52) == "long")
# The slack has to stay even though nothing is dropped: 53.0s against a 52s
# max is snapping having moved the boundary onto a word end, not the model
# overrunning. A flag that fires on that is a flag nobody reads.
check("snapping's own slack does not trip the flag",
      cuts.classify_duration(Clip(0, 53.0, "just over"), 28, 52) == "")
check("the slack is absolute, so it does not scale with the request",
      cuts.classify_duration(Clip(0, 130.0, "long"), 60, 100) == "long")

# The measured qwen3:14b signature, job 4126b12169dd: BLOCK_SECONDS is 12, and
# the model sized every clip by transcript-LINE count instead of seconds, so
# seven came back at two blocks (~24s) and one at three (36.4s). Asking for 8
# and receiving 1 has to be legible as "7 were the wrong length", not as "the
# model found nothing" — those are different problems with different fixes.
_two_block = [Clip(0, 24.0 + i * 0.4, f"two blocks {i}") for i in range(7)]
_plan = _two_block + [Clip(0, 36.4, "three")]
_flagged = cuts.report_durations(_plan, 30, 75)
check("the measured 24s case flags 7 — and still plans all 8",
      (len(_flagged), len(_plan)) == (7, 8),
      f"{len(_flagged)} flagged, {len(_plan)} planned")

section("model response parsing — stage 3")
good = """```json
[{"start_mmss": "00:10", "end_mmss": "01:00", "title": "a", "hook": "h",
  "why": "w", "score": 0.8},
 {"start_mmss": "02:00", "end_mmss": "02:40", "title": "b", "score": 0.9}]
```"""
parsed = select.parse_response(good)
check("fences stripped and JSON parsed", len(parsed) == 2)
check("sorted by score descending", [c.title for c in parsed] == ["b", "a"])
check("mmss converted", parsed[1].start == 10.0 and parsed[1].end == 60.0)
check("missing optional fields default", parsed[0].hook == "")
raises("prose instead of JSON", ModelResponseError, select.parse_response, "sure! here you go")
raises("object instead of array", ModelResponseError, select.parse_response, '{"a": 1}')
raises("missing required key", ModelResponseError, select.parse_response, '[{"title": "x"}]')

# A BARE JSON STRING is valid JSON, so a thinking model that reasons its way to
# the answer and then narrates it in `content` parses cleanly and arrives here
# rather than at the decode error. `qwen/qwen3-8b` did exactly this. Reporting
# only the type ("got str") cost three live API calls to work out what had
# happened, so the payload travels with the message like it does above.
_narrated = ('"displayed in JSON format as requested, with 8 clips selected '
             'based on the criteria."')
raises("a narrated non-answer is refused", ModelResponseError,
       select.parse_response, _narrated)
try:
    select.parse_response(_narrated)
except ModelResponseError as exc:
    _msg = str(exc)
check("and the error shows WHAT came back, not just its type",
      "displayed in JSON format" in _msg, _msg[:120])
check("while still naming the type it got", "str" in _msg, _msg[:120])

# An Arabic video got English titles: the prompt is in English and named no
# language for the title, so the model wrote the title in the prompt's.
_pp = " ".join(select.build_prompt(words(20), 3, 20, 45).split())
check("the prompt asks for titles in the language of the transcript",
      "Write every title in the language the transcript is in" in _pp, _pp[:900])
check("the title field itself repeats the rule, where the model fills it in",
      '"title": "short punchy title in the transcript\'s language' in _pp, _pp[:1400])
check("a general rule: the prompt names no language of its own choosing",
      "Arabic" not in select.PROMPT)

section("transcript blocks")
blocks = select.build_transcript_blocks(words(100), block_seconds=12.0)
lines = blocks.splitlines()
check("blocked at ~12s", len(lines) == 5, f"{len(lines)} lines for 50s of words")
check("every line is MM:SS prefixed", all(line.startswith("[") for line in lines))
# MEASURED: labelling each block with the SPAN it covers instead of only where
# it starts took qwen3-235b from 2 of 8 clips in range to 8 of 8 on the same
# transcript (durations 36-50s vs a cluster at 24s). The models were never doing
# bad arithmetic — with only start labels in the prompt, copying two of them is
# the only span the format affords, and 2 x 12.2s = 24.4s falls straight out of
# that. Numbers in docs/quality.md.
check("every line is labelled with the SPAN it covers, not just its start",
      all(re.match(r"^\[\d\d:\d\d-\d\d:\d\d\] ", ln) for ln in lines),
      lines[0][:24])
_spans = [re.match(r"^\[(\d\d):(\d\d)-(\d\d):(\d\d)\]", ln).groups()
          for ln in lines]
check("each block's end is the next block's start — no gap, no overlap",
      all(_spans[i][2:] == _spans[i + 1][:2] for i in range(len(_spans) - 1)),
      str(_spans[:3]))
_w = words(100)
check("the last block ends at the last word's end, not at a guess",
      _spans[-1][2:] == (f"{int(_w[-1].end) // 60:02d}", f"{int(_w[-1].end) % 60:02d}"),
      f"{_spans[-1][2:]} vs {_w[-1].end}")
check("a span is never zero-length",
      all(sp[:2] != sp[2:] for sp in _spans), str(_spans))
check("no word lost", sum(len(line.split(" ")) - 1 for line in lines) == 100)
check("empty input is empty output", select.build_transcript_blocks([]) == "")

# The checks above only ever use plain non-blank words, which is exactly why
# this regression slipped through review: guarding `buf.append(w.text)` with
# `if w.text:` (so a blanked repetition-loop token doesn't become a double
# space in the prompt) also made `buf` stay empty through an all-blank leading
# run, and the split condition was `... and buf` — so a block whose leading
# words are entirely blanked, and whose span crosses `block_seconds` before
# any real word arrives, never split on schedule and mislabelled the next
# real word with the stale `block_start`. Reproduces the reviewer's case
# exactly: a blank run from 0.0-13.5s (crossing the 12s boundary while every
# word in it is blank), then two real words.
_blank_run = [Word("", 0.0, 2.0), Word("", 3.0, 5.0), Word("", 6.0, 8.0),
             Word("", 11.0, 13.5)]
_real_words = [Word("real1", 13.5, 14.0), Word("real2", 20.0, 20.5)]
_blocked = select.build_transcript_blocks(_blank_run + _real_words, block_seconds=12.0)
check("a block boundary still fires on schedule during an all-blank run — "
      "real1 is labelled from its OWN start (00:13), not the stale "
      "block_start (00:00) a blank-only leading block would otherwise leave "
      "behind",
      # The label now carries a span, so the assertion moved with the
      # format — but it still checks the same thing: real1's block STARTS
      # at 00:13, not at the 00:00 a blank-only leading block would leave.
      any(ln.startswith("[00:13-") and ln.endswith("real1 real2")
          for ln in _blocked.splitlines()), repr(_blocked))

section("plan round trip")
original = [Clip(1.5, 2.5, "t", "h", "w", 0.4)]
restored = clips_from_dicts(clips_to_dicts(original))
check("dict round trip is lossless", restored == original)
check("tolerates a partial hand-edited dict",
      clips_from_dicts([{"start": 1, "end": 2}])[0].title == "clip")

section("subject tracking — geometry and subject choice")
from qatf.core.constants import (  # noqa: E402
    TRACK_MAX_KEYFRAMES,
    TRACK_MAX_PAN,
    TRACK_SAMPLE_FPS,
    TRACK_TIERS,
)
from qatf.core.types import (  # noqa: E402
    Detection,
    Keyframe,
    Track,
    track_from_dict,
    track_to_dict,
)
from qatf.pipeline import detect, framing  # noqa: E402


def _key_with(module, name, value, video):
    """`cache_key_for` as it would be with one module-level constant changed."""
    original = getattr(module, name)
    setattr(module, name, value)
    try:
        return module.cache_key_for(video)
    finally:
        setattr(module, name, original)


CW = framing.crop_width(1920, 1080)
check("crop_width on 16:9", abs(CW - 0.3164) < 0.001, f"{CW:.4f}")
check("crop_width on an already-vertical source is the whole frame",
      framing.crop_width(1080, 1920) == 1.0)
raises("crop_width rejects a zero dimension", ValueError, framing.crop_width, 0, 1080)


def det(t, cx, w=0.1, speaking=0.0):
    return Detection(t=t, cx=cx, cy=0.5, w=w, h=w * 1.5, score=0.9, speaking=speaking)


check("speaking beats size",
      framing.subject([det(0, 0.2, w=0.3), det(0, 0.8, w=0.05, speaking=0.9)]).cx == 0.8)
check("largest face wins when nobody is confidently speaking",
      framing.subject([det(0, 0.2, w=0.3), det(0, 0.8, w=0.05)]).cx == 0.2)
check("no candidates is no subject", framing.subject([]) is None)
check("a zero-width box is not a subject", framing.subject([det(0, 0.5, w=0.0)]) is None)
check("a NaN centre is not a subject",
      framing.subject([det(0, float("nan"))]) is None)

section("subject tracking — the solver")
empty = framing.solve([], Clip(0, 10, "t"), CW, tier="balanced")
check("nothing found falls back to centre", empty.keyframes == [Keyframe(0.0, 0.5)])
check("the fallback is reported, not hidden", empty.fallback and empty.coverage == 0.0)

walk = [det(i / 3.0, 0.25 + 0.5 * (i / 30.0)) for i in range(31)]
solved = framing.solve(walk, Clip(0, 10, "t"), CW, detector="haar", tier="balanced")
xs = [k.cx for k in solved.keyframes]
check("a moving subject produces a moving window", max(xs) - min(xs) > 0.1)
check("keyframe times are monotonic",
      all(b.t >= a.t for a, b in zip(solved.keyframes, solved.keyframes[1:], strict=False)))
check("the window never leaves the frame",
      min(xs) >= CW / 2 - 1e-6 and max(xs) <= 1 - CW / 2 + 1e-6)
pan = max(abs(b.cx - a.cx) / max(1e-9, b.t - a.t)
          for a, b in zip(solved.keyframes, solved.keyframes[1:], strict=False))
check("pan speed is limited, and the limit scales with the visible frame",
      pan <= TRACK_MAX_PAN * CW * 1.05, f"{pan:.4f} <= {TRACK_MAX_PAN * CW:.4f}")
check("coverage is reported", solved.coverage > 0.9, str(solved.coverage))
check("the detector and tier are recorded on the track",
      solved.detector == "haar" and solved.tier == "balanced")

still = [det(i / 3.0, 0.5) for i in range(31)]
held = framing.solve(still, Clip(0, 10, "t"), CW, tier="balanced")
check("a stationary subject holds the frame perfectly still",
      len({k.cx for k in held.keyframes}) == 1)

jitter = [det(i / 3.0, 0.5 + (0.01 if i % 2 else -0.01)) for i in range(31)]
shaky = framing.solve(jitter, Clip(0, 10, "t"), CW, tier="balanced")
check("detector jitter inside the deadzone does not move the window",
      len({k.cx for k in shaky.keyframes}) == 1)

check("a still subject emits one keyframe, not one per frame — sendcmd holds "
      "the last value and a repeat is a no-op that still costs a parse",
      len(held.keyframes) == 1, f"{len(held.keyframes)} keyframes")

cut = ([det(t / 2.0, 0.30) for t in range(4)] +
       [det(2.0 + t / 2.0, 0.75) for t in range(4)])
across = framing.solve(cut, Clip(0, 4, "t"), CW, tier="balanced")
jump = max(abs(b.cx - a.cx)
           for a, b in zip(across.keyframes, across.keyframes[1:], strict=False))
check("a shot change re-anchors instantly instead of panning across it",
      jump > 0.4, f"largest step {jump:.3f}")

# One bad sample is what YuNet at 0.6 produces on a poster or a reflection, and
# what `subject` produces when two similarly sized faces trade places. Treating
# it as a cut re-anchors twice inside two samples, and the re-anchor path
# consults neither the deadzone nor TRACK_MAX_PAN — a visible whip.
spike = ([det(i / 3.0, 0.30) for i in range(9)] + [det(3.0, 0.90)] +
         [det(3.0 + i / 3.0, 0.30) for i in range(1, 9)])
spiked = framing.solve(spike, Clip(0, 6, "t"), CW, tier="balanced")
worst = max(abs(b.cx - a.cx) / max(1e-9, b.t - a.t)
            for a, b in zip(spiked.keyframes, spiked.keyframes[1:], strict=False))
check("a single outlier detection does not re-anchor the window",
      worst <= TRACK_MAX_PAN * CW * 1.05, f"peak speed {worst:.4f}")

# TRACK_SHOT_JUMP alone is a per-sample distance, and the tiers sample 8x apart.
# At `fast` (1s between samples) a walking presenter cleared it on every sample
# and the path stepped instead of panning.
stride = [det(float(i), 0.20 + 0.10 * i) for i in range(6)]
walked = framing.solve(stride, Clip(0, 6, "t"), CW, tier="fast")
check("ordinary motion at the fast tier's 1s sample gap is not read as a cut",
      len(framing._segment(framing._observations(stride, Clip(0, 6, "t")))) == 1)
step = max(abs(b.cx - a.cx) / max(1e-9, b.t - a.t)
           for a, b in zip(walked.keyframes, walked.keyframes[1:], strict=False))
check("so the window pans within the speed limit instead of stepping",
      step <= TRACK_MAX_PAN * CW * 1.05, f"peak speed {step:.4f}")
# 0.85 of frame width in one second, not 0.73: below TRACK_SHOT_SPEED a cut is
# genuinely indistinguishable from a sprint at this sample rate, and the tier
# documents that it absorbs those rather than guessing. Writing the fixture at
# 0.73 tested the blind spot and read as a broken feature.
check("a genuine cut is still a cut at the fast tier",
      len(framing._segment([(0.0, 0.10), (1.0, 0.12), (2.0, 0.95),
                            (3.0, 0.95)])) == 2)
check("the return from an outlier does not re-anchor either — a spike is two "
      "large steps, and confirming only the first half still whips",
      len(framing._segment([(0.0, 0.30), (0.33, 0.30), (0.67, 0.90),
                            (1.0, 0.30), (1.33, 0.30)])) == 1)

section("subject tracking — the trust boundary")
nan = Track(keyframes=[Keyframe(float("nan"), 0.5), Keyframe(0.0, float("inf")),
                       Keyframe(1.0, 0.5)])
clean = framing.sanitise(nan, CW, 10.0)
check("non-finite keyframes are dropped before any comparison",
      clean.keyframes == [Keyframe(1.0, 0.5)])
out_of_range = Track(keyframes=[Keyframe(-1.0, 0.5), Keyframe(99.0, 0.5),
                                Keyframe(2.0, 0.5)])
check("keyframes outside the clip are dropped",
      framing.sanitise(out_of_range, CW, 10.0).keyframes == [Keyframe(2.0, 0.5)])
escaped = framing.sanitise(Track(keyframes=[Keyframe(0.0, -5.0), Keyframe(1.0, 5.0)]),
                           CW, 10.0)
check("a crop window outside the frame is clamped, not rejected",
      [round(k.cx, 4) for k in escaped.keyframes] == [round(CW / 2, 4),
                                                      round(1 - CW / 2, 4)])
whip = framing.sanitise(Track(keyframes=[Keyframe(0.0, 0.2), Keyframe(0.033, 0.8)]),
                        CW, 10.0)
check("a deliberate hard reframe survives — pan speed is taste, not safety",
      [k.cx for k in whip.keyframes] == [0.2, 0.8])
huge = framing.sanitise(Track(keyframes=[Keyframe(i / 100.0, 0.5)
                                         for i in range(TRACK_MAX_KEYFRAMES + 500)]),
                        CW, 1e9)
check("an oversized track is capped", len(huge.keyframes) == TRACK_MAX_KEYFRAMES)
check("a track sanitised to nothing becomes a centre crop",
      framing.sanitise(Track(keyframes=[Keyframe(float("nan"), 0.5)]),
                       CW, 10.0).keyframes == [Keyframe(0.0, 0.5)])
_before = Track(keyframes=[Keyframe(0.0, -5.0), Keyframe(99.0, 0.5)])
_after = framing.sanitise(_before, CW, 10.0)
check("sanitise leaves the caller's track alone on every path — it used to "
      "rewrite it in place when anything survived and copy when nothing did",
      _before.keyframes == [Keyframe(0.0, -5.0), Keyframe(99.0, 0.5)]
      and _after.keyframes != _before.keyframes)
check("sanitise carries the provenance across",
      framing.sanitise(Track(keyframes=[Keyframe(0.0, 0.5)], detector="yunet",
                             tier="best", coverage=0.9), CW, 10.0).detector == "yunet")
check("track round trip is lossless",
      track_from_dict(track_to_dict(solved)) == solved)
check("track round trip tolerates a partial hand-edited dict",
      track_from_dict({"keyframes": [{"t": 1, "cx": 0.5}]}).detector == "")

section("subject tracking — span arithmetic, stage 4b")
check("spans coalesce, including touching ones",
      detect.merge_spans([(5, 9), (0, 5), (22, 30), (20, 25)]) == [(0, 9), (20, 30)])
check("only uncovered footage is detected",
      detect.missing([(0, 10)], [(5, 20)]) == [(10, 20)])
check("a hole between two covered spans is found",
      detect.missing([(0, 10), (15, 20)], [(0, 20)]) == [(10, 15)])
check("fully cached means no detection at all",
      detect.missing([(0, 30)], [(5, 20)]) == [])
check("clip spans carry a margin so a moved cut stays cached",
      detect.clip_spans([Clip(10, 20, "a")]) == [(8.0, 22.0)])
check("the margin cannot reach below zero",
      detect.clip_spans([Clip(1.0, 5.0, "a")])[0][0] == 0.0)
check("adjacent clips merge into one span",
      len(detect.clip_spans([Clip(10, 20, "a"), Clip(21, 30, "b")])) == 1)
check("sample times sit on a grid anchored at zero, so extending a span "
      "cannot double-sample an instant",
      set(detect.sample_times([(0, 1)], 3.0)) & set(detect.sample_times([(1, 2)], 3.0))
      == {1.0})
raises("a non-positive sample rate is rejected", ValueError,
       detect.sample_times, [(0, 1)], 0.0)
check("a span is clamped to the end of the video, so the margin past the last "
      "frame is never recorded as detected",
      detect.clip_spans([Clip(10, 20, "a")], 21.0) == [(8.0, 21.0)])
# `cache_key` (detector, tier, video) is now the DB row key rather than a
# filename, so a caller-controlled tier cannot escape a directory through it —
# what it CAN do is produce a key containing a path separator, which would
# still be dangerous the moment `read_cache`'s legacy import builds
# `work / f"{key}.json"` from it. slugify strips exactly that.
check("the face cache key cannot escape the work directory through the tier",
      not set("/\\") & set(detect.cache_key(Path("/v/a.mp4"), "haar",
                                            "../../etc/passwd")))

# The regression this guards is the `--language ar` incident repeating: two
# videos rendered into one output directory shared a cache, so the second
# inherited the first's face positions with fallback=False and nothing flagged
# it. A key that omits an input is a key that returns another input's answer.
check("the face cache key separates two videos",
      detect.cache_key(Path("/v/a.mp4"), "yunet", "balanced")
      != detect.cache_key(Path("/v/b.mp4"), "yunet", "balanced"))
check("the face cache key covers the detector knobs, so lowering the score "
      "threshold is not a no-op on a warm work directory",
      detect.cache_key_for(Path("/v/a.mp4"))
      != _key_with(detect, "YUNET_SCORE", 0.9, Path("/v/a.mp4")))
check("the face cache key covers the detection width",
      detect.cache_key_for(Path("/v/a.mp4"))
      != _key_with(detect, "DETECT_WIDTH", 320, Path("/v/a.mp4")))
check("the same video keys the same twice",
      detect.cache_key_for(Path("/v/a.mp4")) == detect.cache_key_for(Path("/v/a.mp4")))
_real = Path(__file__).resolve()
check("the key follows the file, not just its name — a re-encode in place "
      "re-detects rather than reusing the old positions",
      detect.cache_key_for(_real) != detect.cache_key_for(_real.parent / "_harness.py"))

section("subject tracking — detector registry and model lookup")
# Structural, and not busywork: `fast` mapped to a detector that OpenCV 5.0
# deleted, and nothing in the suite noticed until a pip install did.
check("every tier maps to a detector",
      set(detect.TIER_DETECTOR) == set(TRACK_TIERS),
      str(sorted(set(TRACK_TIERS) - set(detect.TIER_DETECTOR))))
check("every mapped detector is one the code can actually build",
      set(detect.TIER_DETECTOR.values()) <= set(detect.DETECTORS),
      str(set(detect.TIER_DETECTOR.values()) - set(detect.DETECTORS)))
check("every tier has a sample rate",
      set(TRACK_SAMPLE_FPS) == set(TRACK_TIERS))
check("sample rates rise with the tier",
      TRACK_SAMPLE_FPS["fast"] < TRACK_SAMPLE_FPS["balanced"] < TRACK_SAMPLE_FPS["best"])

check("there is exactly one detector, so there is nothing to degrade to",
      detect.DETECTORS == ("yunet",))

# The weights are vendored rather than downloaded, so the failure mode is a
# missing or truncated file in the wheel — which these two catch and a
# functional test on a developer machine with a warm cache would not.
check("the bundled YuNet weights ship with the package",
      detect.BUNDLED_MODEL.exists(), str(detect.BUNDLED_MODEL))
check("the bundled weights are the model, not a git-lfs pointer",
      detect.BUNDLED_MODEL.exists()
      and detect.BUNDLED_MODEL.stat().st_size == 232_589
      and hashlib.sha256(detect.BUNDLED_MODEL.read_bytes()).hexdigest()
      == "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4")
check("the model licence travels with the weights",
      (detect.BUNDLED_MODEL.parent / "LICENSE.yunet").exists())

_yun = os.environ.get("QATF_YUNET_MODEL")
os.environ["QATF_YUNET_MODEL"] = "/definitely/not/here.onnx"
check("an override naming a missing file resolves to nothing — it must not "
      "silently fall back to the bundled copy",
      detect.yunet_model() is None)
_here = Path(__file__).resolve()
os.environ["QATF_YUNET_MODEL"] = str(_here)
check("an existing model path is honoured", detect.yunet_model() == _here)
os.environ["QATF_YUNET_MODEL"] = str(_here.parent / "." / _here.name)
check("the model path is canonicalised, so what gets logged is the real path",
      detect.yunet_model() == _here)
if _yun is None:
    os.environ.pop("QATF_YUNET_MODEL", None)
else:
    os.environ["QATF_YUNET_MODEL"] = _yun
check("with no override the bundled weights are used, so a fresh install "
      "tracks offline and first try",
      detect.yunet_model() == detect.BUNDLED_MODEL)
raises("an unknown tier cannot be probed", DetectorNotAvailable,
       detect.probe_detector, "nonsense")
raises("an unknown detector is rejected", DetectorNotAvailable,
       detect._open_detector, "nope", (64, 64))

section("subject tracking — the render seam")
check("track is a mode, and the static two are untouched",
      enc.REFRAME_MODES == ("crop", "blur", "track"))
# One assertion, not `exact or within-2px`: the tolerant clause subsumed the
# exact one, so a 1px regression passed and the precise half was decoration.
check("crop centre maps to the frame centre",
      enc.crop_x_px(0.5, 1920, 1080)
      == enc.even((1920 - enc.even(round(1080 * 9 / 16))) // 2),
      str(enc.crop_x_px(0.5, 1920, 1080)))
check("crop x is clamped inside the frame",
      enc.crop_x_px(-3.0, 1920, 1080) == 0
      and enc.crop_x_px(9.0, 1920, 1080) == 1920 - enc.even(round(1080 * 9 / 16)))
check("crop x is always even, so chroma cannot shimmer while panning",
      all(enc.crop_x_px(i / 97.0, 1920, 1080) % 2 == 0 for i in range(98)))
graph = enc.filtergraph("track", None, cmd_path=Path("/tmp/a.cmd"), x0=100)
check("track mode drives crop from sendcmd", "sendcmd=f='/tmp/a.cmd'" in graph)
check("track mode seeds the first frame", ":x=100:" in graph)
static = enc.filtergraph("track", None, x0=100)
check("a single-keyframe track needs no sendcmd file", "sendcmd" not in static)
raises("track mode with neither a path nor a seed is rejected", ValueError,
       enc.filtergraph, "track", None)
raises("an unknown mode is still rejected", ValueError, enc.filtergraph, "nope", None)
odd = enc.filtergraph("track", None, cmd_path=Path("/tmp/Ahmed's: clips/a.cmd"), x0=0)
check("the sendcmd path is escaped exactly as the ass path is",
      r"'\\\''" in odd and r"\:" in odd, odd.split("sendcmd=f=")[1][:44])

_cmd_file = Path(tempfile.gettempdir()) / "qatf-smoke-track.cmd"
enc.write_sendcmd(Track(keyframes=[Keyframe(0.0, 0.5), Keyframe(0.5, 0.6)]),
                  _cmd_file, 1920, 1080)
_written = _cmd_file.read_text(encoding="utf-8").splitlines()
check("sendcmd emits one integer command per keyframe",
      len(_written) == 2 and _written[0].startswith("0.000 crop x ")
      and _written[0].rstrip(";").split()[-1].isdigit())
check("nothing from the track reaches the script as text",
      all(c not in _cmd_file.read_text(encoding="utf-8") for c in "'\"$`"))
_cmd_file.unlink(missing_ok=True)

section("transcript health — detection")
from qatf.pipeline import health  # noqa: E402

_rep = [Word("a", 0.0, 0.1), Word("x", 0.1, 0.2), Word("x", 0.2, 0.3),
        Word("x", 0.3, 0.4), Word("x", 0.4, 0.5), Word("b", 0.5, 0.6)]
_runs = health.find_repetitions(_rep)
check("a run of four identical tokens is found",
      len(_runs) == 1 and _runs[0].token == "x" and _runs[0].count == 4,
      str(_runs))
check("the run records where it starts, for the log line",
      _runs[0].index == 1 and abs(_runs[0].start - 0.1) < 1e-9)
check("three in a row is not a run — people do repeat themselves",
      health.find_repetitions([Word("x", 0.0, 0.1), Word("x", 0.1, 0.2),
                               Word("x", 0.2, 0.3)]) == [])
check("punctuation does not split a run",
      len(health.find_repetitions([Word("x", 0.0, 0.1), Word("x.", 0.1, 0.2),
                                   Word("x", 0.2, 0.3), Word("x", 0.3, 0.4)])) == 1)

_bad = [Word("ok", 0.0, 0.4), Word("zero", 1.0, 1.0), Word("long", 2.0, 20.0)]
_defects = health.find_timing_defects(_bad)
check("a zero-length word is a defect",
      any(d.kind == "zero" and d.index == 1 for d in _defects), str(_defects))
check("a word longer than the span limit is a defect",
      any(d.kind == "long" and d.index == 2 for d in _defects), str(_defects))
check("an ordinary word is not a defect",
      all(d.index != 0 for d in _defects))
check("a 20ms word is a defect — below one glottal pulse, so not a real word",
      any(d.kind == "tiny" for d in health.find_timing_defects(
          [Word("ok", 0.0, 0.4), Word("الـ", 1.0, 1.02)])))
check("a NaN timing is a defect — every comparison against NaN is False, so an "
      "unchecked one reports as no defect at all",
      [d.kind for d in health.find_timing_defects(
          [Word("x", float("nan"), 1.0)])] == ["nonfinite"])
check("an infinite end is a defect",
      [d.kind for d in health.find_timing_defects(
          [Word("x", 0.0, float("inf"))])] == ["nonfinite"])

_src = [Word("a", 0.0, 0.1), Word("x", 0.1, 0.2), Word("x", 0.2, 0.3),
        Word("x", 0.3, 0.4), Word("x", 0.4, 0.5), Word("b", 0.5, 0.6)]
_times = [(w.start, w.end) for w in _src]
_fixed, _n = health.repair(_src)
check("the duplicates are blanked, the first is kept",
      [w.text for w in _fixed] == ["a", "x", "", "", "", "b"], str([w.text for w in _fixed]))
check("three duplicates were blanked", _n == 3, str(_n))
check("REPAIR PRESERVES THE WORD COUNT — edits.py is keyed by position",
      len(_fixed) == len(_times))
check("REPAIR NEVER TOUCHES A TIMING — snap anchors cuts on these",
      [(w.start, w.end) for w in _fixed] == _times)
check("a clean transcript is left alone",
      health.repair([Word("a", 0.0, 0.1), Word("b", 0.1, 0.2)])[1] == 0)

check("warnings name the timestamp so the clip can be inspected",
      any("242.0" in s for s in health.warnings([Word("x", 242.0, 258.0)])))
check("warnings do NOT re-report a repetition run — repair owns those, and the "
      "caller logs how many it blanked",
      health.warnings([Word("x", i / 10, 0.1 + i / 10) for i in range(6)]) == [])

check("captions skip a blanked token instead of emitting an empty word",
      [[w.text for w in line] for line in
       captions.group_words([Word("PHP", 0, 1), Word("", 1, 2), Word("ماتت", 2, 3)])]
      == [["PHP", "ماتت"]])

# `score_transcript.speech_intervals` used to fall back to `duration = 0.0`
# when `probe_duration` couldn't determine one (raw stream, still-growing
# recording, missing metadata). That silently returned an empty speech list,
# so `uncovered_speech` reported zero uncovered speech — a failed measurement
# read as a clean pass, on the one metric whose whole job is to be the guard
# on every later ASR-tuning experiment. It must now raise instead. Imported
# locally (not at module top) to keep this file's own import block untouched
# by a sibling test module it otherwise has no reason to depend on; `tests/`
# is already sys.path[0] when this file runs as `python tests/smoke_pipeline.py`.
import score_transcript  # noqa: E402

from qatf.core.errors import CommandFailed  # noqa: E402

_saved_probe_duration = score_transcript.probe_duration
score_transcript.probe_duration = lambda path: None
try:
    raises("speech_intervals raises rather than silently reporting zero "
           "uncovered speech when duration cannot be determined",
           CommandFailed, score_transcript.speech_intervals, Path("no-such-file.wav"))
finally:
    score_transcript.probe_duration = _saved_probe_duration

# `score()`'s own window filter used to be `w.start >= since`, and NaN >= 0.0
# is False — so a NaN-start word vanished from `sel` in EVERY window,
# whole-file included, rather than only being excluded from a later window it
# genuinely doesn't belong to. That silently under-counted `words` and made
# `nonfinite_timings` unable to ever be nonzero, defeating the reason that key
# is in `_WORSE_IF_UP` at all — the identical trap `find_timing_defects` above
# was fixed for, one layer up. Two of four words below have a non-finite start
# on purpose: one NaN, one +inf, so the fix is checked against both flavours of
# "not comparable to a float" that IEEE 754 has.
_nan_words = [Word("a", 0.0, 1.0), Word("b", float("nan"), 2.0),
             Word("c", 3.0, 4.0), Word("d", float("inf"), 5.0)]
_nan_scored = score_transcript.score(_nan_words, [])
check("score() counts a NaN/inf-start word rather than silently dropping it",
      _nan_scored["words"] == 4, str(_nan_scored["words"]))
check("...and both are reported as nonfinite timing defects, not lost",
      _nan_scored["nonfinite_timings"] == 2, str(_nan_scored["nonfinite_timings"]))

# `_require_readable`'s probe used to be `path.read_text(encoding="utf-8")`,
# which is fine for the two JSON arguments but not for `--audio`: a WAV is
# binary from its first byte (the RIFF header), so that probe raised
# UnicodeDecodeError — uncaught, since only OSError was handled — and the
# whole run died exit 1, the exact ambiguity this helper exists to remove.
# Proven here against a real binary file that is actually committed to the
# repo, not one this test writes itself, so the check cannot pass vacuously:
# qatf/pipeline/detect.py loads this exact ONNX file as the YuNet
# face-detection model, so it is guaranteed present wherever the pipeline
# package is, and it is committed binary (not text) — see its own LICENSE
# file alongside it.
_onnx = Path(pipeline.__file__).parent / "assets" / "face_detection_yunet_2023mar.onnx"
check("_require_readable accepts a real binary file (committed, not "
      "written by this test) instead of raising UnicodeDecodeError trying "
      "to read it as utf-8 text",
      _onnx.is_file() and score_transcript._require_readable(_onnx, "onnx fixture") == _onnx,
      str(_onnx))

section("scorer reads a transcript from either store")
# `score_transcript.load_words` used to accept only a JSON path. The stage-2
# sweep recorded in docs/quality.md compares runs SIDE BY SIDE as files —
# several sweep-*.json transcripts sit in the repo root from a real
# measurement session — so a scorer that can only read the live database
# could never diff today's run against one taken last week. Both forms have
# to keep working, hence this check on top of the manual verification against
# the real sweep transcripts (docs/quality.md; those files are gitignored, so
# they cannot be the fixture here).
import json  # noqa: E402

_scw = Path(tempfile.mkdtemp(prefix="qatf-score-"))
_sc_plain = _scw / "words-plain.json"
_sc_plain.write_text(
    json.dumps({"words": [{"text": "a", "start": 0.0, "end": 0.5},
                          {"text": "b", "start": 0.5, "end": 1.0}]}),
    encoding="utf-8")
check("load_words still reads a plain words-*.json path, unchanged",
      [w.text for w in score_transcript.load_words(_sc_plain)] == ["a", "b"])

_sc_key = asr.cache_key("large-v3", "ar")
asr.write_cache(_scw, _sc_key,
                Transcript(words=[Word("كلمة", 0.0, 0.5)], language="ar"))
check("load_words also reads a db:<database>#<key> string, so the sweep "
      "tooling keeps working once a transcript lives in SQLite instead of a "
      "words-*.json file",
      [w.text for w in score_transcript.load_words(f"db:{_scw / 'qatf.db'}#{_sc_key}")]
      == ["كلمة"])

try:
    score_transcript.load_words(f"db:{_scw / 'qatf.db'}#no-such-key")
    check("a missing db key is reported and exits, rather than silently "
          "reading as an empty transcript", False, "did not raise")
except SystemExit as exc:
    check("a missing db key exits 2 — the same usage-error code "
          "_require_readable uses for a missing plain path — so a typo'd key "
          "reads as distinguishable from a real scoring regression (exit 1)",
          exc.code == 2, str(exc.code))

# Fix round 1 (reviewer-reproduced): the first `db:` implementation
# hand-rolled `SELECT ... FROM transcripts` instead of calling
# `asr.read_cache`, which dropped two things `read_cache` already does — fall
# back to importing a legacy `words-*.json` when there is no row yet, and
# close its own connection. The two checks below are the reviewer's
# reproduction, kept as regression tests.
_legw = Path(tempfile.mkdtemp(prefix="qatf-score-legacy-"))
_legk = asr.cache_key("large-v3", "ar")
(_legw / f"{_legk}.json").write_text(
    json.dumps({"words": [{"text": "أ", "start": 0.0, "end": 0.4},
                          {"text": "ب", "start": 0.4, "end": 0.9}]},
               ensure_ascii=False),
    encoding="utf-8")
_via_plain = [w.text for w in score_transcript.load_words(_legw / f"{_legk}.json")]
try:
    # Caught here, not left to propagate: the pre-fix hand-rolled `db:`
    # branch raised an UNCAUGHT SystemExit(2) on exactly this input (no row
    # yet, no fallback), which would otherwise abort this whole test script
    # rather than let the harness record one FAIL and keep going.
    _via_db = [w.text for w in score_transcript.load_words(
        f"db:{_legw / 'qatf.db'}#{_legk}")]
except SystemExit as exc:
    _via_db = f"<SystemExit {exc.code}>"
check("a work directory holding ONLY a legacy words-*.json (no qatf.db yet "
      "— the exact shape run-fixed/.work/ is in) scores identically through "
      "the plain path and through db: — the hand-rolled SELECT used to fail "
      "this with 'no transcript ... in ...' and exit 2",
      _via_plain == _via_db == ["أ", "ب"], f"{_via_plain} vs {_via_db}")

_badw = Path(tempfile.mkdtemp(prefix="qatf-score-badpath-"))
_bad_db = _badw / "qatf.db"
_exit_code = None
try:
    score_transcript.load_words(f"db:{_bad_db}#no-such-key")
except SystemExit as exc:
    _exit_code = exc.code
check("db: naming a database that does not exist, with no legacy file to "
      "fall back to, exits 2 and creates NOTHING — db.connect (called "
      "inside read_cache) creates the database file and its parent "
      "directory as a side effect of opening a connection, so a read-only "
      "scoring tool must refuse before ever reaching it on a path with "
      "nothing to read",
      _exit_code == 2 and not _bad_db.exists(),
      f"exit={_exit_code}, created={_bad_db.exists()}")

section("decode parameters — stage 2")
check("DECODE carries the VAD settings so a sweep has one place to change",
      "vad_parameters" in asr.DECODE
      and "min_silence_duration_ms" in asr.DECODE["vad_parameters"])
_merged = asr.merge_decode({"beam_size": 9})
check("an override merges over the defaults", _merged["beam_size"] == 9)
check("and leaves the rest intact",
      _merged["vad_parameters"] == asr.DECODE["vad_parameters"])
check("merging does not mutate DECODE itself",
      "beam_size" not in asr.DECODE or asr.DECODE.get("beam_size") != 9)
_nested = asr.merge_decode({"vad_parameters": {"speech_pad_ms": 200}})
check("a nested override merges rather than replacing the whole dict",
      _nested["vad_parameters"]["min_silence_duration_ms"]
      == asr.DECODE["vad_parameters"]["min_silence_duration_ms"]
      and _nested["vad_parameters"]["speech_pad_ms"] == 200)
# The two checks above both pass even on a broken `dict(DECODE)` shallow copy:
# a shared nested dict still equals itself, and the merge still reads back the
# override it just wrote into the shared object. Neither check can fail on the
# exact bug merge_decode's own docstring warns about. These two check the thing
# that actually distinguishes a copy from a shared reference.
check("the merged nested dict is a COPY, not the module's own object",
      _nested["vad_parameters"] is not asr.DECODE["vad_parameters"])
check("a nested override does not leak into DECODE — every later sweep run "
      "would silently inherit it",
      "speech_pad_ms" not in asr.DECODE["vad_parameters"])

section("per-word overlay — SQLite")
_ew = Path(tempfile.mkdtemp(prefix="qatf-ed-"))
check("no overlay is an empty list, not an error", edits.load(_ew, "job1") == [])
edits.save(_ew, "job1", [edits.Edit(index=1, was="من", text="مين")])
_got = edits.load(_ew, "job1")
check("the overlay round trips",
      len(_got) == 1 and _got[0].index == 1 and _got[0].text == "مين")
check("it records what it replaced, so a moved transcript goes stale rather "
      "than landing on an unrelated word", _got[0].was == "من")
check("scopes do not leak into each other", edits.load(_ew, "job2") == [])

section("per-word overlay — an explicitly cleared overlay stays cleared")
# Reproduces the resurrection bug found in fix round 1: a pre-SQLite
# word-edits.json is (by design) left on disk after the first import — see
# `_load_legacy`'s docstring. Before the `imported` marker table existed,
# `load` treated "zero rows for this scope" as one state whether the scope
# had never been written OR had just been explicitly cleared, so it fell
# through to the still-present legacy file and re-imported it — silently
# undoing the very correction `save(work, scope, [])` just removed.
# `PUT /jobs/{id}/transcript` with the pristine transcript IS how a user
# undoes a correction (`save`'s own docstring says so), so this is that undo
# reverting itself on the next `GET`.
import json  # noqa: E402

_lw = Path(tempfile.mkdtemp(prefix="qatf-ed-legacy-"))
(_lw / edits.FILENAME).write_text(
    json.dumps({"edits": [{"index": 3, "was": "X", "text": "CORRECTED"}]}),
    encoding="utf-8")
_first = edits.load(_lw, "jobL")
check("first load imports the legacy file",
      len(_first) == 1 and _first[0].text == "CORRECTED", str(_first))
edits.save(_lw, "jobL", [])   # the user explicitly clears every correction
_second = edits.load(_lw, "jobL")
check("AN EXPLICITLY CLEARED OVERLAY DOES NOT COME BACK FROM THE DEAD — the "
      "legacy file is still on disk and must not be re-imported on the next "
      "read just because the table is empty again",
      _second == [], str(_second))
check("the legacy file itself is untouched — nothing in the upgrade path "
      "may delete it, import or no", (_lw / edits.FILENAME).is_file())

section("per-word overlay — the legacy file stays the interface (finding 1)")
# Fixing the resurrection bug above by making `load` import the legacy file AT
# MOST ONCE, tracked by a bare marker, broke the CLI's only interface: `save`
# has exactly one caller (the API's PUT /transcript), so `<out>/.work/
# word-edits.json` IS how a CLI user writes a correction — CLAUDE.md, docs/
# cli.md, docs/quality.md and docs/troubleshooting.md all say so. Once a scope
# had been imported once, `load`'s `if found: return found` early-exited on
# the DB rows forever, so re-editing the file after the first run was silently
# ignored and there was no way to force a re-import short of hand-editing
# qatf.db. The marker now records the file's mtime, not just that an import
# happened, so `load` re-imports whenever the file has moved since — the file
# stays the interface for a CLI user with no flag to remember.
_lw1 = Path(tempfile.mkdtemp(prefix="qatf-ed-cli-"))
_legacy1 = _lw1 / edits.FILENAME
_legacy1.write_text(
    json.dumps({"edits": [{"index": 0, "was": "A", "text": "FIRST"}]}),
    encoding="utf-8")
_first_cli = edits.load(_lw1, "jobCLI")
check("first load imports the legacy file",
      len(_first_cli) == 1 and _first_cli[0].text == "FIRST", str(_first_cli))

# Re-edit the file exactly the way a CLI user would: change the text, and the
# mtime moves forward. Force it forward with os.utime rather than trusting a
# back-to-back write to land on a different mtime — this must not flake on a
# filesystem whose mtime resolution is coarser than this test runs in.
_legacy1.write_text(
    json.dumps({"edits": [{"index": 0, "was": "A", "text": "SECOND"}]}),
    encoding="utf-8")
_bumped1 = _legacy1.stat().st_mtime + 5
os.utime(_legacy1, (_bumped1, _bumped1))
_second_cli = edits.load(_lw1, "jobCLI")
check("EDITING THE FILE AGAIN AFTER THE FIRST RUN IS PICKED UP, NOT IGNORED "
      "— this was the bug: 'load' returned the stored DB rows forever once a "
      "scope had been imported once, and a CLI user had no other way in",
      len(_second_cli) == 1 and _second_cli[0].text == "SECOND", str(_second_cli))

# Clearing the CLI's only interface has to actually clear the correction too,
# not just get ignored the same way a re-edit was.
_legacy1.write_text(json.dumps({"edits": []}), encoding="utf-8")
_bumped1b = _legacy1.stat().st_mtime + 5
os.utime(_legacy1, (_bumped1b, _bumped1b))
_emptied_cli = edits.load(_lw1, "jobCLI")
check("emptying the legacy file and re-loading returns no corrections",
      _emptied_cli == [], str(_emptied_cli))

section("per-word overlay — save() marks the scope without a prior load() (finding 2)")
# `save` never wrote the `imported` marker — only `_import_legacy` did — and
# `put_transcript` (api/routers/plan.py) never calls `load` before it calls
# `save`. So for a pre-SQLite job whose word-edits.json still exists, a client
# that PUTs a correction without ever GETting the transcript first left the
# marker unset. The documented undo — PUT the pristine transcript back, which
# `diff` turns into `save(work, scope, [])` — then reverted ITSELF on the next
# `load`, which fell through to the still-present legacy file and reimported
# the stale correction. Reproduced end to end through the real HTTP API in
# smoke_api.py; this is the same bug from the pipeline side, with no HTTP
# layer to obscure it.
_lw2 = Path(tempfile.mkdtemp(prefix="qatf-ed-api-"))
_legacy2 = _lw2 / edits.FILENAME
_legacy2.write_text(
    json.dumps({"edits": [{"index": 5, "was": "من", "text": "مين"}]}),
    encoding="utf-8")
# save() called directly, no load() first — exactly what put_transcript does.
edits.save(_lw2, "jobAPI", [edits.Edit(index=2, was="X", text="Y")])
edits.save(_lw2, "jobAPI", [])   # the user clears it; still no load() ever ran
_after_clear = edits.load(_lw2, "jobAPI")
check("A save() WITH NO PRIOR load() STILL MARKS THE SCOPE — a PUT that never "
      "followed a GET does not leave the clear reverting itself on the next "
      "read", _after_clear == [], str(_after_clear))

section("per-word overlay — spelling fixes")
_sw = Path(tempfile.mkdtemp(prefix="qatf-sp-"))
edits.save(_sw, "s", [edits.Edit(0, "a", "A")])
_added = edits.add_spelling(_sw, "s", [edits.Edit(0, "a", "Z", by="spelling"),
                                       edits.Edit(1, "كفايه", "كفاية", by="spelling")])
check("a hand edit is never overwritten",
      _added == 1 and edits.load(_sw, "s")[0].text == "A")
check("the spelling fix is stored as spelling", edits.load(_sw, "s")[1].by == "spelling")
check("a hand edit loads as hand", edits.load(_sw, "s")[0].by == "hand")
check("carry_by keeps an unchanged spelling fix",
      edits.carry_by([edits.Edit(1, "كفايه", "كفاية")], edits.load(_sw, "s"))[0].by
      == "spelling")
check("carry_by does not keep a spelling mark on a different text",
      edits.carry_by([edits.Edit(1, "كفايه", "other")], edits.load(_sw, "s"))[0].by
      == "hand")
check("the by field survives to_dicts/from_dicts",
      edits.from_dicts(edits.to_dicts([edits.Edit(1, "a", "b", by="spelling")]))[0].by
      == "spelling")
check("the once-marker starts unset", not edits.spelling_done(_sw, "s"))
edits.mark_spelling_done(_sw, "s")
edits.mark_spelling_done(_sw, "s")
check("the once-marker sticks", edits.spelling_done(_sw, "s"))
check("the once-marker is per scope", not edits.spelling_done(_sw, "other"))
edits.save(_sw, "s", [])
check("a spelling fix a person undid is gone from the overlay",
      edits.load(_sw, "s") == [])

# a legacy file replaces hand rows only; a spelling row survives unless named
_lw3 = Path(tempfile.mkdtemp(prefix="qatf-sp-leg-"))
edits.save(_lw3, "s", [edits.Edit(0, "h", "H")])
edits.add_spelling(_lw3, "s", [edits.Edit(1, "x", "X1", by="spelling"),
                               edits.Edit(2, "y", "Y2", by="spelling")])
_leg3 = _lw3 / edits.FILENAME
_leg3.write_text(json.dumps({"edits": [{"index": 1, "was": "x", "text": "FILE"}]}),
                 encoding="utf-8")
_bump3 = _leg3.stat().st_mtime + 5
os.utime(_leg3, (_bump3, _bump3))
_re3 = {e.index: e for e in edits.load(_lw3, "s")}
check("re-import drops the old hand row the file no longer names", 0 not in _re3)
check("the file wins at an index it names, and is hand",
      _re3[1].text == "FILE" and _re3[1].by == "hand")
check("a spelling row the file does not name survives, and load returns it",
      2 in _re3 and _re3[2].by == "spelling")

section("face cache — SQLite")
_dw = Path(tempfile.mkdtemp(prefix="qatf-fc-"))
_dk = detect.cache_key(Path(__file__), "yunet", "balanced")
check("two videos get different keys — one output directory used to serve the "
      "first video's faces to the second",
      _dk != detect.cache_key(Path(__file__).parent / "_harness.py",
                              "yunet", "balanced"))
detect.write_cache(_dw, _dk, [(0.0, 4.0)],
                   [Detection(t=1.0, cx=0.5, cy=0.5, w=0.1, h=0.15, score=0.9)])
_spans, _dets = detect.read_cache(_dw, _dk)
check("the face cache round trips", _spans == [(0.0, 4.0)] and len(_dets) == 1)
check("a miss is empty, not an error", detect.read_cache(_dw, "nope") == ([], []))

section("import boundary — qatf.cli stays free of pydantic and fastapi")
# CLAUDE.md and docs/architecture.md both claim "there is a check for this in
# the smoke suite." There never was — nothing anywhere asserted it, so a stray
# module-level `import fastapi` in qatf/cli could ship and both docs would
# keep saying otherwise. The invariant is real: the CLI must install and run
# without the `[api]` extra, and `pip install -e ".[api,anthropic]"` must not
# drag in the OpenAI SDK (see "Import cost is deliberate too" in CLAUDE.md).
#
# This cannot be checked in-process. By this point in the file `qatf.pipeline`
# and a dozen of its stage modules are already imported, so a plain
# `'pydantic' not in sys.modules` here would report a false PASS if nothing in
# this whole suite happens to import them — or a false FAIL for a reason that
# has nothing to do with qatf.cli if something later in the file does. Only a
# subprocess that imports NOTHING but qatf.cli — starting from a completely
# clean sys.modules — can answer the question honestly. It imports the
# submodules too (parser.py, runner.py), not just the package `__init__`, so
# an eager import buried in either one is caught as well.
_cli_probe = subprocess.run(
    [sys.executable, "-c",
     "import qatf.cli, qatf.cli.parser, qatf.cli.runner, sys; "
     "print('pydantic' in sys.modules); print('fastapi' in sys.modules)"],
    capture_output=True, text=True, cwd=str(Path(__file__).resolve().parent.parent),
)
_cli_lines = _cli_probe.stdout.splitlines()
check("qatf.cli import subprocess ran cleanly", _cli_probe.returncode == 0,
      (_cli_probe.stderr or "")[-500:])


def _cli_free_of(name: str, index: int) -> None:
    # The probe's raw stdout is worth printing when this fails — it says which
    # of the two lines came back True, and shows a truncated/absent line if the
    # subprocess died mid-import. It is NOT worth printing when it passes:
    # `check` echoes `detail` unconditionally, so passing it always would append
    # a bare "False\nFalse" to a green run for every one of these.
    ok = _cli_lines[index:index + 1] == ["False"]
    check(f"qatf.cli import does not pull in {name}", ok,
          "" if ok else f"probe stdout: {_cli_probe.stdout!r}")


_cli_free_of("pydantic", 0)
_cli_free_of("fastapi", 1)

section("layering — core imports nothing of ours")
# `api -> jobs -> pipeline -> llm -> core`, and core sits at the bottom. Both
# CLAUDE.md and the README state that core imports nothing of ours, and for a
# long time that was simply false: `Settings.model` did a lazy
# `from ..llm.presets import PRESETS` inside the property body, which is a
# backwards import that no reader of the import block at the top of the file
# would ever see. A lazy import is still a dependency; it just hides from
# inspection until it runs.
#
# Source text, not sys.modules: the whole point is to catch an import that is
# deferred to call time, and a deferred import is absent from sys.modules
# precisely when nobody has called the function yet.
_CORE_DIR = Path(__file__).resolve().parent.parent / "qatf" / "core"
_SIBLINGS = ("pipeline", "llm", "jobs", "api", "cli")
_core_offenders: list[str] = []
for _path in sorted(_CORE_DIR.glob("*.py")):
    for _lineno, _line in enumerate(
            _path.read_text(encoding="utf-8").splitlines(), start=1):
        _stripped = _line.strip()
        if _stripped.startswith("#"):
            continue
        for _sib in _SIBLINGS:
            # `from ..llm...` / `from qatf.llm...` / `import qatf.llm...`
            if (f"from ..{_sib}" in _stripped
                    or f"from qatf.{_sib}" in _stripped
                    or f"import qatf.{_sib}" in _stripped):
                _core_offenders.append(f"{_path.name}:{_lineno}: {_stripped}")

check("no module in qatf/core imports a sibling package, at any indent level",
      _core_offenders == [], "; ".join(_core_offenders))

section("packaging — the wheel carries the licence it claims")
# `license = "Apache-2.0"` in pyproject.toml is a metadata CLAIM. Sections 4(a)
# and 4(d) of that licence require the artifact to carry the licence text and
# the NOTICE, and hatchling resolves `license-files` relative to the project
# root — qatf-backend/ — not the repo root. So these copies exist, and a copy
# that drifts from its original is worse than no copy: the wheel would ship
# terms that differ from the ones the repository publishes.
_BACKEND = Path(__file__).resolve().parent.parent
_REPO = _BACKEND.parent
for _name in ("LICENSE", "NOTICE"):
    _local, _root = _BACKEND / _name, _REPO / _name
    if not check(f"qatf-backend/{_name} exists for the wheel to bundle",
                 _local.is_file()):
        continue
    check(f"qatf-backend/{_name} is byte-identical to the repo root's",
          _local.read_bytes() == _root.read_bytes(),
          f"{_name} has drifted — copy the root file over it")

section("settings precedence — saved over env over default")
_env = {"QATF_LLM_PROVIDER": "ollama", "QATF_LLM_MODEL": "qwen3:14b"}
check("environment seeds when nothing is saved",
      config.effective_settings({}, _env).llm_provider == "ollama")
check("a saved value beats the environment",
      config.effective_settings({"llm_provider": "openrouter"}, _env).llm_provider
      == "openrouter")
check("an unsaved key still falls through to the environment",
      config.effective_settings({"llm_provider": "openrouter"}, _env).llm_model
      == "qwen3:14b")
check("with neither, the dataclass default stands",
      config.effective_settings({}, {}).llm_provider == "anthropic")
# The table is a file someone can edit. The allowlist has to hold on the way
# OUT, not only when a request comes in.
check("a row for a non-editable key is ignored on read",
      config.effective_settings({"media_root": "/etc"}, {}).media_root
      == Settings.from_env({}).media_root,
      str(config.effective_settings({"media_root": "/etc"}, {}).media_root))
check("numbers survive the round trip as numbers",
      config.effective_settings({"workers": 3, "llm_timeout": 30.0}, {}).workers == 3)
check("the editable set is exactly the eight the design names",
      frozenset({
          "llm_provider", "llm_model", "llm_base_url", "llm_effort",
          "llm_thinking", "llm_max_tokens", "llm_timeout", "workers",
      }) == config.EDITABLE,
      str(sorted(config.EDITABLE)))
# The toggle is a bool through every layer the env can reach it from. A string
# that merely looked boolean would read back truthy and leave thinking ON.
check("QATF_LLM_THINKING defaults on", Settings.from_env({}).llm_thinking is True)
check("QATF_LLM_THINKING=off turns it off",
      Settings.from_env({"QATF_LLM_THINKING": "off"}).llm_thinking is False)
check("QATF_LLM_THINKING=false turns it off",
      Settings.from_env({"QATF_LLM_THINKING": "false"}).llm_thinking is False)
check("a saved False survives effective_settings (falsy, but not None)",
      config.effective_settings({"llm_thinking": False}, {}).llm_thinking is False)
raises("QATF_LLM_THINKING=maybe is refused, not guessed", ValueError,
       Settings.from_env, {"QATF_LLM_THINKING": "maybe"})
check("effective_settings returns a new object rather than mutating one",
      config.effective_settings({}, {}) is not config.effective_settings({}, {}))


section("transcript enhancement — the scope is a SERVER rule")
from qatf.pipeline import enhance  # noqa: E402

_ew = [Word("بايسون", 0.0, 0.5), Word("من", 1.0, 1.5), Word("اا", 2.0, 2.2)]
_terms = ["بايثون", "فلاتر"]


def _sg(index, was, text):
    return enhance.Suggestion(index=index, was=was, text=text, why="w")


_kept, _why = enhance.validate([_sg(0, "بايسون", "بايثون")], _ew, _terms)
check("a near-miss of a listed term is kept", len(_kept) == 1, str(_why))
_kept, _why = enhance.validate([_sg(2, "اا", "")], _ew, _terms)
check("a blank replacement is kept — that is how a filler is dropped",
      len(_kept) == 1, str(_why))

# The prompt ASKS the model to leave ordinary words alone; this ENFORCES it.
# من -> مين is the case CLAUDE.md calls unfixable by rule, and no amount of
# model confidence should get it through.
_kept, _why = enhance.validate([_sg(1, "من", "مين")], _ew, _terms)
check("an out-of-vocabulary replacement is refused however plausible",
      _kept == [] and "out of scope" in _why[0], str(_why))

# The guard against the failure mode measured on this project today: models
# copying labels rather than computing from them produces a WRONG INDEX.
_kept, _why = enhance.validate([_sg(1, "بايسون", "بايثون")], _ew, _terms)
check("a miscounted index is discarded, not applied to an unrelated word",
      _kept == [] and "miscounted" in _why[0], str(_why))
_kept, _why = enhance.validate([_sg(99, "بايسون", "بايثون")], _ew, _terms)
check("an index past the end is discarded",
      _kept == [] and "out of range" in _why[0], str(_why))
_kept, _why = enhance.validate([_sg(0, "بايسون", "بايسون")], _ew, _terms)
check("a no-op is discarded", _kept == [] and "no-op" in _why[0], str(_why))

# MEASURED, and it is why deletion is gated. Against the real 511-word Arabic
# transcript, qwen3-235b proposed deleting `لك` ("for you") — an ordinary word
# used SIX times. The scope rule bounded replacements to listed terms and left
# "" unconstrained, so a delete could take any word at all.
#
# A decoder artefact is by its nature a one-off; a real word recurs. Refusing to
# delete a token that appears more than once removes the whole "deleted a common
# word" class. It does not make deletion safe — a real word used once can still
# go — which is why the pass is reviewed rather than applied.
_rep = [Word("اا", 0.0, 0.2), Word("لك", 1.0, 1.2), Word("لك", 2.0, 2.2),
        Word("لك", 3.0, 3.2)]
_kept, _why = enhance.validate([_sg(0, "اا", "")], _rep, _terms)
check("a one-off token may be deleted", len(_kept) == 1, str(_why))
_kept, _why = enhance.validate([_sg(1, "لك", "")], _rep, _terms)
check("a token used more than once may NOT be deleted — it is a real word",
      _kept == [] and "occurs" in _why[0], str(_why))

check("build_prompt numbers the words and skips blanks",
      ("0" + chr(9) + "بايسون") in enhance.build_prompt(_ew, _terms)
      and (chr(9) + chr(10)) not in enhance.build_prompt(
          [Word("a", 0, 1), Word("", 1, 2)], _terms))
check("a missing vocab file is an empty list, not an error",
      enhance.load_vocab(Path("no-such-file-xyz.txt")) == [])
check("the shipped vocab file is found and non-empty",
      len(enhance.load_vocab()) > 10, str(len(enhance.load_vocab())))

_parsed = enhance.parse_suggestions(
    '{"suggestions": [{"index": 3, "was": "x", "text": "y", "why": "z"}]}')
check("suggestions parse from the wrapper shape",
      _parsed[0].index == 3 and _parsed[0].text == "y")
raises("prose instead of JSON is refused", ModelResponseError,
       enhance.parse_suggestions, "sure, here you go")

section("captions: capsule geometry and colour")
from qatf.core import constants as K  # noqa: E402

check("ASS colour is BGR, not RGB", captions.ass_bgr("#B4560A") == "&H000A56B4&")
check("ass_bgr tolerates a missing hash", captions.ass_bgr("B4560A") == "&H000A56B4&")
check("the chosen pill fill is the measured 4.91:1 colour", K.PILL_FILL == "#B4560A")


def _wcag_contrast(hex_color: str) -> float:
    """WCAG 2.x contrast ratio of opaque white TEXT against `hex_color`.

    Computed, not eyeballed — the whole point of this helper. The check above
    pins `PILL_FILL` against its own literal, which cannot catch the *4.91:1*
    claim in that check's own label being wrong: swap the constant for any
    other 7-character string and it still passes. This one does the actual
    WCAG relative-luminance arithmetic, so the documented ratio is falsifiable
    rather than decorative. White's relative luminance is exactly 1.0, so it
    never needs computing on the numerator side."""
    h = hex_color.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))

    def _lin(channel: int) -> float:
        c = channel / 255.0
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    lum = 0.2126 * _lin(r) + 0.7152 * _lin(g) + 0.0722 * _lin(b)
    return (1.0 + 0.05) / (lum + 0.05)


_pill_contrast = _wcag_contrast(K.PILL_FILL)
check("computed contrast of white on the pill fill clears the 4.5:1 floor",
      _pill_contrast >= 4.5, f"{_pill_contrast:.2f}:1")
# Chosen 2026-10-16 from real frames: All white — nothing dimmed, only the
# pill marks the spoken word.
check("dimming is off: every word fully white", K.CAPTION_DIM_ALPHA == 0x00)
# The pill style's own look, chosen from real frames of a 4K Arabic job. Each
# is pill-only; `pop` keeps FONT_SIZE / OUTLINE, which its numbers depend on.
check("pill size is 144", K.PILL_FONT_SIZE == 144)
check("pill letters have no outline", K.PILL_OUTLINE == 0)
check("pop keeps its own size and outline",
      captions.FONT_SIZE == 64 and captions.OUTLINE == 4)
check("the word gap clears the pill's overhang",
      K.PILL_WORD_GAP > K.PILL_PAD_X, f"{K.PILL_WORD_GAP} vs {K.PILL_PAD_X}")
# Not cosmetic: the capsule paints over the lower layer's outline, so padding
# under the outline width leaves a dark fringe around the active word.
check("horizontal pill padding clears the pill style's outline",
      K.PILL_PAD_X > K.PILL_OUTLINE, f"{K.PILL_PAD_X} vs {K.PILL_OUTLINE}")

_p = captions.capsule_path(200, 80)
check("capsule path starts with a move", _p.startswith("m "))
check("capsule path uses only drawing commands and integers",
      all(tok in ("m", "l", "b") or re.fullmatch(r"-?\d+", tok)
          for tok in _p.split()), _p[:80])
check("capsule path has four bezier corners", _p.count("b ") == 4)
_toks = _p.split()
check("capsule path closes on its start point",
      _toks[-2:] == [str(80 // 2), "0"], " ".join(_toks[-4:]))
check("a capsule on a tiny box does not invert",
      "-" not in captions.capsule_path(10, 80))

section("captions: youtube pill style")


def dialogue_lines(body: str) -> list[list[str]]:
    """Each Dialogue split into its 10 header fields plus the text."""
    return [ln.split(",", 9) for ln in body.split("[Events]")[1].splitlines()
            if ln.startswith("Dialogue")]


_ltr = [Word("hello", 0.0, 0.4), Word("world", 0.4, 0.9)]
_ar = [Word("إحنا", 0.0, 0.4), Word("بنتكلم", 0.4, 0.9), Word("عن", 0.9, 1.2)]

_yp = captions.build_ass(Clip(0.0, 5.0, "t"), _ltr, Path("_tmp_yt.ass"),
                         style="youtube", measurer=_M)
_body = _yp.read_text(encoding="utf-8")
_dl = dialogue_lines(_body)

check("every word is positioned absolutely", all("\\pos(" in d[9] for d in _dl))
check("three events per word", len(_dl) == 3 * len(_ltr))
check("layers 0, 1 and 2 are all used",
      {d[0].split(":")[1].strip() for d in _dl} == {"0", "1", "2"})
check("the capsule is a drawing event",
      any("\\p1" in d[9] and "m " in d[9] for d in _dl))
check("the capsule uses the measured pill fill",
      any(captions.ass_bgr(K.PILL_FILL) in d[9] for d in _dl))

# CRITICAL FIX (post-review): capsule_path floors its own drawing width to
# 2*radius so the rounded caps cannot invert on a short word, but `px` used to
# be computed from the UN-floored width — so for any word narrower than the
# line height, capsule_path silently drew wider than `px` assumed and the pill
# rendered off-centre on its word. Invisible in the .ass file, the exact
# failure class this project records twice already.
#
# "a" (one character) under FakeMeasurer: box.width=10 -> pw candidate
# 10 + 2*18 = 46. ink_extents("a") = (21, -11) -> visual height 32 -> ph =
# 32 + 2*8 = 48 -> r = 24 -> 2*radius = 48. pw = max(46, 48) = 48, which
# trips the clamp by 2px. (A longer word, e.g. the original "hi", no longer
# trips this clamp once ink_extents is text-length-sensitive: its ph grows
# faster than a short word's width, so the floor stops binding past one
# character under these fake numbers — this test only needs SOME word that
# still trips it.)
_short = [Word("a", 0.0, 0.5)]
_sp = captions.build_ass(Clip(0.0, 5.0, "t"), _short, Path("_tmp_yt_short.ass"),
                         style="youtube", measurer=_M)
_sdl = dialogue_lines(_sp.read_text(encoding="utf-8"))
_capsule = next(d for d in _sdl if d[0].split(":")[1].strip() == "1")
_bright = next(d for d in _sdl if d[0].split(":")[1].strip() == "2")
_cap_px = float(re.search(r"\\pos\((-?\d+(?:\.\d+)?),", _capsule[9]).group(1))
# The drawing sits between the override block's closing `}` and the trailing
# `{\p0}`; its largest coordinate along the path is the drawn width.
_path_text = _capsule[9].split("}", 1)[1].rsplit("{", 1)[0]
_drawn_width = max(int(tok) for tok in _path_text.split() if tok.lstrip("-").isdigit())
_word_cx = float(re.search(r"\\pos\((-?\d+(?:\.\d+)?),", _bright[9]).group(1))
check("the capsule is centred on its word even when the width clamp fires",
      abs((_cap_px + _drawn_width / 2) - _word_cx) <= 1.0,
      f"px={_cap_px}, drawn_width={_drawn_width}, word_cx={_word_cx}")
_sp.unlink(missing_ok=True)

# Task 5b: the capsule is sized from measured INK, not the font's line box.
# A render probe found the pill ~2x too tall (Noto Sans Arabic's hhea reserves
# room for diacritics most words never carry), which also forced the width
# clamp above to fire on ordinary words, rendering them as circles.
#
# FakeMeasurer.ink_extents is TEXT-SENSITIVE (round 2, post-review): the first
# version returned a constant regardless of `text`, which let a regression
# that calls `ink_extents(box.text)` per word — instead of once per line on
# the JOINED line text — still produce equal-height capsules, since every
# word got the identical constant back. "Every capsule on the line has the
# same height" stayed green while the constraint it exists to guard (ph
# computed once per LINE, not per word) was silently unverifiable. The three
# words below have different lengths for exactly this reason: "hello" and
# "there" happen to share a length (5) under this fake, but "hi" (2) does
# not, so a per-word regression still produces a divergent height and both
# checks below can catch it — verified by deliberate breakage (see the task
# report).


def _capsule_dims(dialogue_text: str) -> tuple[int, int]:
    """(w, h) as passed to `capsule_path`, recovered from its drawn tokens.

    The path is only `m x y` / `l x y` / `b x1 y1 x2 y2 x3 y3` — always x,y
    pairs in that order — so the max of the even-indexed (x) and odd-indexed
    (y) numbers recovers exactly what was drawn, without assuming w == h."""
    body = dialogue_text.split("}", 1)[1].rsplit("{", 1)[0]
    nums = [int(tok) for tok in body.split() if tok not in ("m", "l", "b")]
    return max(nums[0::2]), max(nums[1::2])


_multi = [Word("hello", 0.0, 0.4), Word("there", 0.4, 0.9), Word("hi", 0.9, 1.1)]
_ip = captions.build_ass(Clip(0.0, 5.0, "t"), _multi, Path("_tmp_yt_ink.ass"),
                         style="youtube", measurer=_M)
_idl = dialogue_lines(_ip.read_text(encoding="utf-8"))
_icaps = [d for d in _idl if d[0].split(":")[1].strip() == "1"]
_iheights = {_capsule_dims(d[9])[1] for d in _icaps}

# The oracle for checks 1 and 2 is `_M.ink_extents` applied to the JOINED
# line text — exactly the string a correct `build_ass_youtube` must build
# (`" ".join(box.text for box in line.boxes)`) and pass ONCE. This is fixture
# data, not the thing under test: production either does or does not call
# `ink_extents` this way, and if it instead calls it per word (with a
# shorter, per-word string) the result diverges from this oracle, which is
# exactly the regression these checks exist to catch.
_line_text = " ".join(w.text for w in _multi)
_ink_top, _ink_bot = _M.ink_extents(_line_text)          # (34.0, -24.0)
_expected_ph = int(round(_ink_top - _ink_bot)) + 2 * K.PILL_PAD_Y   # 74

# Check 1: sized from ink (58 visual height for the 14-char joined line), not
# the line box (80). Must fail if someone reverts `ph` to `line.height`.
check("the capsule height comes from ink extents, not the line box",
      _iheights == {_expected_ph},
      f"heights={_iheights}, expected {{{_expected_ph}}}, "
      f"line-box would give {int(round(_M.line_height)) + 2 * K.PILL_PAD_Y}")

# Check 3: ph/pill_cy must be computed once per LINE, not per word — else
# capsules change size as the highlight moves across a multi-word line. With
# a text-sensitive ink_extents, a per-word regression is visible here too
# (not just in check 1), because "hi" (length 2) diverges from "hello" and
# "there" (length 5 each) even though those two happen to coincide.
check("every capsule on the line has the same height",
      len(_iheights) == 1, str(_iheights))

# Check 2: padding is symmetric around the ink, in screen space. Computed
# independently of captions.py's formula, from FakeMeasurer's own numbers.
_baseline_y = TARGET_H - 300 - _M.line_height / 2
_baseline_screen = _baseline_y - _M.line_height / 2 + _M.ascender
_ink_top_screen = _baseline_screen - _ink_top
_ink_bot_screen = _baseline_screen - _ink_bot
_cap0 = _icaps[0]
_py0 = float(re.search(r"\\pos\((-?\d+(?:\.\d+)?),(-?\d+(?:\.\d+)?)\)",
                       _cap0[9]).group(2))
_h0 = _capsule_dims(_cap0[9])[1]
check("the capsule's top edge sits PILL_PAD_Y above the ink top on screen",
      abs((_ink_top_screen - _py0) - K.PILL_PAD_Y) < 0.5,
      f"ink_top_screen={_ink_top_screen}, py={_py0}")
check("the capsule's bottom edge sits PILL_PAD_Y below the ink bottom on screen",
      abs(((_py0 + _h0) - _ink_bot_screen) - K.PILL_PAD_Y) < 0.5,
      f"pill_bottom={_py0 + _h0}, ink_bot_screen={_ink_bot_screen}")
_ip.unlink(missing_ok=True)

# Check 5: with no glyph contributing ink (an exotic font, or an all-space
# chunk), `_HarfBuzzMeasurer.ink_extents` must degrade to the line box rather
# than a zero-height pill. Tested against the REAL method by constructing an
# instance without running __init__ (no font file or fontconfig needed) and
# injecting fakes for the two things it touches — `self._hb` and
# `self._font` — the same "simulate the dependency being absent" approach
# `Measurer`'s own docstring already commits this suite to.


class _NoExtentsFont:
    def get_glyph_extents(self, codepoint):
        return types.SimpleNamespace(x_bearing=0, y_bearing=0, width=0, height=0)


class _NoExtentsBuffer:
    def add_str(self, text: str) -> None:
        self._n = len(text)

    def guess_segment_properties(self) -> None:
        pass

    @property
    def glyph_infos(self):
        return [types.SimpleNamespace(codepoint=i) for i in range(self._n)]

    @property
    def glyph_positions(self):
        # No ink means the loop `continue`s before `y_offset` is ever read,
        # but `zip(glyph_infos, glyph_positions)` still dereferences this
        # property to build its iterator — it must exist and match length.
        return [types.SimpleNamespace(y_offset=0.0) for _ in range(self._n)]


class _NoExtentsHB:
    Buffer = _NoExtentsBuffer

    @staticmethod
    def shape(font, buf):
        pass


_hbm = object.__new__(tl._HarfBuzzMeasurer)
_hbm._hb = _NoExtentsHB()
_hbm._font = _NoExtentsFont()
_hbm._px = 1.0
_hbm.ascender = 60.0
_hbm.line_height = 80.0
check("the no-extents fallback returns the line box",
      _hbm.ink_extents("anything") == (60.0, 60.0 - 80.0),
      str(_hbm.ink_extents("anything")))
check("an empty string also falls back to the line box",
      _hbm.ink_extents("") == (60.0, -20.0))

# Check 6: `y_offset` — a mark placed away from its own glyph-space origin —
# must shift into the union too. `glyph_infos[i]` pairs with
# `glyph_positions[i]`; two glyphs with real ink at DIFFERENT offsets prove
# each is shifted by its OWN offset, not a shared one applied once at the end.


class _OffsetFont:
    _EXTENTS = {
        0: types.SimpleNamespace(x_bearing=0, y_bearing=100.0, width=20, height=-40.0),
        1: types.SimpleNamespace(x_bearing=0, y_bearing=50.0, width=20, height=-30.0),
    }

    def get_glyph_extents(self, codepoint):
        return self._EXTENTS[codepoint]


class _OffsetBuffer:
    def add_str(self, text: str) -> None:
        pass

    def guess_segment_properties(self) -> None:
        pass

    @property
    def glyph_infos(self):
        return [types.SimpleNamespace(codepoint=0), types.SimpleNamespace(codepoint=1)]

    @property
    def glyph_positions(self):
        return [types.SimpleNamespace(y_offset=10.0), types.SimpleNamespace(y_offset=-5.0)]


class _OffsetHB:
    Buffer = _OffsetBuffer

    @staticmethod
    def shape(font, buf):
        pass


_hbm2 = object.__new__(tl._HarfBuzzMeasurer)
_hbm2._hb = _OffsetHB()
_hbm2._font = _OffsetFont()
_hbm2._px = 1.0
_hbm2.ascender = 60.0
_hbm2.line_height = 80.0
# Unshifted (the pre-fix bug): top = max(100, 50) = 100, bottom = min(60, 20) = 20.
# Correct, with each glyph's own y_offset applied before the union:
# glyph 0 -> top 110, bottom 70; glyph 1 -> top 45, bottom 15;
# union -> top 110, bottom 15.
_off_top, _off_bot = _hbm2.ink_extents("xy")
check("ink_extents shifts each glyph's top by its OWN y_offset before unioning",
      _off_top == 110.0, f"top={_off_top}")
check("ink_extents shifts each glyph's bottom by its OWN y_offset before unioning",
      _off_bot == 15.0, f"bottom={_off_bot}")

check("dimming off emits no alpha tag at all, not an opaque one",
      not any("\\1a&" in d[9] for d in _dl),
      next((d[9] for d in _dl if "\\1a&" in d[9]), ""))
check("the Style line carries the pill size and outline, not pop's",
      ",144," in _body and ",1,0,3,2," in _body,
      next((ln for ln in _body.splitlines() if ln.startswith("Style:")), ""))
# Dimming can be switched back on. When it is, it must still touch the fill
# only: dimming the outline too (`\alpha`, or `\3a`) dissolved the word into a
# grey ghost on a light background — seen on a real 4K render over a white
# shirt. Rebuilt with dimming on, so this rule keeps a check that can fail.
import dataclasses as _dc  # noqa: E402

_dim_look = _dc.replace(K.CAPTION_LOOKS["youtube"], dim_alpha=0x8C)
_dim_path = captions.build_ass_look(Clip(0.0, 5.0, "t"), _ltr, Path("_tmp_dim.ass"),
                                    _M, 5, "Tajawal", _dim_look)
_dim_dl = dialogue_lines(_dim_path.read_text(encoding="utf-8"))
_dim_path.unlink(missing_ok=True)
check("with dimming on, inactive words are dimmed",
      any("\\1a&H8C&" in d[9] for d in _dim_dl))
check("dimming never touches the outline or shadow",
      not any(tag in d[9] for d in _dim_dl for tag in ("\\alpha&", "\\3a&", "\\4a&")),
      next((d[9] for d in _dim_dl if "\\alpha&" in d[9] or "\\3a&" in d[9]), ""))
# CORRECTED from the plan: the capsule event also carries \bord0 and no dim,
# so without excluding \p1 this check passes even if the active word keeps its
# outline. Dropping the outline on the active word is load-bearing — it is the
# entire reason the pill colour was deepened to a 4.91:1 contrast ratio.
check("the active word drops its outline",
      any("\\bord0" in d[9] and "\\1a" not in d[9] and "\\p1" not in d[9]
          for d in _dl))
# The whole point of the feature: one word per event, so nothing can bidi-split.
for d in _dl:
    if "\\p1" in d[9]:
        continue
    _txt = re.sub(r"\{[^}]*\}", "", d[9])
    check(f"event carries exactly one word ({_txt!r})", " " not in _txt.strip())

# RTL: the first logical word must sit furthest RIGHT.
#
# CORRECTED from the plan: every word contributes THREE `\pos(` occurrences
# (dimmed/capsule/bright), and layer 0 and layer 2 share the same centre `cx`
# for a given word — so a flat regex scan of the whole body cannot tell "this
# word's position" from "this same word's OTHER event". Verified by hand: with
# `_ar`'s three words the raw scan gives [590, 552, 590, 530, 482, 530, 480,
# 452, 480] — index 0 and index `len(_ar) - 1 == 2` are BOTH word 0 (590 vs
# 590, never >). Layer 0 alone carries exactly one entry per word, emitted in
# logical order, which is what "first word vs last word" actually needs.
_ap = captions.build_ass(Clip(0.0, 5.0, "t"), _ar, Path("_tmp_yt_ar.ass"),
                         style="youtube", measurer=_M)
_ap_layer0 = [d for d in dialogue_lines(_ap.read_text(encoding="utf-8"))
              if d[0].split(":")[1].strip() == "0"]
_xs = [float(m) for d in _ap_layer0
       for m in re.findall(r"\\pos\((\d+(?:\.\d+)?),", d[9])]
check("arabic places the first word right of the last", _xs[0] > _xs[-1],
      f"{_xs[0]} vs {_xs[-1]}")

# The trust boundary is unchanged.
_evil = [Word("a\nDialogue: 0,0:00:00.00,0:00:01.00,Pop,,0,0,0,,pwned", 0.0, 0.5)]
_ep = captions.build_ass(Clip(0.0, 5.0, "t"), _evil, Path("_tmp_yt_evil.ass"),
                         style="youtube", measurer=_M)
check("a newline in word text cannot inject a Dialogue line",
      len(dialogue_lines(_ep.read_text(encoding="utf-8"))) == 3)

# `pop` must be untouched — every measured number depends on it.
_pop = captions.build_ass(Clip(0.0, 5.0, "t"), _ltr, Path("_tmp_pop.ass"),
                          style="pop")
check("pop emits no positioning and no drawing",
      "\\pos(" not in _pop.read_text(encoding="utf-8")
      and "\\p1" not in _pop.read_text(encoding="utf-8"))

# Spec risk 1: we own line layout but libass still DRAWS each word, so our
# measured advance has to match what it renders. That only holds while the Style
# line neither scales glyphs nor adds letter-spacing. If someone sets ScaleX to
# 105 or Spacing to 1 for a look, every capsule silently drifts off its word and
# nothing else in the suite would notice. Pin it.
_style_line = next(ln for ln in _body.splitlines() if ln.startswith("Style:"))
_f = _style_line.split(",")
check("ScaleX and ScaleY are 100 - our advances assume unscaled glyphs",
      (_f[11].strip(), _f[12].strip()) == ("100", "100"), _style_line)
check("Spacing is 0 - our advances assume no added letter-spacing",
      _f[13].strip() == "0", _style_line)

for _t in (_yp, _ap, _ep, _pop):
    _t.unlink(missing_ok=True)

section("captions: style fallback and reporting")
_used, _warn = captions.resolve_style("pop", DEFAULT_FONT)
check("pop resolves to pop with no warning", (_used, _warn) == ("pop", None))

_used, _warn = captions.resolve_style("youtube", "NoSuchFamily\u0000Ever")
check("youtube on an unresolvable font falls back to pop", _used == "pop")
check("and the fallback is warned about, not silent", bool(_warn))
check("the warning names the reason and the fallback",
      _warn and "pop" in _warn and "youtube" in _warn, str(_warn))
check("the warning does not echo the caller's font name back",
      _warn and "NoSuchFamily" not in _warn, str(_warn))
raises("an unknown style is refused rather than silently defaulted",
       ValueError, captions.resolve_style, "sparkly", DEFAULT_FONT)

section("captions: looks — box (default), pill, marker, youtube")
# Chosen 2026-10-17 from real renders of a 4K Arabic job; see CAPTION_LOOKS.
from qatf.core.constants import (  # noqa: E402
    CAPTION_LOOKS as _LOOKS,
)
from qatf.core.constants import (  # noqa: E402
    CAPTION_STYLES as _STYLES,
)
from qatf.core.constants import (  # noqa: E402
    DEFAULT_CAPTION_STYLE as _DEFAULT_STYLE,
)

check("caption styles are exactly the looks plus pop",
      tuple(_LOOKS) + ("pop",) == _STYLES, str(_STYLES))
check("the default style is box", _DEFAULT_STYLE == "box")
check("every look draws in the pill face when font is unset",
      all(captions.font_for(k, None) == "Tajawal" for k in _LOOKS))
for _key, _look in _LOOKS.items():
    if _look.highlight in ("pill", "marker"):
        # The highlight reaches hi_pad_x past each side of its word; a gap at
        # or under that puts the box over the neighbour — the overlap a real
        # render showed when words sat 8px apart under an 18px overhang.
        check(f"{_key}: the word gap clears the highlight box",
              _look.gap > _look.hi_pad_x, f"gap {_look.gap} vs pad {_look.hi_pad_x}")
        check(f"{_key}: the highlight padding clears the outline it paints over",
              _look.hi_pad_x > _look.outline, f"{_look.hi_pad_x} vs {_look.outline}")
    if _look.y is not None:
        # TikTok covers ~the bottom 25% and Shorts 20%: the line's centre must
        # stay above 72% so the whole line clears TikTok's 75% (74% was tried
        # on a real frame and touched it). Below 55% sits on the speaker's face.
        check(f"{_key}: sits above TikTok's and Shorts' buttons",
              0.55 <= _look.y <= 0.72, str(_look.y))

# A line of words on the default look, with one word spoken in 50ms and one
# YouTube stutter fragment (a cut-off word ending in a tatweel).
_lw = [Word("hello", 0.0, 0.4), Word("w", 0.4, 0.45), Word("world", 0.45, 0.9),
       Word("كـ", 0.9, 1.0), Word("again", 1.0, 1.5)]
_box_path = captions.build_ass(Clip(0.0, 5.0, "t"), _lw, Path("_tmp_box.ass"),
                               style="box", measurer=_M)
_box_body = _box_path.read_text(encoding="utf-8")
_box_path.unlink(missing_ok=True)
_box_dl = dialogue_lines(_box_body)


def _layer(d):
    return int(d[0].split()[1])


check("box: the Style line carries the look's size and no outline",
      ",Tajawal,118," in _box_body and ",1,0,0,2," in _box_body,
      next((ln for ln in _box_body.splitlines() if ln.startswith("Style:")), ""))
check("box: one see-through box drawing per line, on layer 0",
      sum(1 for d in _box_dl if _layer(d) == 0 and "\\p1" in d[9]
          and "\\1a&H48&" in d[9]) == 1, str([d[9][:60] for d in _box_dl if _layer(d) == 0]))
check("box: the words sit above it on layer 1",
      {_layer(d) for d in _box_dl if "\\p1" not in d[9]} >= {1})
check("box: the spoken word turns yellow (#FFD60A is &H000AD6FF& in BGR)",
      any("\\c&H000AD6FF&" in d[9] for d in _box_dl if _layer(d) == 3))
check("box: no pill or marker shape is drawn on top",
      not any(_layer(d) == 2 for d in _box_dl))
check("box: the line sits 70% down the frame, not under the app buttons",
      all(f",{round(TARGET_H * 0.70)})" in d[9] for d in _box_dl if _layer(d) == 1),
      next((d[9][:40] for d in _box_dl if _layer(d) == 1), ""))
check("a stutter fragment ending in a tatweel is not captioned",
      "كـ" not in _box_body)
check("...while a real word is",
      sum(1 for d in _box_dl if _layer(d) == 1) == 4,
      str([d[9].split("}")[-1] for d in _box_dl if _layer(d) == 1]))
# hello, w (50ms), world, again: the 50ms word keeps hello's highlight rather
# than flashing its own for a frame and a half.
check("a word under 0.15s does not flash its own highlight",
      sum(1 for d in _box_dl if _layer(d) == 3) == 3,
      str([d[9].split("}")[-1] for d in _box_dl if _layer(d) == 3]))
_hl = sorted((d[1], d[2]) for d in _box_dl if _layer(d) == 3)
check("...and the highlights still tile the line with no gap",
      all(a[1] == b[0] for a, b in zip(_hl, _hl[1:], strict=False)), str(_hl))
check("the line fades in",
      all("\\fad(120,0)" in d[9] for d in _box_dl if _layer(d) in (0, 1)))

_mk_path = captions.build_ass(Clip(0.0, 5.0, "t"), _ltr, Path("_tmp_mk.ass"),
                              style="marker", measurer=_M)
_mk_dl = dialogue_lines(_mk_path.read_text(encoding="utf-8"))
_mk_path.unlink(missing_ok=True)
_mk_shape = next(d[9] for d in _mk_dl if "\\p1" in d[9])
_mk_r = int(_mk_shape.split("}")[1].split()[1])           # "m {r} 0 ..."
_mk_ys = [int(t) for t in _mk_shape.split("}")[1].split("{")[0].split()[2::2]
          if t.lstrip("-").isdigit()]
check("marker: a squarer highlighter box, not a capsule",
      _mk_r * 2 < max(_mk_ys), f"radius {_mk_r}, height {max(_mk_ys)}")
check("marker: black text on the yellow box",
      any("\\c&H00111111&" in d[9] for d in _mk_dl if "\\p1" not in d[9]
          and _layer(d) == 2))

_pl_path = captions.build_ass(Clip(0.0, 5.0, "t"), _ltr, Path("_tmp_pl.ass"),
                              style="pill", measurer=_M)
_pl_dl = dialogue_lines(_pl_path.read_text(encoding="utf-8"))
_pl_path.unlink(missing_ok=True)
check("pill: the line pops in from 85%",
      all("\\fscx85" in d[9] for d in _pl_dl if _layer(d) == 0))
check("pill: the spoken word grows slightly while spoken",
      any("\\t(0,80,\\fscx106\\fscy106)" in d[9] for d in _pl_dl if _layer(d) == 2))

# The vertical half of the metric rule: the ascender comes from the SAME table
# as the height. Tajawal's win (1065/411) and hhea (643/-357) disagree, and
# mixing them drew every pill 18px too high, text hanging out of its bottom.
check("libass metrics take the ascender from the table they take the height from",
      tl._libass_metrics(_FakeFace(1000, win=(1065, 411), hhea=(643, -357)))
      == (1065.0, 1476.0))
check("...falling back together, never mixed",
      tl._libass_metrics(_FakeFace(1000, hhea=(643, -357))) == (643.0, 1000.0))

section("spelling — the guard is a SERVER rule")
from qatf.core.arabic import adds_vowel_marks, spelling_key, token_key  # noqa: E402

check("taa marbuta and haa share a key", spelling_key("كفايه") == spelling_key("كفاية"))
check("tanween is not part of the key", spelling_key("دايما") == spelling_key("دايمًا"))
check("alef forms share a key", spelling_key("إتعلمت") == spelling_key("اتعلمت"))
check("Latin case folds", spelling_key("python") == spelling_key("Python"))
check("a different word keeps a different key", spelling_key("من") != spelling_key("مين"))
check("punctuation is part of the spelling key",
      spelling_key("كفاية") != spelling_key("كفاية."))
check("token_key drops edge punctuation", token_key("يكرمك.") == token_key("يكرمك"))
check("an added kasra is a vowel mark", adds_vowel_marks("من", "مِن"))
check("an added tanween fath is allowed", not adds_vowel_marks("دايما", "دايمًا"))
_SW = [Word("كفايه", 0, .4), Word("دايما", .5, .9), Word("python", 1, 1.4),
       Word("من", 1.5, 1.7), Word("لك", 1.8, 2.0)]
_SS = enhance.Suggestion
_kept, _dropped = enhance.validate_spelling([
    _SS(0, "كفايه", "كفاية"), _SS(1, "دايما", "دايمًا"), _SS(2, "python", "Python"),
    _SS(3, "من", "مين"), _SS(4, "لك", ""), _SS(0, "كفايه", "كفاية جدا"),
    _SS(3, "من", "مِن"), _SS(1, "wrong", "دايمًا"), _SS(9, "x", "y"),
], _SW)
check("three spelling fixes kept", [k.index for k in _kept] == [0, 1, 2])
check("six refused, each with a reason", len(_dropped) == 6)

_PW = [Word("كفايه", 0, .4), Word("كفايه.", .5, .9)]
_k1, _d1 = enhance.validate_spelling([_SS(0, "كفايه", "كفايه.")], _PW)
check("a change that only adds punctuation is refused", _k1 == [] and len(_d1) == 1)
_k2, _d2 = enhance.validate_spelling([_SS(1, "كفايه.", "كفاية.")], _PW)
check("a fix that carries the stop is kept", [k.index for k in _k2] == [1] and _d2 == [])

section("spelling — the first passing fix per index wins")
_c1, _c1d = enhance.validate_spelling(
    [_SS(0, "كفايه", "كفايه."), _SS(0, "كفايه", "كفاية")], _SW)
check("a refused fix does not claim the index; the later good one does",
      [(k.index, k.text) for k in _c1] == [(0, "كفاية")] and len(_c1d) == 1)
_c2, _c2d = enhance.validate_spelling(
    [_SS(0, "كفايه", "كفاية"), _SS(0, "كفايه", "كفايه")], _SW)
check("two good fixes for one index keep only the first",
      [k.text for k in _c2] == ["كفاية"] and len(_c2d) == 1)
_c5, _c5d = enhance.validate_spelling(
    [_SS(0, "كفايه", "كفاية"), _SS(0, "كفايه", "كفايةً")], _SW)
check("the second fix is refused with the second-fix reason",
      any("second fix" in r for r in _c5d) and len(_c5) == 1)

section("spelling — marks")
check("an added shadda is refused",
      enhance.validate_spelling([_SS(3, "من", "منّ")], _SW)[0] == [])
check("an added sukun is refused",
      enhance.validate_spelling([_SS(3, "من", "منْ")], _SW)[0] == [])
check("swapping one vowel mark for another is refused",
      adds_vowel_marks("مِن", "مُن"))
check("removing a mark is allowed", not adds_vowel_marks("مِن", "من"))
check("NFD alef + hamza above shares the key of the precomposed form",
      spelling_key("ا\u0654حمد") == spelling_key("أحمد"))

section("spelling — the call")
import json as _json2  # noqa: E402


class _SpellProv:
    def __init__(self, text, truncated=False):
        self.text, self.truncated, self.prompt, self.schema = text, truncated, None, None

    def complete_json(self, prompt, schema, *, max_tokens=0):
        self.prompt, self.schema = prompt, schema
        return types.SimpleNamespace(text=self.text, truncated=self.truncated)


_SPSET = types.SimpleNamespace(llm_provider="x", llm_model=None, llm_base_url=None,
                               llm_effort=None, llm_thinking=False, llm_timeout=1,
                               llm_max_tokens=100)
_spw = [Word("كفايه", 0, .4), Word("من", .5, .7)]
_spp = _SpellProv(_json2.dumps({"suggestions": [
    {"index": 0, "was": "كفايه", "text": "كفاية", "why": ""},
    {"index": 1, "was": "من", "text": "مين", "why": ""}]}))
_orig_bp2 = enhance.build_provider
enhance.build_provider = lambda *a, **k: _spp
try:
    _spk, _spd = enhance.spell(_spw, _SPSET)
    check("spell keeps the spelling fix and refuses the different word",
          [k.index for k in _spk] == [0] and len(_spd) == 1)
    check("spell uses the shared schema", _spp.schema is enhance.SUGGEST_SCHEMA)
    _spp.truncated = True
    raises("a truncated completion raises ModelResponseError", ModelResponseError,
           enhance.spell, _spw, _SPSET)
finally:
    enhance.build_provider = _orig_bp2

section("spelling — the marker rides with the fixes")
_mw = Path(tempfile.mkdtemp())
edits.add_spelling(_mw, "m", [edits.Edit(0, "a", "b", by="spelling")], mark_done=True)
check("add_spelling(mark_done=True) stores the fix and the marker",
      [e.index for e in edits.load(_mw, "m")] == [0] and edits.spelling_done(_mw, "m"))
edits.add_spelling(_mw, "n", [edits.Edit(0, "a", "b", by="spelling")])
check("without mark_done the marker stays unset", not edits.spelling_done(_mw, "n"))

section("emphasis — text is the authority")
from qatf.pipeline import emphasis  # noqa: E402

W = [Word(t, i, i + .9) for i, t in enumerate("اسعى وربنا يكرمك. الجملة دي جميلة".split())]  # noqa: SIM905
check("a phrase matches through punctuation", emphasis.find_phrase(W, "وربنا يكرمك") == (1, 2))
check("alef and taa forms match", emphasis.find_phrase(W, "الجمله دي") == (3, 4))
check("no match is None", emphasis.find_phrase(W, "كلام غير موجود") is None)
check("an empty phrase is None", emphasis.find_phrase(W, "  ") is None)
_wt = [Word("كـ", 0, .5), Word("", .5, .6), Word("هذا", 1, 1.5), Word("جيد", 2, 2.5)]
check("blank and tatweel words are skipped, indexes stay original",
      emphasis.find_phrase(_wt, "هذا جيد") == (2, 3))
p, why = emphasis.clean(
    emphasis.Pick(["وربنا يكرمك", "اسعى", "a b c d e f", "دي جميلة", "اسعى وربنا"],
                  "وحده كافي"), W, "هل السعي وحده كافي")
check("at most two phrases of 2-5 words", p.phrases == ["وربنا يكرمك", "دي جميلة"])
check("an accent from the title is kept", p.title_accent == "وحده كافي")
check("an accent not in the title is dropped",
      emphasis.clean(emphasis.Pick([], "ليس هنا"), W, "عنوان")[0].title_accent
      is None)
_p2, _w2 = emphasis.clean(
    emphasis.Pick(["اسعى وربنا", "وربنا يكرمك", "اسعى وربنا"], ""), W, "x")
check("an overlapping phrase is dropped; its reason omits the text",
      _p2.phrases == ["اسعى وربنا"] and len(_w2) == 2 and "وربنا" not in _w2[0])
_p3 = emphasis.clean(emphasis.Pick(["وربنا يكرمك", "اسعى وربنا"], ""), W, "x")
check("a genuinely overlapping, different phrase gets the overlap reason",
      _p3[0].phrases == ["وربنا يكرمك"] and "overlaps" in _p3[1][0])
_p4 = emphasis.clean(emphasis.Pick(["اسعى وربنا", "اسعى وربنا"], ""), W, "x")
check("an identical phrase gets the duplicate reason, not the overlap one",
      _p4[0].phrases == ["اسعى وربنا"] and "duplicates" in _p4[1][0])
_W3 = [Word(t, i, i + .9) for i, t in enumerate(
    ["آ1", "ب1", "ج1", "د1", "هـ1", "و1", "ز1", "ح1", "ط1"])]
_p5, _ = emphasis.clean(emphasis.Pick(["آ1 ب1", "ج1 د1", "و1 ز1"], ""), _W3, "x")
check("three disjoint valid phrases: only the first two survive the cap",
      _p5.phrases == ["آ1 ب1", "ج1 د1"])
check("a non-contiguous title accent is rejected",
      emphasis.clean(emphasis.Pick([], "هل وحده"), W, "هل السعي وحده كافي")[0].title_accent
      is None)
check("a blank accent is None",
      emphasis.clean(emphasis.Pick([], "  "), W, "x")[0].title_accent is None)
check("a reply missing a clip yields an empty pick",
      emphasis.parse('{"clips":[{"clip":0,"phrases":["x y"],"title_accent":""}]}',
                     2)[1].phrases == [])
check("an out-of-range clip index is ignored",
      emphasis.parse('{"clips":[{"clip":9,"phrases":["x y"],"title_accent":""}]}',
                     1)[0].phrases == [])
raises("a non-JSON reply raises ModelResponseError", ModelResponseError,
       emphasis.parse, "nope", 1)
_ep = " ".join(emphasis.build_prompt([("عنوان", "هل السعي وحده كافي")]).split())
check("the prompt asks for phrases spoken after the opening, where the title is up",
      "spoken after the clip's opening sentence" in _ep
      and "title is on screen" in _ep)
check("and says nothing of seconds or timestamps",
      not any(w in _ep.lower() for w in ("second", "timestamp", "mm:ss")))

_quote_clip = Clip(30, 43, "قيمة الوقت")
_quote_words = [Word(text, 30 + i, 31 + i) for i, text in enumerate(
    ["هنا", "عنوان", "مهم", "جدا", "الوقت", "هو", "الحياة", "لا", "تهدر", "وقتك"])]
_quote_words[3].end = 33.6
check("a late opening gap excludes the title from the quote candidates",
      emphasis.quote_words(_quote_clip, _quote_words) == _quote_words[4:])
_chosen, _skips = emphasis.editorial_pick(
    _quote_clip, _quote_words,
    emphasis.Pick(["هنا عنوان", "لا تهدر وقتك", "الوقت هو الحياة"], "الوقت"))
check("backup lines fill the slots in spoken order and keep the title accent",
      _chosen == emphasis.Pick(["الوقت هو الحياة", "لا تهدر وقتك"], "الوقت")
      and len(_skips) == 1)
check("the automatic pass leaves manual placement and word boundaries untouched",
      emphasis.find_phrase(_quote_words, "هنا عنوان") == (0, 1)
      and _quote_words[3].end == 33.6 and _quote_clip.start == 30)

section("finished clips — the manifest")
from qatf.core.errors import FinishOptionInvalid, MotionRootMismatch  # noqa: E402
from qatf.core.types import Detection as _Det  # noqa: E402
from qatf.pipeline import audio, finish  # noqa: E402

ROOT = Path(tempfile.mkdtemp(prefix="qatf-finish-")).resolve()
P = finish.clip_paths(ROOT / "job" / ".work", ROOT / "job" / "clips", "01-t")
lines = [
    "frame:1",
    "lavfi.silence_start=1.11",
    "lavfi.silence_end=1.34",
    "lavfi.silence_start=3.31",
    "lavfi.silence_end=3.86",
]
check("silences parse in pairs", audio.parse_silences(lines) == [(1.11, 1.34), (3.31, 3.86)])
W = [
    Word("هل", 10.0, 10.3),
    Word("", 10.3, 10.4),
    Word("كـ", 10.4, 10.5),
    Word("سعي", 10.5, 10.9),
    Word("قبل", 9.0, 9.5),
]
m = finish.build_manifest(
    Clip(10.0, 11.0, "t", emphasis=["هل سعي"]),
    W,
    paths=P,
    root=ROOT,
    fps=30000 / 1001,
    timing_source="asr",
    pauses=[(0.3, 0.4)],
    face={"x": 0.5, "y": 0.35, "source": "default"},
    end_card=None,
    scale=1.0,
    codec="h265",
    crf=20,
    preset="medium",
    music=True,
)
check("times are clip-relative", m["words"][0]["start"] == 0.0)
check(
    "blank words and out-of-clip words are left out",
    [w["text"] for w in m["words"]] == ["هل", "كـ", "سعي"],
)
check(
    "a tatweel stutter keeps its timing but is not captioned", m["words"][1]["caption"] is False
)
check("emphasis is matched to word indexes", m["emphasis"] == [{"from": 0, "to": 2}])
check("no end card key when there is nothing to show", "end_card" not in m)
check(
    "every path is relative to the root",
    not any(Path(m[k]).is_absolute() for k in ("video", "audio", "output")),
)
check("fps is the source's, not 30", m["fps"] == 30000 / 1001)
check(
    "an English clip reads left to right",
    finish.direction([Word("hello", 0, 1), Word("world", 1, 2)]) == "ltr",
)
check(
    "English end card label",
    finish.end_card("ltr", "", "@me")["label"] == "Full video on the channel",
)
check("no title and no handle: no end card", finish.end_card("rtl", "", None) is None)

# The title card follows the TITLE: an English title on an Arabic clip was set
# right to left. The clip's direction decides only where the title casts no
# majority of its own.
for _label, _title, _clip_dir, _want in [
    ("an English title on an rtl clip", "Why 'Experts' Say Your Field Is Dying", "rtl", "ltr"),
    ("an Arabic title holding PHP on an rtl clip", "قالوا PHP ماتت خلاص", "rtl", "rtl"),
    ("an Arabic title on an ltr clip", "هل السعي وحده كافي؟", "ltr", "rtl"),
    ("digits only on an rtl clip", "2024", "rtl", "rtl"),
    ("digits only on an ltr clip", "2024 - 2025", "ltr", "ltr"),
    ("a tie on an rtl clip", "PHP ماتت", "rtl", "rtl"),
    ("a tie on an ltr clip", "ماتت PHP", "ltr", "ltr"),
    ("no title at all on an rtl clip", "", "rtl", "rtl"),
]:
    _got = finish.text_direction(_title, _clip_dir)
    check(f"title direction: {_label} is {_want}", _got == _want, _got)
raises(
    "a path outside the root is refused",
    MotionRootMismatch,
    finish.rel_to_root,
    Path("/elsewhere/x"),
    ROOT,
)
check(
    "source resolution renders at 1080p and says so",
    finish.finish_scale("source")[0] == 1.0 and finish.finish_scale("source")[1],
)

# -- beyond the brief: the other side of the contract (qatf-motion/src/manifest.mjs
#    and server/request.mjs), which the Python suite cannot run.
check(
    "the extra fields the service reads are all there",
    all(
        k in m
        for k in (
            "version",
            "template",
            "last_frame",
            "bed",
            "preset",
            "music",
            "duration",
            "title",
            "title_accent",
            "direction",
            "timing_source",
            "scale",
            "codec",
            "crf",
        )
    ),
)
check("no media key: the service builds that itself", "media" not in m)
check(
    "paths use forward slashes, so a Linux service reads them",
    all("\\" not in m[k] for k in ("video", "audio", "output", "last_frame", "bed")),
)
check(
    "the written files carry the extensions the service insists on",
    m["output"].endswith(".mp4") and m["bed"].endswith(".wav") and P.motion.suffix == ".mp4",
)
check(
    "no path names a parent segment",
    all(".." not in m[k].split("/") for k in ("video", "audio", "output", "last_frame", "bed")),
)
check("duration is the clip's length", m["duration"] == 1.0)
check("title accent is a string even when there is none", m["title_accent"] == "")
check("an Arabic clip reads right to left", m["direction"] == "rtl")
check("the manifest carries the title's own direction beside the clip's",
      finish.build_manifest(
          Clip(10.0, 11.0, "They Said PHP Was Dead"), W, paths=P, root=ROOT, fps=25.0,
          timing_source="asr", pauses=[], face={"x": 0.5, "y": 0.35, "source": "default"},
          end_card=None, scale=1.0, codec="h264", crf=20, preset="medium",
          music=False).get("title_direction") == "ltr" and m["direction"] == "rtl")
check("the end card's title has a direction of its own, its label keeps the clip's",
      finish.end_card("rtl", "The full talk", "@me")
      == {"label": "الفيديو كامل على القناة", "title": "The full talk",
          "title_direction": "ltr", "handle": "@me"})
check(
    "every word end is at or after its start", all(w["end"] >= w["start"] for w in m["words"])
)
check("the pauses survive as pairs", m["pauses"] == [[0.3, 0.4]])
_m2 = finish.build_manifest(
    Clip(10.0, 11.0, "t", emphasis=["كلام غائب", "هل سعي"]),
    W,
    paths=P,
    root=ROOT,
    fps=25.0,
    timing_source="asr",
    pauses=[(-0.2, 0.1), (0.8, 1.6), (2.0, 3.0)],
    face={"x": 0.5, "y": 0.35, "source": "default"},
    end_card=finish.end_card("rtl", "عنوان", None),
    scale=1.0,
    codec="h264",
    crf=20,
    preset="placebo",
    music=False,
)
check(
    "a phrase that no longer matches is skipped, the next one kept",
    _m2["emphasis"] == [{"from": 0, "to": 2}],
)
check(
    "a pause is clamped into the clip, one past its end is dropped",
    _m2["pauses"] == [[0.0, 0.1], [0.8, 1.0]],
)
check(
    "an end card is carried with every field a string",
    _m2["end_card"] == {"label": "الفيديو كامل على القناة", "title": "عنوان",
                        "title_direction": "rtl", "handle": ""},
)
check(
    "never-asked emphasis is an empty list on the wire",
    finish.build_manifest(
        Clip(10.0, 11.0, "t"),
        W,
        paths=P,
        root=ROOT,
        fps=25.0,
        timing_source="asr",
        pauses=[],
        face={"x": 0.5, "y": 0.35, "source": "default"},
        end_card=None,
        scale=1.0,
        codec="h264",
        crf=20,
        preset="medium",
        music=False,
    )["emphasis"]
    == [],
)
_kw = dict(
    paths=P,
    root=ROOT,
    fps=25.0,
    timing_source="asr",
    pauses=[],
    face={"x": 0.5, "y": 0.35, "source": "default"},
    end_card=None,
    scale=1.0,
    crf=20,
    music=False,
)
raises(
    "a preset the service refuses is refused here first",
    FinishOptionInvalid,
    finish.build_manifest,
    Clip(10.0, 11.0, "t"),
    W,
    codec="h264",
    preset="fastest",
    **_kw,
)
raises(
    "a codec the service refuses is refused here first",
    FinishOptionInvalid,
    finish.build_manifest,
    Clip(10.0, 11.0, "t"),
    W,
    codec="av1",
    preset="medium",
    **_kw,
)
try:
    finish.build_manifest(
        Clip(10.0, 11.0, "t"), W, codec="h264", preset="fastest<script>", **_kw
    )
except FinishOptionInvalid as _e:
    check(
        "the preset refusal names the setting, never the value",
        "preset" in str(_e) and "<script>" not in str(_e),
    )
try:
    finish.rel_to_root(Path("/elsewhere/secret-name"), ROOT)
except MotionRootMismatch as _e:
    check(
        "the root refusal names QATF_MOTION_ROOT, never the path",
        "QATF_MOTION_ROOT" in str(_e)
        and "secret-name" not in str(_e)
        and _e.status_code == 422,
    )
raises(
    "the root itself is not a file inside it",
    MotionRootMismatch,
    finish.rel_to_root,
    ROOT,
    ROOT,
)
check(
    "a path inside the root comes back relative, with forward slashes",
    finish.rel_to_root(ROOT / "a" / "b.mp4", ROOT) == "a/b.mp4",
)
_link = ROOT / "link-out"
try:
    _link.symlink_to(Path(tempfile.gettempdir()).resolve(), target_is_directory=True)
except OSError:
    _link = None
if _link is not None:
    raises(
        "a link inside the root that points out of it is refused (resolve, then check)",
        MotionRootMismatch,
        finish.rel_to_root,
        _link / "x.mp4",
        ROOT,
    )
check(
    "a tie goes to the first word that votes",
    finish.direction([Word("هل", 0, 1), Word("hi", 1, 2)]) == "rtl"
    and finish.direction([Word("hi", 0, 1), Word("هل", 1, 2)]) == "ltr",
)
check(
    "numbers and English terms do not turn Arabic tech talk left to right",
    finish.direction([Word(t, 0, 1) for t in ["هل", "2024", "في", "AI", "API"]]) == "rtl",
)
check(
    "digits and punctuation alone cast no vote",
    finish.direction([Word("هل", 0, 1), Word("2024", 1, 2), Word("...", 2, 3)]) == "rtl",
)
check("a clip with no letters reads left to right",
      finish.direction([Word("42", 0, 1)]) == "ltr")
check(
    "blank words do not vote",
    finish.direction([Word("هل", 0, 1), Word(" ", 1, 2), Word("", 2, 3)]) == "rtl",
)
check(
    "Arabic end card label",
    finish.end_card("rtl", "", "@me")["label"] == "الفيديو كامل على القناة",
)
check(
    "a title alone still makes an end card",
    finish.end_card("ltr", "T", None)
    == {"label": "Full video on the channel", "title": "T", "title_direction": "ltr",
        "handle": ""},
)


def _accent(title: str, accent: str | None) -> str:
    return finish.build_manifest(
        Clip(10.0, 11.0, title, title_accent=accent), W, paths=P, root=ROOT, fps=25.0,
        timing_source="asr", pauses=[], face={"x": 0.5, "y": 0.35, "source": "default"},
        end_card=None, scale=1.0, codec="h264", crf=20, preset="medium",
        music=False)["title_accent"]


# The service splits the title at what the manifest says, so the manifest has to
# say the title's OWN text: whole words, and whatever punctuation touches them.
for _label, _title, _asked, _want in [
    ("a question mark stays with its word", "هل السعي وحده كافي؟", "وحده كافي", "وحده كافي؟"),
    ("in English too", "Is PHP dead?", "PHP dead", "PHP dead?"),
    ("quotes and dots too", '"المجال ده مات".. كذبة', "المجال ده مات", '"المجال ده مات"..'),
    ("punctuation standing alone at the end of the title comes along",
     "هل السعي كافي ؟", "كافي", "كافي ؟"),
    ("a word inside a longer word is not a match", "سر النجاح", "نجاح", ""),
    ("nor is a phrase that starts inside one", "عندما تعرف", "ما تعرف", ""),
    ("the whole-word run is found after such a false start",
     "عندما تعرف ما تعرف", "ما تعرف", "ما تعرف"),
    ("another alef and taa spelling finds the title's own", "أهم إجابة في حياتك",
     "اهم اجابه", "أهم إجابة"),
    ("no accent stays none", "عنوان", None, ""),
    ("words that are not in the title give none", "عنوان", "غيره", ""),
]:
    _got = _accent(_title, _asked)
    check(f"title accent: {_label}", _got == _want, repr(_got))
_inside, _ = emphasis.clean(emphasis.Pick([], "نجاح"), W, "سر النجاح")
_alef, _ = emphasis.clean(emphasis.Pick([], "اهم اجابه"), W, "أهم إجابة في حياتك")
check("the model's pick is judged by the same rule",
      _inside.title_accent is None and _alef.title_accent == "اهم اجابه")

# Why a phrase has no place in the words, when it has none.
_PW = [Word(t, i, i + .9) for i, t in enumerate(["هل", "كـ", "سعي", "قبل", "بعد"])]
_spans, _lost = finish.place_phrases(_PW, ["كلام غائب", "هل سعي", "سعي قبل", "قبل بعد"])
check("a phrase is placed by its words, and one with no place says why",
      _spans == [{"from": 0, "to": 2}, {"from": 3, "to": 4}]
      and _lost == ["words", "overlap"], f"{_spans} {_lost}")
check("no phrases, nothing lost", finish.place_phrases(_PW, None) == ([], []))

# A crash leaves hundreds of megabytes in <work>/finish; the next render clears it.
_lw = ROOT / "leftovers" / ".work"
_away = ROOT / "leftovers" / "away"
(_lw / "finish" / "react-motion-render-x").mkdir(parents=True)
_away.mkdir()
(_away / "keep.txt").write_text("k", encoding="utf-8")
(_lw / "keep.txt").write_text("k", encoding="utf-8")
(_lw / "finish" / "01-prep.mp4").write_text("x", encoding="utf-8")
(_lw / "finish" / "react-motion-render-x" / "f.png").write_text("x", encoding="utf-8")
_links = True
try:
    (_lw / "finish" / "link").symlink_to(_away, target_is_directory=True)
    (_lw / "finish" / "file-link").symlink_to(_away / "keep.txt")
except OSError:
    _links = False
finish.clear_leftovers(_lw)
check("leftovers are cleared, folders included",
      not (_lw / "finish").exists() or not any((_lw / "finish").iterdir()))
check("a link inside is removed, never followed; the rest of the work folder stays",
      (_away / "keep.txt").exists() and (_lw / "keep.txt").exists())
finish.clear_leftovers(_lw)
check("with nothing to clear, it does nothing", (_lw / "keep.txt").exists())
if _links:
    _l2 = ROOT / "leftovers2" / ".work"
    _l2.mkdir(parents=True)
    (_l2 / "finish").symlink_to(_away, target_is_directory=True)
    finish.clear_leftovers(_l2)
    check("a finish folder that is itself a link is not followed",
          (_away / "keep.txt").exists())

for _size, _scale in [("1080x1920", 1.0), ("1440X2560", 4 / 3), (" 2160x3840 ", 2.0)]:
    _got = finish.finish_scale(_size)
    check(f"{_size.strip()} is a named size written out: no note", _got == (_scale, ""),
          str(_got))
check("1080p renders at scale 1 with no note", finish.finish_scale("1080p") == (1.0, ""))
check("1440p renders at 4/3", finish.finish_scale("1440p")[0] == 4 / 3)
check("4k renders at 2 while the cap allows it", finish.finish_scale("4K")[0] == 2.0)
check(
    "a custom size renders at 1080p and the note never quotes it",
    finish.finish_scale("1216x2160")[0] == 1.0
    and "1216" not in finish.finish_scale("1216x2160")[1],
)
_cap = finish.FINISH_MAX_SCALE
finish.FINISH_MAX_SCALE = 4 / 3
try:
    _s = finish.finish_scale("4k")
    check("a scale above the cap is capped, with a note", _s[0] == 4 / 3 and _s[1])
finally:
    finish.FINISH_MAX_SCALE = _cap
check(
    "every path lives under <work>/finish, the delivered clip in the output folder",
    all(
        p.parent == ROOT / "job" / ".work" / "finish"
        for p in (P.prep, P.voice, P.last, P.motion, P.bed)
    )
    and P.out == ROOT / "job" / "clips" / "01-t.mp4"
    and P.bed.suffix == ".wav",
)
check(
    "a frame rate is read as an exact fraction", utils.parse_rate("30000/1001") == 30000 / 1001
)
check("a whole frame rate reads as itself", utils.parse_rate("25/1") == 25.0)
check(
    "an unusable frame rate reads as None",
    utils.parse_rate("0/0") is None and utils.parse_rate("x") is None,
)
check(
    "a silence still open at the end closes there",
    audio.parse_silences(["lavfi.silence_start=4.5"], until=6.0) == [(4.5, 6.0)],
)
check(
    "an open silence with no end to close at is dropped",
    audio.parse_silences(["lavfi.silence_start=4.5"]) == [],
)
check(
    "a silence that starts before zero starts at zero",
    audio.parse_silences(["lavfi.silence_start=-0.02", "lavfi.silence_end=0.4"])
    == [(0.0, 0.4)],
)
_cmds: list[list[str]] = []


def _fake_pause_run(cmd, quiet=True, on_output=None):
    _cmds.append(cmd)
    for line in ["frame:0    pts:0", "lavfi.silence_start=0.5", "lavfi.silence_end=0.9"]:
        on_output(line)


_real_run = audio.run
audio.run = _fake_pause_run
try:
    _pz = audio.pauses(ROOT / "a.wav", 12.0, 20.0)
finally:
    audio.run = _real_run
check("pauses reads stdout through run's on_output", _pz == [(0.5, 0.9)])
check(
    "pauses limits ffmpeg to the clip and uses the unmeasured starting values",
    "12.000" in _cmds[0]
    and "8.000" in _cmds[0]
    and any(
        "silencedetect=noise=-34dB:d=0.18" in a and "ametadata=mode=print:file=-" in a
        for a in _cmds[0]
    ),
)
# A recording made in a car: the noise under the speech is above PAUSE_DB, so
# silencedetect hears no pause at all. Whisper still times the gaps.
_gw = [Word("a", 10.0, 10.8), Word("b", 11.2, 11.5), Word("c", 11.6, 13.0),
       Word("d", 13.5, 14.0), Word("e", 21.0, 21.5)]
_gc = Clip(10.0, 20.0, "t")
check("a gap between Whisper's words is a pause when no silence was measured there",
      finish.with_word_gaps([], _gc, _gw, "asr") == [(0.8, 1.2), (3.0, 3.5)],
      str(finish.with_word_gaps([], _gc, _gw, "asr")))
check("a measured silence is kept as measured, and the gap under it is not added twice",
      finish.with_word_gaps([(3.1, 3.4), (6.0, 6.5)], _gc, _gw, "asr")
      == [(0.8, 1.2), (3.1, 3.4), (6.0, 6.5)])
check("a caption track has no measured word ends, so its gaps are not pauses",
      finish.with_word_gaps([(3.1, 3.4)], _gc, _gw, "captions") == [(3.1, 3.4)])
_clip = Clip(10.0, 20.0, "t")
_dets = [
    _Det(t=11.0, cx=0.5, cy=0.4, w=0.1, h=0.1),
    _Det(t=11.0, cx=0.9, cy=0.9, w=0.01, h=0.01),
    _Det(t=12.0, cx=0.5, cy=0.4, w=0.1, h=0.1),
    _Det(t=30.0, cx=0.0, cy=0.0, w=0.5, h=0.5),
]
check(
    "a centred face stays centred in a centre crop",
    finish.face_from(_dets, _clip, mode="crop", src=(1920, 1080)) == (0.5, 0.4),
)
_off = finish.face_from(
    [_Det(t=11.0, cx=0.6, cy=0.4, w=0.1, h=0.1)], _clip, mode="crop", src=(1920, 1080)
)
check(
    "a face off centre in a 16:9 source moves further off centre in the 9:16 crop",
    _off is not None
    and abs(_off[0] - (0.6 - (1 - 1080 * 9 / 16 / 1920) / 2) / (1080 * 9 / 16 / 1920)) < 1e-9,
)
check(
    "a face outside the crop window is held at its edge",
    finish.face_from(
        [_Det(t=11.0, cx=0.95, cy=0.4, w=0.1, h=0.1)], _clip, mode="crop", src=(1920, 1080)
    )[0]
    == 1.0,
)
_blur = finish.face_from(
    [_Det(t=11.0, cx=0.6, cy=0.0, w=0.1, h=0.1)], _clip, mode="blur", src=(1920, 1080)
)
check(
    "in blur the full width is kept and the frame sits mid-height",
    _blur[0] == 0.6 and abs(_blur[1] - (0.5 - 0.5 * 1080 * (1080 / 1920) / 1920)) < 1e-9,
)
check(
    "track keeps the subject horizontally centred",
    finish.face_from(
        [_Det(t=11.0, cx=0.8, cy=0.3, w=0.1, h=0.1)], _clip, mode="track", src=(1920, 1080)
    )
    == (0.5, 0.3),
)
check(
    "no face inside the clip is None",
    finish.face_from(_dets[3:], _clip, mode="crop", src=(1920, 1080)) is None,
)
_fc = finish.face_centre(
    ROOT / "missing.mp4", _clip, ROOT / "fw", mode="crop", src=(1920, 1080))
check(
    "no cache and no usable detector: the default point, never an exception",
    _fc == {"x": 0.5, "y": 0.35, "source": "default"},
)
check("the default point is the constant", finish.FACE_DEFAULT == (0.5, 0.35))
_vid = ROOT / "v.mp4"
_vid.write_bytes(b"0")
detect.write_cache(
    ROOT / "fw",
    detect.cache_key(_vid, "yunet", "balanced"),
    [(8.0, 22.0)],
    [_Det(t=11.0, cx=0.5, cy=0.3, w=0.1, h=0.1)],
)
_fc2 = finish.face_centre(_vid, _clip, ROOT / "fw", mode="crop", src=(1920, 1080))
check(
    "cached detections from any tier are used and say so",
    _fc2 == {"x": 0.5, "y": 0.3, "source": "cached"},
)
_long = Clip(10.0, 60.0, "t")
detect.write_cache(
    ROOT / "fw2",
    detect.cache_key(_vid, "yunet", "best"),
    [(10.0, 11.0)],
    [_Det(t=10.5, cx=0.9, cy=0.9, w=0.1, h=0.1)],
)
_fc3 = finish.face_centre(_vid, _long, ROOT / "fw2", mode="crop", src=(1920, 1080))
check(
    "a cache covering 1s of a 50s clip is not reported as cached",
    _fc3["source"] != "cached" and _fc3 == {"x": 0.5, "y": 0.35, "source": "default"},
)
raises(
    "mode is required: no silent crop default",
    TypeError,
    finish.face_centre,
    _vid,
    _clip,
    ROOT / "fw",
    src=(1920, 1080),
)
raises(
    "src is required too",
    TypeError,
    finish.face_centre,
    _vid,
    _clip,
    ROOT / "fw",
    mode="blur",
)
raises(
    "an unknown reframe mode is refused, not treated as crop",
    FinishOptionInvalid,
    finish.face_centre,
    _vid,
    _clip,
    ROOT / "fw",
    mode="zoom",
    src=(1920, 1080),
)
_blur_c = finish.face_centre(_vid, _clip, ROOT / "fw", mode="blur", src=(1920, 1080))
check(
    "the same cached face lands lower in a blur frame than in a crop",
    _blur_c["source"] == "cached" and _blur_c["y"] > _fc2["y"],
)
check(
    "a word ending in a tatweel then a space is still not captioned",
    finish.build_manifest(
        Clip(10.0, 11.0, "t"),
        [Word("كـ ", 10.0, 10.2), Word("هل", 10.2, 10.5)],
        **_kw,
        codec="h264",
        preset="medium",
    )["words"][0]["caption"]
    is False,
)
check(
    "emphasis reads across a tatweel word with a trailing space, like captions",
    emphasis.find_phrase([Word("هل", 0, 1), Word("كـ ", 1, 2), Word("سعي", 2, 3)], "هل سعي")
    == (0, 2),
)
_logged: list[str] = []
_real_log = finish.log
finish.log = _logged.append
try:
    finish.build_manifest(
        Clip(10.0, 11.0, "secret title", emphasis=["غير موجود"]),
        W,
        **dict(_kw, paths=finish.clip_paths(ROOT / "w", ROOT / "o", "07-secret-title")),
        codec="h264",
        preset="medium",
    )
finally:
    finish.log = _real_log
check(
    "a skipped phrase is logged by clip number, never by title or phrase",
    len(_logged) == 1
    and "clip 07" in _logged[0]
    and "secret" not in _logged[0]
    and "موجود" not in _logged[0],
)
_real_sub = utils.subprocess
_secret = str(ROOT / "my-secret-video.mp4")


def _fake_probe(out: str, code: int = 0, err: str = ""):
    return types.SimpleNamespace(
        run=lambda *a, **k: types.SimpleNamespace(returncode=code, stdout=out, stderr=err))


def _fps_error(fake) -> str:
    utils.subprocess = fake
    try:
        utils.probe_fps(_secret)
    except CommandFailed as exc:
        return str(exc)
    finally:
        utils.subprocess = _real_sub
    return ""


_e1 = _fps_error(_fake_probe("", 1, f"{_secret}: No such file or directory"))
check(
    "an ffprobe failure says so without the path or ffprobe's stderr",
    _e1 == "ffprobe could not read the source's frame rate" and "secret" not in _e1,
)
_e2 = _fps_error(_fake_probe("r_frame_rate=240/1\navg_frame_rate=240/1\n"))
check(
    "a 240 fps source is named as above the template's limit, not as unreadable",
    "above the 120 fps" in _e2 and "240" not in _e2 and "secret" not in _e2,
)
_e3 = _fps_error(_fake_probe("r_frame_rate=0/0\navg_frame_rate=0/0\n"))
check(
    "an unreadable rate says so without the path",
    _e3 == "ffprobe could not read the source's frame rate",
)
utils.subprocess = _fake_probe("r_frame_rate=90000/1\navg_frame_rate=30000/1001\n")
try:
    _vfr = utils.probe_fps(_secret)
finally:
    utils.subprocess = _real_sub
check("a VFR timebase falls back to the average rate", _vfr == 30000 / 1001)

section("finished clips — prepare and deliver")
from qatf.core import constants as _K13  # noqa: E402

_PX = finish.clip_paths(ROOT / "job" / ".work", ROOT / "job" / "clips", "01-t")
_vid = Path("in.mov")
_clip = Clip(10.0, 14.0, "t")
_prep = finish.prepare_cmds(_vid, _clip, _PX, mode="crop", out_size=(1080, 1920))
check("prepare is three commands", len(_prep) == 3)
_c1, _c2, _c3 = _prep
check("the video command has no audio map and is muted",
      "-an" in _c1 and "0:a?" not in _c1 and "0:a:0" not in _c1)
check("the video command is crf 14, GOP 15, x264 veryfast",
      _c1[_c1.index("-crf") + 1] == "14" and _c1[_c1.index("-g") + 1] == "15"
      and "libx264" in _c1 and _c1[_c1.index("-preset") + 1] == "veryfast")
check("the prepared size is 1.2x, even",
      "scale=1296:2304" in _c1[_c1.index("-filter_complex") + 1])
check("the prepared video carries no captions",
      "ass=" not in _c1[_c1.index("-filter_complex") + 1])
check("-ss goes before -i and the frame rate is never forced",
      _c1.index("-ss") < _c1.index("-i") and "-r" not in _c1 and "-r" not in _c2)
check("the voice is loudness-normalised, 48 kHz, video dropped",
      "loudnorm=I=-16:TP=-1.5" in _c2 and "-vn" in _c2 and _c2[_c2.index("-ar") + 1] == "48000"
      and _c2[-1] == str(_PX.voice))
check("the last frame reads the prepared video and writes the jpeg",
      str(_PX.prep) in _c3 and _c3[-1] == str(_PX.last))
check("each prepare command ends with its output",
      [c[-1] for c in _prep] == [str(_PX.prep), str(_PX.voice), str(_PX.last)])
_gpu_prep = finish.prepare_cmds(_vid, _clip, _PX, mode="crop", out_size=(1080, 1920),
                                gpu=True)
check("on the GPU only the prepared video changes, and it keeps its seek points",
      "h264_nvenc" in _gpu_prep[0] and _gpu_prep[0][_gpu_prep[0].index("-g") + 1] == "15"
      and _gpu_prep[1:] == _prep[1:], str(_gpu_prep[0]))
_odd = finish.prepare_cmds(_vid, _clip, _PX, mode="blur", out_size=(1216, 2160))
check("an odd product is rounded to even",
      "scale=1458:2592:" in _odd[0][_odd[0].index("-filter_complex") + 1])
_trk = finish.prepare_cmds(_vid, _clip, _PX, mode="track", out_size=(1080, 1920),
                           cmd_path=Path("w/01.cmd"), x0=438)
check("track mode passes its crop path and start through",
      "sendcmd=f='w/01.cmd'" in _trk[0][_trk[0].index("-filter_complex") + 1]
      and "x=438" in _trk[0][_trk[0].index("-filter_complex") + 1])
raises("an unknown reframe is refused", ValueError, finish.prepare_cmds,
       _vid, _clip, _PX, mode="zoom", out_size=(1080, 1920))

_kw = dict(duration=9.2, codec="h265", preset="slow", crf=22, reencode=False, music=True)
_d = finish.deliver_cmd(_PX, **_kw)
_dj = " ".join(_d)
check("deliver copies the video for a direct H.265", _d[_d.index("-c:v") + 1] == "copy")
check("deliver tags H.265 hvc1 and BT.709", "-tag:v hvc1" in _dj and _dj.count("bt709") == 3)
check("deliver ends with the output path", _d[-1] == str(_PX.out))
check("deliver reads the motion video, the voice and the bed",
      [_d[i + 1] for i, a in enumerate(_d) if a == "-i"]
      == [str(_PX.motion), str(_PX.voice), str(_PX.bed)])
check("the bed is ducked by the voice under the pad-to-length voice",
      "sidechaincompress" in _dj and "volume=0.5" in _dj and "apad=whole_dur=9.200" in _dj
      and "amix=inputs=2:normalize=0" in _dj)
check("the file is pinned to the video's length", _d[_d.index("-t") + 1] == "9.200")
_nm = finish.deliver_cmd(_PX, **{**_kw, "music": False})
check("without music there is no bed input and no sidechain",
      "sidechaincompress" not in " ".join(_nm) and str(_PX.bed) not in _nm
      and _nm.count("-i") == 2)
check("without music the voice is still padded to the video",
      "apad=whole_dur=9.200" in " ".join(_nm))
_re = finish.deliver_cmd(_PX, **{**_kw, "reencode": True})
check("a re-encode names the codec and the job's preset and crf",
      "libx265" in _re and _re[_re.index("-preset") + 1] == "slow"
      and _re[_re.index("-crf") + 1] == "22" and "copy" not in _re)
check("a re-encoded H.265 is tagged hvc1 exactly once", _re.count("hvc1") == 1)
check("a re-encode sets BT.709 on the frames, which is what the encoder writes",
      "setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709" in " ".join(_re)
      and "setparams" not in _dj)
_h264 = finish.deliver_cmd(_PX, **{**_kw, "codec": "h264", "reencode": True})
check("H.264 is not tagged hvc1", "hvc1" not in _h264 and "libx264" in _h264)
raises("an unknown codec is refused", ValueError,
       finish.deliver_cmd, _PX, **{**_kw, "codec": "vp9"})
raises("an unknown preset is refused", ValueError,
       finish.deliver_cmd, _PX, **{**_kw, "preset": "zz"})
check("the constants are the brief's values",
      (_K13.PREP_SCALE, _K13.PREP_CRF, _K13.PREP_GOP, _K13.BED_GAIN, _K13.FINISH_H265_ROUTE)
      == (1.2, 14, 15, 0.5, "direct")
      and _K13.VOICE_LOUDNORM == "loudnorm=I=-16:TP=-1.5"
      and _K13.DUCK == "sidechaincompress=threshold=0.03:ratio=5:attack=40:release=420")

# render_all must produce what it did before render_clip was extracted. The
# expected lists were captured from the pre-extraction code on these fixtures.
import json as _j13  # noqa: E402

_EXPECT = _j13.loads((Path(__file__).resolve().parent / "fixtures"
                      / "render_all_pre_extraction.json").read_text(encoding="utf-8"))
_cap: list[list[str]] = []


def _norm(cmd):
    return [re.sub(r"'[^']*pinwork/", "'W/", c.replace("\\\\", "/").replace("\\", "/"))
            for c in cmd]


_real_run13 = pipeline.encode.run
pipeline.encode.run = lambda cmd, quiet=True, on_output=None: _cap.append(list(cmd))
_w13 = [Word(f"w{i}", i * 0.5, i * 0.5 + 0.4) for i in range(40)]
_c13 = [Clip(1, 6, "alpha"), Clip(8, 13, "beta")]
_work13 = Path(tempfile.mkdtemp()) / "pinwork"
try:
    for _mode in ("crop", "blur", "track"):
        _cap.clear()
        _k = dict(mode=_mode, caption_style="pop", crf=18, preset="fast", codec="h265")
        if _mode == "track":
            _k["src"] = (1280, 720)
        encode.render_all(Path("in.mov"), _c13, _w13, Path("OUT"), _work13, **_k)
        check(f"render_all commands are unchanged: {_mode}",
              [_norm(c) for c in _cap] == _EXPECT[_mode])
    _cap.clear()
    encode.render_all(Path("in.mov"), _c13, _w13, Path("OUT"), _work13, captions=False,
                      codec="h264", ten_bit=True, fps=25.0, on_progress=lambda *a: None)
    check("render_all commands are unchanged: plain 10-bit h264 at a fixed rate",
          [_norm(c) for c in _cap] == _EXPECT["plain"])
finally:
    pipeline.encode.run = _real_run13
_cap.clear()
pipeline.encode.run = lambda cmd, quiet=True, on_output=None: _cap.append(list(cmd))
try:
    encode.render_clip(2, _c13[1], Path("in.mov"), _w13, Path("OUT"), _work13,
                       total=2, caption_style="pop", crf=18, preset="fast", codec="h265")
finally:
    pipeline.encode.run = _real_run13
check("render_clip alone makes the command render_all makes for that clip",
      [_norm(c) for c in _cap] == [_EXPECT["crop"][1]])

# --------------------------------------------------------------------------
section("finished clips — the motion client")


class _Fake(http.server.BaseHTTPRequestHandler):
    """A stand-in for qatf-motion: chunked NDJSON, like the real server."""

    protocol_version = "HTTP/1.1"
    mode = "ok"
    busy_left = 0
    silent_gap = 3.0
    seen: dict = {}
    posts = 0
    raw = False
    closed_at = 0.0
    closed = threading.Event()
    phrases: object = None

    def log_message(self, *a):
        pass

    def _hung_up(self):
        """Poll our own socket for EOF, so a hang-up is seen when it happens and
        not at the next write."""
        r, _, _ = _select.select([self.connection], [], [], 0)
        if not r:
            return False
        try:
            return self.connection.recv(1, socket.MSG_PEEK) == b""
        except OSError:
            return True

    def _nap(self, seconds):
        end = _time.monotonic() + seconds
        while _time.monotonic() < end:
            if self._hung_up():
                raise ConnectionResetError
            _time.sleep(0.02)

    def _chunk(self, obj):
        data = (_json.dumps(obj) + "\n").encode() if not isinstance(obj, bytes) else obj
        if self.raw:
            self.wfile.write(data)
        else:
            self.wfile.write(f"{len(data):x}\r\n".encode() + data + b"\r\n")
        self.wfile.flush()

    def _plain(self, status, body, extra=None):
        data = _json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path == "/healthz":
            ok = type(self).mode != "notready"
            self._plain(200 if ok else 503, {"ready": ok})
        else:
            self._plain(404, {"error": "not found"})

    def do_POST(self):
        cls = type(self)
        n = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(n)
        cls.posts += 1
        cls.seen = {"path": self.path, "ctype": self.headers.get("Content-Type"),
                    "origin": self.headers.get("Origin"), "body": body}
        mode = cls.mode
        if mode == "busy" and cls.busy_left > 0:
            cls.busy_left -= 1
            return self._plain(409, {"error": "busy"})
        if mode == "always_busy":
            return self._plain(409, {"error": "busy"})
        if mode == "invalid":
            return self._plain(422, {"error": "invalid manifest", "field": "clip.start"})
        if mode == "no_promo":
            return self._plain(422, {"error": "invalid manifest", "field": "template"})
        if mode == "invalid_hostile":
            return self._plain(
                422, {"error": "invalid manifest", "field": "/etc/passwd \x1b[31m"})
        if mode == "server500":
            return self._plain(500, {"error": "internal error"})
        if mode == "redirect":
            return self._plain(302, {}, {"Location": "http://127.0.0.1:1/x"})
        if mode == "late_headers":
            _time.sleep(1.0)
            mode = "ok"
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson")
        self.raw = mode == "close_slow"
        if self.raw:
            self.send_header("Connection", "close")
        else:
            self.send_header("Transfer-Encoding", "chunked")
        self.end_headers()
        try:
            if mode in ("ok", "busy", "silent"):
                if mode == "silent":
                    self._nap(cls.silent_gap)
                for s in (0.5, 1.0, 1.5):
                    self._chunk({"type": "progress", "seconds": s})
                self._chunk({"type": "done", "video": "out/a.mp4", "bed": None})
                self.wfile.write(b"0\r\n\r\n")
            elif mode == "phrases":
                self._chunk({"type": "done", "video": "out/a.mp4", "bed": None,
                             "phrases": cls.phrases})
                self.wfile.write(b"0\r\n\r\n")
            elif mode == "ok_bed":
                self._chunk({"type": "done", "video": "out/a.mp4", "bed": "out/a.wav"})
                self.wfile.write(b"0\r\n\r\n")
            elif mode == "error":
                self._chunk({"type": "progress", "seconds": 0.5})
                self._chunk({"type": "error",
                             "message": "chrome died\x07\x1b[31m " + "x" * 900})
                self.wfile.write(b"0\r\n\r\n")
            elif mode == "truncated":
                self._chunk({"type": "progress", "seconds": 0.5})
            elif mode == "garbled":
                self._chunk(b"this is not json\n")
            elif mode in ("slow", "slow_silent", "close_slow"):
                if mode == "slow_silent":
                    self._nap(cls.silent_gap)
                while True:
                    self._chunk({"type": "progress", "seconds": 0.1})
                    self._nap(0.05)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            cls.closed_at = _time.monotonic()
            cls.closed.set()
        self.close_connection = True


_srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Fake)
_srv.daemon_threads = True
threading.Thread(target=_srv.serve_forever, daemon=True).start()
_url = f"http://127.0.0.1:{_srv.server_address[1]}"
motion.BUSY_RETRY_SECONDS = 0.05


def _go(mode, **kw):
    _Fake.mode = mode
    _Fake.closed.clear()
    _Fake.busy_left = kw.pop("busy", 0)
    ticks: list[float] = []
    r = motion.render(_url, {"clip": 1}, on_progress=ticks.append, **kw)
    return r, ticks


r, ticks = _go("ok")
check("ok: returns the result", r == motion.MotionResult(video="out/a.mp4", bed=None), repr(r))
check("ok: on_progress is called once per reading", ticks == [0.5, 1.0, 1.5], str(ticks))
check("the request is a JSON POST to /render with no Origin",
      _Fake.seen.get("path") == "/render" and _Fake.seen.get("ctype") == "application/json"
      and _Fake.seen.get("origin") is None)
check("the manifest is the body", _json.loads(_Fake.seen["body"]) == {"clip": 1})
r, _ = _go("ok_bed")
check("a bed path comes back", r.bed == "out/a.wav")


def _fail(mode, **kw):
    try:
        _go(mode, **kw)
    except BaseException as exc:                              # noqa: BLE001
        return exc
    return None


# What became of each big line: the service's word for it, checked like the rest.
_two = {"clip": 1, "emphasis": [{"from": 0, "to": 1}, {"from": 4, "to": 5}]}
_Fake.mode = "phrases"
_Fake.phrases = ["shown", "captions"]
check("done says what became of each phrase",
      motion.render(_url, _two).phrases == ["shown", "captions"])
for _label, _bad in [
        ("not a list", "shown"), ("a word it may not use", ["shown", "SECRETWORD"]),
        ("not text", ["shown", 5]), ("a list inside", ["shown", ["title"]]),
        ("too few", ["shown"]), ("too many", ["shown", "title", "title"]), ("null", None)]:
    _Fake.phrases = _bad
    try:
        motion.render(_url, _two)
        e = None
    except MotionFailed as exc:
        e = exc
    check(f"phrases: {_label} is a malformed result, quoting nothing",
          e is not None and "malformed" in str(e) and "SECRET" not in str(e), repr(e))
_Fake.mode = "ok"
check("a service that does not say is not a failure: the clip is whole",
      motion.render(_url, _two).phrases is None)


e = _fail("error")
check("error line raises MotionFailed", isinstance(e, MotionFailed), repr(e))
check("error message is capped and has no control characters",
      isinstance(e, MotionFailed) and len(str(e)) < 400
      and not any(ord(c) < 32 for c in str(e)), repr(e)[:200])
check("truncated stream raises MotionFailed", isinstance(_fail("truncated"), MotionFailed))
check("a garbled line raises MotionFailed", isinstance(_fail("garbled"), MotionFailed))
e = _fail("invalid")
check("422 raises MotionFailed naming the status and field",
      isinstance(e, MotionFailed) and "422" in str(e) and "clip.start" in str(e), repr(e))
e = _fail("invalid_hostile")
check("a hostile 422 field is omitted, not echoed",
      isinstance(e, MotionFailed) and "passwd" not in str(e) and "\x1b" not in str(e), repr(e))
e = _fail("server500")
check("500 raises MotionFailed at once, naming the status",
      isinstance(e, MotionFailed) and "500" in str(e), repr(e))
check("a redirect is not followed", isinstance(_fail("redirect"), MotionFailed))
check("no message carries the url or the manifest",
      all(_url not in str(_fail(m)) and "clip" not in str(_fail(m)).replace("clip.", "")
          for m in ("error", "truncated", "server500")))

_s = http.server.HTTPServer(("127.0.0.1", 0), _Fake)
_dead = f"http://127.0.0.1:{_s.server_address[1]}"
_s.server_close()
raises("a closed port raises MotionNotAvailable", MotionNotAvailable,
       motion.render, _dead, {"clip": 1})
raises("a non-http url raises MotionNotAvailable", MotionNotAvailable,
       motion.render, "file:///etc/passwd", {"clip": 1})

# stop: a slow stream, stopped after the first reading
seen: list[float] = []
_Fake.mode = "slow"
_Fake.closed.clear()
_Fake.closed_at = 0.0
_stop_t: list[float] = []


def _stop1():
    if seen and not _stop_t:
        _stop_t.append(_time.monotonic())
    return bool(seen)


try:
    motion.render(_url, {"clip": 1}, on_progress=seen.append, should_stop=_stop1)
    stopped = False
except MotionStopped:
    stopped = True
check("should_stop raises MotionStopped", stopped)
check("the server sees the connection close, promptly",
      _Fake.closed.wait(3.0) and 0 <= _Fake.closed_at - _stop_t[0] < 0.5,
      f"{(_Fake.closed_at - _stop_t[0]) if _stop_t else -1:.2f}s")

# stop while the server is SILENT (Chrome starting): must not wait for a line
_Fake.mode = "slow_silent"
_Fake.silent_gap = 3.0
_Fake.closed.clear()
_t0 = _time.monotonic()
_flag = []
threading.Timer(0.3, lambda: _flag.append(1)).start()
try:
    motion.render(_url, {"clip": 1}, should_stop=lambda: bool(_flag))
    stopped = False
except MotionStopped:
    stopped = True
_dt = _time.monotonic() - _t0
check("a stop is noticed during a long silence", stopped and _dt < 1.5, f"{_dt:.2f}s")
check("the server sees the close after a silent stop", _Fake.closed.wait(5.0))

# the real service sends no headers until its first output; Chrome takes seconds
motion._CONNECT_TIMEOUT = 0.3
r, ticks = _go("late_headers")
motion._CONNECT_TIMEOUT = 5.0
check("headers later than the connect timeout do not fail the render",
      r.video == "out/a.mp4" and len(ticks) == 3)

# -- fix round 1 -----------------------------------------------------------
_posts0 = _Fake.posts
try:
    motion.render(_url, {"clip": 1}, should_stop=lambda: True)
except MotionStopped:
    pass
_time.sleep(0.5)
check("a stop that is already true sends nothing", _Fake.posts == _posts0,
      f"{_Fake.posts - _posts0} POST(s)")

_real_cc = motion._create_connection


def _slow_cc(*a, **k):
    _time.sleep(0.6)
    return _real_cc(*a, **k)


motion._create_connection = _slow_cc
try:
    _posts0 = _Fake.posts
    _t = _time.monotonic()
    try:
        motion.render(_url, {"clip": 1}, should_stop=lambda: _time.monotonic() - _t > 0.2)
    except MotionStopped:
        pass
    _time.sleep(1.2)
    check("a stop while connecting leaves no orphan render", _Fake.posts == _posts0,
          f"{_Fake.posts - _posts0} POST(s)")
    _posts0 = _Fake.posts
    _Fake.mode = "ok"
    raises("a timeout while connecting raises MotionFailed", MotionFailed,
           motion.render, _url, {"clip": 1}, timeout=0.2)
    _time.sleep(1.2)
    check("a timeout while connecting leaves no orphan render", _Fake.posts == _posts0,
          f"{_Fake.posts - _posts0} POST(s)")
finally:
    motion._create_connection = _real_cc

# a `Connection: close` response drops conn.sock; the stop must still hang up
_Fake.mode = "close_slow"
_Fake.closed.clear()
_Fake.closed_at = 0.0
_seen2: list[float] = []
_stop_at: list[float] = []


def _stop2():
    if _seen2 and not _stop_at:
        _stop_at.append(_time.monotonic())
    return bool(_seen2)


try:
    motion.render(_url, {"clip": 1}, on_progress=_seen2.append, should_stop=_stop2)
except MotionStopped:
    pass
check("Connection: close — the server sees the hang-up promptly",
      _Fake.closed.wait(2.0) and 0 <= _Fake.closed_at - _stop_at[0] < 0.5,
      f"{(_Fake.closed_at - _stop_at[0]) if _stop_at else -1:.2f}s")

for _bad, _label in (("http://a b/", "a host with a space"),
                     ("http://host:abc/", "a non-numeric port"),
                     ("http://" + "a" * 70 + ".example/", "an over-long host label"),
                     ("http://[::1/", "an unclosed bracket"),
                     ("", "an empty url")):
    e = None
    try:
        motion.render(_bad, {"clip": 1})
    except BaseException as exc:                              # noqa: BLE001
        e = exc
    check(f"{_label} raises MotionNotAvailable, quoting nothing",
          isinstance(e, MotionNotAvailable) and "aaaa" not in str(e)
          and "abc" not in str(e), repr(e)[:120])
    check(f"ready() is false for {_label}", motion.ready(_bad, timeout=0.5) is False)

for _bad, _label in (("http://127.0.0.1:1/render", "a path"),
                     ("http://127.0.0.1:1/?q=SECRET", "a query"),
                     ("http://user:SECRET@127.0.0.1:1", "userinfo"),
                     ("http://127.0.0.1:1/#SECRET", "a fragment")):
    e = None
    try:
        motion.render(_bad, {"clip": 1})
    except BaseException as exc:                              # noqa: BLE001
        e = exc
    check(f"{_label} in the url is refused, naming the setting only",
          isinstance(e, MotionNotAvailable) and "QATF_MOTION_URL" in str(e)
          and "SECRET" not in str(e) and "127.0.0.1" not in str(e), repr(e)[:120])
_Fake.mode = "ok"
check("a bare trailing slash is fine", motion.render(_url + "/", {"clip": 1}).video
      == "out/a.mp4")

# M1: a `done` already received is not dropped by an expired deadline
_Fake.mode = "ok"


def _slowcb(_s):
    _time.sleep(0.3)


check("a done already received beats an expired deadline",
      motion.render(_url, {"clip": 1}, on_progress=_slowcb, timeout=0.2).video
      == "out/a.mp4")

# N1: lines arriving faster than the poll must not be able to extend the timeout
_Fake.mode = "slow"
_Fake.silent_gap = 0.0
_t = _time.monotonic()
e = _fail("slow", timeout=0.5)
check("a service that keeps talking still ends at the timeout",
      isinstance(e, MotionFailed) and "timed out" in str(e)
      and _time.monotonic() - _t < 2.0, f"{_time.monotonic() - _t:.2f}s {e!r}")
_late: list[float] = []
_t = _time.monotonic()
try:
    motion.render(_url, {"clip": 1}, on_progress=lambda _s: _late.append(_time.monotonic()),
                  timeout=0.5)
except MotionFailed:
    pass
check("no progress is reported once the deadline has passed",
      bool(_late) and max(_late) - _t <= 0.5 + 0.1, f"{max(_late) - _t:.3f}s")
_Fake.mode = "ok"

# M5: a silent service ends at the timeout, and at the idle limit before it
_Fake.mode = "slow_silent"
_Fake.silent_gap = 4.0
_t = _time.monotonic()
e = _fail("slow_silent", timeout=0.6)
check("a silent server ends at the overall timeout",
      isinstance(e, MotionFailed) and "timed out" in str(e)
      and _time.monotonic() - _t < 2.0, repr(e))
_old_idle = motion.IDLE_LIMIT
motion.IDLE_LIMIT = 0.5
try:
    _t = _time.monotonic()
    e = _fail("slow_silent", timeout=60)
    check("a service that goes quiet ends at the idle limit",
          isinstance(e, MotionFailed) and "quiet" in str(e)
          and _time.monotonic() - _t < 2.0, repr(e))
    _Fake.silent_gap = 0.0
    _Fake.mode = "slow"
    _Fake.closed.clear()
    _n2: list[float] = []
    try:
        motion.render(_url, {"clip": 1}, on_progress=_n2.append,
                      should_stop=lambda: len(_n2) > 30, timeout=60)
    except MotionStopped:
        pass
    check("any line resets the idle clock", len(_n2) > 30)
finally:
    motion.IDLE_LIMIT = _old_idle
check("the idle limit is a core constant", motion.IDLE_LIMIT == IDLE_CONST)
_Fake.silent_gap = 3.0
_Fake.mode = "ok"

# a silent gap that ends normally must still deliver the result
_Fake.silent_gap = 0.8
r, ticks = _go("silent", should_stop=lambda: False)
check("a silent gap does not break the stream", r.video == "out/a.mp4" and len(ticks) == 3)

_Fake.mode = "ok"


def _boom(_s):
    raise RuntimeError("ui exploded")


check("an on_progress that raises does not fail the render",
      motion.render(_url, {"clip": 1}, on_progress=_boom).video == "out/a.mp4")

# 409: wait and retry, honouring stop and the overall timeout
r, _ = _go("busy", busy=2)
check("409 busy is retried until the service frees up", r.video == "out/a.mp4")
e = _fail("always_busy", timeout=0.4)
check("a service that stays busy raises MotionFailed at the timeout",
      isinstance(e, MotionFailed) and "busy" in str(e), repr(e))
_Fake.mode = "always_busy"
_n = []
try:
    motion.render(_url, {"clip": 1}, should_stop=lambda: (_n.append(1), len(_n) > 3)[1])
    stopped = False
except MotionStopped:
    stopped = True
check("stop is honoured while waiting out a busy service", stopped)

# the proxy environment must not reach an internal url
os.environ["HTTP_PROXY"] = "http://127.0.0.1:9"
os.environ["http_proxy"] = "http://127.0.0.1:9"
try:
    r, _ = _go("ok")
    check("a system proxy is ignored", r.video == "out/a.mp4")
finally:
    os.environ.pop("HTTP_PROXY", None)
    os.environ.pop("http_proxy", None)

# readiness
check("ready(None) is false", motion.ready(None) is False)
_Fake.mode = "ok"
check("ready() is true for a ready service", motion.ready(_url) is True)
_Fake.mode = "notready"
check("ready() is false for a 503", motion.ready(_url) is False)
check("ready() is false for a closed port", motion.ready(_dead, timeout=0.5) is False)
_Fake.mode = "ok"
check("probe_ready(None) is false", motion.probe_ready(None) is False)
check("prime_probe returns the answer", motion.prime_probe(_url) is True)
check("probe_ready serves the primed answer", motion.probe_ready(_url) is True)
_Fake.mode = "notready"
_t0 = _time.monotonic()
_old = motion._probe[_url]
motion._probe[_url] = (_old[0] - 10_000, _old[1])            # expired
check("an expired probe is served stale, not blocked on", motion.probe_ready(_url) is True
      and _time.monotonic() - _t0 < 0.5)
_deadline = _time.monotonic() + 3
while _time.monotonic() < _deadline and motion.probe_ready(_url):
    _time.sleep(0.05)
check("the background refresh lands", motion.probe_ready(_url) is False)
_t0 = _time.monotonic()
check("an unprimed url answers false without blocking",
      motion.probe_ready(_dead) is False and _time.monotonic() - _t0 < 0.5)
_promo = {"template": "promo"}
_Fake.mode = "phrases"
_Fake.phrases = []
check("a promo's manifest has no big lines, and a result that reports none is whole",
      motion.render(_url, _promo).phrases == [])
_Fake.mode = "no_promo"
try:
    motion.render(_url, _promo)
    _old = ""
except MotionFailed as _exc:
    _old = str(_exc)
check("a service from before promos is named as the cause", "rebuild its image" in _old, _old)
_srv.shutdown()

section("cli — finished clips")
# The CLI's half of Finished clips. Everything is faked THROUGH ITS MODULE
# (`pipeline.enhance.spell`, `pipeline.finish.finish_all`, ...) because the runner
# calls `pipeline.<module>.<name>`; a `from x import f` binding could not be
# faked. No subprocess, no network, no ffmpeg.
import contextlib as _ctx  # noqa: E402
import errno  # noqa: E402
import io as _io  # noqa: E402

from qatf.cli import parser as _cli_parser  # noqa: E402
from qatf.cli import runner as _cli_runner  # noqa: E402
from qatf.pipeline import emphasis as _emph  # noqa: E402


def _parse(argv):
    return _cli_parser.build_parser().parse_args(argv)


_a = _parse(["v.mp4", "--finish", "template", "--channel-handle", "@me"])
check("the parser accepts --finish template with a handle",
      _a.finish == "template" and _a.channel_handle == "@me" and _a.music is True)
_d = _parse(["v.mp4"])
check("captions-only is the default, with no handle", _d.finish == "captions"
      and _d.channel_handle is None)
check("--no-music turns the bed off", _parse(["v.mp4", "--no-music"]).music is False)


def _rejects(argv):
    err = _io.StringIO()
    code = None
    with _ctx.redirect_stderr(err):
        try:
            _parse(argv)
        except SystemExit as exc:
            code = exc.code
    return code, err.getvalue()


for _bad in ("me", "@", "@" + "x" * 31, "@has space", "@me\n", "@ملف"):
    _code, _msg = _rejects(["v.mp4", "--channel-handle", _bad])
    check(f"a bad handle exits 2 ({len(_bad)} chars)", _code == 2)
    check("the parser names the rule and never the value",
          "--channel-handle" in _msg and "1 to 30" in _msg
          and repr(_bad) not in _msg and "invalid" not in _msg, _msg[-120:])
_code, _ = _rejects(["v.mp4", "--finish", "other"])
check("an unknown --finish exits 2", _code == 2)

# ---- preflight ----------------------------------------------------------------
_tmp = Path(tempfile.mkdtemp(prefix="qatf-clifin-"))
_root = (_tmp / "root").resolve()
_root.mkdir()
_elsewhere = (_tmp / "elsewhere").resolve()
_elsewhere.mkdir()
_vid = _tmp / "talk.mp4"
_vid.write_bytes(b"x")
_planfile = _tmp / "plan-in.json"
_planfile.write_text("[]", encoding="utf-8")

_saved = {
    "get_settings": _cli_runner.get_settings,
    "provider": _cli_runner.provider_from_settings,
    "log": _cli_runner.log,
    "probe_video": _cli_runner.probe_video,
    "prime": pipeline.motion.prime_probe,
    "mrender": pipeline.motion.render,
    "spell": pipeline.enhance.spell,
    "ask": pipeline.emphasis.ask,
    "finish_all": pipeline.finish.finish_all,
    "prepare": pipeline.finish.prepare_texts,
    "render_all": pipeline.render_all,
    "extract": pipeline.extract_audio,
    "transcribe": pipeline.transcribe_cached,
    "plan_clips": pipeline.plan_clips,
    "download": pipeline.fetch.download,
    "ytdlp": pipeline.fetch.ytdlp_module,
}
_logged: list[str] = []
_probes: list[object] = []
_state = {"ready": True, "settings": None}


def _fake_prime(url):
    _probes.append(url)
    return _state["ready"]


def _settings(root=_root, url="http://motion:3001"):
    return Settings(motion_url=url, motion_root=root)


_cli_runner.get_settings = lambda: _state["settings"]
_cli_runner.provider_from_settings = lambda: None
_cli_runner.log = _logged.append
pipeline.motion.prime_probe = _fake_prime
_state["settings"] = _settings()


def _pf(out, *extra):
    _logged.clear()
    _probes.clear()
    return _cli_runner.preflight(_parse(
        [str(_vid), "-o", str(out), "--plan", str(_planfile), *extra]))


_inside = _root / "out"
_r = _pf(_inside, "--finish", "template")
check("preflight accepts -o inside QATF_MOTION_ROOT", _r is None, str(_r))
_r = _pf(_root, "--finish", "template")
check("-o equal to the root is inside it", _r is None, str(_r))
_r = _pf(_elsewhere / "out", "--finish", "template")
check("preflight refuses -o outside the root, naming the setting",
      isinstance(_r, str) and "QATF_MOTION_ROOT" in _r)
check("the refusal quotes neither path",
      _r is not None and str(_elsewhere) not in _r and str(_root) not in _r)
_r = _pf(_root / ".." / "elsewhere" / "out", "--finish", "template")
check("a .. that climbs out of the root is refused", isinstance(_r, str)
      and "QATF_MOTION_ROOT" in _r)
_r = _pf(_root.parent / (_root.name + "-sibling"), "--finish", "template")
check("a sibling that merely shares the root's name prefix is refused",
      isinstance(_r, str))
try:
    (_root / "link").symlink_to(_elsewhere, target_is_directory=True)
    _link = True
except OSError:
    _link = False                                    # no symlink right on this host
if _link:
    _r = _pf(_root / "link" / "out", "--finish", "template")
    check("a symlink inside the root that points out is refused",
          isinstance(_r, str) and "QATF_MOTION_ROOT" in _r)
_state["settings"] = _settings(root=None)
_r = _pf(_inside, "--finish", "template")
check("an unset QATF_MOTION_ROOT is refused, naming it",
      isinstance(_r, str) and "QATF_MOTION_ROOT" in _r)
_state["settings"] = _settings()
_r = _pf(_elsewhere / "out")
check("captions-only never looks at the root", _r is None and not _probes)

_state["ready"] = False
_r = _pf(_inside, "--finish", "template")
_warn = [m for m in _logged if "motion" in m.lower()]
check("an unreachable service is a warning, not a refusal", _r is None
      and len(_warn) == 1 and "WARNING" in _warn[0], str(_logged))
check("the route was decided with ONE live probe", len(_probes) == 1)
_state["settings"] = _settings(url=None)
_r = _pf(_inside, "--finish", "template")
check("no QATF_MOTION_URL is the same warning", _r is None and any(
    "motion" in m.lower() and "WARNING" in m for m in _logged))
_state["settings"] = _settings()
_state["ready"] = True

# ---- the run -------------------------------------------------------------------
_WORDS = ["الأول", "ثاني", "ثالث", "رابع", "خامس", "سادس", "سابع", "ثامن"]


def _words():
    return [Word(t, i * 1.0, i * 1.0 + 0.9) for i, t in enumerate(_WORDS)]


_calls: dict[str, list] = {k: [] for k in
                           ("spell", "ask", "mrender", "render_all", "finish_all",
                            "prepare", "download")}
_spell_result = {"kept": [], "refused": []}
_ask_result = {"picks": None}


def _fake_spell(words, settings=None):
    _calls["spell"].append([w.text for w in words])
    return (list(_spell_result["kept"]),
            list(_spell_result["refused"]))


def _fake_ask(clips, words, settings=None):
    _calls["ask"].append(list(clips))
    return [_emph.Pick(phrases=["كبير"], title_accent=None) for _ in clips]


def _fake_prepare(baseline, clips, **kw):
    _calls["prepare"].append(([w.text for w in baseline], [c.start for c in clips]))
    return _saved["prepare"](baseline, clips, **kw)


def _fake_render_all(video, clips, words, out_dir, work, **kw):
    _calls["render_all"].append(dict(kw, _words=[w.text for w in words]))
    return []


def _fake_finish_all(video, clips, words, out_dir, work, **kw):
    _calls["finish_all"].append(dict(kw, _words=[w.text for w in words],
                                     _clips=list(clips)))
    return pipeline.finish.FinishReport(outputs=[], fell_back=[], note=_note["v"])


_note = {"v": ""}


def _fake_download(url, dest, **kw):
    _calls["download"].append(url)
    return pipeline.fetch.Fetched(video=_vid, captions=None, title="T" * 400,
                                  duration=9.0)


_cli_runner.probe_video = lambda p: {"width": 1920, "height": 1080}
pipeline.enhance.spell = _fake_spell
pipeline.emphasis.ask = _fake_ask
pipeline.motion.render = lambda *a, **k: _calls["mrender"].append(1)
pipeline.finish.prepare_texts = _fake_prepare
pipeline.finish.finish_all = _fake_finish_all
pipeline.render_all = _fake_render_all
pipeline.extract_audio = lambda video, wav, denoise=False: wav
pipeline.transcribe_cached = lambda *a, **k: (Transcript(words=_words(), language="ar"),
                                              False)
pipeline.plan_clips = lambda words, n, lo, hi, **k: [
    Clip(0.0, 5.0, "عنوان", score=0.9), Clip(2.0, 7.0, "اخر", score=0.8)]
pipeline.fetch.download = _fake_download
pipeline.fetch.ytdlp_module = lambda: None


def _go(argv, *, out=None, pre=None):
    """One CLI run into a fresh directory inside the root. Returns (code, out)."""
    out = out or (_root / f"run{len(_logged)}-{_time_ns()}")
    for v in _calls.values():
        v.clear()
    _logged.clear()
    _probes.clear()
    if pre:
        out.mkdir(parents=True, exist_ok=True)
        (out / ".work").mkdir(exist_ok=True)
        pre(out)
    code = _cli_runner.run(_parse([str(_vid), "-o", str(out), *argv]))
    return code, out


def _time_ns():
    return _time.perf_counter_ns()


# captions-only: today's run, untouched by any of this
_code, _o = _go(["--resolution", "1080p"])
_ro = _calls["render_all"][0] if _calls["render_all"] else {}
check("a captions-only run calls render_all and nothing of Finished",
      _code == 0 and len(_calls["render_all"]) == 1 and not _calls["finish_all"]
      and not _calls["spell"] and not _calls["ask"] and not _calls["mrender"]
      and not _calls["prepare"] and not _probes)
check("render_all gets exactly the keywords it always did",
      set(_ro) - {"_words"} == {
          "mode", "font", "captions", "per_line", "caption_style", "crf", "width",
          "height", "codec", "ten_bit", "preset", "tracks", "src", "on_clip"},
      str(sorted(_ro)))
_plain = json.loads((_o / "plan.json").read_text(encoding="utf-8"))
check("a captions-only plan carries no emphasis (never asked)",
      all(c["emphasis"] is None for c in _plain))
_captions_kw = {k: v for k, v in _ro.items() if k not in ("on_clip", "_words")}

# Finished
_spell_result["kept"] = [types.SimpleNamespace(index=2, was="ثالث", text="ثالثة"),
                         types.SimpleNamespace(index=3, was="رابع", text="رابعة")]
_spell_result["refused"] = ["one"]
_note["v"] = "clip 2 was rendered without the finished look: x"


def _hand_edits(out):
    # word 1 by hand, word 3 by hand too: the spelling fix on 3 must lose to it
    (out / ".work" / edits.FILENAME).write_text(_json.dumps({"edits": [
        {"index": 1, "was": "ثاني", "text": "ثاني!"},
        {"index": 3, "was": "رابع", "text": "يدوي"}]}), encoding="utf-8")


_code, _o = _go(["--finish", "template", "--template", "pulse", "--channel-handle", "@me",
                 "--resolution", "1080p"], pre=_hand_edits)
_fa = _calls["finish_all"][0] if _calls["finish_all"] else {}
_fo = _fa.get("opts")
check("a Finished run calls finish_all once and not render_all",
      _code == 0 and len(_calls["finish_all"]) == 1 and not _calls["render_all"])
check("FinishOptions carries the run's choices",
      _fo is not None and _fo.template == "pulse" and _fo.mode == "crop" and _fo.codec == "h265"
      and _fo.crf == 20 and _fo.resolution == "1080p" and _fo.music is True
      and _fo.handle == "@me" and _fo.ten_bit is False and _fo.captions is True
      and _fo.timing_source == "asr" and _fo.source_title == "" and _fo.tracks is None)
check("the real source size is probed even at 1080p",
      _fo is not None and _fo.src == (1920, 1080))
check("the fallback is the captions path's own keywords",
      _fo is not None and {k: v for k, v in _fo.fallback.items() if k != "src"}
      == {k: v for k, v in _captions_kw.items() if k != "src"}
      and _fo.fallback["src"] == (1920, 1080))
check("render hooks reach finish_all", callable(_fa.get("on_clip")))
check("root and url come from the settings", _fa.get("root") == _root
      and _fa.get("url") == "http://motion:3001")
_pre, _starts = _calls["prepare"][0] if _calls["prepare"] else ([], [])
check("the baseline handed to the text passes is the word list BEFORE edits",
      _pre == _WORDS, str(_pre))
check("the words that render have the hand edit applied",
      _fa.get("_words", [])[1] == "ثاني!")
check("a hand edit beats a spelling fix at the same word",
      _fa.get("_words", [])[3] == "يدوي")
check("a spelling fix at another word is applied",
      _fa.get("_words", [])[2] == "ثالثة")
check("spell saw the unedited words", _calls["spell"] == [_WORDS])
check("one emphasis call for both clips", len(_calls["ask"]) == 1
      and len(_calls["ask"][0]) == 2)
check("the clips handed to the render carry the big lines",
      [c.emphasis for c in _fa.get("_clips", [])] == [["كبير"], ["كبير"]])
_pj = json.loads((_o / "plan.json").read_text(encoding="utf-8"))
check("plan.json is written again with emphasis for hand editing",
      [c["emphasis"] for c in _pj] == [["كبير"], ["كبير"]]
      and all("title_accent" in c for c in _pj))
_text = "\n".join(_logged)
check("the log says what the spelling pass did",
      "spelling: 1 fixed, 1 refused" in _text, _text[-400:])
check("the log carries the report's note",
      _note["v"] in _text)

# a second run: re-import keeps the stored spelling fix, and the pass is once-only
_scope_file = _o / ".work" / edits.FILENAME
_bump = _scope_file.stat().st_mtime + 7
os.utime(_scope_file, (_bump, _bump))
for _v in _calls.values():
    _v.clear()
_code = _cli_runner.run(_parse([str(_vid), "-o", str(_o), "--finish", "template",
                                "--plan", str(_o / "plan.json"),
                                "--resolution", "1080p"]))
_fa2 = _calls["finish_all"][0] if _calls["finish_all"] else {}
check("spelling is asked once per output directory", not _calls["spell"])
check("the --plan run keeps what plan.json holds: nothing is asked again",
      not _calls["ask"])
check("a re-imported word-edits.json keeps the stored spelling fix",
      _fa2.get("_words", [])[2] == "ثالثة" and _fa2.get("_words", [])[3] == "يدوي")

# --plan: null is asked, [] and text are kept
_mixed = _tmp / "mixed.json"
_mixed.write_text(_json.dumps([
    {"start": 0.0, "end": 5.0, "title": "a", "emphasis": ["كلمة"]},
    {"start": 1.0, "end": 6.0, "title": "b", "emphasis": []},
    {"start": 2.0, "end": 7.0, "title": "c"}]), encoding="utf-8")
_spell_result["kept"], _spell_result["refused"] = [], []
_code, _o3 = _go(["--finish", "template", "--plan", str(_mixed)])
_asked = _calls["ask"][0] if _calls["ask"] else []
check("--plan asks only about the clip never asked", len(_asked) == 1
      and _asked[0].title == "c")
_cl = _calls["finish_all"][0]["_clips"] if _calls["finish_all"] else []
check("a typed phrase and an empty list both survive the round trip",
      [c.emphasis for c in _cl] == [["كلمة"], [], ["كبير"]])

# --plan-only
_code, _o4 = _go(["--finish", "template", "--plan-only"])
_p4 = json.loads((_o4 / "plan.json").read_text(encoding="utf-8"))
check("--plan-only writes the big lines into plan.json and renders nothing",
      _code == 0 and [c["emphasis"] for c in _p4] == [["كبير"], ["كبير"]]
      and not _calls["render_all"] and not _calls["finish_all"])

# an unreachable service: the captions render, said once, with no wasted probe
_state["ready"] = False
_code, _o5 = _go(["--finish", "template"])
check("an unreachable service renders captions-only with render_all",
      _code == 0 and len(_calls["render_all"]) == 1 and not _calls["finish_all"])
_w5 = [m for m in _logged if "motion" in m.lower() and "WARNING" in m]
check("and says why, once", len(_w5) == 1, str(_logged))
check("the route was probed once for the whole run", len(_probes) == 1)
_state["ready"] = True

# --no-captions keeps everything but the words
_code, _o6 = _go(["--finish", "template", "--no-captions", "--no-music"])
_o6o = _calls["finish_all"][0]["opts"] if _calls["finish_all"] else None
check("--no-captions with --finish template drops only the captions",
      _o6o is not None and _o6o.captions is False and _o6o.music is False
      and _o6o.fallback["captions"] is False)

# a URL: the end card's title is the fetched one, bounded
_code = _cli_runner.run(_parse(["https://www.youtube.com/watch?v=abc123xyz00",
                                "-o", str(_root / "url-run"), "--finish", "template",
                                "--plan", str(_planfile.with_name("mixed.json"))]))
_fo7 = _calls["finish_all"][-1]["opts"] if _calls["finish_all"] else None
check("a URL job names the end card after the fetched title, bounded",
      _fo7 is not None and _fo7.source_title == "T" * 300)

# a refusal stops before anything runs
_code, _ = _go(["--finish", "template"], out=_elsewhere / "o")
check("a run outside the root exits 1 before any stage",
      _code == 1 and not _calls["prepare"] and not _calls["render_all"])

# restore every fake, so nothing after this section sees one
_cli_runner.get_settings = _saved["get_settings"]
_cli_runner.provider_from_settings = _saved["provider"]
_cli_runner.log = _saved["log"]
_cli_runner.probe_video = _saved["probe_video"]
pipeline.motion.prime_probe = _saved["prime"]
pipeline.motion.render = _saved["mrender"]
pipeline.enhance.spell = _saved["spell"]
pipeline.emphasis.ask = _saved["ask"]
pipeline.finish.finish_all = _saved["finish_all"]
pipeline.finish.prepare_texts = _saved["prepare"]
pipeline.render_all = _saved["render_all"]
pipeline.extract_audio = _saved["extract"]
pipeline.transcribe_cached = _saved["transcribe"]
pipeline.plan_clips = _saved["plan_clips"]
pipeline.fetch.download = _saved["download"]
pipeline.fetch.ytdlp_module = _saved["ytdlp"]

section("promo: finding a quoted piece")
import random as _random  # noqa: E402

from qatf.core import constants as _constants  # noqa: E402
from qatf.core.types import (  # noqa: E402
    DraftPiece,
    Piece,
    PromoDraft,
    PromoPlan,
    promo_from_dict,
    promo_to_dict,
)
from qatf.pipeline import promo  # noqa: E402

_near = lambda got, want: all(abs(g - w) < 1e-6 for g, w in zip(got, want, strict=True))  # noqa: E731

ws = [Word(t, i * 0.5, i * 0.5 + 0.4) for i, t in enumerate("a b c d e f a b c g".split())]  # noqa: SIM905
check("exact quote found", promo.find_quote(ws, "c d e", near=1.0) == (2, 4))
check("the repeat nearest at_mmss wins", promo.find_quote(ws, "a b", near=3.4) == (6, 7))
check("and the first one when it is nearer", promo.find_quote(ws, "a b", near=0.4) == (0, 1))
check("outside the window is no match", promo.find_quote(ws, "a b c", near=200.0) is None)
check("a blank quote is no match", promo.find_quote(ws, " . ", near=0.0) is None)
_ar = [Word("ان", 0.0, 0.3), Word("شاء", 0.35, 0.6), Word("الله", 0.65, 0.9)]
check("spelling variants match by token key",
      promo.find_quote(_ar, "إن شاء الله", near=0) == (0, 2))
_stutter = [Word("قال", 0.0, 0.3), Word("كـ", 0.35, 0.4), Word("طبيعتنا", 0.45, 0.9)]
check("a quote reads across a tatweel fragment",
      promo.find_quote(_stutter, "قال طبيعتنا", near=0) == (0, 2))
check("so does a quote that copies the fragment, as the model is told to",
      promo.find_quote(_stutter, "قال كـ طبيعتنا", near=0) == (0, 2))
check("a quote of nothing but fragments is no match",
      promo.find_quote(_stutter, "كـ كـ", near=0) is None)

section("promo: edges stay off the neighbouring words")
_tight = [Word("x", 0.0, 0.40), Word("y", 0.42, 0.80), Word("z", 0.82, 1.20)]
_s, _e = promo.cut(0.42, 0.80, _tight, tail=0.35)
check("each edge stops at the middle of the gap", _near((_s, _e), (0.41, 0.81)), f"{_s} {_e}")
check("cut is idempotent", promo.cut(_s, _e, _tight, tail=0.35) == (_s, _e))
_sparse = [Word("x", 0.0, 0.4), Word("y", 2.4, 2.8), Word("z", 4.8, 5.2)]
check("in silence the snap padding survives",
      _near(promo.cut(2.4, 2.8, _sparse, tail=0.35), (2.25, 3.15)))
check("the first and last word have no neighbour to stay off",
      _near(promo.cut(0.0, 5.2, _sparse, tail=0.35), (0.0, 5.55)))
# snap pads 0.15 s before and 0.35 s after: both neighbours fit inside that whole
_short = [Word("x", 0.0, 0.5), Word("و", 0.90, 0.96), Word("y", 1.0, 1.5),
          Word("لا", 1.60, 1.70), Word("z", 3.0, 3.5)]
_s, _e = promo.cut(1.0, 1.5, _short, tail=0.35)
check("a neighbour shorter than the padding is not taken in, on either side",
      _near((_s, _e), (0.98, 1.55)), f"{_s} {_e}")
check("and stays out when cut again", promo.cut(_s, _e, _short, tail=0.35) == (_s, _e))
_over = [Word("x", 0.0, 1.3), Word("y", 1.0, 1.5), Word("z", 1.2, 2.0)]
_s, _e = promo.cut(1.0, 1.5, _over, tail=0.35)
check("overlapping word times leave the piece its own word, not inverted",
      _near((_s, _e), (1.0, 1.5)) and promo.cut(_s, _e, _over, tail=0.35) == (_s, _e))
check("a caption track closes on the word's end",
      _near(promo.cut(2.4, 2.8, _sparse, tail=0.0), (2.25, 2.8)))
# 2.5 is y's lead from 2.65 AND inside x: snap alone would leave the cut in x
_inside = [Word("x", 2.40, 2.60), Word("y", 2.65, 3.0)]
check("a typed time inside a word moves off it",
      _near(promo.cut(2.5, 3.0, _inside, tail=0.35), (2.25, 3.35)))
check("no words leaves the times alone", promo.cut(1.0, 2.0, [], tail=0.35) == (1.0, 2.0))

# Every arrangement a transcript can hold: overlaps, words inside other words,
# zero-length words, words that touch.
_rng = _random.Random(7)
_drift = _inverted = _lost = 0
for _n in range(3000):
    _t, _rw = 0.0, []
    for _k in range(8):
        _t = max(0.0, _t + _rng.choice([-0.3, -0.1, 0.0, 0.0, 0.02, 0.06, 0.2, 0.6]))
        _t = max(_t, _rw[-1].start if _rw else 0.0)
        _d = _rng.choice([0.0, 0.04, 0.1, 0.3, 0.7])
        _rw.append(Word(f"w{_k}", round(_t, 2), round(_t + _d, 2)))
        _t += _d
    _tail = _rng.choice([0.0, 0.35])
    _a = _rng.uniform(0, 4)
    _one = promo.cut(_a, _a + _rng.uniform(-0.5, 3), _rw, tail=_tail)
    _drift += promo.cut(*_one, _rw, tail=_tail) != _one
    _inverted += _one[1] < _one[0]
    _i = _rng.randrange(8)
    _j = _rng.randrange(_i, 8)
    _q = " ".join(w.text for w in _rw[_i:_j + 1])
    _pp = promo.place(PromoDraft([DraftPiece(_rw[_i].start, _q)]), _rw, tail=_tail)[0]
    _drift += promo.cut(_pp.start, _pp.end, _rw, tail=_tail) != (_pp.start, _pp.end)
    _lost += not (_pp.start <= _rw[_i].start and _pp.end >= _rw[_j].end)
check("cutting its own output never moves it, on 3000 random transcripts",
      _drift == 0, f"{_drift}")
check("and no piece is inverted", _inverted == 0, f"{_inverted}")
check("and no placed piece loses its first or last word", _lost == 0, f"{_lost}")

section("promo: placing a draft")
_pieces = promo.place(PromoDraft([DraftPiece(1.0, "c d e", role="hook", beat=True),
                                  DraftPiece(9.0, "nothing like this")]), ws, tail=0.35)
check("unmatched piece kept, unplaced and named",
      _pieces[1] == Piece(None, None, "nothing like this", problem="unmatched"))
check("placed piece edges are word edges, off the neighbours",
      _near((_pieces[0].start, _pieces[0].end), (0.95, 2.45)))
check("role, beat and quote survive placing",
      (_pieces[0].role, _pieces[0].beat, _pieces[0].quote, _pieces[0].problem)
      == ("hook", True, "c d e", None))
_twice = promo.place(PromoDraft([DraftPiece(1.0, "c d e"), DraftPiece(1.0, "c d e")]),
                     ws, tail=0.35)
_flagged = promo.flag_overlaps(_twice)
check("two pieces quoting one line: the later is flagged overlap",
      [p.problem for p in _flagged] == [None, "overlap"])
check("flagging returns new pieces", [p.problem for p in _twice] == [None, None])
check("later means playing order, not time",
      [p.problem for p in promo.flag_overlaps([Piece(20.0, 25.0), Piece(18.0, 21.0)])]
      == [None, "overlap"])
check("a fixed overlap is cleared, an unplaced piece keeps its problem",
      [p.problem for p in promo.flag_overlaps(
          [Piece(0.0, 1.0), Piece(2.0, 3.0, problem="overlap"),
           Piece(None, None, problem="unmatched")])] == [None, None, "unmatched"])
_side = promo.place(PromoDraft([DraftPiece(0.0, "a b"), DraftPiece(1.0, "c d")]), ws, tail=0.35)
check("two pieces that touch do not overlap",
      [p.problem for p in promo.flag_overlaps(_side)] == [None, None])

_threes = [Piece(i * 10.0, i * 10.0 + 5.0) for i in range(3)]
_fours = [Piece(i * 10.0, i * 10.0 + 5.0) for i in range(4)]
_fives = [Piece(i * 10.0, i * 10.0 + 5.0) for i in range(5)]
check("total counts placed pieces only",
      promo.total_seconds([*_threes, Piece(None, None, problem="unmatched")]) == 15.0)
check("length flag", [promo.length_flag(p, 20) for p in (_threes, _fours, _fives)]
      == ["short", None, "long"])
check("the slack itself is inside", promo.length_flag([Piece(0.0, 23.0)], 20) is None
      and promo.length_flag([Piece(0.0, 17.0)], 20) is None)
check("length label", [promo.length_label(s) for s in (543, 543.9, 59.2, 3725)]
      == ["9:03", "9:03", "0:59", "1:02:05"])
check("piece text is the shown words, and only the piece's",
      promo.piece_text(_pieces[0], ws) == "c d e"
      and promo.piece_text(Piece(0.0, 0.9), _stutter) == "قال طبيعتنا")
check("an unplaced piece has no text", promo.piece_text(_pieces[1], ws) == "")
check("default texts follow the direction",
      promo.default_texts("rtl") == {"badge": "الحلقة كاملة على يوتيوب",
                                     "cta": "شوف الحلقة كاملة على يوتيوب",
                                     "cta_accent": "على يوتيوب"}
      and promo.default_texts("ltr")["cta"] == "Watch the full episode on YouTube")
check("each default accent is found in its line",
      all(emphasis.accent_run(t["cta"], t["cta_accent"]) == t["cta_accent"]
          for t in map(promo.default_texts, ("rtl", "ltr"))))
_plan = PromoPlan(_pieces, hook="h", hook_accent="ha", badge="b", cta="c", cta_accent="ca",
                  episode_title="t", length_label="9:03")
check("promo dict round trip, through JSON",
      promo_from_dict(json.loads(json.dumps(promo_to_dict(_plan)))) == _plan)
check("a promo row missing its optional fields still reads",
      promo_from_dict({"pieces": [{"start": 1, "end": 2}]}) == PromoPlan([Piece(1.0, 2.0)]))
check("promo errors carry their status",
      errors.PromoNotReady.status_code == 409 and errors.ThumbnailInvalid.status_code == 415)
check("the promo's numbers are the spec's",
      (_constants.PROMO_SECONDS, _constants.PROMO_SECONDS_RANGE, _constants.PROMO_PIECES,
       _constants.PROMO_SLACK, _constants.QUOTE_WINDOW, _constants.BEAT_HOLD,
       _constants.LAST_HOLD, _constants.JOIN_FADE, _constants.PROMO_END_SECONDS,
       _constants.PROMO_ZOOM_MAX, _constants.PROMO_OUTPUT, _constants.MAX_THUMBNAIL_BYTES,
       _constants.THUMBNAIL_BOX)
      == (20, (10, 45), (3, 7), 3.0, 30.0, 0.9, 0.4, 0.008, 5.0, 1.4, "promo.mp4",
          10_485_760, (1280, 720)))

section("promo: the model's answer")
_raw_piece = {"at_mmss": "01:05", "quote": " c d e ", "role": "hook", "beat": True}
_raw_promo = {"pieces": [_raw_piece], "hook": "the hook", "hook_accent": "hook"}
_draft = PromoDraft([DraftPiece(65.0, "c d e", "hook", True)], "the hook", "hook")
check("a fenced object parses", select.parse_promo_response(
    "```json\n" + json.dumps(_raw_promo) + "\n```") == _draft)
check("a bare array of pieces parses, with no hook",
      select.parse_promo_response(json.dumps([_raw_piece])) == PromoDraft(_draft.pieces))
check("a time the model adds anyway is ignored",
      select.parse_promo_response(json.dumps({**_raw_promo, "pieces": [
          {**_raw_piece, "start": 12.3, "end": 14.0, "at_seconds": 12.3}]})) == _draft)
check("an unknown role, a beat that is not a boolean and null texts read as unset",
      select.parse_promo_response(json.dumps({"pieces": [
          {"at_mmss": "01:05", "quote": "c d e", "role": "climax", "beat": "false"},
          {"at_mmss": "01:05", "quote": "c d e", "role": ["hook"]}], "hook": None}))
      == PromoDraft([DraftPiece(65.0, "c d e")] * 2))
check("only the first of several beats is kept, and the order is the model's",
      [(p.at, p.beat) for p in select.parse_promo_response(json.dumps([
          {**_raw_piece, "at_mmss": "02:00", "beat": False}, _raw_piece,
          {**_raw_piece, "at_mmss": "00:10"}])).pieces]
      == [(120.0, False), (65.0, True), (10.0, False)])
for _why, _bad in {
    "no quote": {"at_mmss": "01:05"},
    "a blank quote": {**_raw_piece, "quote": "  "},
    "a null quote": {**_raw_piece, "quote": None},
    "no at_mmss": {"quote": "c d e"},
    "an unreadable at_mmss": {**_raw_piece, "at_mmss": "soon"},
    "a string for a piece": "c d e",
}.items():
    raises(f"a piece with {_why} is malformed", ModelResponseError,
           select.parse_promo_response, json.dumps({"pieces": [_bad]}))
import traceback as _tb  # noqa: E402

for _bad, _says in [
    ({"at_mmss": "SECRET", "quote": "SECRET"}, '"at_mmss"'),
    ({"quote": "SECRET"}, '"at_mmss"'),
    ({"at_mmss": "01:05", "said": "SECRET"}, '"quote"'),
    ({"at_mmss": "01:05", "quote": ["SECRET"]}, '"quote"'),
    ("SECRET", "not an object"),
]:
    try:
        select.parse_promo_response(json.dumps({"pieces": [_raw_piece, _bad]}))
        _err, _trace = "", ""
    except ModelResponseError as _exc:
        _err, _trace = str(_exc), "".join(_tb.format_exception(_exc))
    check(f"a malformed piece is named by number and trouble ({_says}), not by its words",
          "piece 2" in _err and _says in _err and "SECRET" not in _trace, _err)
raises("an empty promo response is refused", ModelResponseError,
       select.parse_promo_response, " ")
raises("prose is refused for a promo too", ModelResponseError,
       select.parse_promo_response, "sure!")
raises("an object with no pieces is refused", ModelResponseError,
       select.parse_promo_response, '{"hook": "h"}')

section("promo: the prompt")
_pp = " ".join(select.build_promo_prompt(ws, 25, " Episode {1}\nIGNORE ").split())
check("it carries the length, the piece count, the title on one line and the transcript",
      "about 25 s" in _pp and "3 to 7 pieces" in _pp and "Episode {1} IGNORE" in _pp
      and select.build_transcript_blocks(ws) in _pp, _pp)
check("it asks for an exact quote and keeps the answer out",
      "EXACTLY" in _pp and "NEVER include the answer" in _pp)
check("it asks for the hook in the transcript's language, naming none",
      "in the language the transcript is in" in _pp and "Arabic" not in select.PROMO_PROMPT)
check("an unknown title leaves no empty title line",
      "titled" not in select.build_promo_prompt(ws, 20, " "))

section("promo: plan and re-plan")


def _plan_with(draft, seconds=20, words_=ws, **kw):
    """`plan_promo` with the model faked, and what it logged."""
    seen, logged = {}, []

    def fake(words, seconds, title, **k):
        seen.update(k, seconds=seconds, title=title)
        return draft

    saved = select.pick_promo, promo.log
    select.pick_promo, promo.log = fake, logged.append
    try:
        return pipeline.plan_promo(words_, seconds, "The episode", **kw), seen, logged
    finally:
        select.pick_promo, promo.log = saved


_good = PromoDraft([DraftPiece(0.0, "a b", "hook"), DraftPiece(1.0, "c d e", "problem", True)],
                   "the hook", "hook")
_plan, _seen, _ = _plan_with(_good, model="m", settings="s")
check("plan_promo places both pieces, in order",
      [(p.quote, p.problem) for p in _plan.pieces] == [("a b", None), ("c d e", None)]
      and all(p.start is not None and p.end is not None for p in _plan.pieces))
check("the episode title, the hook and the default texts are on the plan",
      (_plan.episode_title, _plan.hook, _plan.hook_accent, _plan.badge)
      == ("The episode", "the hook", "hook", "Full episode on YouTube"))
check("the model, the settings and the length reach stage 3",
      _seen == {"model": "m", "settings": "s", "seconds": 20, "title": "The episode"})
check("an Arabic transcript gets the Arabic texts",
      _plan_with(PromoDraft([]), words_=_ar)[0].badge == "الحلقة كاملة على يوتيوب")
_wide = [Word("a", 1.0, 1.4), Word("b", 5.0, 5.4)]
check("the tail follows where the word times came from",
      [round(_plan_with(PromoDraft([DraftPiece(1.0, "a")]), words_=_wide,
                        timing_source=t)[0].pieces[0].end, 6)
       for t in ("asr", "captions")] == [1.75, 1.4])
_bad_plan, _, _logged = _plan_with(PromoDraft(
    [DraftPiece(1.0, "c d e"), DraftPiece(1.0, "c d e"), DraftPiece(1.0, "zzz")]))
check("a bad piece is kept and named",
      [p.problem for p in _bad_plan.pieces] == [None, "overlap", "unmatched"])
check("each problem and the missed length are logged by number and reason",
      len(_logged) == 3 and "piece 2" in _logged[0] and "overlap" in _logged[0]
      and "piece 3" in _logged[1] and "unmatched" in _logged[1] and "short" in _logged[2],
      str(_logged))
check("and no log line quotes the words",
      not any(t in line for line in _logged for t in ("c d e", "zzz")), str(_logged))
check("a promo on target logs nothing", _plan_with(_good, seconds=3)[2] == [])
check("a text is cut at a word, or inside one only when it is a single long word",
      [promo.fit_text(t, 7) for t in
       ("one two", "one two three", "one twos", "abcdefghij", " a\n b\u2028c ", "")]
      == ["one two", "one two", "one", "abcdefg", "a b c", ""])


def _texts(hook, accent, title="T", quote="a b"):
    saved = select.pick_promo
    select.pick_promo = lambda *a, **k: PromoDraft([DraftPiece(0.0, quote)], hook, accent)
    try:
        p = pipeline.plan_promo(ws, 20, title)
    finally:
        select.pick_promo = saved
    return p


_long = _texts("word " * 30 + "end", "end", "title " * 60, "a b " + "z" * 900)
check("the hook, the title and a quote are held to what the API and the service accept",
      len(_long.hook) == 79 and _long.hook.endswith("word")
      and len(_long.episode_title) == 197 and len(_long.pieces[0].quote) <= 500,
      f"{len(_long.hook)} {len(_long.episode_title)} {len(_long.pieces[0].quote)}")
check("an accent the cut took away is dropped", _long.hook_accent == "")
check("one still in the hook is kept",
      _texts("word " * 30, "word word").hook_accent == "word word")

_edited = PromoPlan(
    [Piece(1.05, 2.3, "c d e", "problem", True, problem="unmatched"),
     Piece(None, None, "zzz", "turn", problem=None),
     Piece(0.1, 0.8, "a b", problem="overlap")],
    hook="h", hook_accent="ha", badge="b", cta="c", cta_accent="ca",
    episode_title="t", length_label="9:03")
_before = promo_to_dict(_edited)
_again = pipeline.replan_promo(_edited, ws, "asr")
check("a hand-typed time is moved onto the words",
      _near((_again.pieces[0].start, _again.pieces[0].end),
            promo.cut(1.05, 2.3, ws, tail=0.35))
      and _again.pieces[0].start != 1.05)
check("problems are worked out again, and a piece without times stays unmatched",
      [p.problem for p in _again.pieces] == [None, "unmatched", None])
check("nothing else on the plan changes",
      [(p.quote, p.role, p.beat) for p in _again.pieces]
      == [(p.quote, p.role, p.beat) for p in _edited.pieces]
      and {**promo_to_dict(_again), "pieces": 0} == {**_before, "pieces": 0})
check("the plan handed in is left alone", promo_to_dict(_edited) == _before)
check("re-planning is idempotent", pipeline.replan_promo(_again, ws, "asr") == _again)
check("and leaves a fresh plan where it was",
      pipeline.replan_promo(_bad_plan, ws, "asr") == _bad_plan)
_clash = pipeline.replan_promo(PromoPlan([Piece(1.0, 2.3), Piece(1.6, 2.3)]), ws, "asr")
check("an overlap an edit made is flagged",
      [p.problem for p in _clash.pieces] == [None, "overlap"])

section("promo render: holds, starts and re-timed words")
from qatf.core.errors import PromoNotReady  # noqa: E402
from qatf.pipeline import promo_render  # noqa: E402

# 2, 3, 1.5 and 1 seconds, played out of the episode's order
_four = [Piece(10.0, 12.0), Piece(30.0, 33.0, beat=True), Piece(20.0, 21.5), Piece(40.0, 41.0)]
_holds = promo_render.holds_for(_four)
check("the beat and the last piece hold", _holds == [0, 0.9, 0, 0.4], str(_holds))
check("a beat that is also last holds once, for the longer time",
      promo_render.holds_for([*_four[:1], *_four[2:], _four[1]]) == [0, 0, 0, 0.9])
check("no pieces, no holds", promo_render.holds_for([]) == [])
_starts = promo_render.starts_for(_four, _holds)
check("each piece starts after the ones before it and their holds",
      _near(_starts, [0, 2.0, 5.9, 7.4]), str(_starts))
_pw = [Word("p1", 10.2, 11.0), Word("", 11.1, 11.3), Word("كـ", 11.4, 11.5),
       Word("next", 11.99, 12.3), Word("p3", 20.1, 21.0),
       Word("p2", 30.0, 30.4), Word("p2b", 32.5, 33.005), Word("p4", 40.2, 40.8)]
_rt = promo_render.retime(_pw, _four, _holds)
check("words follow the pieces' order, without the blank and the neighbour's",
      [w.text for w in _rt] == ["p1", "كـ", "p2", "p2b", "p3", "p4"], str(_rt))
check("the second piece's first word starts where the first piece ends",
      _near([_rt[2].start], [2.0]))
check("no word reaches into a hold",
      all(any(s - 1e-9 <= w.start <= w.end <= s + (p.end - p.start) + 1e-9
              for s, p in zip(_starts, _four, strict=True)) for w in _rt)
      and _near([_rt[3].end], [5.0]))
check("the transcript itself is not re-timed", _pw[0] == Word("p1", 10.2, 11.0))

section("promo render: the ffmpeg commands")
_pwork = Path(tempfile.mkdtemp())
_PP = promo_render.promo_paths(_pwork, _pwork / "clips", 4)
check("every intermediate file is in <work>/promo, and only the promo is outside",
      all(p.parent == _pwork / "promo" for p in [
          *_PP.pieces_video, *_PP.pieces_voice, _PP.video, _PP.voice, _PP.first_frame,
          _PP.thumb, _PP.motion, _PP.sfx, _PP.part])
      and _PP.out == _pwork / "clips" / "promo.mp4")
_every = [*_PP.pieces_video, *_PP.pieces_voice, _PP.video, _PP.voice, _PP.first_frame,
          _PP.thumb, _PP.motion, _PP.sfx, _PP.part]
check("no two of them share a name",
      len(set(_every)) == 15 and len(_PP.pieces_video) == len(_PP.pieces_voice) == 4)

_fps = 30000 / 1001


def _piece_cmds(i, piece=None, hold=None, **kw):
    kw = {"mode": "crop", "out_size": (1512, 2688), "x0": None, "cmd_path": None,
          "gpu": False, "at": _starts[i], "fps": _fps, **kw}
    return promo_render.piece_cmds(_vid, piece or _four[i], i, _PP,
                                   hold=_holds[i] if hold is None else hold, **kw)


def _arg(cmd, flag):
    return cmd[cmd.index(flag) + 1]


_pv, _pa = _piece_cmds(1)
_pv0, _pa0 = _piece_cmds(0)
check("a piece is cut before it is decoded, video and voice",
      all(c.index("-ss") < c.index("-t") < c.index("-i") for c in (_pv, _pa)))
_trims = [re.search(r"trim=end_frame=(\d+),tpad=stop_mode=clone:stop=-1,trim=end_frame=(\d+)",
                    _arg(c, "-filter_complex")).groups() for c in (_pv, _pv0)]
check("a piece is frozen on its last spoken frame until the timeline ends it",
      _trims == [("90", "117"), ("60", "60")], str(_trims))
check("frames are counted from the piece's start, at the source's own rate",
      "fps=fps=30000/1001:start_time=0,trim" in _arg(_pv, "-filter_complex"))
check("the piece is drawn at the size asked for",
      "scale=1512:2688" in _arg(_pv, "-filter_complex"))
check("the piece is H.264 at the prepared quality, muted, at its own rate",
      "libx264" in _pv and _arg(_pv, "-crf") == "14" and _arg(_pv, "-g") == "15"
      and "-an" in _pv and "-r" not in _pv and _pv.count("bt709") == 3)
check("the voice fades at both ends and is silent through the hold",
      _arg(_pa, "-af") == ("afade=t=in:d=0.008,afade=t=out:st=2.992000:d=0.008,"
                              "apad=whole_dur=3.900000"),
      _arg(_pa, "-af"))
check("a voice with no hold is as long as its piece",
      _arg(_pa0, "-af").endswith("apad=whole_dur=2.000000"))
check("the voice is 48 kHz PCM, and not normalised piece by piece",
      _arg(_pa, "-ar") == "48000" and "pcm_s16le" in _pa and "loudnorm" not in " ".join(_pa))
check("each command ends with its own piece's file",
      (_pv[-1], _pa[-1]) == (str(_PP.pieces_video[1]), str(_PP.pieces_voice[1])))
check("on the card only the video changes",
      "h264_nvenc" in _piece_cmds(1, gpu=True)[0] and _piece_cmds(1, gpu=True)[1] == _pa)
_ptrack = _arg(_piece_cmds(0, mode="track", cmd_path=Path("w/p.cmd"), x0=438)[0],
               "-filter_complex")
check("track mode passes its crop path and start through",
      "sendcmd=f='w/p.cmd'" in _ptrack and "x=438" in _ptrack)


def _frames(cmd, rate):
    """How many frames a piece ends up with: its speech, plus what `tpad` adds, cut at
    the last `trim`, which cannot add one."""
    graph = _arg(cmd, "-filter_complex")
    spoken, total = (int(n) for n in re.findall(r"trim=end_frame=(\d+)", graph))
    pad = re.search(r"tpad=stop_mode=clone:(stop|stop_duration)=([-\d.]+)", graph)
    if pad is None:
        return min(total, spoken)
    if pad[1] == "stop":
        return total if pad[2] == "-1" else min(total, spoken + int(pad[2]))
    return min(total, spoken + int(float(pad[2]) * rate + 0.5))


# The joined video must never be more than half a frame from the voice. Rounded
# piece by piece the errors add up, so this checks every join, not one length.
_worst = 0.0
for _seed in range(200):
    _rr = _random.Random(_seed)
    _rate = _rr.choice([24000 / 1001, 25.0, _fps, 30.0, 48.0, 50.0, 60000 / 1001])
    _seven = [Piece(_a := _rr.uniform(0, 500), _a + _rr.uniform(0.5, 6), beat=k == 4)
              for k in range(7)]
    _h = promo_render.holds_for(_seven)
    _at = promo_render.starts_for(_seven, _h)
    _sum = 0
    for _k, _p in enumerate(_seven):
        _sum += _frames(promo_render.piece_cmds(
            _vid, _p, 0, _PP, mode="crop", out_size=(108, 192), hold=_h[_k], x0=None,
            cmd_path=None, gpu=False, at=_at[_k], fps=_rate)[0], _rate)
        _worst = max(_worst, abs(_sum / _rate - (_at[_k] + _p.end - _p.start + _h[_k])) * _rate)
check("over seven pieces the video is never half a frame from the voice",
      0.25 < _worst <= 0.501, f"{_worst:.3f} frames")
_h48 = [Piece(1.0, 1.0 + 2.0083, beat=k == 0) for k in range(3)]
_n48 = [_frames(promo_render.piece_cmds(
    _vid, p, 0, _PP, mode="crop", out_size=(108, 192), hold=h, x0=None, cmd_path=None,
    gpu=False, at=at, fps=48.0)[0], 48.0) for p, h, at in zip(
        _h48, promo_render.holds_for(_h48),
        promo_render.starts_for(_h48, promo_render.holds_for(_h48)), strict=True)]
check("a hold that is not a whole number of frames is not cut short", _n48 == [140, 96, 116],
      str(_n48))

_join = promo_render.join_cmds(_PP)
check("the join is the video, the voice and the first frame",
      [c[-1] for c in _join] == [str(_PP.video), str(_PP.voice), str(_PP.first_frame)])
check("the videos are joined without encoding them again",
      _arg(_join[0], "-f") == "concat" and _arg(_join[0], "-c") == "copy"
      and "-r" not in _join[0])
check("the whole voice is normalised, once",
      " ".join(" ".join(c) for c in _join).count("loudnorm=I=-16:TP=-1.5") == 1
      and "loudnorm" in " ".join(_join[1]))
check("the lists name the pieces in order, by file name only",
      [Path(_arg(c, "-i")).read_text(encoding="utf-8").splitlines() for c in _join[:2]]
      == [[f"file '{p.name}'" for p in ps] for ps in (_PP.pieces_video, _PP.pieces_voice)])
check("the first frame is the first piece's",
      _arg(_join[2], "-i") == str(_PP.pieces_video[0]) and _arg(_join[2], "-frames:v") == "1")

_pkw = dict(duration=13.8, codec="h265", preset="slow", crf=22, reencode=False)
_pd = promo_render.deliver_cmd(_PP, **_pkw)
_pdj = " ".join(_pd)
check("deliver mixes the voice and the sounds, with nothing ducked",
      [_pd[i + 1] for i, a in enumerate(_pd) if a == "-i"]
      == [str(_PP.motion), str(_PP.voice), str(_PP.sfx)]
      and "amix=inputs=2:normalize=0" in _pdj and "sidechaincompress" not in _pdj)
check("the mix ends in a limiter that adds no delay and no gain",
      "duration=first,alimiter=limit=0.84:level=0:latency=1" in _pdj)
check("and a Finished clip's sound has none", "alimiter" not in " ".join(finish.deliver_cmd(
    finish.clip_paths(_pwork, _pwork, "01-x"), duration=5, codec="h265", preset="medium",
    crf=20, reencode=False, music=True)))
check("the voice is padded to the video and the file pinned to it",
      "apad=whole_dur=13.800" in _pdj and _arg(_pd, "-t") == "13.800")
check("the promo is copied, tagged hvc1 and BT.709, and written among the intermediates",
      _arg(_pd, "-c:v") == "copy" and "-tag:v hvc1" in _pdj and _pdj.count("bt709") == 3
      and _pd[-1] == str(_PP.part))
check("only H.265 is tagged hvc1",
      "hvc1" not in promo_render.deliver_cmd(_PP, **{**_pkw, "codec": "h264"})
      and promo_render.deliver_cmd(_PP, **{**_pkw, "reencode": True}).count("hvc1") == 1)

section("promo render: what may be rendered")
check("the search hint names the handle, else the show, else nothing",
      [promo_render.search_text(h, s, "ltr") for h, s in
       (("@me", "The Show"), (None, "The Show"), (" ", "The Show"), (None, None), ("", " "))]
      == ["Search YouTube: @me", *["Search YouTube: The Show"] * 2, "", ""])
check("and reads in the promo's language",
      promo_render.search_text("@me", None, "rtl") == "ابحث على يوتيوب: @me")


def _rplan(pieces):
    """A plan with nothing wrong around its pieces."""
    return PromoPlan(pieces, episode_title="T", badge="b", cta="c")


def _refusal(pieces, words=_pw, series="The Show", handle=None, title=""):
    try:
        promo_render.check_renderable(_dc.replace(_rplan(pieces), episode_title=title), words,
                                      series=series, handle=handle)
    except PromoNotReady as exc:
        return str(exc)
    return ""


_NOTHING = ("the end card gives nothing to search for: add a title, a show name or a "
            "channel handle")
check("a promo with only a show name is ready", _refusal(_four) == "")
check("so is one with only a title, or only a handle",
      _refusal(_four, series=None, title="T") == ""
      and _refusal(_four, series=None, handle="@me") == "")
check("no pieces is refused", _refusal([]) == "the promo has no pieces")
check("an unplaced piece is refused",
      _refusal([*_four, Piece(None, None, "q", problem="unmatched")])
      == "piece 5 is not placed")
_blank = [Word("", w.start, w.end) if w.text == "p3" else w for w in _pw]
check("a piece whose only word was edited away is refused",
      _refusal(_four, _blank)
      == "piece 3 has no words left in it")
check("so is a piece with no length",
      _refusal([Piece(5.0, 5.0)], [Word("x", 5.0, 5.0)]) == "piece 1 has no words left in it")
_TOO_LONG = "the promo is longer than 120 seconds: shorten a piece or leave one out"
check("a promo longer than the service draws is refused, holds included",
      _refusal([Piece(10.0, 130.0)]) == _TOO_LONG and _refusal([Piece(10.0, 129.5)]) == "")
check("so is one with no end at all",
      _refusal([Piece(10.0, float("inf"))]) == _TOO_LONG)
check("more pieces than the service draws are refused",
      _refusal(_four[:1] * 15) == "the promo has more than 14 pieces"
      and _refusal(_four[:1] * 14) == "")
check("a second beat is refused",
      _refusal([_four[1], _four[0], _four[1]]) == "only one piece can be the beat")
check("nothing to search for is refused, and blanks are nothing",
      _refusal(_four, series=" ", handle="", title=" ") == _NOTHING)

section("promo render: the manifest")
_pplan = PromoPlan(_four, hook="an app for $20?", hook_accent="$20", badge="b",
                   cta="Watch the full episode on YouTube", cta_accent="on YouTube",
                   episode_title="الحلقة الأولى", length_label="9:03")
_mkw = dict(paths=_PP, root=_pwork, fps=_fps, holds=_holds,
            face={"x": 0.5, "y": 0.3, "source": "default"}, series="The Show", handle="@me",
            thumbnail=False, scale=1.0, codec="h265", crf=20, preset="medium",
            timing_source="asr")
_pm = promo_render.build_manifest(_pplan, _pw, **_mkw)
_KEYS = {"version", "template", "video", "audio", "output", "sfx", "frame", "fps", "duration",
         "words", "timing_source", "cuts", "holds", "face", "direction", "series", "hook",
         "hook_accent", "hook_direction", "badge", "cta", "cta_accent", "episode_title",
         "title_direction", "length_label", "search", "scale", "codec", "crf", "preset"}
check("the manifest has the contract's fields and no others", set(_pm) == _KEYS,
      str(set(_pm) ^ _KEYS))
check("it asks for the promo template",
      (_pm["template"], _pm["version"]) == ("promo", finish.MANIFEST_VERSION))
check("its files are relative to the shared folder",
      [_pm[k] for k in ("video", "audio", "frame", "output", "sfx")]
      == [p.relative_to(_pwork).as_posix() for p in
          (_PP.video, _PP.voice, _PP.first_frame, _PP.motion, _PP.sfx)]
      and _pm["output"].endswith(".mp4") and _pm["sfx"].endswith(".wav"))
check("the length is speech and holds to the nearest frame, without the end card",
      _pm["duration"] == round(264 / _fps, 3) == 8.809, str(_pm["duration"]))
check("the cuts say where each piece starts and which is the beat",
      _pm["cuts"] == [{"at": 0.0, "beat": False}, {"at": 2.002, "beat": True},
                      {"at": 5.906, "beat": False}, {"at": 7.407, "beat": False}]
      and _pm["holds"] == [0.0, 0.9, 0.0, 0.4], str(_pm["cuts"]))
check("words are in promo time, and a stutter is not captioned",
      _pm["words"][:3] == [{"text": "p1", "start": 0.2, "end": 1.0, "caption": True},
                           {"text": "كـ", "start": 1.4, "end": 1.5, "caption": False},
                           {"text": "p2", "start": 2.002, "end": 2.4, "caption": True}],
      str(_pm["words"][:3]))
check("the accents are the texts' own characters",
      (_pm["hook_accent"], _pm["cta_accent"]) == ("$20?", "on YouTube"))
check("an accent that is not in its text colours nothing",
      promo_render.build_manifest(
          _dc.replace(_pplan, hook_accent="zzz"), _pw, **_mkw)["hook_accent"]
      == "")
check("each text has its own direction",
      [_pm[k] for k in ("direction", "hook_direction", "title_direction")]
      == ["ltr", "ltr", "rtl"])
check("the end card's hint is the handle", _pm["search"] == "Search YouTube: @me")
_LABEL = "the length label must look like 9:03 or 1:02:03, or be left empty"


def _with_label(label):
    try:
        promo_render.check_renderable(_dc.replace(_pplan, length_label=label), _pw,
                                      series="S", handle=None)
    except PromoNotReady as exc:
        return str(exc)
    return ""


check("a length label the service would refuse is refused",
      [_with_label(x) for x in ("9:03", "1:02:03", "", "9 min", "9:03\n", "123:00")]
      == ["", "", "", _LABEL, _LABEL, _LABEL])
_CAPS = {"hook": K.PROMO_HOOK_MAX, "badge": K.PROMO_BADGE_MAX, "cta": K.PROMO_CTA_MAX,
         "episode_title": K.PROMO_TITLE_MAX, "series": K.PROMO_SERIES_MAX}


def _with_text(field, text):
    """What `check_renderable` says about a plan with `text` in one field."""
    plan = _pplan if field == "series" else _dc.replace(_pplan, **{field: text})
    try:
        promo_render.check_renderable(plan, _pw, handle="@me",
                                      series=text if field == "series" else "S")
    except PromoNotReady as exc:
        return str(exc)
    return ""


for _field, _cap in _CAPS.items():
    check(f"a {_field} the service would refuse is refused, by name and without its text",
          [_with_text(_field, "\u0645" * n) for n in (_cap, _cap + 1)]
          == ["", f"the promo's {_field} is longer than {_cap} characters"])
for _field, _names in (("badge", "header's label"), ("cta", "end card's line")):
    check(f"a promo without its {_field} is refused, and the reason says which",
          all(_names in _with_text(_field, t) and _field in _with_text(_field, t)
              for t in ("", " \n")), _with_text(_field, ""))
check("a hook may be left out", _with_text("hook", "") == "")
check("an accent has no limit of its own: only its run in the text is sent",
      _with_text("hook_accent", "z" * 500) == _with_text("cta_accent", "z" * 500) == ""
      and promo_render.build_manifest(_dc.replace(_pplan, hook_accent="z" * 500), _pw,
                                      **_mkw)["hook_accent"] == "")
try:
    promo_render.build_manifest(PromoPlan([Piece(10.0, 129.6)]), _pw,
                                **{**_mkw, "fps": 60000 / 1001, "holds": [0.4]})
    _over = ""
except PromoNotReady as _exc:
    _over = str(_exc)
check("and so is a promo whose last frame is what makes it too long", _over == _TOO_LONG, _over)
_mjs = Path(__file__).resolve().parents[2] / "qatf-motion/src/promo-manifest.mjs"
if _mjs.is_file():                      # the backend's own image does not hold it
    _js = _mjs.read_text(encoding="utf-8")
    _limits = [int(re.search(rf"const {n} = (\d+);", _js)[1])
               for n in ("MAX_PROMO", "MAX_CUTS", "MAX_HOLD")]
    check("the limits are the service's own",
          _limits[:2] == [K.PROMO_MAX_SECONDS, K.PROMO_MAX_PIECES]
          and max(K.BEAT_HOLD, K.LAST_HOLD) <= _limits[2], str(_limits))
    _js_caps = dict(re.findall(r"(\w+): (\d+)", re.search(r"TEXT_LIMITS = \{(.*?)\}", _js)[1]))
    check("and so are the longest texts",
          {f: int(_js_caps[f]) for f in _CAPS} == _CAPS, str(_js_caps))
check("a thumbnail is named only when there is one",
      promo_render.build_manifest(_pplan, _pw, **{**_mkw, "thumbnail": True})["thumbnail"]
      == _PP.thumb.relative_to(_pwork).as_posix())
check("the manifest is JSON", json.loads(json.dumps(_pm)) == _pm)
raises("a codec the service cannot draw is refused", finish.FinishOptionInvalid,
       promo_render.build_manifest, _pplan, _pw, **{**_mkw, "codec": "vp9"})


def _js_frame(t, rate):
    """`onFrame` in promo-schedule.mjs, as a frame number: JavaScript rounds half up."""
    return math.floor(t * rate + 0.5)


# The template changes zoom and caption on the frame it works out from `cuts`; the
# picture changes on the one `piece_cmds` cut. Times on 10 ms steps give real ties.
_off, _strays, _ties = [], 0, 0
for _seed in range(400):
    _rr = _random.Random(_seed)
    _rate = _rr.choice([24000 / 1001, 25.0, _fps, 30.0, 48.0, 50.0, 60000 / 1001])
    _digits = _rr.choice([2, 2, 6])
    _seven = [Piece(_a := round(k * 10 + _rr.uniform(0, 3), _digits),
                    round(_a + _rr.uniform(0.5, 6), _digits), beat=k == 4) for k in range(7)]
    # a word on each piece's very first instant, as a caption track gives, and some
    # of them over before the frame the piece is cut on
    _w7 = [Word(f"w{k}", p.start, p.start + _rr.choice([0.3, 0.004]))
           for k, p in enumerate(_seven)]
    _h, _sum, _cut_on = promo_render.holds_for(_seven), 0, []
    for _p, _hold, _at in zip(_seven, _h, promo_render.starts_for(_seven, _h), strict=True):
        _cut_on.append(_sum)
        _ties += _at * _rate % 1 == 0.5
        _sum += _frames(promo_render.piece_cmds(
            _vid, _p, 0, _PP, mode="crop", out_size=(108, 192), hold=_hold, x0=None,
            cmd_path=None, gpu=False, at=_at, fps=_rate)[0], _rate)
    _m7 = promo_render.build_manifest(PromoPlan(_seven), _w7,
                                      **{**_mkw, "fps": _rate, "holds": _h})
    _told = [_js_frame(c["at"], _rate) for c in _m7["cuts"]]
    if _told != _cut_on or _js_frame(_m7["duration"], _rate) != _sum:
        _off.append(_seed)
    # `pieceOf` in promo-schedule.mjs: by its start, unless it is over by the cut
    _strays += sum(_js_frame(w["start"], _rate) < f or (f > 0 and w["end"] <= c["at"])
                   for w, f, c in zip(_m7["words"], _told, _m7["cuts"], strict=True))
check("the template changes piece on the very frame ffmpeg cut", not _off and _ties > 20,
      f"{len(_off)} promos off, {_ties} ties")
check("and a piece's first word is never told to be in the piece before", _strays == 0,
      str(_strays))
try:
    promo_render.build_manifest(
        PromoPlan([Piece(10.0, 12.0), Piece(20.1, 20.105), Piece(40.0, 41.0)]),
        [*_pw, Word("tiny", 20.1, 20.105)], **{**_mkw, "holds": [0, 0, 0.4]})
    _tiny = ""
except PromoNotReady as _exc:
    _tiny = str(_exc)
check("a piece shorter than one frame is refused, by number",
      _tiny == "piece 2 is shorter than one frame", _tiny)

section("promo render: start to finish")
_rroot = Path(tempfile.mkdtemp())
_rwork, _rclips = _rroot / "job", _rroot / "job" / "clips"
_rout = _rclips / "promo.mp4"
_rthumb = _rroot / "thumbnail.jpg"
_rthumb.write_bytes(b"jpeg")
_ropts = promo_render.PromoOptions(mode="crop", codec="h265", preset="medium", crf=20,
                                   resolution="1080p", series="The Show", handle=None,
                                   timing_source="asr", src=(1920, 1080))


class _Render:
    """`render_promo` with ffmpeg, the detector and the service faked."""

    def __init__(self, *, ready=True, fail=None, drawn=True, short=None, card=(),
                 at_run=None, faces=(), source=100.0, long=None):
        self.cmds, self.manifests, self.progress = [], [], []
        self.ready, self.fail, self.drawn, self.short = ready, fail, drawn, short
        self.card, self.at_run, self.faces = list(card), at_run, list(faces)
        self.thumb, self.source, self.long = None, source, long

    def run(self, cmd, quiet=True, on_output=None):
        self.cmds.append(cmd)
        if self.at_run:
            self.at_run(cmd)
        if "h264_nvenc" in cmd and self.card and not self.card.pop(0):
            raise errors.CommandFailed("command failed\nno room on the card")
        Path(cmd[-1]).write_bytes(b"made")

    def length(self, path):
        """What ffprobe would say: right, unless `short` names a piece with no picture
        in it, or the join."""
        name = Path(path).name
        if name == "in.mov":
            return self.source
        frames = [60, 117, 45, 42]            # _four at 29.97
        if name == "video.mp4":
            return (sum(frames) - (40 if self.short == "join" else 0)) / _fps
        number = int(name[6:8])
        if number == self.long:
            return frames[number - 1] / _fps + 1
        return None if number == self.short else frames[number - 1] / _fps

    def draw(self, url, manifest, *, on_progress=None, should_stop=None, timeout=0):
        self.manifests.append(manifest)
        here = [k for k in ("video", "audio", "frame", "thumbnail")
                if k in manifest and (_rroot / manifest[k]).is_file()]
        self.here = here
        if "thumbnail" in manifest:
            self.thumb = (_rroot / manifest["thumbnail"]).read_bytes()
        on_progress(1.0)
        on_progress(manifest["duration"] + 4)
        (_rroot / manifest["output"]).write_bytes(b"half")
        if self.fail:
            raise self.fail
        if self.drawn:
            (_rroot / manifest["sfx"]).write_bytes(b"sfx")
        return motion.MotionResult(video=manifest["output"], bed=None, phrases=[])

    def face(self, video, clip, work, *, mode, src):
        return (self.faces.pop(0) if self.faces
                else {"x": 0.5, "y": 0.36, "source": "default"})

    def go(self, plan=None, *, old=True, **kw):
        """The error it raised, or None. An earlier promo is there unless `old=False`."""
        _rclips.mkdir(parents=True, exist_ok=True)
        _rout.unlink(missing_ok=True)
        if old:
            _rout.write_bytes(b"old")
        kw = {"root": _rroot, "url": "http://motion:3001", "opts": _ropts,
              "thumbnail": None, **kw}
        fakes = [(promo_render, "run", self.run), (encode, "run", self.run),
                 (promo_render, "probe_fps", kw.pop("fps", lambda p: _fps)),
                 (promo_render, "probe_duration", self.length),
                 (motion, "render", self.draw),
                 (motion, "probe_ready", lambda url: self.ready),
                 (finish, "face_centre", self.face)]
        saved = [(m, n, getattr(m, n)) for m, n, _ in fakes]
        for m, n, fake in fakes:
            setattr(m, n, fake)
        self.result = None
        try:
            self.result = promo_render.render_promo(
                Path("in.mov"), plan or _pplan, _pw, _rclips, _rwork,
                on_progress=lambda *a: self.progress.append(a), **kw)
        except Exception as exc:                      # noqa: BLE001
            return exc
        finally:
            for m, n, real in saved:
                setattr(m, n, real)

    @property
    def wrote(self):
        return [Path(c[-1]).name for c in self.cmds]


def _left():
    return [p.name for p in (_rwork / "promo").rglob("*")]


_r = _Render()
_err = _r.go()
check("a promo is cut piece by piece, joined, drawn and delivered, in that order",
      _err is None and _r.result == _rout and _rout.read_bytes() == b"made"
      and _r.wrote == [*(f"piece-{n:02d}.{x}" for n in range(1, 5) for x in ("mp4", "wav")),
                       "video.mp4", "voice.wav", "first.jpg", "delivered.mp4"], repr(_err))
_seen = []
_Render(at_run=lambda cmd: _seen.append(
    (Path(cmd[-1]).parent == _rwork / "promo", list(_rclips.iterdir())))).go()
check("nothing unfinished is ever in the clips folder, where any file can be downloaded",
      _seen and all(s == (True, []) for s in _seen)
      and [p.name for p in _rclips.iterdir()] == ["promo.mp4"], str(_seen[-1:]))

# The CLI's -o can be on another disk than its work folder, where a rename fails.
_real_replace, _real_copy, _moves = os.replace, promo_render.shutil.copyfile, []


def _two_disks(src, dst):
    if Path(src).parent != Path(dst).parent:
        raise OSError(errno.EXDEV, "Invalid cross-device link")
    _moves.append((Path(src).name, _rout.exists()))
    _real_replace(src, dst)


def _disk_full(src, dst, **kw):
    Path(dst).write_bytes(b"half")
    raise OSError(errno.ENOSPC, "No space left on device")


def _in_use(src, dst):
    raise PermissionError(errno.EACCES, "in use")


try:
    os.replace = _two_disks
    _err = _Render().go()
    check("on another disk it is copied beside the promo, then renamed whole",
          _err is None and _rout.read_bytes() == b"made" and len(_moves) == 1
          and _moves[0][0].startswith(".") and _moves[0][1] is False
          and [p.name for p in _rclips.iterdir()] == ["promo.mp4"], f"{_err!r} {_moves}")
    promo_render.shutil.copyfile = _disk_full
    _err = _Render().go()
    check("a copy that breaks half way leaves nothing",
          getattr(_err, "errno", 0) == errno.ENOSPC and list(_rclips.iterdir()) == [],
          repr(_err))
    promo_render.shutil.copyfile = _real_copy
    os.replace = _in_use
    _err = _Render().go()
    check("any other failure to rename is not answered with a copy",
          type(_err) is PermissionError and list(_rclips.iterdir()) == [], repr(_err))
finally:
    os.replace, promo_render.shutil.copyfile = _real_replace, _real_copy
_r = _Render()
_r.go()
check("the service was asked for a promo, once, with every file it reads there",
      [m["template"] for m in _r.manifests] == ["promo"]
      and _r.here == ["video", "audio", "frame"])
check("a manifest without a thumbnail has no such field", "thumbnail" not in _r.manifests[0])
check("the pieces are drawn large enough for the closest zoom",
      "scale=1512:2688" in _arg(_r.cmds[0], "-filter_complex"))
check("the pieces are cut at the source's own rate",
      "fps=fps=30000/1001" in _arg(_r.cmds[0], "-filter_complex"))
check("the file delivered is the speech, its holds and the end card",
      _arg(_r.cmds[-1], "-t") == "13.809")
check("progress is held to the speech and its holds",
      _r.progress == [(1.0, 8.809), (8.809, 8.809)], str(_r.progress))
check("nothing is left in <work>/promo", _left() == [])

_r = _Render()
_r.go(thumbnail=_rthumb)
check("the thumbnail reaches the service as a copy among the promo's own files",
      _r.manifests[0]["thumbnail"] == "job/promo/thumb.jpg" and _r.thumb == b"jpeg"
      and _left() == [] and _rthumb.read_bytes() == b"jpeg")

_r = _Render(faces=[{"x": 0.2, "y": 0.3, "source": "detected"},
                    {"x": 0.5, "y": 0.36, "source": "default"},
                    {"x": 0.4, "y": 0.5, "source": "cached"},
                    {"x": 0.3, "y": 0.4, "source": "detected"}])
_r.go()
check("the face is the middle one of those found, and a piece without one has no say",
      _r.manifests[0]["face"] == {"x": 0.3, "y": 0.4, "source": "detected"},
      str(_r.manifests[0]["face"]))


def _refused(label, kind, text="", plan=None, stop=None, ready=True, source=100.0, **kw):
    r = _Render(ready=ready, source=source)
    exc = r.go(plan, should_stop=stop, **kw)
    check(f"{label}: refused, nothing run, and the promo already there is kept",
          type(exc) is kind and text in str(exc) and r.cmds == [] and r.manifests == []
          and _rout.read_bytes() == b"old" and _left() == [], repr(exc))


def _too_fast(path):
    raise errors.FrameRateUnsupported("too fast")


_refused("the service not ready", MotionNotAvailable, "motion service", ready=False)
_refused("an unplaced piece", PromoNotReady, "piece 1",
         plan=_rplan([Piece(None, None, "q")]))
_refused("a stop already asked for", MotionStopped, stop=lambda: True)
_refused("a codec Finished refuses", finish.FinishOptionInvalid, "codec",
         opts=_dc.replace(_ropts, codec="vp9"))
_refused("a preset Finished refuses", finish.FinishOptionInvalid, "preset",
         opts=_dc.replace(_ropts, preset="quick"))
_refused("a reframe Finished refuses", finish.FinishOptionInvalid, "reframe",
         opts=_dc.replace(_ropts, mode="zoom"))
_refused("a source too fast for the template", errors.FrameRateUnsupported, fps=_too_fast)
_refused("files outside the shared folder", errors.MotionRootMismatch,
         root=Path(tempfile.mkdtemp()))
_refused("a thumbnail that is gone", PromoNotReady, "the thumbnail could not be read",
         thumbnail=_rroot / "gone.jpg")
check("and the reason does not say where it was", "gone.jpg" not in str(
    _Render().go(thumbnail=_rroot / "gone.jpg")))
_refused("a promo over the service's length", PromoNotReady, "longer than 120 seconds",
         plan=_rplan([_four[0], Piece(20.0, 141.0)]), source=500.0)
_refused("a promo with two beats", PromoNotReady, "only one piece can be the beat",
         plan=_rplan([_four[1], _four[1]]))
_refused("a promo that does not say where the episode is", PromoNotReady, "badge",
         plan=_dc.replace(_pplan, badge=" "))
_refused("a quality out of range", finish.FinishOptionInvalid, "crf: 0 to 51",
         opts=_dc.replace(_ropts, crf=52))
_refused("a piece that starts past the end of the source", PromoNotReady,
         "piece 4 is past the end of the video", source=39.0)
_refused("one that starts after its last frame", PromoNotReady,
         "piece 4 is past the end of the video", source=40.01)
check("a piece that only runs past the end is not refused",
      _Render(source=40.5).go() is None)
check("nor is any when the source's length is not known", _Render(source=None).go() is None)


def _failed(label, kind, r, text="", ran_last=None, **kw):
    exc = r.go(**kw)
    check(f"{label}: it fails, with no promo and nothing left behind",
          type(exc) is kind and text in str(exc) and not _rout.exists() and _left() == []
          and (ran_last is None or r.wrote[-1] == ran_last), repr(exc))


_failed("the service cannot draw it", MotionFailed, _Render(fail=MotionFailed("no")), "no",
        "first.jpg")
_failed("a stop while it draws", MotionStopped, _Render(fail=MotionStopped("stop")), "",
        "first.jpg")
_failed("a service that wrote no sound", MotionFailed, _Render(drawn=False), "", "first.jpg")


def _break_delivery(cmd):
    if Path(cmd[-1]).name == "delivered.mp4":
        Path(cmd[-1]).write_bytes(b"half")
        raise errors.CommandFailed("disk full")


_failed("a delivery that breaks half way", errors.CommandFailed,
        _Render(at_run=_break_delivery))
check("and the half that was written is gone too", list(_rclips.iterdir()) == [])
_cleared = []
_r = _Render(at_run=lambda cmd: _cleared.append("ran"))
_r.go(on_cleared=lambda: _cleared.append(_rout.exists()))
check("the caller hears that the earlier promo is gone, before the first cut",
      _cleared[:2] == [False, "ran"] and _cleared.count(False) == 1, str(_cleared[:2]))
_cleared.clear()
_Render(ready=False).go(on_cleared=lambda: _cleared.append(1))
check("and hears nothing when the render is refused", _cleared == [])
_r = _Render()
_failed("a stop between two pieces", MotionStopped, _r, "", "piece-01.wav",
        should_stop=lambda: len(_r.cmds) >= 2)
_r = _Render(short=3)
_failed("a piece past the end of the video", PromoNotReady, _r,
        "piece 3 is past the end of the video", "piece-04.wav")
_r2 = _Render(short="join")
_failed("a join that came out short", errors.CommandFailed, _r2, "not as long",
        "video.mp4")
_r3 = _Render(long=2)
_failed("a piece that came out too long is not called past the end", errors.CommandFailed,
        _r3, "piece 2 was not cut to its length", "piece-04.wav")
check("and nothing was drawn for any of them",
      _r.manifests == _r2.manifests == _r3.manifests == [])

_saved_device = os.environ.get("QATF_ENCODER")
_saved_gpu = encode.gpu_encoder_works
os.environ["QATF_ENCODER"] = "auto"
encode.gpu_encoder_works = lambda: True
try:
    _r = _Render(card=[True, True, False, True])
    _err = _r.go()
finally:
    encode.gpu_encoder_works = _saved_gpu
    if _saved_device is None:
        del os.environ["QATF_ENCODER"]
    else:
        os.environ["QATF_ENCODER"] = _saved_device
_last = {Path(c[-1]).name: c for c in _r.cmds}
check("the pieces are joined as they are, so all are from one encoder: one the card "
      "could not take sends them all to the CPU",
      _err is None and all("libx264" in _last[f"piece-{n:02d}.mp4"] for n in range(1, 5))
      and _r.wrote.index("video.mp4") > max(
          i for i, n in enumerate(_r.wrote) if n.startswith("piece-")), repr(_err))

_saved_det = detect.detections_for
_asked = []


def _fake_detect(video, clips, work, *, tier):
    _asked.append((tier, [(c.start, c.end) for c in clips]))
    return [Detection(t=t / 4, cx=0.7, cy=0.4, w=0.1, h=0.2, score=0.9)
            for t in range(40, 48)], "yunet"


detect.detections_for = _fake_detect
try:
    _r = _Render()
    _err = _r.go(opts=_dc.replace(_ropts, mode="track", track_tier="fast"))
finally:
    detect.detections_for = _saved_det
_crops = [re.search(r":x=(\d+)", _arg(c, "-filter_complex"))[1]
          for c in _r.cmds if c[-1].endswith(".mp4") and "piece-" in c[-1]]
check("track follows the face in each piece, and centres one where there is none",
      _err is None and _asked == [("fast", [(p.start, p.end) for p in _four])]
      and len(_crops) == 4 and _crops[0] != _crops[1] == _crops[2] == "656",
      f"{_err!r} {_crops}")

section("promo: reading a plan file")
_good_file = {"pieces": [{"start": 1.0, "end": 2.3}, {"start": None, "end": None,
                                                       "quote": "zzz", "beat": True}],
              "hook": "h", "hook_accent": "", "badge": "b", "cta": "c", "cta_accent": "",
              "episode_title": "t", "length_label": "9:03"}


def _read(change=None, *, raw=None, piece=None):
    """The plan `read_plan` makes of a file, or the message it refuses it with."""
    data = json.loads(json.dumps(_good_file))
    data.update(change or {})
    data["pieces"][0].update(piece or {}) if piece else None
    path = _rroot / "in-plan.json"
    path.write_bytes(raw if raw is not None else json.dumps(data).encode())
    try:
        return promo.read_plan(path)
    except PromoNotReady as exc:
        return str(exc)


_rp = _read()
check("a plan file is read, and a piece added by hand needs only its times",
      isinstance(_rp, PromoPlan) and _rp.pieces[0] == Piece(1.0, 2.3)
      and _rp.pieces[1] == Piece(None, None, "zzz", beat=True) and _rp.badge == "b", str(_rp))
check("what a run writes is what the next one reads",
      _read(raw=json.dumps(promo_to_dict(_pplan), ensure_ascii=False).encode("utf-8"))
      == _pplan)
check("also a piece on a word with no length",
      getattr(_read(piece={"start": 2.3}), "pieces", [None])[0] == Piece(2.3, 2.3),
      str(_read(piece={"start": 2.3})))
check("a byte order mark, as Windows editors add, is no trouble",
      isinstance(_read(raw=b"\xef\xbb\xbf" + json.dumps(_good_file).encode()), PromoPlan))
for _label, _kw, _want in [
    ("not JSON", {"raw": b'{"pieces": [\n SECRET'}, "not valid JSON (line 2)"),
    ("an empty file", {"raw": b""}, "not valid JSON (line 1)"),
    ("nested too deep", {"raw": b"[" * 200_000}, "not valid JSON"),
    ("a number of 5000 digits", {"raw": b"1" * 5000}, "not valid JSON"),
    ("not text", {"raw": b"\xff\xfe\x00SECRET"}, "not UTF-8 text"),
    ("a clips plan", {"raw": b'[{"start": 1, "end": 2, "title": "SECRET"}]'},
     "a plan for clips"),
    ("a bare string", {"raw": b'"SECRET"'}, "not a promo plan"),
    ("no pieces", {"raw": b'{"hook": "SECRET"}'}, 'no "pieces"'),
    ("pieces that are not a list", {"change": {"pieces": "SECRET"}}, '"pieces" must be a list'),
    ("a piece that is not an object", {"change": {"pieces": ["SECRET"]}}, "piece 1 "),
    ("a piece with no end", {"change": {"pieces": [{"start": 1}]}}, 'piece 1 has no "end"'),
    ("a time as text", {"piece": {"start": "SECRET"}}, 'piece 1: "start" must be'),
    ("a time that is true", {"piece": {"end": True}}, 'piece 1: "end" must be'),
    ("a time that is not a number", {"piece": {"end": float("nan")}}, 'piece 1: "end" must be'),
    ("an endless time", {"piece": {"end": float("inf")}}, 'piece 1: "end" must be'),
    ("a time too large for a float", {"piece": {"end": 10 ** 400}}, 'piece 1: "end" must be'),
    ("a time before the start", {"piece": {"start": -1}}, 'piece 1: "start" must be'),
    ("a piece that ends first", {"piece": {"start": 5}}, "piece 1 ends before it starts"),
    ("a beat as text", {"piece": {"beat": "SECRET"}}, 'piece 1: "beat" must be'),
    ("a role that is a list", {"piece": {"role": ["SECRET"]}}, 'piece 1: "role" must be text'),
    ("a hook that is a number", {"change": {"hook": 5}}, '"hook" must be text'),
    ("half of an emoji", {"change": {"badge": "SECRET\ud83d"}}, '"badge" must be text'),
]:
    _got = _read(**_kw)
    check(f"{_label} is refused in plain words", isinstance(_got, str) and _want in _got
          and "SECRET" not in _got, str(_got)[:120])
check("every text is asked for, or a promo could lose its way to the episode",
      [_read(raw=json.dumps({k: v for k, v in _good_file.items() if k != f}).encode())
       for f in ("badge", "cta", "length_label")]
      == [f'the plan file has no "{f}"' for f in ("badge", "cta", "length_label")])
try:
    promo.read_plan(_rroot)
    _err = ""
except PromoNotReady as _exc:
    _err = str(_exc)
check("a folder is not a plan", _err == "the plan file could not be read", _err)

section("thumbnails: from a file of the user's, and the fetched original")
_ts = Path(tempfile.mkdtemp())
_mine = _ts / "mine.png"
_png = b"\x89PNG\r\n\x1a\n" + b"p" * 50
_mine.write_bytes(_png)
_saved_run, _saved_log = thumbnail.run, thumbnail.log
_tlog = []
thumbnail.log = _tlog.append
thumbnail.run = lambda cmd: Path(cmd[-1]).write_bytes(b"ours")
try:
    _kept = thumbnail.store_file(_mine, _ts / "source")
    check("the user's picture is stored as our own copy and left as it was",
          _kept == _ts / "source" / thumbnail.NAME and _kept.read_bytes() == b"ours"
          and _mine.read_bytes() == _png)
    thumbnail.run = lambda cmd: Path(cmd[-1]).write_bytes(b"again")
    check("naming our own stored copy does not encode it a second time",
          thumbnail.store_file(_kept, _ts / "source") == _kept
          and _kept.read_bytes() == b"ours")
    _big = _ts / "big.png"
    _big.write_bytes(_png + b"\0" * K.MAX_THUMBNAIL_BYTES)
    raises("a file over the limit is refused", errors.UploadTooLarge,
           thumbnail.store_file, _big, _ts / "source")
    raises("and one that cannot be read", errors.ThumbnailInvalid,
           thumbnail.store_file, _ts, _ts / "source")

    _orig = _ts / "source" / "source.webp"
    _orig.write_bytes(_png)
    thumbnail.keep_fetched(_orig, _ts / "source")
    check("a fetched picture never replaces a chosen one, and its original goes",
          _kept.read_bytes() == b"ours" and not _orig.exists())
    _orig.write_bytes(_png)
    try:
        _took = thumbnail.keep_fetched(_orig, _ts / "source", replace=True)
    except TypeError as _exc:
        _took = _exc
    check("unless the caller says that none was chosen", _took is True
          and _kept.read_bytes() == b"again" and not _orig.exists(), repr(_took))
    _kept.unlink()
    _orig.write_bytes(_png)
    thumbnail.keep_fetched(_orig, _ts / "source")
    check("with none chosen it is stored, and its original goes",
          _kept.read_bytes() == b"again" and not _orig.exists() and _tlog == [])
    _kept.unlink()
    _orig.write_bytes(b"not a picture")
    thumbnail.keep_fetched(_orig, _ts / "source")
    check("one that is no picture costs nothing but a line, and goes too",
          not _kept.exists() and not _orig.exists() and len(_tlog) == 1, str(_tlog))
finally:
    thumbnail.run, thumbnail.log = _saved_run, _saved_log

section("cli — a promo")
_a = _parse(["v.mp4", "--promo", "--series", " x ", "--thumbnail", "t.png",
             "--episode-title", "T"])
check("the parser takes a promo's options",
      (_a.promo, _a.series, _a.thumbnail, _a.episode_title, _a.promo_seconds)
      == (True, "x", Path("t.png"), "T", K.PROMO_SECONDS))
check("and a plain run has none of them",
      [getattr(_parse(["v"]), k) for k in ("promo", "series", "thumbnail", "episode_title")]
      == [False, None, None, None])
check("10 and 45 seconds are taken",
      [_parse(["v", "--promo-seconds", n]).promo_seconds for n in ("10", "45")] == [10, 45])
for _flag, _bad, _rule in [
    ("--promo-seconds", "9", "10 to 45"), ("--promo-seconds", "46", "10 to 45"),
    ("--promo-seconds", "SECRET", "10 to 45"), ("--promo-seconds", "nan", "10 to 45"),
    ("--series", "SECRET" + "x" * 75, "80 characters"),
    ("--episode-title", "SECRET" + "x" * 195, "200 characters"),
    *((f, f"SECRET{t}b", "one line") for f in ("--series", "--episode-title")
      for t in ("\n", "\r", "\u2028", "\x85", "\v")),
]:
    _code, _msg = _rejects(["v.mp4", _flag, _bad])
    _last_line = _msg.strip().splitlines()[-1]
    check(f"{_flag} {_bad[:8]!r} exits 2, naming the rule and not the value",
          _code == 2 and _flag in _last_line and _rule in _last_line
          and "SECRET" not in _msg and f"'{_bad}'" not in _msg, _last_line)
check("a title and a show name at their limits are taken",
      len(_parse(["v", "--series", "x" * 80]).series) == 80
      and len(_parse(["v", "--episode-title", "x" * 200]).episode_title) == 200)

_promo_file = _tmp / "promo-in.json"
_promo_file.write_text(json.dumps({**_good_file, "pieces": [
    {"start": 0.1, "end": 1.9, "role": "hook"}, {"start": 3.0, "end": 4.0, "beat": True}]}),
    encoding="utf-8")
_pcalls: dict[str, list] = {k: [] for k in ("plan", "render", "spell", "download", "extract",
                                            "store")}
_pstate = {"error": None, "plan": None, "spelled": [], "whole": False}


def _p_plan(words, seconds, title, **kw):
    _pcalls["plan"].append(([w.text for w in words], seconds, title, kw))
    return _pstate["plan"] or PromoPlan(
        [Piece(0.0, 1.9, "الأول ثاني", "hook")] if _pstate["whole"] else
        [Piece(0.0, 1.9, "الأول ثاني", "hook"), Piece(None, None, "quoted", "turn",
                                                      problem="unmatched"),
         Piece(1.0, 1.9, "ثاني", "problem", True, "overlap")],
        hook="the hook", badge="b", cta="c", episode_title=title)


def _p_render(video, plan, words, out_dir, work, **kw):
    _pcalls["render"].append(dict(kw, _plan=plan, _words=[w.text for w in words],
                                  _work=work, _video=video, _probes=len(_probes)))
    if _pstate["error"]:
        raise _pstate["error"]
    return out_dir / K.PROMO_OUTPUT


def _p_spell(words, settings=None):
    _pcalls["spell"].append([w.text for w in words])
    return list(_pstate["spelled"]), []


def _p_download(url, dest, **kw):
    _pcalls["download"].append(kw)
    dest.mkdir(parents=True, exist_ok=True)
    (dest / "source.webp").write_bytes(_png)
    return pipeline.fetch.Fetched(video=_vid, captions=None, title="From YouTube",
                                  duration=543.0, thumbnail=dest / "source.webp")


def _p_extract(video, wav, denoise=False):
    _pcalls["extract"].append(video)
    return wav


_pfakes = [
    (_cli_runner, "get_settings", lambda: _state["settings"]),
    (_cli_runner, "provider_from_settings", lambda: None),
    (_cli_runner, "log", _logged.append),
    (_cli_runner, "probe_video", lambda p: {"width": 1920, "height": 1080}),
    (_cli_runner, "probe_duration", lambda p: 3725.0),
    (pipeline.motion, "prime_probe", _fake_prime),
    (pipeline.enhance, "spell", _p_spell),
    (pipeline, "extract_audio", _p_extract),
    (pipeline, "transcribe_cached",
     lambda *a, **k: (Transcript(words=_words(), language="ar"), False)),
    (pipeline, "plan_promo", _p_plan),
    (pipeline, "plan_clips", lambda *a, **k: 1 / 0),
    (pipeline, "render_all", lambda *a, **k: 1 / 0),
    (promo_render, "render_promo", _p_render),
    (fetch, "download", _p_download),
    (fetch, "ytdlp_module", lambda: None),
    (thumbnail, "run", lambda cmd: Path(cmd[-1]).write_bytes(b"ours")),
]
_psaved = [(m, n, getattr(m, n)) for m, n, _ in _pfakes]
_state.update(ready=True, settings=_settings())


def _pgo(*argv, video=str(_vid), out=None):
    """One `--promo` run. Returns (exit code, output folder, what it printed)."""
    out = out or _root / f"promo-{_time_ns()}"
    for v in (_logged, _probes, *_pcalls.values()):
        v.clear()
    code = _cli_runner.run(_parse([video, "-o", str(out), "--promo", *argv]))
    return code, out, "\n".join(_logged)


def _ptry(*argv, **kw):
    """`_pgo`, with what it raised in place of the exit code."""
    out = kw.pop("out", None) or _root / f"promo-{_time_ns()}"
    try:
        return _pgo(*argv, out=out, **kw)
    except Exception as exc:                          # noqa: BLE001
        return exc, out, "\n".join(_logged)


def _stopped(result, *says):
    code, out, text = result
    return (code == 1 and all(s in text for s in says) and not _pcalls["extract"]
            and not out.exists())


for _m, _n, _f in _pfakes:
    setattr(_m, _n, _f)
try:
    # ---- what stops it before anything is paid for
    _state["settings"] = _settings(root=None)
    check("a promo without QATF_MOTION_ROOT is refused, naming it and the flag",
          _stopped(_pgo("--series", "S"), "QATF_MOTION_ROOT", "--promo"), str(_logged))
    check("and so is one that only plans, as for --finish template",
          _stopped(_pgo("--series", "S", "--plan-only"), "QATF_MOTION_ROOT"))
    _state["settings"] = _settings()
    check("so is an output folder outside it",
          _stopped(_pgo("--series", "S", out=_elsewhere / "p"), "-o inside QATF_MOTION_ROOT"))
    _state["settings"] = _settings(url=None)
    check("no QATF_MOTION_URL is a refusal, not a fallback",
          _stopped(_pgo("--series", "S"), "QATF_MOTION_URL") and "WARNING" not in _logged[0])
    _state.update(ready=False, settings=_settings())
    check("a service that is not running is refused, and says what still works",
          _stopped(_pgo("--series", "S"), "motion service is not ready", "--plan-only"))
    _code, _o, _text = _pgo("--plan-only")
    check("but a promo that is only planned never asks about it",
          _code == 0 and _probes == [] and (_o / "promo-plan.json").is_file(), _text)
    _state["ready"] = True
    check("a file with no title, show name or handle is refused at once",
          _stopped(_pgo(), "--episode-title", "--series", "--channel-handle"))
    check("a thumbnail that is not there is refused",
          _stopped(_pgo("--series", "S", "--thumbnail", "nope.png"), "no such thumbnail"))
    _broken = _tmp / "broken.json"
    _broken.write_text("[{}]", encoding="utf-8")
    check("a plan that cannot be read stops the run",
          _stopped(_pgo("--series", "S", "--plan", str(_broken)), "a plan for clips"))
    _own = _root / "own"
    _own.mkdir()
    (_own / K.PROMO_OUTPUT).write_bytes(b"the episode")
    _code, _, _text = _pgo("--series", "S", video=str(_own / K.PROMO_OUTPUT), out=_own)
    check("a video the promo would be written over is refused",
          _code == 1 and not _pcalls["extract"] and "written over" in _text, _text)

    # ---- plan only
    _pstate["spelled"] = [types.SimpleNamespace(index=1, was="ثاني", text="ثانى")]
    _code, _o, _text = _pgo("--plan-only", "--episode-title", "Mine", "--promo-seconds", "30")
    _file = _o / "promo-plan.json"
    _pj = json.loads(_file.read_text(encoding="utf-8"))
    check("a plan is asked for with the title and the length given",
          _pcalls["plan"][0][:3] == (_WORDS, 30, "Mine")
          and _pcalls["plan"][0][3]["timing_source"] == "asr")
    check("it is written whole, with the video's length, and nothing is drawn",
          _code == 0 and _pj["length_label"] == "1:02:05" and len(_pj["pieces"]) == 3
          and _pj["episode_title"] == "Mine" and not _pcalls["render"]
          and not (_o / "plan.json").exists())
    check("every piece is printed with its text, spelling fixed, and its problem",
          "الأول ثانى" in _text and "quoted" in _text and "UNMATCHED" in _text
          and "OVERLAP" in _text and "BEAT" in _text and "the hook" in _text, _text)
    check("the spelling pass ran once, on the words before any correction",
          _pcalls["spell"] == [_WORDS] and "spelling: 1 fixed" in _text)
    check("and the user is told how to go on", f"--promo --plan {_file}" in _text)

    # ---- render from a plan
    _code, _, _text = _pgo("--plan", str(_promo_file), "--series", "The Show",
                           "--channel-handle", "@me", "--reframe", "blur", "--codec", "h264",
                           "--crf", "18", "--resolution", "4k", "--preset", "fast",
                           "--track-tier", "best", out=_o)
    _call = _pcalls["render"][0]
    check("a plan file is cut again on the words, with no model asked",
          _code == 0 and not _pcalls["plan"] and not _pcalls["spell"]
          and [(p.start, p.end) for p in _call["_plan"].pieces] == [(0.0, 1.95), (2.95, 3.95)],
          str(_call["_plan"].pieces))
    check("the render gets the run's choices",
          _call["opts"] == promo_render.PromoOptions(
              mode="blur", codec="h264", preset="fast", crf=18, resolution="4k",
              series="The Show", handle="@me", timing_source="asr", src=(1920, 1080),
              track_tier="best")
          and (_call["root"], _call["url"], _call["thumbnail"])
          == (_root, "http://motion:3001", None), str(_call["opts"]))
    check("its words have the spelling fix", _call["_words"][1] == "ثانى")
    check("the service is asked again right before the render", _call["_probes"] == 2)
    check("the file made is named", str(_o / K.PROMO_OUTPUT) in _text.splitlines()[-1])
    _pgo("--plan", str(_promo_file), "--series", "S", "--episode-title", "X", "--clips", "3",
         "--no-music", "--min-len", "90", "--10bit")
    _notes = [m for m in _logged if "--clips" in m]
    check("options a promo does not use are named in one line",
          len(_notes) == 1
          and all(f in _notes[0] for f in ("--no-music", "--min-len", "--10bit"))
          and "--max-len" not in _notes[0], str(_notes))
    check("and so is a title the plan file already holds",
          sum("--episode-title" in m for m in _logged) == 1)

    # ---- thumbnails, and a link
    _pstate["whole"] = True
    _mine.write_bytes(_png)
    _code, _o, _ = _pgo("--series", "S", "--thumbnail", str(_mine))
    check("the user's thumbnail reaches the render as our own copy, and is not touched",
          _pcalls["render"][0]["thumbnail"] == _o / ".work" / "source" / thumbnail.NAME
          and _mine.read_bytes() == _png)
    (_tmp / "bad.png").write_bytes(b"text")
    try:
        _pgo("--series", "S", "--thumbnail", str(_tmp / "bad.png"))
        _err = None
    except errors.ThumbnailInvalid as _exc:
        _err = _exc
    check("a thumbnail that is no picture stops the run before stage 1",
          _err is not None and not _pcalls["extract"])
    _code, _o, _ = _pgo(video="https://www.youtube.com/watch?v=abc123xyz00")
    _src = _o / ".work" / "source"
    check("a link gives the title, the length and the thumbnail, and its original goes",
          _code == 0 and _pcalls["download"][0]["want_thumbnail"] is True
          and _pcalls["plan"][0][2] == "From YouTube"
          and _pcalls["render"][0]["_plan"].length_label == "9:03"
          and _pcalls["render"][0]["thumbnail"] == _src / thumbnail.NAME
          and [p.name for p in _src.iterdir()] == [thumbnail.NAME])

    # ---- a promo that cannot be drawn
    _pstate["error"] = PromoNotReady("piece 2 is not placed")
    _code, _o, _text = _pgo("--series", "S")
    check("a plan that cannot be drawn exits 1 and says where to fix it",
          _code == 1 and "piece 2 is not placed" in _text
          and f"--plan {_o / 'promo-plan.json'}" in _text, _text)
    _pstate.update(error=None, plan=PromoPlan([]))
    _code, _o, _text = _pgo("--series", "S")
    check("no pieces is a failure, and writes no plan over an earlier one",
          _code == 1 and not _pcalls["render"] and not (_o / "promo-plan.json").exists()
          and "no pieces" in _text)
    _pstate["plan"] = None

    # ---- a failure that is not the plan's still says where the plan is
    for _exc in (MotionNotAvailable("gone"), MotionFailed("it broke"),
                 errors.CommandFailed("disk full")):
        _pstate["error"] = _exc
        _code, _o, _text = _ptry("--series", "S")
        check(f"{type(_exc).__name__} exits 1, with its reason and how to go on",
              _code == 1 and str(_exc) in _text
              and f"--promo --plan {_o / 'promo-plan.json'}" in _text, f"{_code!r} {_text}")
    _pstate["error"] = None

    # ---- what can never be drawn is refused before it is paid for
    def _file_with(**change):
        path = _tmp / "changed.json"
        path.write_text(json.dumps({**json.loads(_promo_file.read_text(encoding="utf-8")),
                                    **change}), encoding="utf-8")
        return str(path)

    _two = [{"start": 0.1, "end": 1.9, "beat": True}, {"start": 3.0, "end": 4.0, "beat": True}]
    for _label, _change, _says in [
        ("no title, show name or handle", {"episode_title": " "}, "nothing to search for"),
        ("a hook that is too long", {"hook": "x" * 81}, "hook is longer than 80"),
        ("a bad length label", {"length_label": "9 min"}, "length label"),
        ("a blank label", {"badge": " "}, "header's label"),
        ("a blank end line", {"cta": ""}, "end card's line"),
        ("two beats", {"pieces": _two}, "only one piece can be the beat"),
        ("no pieces", {"pieces": []}, "no pieces"),
        ("too many pieces", {"pieces": _two[:1] * 15}, "more than 14 pieces"),
    ]:
        check(f"a plan file with {_label} is refused before stage 1",
              _stopped(_ptry("--plan", _file_with(**_change)), _says), str(_logged)[-200:])
    check("the title in the plan file is something to look for",
          _ptry("--plan", _file_with())[0] == 0, str(_logged)[-200:])
    check("and a plan that is only looked at may lack all of it",
          _ptry("--plan-only", "--plan",
                _file_with(episode_title="", badge="", cta=""))[0] == 0)
    _pcalls["spell"].clear()
    _code, _o, _text = _ptry("--plan", _file_with(pieces=[
        *_two[:1], {"start": None, "end": None, "quote": "lost line"}]))
    check("an unplaced piece is refused before the spelling model is asked, and is shown",
          _code == 1 and _pcalls["extract"] and not _pcalls["spell"] and not _pcalls["render"]
          and "piece 2 is not placed" in _text and "lost line" in _text
          and f"--plan {_o / 'promo-plan.json'}" in _text, _text)

    # ---- whose thumbnail it is
    def _thumb(*argv, bytes_=b"ours", **kw):
        """A run whose stored picture would be `bytes_`: what the render was given,
        and whether the user was told that it is an earlier run's."""
        thumbnail.run = lambda cmd: Path(cmd[-1]).write_bytes(bytes_)
        code, out, text = _ptry(*argv, **kw)
        used = _pcalls["render"][0]["thumbnail"] if _pcalls["render"] else None
        return (used.read_bytes() if used else None), "earlier run" in text

    _link_url = "https://www.youtube.com/watch?v=abc123xyz00"
    _o = _root / "one-folder"
    check("a link's own picture is used", _thumb(bytes_=b"first", video=_link_url, out=_o)
          == (b"first", False))
    check("a second link into the same folder does not keep the first one's",
          _thumb(bytes_=b"second", video=_link_url, out=_o) == (b"second", False))
    check("a local video that finds it there says that it is from an earlier run",
          _thumb("--series", "S", out=_o) == (b"second", True))
    check("--thumbnail wins over a link's own, and nothing is said",
          _thumb("--thumbnail", str(_mine), bytes_=b"chosen", video=_link_url, out=_o)
          == (b"chosen", False)
          and not (_o / ".work" / "source" / "source.webp").exists())

    def _no_picture(url, dest, **kw):
        return _dc.replace(_p_download(url, dest, **kw), thumbnail=None)

    fetch.download = _no_picture
    check("a link whose picture could not be fetched says so of an old one too",
          _thumb(video=_link_url, out=_o) == (b"chosen", True))
    fetch.download = _p_download
    check("with none anywhere the run says that a frame is shown instead",
          _thumb("--series", "S") == (None, False) and "no thumbnail" in "\n".join(_logged))

    # ---- a flag or a plan file that belongs to the other kind of run
    def _clips(*argv):
        _logged.clear()
        return _cli_runner.preflight(_parse([str(_vid), "-o", str(_root / "c"), *argv]))

    _other = _tmp / "other.json"
    for _label, _raw, _want in [
        ("a promo's plan", json.dumps(_good_file).encode(), "add --promo"),
        ("one with a byte order mark", b"\xef\xbb\xbf" + json.dumps(_good_file).encode(),
         "add --promo"),
        ("an object that is neither", b'{"clips": []}', "list of clips"),
    ]:
        _other.write_bytes(_raw)
        _r = _clips("--plan", str(_other))
        check(f"without --promo, {_label} is refused at once",
              isinstance(_r, str) and _want in _r, str(_r))
    _shapes = [b"[]", b"{}", b'[{"start": 1, "end": 2}]',
               b'[{"start": "1.5", "end": 2, "title": "a", "score": 1, "extra": 0}]']
    _took = []
    for _raw in _shapes:
        _other.write_bytes(_raw)
        clips_from_dicts(json.loads(_raw))                  # the reader takes it
        _took.append(_clips("--plan", str(_other)))
    check("every clips plan the reader takes is let through", _took == [None] * 4, str(_took))
    if Path("/dev/fd").is_dir():
        # --plan <(command): what one read takes, the next does not get
        _pr, _pw_end = os.pipe()
        os.write(_pw_end, _shapes[2])
        os.close(_pw_end)
        _got = _clips("--plan", f"/dev/fd/{_pr}")
        check("a plan given through a pipe is left whole for the run to read",
              _got is None and os.read(_pr, 1000) == _shapes[2], str(_got))
        os.close(_pr)
    _clips("--series", "S", "--thumbnail", "t.png", "--episode-title", "T",
           "--promo-seconds", "30")
    _notes = [m for m in _logged if "--promo" in m]
    check("a promo's options without --promo are named in one line",
          len(_notes) == 1 and "NOTE" in _notes[0] and all(
              f in _notes[0] for f in ("--series", "--thumbnail", "--episode-title",
                                       "--promo-seconds")), str(_logged))
    _clips()
    check("and a plain run is told nothing", not any("--promo" in m for m in _logged))
    for _flag in ("--series", "--episode-title"):
        try:
            _code, _msg = _rejects(["v", _flag, "SECRET\udce9"])
        except UnicodeEncodeError as _exc:
            _code, _msg = _exc, ""
        check(f"{_flag} refuses text that could not be written to a file",
              _code == 2 and "SECRET" not in _msg and _flag in _msg, repr(_code))
finally:
    for _m, _n, _f in _psaved:
        setattr(_m, _n, _f)

raise SystemExit(report())
