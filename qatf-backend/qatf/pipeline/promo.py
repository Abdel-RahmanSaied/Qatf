"""Promo pieces — find each quoted piece in the transcript and cut it.

Deterministic. No model. Stage 3 quotes the words of each piece and says roughly
where they are; the words decide where the cut lands. `cuts.snap` pads each edge
into the silence around the piece, and `limit_edges` pulls that padding back off
the neighbouring words: an episode already cut down to its speech has a word
starting inside it, and the piece would open or close on a fragment of that word.

Nothing is dropped here. A piece whose quote is not found, or that overlaps
another, is kept and says so in `problem`, and a person decides.
"""

from __future__ import annotations

import json
import math
from dataclasses import replace
from pathlib import Path

from ..core.constants import PROMO_LABELS, PROMO_SLACK, QUOTE_WINDOW, SNAP_LEAD
from ..core.errors import PromoNotReady
from ..core.types import Clip, Piece, PromoDraft, PromoPlan, Word, promo_from_dict
from ..core.utils import log
from . import cuts, emphasis

#: Float tolerance for recognising an edge this module itself produced.
_EPS = 1e-6


def find_quote(words: list[Word], quote: str, near: float,
               window: float = QUOTE_WINDOW) -> tuple[int, int] | None:
    """The match whose first word starts closest to `near`, within `window`
    seconds of it, as indexes into `words`."""
    # The model copies what it is shown, stutters included, and the matcher skips
    # those in the transcript: they have to go from the quote as well.
    quote = " ".join(t for t in quote.split() if not t.endswith(emphasis.TATWEEL))
    found = [(abs(words[i].start - near), i, j)
             for i, j in emphasis.phrase_matches(words, quote)]
    found = [f for f in found if f[0] <= window]
    if not found:
        return None
    _, i, j = min(found)
    return i, j


def limit_edges(start: float, end: float, words: list[Word],
                i: int, j: int) -> tuple[float, float]:
    """Keep the edges of the piece `words[i..j]` off the words around it: no
    further out than the middle of the gap to each neighbour.

    The indexes are given, not read from the span: a neighbour shorter than the
    padding lies wholly inside the span and would look like the piece's own word.
    A neighbour that overlaps the piece leaves no gap, so the edge is the
    piece's own word edge."""
    if i > 0:
        first = words[i].start
        start = max(start, (min(words[i - 1].end, first) + first) / 2)
    if j + 1 < len(words):
        last = words[j].end
        end = min(end, (max(words[j + 1].start, last) + last) / 2)
    return start, max(start, end)


def _edges(words: list[Word], i: int, j: int, tail: float) -> tuple[float, float]:
    """Where the piece `words[i..j]` is cut. The start depends on `i` alone and
    the end on `j` alone, which is what lets `cut` recognise its own output."""
    start, end = words[i].start, words[j].end
    # `snap` sees the piece as one word, so it only pads. Given the whole
    # transcript it could leave an edge unpadded, taking it for another word's cut.
    padded = cuts.snap(Clip(start, end, ""), [Word("", start, end)], tail=tail)
    return limit_edges(padded.start, padded.end, words, i, j)


def cut(start: float, end: float, words: list[Word], tail: float) -> tuple[float, float]:
    """Cut on the words nearest to `start` and `end`, as `cuts.snap` picks them.

    Idempotent, because a saved plan is cut again. An edge this function made is
    traced back to its own word first: when word times overlap, the nearest word
    to it can be a different one."""
    if not words:
        return start, end
    n = range(len(words))
    # Only a word this close can have produced the edge; the rest are not tried.
    opens = [(abs(_edges(words, k, k, tail)[0] - start), k) for k in n
             if -_EPS <= words[k].start - start <= SNAP_LEAD + _EPS]
    closes = [(abs(_edges(words, k, k, tail)[1] - end), -k) for k in n
              if -_EPS <= end - words[k].end <= tail + _EPS]
    opens = [o for o in opens if o[0] <= _EPS]
    closes = [c for c in closes if c[0] <= _EPS]
    # Of words sharing an edge, the first opens and the last closes, so a piece
    # that was the right way round cannot come back reversed.
    i = min(opens)[1] if opens else min(n, key=lambda k: abs(words[k].start - start))
    j = -min(closes)[1] if closes else min(n, key=lambda k: abs(words[k].end - end))
    return _edges(words, i, max(i, j), tail)


def place(draft: PromoDraft, words: list[Word], tail: float) -> list[Piece]:
    """Every drafted piece, in order: cut on its quoted words, or kept without
    times and marked `unmatched`."""
    pieces = []
    for d in draft.pieces:
        found = find_quote(words, d.quote, d.at)
        start, end = _edges(words, *found, tail) if found else (None, None)
        pieces.append(Piece(start, end, quote=d.quote, role=d.role, beat=d.beat,
                            problem=None if found else "unmatched"))
    return pieces


def flag_overlaps(pieces: list[Piece]) -> list[Piece]:
    """New pieces, with `overlap` on each that shares footage with one playing
    before it. An `overlap` that no longer holds is cleared."""
    out: list[Piece] = []
    for p in pieces:
        problem = None if p.problem == "overlap" else p.problem
        if p.start is not None and p.end is not None and any(
                q.start is not None and q.end is not None
                and min(p.end, q.end) - max(p.start, q.start) > _EPS for q in out):
            problem = "overlap"
        out.append(replace(p, problem=problem))
    return out


