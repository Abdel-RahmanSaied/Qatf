"""The CLI run flow: preflight, drive the pipeline, print progress.

No pipeline logic. If you find yourself computing a timestamp here it belongs in
`qatf.pipeline`.
"""

from __future__ import annotations

import argparse
import copy
import json
from pathlib import Path

from .. import pipeline
from ..core.config import get_settings
from ..core.constants import PROMO_END_SECONDS, PROMO_OUTPUT
from ..core.errors import PromoNotReady, QatfError
from ..core.types import Word, clips_from_dicts, clips_to_dicts, promo_to_dict
from ..core.utils import log, probe_duration, probe_video, ts_human
from ..llm import provider_from_settings
from ..llm.presets import resolve_model
from .parser import build_parser


def preflight(args: argparse.Namespace) -> str | None:
    """Everything that should fail before a three-minute transcription starts.
    Returns a message, or None when good to go."""
    if pipeline.is_url(args.video):
        # Validated here as well as inside `fetch.download`, so a bad URL costs
        # nothing rather than being discovered after the output directory has
        # been made. The boundary itself lives in `fetch` — this is the second
        # line, not the line.
        try:
            pipeline.validate_url(args.video)
        except QatfError as exc:
            return str(exc)
        try:
            pipeline.fetch.ytdlp_module()
        except QatfError as exc:
            return str(exc)
    elif not Path(args.video).exists():
        return f"no such file: {args.video}"
    if not args.promo and args.min_len > args.max_len:
        return f"--min-len ({args.min_len}) is greater than --max-len ({args.max_len})"
    if args.plan and not args.plan.exists():
        return f"no such plan: {args.plan}"
    if args.prompt_file and not args.prompt_file.exists():
        return f"no such prompt file: {args.prompt_file}"
    if args.vocab_file and not args.vocab_file.exists():
        return f"no such vocab file: {args.vocab_file}"
    if args.fixups and not args.fixups.exists():
        return f"no such fixups file: {args.fixups}"
    if not args.plan:
        # stage 3 runs even under --plan-only, so the provider must be usable
        # either way. Ask the provider layer rather than checking one vendor's
        # env var — that check predated multi-provider support and was still
        # demanding ANTHROPIC_API_KEY while configured for OpenRouter.
        try:
            provider_from_settings()
        except QatfError as exc:
            return str(exc)
    try:
        # x0=0 only satisfies track mode's "needs a path or a seed"; this call
        # is here to validate the mode name, not to build the real graph.
        pipeline.filtergraph(args.reframe, None, x0=0)
        pipeline.encode.parse_resolution(args.resolution)
    except ValueError as exc:
        return str(exc)
    if args.reframe == "track":
        # Fail now rather than after transcribing an hour of audio. Stage 4b is
        # the first place this would otherwise be discovered, and by then the
        # expensive stage has already run.
        try:
            pipeline.detect.probe_detector(args.track_tier)
        except QatfError as exc:
            return str(exc)
    if args.promo:
        return _promo_preflight(args)
    if args.plan and (problem := _clips_plan_problem(args.plan)):
        return problem
    if unused := _typed(args, PROMO_OPTIONS):
        log(f"      NOTE only a promo uses {', '.join(unused)}: add --promo to make one")
    if args.finish == "template" and (problem := _finish_preflight(args)):
        return problem
    if not args.no_captions and (note := pipeline.font_warning(
            pipeline.font_for(args.caption_style, args.font))):
        # Logged here rather than returned, because this function's return value
        # means "abort". A missing font is the one preflight finding that must
        # not stop the run — see `captions.font_warning`. Emitted before stage 2
        # for the same reason as every other check in here: an hour of audio
        # should not transcribe before you learn the captions will be tofu.
        log(f"      WARNING {note}")
    # Gated identically to the font warning above, and for the same reason: a
    # run with --no-captions never calls build_ass, so no caption style is used
    # at all and there is nothing to warn about. The CLI must warn here for the
    # same reason `jobs/worker.py` does before stage 5 — under Docker the
    # rendering host is the server, but a local `qatf` run IS the rendering
    # host, so silence here is the one deployment that would ship pills with no
    # way to opt out and no notice that the fallback fired.
    if not args.no_captions and (note := pipeline.resolve_style(args.caption_style,
                                                                 args.font)[1]):
        log(f"      WARNING {note}")
    return None


