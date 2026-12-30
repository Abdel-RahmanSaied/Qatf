"""Run against the real API, SQLite and thread pool. Only Google's HTTP is fake."""

from __future__ import annotations

import json
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from _harness import check, report, section
from fastapi.testclient import TestClient

from qatf.api import create_app
from qatf.api.schemas import JobOptions
from qatf.core import db
from qatf.core.config import Settings
from qatf.core.types import ChannelGrant
from qatf.pipeline import youtube

ROOT = Path(tempfile.mkdtemp(prefix="qatf-publish-"))
ORIGIN = "http://localhost:3000"
SETTINGS = Settings(data_dir=ROOT, media_root=ROOT, youtube_client_id="test-id",
                    youtube_client_secret="PRIVATE-CLIENT-SECRET")
YT = "/api/publishing/youtube"
HEADERS = {"Origin": ORIGIN}
REFRESH = "PRIVATE-REFRESH"
SESSION = "https://www.googleapis.com/upload/youtube/v3/videos?upload_id=secret"
calls: list[dict] = []
started, release = threading.Event(), threading.Event()
behavior = "wait"
channel = "first"
sent = []
videos = {}
updates = []
lookups = []
SYNC = YT + "/sync"
CHANGE = YT + "/schedule"
CALENDAR = "/api/publishing/calendar"
ACCOUNT = {"channel_id": "first"}


def fake(method, url, headers, body=None):
    if url == youtube._TOKEN:
        params = parse_qs(body.decode())
        assert params["client_secret"] == [SETTINGS.youtube_client_secret]
        if params["grant_type"] == ["authorization_code"]:
            assert "code_verifier" in params
            return 200, {}, {"access_token": "test", "refresh_token": REFRESH,
                             "scope": " ".join(youtube._SCOPES)}
        assert params["refresh_token"] == [REFRESH]
        return 200, {}, {"access_token": "test"}
    if url.endswith("/revoke"):
        assert parse_qs(body.decode())["token"] == [REFRESH]
        return 200, {}, {}
    assert headers["Authorization"] == "Bearer test"
    if url == youtube._CHANNEL:
        return 200, {}, {"items": [{"id": channel, "snippet": {"title": "قطف"}}]}
    if url.startswith(youtube._VIDEOS + "?"):
        if method == "GET":
            ids = parse_qs(urlsplit(url).query)["id"][0].split(",")
            lookups.append(ids)
            return 200, {}, {"items": [videos[i] for i in ids if i in videos]}
        assert method == "PUT" and headers["If-Match"] == '"v1"'
        assert url.endswith("?part=status")
        change = json.loads(body)
        updates.append(change)
        if behavior == "precondition":
            return 412, {}, {}
        if behavior == "block":
            started.set()
            assert release.wait(10)
        if behavior != "ignore":
            videos[change["id"]]["status"] = change["status"]
        return 200, {}, change
    if url.startswith(youtube._UPLOAD + "?"):
        data = json.loads(body)
        calls.append(data)
        if behavior == "redirect":
            return 200, {"Location": "https://example.org/upload/youtube/v3/videos"}, {}
        if behavior == "refuse":
            return 403, {}, {"error": {"message": REFRESH}}
        if behavior == "batch":
            return 200, {"Location": SESSION + "&slot=" + data["snippet"]["title"]}, {}
        return 200, {"Location": SESSION}, {}
    if behavior == "batch" and url.startswith(SESSION + "&slot="):
        slot = url.split("=")[-1]
        post = next(c for c in calls if c["snippet"]["title"] == slot)
        return 201, {}, {"id": slot, "status": post["status"]}
    assert url == SESSION and method == "PUT"
    if behavior == "wait":
        started.set()
        assert release.wait(10)
    if behavior == "resume":
        if body == b"":
            assert headers["Content-Range"] == "bytes */6"
            return 308, {"Range": "bytes=0-2"}, {}
        if "Content-Range" not in headers:
            sent.append(body.read(3))
            return 503, {}, {}
        assert headers["Content-Range"] == "bytes 3-5/6"
    sent.append(body.read())
    status = calls[-1]["status"].copy()
    if behavior == "review":
        status.pop("publishAt")
    return 201, {}, {"id": "remote-1", "status": status}