def total_seconds(pieces: list[Piece]) -> float:
    """Length of the speech: placed pieces only, without the holds."""
    return sum(p.end - p.start for p in pieces
               if p.start is not None and p.end is not None)


def length_flag(pieces: list[Piece], target: int) -> str | None:
    """`"short"` or `"long"` when the speech misses `target` by more than
    `PROMO_SLACK`. It flags; it does not refuse, like `cuts.classify_duration`."""
    total = total_seconds(pieces)
    if total < target - PROMO_SLACK:
        return "short"
    if total > target + PROMO_SLACK:
        return "long"
    return None


def report(pieces: list[Piece], target: int) -> None:
    """Log every piece with a problem, and a total that misses `target`.

    By number and reason, never by its words: a log is not where a transcript
    belongs. Nothing is removed, as in `cuts.report_durations`."""
    for number, p in enumerate(pieces, 1):
        if p.problem:
            log(f"      piece {number}: {p.problem} — kept")
    if flag := length_flag(pieces, target):
        log(f"      {flag:>5}: {total_seconds(pieces):.1f}s promo "
            f"(asked for {target}s ±{PROMO_SLACK:g}s) — kept")


def piece_text(piece: Piece, words: list[Word]) -> str:
    """The words the piece shows. Blanked words and tatweel stutters are spoken
    but not captioned, so they are left out."""
    if piece.start is None or piece.end is None:
        return ""
    inside = cuts.words_in(Clip(piece.start, piece.end, ""), words)
    return " ".join(w.text.strip() for w in inside if emphasis.is_shown(w))


def fit_text(text: str, limit: int) -> str:
    """`text` on one line and within `limit` characters, cut at a word. A single word
    longer than that is cut inside."""
    text = " ".join(text.split())
    if len(text) <= limit:
        return text
    # One character more, so a word that ends exactly at the limit stays.
    return text[:limit + 1].rpartition(" ")[0] or text[:limit]


def length_label(seconds: float) -> str:
    """`9:03`, or `1:02:05` from an hour: how YouTube writes a length."""
    minutes, s = divmod(int(seconds), 60)
    h, m = divmod(minutes, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def default_texts(direction: str) -> dict[str, str]:
    """The promo's editable lines, before anybody edits them."""
    labels = PROMO_LABELS["rtl" if direction == "rtl" else "ltr"]
    return {key: labels[key] for key in ("badge", "cta", "cta_accent")}


#: Every text a plan file holds. All are asked for: without its badge or its last
#: line a promo no longer says where the episode is.
_FILE_TEXTS = ("hook", "hook_accent", "badge", "cta", "cta_accent", "episode_title",
               "length_label")


def _is_text(value) -> bool:
    """Text that can be written out again: JSON can hold half of a character pair."""
    if not isinstance(value, str):
        return False
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def _is_time(value) -> bool:
    if value is None:
        return True
    # A bool is an int to Python.
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(value) and value >= 0
    except OverflowError:                   # an int no float can hold
        return False


def _check_file_piece(number: int, piece) -> None:
    if not isinstance(piece, dict):
        raise PromoNotReady(f"piece {number} in the plan file is not an object")
    for key in ("start", "end"):
        if key not in piece:
            raise PromoNotReady(f'piece {number} has no "{key}"')
        if not _is_time(piece[key]):
            raise PromoNotReady(f'piece {number}: "{key}" must be a number of seconds, '
                                "0 or more, or null")
    start, end = piece["start"], piece["end"]
    if start is not None and end is not None and end <= start:
        raise PromoNotReady(f"piece {number} ends before it starts")
    for key in ("quote", "role"):
        if not _is_text(piece.get(key, "")):
            raise PromoNotReady(f'piece {number}: "{key}" must be text')
    if not isinstance(piece.get("beat", False), bool):
        raise PromoNotReady(f'piece {number}: "beat" must be true or false')


def read_plan(path: Path) -> PromoPlan:
    """A plan file a person may have edited, or `PromoNotReady` saying what is wrong
    with it, by field and never by value.

    Its times are still guesses: `replan_promo` has to cut them on the words. What
    can be saved but not drawn is left to `promo_render.check_renderable`."""
    try:
        # `-sig`, because editors on Windows can put a byte order mark in front.
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except OSError:
        raise PromoNotReady("the plan file could not be read") from None
    except UnicodeDecodeError:
        raise PromoNotReady("the plan file is not UTF-8 text") from None
    except json.JSONDecodeError as exc:
        raise PromoNotReady(f"the plan file is not valid JSON (line {exc.lineno})") from None
    except (ValueError, RecursionError):    # too many digits, or nested too deep
        raise PromoNotReady("the plan file is not valid JSON") from None
    if isinstance(data, list):
        raise PromoNotReady("the plan file is a plan for clips, not for a promo")
    if not isinstance(data, dict):
        raise PromoNotReady("the plan file is not a promo plan")
    for key in ("pieces", *_FILE_TEXTS):
        if key not in data:
            raise PromoNotReady(f'the plan file has no "{key}"')
    if not isinstance(data["pieces"], list):
        raise PromoNotReady('"pieces" must be a list in the plan file')
    for number, piece in enumerate(data["pieces"], 1):
        _check_file_piece(number, piece)
    for key in _FILE_TEXTS:
        if not _is_text(data[key]):
            raise PromoNotReady(f'"{key}" must be text in the plan file')
    return promo_from_dict(data)