def _motion_root_problem(args: argparse.Namespace, flag: str) -> str | None:
    """Why what `flag` asks for could never be drawn, or None.

    The motion service reads and writes files under `QATF_MOTION_ROOT` and nowhere
    else, so an `-o` outside it would fail at every render, after the transcription.
    Resolved FIRST and compared SECOND, so a symlink or a `..` cannot get past it.
    The message names the setting and never a path."""
    root = get_settings().motion_root
    if root is None:
        return (f"{flag} needs QATF_MOTION_ROOT: the folder the motion "
                "service reads and writes")
    out = args.out.resolve()
    if out != root and root not in out.parents:
        return (f"{flag} needs -o inside QATF_MOTION_ROOT: the motion "
                "service cannot read or write anywhere else")
    return None


def _finish_preflight(args: argparse.Namespace) -> str | None:
    """The checks a Finished run (`--finish template`) makes before any stage.

    A refusal when the run could never work: see `_motion_root_problem`.

    An unreachable service is a WARNING and the run goes on as captions-only —
    the `font_warning` policy: there is a correct, verified alternative. Probed
    live, once, here, and the answer is kept on `args.finish_fallback` for `run`
    to use, so the route is decided in one place and the warning is said once."""
    if problem := _motion_root_problem(args, "--finish template"):
        return problem
    settings = get_settings()
    args.finish_fallback = ""
    if not settings.motion_url:
        args.finish_fallback = "QATF_MOTION_URL is not set"
    elif not pipeline.motion.prime_probe(settings.motion_url):
        args.finish_fallback = "the motion service is not ready"
    if args.finish_fallback:
        log(f"      WARNING {args.finish_fallback}, so the clips will be rendered "
            f"without the finished look")
    return None


#: The options that shape clips and mean nothing to a promo.
CLIP_OPTIONS = {
    "clips": "--clips", "min_len": "--min-len", "max_len": "--max-len",
    "finish": "--finish", "music": "--no-music", "font": "--font",
    "template": "--template",
    "per_line": "--per-line", "caption_style": "--caption-style",
    "no_captions": "--no-captions", "ten_bit": "--10bit",
}

#: And the ones that mean nothing without `--promo`.
PROMO_OPTIONS = {
    "promo_seconds": "--promo-seconds", "episode_title": "--episode-title",
    "series": "--series", "thumbnail": "--thumbnail",
}


def _typed(args: argparse.Namespace, options: dict[str, str]) -> list[str]:
    """The flags of `options` this run was given. One typed at its default value cannot
    be told from one left out."""
    defaults = build_parser()
    return [flag for name, flag in options.items()
            if getattr(args, name) != defaults.get_default(name)]


def _clips_plan_problem(path: Path) -> str | None:
    """Why `path` is not a plan for clips, when it is clearly something else.

    Only an object with something in it: the reader takes a list, and would fail on
    this after the transcription. Anything else is left for the reader to judge. A pipe
    is not looked at, because it can be read only once."""
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, RecursionError):
        return None
    if not isinstance(data, dict) or not data:
        return None
    if "pieces" in data:
        return f"{path}: this is a promo's plan: add --promo"
    return f"{path}: a plan must be a list of clips"


def _promo_preflight(args: argparse.Namespace) -> str | None:
    """The checks a promo makes before any stage. The plan file is read here, and kept
    on `args.promo_plan` for `run`.

    Unlike a Finished clip a promo has nothing to fall back to, so a service that is
    not there is a refusal. `--plan-only` draws nothing and does not ask about it."""
    if problem := _motion_root_problem(args, "--promo"):
        return problem
    made = args.out / PROMO_OUTPUT
    if not pipeline.is_url(args.video) and made.exists() and made.samefile(args.video):
        return f"the promo would be written over the video itself, {made}: choose another -o"
    if args.thumbnail and not args.thumbnail.is_file():
        return f"no such thumbnail: {args.thumbnail}"
    args.promo_plan = None
    if args.plan:
        try:
            args.promo_plan = pipeline.promo.read_plan(args.plan)
        except QatfError as exc:
            return f"{args.plan}: {exc}"
        if args.episode_title is not None:
            log("      NOTE --episode-title is not used with --plan: the plan file "
                "holds the title")
    if unused := _typed(args, CLIP_OPTIONS):
        log(f"      NOTE a promo does not use {', '.join(unused)}")
    if args.plan_only:
        return None
    if args.promo_plan is not None:
        # What can never be drawn, before the transcription. The rest needs the words.
        try:
            pipeline.promo_render.check_plan(args.promo_plan, series=args.series,
                                             handle=args.channel_handle)
        except PromoNotReady as exc:
            return f"{args.plan}: {exc}"
    elif not (pipeline.is_url(args.video)
              or args.episode_title or args.series or args.channel_handle):
        return ("a promo's end card needs something to look for: add --episode-title, "
                "--series or --channel-handle")
    url = get_settings().motion_url
    if not url:
        return "--promo needs QATF_MOTION_URL: the motion service that draws it"
    if not pipeline.motion.prime_probe(url):
        return ("the motion service is not ready, and a promo cannot be made without "
                "it. Start it, or add --plan-only to choose the pieces now")
    return None


