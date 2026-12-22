"""End-to-end smoke test of the qatf HTTP API.

    python tests/smoke_api.py [scratch-dir]

ffmpeg, faster-whisper and the Anthropic call are faked at the lowest possible
level (`pipeline.audio.run`, `pipeline.encode.run`, `pipeline.asr.transcribe`,
`pipeline.select.pick_clips`) so everything above them — the job state machine,
the transcript cache, snap, build_ass, filtergraph, the plan round trip and every
endpoint — runs for real. Needs no ffmpeg, no GPU and no API key; it therefore
proves nothing about those four functions themselves.

Settings are injected directly rather than through os.environ, which is the
point of `create_app(settings=...)`.

Exits non-zero on any failure.
"""

from __future__ import annotations

import json
import re
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

from _harness import check, report, section  # also puts the project root on sys.path
from fastapi.testclient import TestClient

from qatf import pipeline
from qatf.api import create_app
from qatf.api.schemas import JobOptions
from qatf.core import constants as K
from qatf.core import errors
from qatf.core.config import EDITABLE, Settings
from qatf.core.types import Clip, Keyframe, Track, Transcript, Word
from qatf.jobs import RUNNING_STATE_VALUES, JobStore, worker
from qatf.pipeline import asr, audio, emphasis, encode, enhance, finish, select

SCRATCH = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(
    tempfile.mkdtemp(prefix="qatf-smoke-"))
MEDIA = SCRATCH / "media"
MEDIA.mkdir(parents=True, exist_ok=True)
(MEDIA / "talk.mp4").write_bytes(b"not really a video")

SETTINGS = Settings(
    data_dir=SCRATCH / "data",
    media_root=MEDIA.resolve(),
    workers=2,
    max_upload_bytes=1024 * 1024,
    llm_provider="anthropic",
    llm_model="claude-sonnet-5",
)

# ---- fakes ---------------------------------------------------------------
RENDERED: list[list[str]] = []


def fake_run(cmd, quiet=True, on_output=None):
    if cmd[-1] == "-":
        # no output file: `audio.pauses` reads silencedetect's lines from stdout
        for line in ("lavfi.silence_start=1.0", "lavfi.silence_end=1.4"):
            on_output(line)
        return
    out = Path(cmd[-1])
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(b"\0" * 1024)
    if out.suffix == ".mp4":
        RENDERED.append(cmd)
    # CALL the progress callback, as ffmpeg's -progress would — accepting the
    # kwarg alone is how this wiring rots unseen (the same rule fake_download
    # follows). An N/A before the first frame, a mid reading, and one past the
    # clip's end that the render must clamp.
    if on_output is not None:
        for line in ("out_time_us=N/A", "out_time_us=1000000", "progress=continue",
                     "out_time_us=999000000", "progress=end"):
            on_output(line)


def fake_transcribe(wav, model_size, device, language,
                    initial_prompt=None, hotwords=None, decode=None):
    SEEN_PROMPTS.append(hotwords or initial_prompt)
    return Transcript(
        words=[Word(f"word{i}", i * 0.5, i * 0.5 + 0.45) for i in range(260)],
        language=language or "ar",
        language_probability=0.98,
        device="cuda",
        compute_type="float16",
    )


def fake_pick_clips(words, n, lo, hi, model=None, settings=None):
    SEEN_MODELS.append(model)
    # Stage 3 is the only part of the pipeline that opens a network connection
    # and spends a credential, so it must receive the settings the app was built
    # with. It used to reach for the process-wide get_settings() instead, which
    # made create_app(settings=...) a half-truth exactly where it mattered most.
    SEEN_SETTINGS.append(settings)
    return [
        Clip(10.0, 50.0, "First {clip} title", "a hook", "why", 0.9),
        Clip(60.3, 110.7, "ثاني مقطع", "hook two", "why two", 0.7),
        Clip(0.0, 3.0, "too short to survive", "", "", 0.5),
    ]


SEEN_MODELS: list[str | None] = []
SEEN_SETTINGS: list = []
SEEN_PROMPTS: list[str | None] = []
audio.run = fake_run
encode.run = fake_run
asr.transcribe = fake_transcribe
select.pick_clips = fake_pick_clips
# A template job asks a model twice more. Every job in this file gets these, so
# none can reach a provider; "finished clips — the job" installs its own.
enhance.spell = lambda words, settings=None: ([], [])
emphasis.ask = lambda clips, words, settings=None: [emphasis.Pick() for _ in clips]


def wait(client, job_id, states, timeout=30):
    deadline = time.time() + timeout
    job = {}
    while time.time() < deadline:
        job = client.get(f"/jobs/{job_id}").json()
        if job["state"] in states:
            return job
        time.sleep(0.05)
    raise AssertionError(f"timeout; last state={job.get('state')} error={job.get('error')}")