def client_for(app):
    return TestClient(app, base_url=ORIGIN, root_path="/api", headers=HEADERS)


def settled():
    for _ in range(200):
        rows = client.get(route).json()
        if rows and rows[0]["state"] != "uploading":
            return rows[0]
        time.sleep(.03)
    raise AssertionError("upload did not finish")


youtube._request = fake
section("publishing — OAuth, origin and credential boundaries")
with client_for(create_app(replace(SETTINGS, youtube_client_secret=""))) as disabled:
    check("optional credentials", not disabled.get(YT).json()["configured"]
          and disabled.post(YT + "/connect").status_code == 503)

app = create_app(SETTINGS)
with client_for(app) as client:
    store = app.state.store
    check("refuse foreign origin", client.post(YT + "/connect",
          headers={"Origin": "https://example.org"}).status_code == 403)
    start = client.post(YT + "/connect")
    params = parse_qs(urlsplit(start.json()["url"]).query)
    check("offline access, exact redirect URI and PKCE", params["access_type"] == ["offline"]
          and params["redirect_uri"] == [ORIGIN + "/youtube/callback"]
          and params["code_challenge_method"] == ["S256"]
          and "HttpOnly" in start.headers["set-cookie"])
    callback = YT + "/callback"
    check("wrong browser state rejected", client.post(callback, json={
        "code": "secret", "state": "x" * 43}).status_code == 403)
    auth = {"code": "secret", "state": params["state"][0]}
    linked = client.post(callback, json=auth)
    check("connect and discard temporary cookie",
          linked.json() == {"channel_id": "first", "title": "قطف", "can_manage": True}
          and params["scope"] == ["https://www.googleapis.com/auth/youtube.force-ssl"]
          and client.post(callback, json=auth).status_code == 403)
    check("no Google tokens or client secret returned or in the stored grant",
          all(s not in linked.text + str(client.cookies) + client.get(YT).text
              + client.get("/api/settings").text + repr(SETTINGS)
              for s in [REFRESH, SETTINGS.youtube_client_secret])
          and REFRESH.encode() not in db.connect(store.db_path).execute(
              "SELECT encrypted FROM publishing_grants").fetchone()[0])

    section("publishing — validate the file and metadata before any upload")
    job = store.create(ROOT / "source.mov", "path", JobOptions().model_dump())
    name = "01-clip.mp4"
    (job.out_dir(ROOT) / name).write_bytes(b"abcdef")
    (job.out_dir(ROOT) / "other.mp4").write_bytes(b"not a registered output")
    store.update(job.id, state="done", outputs=[name], render_id="original",
                 clips=[{"start": 0, "end": 12, "title": "Test"}])
    route = "/api/publishing/jobs/" + job.id
    local = datetime.now(timezone(timedelta(hours=3))).replace(microsecond=0)
    future = local + timedelta(days=1)
    post = {"platform": "youtube", "channel_id": "first", "name": name,
            "render_id": "original", "title": "عنوان", "description": "وصف",
            "privacy": "private", "publish_at": future.isoformat(), "made_for_kids": False,
            "contains_synthetic_media": True}
    for field, bad, status in [
        ("channel_id", "other", 409), ("name", "other.mp4", 404),
        ("name", "../source.mov", 404), ("render_id", "newer", 409),
        ("title", "   ", 422), ("title", "<bad>", 422), ("title", "a" * 101, 422),
        ("description", "أ" * 2501, 422), ("made_for_kids", "no", 422),
        ("privacy", "public", 422), ("publish_at", "2099-02-01T09:00", 422),
        ("publish_at", "2001-01-01T00:00:00Z", 422), ("url", "secret", 422),
    ]:
        result = client.post(route, json={**post, field: bad})
        check(f"reject invalid {field} with {status}", result.status_code == status
              and "secret" not in result.text and not calls, str(result.status_code))

    key = client.cookies["qatf_youtube"]
    client.cookies.clear()
    check("an unrelated browser cannot see or use the channel",
          client.get(YT).json()["channel"] is None
          and client.post(route, json=post).status_code == 409)
    client.cookies.set("qatf_youtube", key, path="/api/publishing")
    with ThreadPoolExecutor(max_workers=4) as pool:
        codes = list(pool.map(lambda _: client.post(route, json=post).status_code, range(4)))
    check("four simultaneous clicks reserve one upload",
          sorted(codes) == [202, 409, 409, 409] and started.wait(2), str(codes))
    job_path = "/api/jobs/" + job.id
    check("delete, re-render and disconnect cannot race an upload",
          client.delete(job_path).status_code == 409
          and client.post(job_path + "/render", json={"preset": "fast"}).status_code == 409
          and store.require(job.id).options["preset"] != "fast"
          and client.delete(YT).status_code == 409)
    release.set()
    receipt = settled()
    check("scheduled in UTC with explicit audience and visibility",
          receipt["state"] == "uploaded" and receipt["remote_id"] == "remote-1"
          and calls[0] == {
              "snippet": {"title": "عنوان", "description": "وصف"},
              "status": {"privacyStatus": "private", "selfDeclaredMadeForKids": False,
                         "containsSyntheticMedia": True,
                         "publishAt": future.astimezone(timezone.utc).isoformat()}})
    entries = client.get("/api/publishing/calendar").json()
    check("calendar returns the confirmed schedule",
          len(entries) == 1 and entries[0]["job_id"] == job.id
          and entries[0]["publish_at"] == receipt["publish_at"])
    client.cookies.clear()
    check("calendar is private to the linked session",
          client.get("/api/publishing/calendar").json() == [])
    client.cookies.set("qatf_youtube", key, path="/api/publishing")
    check("completed uploads cannot be posted twice", client.post(route,
          json={**post, "retry_unknown": True}).status_code == 409)

    section("publishing — live schedules, changes in Studio and cancellation")
    remote = receipt["remote_id"]
    settings = {"license": "creativeCommon", "embeddable": True, "publicStatsViewable": False,
                "selfDeclaredMadeForKids": False, "containsSyntheticMedia": True}
    videos[remote] = {"id": remote, "snippet": {"channelId": "first"}, "etag": "v1",
                      "status": {**settings, "privacyStatus": "private",
                                 "publishAt": receipt["publish_at"],
                                 "uploadStatus": "processed"}}
    later = (future + timedelta(days=1)).isoformat()
    change = {**ACCOUNT, "remote_id": remote, "expected_publish_at": receipt["publish_at"],
              "publish_at": later}
    for invalid, code in [({"remote_id": "other"}, 409), ({"channel_id": "other"}, 409),
                          ({"publish_at": "2031-05-01T10:00"}, 422),
                          ({"publish_at": "2001-01-01T00:00:00Z"}, 422),
                          ({"privacy": "public"}, 422)]:
        check("reject unsafe schedule edit", client.patch(
            CHANGE, json={**change, **invalid}).status_code == code and not lookups)
    check("require origin for edits and sync", all(
        client.request(method, url, json=data, headers={"Origin": "https://other.org"})
        .status_code == 403 for method, url, data in
        [("PATCH", CHANGE, change), ("POST", SYNC, ACCOUNT)]) and not lookups)
    client.cookies.clear()
    check("a disconnected browser cannot sync or edit another channel",
          client.patch(CHANGE, json=change).status_code == 409
          and client.post(SYNC, json=ACCOUNT).status_code == 409 and not lookups)
    service = app.state.publishing
    legacy_grant = ChannelGrant("youtube", "first", "قطف", REFRESH)
    older = service.save(legacy_grant)
    client.cookies.set("qatf_youtube", older, path="/api/publishing")
    check("a legacy grant must reconnect to change a schedule",
          not client.get(YT).json()["channel"]["can_manage"]
          and client.patch(CHANGE, json=change).status_code == 409 and not lookups)
    client.cookies.clear()
    client.cookies.set("qatf_youtube", key, path="/api/publishing")
    service.forget(older)
    ids = [str(i) for i in range(101)]
    app.state.youtube.statuses(legacy_grant, ids)
    check("status reads respect the per-request video limit",
          lookups == [ids[:50], ids[50:100], ids[100:]])
    started.clear()
    release.clear()
    behavior = "block"
    with ThreadPoolExecutor(max_workers=2) as pool:
        editing = pool.submit(client.patch, CHANGE, json=change)
        assert started.wait(5)
        check("an edit protects the receipt without blocking local reads",
              client.get(route).json()[0]["state"] == "updating"
              and client.delete(job_path).status_code == client.delete(YT).status_code == 409)
        second = pool.submit(client.patch, CHANGE, json=change)
        release.set()
        check("two simultaneous changes apply once",
              editing.result().status_code == 204 and second.result().status_code == 409
              and len(updates) == 1)
    moved = client.get(CALENDAR).json()[0]
    check("move changes only the schedule and preserves visibility, licence and audience",
          datetime.fromisoformat(moved["publish_at"].replace("Z", "+00:00"))
          == datetime.fromisoformat(later)
          and moved["calendar_at"] == moved["publish_at"] and moved["title"] == post["title"]
          and updates[0] == {"id": remote, "status": {**settings, "privacyStatus": "private",
              "publishAt": datetime.fromisoformat(later).astimezone(timezone.utc).isoformat()}})
    cancel = {**change, "expected_publish_at": later, "publish_at": None}
    for behavior, status in [("precondition", 409), ("ignore", 502)]:
        check(f"{behavior} requires review",
              client.patch(CHANGE, json=cancel).status_code == status
              and client.get(route).json()[0]["state"] == "review"
              and client.post(SYNC, json=ACCOUNT).json() == {"review": 0})
    behavior = "normal"
    check("cancel keeps a private upload, confirm by reading back",
          client.patch(CHANGE, json=cancel).status_code == 204
          and updates[-1]["status"] == {**settings, "privacyStatus": "private"}
          and client.get(route).json()[0]["publish_at"] is None
          and client.get(CALENDAR).json()[0]["calendar_at"] == moved["calendar_at"])
    check("reschedule the same private upload without reupload",
          client.patch(CHANGE, json={**change, "expected_publish_at": None}).status_code == 204
          and len(calls) == 1)
    count = len(updates)
    videos[remote]["status"]["publishAt"] = receipt["publish_at"]
    check("a new Studio time cannot be overwritten by a stale browser",
          client.patch(CHANGE, json=cancel).status_code == 409 and len(updates) == count
          and client.post(SYNC, json=ACCOUNT).status_code == 200
          and client.get(route).json()[0]["publish_at"] == receipt["publish_at"])
    videos[remote]["snippet"]["channelId"] = "other"
    check("do not trust a different owner or drop a missing schedule",
          client.post(SYNC, json=ACCOUNT).json() == {"review": 1}
          and client.get(CALENDAR).json()[0]["state"] == "review")
    videos[remote]["snippet"]["channelId"] = "first"
    videos[remote]["status"] = {**settings, "privacyStatus": "public"}
    check("a video already made public cannot be made private by cancelling",
          client.post(SYNC, json=ACCOUNT).json() == {"review": 0}
          and client.get(CALENDAR).json()[0]["privacy"] == "public"
          and client.patch(CHANGE, json=change).status_code == 409 and len(updates) == count)

    section("publishing — batch validation and reservation")
    batch = route + "/schedule"
    second_name = "02-video.mp4"
    (job.out_dir(ROOT) / second_name).write_bytes(b"clip")
    store.update(job.id, outputs=[name, second_name])
    one = {**post, "title": "one"}
    two = {**post, "title": "two", "name": second_name, "publish_at": later}
    check("a missing batch file is refused before any reservation",
          client.post(batch, json={"clips": [two, {**one, "name": "missing.mp4"}]})
          .status_code == 404 and len(client.get(route).json()) == 1)
    for bad in [{"name": name}, {"publish_at": post["publish_at"]}, {"publish_at": None},
                {"retry_unknown": True}, {"channel_id": "second"}, {"render_id": "stale"}]:
        check("reject invalid batch before uploading",
              client.post(batch, json={"clips": [one, {**two, **bad}]}).status_code == 422)
    check("a conflict on the last clip rolls back the first reservation",
          client.post(batch, json={"clips": [two, one]}).status_code == 409
          and len(client.get(route).json()) == len(calls) == 1)
    behavior = "batch"
    store.update(job.id, render_id="batch")
    payload = {"clips": [{**c, "render_id": "batch"} for c in (one, two)]}
    with ThreadPoolExecutor(max_workers=2) as pool:
        codes = list(pool.map(lambda _: client.post(batch, json=payload).status_code, range(2)))
    for _ in range(100):
        rows = client.get(route).json()
        if all(r["state"] == "uploaded" for r in rows):
            break
        time.sleep(.02)
    check("a batch reserves once with individual times and receipts",
          sorted(codes) == [202, 409] and len(calls) == 3
          and {r["remote_id"] for r in rows} == {"one", "two"}
          and len({r["publish_at"] for r in rows}) == 2)

    section("publishing — recovery, ambiguous outcomes and provider failures")
    for behavior, expected in [("redirect", "failed"), ("refuse", "failed"),
                               ("review", "review"), ("resume", "uploaded")]:
        store.update(job.id, render_id=behavior)
        post["render_id"] = behavior
        check("new render does not inherit the old receipt", client.get(route).json() == [])
        if behavior == "resume":
            post.update(privacy="unlisted", publish_at=None)
        assert client.post(route, json=post).status_code == 202
        row = settled()
        check(behavior + " -> " + expected, row["state"] == expected
              and REFRESH not in str(row), str(row))
    check("resumed the original session with only missing bytes",
          sent[-2:] == [b"abc", b"def"] and "publishAt" not in calls[-1]["status"])
    store.update(job.id, render_id="changed")
    channel = "other"
    count = len(calls)
    client.post(route, json={**post, "render_id": "changed"})
    check("refuse a channel switch on refresh before initiating upload",
          settled()["state"] == "failed" and len(calls) == count)
    with db.transaction(store.db_path) as con:
        con.execute("UPDATE publications SET state='uploading' WHERE render_id='changed'")
        con.execute("UPDATE publications SET state='updating' WHERE remote_id='one'")

with client_for(create_app(SETTINGS)) as client:
    client.cookies.set("qatf_youtube", key, path="/api/publishing")
    check("an interrupted schedule change keeps the video ID for review after restart",
          any(r["remote_id"] == "one" and r["state"] == "review"
              for r in client.get(CALENDAR).json()))
    check("grant survives restart, an interrupted transfer is never replayed",
          client.get(YT).json()["channel"]["title"] == "قطف"
          and settled()["state"] == "unknown"
          and client.post(route, json={**post, "render_id": "changed"}).status_code == 409)
    check("disconnect deletes the grant and revokes access",
          client.delete(YT).json()["revoked"] and client.get(route).json() == [])
    check("job deletion also removes its receipts", client.delete(job_path).status_code == 204
          and db.connect(store.db_path).execute("SELECT count(*) FROM publications")
          .fetchone()[0] == 0)

raise SystemExit(report())