#: longest source title sent to the end card. Mirrors `jobs.worker`, which the CLI
#: may not import.
SOURCE_TITLE_MAX = 300


def report_spelling(done: dict) -> None:
    """Print the spelling pass's outcome: counts and, when it failed, why."""
    log(f"      spelling: {done['fixed']} fixed, {done['refused']} refused"
        + (f" — {done['note']}" if done.get("note") else ""))


#: What a piece's `problem` means to the person reading the list.
PIECE_PROBLEMS = {
    "unmatched": "UNMATCHED: not found in the transcript, so it has no times",
    "overlap": "OVERLAP: repeats part of an earlier piece",
}


def report_promo(plan, words: list[Word]) -> None:
    """Print the plan as the person deciding about it needs it."""
    log(f"      hook: {plan.hook}")
    for number, p in enumerate(plan.pieces, 1):
        placed = p.start is not None and p.end is not None
        where = (f"{ts_human(p.start)}-{ts_human(p.end)} ({p.end - p.start:4.1f}s)"
                 if placed else "not placed")
        text = pipeline.promo.piece_text(p, words) if placed else p.quote
        log(f"      {number}. {where}  {' '.join(text.split())}"
            + ("  [BEAT]" if p.beat else "")
            + (f"  [{PIECE_PROBLEMS.get(p.problem, p.problem)}]" if p.problem else ""))
    log(f"      {pipeline.promo.total_seconds(plan.pieces):.1f}s of speech, then a "
        f"{PROMO_END_SECONDS:g}s end card")


def run_promo(args: argparse.Namespace, video: Path, work: Path, words: list[Word], *,
              baseline: list[Word], scope: str, timing_source: str, fetched,
              new_thumbnail: bool) -> int:
    """Stages 3 to 5 of a promo. `baseline` is the words before any correction, and
    `new_thumbnail` says that the stored picture is this run's own."""
    settings = get_settings()
    plan_path = args.out / "promo-plan.json"
    if args.promo_plan is not None:
        log(f"[3/5] reading the promo's plan from {args.plan}")
        plan = pipeline.replan_promo(args.promo_plan, words, timing_source)
    else:
        log(f"[3/5] asking "
            f"{resolve_model(settings.llm_provider, settings.llm_model)} for a promo")
        plan = pipeline.plan_promo(
            words, args.promo_seconds,
            args.episode_title or (fetched.title if fetched else ""),
            settings=settings, timing_source=timing_source)
        seconds = (fetched.duration if fetched else None) or probe_duration(video)
        if seconds:
            plan.length_label = pipeline.promo.length_label(seconds)
    if not plan.pieces:
        log("the promo has no pieces")
        return 1
    log("[4/5] cut the pieces on word boundaries")
    plan_path.write_text(
        json.dumps(promo_to_dict(plan), indent=2, ensure_ascii=False), encoding="utf-8")

    again = f"--promo --plan {plan_path}"

    def failed(exc: QatfError) -> int:
        log(f"the promo was not made: {exc}")
        log(f"its plan is in {plan_path}: edit it if it needs it, then rerun with {again}")
        return 1

    if not args.plan_only:
        # Before the spelling pass, which asks a model.
        try:
            pipeline.promo_render.check_renderable(
                plan, words, series=args.series, handle=args.channel_handle)
        except PromoNotReady as exc:
            report_promo(plan, words)
            return failed(exc)
    if not pipeline.edits.spelling_done(work, scope):
        log("[4/5] checking the spelling")
        report_spelling(pipeline.finish.spelling_pass(baseline, work, scope, settings))
        words = pipeline.edits.apply(
            copy.deepcopy(baseline), pipeline.edits.load(work, scope))[0]
    report_promo(plan, words)

    if args.plan_only:
        log(f"\npromo plan written to {plan_path} — review, edit, then rerun with "
            f"{again}\nThe plan holds the pieces and the texts only: give your other "
            f"options again, such as --language, --series, --channel-handle and --thumbnail")
        return 0

    thumbnail = pipeline.thumbnail.path_for(work / "source")
    if thumbnail and not new_thumbnail:
        log(f"      NOTE the thumbnail is from an earlier run in this folder, and may be "
            f"another video's: --thumbnail replaces it, and deleting {thumbnail} "
            f"goes without")
    log("[5/5] rendering the promo"
        + (f", with the thumbnail in {thumbnail}" if thumbnail else
           ". It has no thumbnail, so its end card shows a frame of the promo"))
    # Asked again: the transcription may have taken an hour.
    pipeline.motion.prime_probe(settings.motion_url)
    try:
        src = probe_video(video)
        made = pipeline.promo_render.render_promo(
            video, plan, words, args.out, work,
            root=settings.motion_root, url=settings.motion_url,
            opts=pipeline.promo_render.PromoOptions(
                mode=args.reframe, codec=args.codec, preset=args.preset, crf=args.crf,
                resolution=args.resolution, series=args.series,
                handle=args.channel_handle, timing_source=timing_source,
                src=(int(src["width"]), int(src["height"])),
                track_tier=args.track_tier),
            thumbnail=thumbnail)
    except QatfError as exc:
        return failed(exc)
    log(f"\ndone. {made}")
    return 0