def settle(client, timeout=30):
    """Block until no job is mid-pipeline.

    A few validation checks fire a job with `auto_render: False` and only
    assert on the immediate 202/422 — they never wait for it to reach
    `planned`, so it keeps running on the worker pool in the background. That
    was harmless when persistence was a plain `write_text` (fast enough that
    the job settled long before any later section looked at it), but a SQLite
    transaction per state transition is measurably slower, so the same
    orphaned job can now still be mid-`selecting` when a later, unrelated
    check counts model calls — making that check flaky for a reason that has
    nothing to do with what it is testing. Called right before any check that
    depends on the total number of model calls so far."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        jobs = client.get("/jobs").json()["jobs"]
        if not any(j["state"] in RUNNING_STATE_VALUES for j in jobs):
            return
        time.sleep(0.05)
    raise AssertionError("jobs still running after timeout")


app = create_app(SETTINGS)

with TestClient(app) as client:
    section("routes")
    # via the OpenAPI schema, not app.routes: since FastAPI 0.141 include_router
    # wraps each router in an _IncludedRouter with no .path, so walking
    # app.routes shows only the four built-ins and silently hides everything.
    # Generating the schema also proves every response_model resolves.
    paths = app.openapi()["paths"]
    for path in sorted(paths):
        print("   ", path)
    expected = {
        "/healthz", "/jobs", "/jobs/upload", "/jobs/{job_id}", "/jobs/{job_id}/cancel",
        "/jobs/{job_id}/transcript", "/jobs/{job_id}/plan", "/jobs/{job_id}/render",
        "/jobs/{job_id}/clips", "/jobs/{job_id}/clips/{name}",
        "/jobs/{job_id}/promo", "/jobs/{job_id}/thumbnail",
    }
    check("every endpoint registered", expected <= set(paths),
          f"missing: {sorted(expected - set(paths))}")
    check("job creation is documented as async",
          "202" in paths["/jobs"]["post"]["responses"],
          str(sorted(paths["/jobs"]["post"]["responses"])))

    section("openapi document")
    # The schema is the client contract and the /docs page at once. These checks
    # exist because all three failures below are silent: a route with no summary
    # renders as a bare path, an auto-derived operationId ships as a method name
    # in every generated client, and an undeclared error status becomes a case
    # the client has no type for.
    spec = app.openapi()

    # The licence the API SERVES. It is the only licence declaration in the
    # repo that goes out over the network — into every generated client and
    # every scanner that reads /openapi.json — and it sat at "MIT" while
    # LICENSE, NOTICE, pyproject.toml, package.json and the README all said
    # Apache-2.0. Nothing could have caught that but an assertion here.
    check("the served OpenAPI licence matches the project's",
          spec.get("info", {}).get("license", {}).get("identifier") == "Apache-2.0",
          str(spec.get("info", {}).get("license")))

    ops = [(p, m, op) for p, item in spec["paths"].items()
           for m, op in item.items()]
    check("every operation has a summary",
          all(op.get("summary") for _, _, op in ops),
          str([f"{m} {p}" for p, m, op in ops if not op.get("summary")]))
    check("every operation has a description",
          all(op.get("description") for _, _, op in ops),
          str([f"{m} {p}" for p, m, op in ops if not op.get("description")]))
    check("every operation is tagged",
          all(op.get("tags") for _, _, op in ops))
    ids = [op.get("operationId") for _, _, op in ops]
    check("operationIds are hand-named, not derived",
          all(i and "__" not in i and not i.endswith(("_get", "_post", "_put",
                                                      "_delete")) for i in ids),
          str(ids))
    check("operationIds are unique", len(set(ids)) == len(ids))
    tag_names = {t["name"] for t in spec.get("tags", [])}
    used = {t for _, _, op in ops for t in op.get("tags", [])}
    check("every tag used is described", used <= tag_names,
          f"undescribed: {sorted(used - tag_names)}")

    # the failures a caller will actually hit, declared where they happen
    declared = {(p, m): set(op["responses"]) for p, m, op in ops}
    check("media-root refusal documented on POST /jobs",
          "403" in declared[("/jobs", "post")], str(declared[("/jobs", "post")]))
    check("upload limit documented on POST /jobs/upload",
          {"413", "415"} <= declared[("/jobs/upload", "post")],
          str(declared[("/jobs/upload", "post")]))
    check("conflict documented on the mutating job routes",
          all("409" in declared[(p, m)] for p, m in [
              ("/jobs/{job_id}", "delete"), ("/jobs/{job_id}/cancel", "post"),
              ("/jobs/{job_id}/plan", "put"), ("/jobs/{job_id}/render", "post"),
              ("/jobs/{job_id}/promo", "put"), ("/jobs/{job_id}/thumbnail", "put")]))
    check("every failure of the promo routes is declared",
          all(codes <= declared[(f"/jobs/{{job_id}}/{route}", method)]
              for route, method, codes in [
                  ("promo", "get", {"404", "409"}), ("promo", "put", {"404", "409", "422"}),
                  ("thumbnail", "get", {"404", "409"}),
                  ("thumbnail", "put", {"404", "409", "413", "415", "503"}),
                  ("plan", "get", {"404", "409"})]))
    err_ref = "#/components/schemas/ErrorResponse"

    def typed_as_error(response: dict) -> bool:
        schema = (response.get("content", {})
                  .get("application/json", {}).get("schema", {}))
        return schema.get("$ref") == err_ref

    # EVERY declared failure, not one spot-check. This assertion used to look at
    # exactly one response — POST /jobs 403 — and passed while POST
    # /jobs/{id}/cancel declared its 409 inline as a bare description with no
    # `model`, so that code reached the schema with no ErrorResponse $ref and a
    # generated client had no error type for it. A single sample cannot see a
    # route that hand-rolls its own declaration; the sweep can, and it is the
    # sweep that makes `qatf/api/openapi.py` the only way to declare a failure.
    untyped = sorted(f"{m.upper()} {p} -> {code}"
                     for p, m, op in ops
                     for code, response in op.get("responses", {}).items()
                     if code[:1] in ("4", "5") and not typed_as_error(response))
    check("every declared failure is typed as ErrorResponse", not untyped, str(untyped))
    # merge() joins descriptions rather than letting the last group win — two
    # different 409s on PUT /plan must both survive
    plan_409 = spec["paths"]["/jobs/{job_id}/plan"]["put"]["responses"]["409"]["description"]
    check("merged status codes keep every description",
          "running" in plan_409 and "transcript" in plan_409, plan_409)

    schemas = spec["components"]["schemas"]
    documented = ["JobOptions", "JobCreate", "ClipModel", "PlanUpdate",
                  "JobResponse", "TranscriptResponse", "Health", "ErrorResponse",
                  "PromoPlanModel", "PromoUpdate", "ThumbnailModel"]
    check("a promo piece's roles are the ones the model may answer with",
          schemas["PieceIn"]["properties"]["role"]["enum"] == [*select.PROMO_ROLES, ""])
    check("every request/response model carries an example",
          all("examples" in schemas[n] or "example" in schemas[n] for n in documented),
          str([n for n in documented
               if "examples" not in schemas[n] and "example" not in schemas[n]]))
    check("field descriptions reach the schema",
          "52" in schemas["JobOptions"]["properties"]["max_len"]["description"])
    check("the description explains the state machine",
          "planned" in spec["info"]["description"]
          and "auto_render" in spec["info"]["description"])

    section("health")
    health = client.get("/healthz").json()
    check("healthz responds", "status" in health)
    check("reports injected settings",
          health["media_root"] == str(MEDIA.resolve()) and health["max_workers"] == 2,
          json.dumps(health))
    check("reports the configured model", health["model"] == "claude-sonnet-5")
    # `response_model=Health` silently drops any field the handler computes but
    # the schema does not declare — that trap is exactly how a `/healthz` field
    # can be wired up and never reach a caller with nothing failing. Assert the
    # KEY survives the response model (not just that the schema declares it)
    # and that the value is a real bool, not a stringified one or a leftover
    # default that happens to look right.
    check("caption_pill_ready reaches the response",
          "caption_pill_ready" in health, json.dumps(health))
    check("caption_pill_ready is a boolean",
          isinstance(health.get("caption_pill_ready"), bool), json.dumps(health))
    check("encode_device reports where clips are encoded",
          health.get("encode_device") == "cpu", json.dumps(health))
    check("motion_ready reaches the response",
          "motion_ready" in health, json.dumps(health))
    check("motion_ready is a real boolean, false with no motion URL",
          health.get("motion_ready") is False, json.dumps(health))
    check("motion_ready is documented in the schema",
          "motion" in schemas["Health"]["properties"]["motion_ready"]["description"].lower())

    section("path job, auto_render")
    r = client.post("/jobs", json={"path": "talk.mp4", "clips": 3, "language": "ar",
                                   "font": "Noto Naskh Arabic", "reframe": "blur",
                                   "hotwords": "بايثون فلاتر", "denoise": True,
                                   # word25 sits at t=12.5s, inside the first
                                   # selected clip (10-50s); word3 would not be
                                   "fixups": {"word25": "FIXED"}})
    check("202 accepted", r.status_code == 202, str(r.status_code))
    jid = r.json()["id"]
    job = wait(client, jid, {"done", "failed"})
    check("reached done", job["state"] == "done", job.get("error") or "")
    check("language recorded", job["language"] == "ar")
    preview = client.get(f"/jobs/{jid}/preview", headers={"Range": "bytes=0-2"})
    check("timeline preview seeks the saved source", preview.status_code == 206
          and preview.content == b"not")
    proposal = {"title": "New subject", "accent": "subject", "zoom": "soft",
                "lines": ["invented phrase", "word36 word37"], "note": "review",
                "start": 0, "end": 500}
    with patch("qatf.pipeline.editor.provider_from_settings") as provider:
        reply = provider.return_value.complete_json.return_value
        reply.truncated = False
        reply.text = json.dumps(proposal)
        draft = {"start": 10, "end": 50, "title": "original"}
        suggestion = client.post(f"/jobs/{jid}/editor",
                                 json={"clip": draft, "instruction": "shorter"}).json()
        check("editor accepts real phrases only and never proposes cut points",
              suggestion.get("emphasis") == ["word36 word37"]
              and suggestion["zoom"] == "soft" and suggestion["filtered"] == 1
              and "start" not in suggestion and "end" not in suggestion, str(suggestion))
        reply.text = "invalid"
        check("malformed model reply is recoverable", client.post(
            f"/jobs/{jid}/editor", json={"clip": draft, "review": True}).status_code == 502)
        check("review leaves plan alone", client.get(f"/jobs/{jid}").json()["clips"]
              == job["clips"])
    for option in ({"brand_logo": "file:///secret"}, {"brand_color": "url(evil)"},
                   {"brand_font": "../evil"}):
        check("unsafe kit refused", client.post(f"/jobs/{jid}/render",
                                               json=option).status_code == 422)
    check("word count recorded", job["word_count"] == 260, str(job["word_count"]))
    # NOTHING is filtered for length. The 3s clip the fake proposes used to be
    # deleted here; six of eight on a real run were 24s shorts that were fine to
    # publish, discarded unseen for missing 30s by four seconds. They stay in the
    # plan now, labelled, and the operator decides.
    check("the short clip stays in the plan", len(job["clips"]) == 3,
          str(len(job["clips"])))
    check("and is rendered like any other", len(job["outputs"]) == 3,
          str(len(job["outputs"])))
    _by_title = {c["title"]: c for c in job["clips"]}
    check("the short clip is labelled short on the wire",
          _by_title["too short to survive"]["out_of_range"] == "short",
          str(_by_title["too short to survive"]))
    check("an in-range clip carries no label",
          _by_title["First {clip} title"]["out_of_range"] is None,
          str(_by_title["First {clip} title"]["out_of_range"]))
    check("the terminal message says some were kept out of range",
          "outside" in job["message"] and "kept" in job["message"], job["message"])
    check("clip snapped to word bounds",
          abs(job["clips"][0]["start"] - (10.0 - 0.15)) < 0.3, str(job["clips"][0]["start"]))
    check("settings model reached stage 3", SEEN_MODELS[0] == "claude-sonnet-5",
          str(SEEN_MODELS))
    # Stage 3 now receives a DERIVED object — `settings_for_job()` seeds from
    # the injected one and layers saved overrides on top — so identity no
    # longer holds and asserting it would only be testing that no feature was
    # added. Equality is the stronger claim: every value must survive the trip,
    # or `create_app(settings=...)` is a half-truth again. It also pins
    # `_settings_as_env` round-tripping losslessly, which nothing else does.
    check("the INJECTED settings reached stage 3, not the process-wide ones",
          SEEN_SETTINGS[0] == SETTINGS, repr(SEEN_SETTINGS[0]))
    check("and those really are the injected values, not the environment's",
          SEEN_SETTINGS[0].data_dir == SETTINGS.data_dir
          and SEEN_SETTINGS[0].data_dir != Settings.from_env().data_dir,
          f"{SEEN_SETTINGS[0].data_dir} vs env {Settings.from_env().data_dir}")
    check("hotwords reached stage 2", SEEN_PROMPTS[0] == "بايثون فلاتر",
          str(SEEN_PROMPTS))
    check("device actually used is reported", job["device"] == "cuda",
          str(job.get("device")))
    check("blur filtergraph used", any("gblur" in " ".join(c) for c in RENDERED))
    # null, NOT a zeroed reading: "this job downloaded nothing" and "this job is
    # 0 bytes into a download" are different facts, and only a youtube-sourced
    # job can be in the second. A client that cannot tell them apart draws an
    # empty progress bar on every upload.
    check("a job that never fetched reports null progress, not zero",
          job["fetch_progress"] is None, json.dumps(job.get("fetch_progress")))
    # Stage 5 progress, end to end through the worker, the store and the wire.
    # fake_run feeds -progress lines into the real parser, including one past
    # the clip's end, so the clamp and the closing reading are exercised.
    _rp = job.get("render_progress")
    check("a rendered job reports render progress on the wire",
          isinstance(_rp, dict), json.dumps(_rp))
    if isinstance(_rp, dict):
        check("the closing reading is the last clip, not one dropped by the throttle",
              _rp["clip_index"] == _rp["clip_count"] == len(job["outputs"]),
              json.dumps(_rp))
        check("a reading past the clip's end is clamped to its length",
              _rp["clip_seconds"] == _rp["clip_duration"], json.dumps(_rp))
        check("done equals total once every clip is encoded",
              abs(_rp["done_seconds"] - _rp["total_seconds"]) < 0.05, json.dumps(_rp))
        _plan_seconds = sum(c["end"] - c["start"] for c in job["clips"])
        check("the denominator is the plan's own clip lengths",
              abs(_rp["total_seconds"] - _plan_seconds) < 0.05, json.dumps(_rp))
    check("non-ascii title slug falls back",
          any(o["name"].endswith("-clip.mp4") for o in job["outputs"]),
          str([o["name"] for o in job["outputs"]]))

    section("ass output")
    ass_files = list((SETTINGS.data_dir / jid / ".work").glob("*.ass"))
    check("an ass file per clip, including the out-of-range one",
          len(ass_files) == 3, str(len(ass_files)))
    check("denoise produced its own cached wav, not audio.wav",
          (SETTINGS.data_dir / jid / ".work" / "audio-denoised.wav").exists())
    all_ass = "\n".join(f.read_text(encoding="utf-8") for f in ass_files)
    check("fixups reached the burned-in captions",
          "FIXED" in all_ass and "word25" not in all_ass)
    body = ass_files[0].read_text(encoding="utf-8")
    check("WrapStyle is 0", "WrapStyle: 0" in body)
    check("braces escaped in caption text", "{clip}" not in body.split("[Events]")[1])
    check("requested font used", "Pop,Noto Naskh Arabic," in body)

    section("download")
    name = job["outputs"][0]["name"]
    check("clip downloads", client.get(f"/jobs/{jid}/clips/{name}").status_code == 200)
    check("traversal blocked",
          client.get(f"/jobs/{jid}/clips/..%2F..%2Fjob.json").status_code in (400, 404))

    section("transcript")
    t = client.get(f"/jobs/{jid}/transcript").json()
    check("transcript served", t["word_count"] == 260 and t["language"] == "ar")
    check("served transcript already has fixups applied — what you read is what "
          "gets burned in", t["words"][25]["text"] == "FIXED", t["words"][25]["text"])

    section("transcript correction round trip")
    # word30 sits at t=15.0s, inside the first selected clip (10-50s).
    cuts_before = json.dumps(client.get(f"/jobs/{jid}").json()["clips"])
    pristine = [dict(w) for w in t["words"]]
    words = [dict(w) for w in t["words"]]
    words[30]["text"] = "CORRECTED"
    r = client.put(f"/jobs/{jid}/transcript", json={"words": words})
    check("correction accepted", r.status_code == 200, r.text[:200])
    check("one correction recorded", r.json()["edits_applied"] == 1, r.text[:200])
    check("correction visible in the served transcript",
          r.json()["words"][30]["text"] == "CORRECTED")
    check("fixups still applied alongside it", r.json()["words"][25]["text"] == "FIXED")
    check("done job drops back to planned — its clips now caption stale text",
          client.get(f"/jobs/{jid}").json()["state"] == "planned")
    check("CUT POINTS UNCHANGED by a text correction — the core invariant",
          json.dumps(client.get(f"/jobs/{jid}").json()["clips"]) == cuts_before)

    retimed = [dict(w) for w in words]
    retimed[30]["start"] = retimed[30]["start"] - 0.5
    check("retiming a word is refused",
          client.put(f"/jobs/{jid}/transcript", json={"words": retimed}).status_code == 422)
    check("adding a word is refused",
          client.put(f"/jobs/{jid}/transcript",
                     json={"words": [*words, {"text": "x", "start": 999.0, "end": 999.5}]}
                     ).status_code == 422)
    check("removing a word is refused",
          client.put(f"/jobs/{jid}/transcript",
                     json={"words": words[:-1]}).status_code == 422)
    check("timings survived every refusal",
          client.get(f"/jobs/{jid}/transcript").json()["words"][30]["start"] == 15.0)

    r = client.post(f"/jobs/{jid}/render")
    job = wait(client, jid, {"done", "failed"})
    check("re-render after a correction succeeds", job["state"] == "done",
          job.get("error") or "")
    corrected_ass = "\n".join(
        f.read_text(encoding="utf-8")
        for f in (SETTINGS.data_dir / jid / ".work").glob("*.ass"))
    check("correction reached the burned-in captions",
          "CORRECTED" in corrected_ass and "word30" not in corrected_ass)
    check("still no model call — corrections are stage 5 only",
          len(SEEN_MODELS) == 1, str(SEEN_MODELS))
    # The overlay now lives in SQLite too (qatf.db in the same .work directory,
    # word_edits table scoped by job id), not a word-edits.json file — read it
    # back directly with a fresh connection rather than through qatf.core.db, so
    # this check does not share a cached thread-local handle with the app under
    # test (see qatf.core.db.close's docstring for why that matters).
    import sqlite3 as _sqlite3_edits

    def _overlay_rows(job_id: str) -> int:
        con = _sqlite3_edits.connect(SETTINGS.data_dir / job_id / ".work" / "qatf.db")
        try:
            return con.execute(
                "SELECT COUNT(*) FROM word_edits WHERE scope=?", (job_id,)).fetchone()[0]
        finally:
            con.close()

    # the transcript cache lives in SQLite (qatf.db in the same .work
    # directory), not a words-*.json file — read it back the same way
    # transcript_for does, with the key built from this job's own options, and
    # check the correction never reached the raw row
    _raw_key = pipeline.cache_key("large-v3", "ar", None, "بايثون فلاتر")
    _raw_cached = pipeline.read_cache(SETTINGS.data_dir / jid / ".work", _raw_key)
    check("overlay stored beside the cache, not inside it",
          _overlay_rows(jid) == 1
          and _raw_cached is not None
          and all(w.text != "CORRECTED" for w in _raw_cached.words))

    r = client.put(f"/jobs/{jid}/transcript", json={"words": pristine})
    check("re-submitting the untouched transcript clears corrections",
          r.json()["edits_applied"] == 0 and r.json()["words"][30]["text"] == "word30")
    check("cleared overlay is removed, not left empty", _overlay_rows(jid) == 0)

    section("transcript edits say who made them")
    check("GET lists edits, each with a by",
          all("by" in e for e in client.get(f"/jobs/{jid}/transcript").json()["edits"]))
    _wd = SETTINGS.data_dir / jid / ".work"
    pipeline.edits.add_spelling(_wd, jid, [pipeline.edits.Edit(
        40, "word40", "SPELLED", by="spelling")])
    g = client.get(f"/jobs/{jid}/transcript").json()
    check("a spelling fix is listed as spelling",
          [(e["index"], e["by"]) for e in g["edits"]] == [(40, "spelling")], str(g["edits"]))
    check("and it reads in the served words", g["words"][40]["text"] == "SPELLED")
    same = [dict(w) for w in g["words"]]
    r = client.put(f"/jobs/{jid}/transcript", json={"words": same})
    check("PUT of the unchanged transcript keeps a spelling edit's by",
          [(e["index"], e["by"]) for e in r.json()["edits"]] == [(40, "spelling")],
          r.text[:300])
    same[41]["text"] = "BYHAND"
    r = client.put(f"/jobs/{jid}/transcript", json={"words": same})
    check("a person's edit beside it is hand",
          {e["index"]: e["by"] for e in r.json()["edits"]} == {40: "spelling", 41: "hand"})
    same[40]["text"] = "word40"
    r = client.put(f"/jobs/{jid}/transcript", json={"words": same})
    check("PUT restoring the raw word removes the spelling edit",
          [e["index"] for e in r.json()["edits"]] == [41]
          and r.json()["words"][40]["text"] == "word40", r.text[:300])
    same[41]["text"] = "word41"
    client.put(f"/jobs/{jid}/transcript", json={"words": same})

    from qatf.core import db as _db_by
    with _db_by.transaction(_wd / "qatf.db") as _c:
        _c.execute("INSERT INTO word_edits (scope, idx, was, text, made_by) "
                   "VALUES (?,?,?,?,'x')", (jid, 50, "word50", "ODD"))
    _db_by.close(_wd / "qatf.db")
    r = client.get(f"/jobs/{jid}/transcript")
    check("an unknown stored made_by reads as hand, not a 500",
          r.status_code == 200
          and [e["by"] for e in r.json()["edits"] if e["index"] == 50] == ["hand"],
          r.text[:200])
    client.put(f"/jobs/{jid}/transcript", json={"words": same})

    section("transcript correction — a PUT before any GET marks the scope (finding 2)")
    # `edits.save` never wrote the `imported` marker before this fix — only the
    # legacy-import path did — and `put_transcript` never calls `load` first.
    # A pre-SQLite job whose word-edits.json still exists could take a PUT
    # with no GET ever having run, leave the marker unset, and have the
    # documented undo (PUT the pristine transcript back) silently revert
    # itself on the very next read. Reproduce it with nothing but the public
    # endpoints: a fresh job, a legacy file dropped into its .work directory
    # the way an old install would have left one, and PUT twice with no GET
    # ever in between.
    nid = client.post("/jobs", json={"path": "talk.mp4", "auto_render": False,
                                     "device": "cpu"}).json()["id"]
    wait(client, nid, {"planned", "failed", "done"})
    nwork = SETTINGS.data_dir / nid / ".work"
    (nwork / pipeline.edits.FILENAME).write_text(
        json.dumps({"edits": [{"index": 7, "was": "word7", "text": "LEGACY-GHOST"}]}),
        encoding="utf-8")
    # fake_transcribe's output is deterministic (word0..word259 at i*0.5s), so
    # the baseline is known here without ever reading it back through GET.
    npristine = [{"text": f"word{i}", "start": i * 0.5, "end": i * 0.5 + 0.45}
                for i in range(260)]
    ncorrected = [dict(w) for w in npristine]
    ncorrected[10]["text"] = "APICORRECT"
    r1 = client.put(f"/jobs/{nid}/transcript", json={"words": ncorrected})
    check("PUT with no prior GET is accepted", r1.status_code == 200, r1.text[:200])
    r2 = client.put(f"/jobs/{nid}/transcript", json={"words": npristine})
    check("clearing it — still no GET ever run — is accepted", r2.status_code == 200,
          r2.text[:200])
    served = client.get(f"/jobs/{nid}/transcript").json()
    check("THE CLEAR STICKS ON THE FIRST READ — it must not resurrect the "
          "legacy file's correction just because save() ran with no load() "
          "before it, and must not resurrect the API correction either",
          served["words"][7]["text"] == "word7"
          and served["words"][10]["text"] == "word10",
          str(served["words"][7:11]))

    from qatf.core.types import Word as _W
    from qatf.jobs import worker as _worker

    def _repeated(from_srt=False):
        words = [_W("a", 0.0, 0.1)] + [_W("dup", 0.1 + i / 10, 0.2 + i / 10)
                                       for i in range(5)]
        return Transcript(words, from_srt=from_srt)

    _supplied, _blanked = _worker.baseline_words(_repeated(True), {})
    check("repeated words typed in SRT are kept",
          not _blanked and [w.text for w in _supplied] == ["a"] + ["dup"] * 5)
    # baseline_words now returns (words, blanked) instead of discarding the
    # repair count — see qatf/jobs/worker.py — so every caller unpacks a pair.
    _base, _base_blanked = _worker.baseline_words(_repeated(), {})
    check("repair reaches the read path, so captions and GET /transcript agree",
          [w.text for w in _base] == ["a", "dup", "", "", "", ""],
          str([w.text for w in _base]))
    check("and the word count the PUT contract depends on is unchanged",
          len(_base) == 6)

    section("output sizes come from the record, not the filesystem")
    # to_response used to stat() every output on every read, which measured 75%
    # of GET /jobs and scaled with the job count on the endpoint clients poll.
    # The record now lives in qatf.db, not job.json, so it is read and rewritten
    # through the database directly here rather than through the filesystem.
    import sqlite3 as _sqlite3_rec

    def _read_doc(job_id: str) -> dict:
        con = _sqlite3_rec.connect(SETTINGS.data_dir / "qatf.db")
        try:
            return json.loads(con.execute(
                "SELECT doc FROM jobs WHERE id=?", (job_id,)).fetchone()[0])
        finally:
            con.close()

    def _write_doc(job_id: str, doc: dict) -> None:
        con = _sqlite3_rec.connect(SETTINGS.data_dir / "qatf.db")
        try:
            con.execute("UPDATE jobs SET doc=? WHERE id=?",
                       (json.dumps(doc, ensure_ascii=False), job_id))
            con.commit()
        finally:
            con.close()

    rec = _read_doc(jid)
    check("worker recorded a size per rendered clip",
          set(rec["output_sizes"]) == set(rec["outputs"]) and rec["outputs"],
          str(rec.get("output_sizes")))
    listed = client.get(f"/jobs/{jid}").json()["outputs"]
    check("sizes reach the wire", all(o["size_bytes"] > 0 for o in listed),
          str(listed))
    # delete the file: a stat-based implementation reports 0, a record-based one
    # still reports the truth. This is the check that proves the syscall is gone.
    victim = SETTINGS.data_dir / jid / "clips" / listed[0]["name"]
    kept = victim.read_bytes()
    victim.unlink()
    after = client.get(f"/jobs/{jid}").json()["outputs"][0]["size_bytes"]
    check("no stat() on the read path", after == listed[0]["size_bytes"],
          f"{after} vs {listed[0]['size_bytes']}")
    victim.write_bytes(kept)
    # a record written before output_sizes existed must still report the truth
    legacy_id = client.post("/jobs", json={"path": "talk.mp4", "auto_render": False,
                                           "device": "cpu"}).json()["id"]
    wait(client, legacy_id, {"planned", "failed", "done"})
    (SETTINGS.data_dir / legacy_id / "clips").mkdir(parents=True, exist_ok=True)
    (SETTINGS.data_dir / legacy_id / "clips" / "99-legacy.mp4").write_bytes(b"x" * 4096)
    rec2 = _read_doc(legacy_id)
    rec2["outputs"] = ["99-legacy.mp4"]
    rec2.pop("output_sizes", None)
    _write_doc(legacy_id, rec2)
    # a fresh store reads whatever is in the database now, same as the running
    # one would — there is no in-memory cache left to go stale between them.
    app2 = create_app(SETTINGS)
    with TestClient(app2) as c2:
        legacy = c2.get(f"/jobs/{legacy_id}").json()["outputs"]
    check("a record with no stored sizes falls back to stat, not zero",
          legacy and legacy[0]["size_bytes"] == 4096, str(legacy))

    section("track mode reaches the encoder")
    # REFRAME_MODES advertised three modes while JobOptions offered two, so the
    # server had no path to the new stage at all — and the moment `track` was
    # added to the schema without wiring the worker, every job would have died
    # at stage 5 with a 500 AFTER transcribing. These checks fail if either half
    # is missing.
    _opts = spec["components"]["schemas"]["JobOptions"]["properties"]
    check("track is offered on the wire",
          "track" in _opts["reframe"]["enum"], str(_opts["reframe"]))
    check("the tier is offered with it", "track_tier" in _opts)

    SEEN_TRACKING: list[tuple] = []

    def fake_track_clips(video, clips, work, src, *, tier="balanced"):
        SEEN_TRACKING.append((src, tier, len(clips)))
        return [Track(keyframes=[Keyframe(0.0, 0.30), Keyframe(1.0, 0.60)],
                      detector="yunet", tier=tier, coverage=0.9)
                for _ in clips]

    real_track_clips, real_probe = pipeline.track_clips, worker.probe_video
    pipeline.track_clips = fake_track_clips
    worker.probe_video = lambda path: {"width": 1920, "height": 1080}
    RENDERED.clear()
    try:
        tid = client.post("/jobs", json={"path": "talk.mp4", "reframe": "track",
                                         "track_tier": "best", "device": "cpu"}
                          ).json()["id"]
        tjob = wait(client, tid, {"done", "failed"})
    finally:
        pipeline.track_clips, worker.probe_video = real_track_clips, real_probe

    check("a track job runs to completion", tjob["state"] == "done", str(tjob.get("error")))
    check("stage 4c got the SOURCE dimensions, not the output ones — the crop "
          "path is normalised against the source frame",
          bool(SEEN_TRACKING) and SEEN_TRACKING[0][0] == (1920, 1080),
          str(SEEN_TRACKING))
    check("the requested tier reaches stage 4b rather than the default",
          bool(SEEN_TRACKING) and SEEN_TRACKING[0][1] == "best", str(SEEN_TRACKING))
    check("the solved track reaches ffmpeg as a sendcmd script",
          bool(RENDERED) and any("sendcmd=f=" in " ".join(cmd) for cmd in RENDERED),
          f"{len(RENDERED)} renders")

    section("input validation at the boundary")
    # `language` lands in the transcript cache FILENAME, so a traversal there is
    # an arbitrary file write, not a cosmetic bug.
    check("traversal in language rejected",
          client.post("/jobs", json={"path": "talk.mp4",
                                     "language": "../../../../tmp/pwned"}
                      ).status_code == 422)
    check("a real language code still accepted",
          client.post("/jobs", json={"path": "talk.mp4", "language": "ar",
                                     "auto_render": False}).status_code == 202)
    # WhisperModel takes a "size OR path" — a free string here chooses what code
    # the server downloads and loads.
    for bad in ["evil-user/backdoored-ct2-model", "/etc", "../../secrets"]:
        check(f"whisper {bad!r} rejected",
              client.post("/jobs", json={"path": "talk.mp4", "whisper": bad}
                          ).status_code == 422)
    check("a real whisper size still accepted",
          client.post("/jobs", json={"path": "talk.mp4", "whisper": "small",
                                     "auto_render": False}).status_code == 202)

    # a plan bypasses JobOptions.clips entirely — without a cap, one request
    # queues thousands of ffmpeg encodes
    flood = {"clips": [{"start": i, "end": i + 1, "title": "x"} for i in range(5000)]}
    check("oversized plan rejected",
          client.put(f"/jobs/{jid}/plan", json=flood).status_code == 422)
    # `1e999` parses as inf, which satisfies gt=0 and end>start, persists into
    # the plan and reaches ffmpeg as `-t inf`. Sent as a raw body because a JSON
    # encoder refuses to emit it — which is exactly why it has to be caught
    # server-side rather than assumed impossible.
    JSON = {"content-type": "application/json"}
    check("infinite clip end rejected",
          client.put(f"/jobs/{jid}/plan", headers=JSON,
                     content='{"clips": [{"start": 0, "end": 1e999, "title": "x"}]}'
                     ).status_code == 422)
    check("NaN clip end rejected",
          client.put(f"/jobs/{jid}/plan", headers=JSON,
                     content='{"clips": [{"start": 0, "end": NaN, "title": "x"}]}'
                     ).status_code == 422)
    check("absurd clip length rejected",
          client.put(f"/jobs/{jid}/plan",
                     json={"clips": [{"start": 0, "end": 10_000_000, "title": "x"}]}
                     ).status_code == 422)
    check("non-finite word timing rejected",
          client.put(f"/jobs/{jid}/transcript", headers=JSON,
                     content='{"words": [{"text": "x", "start": 1e999, "end": 2}]}'
                     ).status_code == 422)

    # FastAPI's default 422 embeds the offending input, which (a) cannot be
    # serialised when it is inf and (b) reflects caller content back
    bad = client.put(f"/jobs/{jid}/plan", headers=JSON,
                     content='{"clips": [{"start": 0, "end": 1e999, "title": "SENTINEL"}]}')
    check("a validation error is the documented {detail: string} shape",
          isinstance(bad.json().get("detail"), str), bad.text[:200])
    check("the rejected input is not echoed back", "SENTINEL" not in bad.text, bad.text[:200])

    # The check above only exercises the error FastAPI composes, where the
    # handler strips the `input` field. A validator that formats the value into
    # its OWN message bypasses that entirely — the value comes back as part of
    # the reason. All three of these reflected caller content while the check
    # above passed, and a live server is what surfaced it. Each field is listed
    # separately so a regression names the one that broke.
    for field, value in [("whisper", "ZZSENTINELZZ"), ("preset", "ZZSENTINELZZ"),
                         ("resolution", "ZZSENTINELZZ")]:
        r = client.post("/jobs", json={"path": "talk.mp4", field: value})
        check(f"{field}: rejected", r.status_code == 422, str(r.status_code))
        check(f"{field}: custom validator does not echo the value either",
              "ZZSENTINELZZ" not in r.text, r.text[:150])
        check(f"{field}: the caller is still told what IS allowed",
              len(r.json().get("detail", "")) > 20, r.text[:120])
    check("the reason and location still reach the caller",
          "end" in bad.json()["detail"], bad.json()["detail"][:160])

    # Chosen 2026-10-17 from real renders: `box` by default; `pill`, `marker`
    # and the earlier `youtube` look offered; `pop` stays valid as the fallback.
    check("caption_style defaults to box", JobOptions().caption_style == "box")
    for _style in ("box", "pill", "marker", "youtube", "pop"):
        check(f"caption_style accepts {_style}",
              JobOptions(caption_style=_style).caption_style == _style)
    # The schema's Literal is written by hand (pydantic needs literals), so it
    # is the one copy of the style list that can drift from the constant.
    from typing import get_args as _get_args

    from qatf.core.constants import CAPTION_STYLES as _STYLES
    check("the schema offers exactly CAPTION_STYLES",
          set(_get_args(JobOptions.model_fields["caption_style"].annotation)) == set(_STYLES),
          str(_get_args(JobOptions.model_fields["caption_style"].annotation)))
    _r = client.post("/jobs", json={"path": "talk.mp4", "caption_style": "sparkly"})
    check("an unknown caption_style is refused at the boundary", _r.status_code == 422)
    check("and the 422 does not echo the rejected value back",
          "sparkly" not in _r.text, _r.text[:200])

    # Task 6's gate — `resolve_style` and `store.update(caption_style_used=...)`
    # both run only under `opts.get("captions", True)` — is pinned from OUTSIDE
    # the worker here: a job that burns in no captions must not claim a style
    # was used. Read through the WIRE now that `JobResponse` carries the field
    # (fix round 1 of Task 7) — a stronger check than reading the store
    # directly, since it is the value an actual caller would see.
    _r = client.post("/jobs", json={"path": "talk.mp4", "captions": False})
    check("captions-disabled job accepted", _r.status_code == 202, str(_r.status_code))
    _nocap_jid = _r.json()["id"]
    _nocap_job = wait(client, _nocap_jid, {"done", "failed"})
    check("captions-disabled job finishes", _nocap_job["state"] == "done",
          _nocap_job.get("error") or "")
    check("caption_style_used stays empty when captions are off",
          client.get(f"/jobs/{_nocap_jid}").json()["caption_style_used"] == "",
          repr(client.get(f"/jobs/{_nocap_jid}").json()["caption_style_used"]))

    # Fix round 1: `jobs/worker.py` used to compute `style_used` (for the
    # record) without ever forwarding it into the `render_all` call that
    # actually renders — so a job requesting "pop" was RECORDED as pop and
    # RENDERED as youtube wherever a measurer resolved. Pin the wiring by
    # capturing the `style` keyword `build_ass` actually receives. Patched as
    # seen from the `encode` module: `encode.py` does
    # `from .captions import build_ass`, which binds the name in `encode`'s
    # OWN namespace, so patching `captions.build_ass` would leave encode.py's
    # already-bound reference untouched and prove nothing.
    _captured_styles: list[str | None] = []
    _real_build_ass = encode.build_ass

    def _capture_build_ass(*args, **kwargs):
        _captured_styles.append(kwargs.get("style"))
        return _real_build_ass(*args, **kwargs)

    encode.build_ass = _capture_build_ass
    try:
        _r = client.post("/jobs", json={"path": "talk.mp4", "caption_style": "pop"})
        check("caption_style=pop job accepted", _r.status_code == 202, str(_r.status_code))
        _pop_jid = _r.json()["id"]
        _pop_job = wait(client, _pop_jid, {"done", "failed"})
        check("caption_style=pop job finishes", _pop_job["state"] == "done",
              _pop_job.get("error") or "")
        check("the worker forwards caption_style into render_all -> build_ass",
              bool(_captured_styles) and _captured_styles[-1] == "pop",
              str(_captured_styles))
    finally:
        encode.build_ass = _real_build_ass

    section("plan round trip")
    edited = [{"start": 20.0, "end": 61.0, "title": "hand edited",
               "hook": "", "why": "", "score": 1.0}]
    r = client.put(f"/jobs/{jid}/plan", json={"clips": edited})
    check("plan replaced", r.status_code == 200, str(r.status_code))
    check("edit re-snapped to word times",
          abs(r.json()[0]["start"] - (20.0 - 0.15)) < 0.3, str(r.json()[0]["start"]))
    check("state back to planned", client.get(f"/jobs/{jid}").json()["state"] == "planned")
    # The label is derived on read, never echoed. A hand-edited clip gets
    # measured against the job's range like any other.
    _short_edit = [{"start": 20.0, "end": 25.0, "title": "hand edited short",
                    "hook": "", "why": "", "score": 1.0, "out_of_range": None}]
    _r = client.put(f"/jobs/{jid}/plan", json={"clips": _short_edit, "snap": False})
    check("a hand-edited short clip comes back flagged, not echoed",
          _r.json()[0]["out_of_range"] == "short", str(_r.json()[0]))
    client.put(f"/jobs/{jid}/plan", json={"clips": edited, "snap": False})
    r = client.put(f"/jobs/{jid}/plan", json={"clips": edited, "snap": False})
    check("snap:false leaves boundaries alone", r.json()[0]["start"] == 20.0,
          str(r.json()[0]["start"]))
    check("backwards clip rejected",
          client.put(f"/jobs/{jid}/plan",
                     json={"clips": [{"start": 9, "end": 3, "title": "x"}]}
                     ).status_code == 422)
    check("empty plan rejected",
          client.put(f"/jobs/{jid}/plan", json={"clips": []}).status_code == 422)

    settle(client)  # let any orphaned background job from the checks above finish
    models_before = len(SEEN_MODELS)
    r = client.post(f"/jobs/{jid}/render")
    check("render accepted", r.status_code == 202, str(r.status_code))
    job = wait(client, jid, {"done", "failed"})
    check("re-render replaced outputs",
          job["state"] == "done" and len(job["outputs"]) == 1,
          f"{job['state']} {len(job['outputs'])} {job.get('error')}")
    # a delta, not an absolute — other sections legitimately start jobs of their
    # own, and an absolute count silently couples this check to their order
    check("no model call on re-render", len(SEEN_MODELS) == models_before,
          f"{models_before} -> {len(SEEN_MODELS)}")

    section("upload job, auto_render off")
    with open(MEDIA / "talk.mp4", "rb") as fh:
        r = client.post("/jobs/upload",
                        files={"file": ("clip.mp4", fh, "video/mp4")},
                        data={"options": json.dumps({"auto_render": False,
                                                     "device": "cpu", "per_line": 2})})
    check("upload accepted", r.status_code == 202, r.text[:200])
    uid = r.json()["id"]
    job = wait(client, uid, {"planned", "failed", "done"})
    check("stops at planned", job["state"] == "planned", job.get("error") or "")
    check("no clips rendered yet", job["outputs"] == [])
    check("upload stored in job dir", "source" in job["video"])
    check("per_line carried through", job["options"]["per_line"] == 2)
    check("an ordinary upload uses the original path", not job["has_srt"])

    section("uploading an SRT with a video")
    _srt_bytes = "1\n00:00:01,000 --> 00:00:03,000\nمرحبا بكم".encode()
    _before_srt = len(client.get("/jobs").json()["jobs"])
    for _name, _body, _status in [
        ("private.txt", _srt_bytes, 415),
        ("private.srt", b"private invalid text", 422),
        ("private.srt", b"a" * (pipeline.srt.MAX_BYTES + 1), 413),
    ]:
        r = client.post("/jobs/upload", files={
            "file": ("video.mp4", b"video"), "srt": (_name, _body)})
        check(f"SRT rejected with {_status} without reflecting caller text",
              r.status_code == _status and "private" not in r.text)
    check("invalid SRTs leave no job",
          len(client.get("/jobs").json()["jobs"]) == _before_srt)

    def _fake_alignment(wav, cues, size, device, language):
        assert cues == [pipeline.srt.Cue(1, 3, "مرحبا بكم")]
        return Transcript([Word("مرحبا", 1.32, 1.74), Word("بكم", 2, 2.67)],
                          "ar", device=device, from_srt=True)

    _original_alignment = pipeline.srt._align
    pipeline.srt._align = _fake_alignment
    try:
        r = client.post("/jobs/upload", files={
            "file": ("a.mp4", b"video"), "srt": ("../private.SRT", _srt_bytes)},
            data={"options": json.dumps({"auto_render": False, "device": "cpu"})})
        check("SRT and video accepted together", r.status_code == 202 and r.json()["has_srt"])
        _sid = r.json()["id"]
        _job = wait(client, _sid, {"planned", "failed"})
        check("SRT reaches the selection stage", _job["state"] == "planned", _job["error"])
        _source = SETTINGS.data_dir / _sid / "source"
        check("a subtitle name never chooses a path",
              sorted(p.name for p in _source.iterdir()) == ["a.mp4", "subtitles.srt"])
        _readback = client.get(f"/jobs/{_sid}/transcript").json()
        check("aligned words survive the cache and transcript endpoint",
              _readback["timing_source"] == "asr" and _readback["words"] == [
                  {"text": "مرحبا", "start": 1.32, "end": 1.74},
                  {"text": "بكم", "start": 2, "end": 2.67}])
        check("deleting the test job also removes its SRT",
              client.delete(f"/jobs/{_sid}").status_code == 204 and not _source.exists())
    finally:
        pipeline.srt._align = _original_alignment

    section("validation and errors")
    check("bad extension rejected",
          client.post("/jobs/upload", files={"file": ("x.txt", b"a", "text/plain")},
                      data={"options": "{}"}).status_code == 415)
    big = b"\0" * (SETTINGS.max_upload_bytes + 1024)
    check("oversize upload rejected",
          client.post("/jobs/upload", files={"file": ("big.mp4", big, "video/mp4")},
                      data={"options": "{}"}).status_code == 413)
    check("malformed options rejected",
          client.post("/jobs/upload", files={"file": ("a.mp4", b"a", "video/mp4")},
                      data={"options": "not json"}).status_code == 422)
    check("path escape rejected",
          client.post("/jobs", json={"path": "../../etc/passwd"}).status_code == 403)
    check("absolute path escape rejected",
          client.post("/jobs", json={"path": str(SCRATCH / "data")}).status_code == 403)
    check("missing file 404",
          client.post("/jobs", json={"path": "nope.mp4"}).status_code == 404)
    check("min_len > max_len rejected",
          client.post("/jobs", json={"path": "talk.mp4", "min_len": 90,
                                     "max_len": 30}).status_code == 422)
    check("unknown reframe rejected",
          client.post("/jobs", json={"path": "talk.mp4",
                                     "reframe": "zoom"}).status_code == 422)
    check("unknown codec rejected",
          client.post("/jobs", json={"path": "talk.mp4",
                                     "codec": "av1"}).status_code == 422)
    check("bad resolution rejected at the boundary, not mid-job",
          client.post("/jobs", json={"path": "talk.mp4",
                                     "resolution": "enormous"}).status_code == 422)
    check("valid resolution forms accepted",
          all(client.post("/jobs", json={"path": "talk.mp4", "auto_render": False,
                                         "resolution": r}).status_code == 202
              for r in ("source", "4k", "1216x2160")))
    check("unknown job 404", client.get("/jobs/deadbeef").status_code == 404)
    check("cancel on finished job 409", client.post(f"/jobs/{jid}/cancel").status_code == 409)

    section("listing and deletion")
    check("list returns jobs", len(client.get("/jobs").json()["jobs"]) >= 2)
    check("list filters by state",
          all(j["state"] == "planned"
              for j in client.get("/jobs", params={"state": "planned"}).json()["jobs"]))
    check("delete works", client.delete(f"/jobs/{uid}").status_code == 204)
    check("deleted job gone", client.get(f"/jobs/{uid}").status_code == 404)
    check("deleted job dir removed", not (SETTINGS.data_dir / uid).exists())

    section("restart recovery")
    store = JobStore(SETTINGS.data_dir)
    check("jobs reloaded from disk", store.get(jid) is not None)
    check("reloaded job keeps terminal state", store.get(jid).state == "done")
    store.shutdown()

    section("sqlite persistence")
    import sqlite3 as _sqlite3

    _dbp = SETTINGS.data_dir / "qatf.db"
    check("the store keeps its records in one database file", _dbp.exists(),
          str(_dbp))
    _con = _sqlite3.connect(_dbp)
    _rows = _con.execute("SELECT count(*) FROM jobs").fetchone()[0]
    check("jobs are rows, not files", _rows > 0, str(_rows))

    # The old version of this check only confirmed an index NAMED
    # ix_jobs_state existed in sqlite_master — true even if `list()` were
    # rewritten to fetch every row and filter in Python (the exact regression
    # ix_jobs_state exists to prevent), since nothing there asks whether any
    # query actually USES the index. Capture the real SQL `JobStore.list()`
    # runs via a trace callback — not a hand-copied string, the literal query
    # the store executes — then ask the query planner what it did with it.
    # That is the only way to prove the index is load-bearing rather than
    # merely present.
    from qatf.core import db as _db

    _store = app.state.store
    _store_con = _db.connect(_store.db_path)
    _captured: list[str] = []
    _store_con.set_trace_callback(lambda sql: _captured.append(sql))
    try:
        _store.list(state="planned")
    finally:
        _store_con.set_trace_callback(None)
    _state_query = next((s for s in _captured if "FROM jobs" in s and "WHERE" in s), None)
    _plan = ([tuple(r) for r in
              _store_con.execute("EXPLAIN QUERY PLAN " + _state_query).fetchall()]
             if _state_query else [])
    check("?state= has an index to use, rather than scanning every record",
          _state_query is not None
          and any("SEARCH jobs USING INDEX ix_jobs_state" in (r[-1] or "") for r in _plan),
          f"query={_state_query!r} plan={_plan}")

    # The failure this whole change exists to remove. A record truncated by a
    # crash used to be dropped SILENTLY by _recover's bare `continue`, so the
    # job vanished with no error anywhere.
    #
    # This check used to be `SELECT count(*) FROM jobs WHERE doc IS NULL`, but
    # `doc` is declared TEXT NOT NULL in the schema (qatf/core/db.py) — sqlite
    # rejects a NULL insert into that column outright, so the query could never
    # return non-zero. The check could not fail, which means it was measuring
    # nothing (the same reason this project asserts its render control FAILS:
    # see CLAUDE.md's working agreements). Prove the actual property instead:
    # open a real transaction, insert a row, blow up before it commits, and
    # confirm the row never landed — through a connection `qatf.core.db`'s
    # thread-local cache never touches, so there is no cached-handle shortcut
    # making a torn write look consistent.
    import uuid

    from qatf.core import db

    class _SimulatedCrash(Exception):
        pass

    _torn_id = "torn-" + uuid.uuid4().hex[:12]
    try:
        with db.transaction(_dbp) as _tcon:
            _tcon.execute(
                "INSERT INTO jobs (id, state, created_at, updated_at, doc) "
                "VALUES (?,?,?,?,?)",
                (_torn_id, "queued", "2026-01-01T00:00:00", "2026-01-01T00:00:00",
                 "{}"),
            )
            raise _SimulatedCrash("crash mid-write, before commit")
    except _SimulatedCrash:
        pass

    _fresh = _sqlite3.connect(_dbp)  # bypasses db.connect()'s per-thread cache
    _found = _fresh.execute(
        "SELECT count(*) FROM jobs WHERE id=?", (_torn_id,)).fetchone()[0]
    _fresh.close()
    check("no record is half-written — a transaction either lands or does not",
          _found == 0, f"found {_found} rows for the row that never committed")
    _con.close()

section("url sources — stage 0 and the caption path")
# `fetch.download` is faked at the same depth as ffmpeg and Whisper: the network
# is the only thing stubbed, so the URL boundary, the job state machine, the
# caption parse, the cache key split and the bounded snap tail all run for real.
from qatf.pipeline import fetch as _fetch  # noqa: E402


def _caption_doc(tokens: int = 260, step_ms: int = 500, word_level: bool = True) -> dict:
    """A json3 document shaped like YouTube's: 4 tokens per event, the first
    segment carrying no offset (which means zero, not missing)."""
    events: list[dict] = [{"tStartMs": 0, "dDurationMs": tokens * step_ms, "id": 1}]
    for start in range(0, tokens, 4):
        chunk = range(start, min(start + 4, tokens))
        segs = []
        for position, index in enumerate(chunk):
            seg: dict = {"utf8": f"word{index}"}
            if position and word_level:
                seg["tOffsetMs"] = position * step_ms
            segs.append(seg)
        events.append({"tStartMs": start * step_ms, "dDurationMs": 4 * step_ms,
                       "segs": segs})
    return {"events": events}


NEXT_CAPTIONS: list = [_caption_doc()]


#: What the fake finds on YouTube: a picture's bytes or None, and a title. And
#: whether each download was asked for the picture.
THUMBNAILS: list[bytes | None] = [None]
TITLES: list[str] = ["a title"]
ASKED_THUMBNAIL: list[bool] = []


def fake_download(url, dest, *, language=None, want_captions=True, on_progress=None,
                  want_thumbnail=False):
    ASKED_THUMBNAIL.append(want_thumbnail)
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    video = dest / "source.mp4"
    video.write_bytes(b"\0" * 1024)
    # Drive the progress callback the way yt-dlp would: a partial reading,
    # then the closing one. Faking the SIGNATURE without CALLING it would let
    # the wiring rot silently — this fake is the only place the stage 0
    # progress path runs without a network.
    if on_progress is not None:
        on_progress(_fetch.FetchProgress(downloaded_bytes=256,
                                         total_bytes=1024, file_index=1))
        on_progress(_fetch.FetchProgress(downloaded_bytes=1024,
                                         total_bytes=1024, file_index=1,
                                         final=True))
    captions = None
    if want_captions and NEXT_CAPTIONS[0] is not None:
        captions = dest / "source.ar-orig.json3"
        captions.write_text(json.dumps(NEXT_CAPTIONS[0]), encoding="utf-8")
    picture = None
    if want_thumbnail and THUMBNAILS[0] is not None:
        picture = dest / "source.webp"
        picture.write_bytes(THUMBNAILS[0])
    return _fetch.Fetched(video=video, captions=captions, title=TITLES[0],
                          duration=130.0, video_id="vid", language=language,
                          thumbnail=picture)


_fetch.download = fake_download
URL = "https://youtu.be/j5HVqFaa2Ts"

with TestClient(create_app(settings=SETTINGS)) as client:
    # -- the boundary, over HTTP -------------------------------------------
    for bad, why in [("file:///etc/passwd", "file scheme"),
                     ("https://evil.example/x", "host off the allowlist"),
                     ("https://youtube.com@evil.example/x", "userinfo")]:
        r = client.post("/jobs/url", json={"url": bad})
        check(f"POST /jobs/url refuses {why} with 403", r.status_code == 403,
              f"{r.status_code} {r.text[:90]}")
        check(f"the {why} refusal does not echo the url back",
              "evil" not in r.text and "passwd" not in r.text, r.text[:90])

    # -- the happy path: captions replace stage 2 --------------------------
    NEXT_CAPTIONS[0] = _caption_doc()
    r = client.post("/jobs/url", json={
        "url": URL, "language": "ar", "auto_render": False,
        "transcript_source": "captions"})
    check("POST /jobs/url accepts a youtube url", r.status_code == 202, r.text[:120])
    job_id = r.json()["id"]
    check("the job records its source and url", r.json()["source"] == "youtube"
          and r.json()["url"] == URL, json.dumps(r.json())[:140])

    job = wait(client, job_id, {"planned", "failed"})
    check("a url job reaches planned", job["state"] == "planned",
          f"{job['state']} {job.get('error')}")

    body = client.get(f"/jobs/{job_id}/transcript").json()
    check("the transcript came from the caption track",
          body["timing_source"] == "captions", json.dumps(body)[:140])
    check("and carries every token", body["word_count"] == 260,
          str(body["word_count"]))
    check("a caption job reports no transcription device",
          client.get(f"/jobs/{job_id}").json()["device"] is None)

    check("a url job records the source title",
          client.get(f"/jobs/{job_id}").json()["source_title"] == "a title",
          json.dumps(client.get(f"/jobs/{job_id}").json().get("source_title")))
    _fetched = client.get(f"/jobs/{job_id}").json()["fetch_progress"]
    check("a url job records stage 0 progress on the record",
          _fetched is not None, json.dumps(_fetched))
    # Both readings land inside one throttle window, so the CLOSING one has to
    # win. Otherwise a finished download is recorded forever as partway through
    # — a wrong number wearing an authoritative face.
    check("the closing reading beats the write throttle",
          _fetched["downloaded_bytes"] == 1024 and _fetched["total_bytes"] == 1024,
          json.dumps(_fetched))
    check("and it says which file of the fetch it was",
          _fetched["file_index"] == 1, json.dumps(_fetched))

    # The property the design turns on, end to end: with bounded ends the cut
    # closes exactly ON a word boundary rather than SNAP_TAIL past it.
    plan = client.get(f"/jobs/{job_id}/plan").json()
    starts = {round(w["start"], 6) for w in body["words"]}
    check("every clip ends exactly on a word onset — no tail past the bound",
          all(round(c["end"], 6) in starts for c in plan),
          str([c["end"] for c in plan]))

    # ...and the round trip re-snaps with the SAME tail, so it cannot drift.
    again = client.put(f"/jobs/{job_id}/plan",
                       json={"clips": plan, "snap": True}).json()
    check("re-snapping a caption plan is a fixed point",
          [(c["start"], c["end"]) for c in again] ==
          [(c["start"], c["end"]) for c in plan],
          str([(c["start"], c["end"]) for c in again][:2]))

    # -- transcript_source=whisper ignores the captions entirely -----------
    r = client.post("/jobs/url", json={
        "url": URL, "language": "ar", "auto_render": False,
        "transcript_source": "whisper"})
    whisper_id = r.json()["id"]
    job = wait(client, whisper_id, {"planned", "failed"})
    check("transcript_source=whisper reaches planned", job["state"] == "planned",
          f"{job['state']} {job.get('error')}")
    check("transcript_source=whisper never reads the caption track",
          client.get(f"/jobs/{whisper_id}/transcript").json()["timing_source"] == "asr")

    # -- a line-level track falls back to Whisper, loudly, without failing --
    NEXT_CAPTIONS[0] = _caption_doc(word_level=False)
    r = client.post("/jobs/url", json={
        "url": URL, "language": "ar", "auto_render": False,
        "transcript_source": "captions"})
    fallback_id = r.json()["id"]
    job = wait(client, fallback_id, {"planned", "failed"})
    check("a line-level caption track does not fail the job",
          job["state"] == "planned", f"{job['state']} {job.get('error')}")
    check("it falls back to Whisper rather than importing unusable timings",
          client.get(f"/jobs/{fallback_id}/transcript").json()["timing_source"] == "asr")

    # -- no captions at all -------------------------------------------------
    NEXT_CAPTIONS[0] = None
    r = client.post("/jobs/url", json={
        "url": URL, "language": "ar", "auto_render": False,
        "transcript_source": "auto"})
    none_id = r.json()["id"]
    job = wait(client, none_id, {"planned", "failed"})
    check("a video with no captions still completes via Whisper",
          job["state"] == "planned"
          and client.get(f"/jobs/{none_id}/transcript").json()["timing_source"] == "asr",
          f"{job['state']} {job.get('error')}")

    # -- the two cache key shapes cannot collide ---------------------------
    check("a caption transcript and a whisper transcript live in different rows",
          pipeline.asr.subs_cache_key("ar") != pipeline.cache_key("large-v3", "ar")
          and pipeline.asr.subs_cache_key("ar").startswith("subs-"),
          pipeline.asr.subs_cache_key("ar"))


section("settings overrides reach the next job, not a running one")
STORE = app.state.store
STORE.save_setting("llm_model", "saved/model-x")
check("a saved override wins over the injected settings",
      STORE.settings_for_job().llm_model == "saved/model-x",
      str(STORE.settings_for_job().llm_model))
STORE.clear_setting("llm_model")
check("clearing falls back to the injected/environment value",
      STORE.settings_for_job().llm_model == SETTINGS.llm_model,
      str(STORE.settings_for_job().llm_model))
# The table is a file someone can edit; the allowlist holds on read too.
STORE.save_setting("media_root", "/etc")
check("a non-editable key cannot be saved into effect",
      str(STORE.settings_for_job().media_root) == str(SETTINGS.media_root),
      str(STORE.settings_for_job().media_root))
STORE.clear_setting("media_root")
check("the injected settings still reach a job with no overrides saved",
      STORE.settings_for_job().llm_provider == SETTINGS.llm_provider,
      STORE.settings_for_job().llm_provider)


section("settings endpoints")
r = client.get("/settings")
check("GET /settings is 200", r.status_code == 200, str(r.status_code))
items = {i["key"]: i for i in r.json()["items"]}
check("every editable key is reported", set(items) == set(EDITABLE),
      str(sorted(items)))
check("no response body carries a credential",
      "sk-" not in r.text and "API_KEY" not in r.text, r.text[:200])
check("workers is flagged restart_required", items["workers"]["restart_required"])
check("llm_model is not", not items["llm_model"]["restart_required"])

r = client.put("/settings", json={"llm_model": "saved/model-y"})
check("PUT is 200", r.status_code == 200, r.text[:200])
after = {i["key"]: i for i in r.json()["items"]}
check("the saved value comes back", after["llm_model"]["value"] == "saved/model-y",
      str(after["llm_model"]))
check("and its source flips to saved", after["llm_model"]["source"] == "saved",
      after["llm_model"]["source"])
check("the override reaches what the next job would use",
      app.state.store.settings_for_job().llm_model == "saved/model-y")

r = client.delete("/settings/llm_model")
check("DELETE is 200", r.status_code == 200, str(r.status_code))
back = {i["key"]: i for i in r.json()["items"]}
check("source falls back off saved", back["llm_model"]["source"] != "saved",
      back["llm_model"]["source"])

r = client.put("/settings", json={"media_root": "/etc"})
check("a non-editable key is refused 422", r.status_code == 422, str(r.status_code))
check("the refusal names the allowed set", "llm_provider" in r.text, r.text[:200])
check("and does not echo the rejected key back",
      "media_root" not in r.text, r.text[:200])

r = client.put("/settings", json={"llm_base_url": "https://evil.example.com/v1"})
check("a public base_url is refused 403", r.status_code == 403, str(r.status_code))
check("the base_url refusal does not echo the url",
      "evil.example.com" not in r.text, r.text[:200])
r = client.put("/settings", json={"llm_base_url": "http://127.0.0.1:11434/v1"})
check("a private base_url is accepted", r.status_code == 200, r.text[:200])
client.delete("/settings/llm_base_url")
check("DELETE of a non-editable key is refused 422",
      client.delete("/settings/media_root").status_code == 422)

# The thinking toggle. On by default: a model that cannot stop reasoning
# (openai/gpt-5 via OpenRouter) failed every job at stage 3 while it was off.
check("thinking is on by default", items["llm_thinking"]["value"] is True,
      str(items["llm_thinking"]))
r = client.put("/settings", json={"llm_thinking": False})
check("thinking can be switched off", r.status_code == 200, r.text[:200])
check("and comes back as a real boolean, not a string",
      {i["key"]: i for i in r.json()["items"]}["llm_thinking"]["value"] is False)
check("the next job runs with it off",
      app.state.store.settings_for_job().llm_thinking is False)
for bad in ("false", 0, "off", None):
    r = client.put("/settings", json={"llm_thinking": bad})
    check(f"llm_thinking={bad!r} is refused 422, not stored truthy",
          r.status_code == 422, f"{r.status_code} {r.text[:120]}")
check("a refused write leaves the saved value alone",
      app.state.store.settings_for_job().llm_thinking is False)
client.delete("/settings/llm_thinking")
check("clearing it falls back to on",
      app.state.store.settings_for_job().llm_thinking is True)


section("transcript suggestions are read-only")
from qatf.pipeline import enhance as _enh  # noqa: E402

# Its own client: the blocks above have exited their lifespans, so the worker
# pool is shut down and `POST /jobs` cannot schedule anything.
with TestClient(create_app(settings=SETTINGS)) as sclient:
    _sr = sclient.post("/jobs", json={"path": "talk.mp4", "clips": 2,
                                      "language": "ar"})
    _sjid = _sr.json()["id"]
    wait(sclient, _sjid, {"done", "failed"})
    _before = sclient.get(f"/jobs/{_sjid}/transcript").json()
    check("the suggestion fixture has a transcript", _before.get("word_count", 0) > 0,
          str(_before)[:140])

    def _fake_suggest(words, terms, settings=None):
        return ([_enh.Suggestion(index=1, was=words[1].text, text="",
                                 why="artefact")],
                ["index 9 proposes something that is not a listed term"])

    _real_suggest = _enh.suggest
    _enh.suggest = _fake_suggest
    try:
        r = sclient.post(f"/jobs/{_sjid}/transcript/suggest",
                         json={"terms": ["بايثون"]})
        check("suggest is 200", r.status_code == 200, r.text[:200])
        d = r.json()
        check("it returns the kept suggestion", len(d["suggestions"]) == 1,
              str(d)[:160])
        check("and reports what the server refused", d["dropped"] == 1,
              str(d.get("dropped")))
        check("and how many terms it matched against", d["terms_used"] >= 1,
              str(d.get("terms_used")))
        check("it names the model that produced them", bool(d["model"]),
              str(d.get("model")))
        # THE POINT: this endpoint writes nothing. Every write still goes
        # through PUT /transcript, so `edits.diff` stays the single place the
        # word-count and timing contract is enforced.
        check("the stored transcript is byte-identical afterwards",
              sclient.get(f"/jobs/{_sjid}/transcript").json() == _before)
    finally:
        _enh.suggest = _real_suggest


section("finished clips — options and record")
with TestClient(create_app(settings=SETTINGS)) as fclient:
    # -- channel_handle: refused at the boundary, never echoed -------------
    for bad in ("no-at", "@" + "a" * 31, "@x y"):
        r = fclient.post("/jobs", json={"path": "talk.mp4", "channel_handle": bad,
                                        "auto_render": False})
        check("a bad channel_handle is 422", r.status_code == 422,
              f"{r.status_code} {r.text[:120]}")
        check("and the body does not contain the submitted handle",
              bad not in r.text, r.text[:200])
    for bad in ("tmpl", 1):
        r = fclient.post("/jobs", json={"path": "talk.mp4", "template": bad})
        check("an unknown template is 422 without echoing it",
              r.status_code == 422 and "tmpl" not in r.text, r.text[:160])
    r = fclient.post("/jobs", json={"path": "talk.mp4", "finish": "fancy"})
    check("an unknown finish is 422 without echoing it",
          r.status_code == 422 and "fancy" not in r.text, r.text[:160])

    # -- defaults and the round trip ---------------------------------------
    r = fclient.post("/jobs", json={"path": "talk.mp4", "clips": 2, "language": "ar",
                                    "auto_render": False})
    fid = r.json()["id"]
    o = r.json()["options"]
    check("captions-only stays the default",
          o["finish"] == "captions" and o["template"] == "saffron"
          and o["music"] is True and o["channel_handle"] is None, str(o))
    wait(fclient, fid, {"planned", "failed"})
    rec = fclient.get(f"/jobs/{fid}").json()
    check("a finish-less job reports an empty finish record",
          rec["finish_used"] == "" and rec["finish_note"] == ""
          and rec["spelling"] is None and rec["source_title"] == "", str(rec)[:200])

    r = fclient.post("/jobs", json={"path": "talk.mp4", "clips": 2, "language": "ar",
                                    "auto_render": False, "finish": "template",
                                    "template": "pulse",
                                    "channel_handle": "@qatf.team", "music": False})
    tid = r.json()["id"]
    check("finish=template is accepted", r.status_code == 202, r.text[:160])
    got = fclient.get(f"/jobs/{tid}").json()["options"]
    check("finish, handle and music round-trip through GET /jobs/{id}",
          got["finish"] == "template" and got["template"] == "pulse"
          and got["channel_handle"] == "@qatf.team"
          and got["music"] is False, str(got))
    wait(fclient, tid, {"planned", "failed"})

    # -- emphasis on the plan: null stays null, [] stays [] ----------------
    plan = fclient.get(f"/jobs/{fid}/plan").json()
    check("a fresh plan says emphasis was never asked (null)",
          all(c["emphasis"] is None and c["title_accent"] is None for c in plan),
          str(plan[:1]))
    base = fclient.put(f"/jobs/{fid}/plan", json={"clips": [
        {"start": plan[0]["start"], "end": plan[0]["end"], "title": "t"}]}).json()
    check("PUT /plan without emphasis keeps it null",
          base[0]["emphasis"] is None and base[0]["title_accent"] is None, str(base))
    both = fclient.put(f"/jobs/{fid}/plan", json={"clips": [
        {"start": plan[0]["start"], "end": plan[0]["end"], "title": "t",
         "emphasis": ["a b"], "title_accent": "x"}]}).json()
    check("emphasis and title_accent are stored",
          both[0]["emphasis"] == ["a b"] and both[0]["title_accent"] == "x", str(both))
    check("and the cut points equal the same request without them",
          (both[0]["start"], both[0]["end"]) == (base[0]["start"], base[0]["end"]),
          f"{both[0]['start']},{both[0]['end']} vs {base[0]['start']},{base[0]['end']}")
    check("GET /plan returns what was stored",
          fclient.get(f"/jobs/{fid}/plan").json()[0]["emphasis"] == ["a b"])
    empty = fclient.put(f"/jobs/{fid}/plan", json={"clips": [
        {"start": plan[0]["start"], "end": plan[0]["end"], "emphasis": []}]}).json()
    check("an empty list stays [] (asked, nothing found), not null",
          empty[0]["emphasis"] == [], str(empty[0]["emphasis"]))
    check("and survives GET /plan",
          fclient.get(f"/jobs/{fid}/plan").json()[0]["emphasis"] == [])
    again = fclient.put(f"/jobs/{fid}/plan", json={"clips": [
        {"start": plan[0]["start"], "end": plan[0]["end"]}]}).json()
    check("null survives a second round trip as null",
          again[0]["emphasis"] is None)

    secret = "SECRETVALUE" + "z" * 130
    for label, extra in [("three phrases", {"emphasis": ["a", "b", "c"]}),
                         ("an overlong phrase", {"emphasis": [secret]}),
                         ("an empty phrase", {"emphasis": ["   "]}),
                         ("an overlong accent", {"title_accent": secret * 3})]:
        r = fclient.put(f"/jobs/{fid}/plan", json={"clips": [
            {"start": plan[0]["start"], "end": plan[0]["end"], **extra}]})
        check(f"{label} is refused 422", r.status_code == 422,
              f"{r.status_code} {r.text[:120]}")
        check(f"and the refusal for {label} does not echo it",
              "SECRETVALUE" not in r.text and "a, b" not in r.text, r.text[:200])

    # -- snap keeps the new fields -----------------------------------------
    import dataclasses as _dc
    _ws = fclient.get(f"/jobs/{fid}/transcript").json()["words"]
    _words = [Word(text=w["text"], start=w["start"], end=w["end"]) for w in _ws]
    _clip = Clip(start=_words[2].start + 0.01, end=_words[9].end, title="t",
                 emphasis=["a b"], title_accent="x")
    _snapped = pipeline.snap(_clip, _words)
    check("snap returns a new clip that keeps emphasis and title_accent",
          _snapped is not _clip and _snapped.emphasis == ["a b"]
          and _snapped.title_accent == "x", str(_snapped))
    check("a Clip has both fields defaulting to None",
          {f.name: f.default for f in _dc.fields(Clip)}["emphasis"] is None
          and Clip(start=0, end=1, title="t").title_accent is None)

    # -- motion service: environment only ----------------------------------
    s = fclient.get("/settings")
    check("GET /settings carries no motion key",
          "motion" not in s.text.lower(), s.text[:200])
    check("motion_url and motion_root are not editable",
          not ({"motion_url", "motion_root"} & set(EDITABLE)))
    r = fclient.put("/settings", json={"motion_url": "http://127.0.0.1:3100"})
    check("PUT /settings refuses motion_url", r.status_code == 422, str(r.status_code))
    check("and does not echo it", "3100" not in r.text, r.text[:160])
    _env = Settings.from_env({"QATF_MOTION_URL": "http://127.0.0.1:3100",
                              "QATF_MOTION_ROOT": "motion-root"})
    check("QATF_MOTION_URL is read from the environment",
          _env.motion_url == "http://127.0.0.1:3100", str(_env.motion_url))
    check("QATF_MOTION_ROOT is resolved to an absolute Path",
          isinstance(_env.motion_root, Path) and _env.motion_root.is_absolute(),
          str(_env.motion_root))
    _none = Settings.from_env({})
    check("both are None when unset", _none.motion_url is None and _none.motion_root is None)

    # -- fix round 1 --------------------------------------------------------
    r = fclient.post("/jobs/upload",
                     data={"options": json.dumps({"channel_handle": "@bad handle SECRET"})},
                     files={"file": ("a.mp4", b"\0" * 16, "video/mp4")})
    check("upload with a bad option is 422, not 500", r.status_code == 422,
          f"{r.status_code} {r.text[:160]}")
    check("and the body does not echo the caller's value",
          "SECRET" not in r.text and "input_value" not in r.text, r.text[:200])

    _fstore = fclient.app.state.store
    _p0 = {"start": plan[0]["start"], "end": plan[0]["end"], "title": "t"}
    for label, garbage in [("a string", "abc"), ("an int", 5),
                           ("a mixed list", [1, None, "a b"]),
                           ("three phrases", ["a", "b", "c"])]:
        _fstore.update(fid, clips=[{**_p0, "emphasis": garbage, "title_accent": 7}])
        r1 = fclient.get(f"/jobs/{fid}")
        r2 = fclient.get(f"/jobs/{fid}/plan")
        check(f"stored emphasis {label} does not 500 GET /jobs/{{id}}",
              r1.status_code == 200, f"{r1.status_code} {r1.text[:100]}")
        check("nor GET /plan", r2.status_code == 200, f"{r2.status_code} {r2.text[:100]}")
    _fstore.update(fid, clips=[{**_p0, "emphasis": [1, None, "a b"]}])
    check("a mixed list keeps only its usable strings",
          fclient.get(f"/jobs/{fid}/plan").json()[0]["emphasis"] == ["a b"])
    _fstore.update(fid, clips=[{**_p0, "emphasis": ["x" * 121, " ok  "],
                                "title_accent": "y" * 301}])
    _r = fclient.get(f"/jobs/{fid}/plan")
    check("a stored 121-char phrase / 301-char accent do not 500 GET /plan",
          _r.status_code == 200, f"{_r.status_code} {_r.text[:100]}")
    check("the overlong phrase is dropped, the rest stripped; accent reads null",
          _r.json()[0]["emphasis"] == ["ok"] and _r.json()[0]["title_accent"] is None,
          str(_r.json()[0]))
    check("and GET /jobs/{id} is 200 too", fclient.get(f"/jobs/{fid}").status_code == 200)
    _fstore.update(fid, clips=[{**_p0, "emphasis": ["  "], "title_accent": "  "}])
    check("blank stored phrases/accent read as [] / null",
          fclient.get(f"/jobs/{fid}/plan").json()[0]["emphasis"] == [])
    _fstore.update(fid, clips=[{**_p0, "emphasis": [1, None, "a b", "  ", "c d", "e f"]}])
    _c = fclient.get(f"/jobs/{fid}/plan").json()[0]
    check("garbage items are dropped and the list is capped at 2",
          _c["emphasis"] == ["a b", "c d"], str(_c["emphasis"]))
    check("a non-string title_accent reads as null", _c["title_accent"] is None)
    _fstore.update(fid, clips=[dict(_p0)])
    check("a legacy clip dict without the keys reads 200 with nulls",
          fclient.get(f"/jobs/{fid}/plan").json()[0]["emphasis"] is None
          and fclient.get(f"/jobs/{fid}").status_code == 200)

    for bad in ({"fixed": "x"}, {"fixed": -1, "refused": 0}, {"fixed": 1, "oops": 2}, "str"):
        _fstore.update(fid, spelling=bad)
        check(f"a planted spelling record {bad!r} does not 500 a poll",
              fclient.get(f"/jobs/{fid}").status_code == 200)
    _fstore.update(fid, spelling={"fixed": 3, "refused": 1, "note": "n"})
    check("a good spelling record is reported",
          fclient.get(f"/jobs/{fid}").json()["spelling"]["fixed"] == 3)
    _fstore.update(fid, spelling=None)

    _ta = fclient.put(f"/jobs/{fid}/plan", json={"clips": [
        {**_p0, "title_accent": "   "}, {**_p0, "title_accent": ""}]}).json()
    check("blank title_accent normalises to null",
          _ta[0]["title_accent"] is None and _ta[1]["title_accent"] is None, str(_ta))
    _two = fclient.put(f"/jobs/{fid}/plan", json={"clips": [
        {**_p0, "emphasis": None}, {**_p0, "emphasis": []}]}).json()
    _got = fclient.get(f"/jobs/{fid}/plan").json()
    check("emphasis null and [] survive PUT /plan -> GET /plan unchanged",
          [c["emphasis"] for c in _two] == [None, []]
          and [c["emphasis"] for c in _got] == [None, []],
          str([c["emphasis"] for c in _got]))

section("finished clips — the job")
# The model calls, the motion service and ffmpeg are faked through their
# modules; the job flow, the overlay, the manifest, the commands and the record
# run for real. The fake service CALLS `on_progress`, as `fake_download` does.
import dataclasses  # noqa: E402

from qatf.core.errors import (  # noqa: E402
    CommandFailed,
    FinishOptionInvalid,
    FrameRateUnsupported,
    ModelResponseError,
    MotionFailed,
    MotionNotAvailable,
    MotionStopped,
    ProviderNotConfigured,
)
from qatf.pipeline import motion  # noqa: E402

SPELL_CALLS: list = []
ASK_CALLS: list = []
MANIFESTS: list[dict] = []
FIXES = [(30, "word30", "Word30"), (31, "word31", "Word31")]
HOOKS: dict = {}


def job_spell(words, settings=None):
    SPELL_CALLS.append(([w.text for w in words], settings))
    if HOOKS.get("spell"):
        HOOKS["spell"]()
    return ([enhance.Suggestion(i, was, text) for i, was, text in FIXES],
            ["index 9 is a different spelling key — a different word"])


def job_ask(clips, words, settings=None):
    ASK_CALLS.append(([c.title for c in clips], [w.text for w in words], settings))
    if HOOKS.get("ask"):
        HOOKS["ask"]()
    # the first clip gets a phrase spoken in it, the rest "asked, none"
    return [emphasis.Pick(["word40 word41"], "title") if c.title.startswith("First")
            else emphasis.Pick([], None) for c in clips]


def job_motion(url, manifest, *, on_progress=None, should_stop=None, timeout=3600.0):
    MANIFESTS.append(manifest)
    root = FSETTINGS.motion_root or FSETTINGS.data_dir
    out, bed = root / manifest["output"], root / manifest["bed"]
    if not (root / manifest["video"]).is_file():
        raise AssertionError("the service was called before the clip was prepared")
    out.write_bytes(b"\0" * 64)
    bed.write_bytes(b"\0" * 64)
    on_progress(0.5)
    on_progress(manifest["duration"] + 3.0)      # the end card's seconds count too
    if HOOKS.get("motion"):
        HOOKS["motion"](manifest, should_stop)
    return motion.MotionResult(
        video=manifest["output"], bed=manifest["bed"],
        phrases=HOOKS.get("phrases", ["shown"] * len(manifest["emphasis"])))


def job_run(cmd, quiet=True, on_output=None):
    if HOOKS.get("run"):
        HOOKS["run"](cmd)
    fake_run(cmd, quiet, on_output)


FSETTINGS = dataclasses.replace(SETTINGS, data_dir=(SCRATCH / "data-finish").resolve(),
                                workers=1, motion_url="http://127.0.0.1:3001")
_saved = (enhance.spell, emphasis.ask, motion.render, motion.ready, finish.run, encode.run,
          worker.probe_video, finish.probe_fps,
          worker.FETCH_PROGRESS_SECONDS, finish.FINISH_H265_ROUTE)
enhance.spell, emphasis.ask, motion.render = job_spell, job_ask, job_motion
motion.ready = lambda url, timeout=2.0: bool(url)
finish.run = encode.run = job_run
worker.probe_video = lambda path: {"width": 1920, "height": 1080}
finish.probe_fps = lambda path: 30000 / 1001
worker.FETCH_PROGRESS_SECONDS = 0.0              # every reading reaches the record
PATHISH = ("/", "\\", ".mp4", "http", "127.0.0.1")


def reset(**hooks):
    for seen in (SPELL_CALLS, ASK_CALLS, MANIFESTS, RENDERED):
        seen.clear()
    HOOKS.clear()
    HOOKS.update(hooks)


def flag(cmd: list[str], name: str) -> str:
    return cmd[cmd.index(name) + 1] if name in cmd else ""


def delivered() -> list[list[str]]:
    """Commands that wrote into a job's clips folder from a motion video."""
    return [c for c in RENDERED if Path(c[-1]).parent.name == "clips"
            and any(str(a).endswith("-motion.mp4") for a in c)]


def prepared() -> list[list[str]]:
    """Stage 5d's video cuts, one per clip that was prepared for the template."""
    return [c for c in RENDERED if str(c[-1]).endswith("-prep.mp4")]


def captioned() -> list[list[str]]:
    """Commands that went through the captions path (an ASS file burned in)."""
    return [c for c in RENDERED if any("ass=" in str(a) for a in c)]


def explode(exc):
    def _raise(*_args):
        raise exc
    return _raise


with TestClient(create_app(settings=FSETTINGS)) as jc:
    jstore = jc.app.state.store
    ENDED = {"done", "failed", "cancelled"}

    def start(until=ENDED, **options):
        r = jc.post("/jobs", json={"path": "talk.mp4", "clips": 3, "language": "ar",
                                   "finish": "template", **options})
        assert r.status_code == 202, r.text
        return wait(jc, r.json()["id"], until)

    def rerender(job_id, options=None):
        r = jc.post(f"/jobs/{job_id}/render", json=options)
        assert r.status_code == 202, r.text
        return wait(jc, job_id, ENDED)

    check("the environment-only motion settings survive settings_for_job",
          jstore.settings_for_job() == FSETTINGS, str(jstore.settings_for_job()))

    # -- captions only: none of the new calls -------------------------------
    reset()
    plain = start(finish="captions")
    plain_captioned = captioned()
    check("a captions-only job calls no model pass and no motion service",
          plain["state"] == "done" and not (SPELL_CALLS or ASK_CALLS or MANIFESTS),
          f"{plain['state']} {plain['error']}")
    check("and records the finish it rendered, with no note",
          plain["finish_used"] == "captions" and plain["finish_note"] == ""
          and plain["spelling"] is None, str(plain["finish_note"]))

    # -- the template path, end to end ---------------------------------------
    reset()
    readings: list[dict] = []
    _update = jstore.update

    def spying(job_id, **fields):
        if fields.get("render_progress"):
            readings.append(fields["render_progress"])
        return _update(job_id, **fields)

    jstore.update = spying
    done = start(channel_handle="@qatf.team")
    jstore.update = _update
    jid = done["id"]
    check("a template job reaches done", done["state"] == "done", str(done["error"]))
    check("and records the template as the finish used",
          done["finish_used"] == "template" and done["finish_note"] == "",
          f"{done['finish_used']!r} {done['finish_note']!r}")
    check("every clip was delivered from the service's video, none captioned by ffmpeg",
          len(delivered()) == 3 and len(done["outputs"]) == 3 and not captioned(),
          f"{len(delivered())} delivered, {len(captioned())} captioned")
    check("every deliver command carries hvc1",
          bool(delivered()) and all(flag(c, "-tag:v") == "hvc1" for c in delivered()))
    check("the template drew the captions, so no caption style is claimed",
          done["caption_style_used"] == "", done["caption_style_used"])
    check("render_progress moved while the service rendered",
          any(0 < r["clip_seconds"] < r["clip_duration"] for r in readings),
          str(readings[:3]))
    check("and no reading passes its clip's length, though the service counts the end card",
          bool(readings) and all(r["clip_seconds"] <= r["clip_duration"] for r in readings))
    check("the closing reading is the whole plan",
          done["render_progress"]["clip_index"] == 3
          and abs(done["render_progress"]["done_seconds"]
                  - done["render_progress"]["total_seconds"]) < 0.05)
    if MANIFESTS and delivered():
        check("the manifest carries the probed rate, the handle and the corrected words",
              MANIFESTS[0]["fps"] == 30000 / 1001
              and MANIFESTS[0]["end_card"]["handle"] == "@qatf.team"
              and "Word30" in [w["text"] for w in MANIFESTS[0]["words"]])
        check("and the pauses measured on the job's own audio",
              MANIFESTS[0]["pauses"] == [[1.0, 1.4]], str(MANIFESTS[0]["pauses"]))
        check("an end card's seconds are part of the delivered length",
              float(flag(delivered()[0], "-t"))
              == round(MANIFESTS[0]["duration"] + K.END_SECONDS, 3),
              flag(delivered()[0], "-t"))
        check("the manifest has one big line, at the words it names",
              [MANIFESTS[0]["words"][MANIFESTS[0]["emphasis"][0][k]]["text"]
               for k in ("from", "to")] == ["word40", "word41"])
    check("END_SECONDS matches the template's own constant",
          f"END_SECONDS = {K.END_SECONDS};" in
          (Path(__file__).resolve().parents[2] / "qatf-motion" / "src"
           / "schedule.mjs").read_text(encoding="utf-8"))
    check("no intermediate is left behind",
          not list((FSETTINGS.data_dir / jid / ".work" / "finish").glob("*")))

    # -- spelling -------------------------------------------------------------
    check("spelling reports the fixes and the refusals",
          done["spelling"] == {"fixed": 2, "refused": 1, "note": ""}, str(done["spelling"]))
    check("one spell and one ask call for the whole job, on the per-job settings",
          len(SPELL_CALLS) == 1 and len(ASK_CALLS) == 1
          and SPELL_CALLS[0][1] == FSETTINGS and ASK_CALLS[0][2] == FSETTINGS,
          f"{len(SPELL_CALLS)} {len(ASK_CALLS)}")
    check("emphasis is asked over the corrected words",
          bool(ASK_CALLS) and "Word30" in ASK_CALLS[0][1])
    t = jc.get(f"/jobs/{jid}/transcript").json()
    check("GET /transcript lists the fixes as spelling",
          [(e["index"], e["text"], e["by"]) for e in t["edits"]]
          == [(i, text, "spelling") for i, _, text in FIXES], str(t["edits"]))
    check("every word timing is unchanged",
          all(w["start"] == i * 0.5 and w["end"] == i * 0.5 + 0.45
              for i, w in enumerate(t["words"])))
    check("and so are the plan's cuts",
          [(c["start"], c["end"]) for c in done["clips"]]
          == [(c["start"], c["end"]) for c in plain["clips"]])
    check("the plan holds the emphasis, and [] where there was none",
          [c["emphasis"] for c in done["clips"]] == [["word40 word41"], [], []]
          and done["clips"][0]["title_accent"] == "title", str(done["clips"]))

    # captions off is honoured: the words are there, none of them is captioned
    check("with captions on, every word of the manifest is captioned",
          bool(MANIFESTS) and all(w["caption"] for m in MANIFESTS for w in m["words"]))
    reset()
    silent = start(captions=False, channel_handle="@qatf.team")
    check("captions off: no manifest has a captioned word",
          silent["finish_used"] == "template" and len(MANIFESTS) == 3
          and all(m["words"] for m in MANIFESTS)
          and not any(w["caption"] for m in MANIFESTS for w in m["words"]),
          f"{silent['error']} {silent['finish_note']}")
    check("but the big line, the title and the end card are still there",
          bool(MANIFESTS) and len(MANIFESTS[0]["emphasis"]) == 1
          and MANIFESTS[0]["title"] != "" and "end_card" in MANIFESTS[0])

    # undo one fix, render again
    back = [dict(w) for w in t["words"]]
    back[30]["text"] = "word30"
    jc.put(f"/jobs/{jid}/transcript", json={"words": back})
    reset()
    again = rerender(jid)
    t = jc.get(f"/jobs/{jid}/transcript").json()
    check("an undone fix is not re-applied, and spell is not called again",
          again["state"] == "done" and not SPELL_CALLS
          and t["words"][30]["text"] == "word30" and t["words"][31]["text"] == "Word31",
          f"{again['error']} {len(SPELL_CALLS)} {t['words'][30]}")
    check("emphasis is not asked again either, [] included", not ASK_CALLS)
    check("the first spelling report is kept",
          again["spelling"] == {"fixed": 2, "refused": 1, "note": ""}, str(again["spelling"]))

    # a plan edit is what the next render uses
    plan = jc.get(f"/jobs/{jid}/plan").json()
    plan[0]["emphasis"], plan[0]["title_accent"] = ["word50 word51 word52"], "First"
    jc.put(f"/jobs/{jid}/plan", json={"clips": plan})
    reset()
    rerender(jid)
    _m = MANIFESTS[0] if MANIFESTS else {"emphasis": [], "title_accent": "", "words": []}
    check("a render after a plan edit uses the edited emphasis and accent",
          [(_m["words"][e["from"]]["text"], _m["words"][e["to"]]["text"])
           for e in _m["emphasis"]] == [("word50", "word52")]
          and _m["title_accent"] == "First" and not ASK_CALLS, str(_m["emphasis"]))

    # a hand edit at a fixed index, made before the pass ever ran
    reset()
    hand = start(until={"planned", "failed"}, finish="captions", auto_render=False)
    words = jc.get(f"/jobs/{hand['id']}/transcript").json()["words"]
    words[30]["text"] = "BYHAND"
    jc.put(f"/jobs/{hand['id']}/transcript", json={"words": words})
    hand = rerender(hand["id"], {**hand["options"], "finish": "template", "template": "cinema"})
    check("a new look reaches every clip in a remake",
          bool(MANIFESTS) and all(m["template"] == "cinema" for m in MANIFESTS))
    t = jc.get(f"/jobs/{hand['id']}/transcript").json()
    check("a job switched to template at render time gets both passes",
          hand["finish_used"] == "template" and len(SPELL_CALLS) == 1 and len(ASK_CALLS) == 1,
          f"{hand['finish_used']} {hand['error']}")
    check("a hand edit at a fixed index survives",
          [(e["index"], e["text"], e["by"]) for e in t["edits"]]
          == [(30, "BYHAND", "hand"), (31, "Word31", "spelling")], str(t["edits"]))
    check("and that render draws the corrected words, not the ones it started with",
          bool(MANIFESTS)
          and {"BYHAND", "Word31"} <= {w["text"] for w in MANIFESTS[0]["words"]})
    check("and only the fix that landed is counted",
          (hand["spelling"] or {}).get("fixed") == 1, str(hand["spelling"]))

    # -- stopping at planned ----------------------------------------------------
    reset()
    held = start(until={"planned", "failed"}, auto_render=False)
    check("with auto_render off, the plan at planned already carries emphasis",
          held["state"] == "planned" and held["clips"][0]["emphasis"] == ["word40 word41"]
          and held["spelling"]["fixed"] == 2 and not MANIFESTS, str(held["clips"][:1]))
    check("and nothing claims a finish before a render", held["finish_used"] == "")

    # -- the service is missing ---------------------------------------------------
    jstore.settings = dataclasses.replace(FSETTINGS, motion_url=None)
    reset()
    nourl = start()
    jstore.settings = FSETTINGS
    check("no motion URL: done, with captions, and the note names the service",
          nourl["state"] == "done" and nourl["finish_used"] == "captions"
          and "service" in nourl["finish_note"] and not MANIFESTS
          and len(captioned()) == 3, f"{nourl['finish_note']!r} {nourl['error']}")
    # the last probe said yes; only asking again at render start can tell
    check("the cached answer is a yes when the service dies",
          motion.probe_ready(FSETTINGS.motion_url) is True)
    motion.ready = lambda url, timeout=2.0: False
    reset()
    down = start()
    check("a dead service falls the whole job back, with nothing prepared for it",
          down["state"] == "done" and len(captioned()) == 3 and not prepared(),
          f"{down['state']} {len(captioned())} {len(prepared())}")
    check("and the note says so without naming an address",
          down["finish_used"] == "captions" and "service" in down["finish_note"]
          and not any(p in down["finish_note"] for p in PATHISH), down["finish_note"])
    motion.ready = lambda url, timeout=2.0: bool(url)
    reset()
    up = start()
    check("a service that came up after the last probe is used, not judged on a stale no",
          up["finish_used"] == "template", up["finish_note"])

    # -- one clip fails -------------------------------------------------------------
    def fail_second(manifest, should_stop):
        if "/02-" in manifest["output"]:
            raise MotionFailed("the motion render failed: SECRETREASON")

    reset(motion=fail_second)
    partial = start()
    check("MotionFailed on clip 2: the job is done and clip 2 went through captions",
          partial["state"] == "done" and len(partial["outputs"]) == 3
          and [Path(c[-1]).name[:2] for c in captioned()] == ["02"], str(partial["error"]))
    check("clips 1 and 3 went through the template",
          [Path(c[-1]).name[:2] for c in delivered()] == ["01", "03"])
    check("the note names clip 2 and no other, in plain words",
          "clip 2" in partial["finish_note"] and "1" not in partial["finish_note"]
          and "3" not in partial["finish_note"]
          and not any(p in partial["finish_note"] for p in (*PATHISH, "SECRETREASON")),
          partial["finish_note"])
    check("the job still says template, and names the caption style the fallback used",
          partial["finish_used"] == "template" and partial["caption_style_used"] != "",
          f"{partial['finish_used']} {partial['caption_style_used']!r}")

    def strip(cmd):
        return [a for a in cmd if FSETTINGS.data_dir.name not in str(a)]

    check("the fallback encodes exactly as a captions-only job does",
          len(captioned()) == 1 and len(plain_captioned) == 3
          and strip(captioned()[0]) == strip(plain_captioned[1]))

    def no_audio(cmd):
        if str(cmd[-1]).endswith("-voice.wav"):
            raise CommandFailed("command failed: ffmpeg -i /srv/secret/talk.mp4")

    def fail_deliver(cmd):
        if any(str(a).endswith("-motion.mp4") for a in cmd):
            fake_run(cmd)                            # half a file, then the error
            RENDERED.pop()
            raise CommandFailed("command failed: ffmpeg -i /srv/secret/talk.mp4")

    REASONS: dict[str, str] = {}
    for label, hooks in [
            ("a source with no audio stream", {"run": no_audio}),
            ("a service that vanished", {"motion": explode(MotionNotAvailable("gone"))}),
            ("a deliver that fails", {"run": fail_deliver})]:
        reset(**hooks)
        j = start()
        check(f"{label}: every clip falls back and the job says captions",
              j["state"] == "done" and len(captioned()) == 3 and not delivered()
              and j["finish_used"] == "captions" and j["finish_note"] != "",
              f"{j['state']} {j['error']} {j['finish_note']!r}")
        check(f"{label}: the note carries no path and no raw error",
              not any(p in j["finish_note"] for p in (*PATHISH, "ffmpeg", "gone")),
              j["finish_note"])
        REASONS[label] = j["finish_note"]
        if label == "a service that vanished":
            check("once it is gone, the other clips are not prepared for it",
                  len(prepared()) == 1 and len(MANIFESTS) == 1
                  and "clips 1, 2 and 3" in j["finish_note"],
                  f"{len(prepared())} {j['finish_note']}")

    def too_fast(_path):
        raise FrameRateUnsupported("above the limit")

    def no_rate(_path):
        raise CommandFailed("ffprobe could not read it")

    _probe_fps, _build = finish.probe_fps, finish.build_manifest
    for label, name, broken in [
            ("a source above 120 fps", "probe_fps", too_fast),
            ("an unreadable frame rate", "probe_fps", no_rate),
            ("an option the template does not take", "build_manifest",
             explode(FinishOptionInvalid("codec: SECRETVALUE")))]:
        reset()
        if name == "probe_fps":
            finish.probe_fps = broken
        else:
            finish.build_manifest = lambda *a, _b=broken, **k: _b()
        j = start()
        finish.probe_fps, finish.build_manifest = _probe_fps, _build
        check(f"{label}: falls back", j["state"] == "done" and len(captioned()) == 3,
              f"{j['state']} {j['error']}")
        REASONS[label] = j["finish_note"]
    check("each kind of failure has its own reason",
          len(set(REASONS.values())) == len(REASONS) == 6, str(REASONS))
    check("and each reason is true of its failure",
          "prepared" in REASONS["a source with no audio stream"]
          and "put together" in REASONS["a deliver that fails"]
          and "120" in REASONS["a source above 120 fps"]
          and "frame rate" in REASONS["an unreadable frame rate"]
          and "codec" in REASONS["an option the template does not take"], str(REASONS))
    check("and none quotes an error or a value",
          not any(x in n for n in REASONS.values()
                  for x in (*PATHISH, "SECRET", "ffmpeg", "ffprobe")), str(REASONS))

    def fail_both(cmd):
        fail_deliver(cmd)
        if any("ass=" in str(a) for a in cmd):
            raise CommandFailed("disk")

    reset(run=fail_both)
    both = start()
    check("a deliver and its fallback both failing leave nothing in the clips folder",
          both["state"] == "failed"
          and not list((FSETTINGS.data_dir / both["id"] / "clips").glob("*")),
          both["state"])

    jstore.settings = dataclasses.replace(FSETTINGS, motion_root=(SCRATCH / "apart").resolve())
    reset()
    apart = start()
    jstore.settings = FSETTINGS
    check("files outside the motion root fall back with a reason, before any prepare",
          apart["state"] == "done" and apart["finish_used"] == "captions"
          and not MANIFESTS and len(RENDERED) == 3 and "apart" not in apart["finish_note"],
          f"{apart['state']} {apart['error']} {apart['finish_note']!r}")

    reset(motion=explode(MotionFailed("no")),
          run=lambda cmd: explode(CommandFailed("disk"))()
          if any("ass=" in str(a) for a in cmd) else None)
    check("a fallback that fails too is a real job failure", start()["state"] == "failed")

    # -- the models fail ----------------------------------------------------------------
    reset(spell=explode(ModelResponseError("model did not return valid JSON: SECRETREPLY")))
    nospell = start()
    check("spell failing: the render completes and spelling.note says why",
          nospell["state"] == "done" and nospell["finish_used"] == "template"
          and nospell["spelling"]["fixed"] == 0 and nospell["spelling"]["note"] != ""
          and "SECRET" not in nospell["spelling"]["note"], str(nospell["spelling"]))
    check("it is asked once per run, not again by the render of the same run",
          len(SPELL_CALLS) == 1, str(len(SPELL_CALLS)))
    check("and emphasis is still asked — one failing does not lose the other",
          len(ASK_CALLS) == 1 and nospell["clips"][0]["emphasis"] == ["word40 word41"])
    reset()
    check("a failed pass is not marked done: the next render tries again",
          rerender(nospell["id"])["spelling"] == {"fixed": 2, "refused": 1, "note": ""}
          and len(SPELL_CALLS) == 1)

    reset(ask=explode(ProviderNotConfigured("set SECRET_KEY")))
    noask = start()
    check("ask failing: the render completes, emphasis stays null, the job says so",
          noask["state"] == "done" and noask["finish_used"] == "template"
          and all(c["emphasis"] is None for c in noask["clips"])
          and "big lines" in noask["finish_note"] and "SECRET" not in noask["finish_note"],
          f"{noask['error']} {noask['finish_note']!r}")
    reset(spell=explode(RuntimeError("an SDK error of its own")),
          ask=explode(RuntimeError("another")))
    check("an untyped SDK error is no more fatal than a typed one",
          start()["state"] == "done")

    # our own bug is logged with its traceback; a provider's error is not
    class FakeSDKError(Exception):
        pass

    FakeSDKError.__module__ = "openai._exceptions"
    _flog, LOGGED = finish.log, []
    finish.log = lambda message: LOGGED.append(message)
    for which in ("spell", "ask"):
        for exc, traced in [(TypeError("our own bug SECRETREPLY"), True),
                            (FakeSDKError("401"), False),
                            (ModelResponseError("not JSON"), False)]:
            LOGGED.clear()
            reset(**{which: explode(exc)})
            j = start()
            check(f"{which} raising {type(exc).__name__}: done, "
                  f"{'with' if traced else 'without'} a traceback in the log",
                  j["state"] == "done"
                  and any("Traceback (most recent" in m for m in LOGGED) is traced,
                  f"{j['state']} {j['error']}")
            check(f"{which} raising {type(exc).__name__}: the note is a fixed phrase",
                  (j["spelling"]["note"] + j["finish_note"]) != ""
                  and "SECRET" not in j["spelling"]["note"] + j["finish_note"],
                  f"{j['spelling']} {j['finish_note']!r}")
    finish.log = _flog

    seen: list = []
    reset(ask=lambda: seen.extend(j.spelling for j in jstore.list() if j.running))
    start()
    check("the spelling report is on the record before the emphasis call starts",
          seen == [{"fixed": 2, "refused": 1, "note": ""}], str(seen))

    _fixes, FIXES[:] = list(FIXES), []
    reset()
    clean_job = start()
    rerender(clean_job["id"])
    FIXES[:] = _fixes
    check("a pass that kept nothing is still marked done",
          clean_job["spelling"] == {"fixed": 0, "refused": 1, "note": ""}
          and len(SPELL_CALLS) == 1, f"{clean_job['spelling']} {len(SPELL_CALLS)}")

    # -- sizes, bit depth and the H.265 route -----------------------------------------------
    reset()
    odd = start(resolution="source", ten_bit=True)
    check("resolution source and ten_bit: done, and the note says 1080p and 8-bit",
          odd["state"] == "done" and "1080p" in odd["finish_note"]
          and "8-bit" in odd["finish_note"], f"{odd['error']} {odd['finish_note']!r}")

    finish.FINISH_H265_ROUTE = "reencode"
    reset()
    start(codec="h265", crf=23, preset="fast")
    check("reencode route: the service writes H.264 at CRF 14, deliver encodes H.265",
          bool(MANIFESTS) and bool(delivered())
          and all((m["codec"], m["crf"]) == ("h264", 14) for m in MANIFESTS)
          and all((flag(c, "-c:v"), flag(c, "-crf"), flag(c, "-preset"), flag(c, "-tag:v"))
                  == ("libx265", "23", "fast", "hvc1") for c in delivered()))
    reset()
    start(codec="h264", crf=23)
    check("an H.264 job never takes the reencode route",
          bool(MANIFESTS) and bool(delivered())
          and all((m["codec"], m["crf"]) == ("h264", 23) for m in MANIFESTS)
          and all(flag(c, "-c:v") == "copy" for c in delivered()))
    finish.FINISH_H265_ROUTE = "direct"
    reset()
    start(codec="h265", crf=23, music=False)
    check("direct route: the manifest carries the job's codec and CRF, deliver copies",
          bool(MANIFESTS) and bool(delivered())
          and all((m["codec"], m["crf"], m["music"]) == ("h265", 23, False) for m in MANIFESTS)
          and all(flag(c, "-c:v") == "copy" for c in delivered()))
    check("with no handle and no title there is no end card, in the manifest or the length",
          bool(MANIFESTS) and "end_card" not in MANIFESTS[0]
          and float(flag(delivered()[0], "-t")) == MANIFESTS[0]["duration"])

    # -- track: the solved crop path reaches the prepare command ------------------------------
    _track_clips = pipeline.track_clips
    pipeline.track_clips = fake_track_clips
    reset()
    tracked = start(reframe="track")
    pipeline.track_clips = _track_clips
    check("track mode: the prepare command follows the solved path",
          tracked["finish_used"] == "template"
          and sum("sendcmd=f=" in " ".join(c) for c in RENDERED) == 3,
          f"{tracked['error']} {tracked['finish_note']}")

    # -- cancel --------------------------------------------------------------------------------
    def cancel_running(*_args):
        for j in jstore.list():
            if j.running:
                jstore.request_cancel(j.id)

    def stop_mid_clip(manifest, should_stop):
        cancel_running()
        if should_stop():
            raise MotionStopped("the render was stopped")

    reset(motion=stop_mid_clip)
    stopped = start()
    _left = FSETTINGS.data_dir / stopped["id"] / ".work" / "finish"
    check("cancel while the service renders: cancelled, not failed",
          stopped["state"] == "cancelled" and stopped["error"] is None,
          f"{stopped['state']} {stopped['error']}")
    check("no captions fallback ran and no second clip was started",
          not captioned() and len(MANIFESTS) == 1, f"{len(captioned())} {len(MANIFESTS)}")
    check("the stopped clip's motion and bed files are gone",
          bool(MANIFESTS) and not list(_left.glob("*-motion.mp4"))
          and not list(_left.glob("*-bed.wav")))

    reset(motion=explode(MotionStopped("the render was stopped")))
    start()
    check("a stopped render never falls back, even if the request is gone by then",
          not captioned() and len(MANIFESTS) == 1, f"{len(captioned())} {len(MANIFESTS)}")

    def cancel_in_prepare(cmd):
        if str(cmd[-1]).endswith("-voice.wav"):
            cancel_running()
            raise CommandFailed("killed")

    reset(run=cancel_in_prepare)
    stopped = start()
    check("cancel during a prepare that then fails: cancelled, no fallback",
          stopped["state"] == "cancelled" and not captioned() and not MANIFESTS,
          stopped["state"])

    def cancel_in_deliver(cmd):
        if any(str(a).endswith("-motion.mp4") for a in cmd):
            fake_run(cmd)
            cancel_running()
            raise CommandFailed("killed")

    reset(run=cancel_in_deliver)
    stopped = start()
    check("cancel during a deliver that then fails leaves no half clip in the output folder",
          stopped["state"] == "cancelled" and not captioned()
          and not list((FSETTINGS.data_dir / stopped["id"] / "clips").glob("*")),
          stopped["state"])
    for where in ("spell", "ask"):
        for auto in (True, False):
            reset(**{where: cancel_running})
            stopped = start(auto_render=auto, until=ENDED | {"planned"})
            check(f"cancel during {where} (auto_render {auto}): cancelled, nothing rendered",
                  stopped["state"] == "cancelled" and not RENDERED, stopped["state"])

    # -- big lines that were left out -----------------------------------------------
    def outcomes(*per_clip):
        """The service's word on each phrase, clip by clip."""
        def _say(manifest, _stop):
            n = int(Path(manifest["output"]).name.split("-")[0])
            HOOKS["phrases"] = per_clip[n - 1]
        return _say

    def lined(lines, **options):
        """A done job whose clips carry `lines`, rendered once more."""
        job = start(finish="captions", **options)
        plan = jc.get(f"/jobs/{job['id']}/plan").json()
        for c, wanted in zip(plan, lines, strict=True):
            c["emphasis"] = wanted
        r = jc.put(f"/jobs/{job['id']}/plan", json={"clips": plan})
        assert r.status_code == 200, r.text
        return job["id"]

    reset()
    start()
    _spoken = [[w["text"] for w in m["words"]] for m in MANIFESTS]
    _two = [[" ".join(ws[4:6]), " ".join(ws[10:12])] for ws in _spoken]
    ljob = lined([_two[0], _two[1], ["SECRETLINE never said"]])
    reset(motion=outcomes(["title", "shown"], ["shown", "captions"], []))
    left = rerender(ljob, {"finish": "template"})
    note = left["finish_note"]
    check("each big line left out is reported by clip number and reason",
          all(x in note for x in ("clip 1", "clip 2", "clip 3", "opening title",
                                  "captions", "no longer")), note)
    check("and the note never quotes a phrase",
          "SECRETLINE" not in note and not any(w in note for ws in _two for p in ws
                                               for w in p.split()), note)
    check("it is still a Finished render in the record, not a fallback",
          left["state"] == "done" and left["finish_used"] == "template"
          and left["caption_style_used"] == "" and len(delivered()) == 3
          and not captioned() and "without the finished look" not in note,
          f"{left['finish_used']} {left['caption_style_used']!r}")
    reset(motion=outcomes(["shown", "shown"], ["shown", "shown"], []))
    jc.put(f"/jobs/{ljob}/plan", json={"clips": [
        {**c, "emphasis": w} for c, w in zip(left["clips"], [_two[0], _two[1], []],
                                             strict=True)]})
    check("with every line shown there is nothing to say",
          rerender(ljob, {"finish": "template"})["finish_note"] == "")
    reset(motion=outcomes(["title", "title"], ["title", "shown"], []))
    grouped = rerender(ljob)["finish_note"]
    check("clips with the same reason are named together, the reason once",
          "clips 1 and 2" in grouped and grouped.count("opening title") == 1, grouped)

    # -- POST /render changes only what it is sent -------------------------------------
    reset()
    kept_id = start(channel_handle="@qatf.team", crf=23)["id"]
    was = jc.get(f"/jobs/{kept_id}").json()
    reset()
    same = rerender(kept_id, {})
    check("{} renders the job as it is", same["options"] == was["options"]
          and same["finish_used"] == "template" and len(delivered()) == 3,
          f"{same['finish_used']} {same['options']}")
    reset()
    one = rerender(kept_id, {"crf": 30, "channel_handle": None})
    check("a partial body changes the fields it names and no other",
          one["options"] == {**was["options"], "crf": 30, "channel_handle": None}
          and one["finish_used"] == "template", str(one["options"]))
    reset()
    full = rerender(kept_id, JobOptions().model_dump())
    check("a full set still replaces everything",
          full["options"] == JobOptions().model_dump() and full["finish_used"] == "captions",
          str(full["options"]))
    clips_dir = FSETTINGS.data_dir / kept_id / "clips"
    files = sorted(p.name for p in clips_dir.glob("*.mp4"))
    for label, body in [("a value that breaks its own rule", {"crf": 99}),
                        ("a value that breaks a rule with a stored one", {"min_len": 600}),
                        ("a preset nobody has", {"preset": "SECRETPRESET"})]:
        r = jc.post(f"/jobs/{kept_id}/render", json=body)
        now_ = jc.get(f"/jobs/{kept_id}").json()
        check(f"{label} is refused before anything is deleted or stored",
              r.status_code == 422 and "SECRET" not in r.text and files != []
              and sorted(p.name for p in clips_dir.glob("*.mp4")) == files
              and now_["state"] == "done" and now_["options"] == full["options"],
              f"{r.status_code} {r.text[:160]}")
    jstore.update(kept_id, options={**full["options"], "min_len": 90, "max_len": 120})
    r = jc.post(f"/jobs/{kept_id}/render", json={"min_len": 100})
    check("a partial body is judged with the stored options, not with the defaults",
          r.status_code == 202, r.text[:160])
    wait(jc, kept_id, ENDED)
    jstore.update(kept_id, options={**full["options"], "from_a_newer_server": 1})
    again = rerender(kept_id, {"crf": 21})
    check("a stored option this server does not know does not block a render",
          again["state"] == "done" and again["options"]["crf"] == 21, str(again["error"]))

    # -- a field nobody reads is refused ------------------------------------------------
    n_jobs = len(jstore.list())
    _bad = {"SECRETFIELD": "SECRETVALUE"}
    for label, r in [
            ("POST /jobs", jc.post("/jobs", json={"path": "talk.mp4", **_bad})),
            ("POST /jobs with the options nested",
             jc.post("/jobs", json={"path": "talk.mp4", "options": {"finish": "template"}})),
            ("POST /jobs/url", jc.post("/jobs/url", json={
                "url": "https://youtu.be/j5HVqFaa2Ts", **_bad})),
            ("POST /jobs/upload", jc.post("/jobs/upload", data={"options": json.dumps(_bad)},
                                          files={"file": ("a.mp4", b"\0" * 16, "video/mp4")})),
            ("POST /jobs/{id}/render", jc.post(f"/jobs/{kept_id}/render", json=_bad))]:
        check(f"{label}: an unknown field is a 422 that names the rule",
              r.status_code == 422 and "unknown field" in r.json()["detail"],
              f"{r.status_code} {r.text[:160]}")
        check(f"{label}: and echoes neither the field nor its value",
              "SECRET" not in r.text and "template" not in r.text, r.text[:200])
    check("and none of them started a job or touched the one there",
          len(jstore.list()) == n_jobs
          and jc.get(f"/jobs/{kept_id}").json()["state"] == "done")
    r = jc.post("/jobs", json={"path": "talk.mp4", "fixups": {"SECRETKEY": 5}})
    check("a 422 inside fixups does not echo the caller's word either",
          r.status_code == 422 and "fixups" in r.text and "SECRET" not in r.text, r.text[:200])
    _ts = (Path(__file__).resolve().parents[2] / "qatf-frontend" / "src" / "api"
           / "types.ts").read_text(encoding="utf-8")
    _block = _ts.split("export interface JobOptions {")[1].split("\n}")[0]
    _sent = set(re.findall(r"^  (\w+)\??:", _block, re.M))
    check("every option the web UI sends is one this API accepts",
          len(_sent) > 20 and _sent <= set(JobOptions.model_fields),
          str(_sent - set(JobOptions.model_fields)))

    # -- leftovers of a crash -----------------------------------------------------------
    _left = FSETTINGS.data_dir / kept_id / ".work" / "finish"
    for finish_as in ("template", "captions"):
        _left.mkdir(parents=True, exist_ok=True)
        (_left / "09-dead-prep.mp4").write_bytes(b"x")
        reset()
        rerender(kept_id, {"finish": finish_as})
        check(f"a {finish_as} render clears what a crash left behind",
              not list(_left.glob("*")) and (_left.parent / "qatf.db").exists())

    # -- switching back -----------------------------------------------------------------------
    reset()
    switched = rerender(partial["id"], {**partial["options"], "finish": "captions"})
    check("rendering captions-only afterwards clears the old finish note",
          switched["finish_used"] == "captions" and switched["finish_note"] == ""
          and not (SPELL_CALLS or ASK_CALLS or MANIFESTS), switched["finish_note"])