def run(args: argparse.Namespace) -> int:
    if (problem := preflight(args)) is not None:
        log(problem)
        return 1

    args.out.mkdir(parents=True, exist_ok=True)
    work = args.out / ".work"
    work.mkdir(exist_ok=True)

    new_thumbnail = bool(args.promo and args.thumbnail)
    if new_thumbnail:
        # Before anything slow, because this can refuse it.
        pipeline.thumbnail.store_file(args.thumbnail, work / "source")

    fetched = None
    video = Path(args.video)
    if pipeline.is_url(args.video):
        want_captions = args.transcript_source != "whisper"
        log("[0/5] fetching the video"
            + (" and its captions" if want_captions else ""))
        fetched = pipeline.fetch.download(
            args.video, work / "source",
            language=args.language, want_captions=want_captions,
            want_thumbnail=args.promo)
        video = fetched.video
        # It is deleted there, so be sure that it is not the video.
        if fetched.thumbnail is not None and fetched.thumbnail != video:
            # What an earlier run left there is not this run's choice.
            new_thumbnail |= pipeline.thumbnail.keep_fetched(
                fetched.thumbnail, work / "source", replace=not args.thumbnail)
        log(f"      {fetched.title!r} ({fetched.duration}s) -> {video.name}")
        if want_captions and fetched.captions is None:
            log("      no usable caption track — transcription will run")

    log("[1/5] extracting audio" + (" (denoising)" if args.denoise else ""))
    wav = pipeline.extract_audio(video,
                                 pipeline.audio_path(work, args.denoise),
                                 denoise=args.denoise)

    transcript = None
    cached = False
    if args.transcript_source != "whisper" and fetched is not None and fetched.captions:
        raw = fetched.captions.read_text(encoding="utf-8")
        if pipeline.has_word_timings(raw):
            key = pipeline.asr.subs_cache_key(args.language)
            transcript = pipeline.read_cache(work, key)
            cached = transcript is not None
            if transcript is None:
                transcript = pipeline.to_transcript(raw, args.language)
                if transcript.words:
                    pipeline.write_cache(work, key, transcript)
            log(f"[2/5] read {len(transcript.words)} tokens from the caption "
                f"track — no transcription" + (" (cached)" if cached else ""))
            log("      word ENDS are bounds, not measurements: cuts close at "
                "the next word's onset")
        else:
            log("      the caption track is line-level (no per-word timings)")
    if transcript is None or not transcript.words:
        if args.transcript_source == "captions":
            log("      asked for captions and none were usable — transcribing")
        # resolve before announcing, so the line says what will actually happen
        device = pipeline.resolve_device(args.device)
        if args.device == "auto":
            log(f"[2/5] transcribing with whisper {args.whisper} on {device} "
                f"(auto-selected)")
        else:
            log(f"[2/5] transcribing with whisper {args.whisper} on {device}")
        prompt = args.prompt
        if args.prompt_file:
            prompt = args.prompt_file.read_text(encoding="utf-8").strip()
        vocab = args.vocab
        if args.vocab_file:
            vocab = " ".join(args.vocab_file.read_text(encoding="utf-8").split())
        if vocab:
            log(f"      biasing vocabulary ({len(vocab.split())} terms, whole file)")
        if prompt:
            log(f"      seeding prompt ({len(prompt)} chars, first ~30s only)")
        transcript, cached = pipeline.transcribe_cached(
            wav, work, args.whisper, args.device, args.language, prompt, vocab
        )
        if cached:
            log(f"      reused cached transcript ({len(transcript)} words)")
        else:
            if transcript.device and transcript.device != device:
                log(f"      ran on {transcript.device} after a {device} load failure")
            if transcript.language:
                log(f"      detected language: {transcript.language} "
                    f"(p={transcript.language_probability or 0:.2f})")
    if not transcript:
        log("no speech found — nothing to clip")
        return 1
    words = transcript.words

    if args.fixups:
        mapping = pipeline.fixups.load(args.fixups)
        words, n = pipeline.fixups.apply(words, mapping)
        log(f"      applied {n} word fixups from {len(mapping)} rules")

    words, blanked = pipeline.health.repair(words)
    if blanked:
        log(f"      blanked {blanked} looped token(s) — the decoder repeated "
            f"itself; timings and word count are untouched")
    for note in pipeline.health.warnings(words):
        log(f"      NOTE {note}")

    template = args.finish == "template"
    # The text the Finished and promo passes read: after fixups and repair, BEFORE any
    # correction. `edits.apply` writes into the words it is given, so this is its
    # own copy, and so is every list `reload_words` hands out.
    baseline = copy.deepcopy(words) if template or args.promo else None
    scope = str(args.out.resolve())

    # per-word corrections, if someone has written any. Picked up from the work
    # directory with no flag: word-edits.json is the interface — UNLIKE the
    # transcript cache's words-*.json, which is imported once and then
    # ignored, this file is re-imported whenever its mtime moves, so editing
    # it again after a first run still takes effect (see edits.load/save).
    # Fixups first, so a correction wins on the word it names.
    corrections = pipeline.edits.load(work, scope)
    if corrections:
        words, applied, stale = pipeline.edits.apply(words, corrections)
        log(f"      applied {applied} word corrections" +
            (f", {len(stale)} stale (transcript moved — re-check them)"
             if stale else ""))

    if args.promo:
        return run_promo(args, video, work, words, baseline=baseline, scope=scope,
                         timing_source=transcript.timing_source, fetched=fetched,
                         new_thumbnail=new_thumbnail)

    plan_path = args.out / "plan.json"
    # Derived from the transcript, not from a flag, so `--plan` re-snaps with
    # exactly the tail that produced the plan. A round trip that used a
    # different tail would move every boundary a little on each edit — the
    # drift `snap`'s idempotence exists to prevent, reintroduced sideways.
    tail = pipeline.tail_for(transcript.timing_source)

    if args.plan:
        log(f"[3/5] reading plan from {args.plan} (no model call)")
        clips = clips_from_dicts(json.loads(args.plan.read_text(encoding="utf-8")))
        log("[4/5] re-snapping cuts to word boundaries")
        clips = [pipeline.snap(c, words, tail=tail) for c in clips]
    else:
        settings = get_settings()
        log(f"[3/5] asking "
            f"{resolve_model(settings.llm_provider, settings.llm_model)} "
            f"for {args.clips} clips")
        clips = pipeline.plan_clips(
            words, args.clips, args.min_len, args.max_len,
            timing_source=transcript.timing_source)
        log("[4/5] snapped cuts to word boundaries")

    def write_plan() -> None:
        plan_path.write_text(
            json.dumps(clips_to_dicts(clips), indent=2, ensure_ascii=False),
            encoding="utf-8")

    write_plan()
    if template and clips:
        # After the plan is written and BEFORE --plan-only returns: the big lines
        # are text, so a plan held for review shows them and a hand edit of
        # plan.json is possible. `emphasis` None means never asked, [] none on
        # purpose, and what a person typed is kept.
        log("[4/5] checking the spelling and choosing the big lines")
        settings = get_settings()
        texts = pipeline.finish.prepare_texts(
            baseline, clips, work=work, scope=scope, settings=settings,
            reload_words=lambda: pipeline.edits.apply(
                copy.deepcopy(baseline), pipeline.edits.load(work, scope))[0],
            on_spelling=report_spelling)
        words, clips = texts.words, texts.clips
        for note in texts.notes:
            log(f"      NOTE {note}")
        write_plan()
    for c in clips:
        # The flag rides along with the listing rather than in a separate block,
        # because the operator is reading this line to decide about this clip.
        flag = pipeline.classify_duration(c, args.min_len, args.max_len)
        log(f"      {ts_human(c.start)}-{ts_human(c.end)} "
            f"({c.duration:4.1f}s, {c.score:.2f})  {c.title}"
            f"{'  [' + flag.upper() + ']' if flag else ''}")

    if args.plan_only:
        log(f"\nplan written to {plan_path} — review, edit, then rerun with "
            f"--plan {plan_path}")
        return 0
    if not clips:
        log("stage 3 returned no clips")
        return 1

    # Decided once, in `preflight`. A run that never went through it (a test
    # calling `run` directly cannot, `run` always does) has no fallback attribute.
    finishing = template and not getattr(args, "finish_fallback", "")

    size = pipeline.encode.parse_resolution(args.resolution)
    src_dims = None
    # The template needs the real source size whatever the output size is: the
    # face and the crop are measured against the source frame.
    if size is None or args.reframe == "track" or finishing:
        src = probe_video(video)
        src_dims = (int(src["width"]), int(src["height"]))
    if size is None:
        size = pipeline.encode.native_size(*src_dims, args.reframe)
        log(f"      source {src_dims[0]}x{src_dims[1]} -> native "
            f"{size[0]}x{size[1]} (no scaling)")

    tracks = None
    if args.reframe == "track":
        log(f"[4b/5] tracking subjects across {len(clips)} clips "
            f"({args.track_tier})")
        tracks = pipeline.track_clips(video, clips, work, src_dims,
                                      tier=args.track_tier)
        lost = sum(1 for t in tracks if t.fallback)
        weak = sum(1 for t in tracks if not t.fallback and t.coverage < 0.5)
        log(f"      {len(tracks) - lost - weak} tracked, {weak} thin, "
            f"{lost} found no subject and fell back to a centre crop")
        if lost or weak:
            log(f"      review {work}/track-NN.json for those")

    pipeline.finish.clear_leftovers(work)
    log(f"[5/5] rendering {len(clips)} clips at {size[0]}x{size[1]} "
        f"{args.codec} -preset {args.preset}"
        f"{' 10-bit' if args.ten_bit else ''}"
        f"{' (finished look)' if finishing else ''}")
    # One dict for both routes: a clip that falls back from the template must be
    # the clip the captions path would have made.
    render_opts = dict(
        mode=args.reframe, font=args.font, captions=not args.no_captions,
        per_line=args.per_line, caption_style=args.caption_style, crf=args.crf,
        width=size[0], height=size[1], codec=args.codec, ten_bit=args.ten_bit,
        preset=args.preset, tracks=tracks, src=src_dims,
    )
    hooks = dict(on_clip=lambda i, total, clip, path: log(f"      -> {path}"))
    if finishing:
        settings = get_settings()
        report = pipeline.finish.finish_all(
            video, clips, words, args.out, work,
            root=settings.motion_root, url=settings.motion_url,
            opts=pipeline.finish.FinishOptions(
                template=args.template,
                mode=args.reframe, codec=args.codec, preset=args.preset,
                crf=args.crf, resolution=args.resolution, music=args.music,
                source_title=fetched.title[:SOURCE_TITLE_MAX] if fetched else "",
                handle=args.channel_handle, timing_source=transcript.timing_source,
                tracks=tracks, src=src_dims, ten_bit=args.ten_bit,
                captions=not args.no_captions, fallback=render_opts),
            **hooks)
        if report.note:
            log(f"      WARNING {report.note}")
    else:
        pipeline.render_all(video, clips, words, args.out, work,
                            **render_opts, **hooks)

    log(f"\ndone. {len(clips)} clips in {args.out}")
    return 0