(enhance.spell, emphasis.ask, motion.render, motion.ready, finish.run, encode.run,
 worker.probe_video, finish.probe_fps, worker.FETCH_PROGRESS_SECONDS,
 finish.FINISH_H265_ROUTE) = _saved


section("promo — the job")
# Faked like the Finished job: the model, the service and ffmpeg. The state machine,
# the placing, the spelling overlay, the manifest and the record run for real.
from qatf.core.types import DraftPiece, PromoDraft, promo_from_dict  # noqa: E402
from qatf.pipeline import promo_render, thumbnail  # noqa: E402

PROMO_ASKS: list = []
DRAFT: list[PromoDraft] = []
GOOD_DRAFT = PromoDraft([DraftPiece(10.0, "word20 word21 word22 word23 word24", "hook"),
                         DraftPiece(14.0, "word30 word31 word32", "problem", True),
                         DraftPiece(40.0, "word80 word81 word82 word83", "cliffhanger")],
                        hook="what broke?", hook_accent="broke")


def promo_ask(words, seconds, title, model=None, provider=None, settings=None):
    PROMO_ASKS.append({"seconds": seconds, "title": title, "settings": settings})
    return DRAFT[0]


def promo_motion(url, manifest, *, on_progress=None, should_stop=None, timeout=3600.0):
    MANIFESTS.append(manifest)
    root = FSETTINGS.data_dir
    for name in ("output", "sfx"):
        (root / manifest[name]).write_bytes(b"\0" * 64)
    on_progress(1.0)
    on_progress(manifest["duration"] + 5.0)
    if HOOKS.get("motion"):
        HOOKS["motion"](manifest, should_stop)
    return motion.MotionResult(video=manifest["output"], bed=None, phrases=[])


def promo_length(path):
    """What ffprobe would say: each file as long as its own command made it."""
    path = Path(path)
    if path.name not in LENGTHS:
        return 3600.0
    return LENGTHS[path.name]


LENGTHS: dict[str, float] = {}


def promo_run(cmd, quiet=True, on_output=None):
    if HOOKS.get("run"):
        HOOKS["run"](cmd)
    out = Path(cmd[-1])
    if out.name.startswith("piece-") and out.suffix == ".mp4":
        graph = cmd[cmd.index("-filter_complex") + 1]
        LENGTHS[out.name] = int(re.findall(r"trim=end_frame=(\d+)", graph)[-1]) / (30000 / 1001)
    if out.name == "video.mp4":
        LENGTHS[out.name] = sum(v for k, v in LENGTHS.items() if k.startswith("piece-"))
    fake_run(cmd, quiet, on_output)


PSETTINGS = dataclasses.replace(FSETTINGS, data_dir=(SCRATCH / "data-promo").resolve())
_saved = (enhance.spell, emphasis.ask, motion.render, motion.ready, finish.run, encode.run,
          worker.probe_video, worker.probe_duration, worker.FETCH_PROGRESS_SECONDS,
          select.pick_promo, promo_render.run, promo_render.probe_fps,
          promo_render.probe_duration, thumbnail.run, thumbnail.probe_video, FSETTINGS)
FSETTINGS = PSETTINGS
enhance.spell, emphasis.ask, motion.render = job_spell, job_ask, promo_motion
motion.ready = lambda url, timeout=2.0: bool(url)
finish.run = encode.run = promo_render.run = promo_run
worker.probe_video = lambda path: {"width": 1920, "height": 1080}
worker.probe_duration = lambda path: 543.2
worker.FETCH_PROGRESS_SECONDS = 0.0
select.pick_promo = promo_ask
promo_render.probe_fps = lambda path: 30000 / 1001
promo_render.probe_duration = promo_length


def fake_thumbnail_run(cmd, quiet=True, on_output=None):
    Path(cmd[-1]).write_bytes(b"clean copy")


thumbnail.run = fake_thumbnail_run


def reset_promo(draft=GOOD_DRAFT, **hooks):
    reset(**hooks)
    PROMO_ASKS.clear()
    LENGTHS.clear()
    DRAFT[:] = [draft]


with TestClient(create_app(settings=PSETTINGS)) as pc:
    pstore = pc.app.state.store
    STOPPED = {"planned", "done", "failed", "cancelled"}

    def promo_job(until=STOPPED, **options):
        r = pc.post("/jobs", json={"path": "talk.mp4", "language": "en", "kind": "promo",
                                   **options})
        assert r.status_code == 202, r.text
        wait(pc, r.json()["id"], until)
        return pstore.require(r.json()["id"])

    def promo_render_again(job_id, options=None):
        r = pc.post(f"/jobs/{job_id}/render", json=options)
        assert r.status_code == 202, r.text
        wait(pc, job_id, STOPPED - {"planned"})
        return pstore.require(job_id)

    def promo_file(job):
        return PSETTINGS.data_dir / job.id / "clips" / "promo.mp4"

    # -- options ------------------------------------------------------------------
    _opt = JobOptions(kind="promo", episode_title="  The crash ", series=" The Show\n")
    check("a promo stops for review unless told otherwise, and its texts are stripped",
          _opt.auto_render is False and _opt.promo_seconds == K.PROMO_SECONDS
          and (_opt.episode_title, _opt.series) == ("The crash", "The Show"))
    check("auto_render sent as true is kept",
          JobOptions(kind="promo", auto_render=True).auto_render)
    check("a clips job still renders by itself",
          JobOptions().kind == "clips" and JobOptions().auto_render is True)
    for _field, _value in (("promo_seconds", 46), ("promo_seconds", 9), ("kind", "SECRETkind"),
                           ("episode_title", "SECRET\nline"), ("series", "SECRET\u2028line"),
                           ("episode_title", "SECRET" * 40), ("series", "SECRET" * 14)):
        r = pc.post("/jobs", json={"path": "talk.mp4", _field: _value})
        check(f"a bad {_field} is 422, named, and not echoed",
              r.status_code == 422 and _field in r.text and "SECRET" not in r.text,
              r.text[:200])

    # -- planning -----------------------------------------------------------------
    reset_promo()
    job = promo_job(episode_title="The crash", series="The Show")
    plan = promo_from_dict(job.promo or {})
    check("a promo job stops at planned with every piece placed",
          job.state == "planned" and len(plan.pieces) == 3
          and all(p.start is not None and p.end > p.start and p.problem is None
                  for p in plan.pieces), f"{job.state} {job.error} {job.promo}")
    check("it made no clips and rendered nothing",
          job.clips == [] and job.outputs == [] and not RENDERED and not MANIFESTS)
    check("the model was asked once, with the length, the title and the per-job settings",
          PROMO_ASKS == [{"seconds": 20, "title": "The crash", "settings": PSETTINGS}])
    check("the plan has the title, the hook, the default texts and the source's length",
          (plan.episode_title, plan.hook, plan.hook_accent, plan.badge, plan.length_label)
          == ("The crash", "what broke?", "broke?", "Full episode on YouTube", "9:03"),
          str(plan))
    check("the spelling pass ran once and is on the record; no big lines were asked for",
          len(SPELL_CALLS) == 1 and not ASK_CALLS
          and job.spelling == {"fixed": 2, "refused": 1, "note": ""}, str(job.spelling))
    reset_promo()
    r = pc.post("/jobs", json={"path": "talk.mp4", "language": "en", "auto_render": False})
    wait(pc, r.json()["id"], STOPPED)
    clips_job = pstore.require(r.json()["id"])
    check("a clips job has no promo and asks for none",
          clips_job.promo is None and len(clips_job.clips) == 3 and not PROMO_ASKS)

    reset_promo(PromoDraft([*GOOD_DRAFT.pieces, DraftPiece(50.0, "never said")], "h"))
    bad = promo_job(series="The Show")
    check("a piece that is not found stays in the plan, and the message counts it",
          [p["problem"] for p in bad.promo["pieces"]] == [None, None, None, "unmatched"]
          and "1 of 4 pieces need a look" in bad.message, bad.message)
    reset_promo()
    refused = promo_render_again(bad.id)
    check("and rendering it fails with the piece's number",
          refused.state == "failed" and "piece 4 is not placed" in refused.error, refused.error)
    reset_promo(PromoDraft([]))
    empty = promo_job(auto_render=True)
    check("a promo with no pieces waits at planned, as an empty clip plan does",
          empty.state == "planned" and not MANIFESTS, f"{empty.state} {empty.error}")

    # -- rendering ------------------------------------------------------------------
    reset_promo()
    readings = []
    _update = pstore.update

    def promo_spy(job_id, **fields):
        if fields.get("render_progress"):
            readings.append(fields["render_progress"])
        return _update(job_id, **fields)

    pstore.update = promo_spy
    done = promo_render_again(job.id)
    pstore.update = _update
    check("rendering it ends done, with one file and its size",
          done.state == "done" and done.outputs == ["promo.mp4"]
          and done.output_sizes == {"promo.mp4": promo_file(done).stat().st_size}
          and done.finish_used == "promo" and done.finish_note == "",
          f"{done.state} {done.error} {done.outputs} {done.finish_note}")
    check("and the API lists it", pc.get(f"/jobs/{job.id}/clips/promo.mp4").status_code == 200)
    check("the service drew the plan's texts and the corrected words",
          len(MANIFESTS) == 1 and MANIFESTS[0]["hook"] == "what broke?"
          and MANIFESTS[0]["series"] == "The Show"
          and "Word30" in [w["text"] for w in MANIFESTS[0]["words"]]
          and "thumbnail" not in MANIFESTS[0])
    check("a second render does not ask the model again", not (SPELL_CALLS or PROMO_ASKS))
    check("progress is one clip of one, moves, and ends at its own total",
          all(r["clip_index"] == r["clip_count"] == 1 for r in readings)
          and readings[0]["done_seconds"] == 0
          and any(r["done_seconds"] == 1.0 for r in readings)
          and all(r["done_seconds"] <= r["total_seconds"] for r in readings)
          and readings[-1]["done_seconds"] == readings[-1]["total_seconds"] > 0, str(readings))

    # -- a refused render keeps the file -----------------------------------------------
    motion.ready = lambda url, timeout=2.0: False
    promo_file(done).write_bytes(b"the good one")
    reset_promo()
    down = promo_render_again(job.id)
    check("no motion service: failed, and the error names it",
          down.state == "failed" and "motion service" in down.error
          and not MANIFESTS and not RENDERED, down.error)
    check("the good file is kept and still listed",
          promo_file(done).read_bytes() == b"the good one"
          and down.outputs == ["promo.mp4"] and down.finish_used == "promo"
          and set(down.output_sizes) == {"promo.mp4"})
    motion.ready = lambda url, timeout=2.0: bool(url)
    reset_promo()
    up = promo_render_again(job.id)
    check("a service that came up since is used, not judged on the last answer",
          up.state == "done", str(up.error))
    listed: list = []
    _ready = motion.ready
    motion.ready = lambda url, timeout=2.0: (
        listed.append(("asked", pstore.require(job.id).outputs)) or True)
    reset_promo(run=lambda cmd: listed.append(
        (Path(cmd[-1]).name, pstore.require(job.id).outputs)))
    promo_render_again(job.id)
    motion.ready = _ready
    check("the earlier file is listed until it is deleted, and not after",
          listed[0] == ("asked", ["promo.mp4"])
          and [o for name, o in listed if name != "asked"][0] == [], str(listed[:3]))
    check("the final name only ever holds a whole file",
          "promo.mp4" not in [name for name, _ in listed]
          and [p.name for p in promo_file(job).parent.iterdir()] == ["promo.mp4"],
          str(listed[-1:]))
    reset_promo(motion=explode(MotionFailed("the service broke")))
    broke = promo_render_again(job.id)
    check("a render that fails after the old file is gone lists nothing",
          broke.state == "failed" and not promo_file(broke).exists() and broke.outputs == []
          and broke.output_sizes == {} and broke.finish_used == "", str(broke.outputs))

    reset_promo()
    nameless = promo_job()
    nameless = promo_render_again(nameless.id)
    check("no title, show or handle: failed, with nothing to search for",
          nameless.state == "failed" and "nothing to search for" in nameless.error,
          nameless.error)
    reset_promo()
    named = promo_render_again(nameless.id, {"channel_handle": "@qatf.team"})
    check("a handle sent with the render is enough",
          named.state == "done" and MANIFESTS[0]["search"] == "Search YouTube: @qatf.team",
          str(named.error))
    reset_promo()
    odd = promo_render_again(named.id, {"resolution": "source", "ten_bit": True})
    check("a size and a bit depth a promo cannot have are noted",
          odd.state == "done" and "1080p" in odd.finish_note and "8-bit" in odd.finish_note
          and not any(p in odd.finish_note for p in PATHISH), odd.finish_note)

    # -- auto_render, and a spelling pass that fails ---------------------------------------
    reset_promo(spell=explode(ProviderNotConfigured("no key")))
    auto = promo_job(auto_render=True, series="The Show")
    check("auto_render goes straight to done, and a failed spelling pass is asked once",
          auto.state == "done" and len(SPELL_CALLS) == 1 and auto.spelling["note"] != "",
          f"{auto.state} {auto.error} {len(SPELL_CALLS)}")
    reset_promo()
    auto = promo_render_again(auto.id)
    check("the next render asks again, and draws the corrected words",
          len(SPELL_CALLS) == 1 and auto.spelling["fixed"] == 2
          and "Word30" in [w["text"] for w in MANIFESTS[0]["words"]])

    def spelling_not_done():
        """A promo whose first spelling pass failed, so that a render asks again."""
        reset_promo(spell=explode(ProviderNotConfigured("no key")))
        made = promo_job()
        reset_promo()
        return made

    undone = promo_render_again(spelling_not_done().id)
    check("a promo that cannot be drawn is refused before any model is asked",
          "nothing to search for" in undone.error and not SPELL_CALLS, undone.error)
    undone = spelling_not_done()
    motion.ready = lambda url, timeout=2.0: False
    undone = promo_render_again(undone.id, {"series": "The Show"})
    motion.ready = lambda url, timeout=2.0: bool(url)
    check("and so is one the service is not there for",
          "motion service" in undone.error and not SPELL_CALLS, undone.error)

    # -- cancel --------------------------------------------------------------------------
    def cancel_promo(*_args):
        for j in pstore.list():
            if j.running:
                pstore.request_cancel(j.id)

    def stop_promo(manifest, should_stop):
        cancel_promo()
        if should_stop():
            raise MotionStopped("the render was stopped")

    reset_promo(motion=stop_promo)
    stopped = promo_render_again(auto.id)
    check("cancel while the service draws: cancelled, with nothing listed",
          stopped.state == "cancelled" and stopped.error is None and stopped.outputs == []
          and not promo_file(stopped).exists(), f"{stopped.state} {stopped.error}")

    def cancel_and_fail(cmd):
        cancel_promo()
        raise CommandFailed("killed")

    reset_promo(run=cancel_and_fail)
    stopped = promo_render_again(auto.id)
    check("cancel during a cut that then fails: cancelled too",
          stopped.state == "cancelled" and stopped.error is None, str(stopped.error))
    reset_promo()
    auto = promo_render_again(auto.id)
    reset_promo()

    def cancel_at_probe(url, timeout=2.0):
        cancel_promo()
        return True

    motion.ready = cancel_at_probe
    stopped = promo_render_again(auto.id)
    motion.ready = lambda url, timeout=2.0: bool(url)
    check("cancel before the old file is deleted keeps it, and keeps it listed",
          stopped.state == "cancelled" and promo_file(stopped).exists()
          and stopped.outputs == ["promo.mp4"], f"{stopped.state} {stopped.outputs}")
    for auto_render in (True, False):
        reset_promo(spell=cancel_promo)
        stopped = promo_job(auto_render=auto_render, series="The Show")
        check(f"cancel during the spelling pass (auto_render {auto_render}): cancelled",
              stopped.state == "cancelled" and not RENDERED, stopped.state)

    # -- from a link ---------------------------------------------------------------------
    def link_job(picture, **options):
        THUMBNAILS[:] = [picture]
        r = pc.post("/jobs/url", json={"url": URL, "language": "en", "kind": "promo",
                                       **options})
        wait(pc, r.json()["id"], STOPPED)
        j = pstore.require(r.json()["id"])
        return j, sorted(p.name for p in j.source_dir(pstore.root).iterdir()
                         if p.suffix != ".json3")

    NEXT_CAPTIONS[0] = _caption_doc()
    reset_promo()
    linked, files = link_job(b"\x89PNG\r\n\x1a\n original")
    check("a link job asks for the thumbnail and keeps only our copy, beside the video",
          linked.state == "planned" and ASKED_THUMBNAIL[-1] is True
          and files == ["source.mp4", "thumbnail.jpg"], f"{linked.error} {files}")
    check("the title and the length come from YouTube",
          linked.promo["episode_title"] == "a title" and linked.promo["length_label"] == "2:10")
    linked = promo_render_again(linked.id)
    check("and the thumbnail reaches the service",
          linked.state == "done" and "thumbnail" in MANIFESTS[-1], str(linked.error))
    for label, picture in (("not a picture", b"<html>"),
                           ("too large", b"\x89PNG\r\n\x1a\n" + b"0" * K.MAX_THUMBNAIL_BYTES)):
        reset_promo()
        linked, files = link_job(picture)
        check(f"a thumbnail that is {label} costs neither the job nor the video",
              linked.state == "planned" and files == ["source.mp4"], f"{linked.error} {files}")

    def upload_meanwhile(url, dest, **kw):
        found = fake_download(url, dest, **kw)
        (Path(dest) / "thumbnail.jpg").write_bytes(b"chosen by a person")
        return found

    _fetch.download = upload_meanwhile
    reset_promo()
    linked, files = link_job(b"\x89PNG\r\n\x1a\n original")
    _fetch.download = fake_download
    check("a thumbnail uploaded during the download is not replaced by YouTube's",
          files == ["source.mp4", "thumbnail.jpg"]
          and (linked.source_dir(pstore.root) / "thumbnail.jpg").read_bytes()
          == b"chosen by a person", str(files))

    def full_disk(cmd, **_):
        raise OSError("disk full")

    thumbnail.run = full_disk
    reset_promo()
    linked, files = link_job(b"\x89PNG\r\n\x1a\n original")
    check("nor does a disk error while it is stored",
          linked.state == "planned" and files == ["source.mp4"], f"{linked.error} {files}")
    thumbnail.run = fake_thumbnail_run
    TITLES[:] = ["word " * 60]
    reset_promo()
    linked, _ = link_job(None)
    check("a long YouTube title is cut to what a plan may hold",
          linked.promo["episode_title"] == ("word " * 40).strip(),
          linked.promo["episode_title"])
    TITLES[:] = ["a title"]
    pc.post("/jobs/url", json={"url": URL, "language": "en", "auto_render": False})
    settle(pc)
    check("a clips job from a link asks for no thumbnail", ASKED_THUMBNAIL[-1] is False)

    # -- the plan over HTTP -------------------------------------------------------------
    MEASURED: list[Path] = []

    def measure(path):
        MEASURED.append(Path(path))
        return {"width": 1280, "height": 720}

    thumbnail.probe_video = measure

    def edges(body):
        return [(p["start"], p["end"]) for p in body["pieces"]]

    reset_promo()
    web = promo_job(series="The Show", episode_title="The crash")
    PROMO_URL = f"/jobs/{web.id}/promo"
    got = pc.get(PROMO_URL)
    check("GET /promo returns the plan, with each piece's words read from the transcript",
          got.status_code == 200
          and [p["text"] for p in got.json()["pieces"]]
          == ["word20 word21 word22 word23 word24", "Word30 Word31 word32",
              "word80 word81 word82 word83"], got.text[:600])
    seen = got.json()
    check("it says how long the speech is and that it misses the length asked for",
          abs(seen["total_seconds"] - sum(b - a for a, b in edges(seen))) < 1e-9
          and seen["length"] == "short", str((seen["total_seconds"], seen["length"])))
    polled = pc.get(f"/jobs/{web.id}").json()
    check("the job carries the same plan", polled["promo"] == seen
          and polled["has_thumbnail"] is False)
    listed_job = next(j for j in pc.get("/jobs").json()["jobs"] if j["id"] == web.id)
    check("the list of jobs has it too, without reading a transcript for its words",
          edges(listed_job["promo"]) == edges(seen)
          and {p["text"] for p in listed_job["promo"]["pieces"]} == {""})
    check("a clips job has a null promo and no thumbnail",
          (lambda j: j["promo"] is None and j["has_thumbnail"] is False)(
              pc.get(f"/jobs/{clips_job.id}").json()))

    same = pc.put(PROMO_URL, json={"plan": seen})
    check("a plan sent back as it came is accepted and comes back the same",
          same.status_code == 200 and same.json() == seen, same.text[:600])

    edited = json.loads(json.dumps(seen))
    edited["pieces"].insert(0, edited["pieces"].pop(2))
    edited["pieces"][0].update(start=40.1, text="ignored", problem="overlap")
    edited.update(cta="coming tomorrow", total_seconds=-1, length="long")
    saved = pc.put(PROMO_URL, json={"plan": edited})
    check("an edited plan keeps its order and its text, and is cut on the words again",
          saved.status_code == 200 and saved.json()["cta"] == "coming tomorrow"
          and edges(saved.json()) == [edges(seen)[2], edges(seen)[0], edges(seen)[1]],
          saved.text[:600])
    check("what the server works out is not taken from the caller",
          saved.json()["pieces"][0]["text"] == seen["pieces"][2]["text"]
          and saved.json()["pieces"][0]["problem"] is None
          and saved.json()["length"] == "short"
          and saved.json()["total_seconds"] > 0)
    again = pc.put(PROMO_URL, json={"plan": saved.json()})
    check("and a second save moves nothing", again.json() == saved.json())

    rough = json.loads(json.dumps(seen))
    rough["pieces"][0].update(start=10.123, end=11.987)
    rough["pieces"][1].update(start=11.0, end=16.1)
    rough["pieces"][2].update(start=None, end=None)
    kept = pc.put(PROMO_URL, json={"plan": rough, "snap": False}).json()
    check("snap off keeps the times as sent, and still works out the problems",
          edges(kept) == [(10.123, 11.987), (11.0, 16.1), (None, None)]
          and [p["problem"] for p in kept["pieces"]] == [None, "overlap", "unmatched"]
          and kept["pieces"][2]["text"] == "", str(kept["pieces"]))

    def bad_plan(**change):
        body = json.loads(json.dumps(seen))
        body["pieces"][0].update(change.pop("piece", {}))
        body.update(change)
        return body

    whole = pc.get(PROMO_URL).json()
    for label, body in (
            ("two beats", bad_plan(piece={"beat": True})),
            ("a role that is not one", bad_plan(piece={"role": "SECRET"})),
            ("a piece that ends before it starts", bad_plan(piece={"start": 77123.5})),
            ("a time over the limit", bad_plan(piece={"end": 99123456.0})),
            ("a quote over the limit", bad_plan(piece={"quote": "SECRET" * 100})),
            ("a hook over the limit", bad_plan(hook="SECRET" * 20)),
            ("a badge over the limit", bad_plan(badge="SECRET" * 11)),
            ("a line over the limit", bad_plan(cta="SECRET" * 20)),
            ("a title over the limit", bad_plan(episode_title="SECRET" * 40)),
            ("a length label that is not one", bad_plan(length_label="SECRET")),
            ("a length label with a line after it", bad_plan(length_label="9:03\n")),
            ("a missing text", {k: v for k, v in seen.items() if k != "cta"}),
            ("a missing time", {**seen, "pieces": [{"end": 5.0}]}),
            ("too many pieces", bad_plan(pieces=seen["pieces"][:1] * 15))):
        r = pc.put(PROMO_URL, json={"plan": body})
        check(f"a plan with {label} is 422 and nothing is echoed",
              r.status_code == 422 and "SECRET" not in r.text and "77123" not in r.text
              and "99123456" not in r.text, f"{r.status_code} {r.text[:300]}")
    def put_raw(text):                     # httpx will not send these itself
        return pc.put(PROMO_URL, content=text, headers={"content-type": "application/json"})

    r = put_raw(json.dumps({"plan": bad_plan(hook="\ud800")}))
    check("half a character is 422, not a crash when the plan is stored",
          r.status_code == 422, r.text[:300])
    for number in ("1e999", "NaN"):
        r = put_raw(json.dumps({"plan": bad_plan(piece={"start": "@"})}).replace('"@"', number))
        check(f"a start of {number} is 422 and not echoed",
              r.status_code == 422 and number not in r.text
              and "inf" not in r.text.lower().replace("finite", ""), r.text[:300])
    check("none of those changed the stored plan", pc.get(PROMO_URL).json() == whole)

    flat = bad_plan(piece={"start": 10.0, "end": 10.0})
    check("a piece on a word with no length can be saved back",
          pc.put(PROMO_URL, json={"plan": flat, "snap": False}).status_code == 200)

    for field, names in (("badge", "header's label"), ("cta", "end card's line")):
        r = pc.put(PROMO_URL, json={"plan": {**seen, field: "  "}})
        reset_promo()
        bare = promo_render_again(web.id)
        check(f"a blank {field} can be saved, and it is the render that refuses it",
              r.status_code == 200 and r.json()[field] == "  " and bare.state == "failed"
              and names in bare.error and not RENDERED, f"{r.status_code} {bare.error}")

    # -- its neighbours -----------------------------------------------------------------
    pc.put(PROMO_URL, json={"plan": seen})
    for method, body in (("get", None), ("put", {"clips": [{"start": 1.0, "end": 9.0}]})):
        r = pc.request(method, f"/jobs/{web.id}/plan", json=body)
        check(f"{method.upper()} /plan on a promo is 409 and names /promo",
              r.status_code == 409 and "/promo" in r.json()["detail"], r.text)
    picture = {"file": ("t.png", b"\x89PNG\r\n\x1a\n original", "image/png")}
    for method, route, kw in (("get", "promo", {}),
                              ("put", "promo", {"json": {"plan": seen}}),
                              ("get", "thumbnail", {}),
                              ("put", "thumbnail", {"files": picture})):
        r = pc.request(method, f"/jobs/{clips_job.id}/{route}", **kw)
        check(f"{method.upper()} /{route} on a clips job is 409",
              r.status_code == 409 and "promo" in r.json()["detail"], r.text)
        r = pc.request(method, f"/jobs/nope/{route}", **kw)
        check(f"{method.upper()} /{route} on no job is 404", r.status_code == 404, r.text)

    fresh = pstore.create(MEDIA / "talk.mp4", "path", JobOptions(kind="promo").model_dump())
    pstore.update(fresh.id, state="failed")
    r = pc.get(f"/jobs/{fresh.id}/promo")
    check("a promo with no plan yet is 404 on GET and null on the job",
          r.status_code == 404 and pc.get(f"/jobs/{fresh.id}").json()["promo"] is None, r.text)
    r = pc.put(f"/jobs/{fresh.id}/promo", json={"plan": seen})
    check("a plan cannot be cut before there is a transcript",
          r.status_code == 409 and "transcript" in r.json()["detail"], r.text)

    for sent, on, code in (("clips", web.id, 422), ("promo", clips_job.id, 422)):
        before = pstore.require(on)
        r = pc.post(f"/jobs/{on}/render", json={"kind": sent, "crf": 30})
        check(f"a render cannot turn a job into {sent}",
              r.status_code == code and "kind" in r.text
              and pstore.require(on) == before, r.text)
    reset_promo()
    done = promo_render_again(web.id, {"kind": "promo"})
    check("naming the job's own kind is fine", done.state == "done", str(done.error))

    r = pc.put(PROMO_URL, json={"plan": seen})
    after = pc.get(f"/jobs/{web.id}").json()
    check("saving a plan takes a done promo back to planned, with its file kept",
          r.status_code == 200 and after["state"] == "planned"
          and [o["name"] for o in after["outputs"]] == ["promo.mp4"]
          and promo_file(web).is_file(), str(after["state"]))

    words = pc.get(f"/jobs/{web.id}/transcript").json()["words"]
    inside = next(i for i, w in enumerate(words) if w["text"] == "word21")
    words[inside]["text"] = "CORRECTED"
    promo_render_again(web.id)
    r = pc.put(f"/jobs/{web.id}/transcript", json={"words": words})
    fixed = pc.get(PROMO_URL).json()
    check("a corrected word shows in its piece and moves nothing",
          r.status_code == 200 and "CORRECTED" in fixed["pieces"][0]["text"].split()
          and "word21" not in fixed["pieces"][0]["text"].split()
          and edges(fixed) == edges(seen), str(fixed["pieces"][0]))
    check("and the done promo waits to be made again",
          pc.get(f"/jobs/{web.id}").json()["state"] == "planned")

    for state in sorted(RUNNING_STATE_VALUES):
        pstore.update(web.id, state=state)
        r = pc.put(PROMO_URL, json={"plan": seen})
        check(f"a plan cannot be replaced while the job is {state}",
              r.status_code == 409 and state in r.json()["detail"], r.text)
    pstore.update(web.id, state="planned")

    twice = "word20 word21 word22"
    reset_promo(PromoDraft([DraftPiece(10.0, twice), DraftPiece(10.0, twice)], "h"))
    echo = promo_job()
    check("two pieces with one quote: the second is reported as an overlap",
          [p["problem"] for p in pc.get(f"/jobs/{echo.id}/promo").json()["pieces"]]
          == [None, "overlap"])

    reset_promo(PromoDraft([DraftPiece(5.0 + i, f"word{10 + 2 * i} word{11 + 2 * i}")
                            for i in range(16)], "h"))
    many = promo_job()
    shown = pc.get(f"/jobs/{many.id}/promo")
    check("every piece the model returned is shown, past the number a plan may be saved with",
          shown.status_code == 200 and len(shown.json()["pieces"]) == 16
          and len(pc.get(f"/jobs/{many.id}").json()["promo"]["pieces"]) == 16, shown.text[:200])
    fewer = {**shown.json(), "pieces": shown.json()["pieces"][:K.PROMO_MAX_PIECES]}
    check("and it can be saved once enough are removed",
          pc.put(f"/jobs/{many.id}/promo", json={"plan": shown.json()}).status_code == 422
          and edges(pc.put(f"/jobs/{many.id}/promo", json={"plan": fewer}).json())
          == edges(fewer))
    reset_promo(PromoDraft([]))
    none = promo_job()
    r = pc.get(f"/jobs/{none.id}/promo")
    check("a plan with no pieces is shown and can be saved back",
          r.status_code == 200 and r.json()["pieces"] == []
          and pc.put(f"/jobs/{none.id}/promo", json={"plan": r.json()}).json() == r.json())
    pstore.update(none.id, promo={**promo_from_dict({}).__dict__, "hook": "x" * 900, "pieces": [
        {"start": 9.0, "end": 9.0, "role": "odd", "problem": "odd", "quote": "x" * 900}]})
    r = pc.get(f"/jobs/{none.id}/promo")
    check("a stored plan that breaks today's limits is still readable",
          r.status_code == 200 and r.json()["pieces"][0]["role"] == ""
          and pc.get("/jobs").status_code == 200, r.text[:200])

    # -- the thumbnail over HTTP --------------------------------------------------------
    THUMB_URL = f"/jobs/{web.id}/thumbnail"
    stored = web.source_dir(pstore.root) / "thumbnail.jpg"
    check("no thumbnail yet is 404", pc.get(THUMB_URL).status_code == 404)
    r = pc.put(THUMB_URL, files=picture)
    check("a picture is stored and measured",
          r.status_code == 200 and r.json() == {"width": 1280, "height": 720,
                                                "size_bytes": len(b"clean copy")}, r.text)
    r = pc.get(THUMB_URL)
    check("what is served is qatf's own JPEG, never the bytes that were sent",
          r.status_code == 200 and r.headers["content-type"] == "image/jpeg"
          and r.content == b"clean copy", str(r.headers))
    check("and no browser keeps it", r.headers.get("cache-control") == "no-store")
    check("the job says it has one", pc.get(f"/jobs/{web.id}").json()["has_thumbnail"] is True)
    for label, data, code in (
            ("text file", b"just some words", 415),
            ("picture over the limit",
             b"\x89PNG\r\n\x1a\n".ljust(K.MAX_THUMBNAIL_BYTES + 1, b"0"), 413)):
        r = pc.put(THUMB_URL, files={"file": ("SECRET.png", data, "image/png")})
        check(f"a {label} is {code}, and the earlier picture stays",
              r.status_code == code and "SECRET" not in r.text
              and stored.read_bytes() == b"clean copy", r.text[:200])
    r = pc.put(THUMB_URL, files={
        "file": ("t.png", b"\x89PNG\r\n\x1a\n".ljust(K.MAX_THUMBNAIL_BYTES, b"0"))})
    check("a picture exactly at the limit is taken", r.status_code == 200, r.text)

    def no_ffmpeg(cmd, **_):
        raise errors.FFmpegNotFound("/srv/SECRET/ffmpeg not found on PATH")

    def no_ffprobe(path):
        raise FileNotFoundError(2, "No such file or directory", "/srv/SECRET/ffprobe")

    def bad_ffprobe(path):
        raise errors.CommandFailed(f"ffprobe failed on {path}: moov missing SECRET")

    said: list[str] = []
    real_log, thumbnail.log = thumbnail.log, said.append
    for label, run, probe, code in (
            ("no ffmpeg", no_ffmpeg, measure, 503),
            ("no ffprobe", None, no_ffprobe, 503),
            ("a picture that cannot be measured", None, bad_ffprobe, 415)):
        thumbnail.run = run or (lambda cmd: Path(cmd[-1]).write_bytes(b"newer"))
        thumbnail.probe_video = probe
        r = pc.put(THUMB_URL, files=picture)
        check(f"{label}: {code}, no server path in the answer, and the earlier picture stays",
              r.status_code == code and "SECRET" not in r.text and "/" not in r.text
              and stored.read_bytes() == b"clean copy"
              and [p.name for p in stored.parent.glob("thumbnail*")] == ["thumbnail.jpg"],
              f"{r.status_code} {r.text} {stored.read_bytes()}")
    thumbnail.run, thumbnail.probe_video = fake_thumbnail_run, measure
    thumbnail.log = real_log
    check("ffprobe's own reason is logged, without the path",
          len(said) == 1 and said[0].endswith("moov missing SECRET"), str(said))

    for state in sorted(RUNNING_STATE_VALUES):
        pstore.update(web.id, state=state)
        r = pc.put(THUMB_URL, files=picture)
        check(f"a thumbnail sent while the job is {state} is "
              + ("refused" if state == "rendering" else "taken"),
              r.status_code == (409 if state == "rendering" else 200), r.text)
        check(f"and it can be read while the job is {state}",
              pc.get(THUMB_URL).status_code == 200)
    pstore.update(web.id, state="planned")
    reset_promo(motion=explode(MotionFailed("the service broke")))
    promo_render_again(web.id)
    check("a failed render keeps the thumbnail", stored.is_file())

    # -- restart ---------------------------------------------------------------------------
    pstore.update(auto.id, state="rendering")
    back = JobStore(PSETTINGS.data_dir, settings=PSETTINGS).require(auto.id)
    check("a restart fails a promo that was rendering and keeps its plan",
          back.state == "failed" and "restart" in back.error and back.promo == auto.promo)

    def restarted(job_id, **record):
        pstore.update(job_id, state="rendering", **record)
        JobStore(PSETTINGS.data_dir, settings=PSETTINGS)
        return pstore.require(job_id)

    blank = {"outputs": [], "output_sizes": {}, "finish_used": ""}
    promo_file(auto).write_bytes(b"the good one")
    back = restarted(auto.id, **blank)
    check("a restart lists the promo that is on disk, with its size",
          (back.outputs, back.output_sizes, back.finish_used)
          == (["promo.mp4"], {"promo.mp4": 12}, "promo"), str(back.outputs))
    motion.ready = lambda url, timeout=2.0: False
    reset_promo()
    pstore.update(auto.id, **blank)
    back = promo_render_again(auto.id)
    motion.ready = lambda url, timeout=2.0: bool(url)
    check("and a render refused after that lists it too",
          back.state == "failed" and back.outputs == ["promo.mp4"]
          and back.output_sizes == {"promo.mp4": 12}, str(back.outputs))
    promo_file(auto).unlink()
    half = auto.work_dir(pstore.root) / "promo" / "delivered.mp4"
    half.parent.mkdir(parents=True, exist_ok=True)
    half.write_bytes(b"half")
    back = restarted(auto.id, outputs=["promo.mp4"], output_sizes={"promo.mp4": 12},
                     finish_used="promo")
    check("a restart lists nothing when only half a delivery is there",
          back.outputs == [] and back.output_sizes == {} and back.finish_used == "",
          str(back.outputs))
    reset_promo()
    promo_render_again(auto.id)
    check("and the next render clears the half away",
          [p.name for p in promo_file(auto).parent.iterdir()] == ["promo.mp4"]
          and not half.exists())
    kept = {"outputs": ["01-a.mp4"], "output_sizes": {"01-a.mp4": 5}, "finish_used": "captions"}
    back = restarted(clips_job.id, **kept)
    check("a clips job's outputs are left as they were by a restart",
          back.state == "failed" and {k: getattr(back, k) for k in kept} == kept)

(enhance.spell, emphasis.ask, motion.render, motion.ready, finish.run, encode.run,
 worker.probe_video, worker.probe_duration, worker.FETCH_PROGRESS_SECONDS,
 select.pick_promo, promo_render.run, promo_render.probe_fps,
 promo_render.probe_duration, thumbnail.run, thumbnail.probe_video, FSETTINGS) = _saved


raise SystemExit(report())
