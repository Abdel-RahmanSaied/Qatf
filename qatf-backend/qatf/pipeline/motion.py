"""Stage 5e client: render one Finished clip through the motion service.

`POST /render` takes a manifest and streams newline-delimited JSON back:

    {"type": "progress", "seconds": 1.25}
    {"type": "done", "video": "<path>", "bed": "<path>" | null, "phrases": ["shown"]}
    {"type": "error", "message": "..."}

`phrases` says what became of each big line in the manifest's `emphasis`, in that
order: `shown`, `title` (spoken while the opening title is still up) or
`captions` (the captions beside it would have had too little time to be read).

Plain `http.client`, one connection per render, and three decisions worth
knowing before editing:

* **A reader thread, not a socket timeout.** `should_stop` must be noticed while
  the service is silent (Chrome takes seconds to start). A `socket.timeout`
  inside http.client's buffered reader can leave the response unusable, so the
  thread blocks in a plain read and the caller polls a queue. Stopping shuts
  the socket down, which wakes the thread and tells the server to cancel.
* **No proxy, no redirects.** The URL is internal. urllib would honour
  `HTTP_PROXY`; http.client never looks at it and never follows a redirect.
* **Messages carry no caller content.** A status, at most a short field name
  from our own service, and a scrubbed, capped `error` message. Never the
  manifest, a path, a title or the URL.
"""

from __future__ import annotations

import http.client
import json
import queue
import re
import socket
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import urlsplit

from ..core.constants import MOTION_IDLE_LIMIT
from ..core.errors import MotionFailed, MotionNotAvailable, MotionStopped
from ..core.utils import log

#: how long to wait before asking a busy service again. The service renders one
#: clip at a time and `QATF_WORKERS` may exceed 1, so another job can hold it.
BUSY_RETRY_SECONDS = 2.0
#: how often the caller's `should_stop` and the deadline are looked at.
_POLL_SECONDS = 0.1
_CONNECT_TIMEOUT = 5.0
#: no line at all for this long and the service is called quiet. Patchable.
IDLE_LIMIT = MOTION_IDLE_LIMIT
#: patchable, so a test can make a connect slow
_create_connection = socket.create_connection
#: what the service may say became of a big line
PHRASE_OUTCOMES = ("shown", "title", "captions")
_HOST = re.compile(r"[A-Za-z0-9._:-]+")
_MAX_LINE = 1 << 16
_MAX_MESSAGE = 200
_FIELD = re.compile(r"[A-Za-z0-9_.\[\]]{1,64}")
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]")


@dataclass
class MotionResult:
    video: str
    bed: str | None
    #: one of `PHRASE_OUTCOMES` per manifest phrase; None from a service built
    #: before it reported them.
    phrases: list[str] | None = None


def _endpoint(url: str) -> tuple[str, int]:
    """Host and port of a bare `http://host[:port]` address, or MotionNotAvailable.

    A path, query, fragment or userinfo would be silently dropped by the
    connection, so they are refused: a URL that quietly means something other
    than what was typed is worse than an error. The message names the setting
    and never the value, which may carry a credential."""
    refusal = MotionNotAvailable(
        "QATF_MOTION_URL must be a bare http://host:port address")
    try:
        parts = urlsplit(url)
        scheme, host, port = parts.scheme, parts.hostname, parts.port
        bare = (parts.path in ("", "/") and not parts.query and not parts.fragment
                and parts.username is None and parts.password is None)
    except ValueError:
        raise refusal from None
    if scheme != "http" or not bare or not host or not _HOST.fullmatch(host):
        raise refusal
    return host, port or 80


def _clean(text: object) -> str:
    return _CONTROL.sub(" ", str(text))[:_MAX_MESSAGE].strip()


class _Link:
    """The socket of one attempt, shared between the caller and its thread.

    The caller may give up at any moment, including before the thread has
    connected, and a render the caller no longer listens to is a full clip of
    Chrome time and a 409 for the next job. So giving up is a flag under a lock:
    `abandon` sets it and shuts any socket already published, and the thread
    publishes its socket under the same lock and refuses to send a request once
    the flag is set. Whichever happens first, no request goes out unheard.

    It holds the socket itself because `getresponse()` clears `conn.sock` on a
    `Connection: close` reply while the response keeps reading from it."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._sock: socket.socket | None = None
        self._abandoned = False

    def publish(self, sock: socket.socket) -> bool:
        with self._lock:
            if self._abandoned:
                return False
            self._sock = sock
            return True

    def abandon(self) -> None:
        """Hang up from the caller's thread: `shutdown` sends the FIN at once,
        so the service sees the close and cancels, and wakes the reader.

        Deliberately NOT `close()`: that takes the buffered reader's lock, which
        the reader thread holds while blocked in a read, so closing here waits
        out the very silence a stop is meant to cut short (measured: a stop
        during a 3s gap took 3s). The reader closes everything when it wakes."""
        with self._lock:
            self._abandoned = True
            sock = self._sock
        try:
            if sock is not None:
                sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass

    def close(self) -> None:
        try:
            if self._sock is not None:
                self._sock.close()
        except OSError:
            pass


def _attempt(link: _Link, host: str, port: int, body: bytes, q: queue.Queue) -> None:
    """One request on a thread. Everything it learns goes on `q`."""
    conn = http.client.HTTPConnection(host, port)
    try:
        try:
            sock = _create_connection((host, port), _CONNECT_TIMEOUT)
        except (OSError, UnicodeError):
            q.put(("unavailable",))
            return
        if not link.publish(sock):                   # the caller gave up meanwhile
            sock.close()
            return
        # The connect is bounded; nothing after it is. The service sends no
        # headers until its first byte of output, and Chrome takes seconds to
        # start (a 5s timeout here failed a real render). The caller polls.
        sock.settimeout(None)
        conn.sock = sock
        try:
            conn.request("POST", "/render", body=body,
                         headers={"Content-Type": "application/json"})
            resp = conn.getresponse()
            if resp.status != 200:
                raw = resp.read(4096)
                try:
                    info = json.loads(raw)
                except ValueError:
                    info = {}
                q.put(("status", resp.status, info if isinstance(info, dict) else {}))
                return
            while True:
                line = resp.readline(_MAX_LINE)
                if not line:
                    q.put(("eof",))
                    return
                if not line.strip():
                    continue
                try:
                    obj = json.loads(line)
                except ValueError:
                    q.put(("garbled",))
                    return
                q.put(("line", obj))
                if isinstance(obj, dict) and obj.get("type") in ("done", "error"):
                    return
        except (OSError, http.client.HTTPException, UnicodeError):
            q.put(("lost",))
    finally:
        try:
            conn.close()
        except OSError:
            pass
        link.close()
        q.put(("end",))


def _refusal(status: int, info: dict) -> MotionFailed:
    text = f"the motion service refused the render (HTTP {status})"
    field = info.get("field")
    if status == 422 and isinstance(field, str) and _FIELD.fullmatch(field):
        text += f": invalid manifest, field {field}"
        if field == "template":
            text += ". It is older than this server; rebuild its image"
    return MotionFailed(text)


def _phrases_ok(phrases: object, count: int) -> bool:
    return (isinstance(phrases, list) and len(phrases) == count
            and all(isinstance(p, str) and p in PHRASE_OUTCOMES for p in phrases))


def _dispatch(ev: tuple, on_progress: Callable[[float], None] | None,
              count: int) -> MotionResult | bool | None:
    """One event from the reader thread. Returns the result on `done`, True when
    the service is busy, None to keep reading; raises for everything else.
    `count` is how many big lines the manifest asked for.

    The one place a line is understood, so the live loop and the drain after the
    deadline cannot disagree about what `done` and `error` mean."""
    kind = ev[0]
    if kind == "line":
        obj = ev[1]
        typ = obj.get("type") if isinstance(obj, dict) else None
        if typ == "progress":
            seconds = obj.get("seconds")
            if isinstance(seconds, (int, float)) and on_progress:
                try:
                    on_progress(float(seconds))
                except Exception as exc:          # noqa: BLE001
                    log(f"  (progress callback failed: {type(exc).__name__})")
            return None
        if typ == "done":
            video, bed = obj.get("video"), obj.get("bed")
            if not isinstance(video, str) or not (bed is None or isinstance(bed, str)):
                raise MotionFailed("the motion service sent a malformed result")
            if "phrases" not in obj:
                # The video is whole; only the report about it is missing.
                log("      finish: the motion service does not report big lines; "
                    "rebuild its image")
                return MotionResult(video=video, bed=bed)
            if not _phrases_ok(obj["phrases"], count):
                raise MotionFailed("the motion service sent a malformed result")
            return MotionResult(video=video, bed=bed, phrases=obj["phrases"])
        if typ == "error":
            msg = _clean(obj.get("message", "")) or "no reason given"
            raise MotionFailed(f"the motion render failed: {msg}")
        raise MotionFailed("the motion service sent an unrecognised line")
    if kind == "status":
        if ev[1] == 409:
            return True
        raise _refusal(ev[1], ev[2])
    if kind == "unavailable":
        raise MotionNotAvailable("the motion service is not reachable")
    if kind == "garbled":
        raise MotionFailed("the motion service sent a line that is not JSON")
    raise MotionFailed("the motion service ended the stream before finishing")  # eof, lost, end


def render(url: str, manifest: dict, *,
           on_progress: Callable[[float], None] | None = None,
           should_stop: Callable[[], bool] | None = None,
           timeout: float = 3600.0) -> MotionResult:
    """Render one clip. Blocks until `done`, or raises.

    `should_stop()` true hangs up (the service cancels and removes its partial
    files) and raises `MotionStopped`. `timeout` bounds the whole call,
    including any wait for a busy service."""
    host, port = _endpoint(url)
    body = json.dumps(manifest).encode("utf-8")
    count = len(manifest.get("emphasis") or [])
    deadline = time.monotonic() + timeout

    def stopping() -> bool:
        return bool(should_stop and should_stop())

    while True:
        # Before any thread exists: a stop or an expired deadline must not even
        # start a request.
        if stopping():
            raise MotionStopped("the render was stopped")
        if time.monotonic() >= deadline:
            raise MotionFailed("the motion render timed out")
        link = _Link()
        q: queue.Queue = queue.Queue()
        threading.Thread(target=_attempt, args=(link, host, port, body, q),
                         name="qatf-motion-read", daemon=True).start()
        last_heard = time.monotonic()
        busy = False
        try:
            while True:
                if stopping():
                    raise MotionStopped("the render was stopped")
                if time.monotonic() >= deadline:
                    # Past the deadline, look only at what has ALREADY arrived,
                    # and count it once: a flood of lines must not be able to
                    # extend the timeout, and a `done` already received is not
                    # discarded for being a moment late. Nothing is reported.
                    for _ in range(q.qsize()):
                        try:
                            late = _dispatch(q.get_nowait(), None, count)
                        except queue.Empty:
                            break
                        if isinstance(late, MotionResult):
                            return late
                        if late is True:
                            break
                    raise MotionFailed("the motion render timed out")
                try:
                    ev = q.get(timeout=_POLL_SECONDS)
                except queue.Empty:
                    if time.monotonic() - last_heard >= IDLE_LIMIT:
                        raise MotionFailed(
                            "the motion service went quiet and was abandoned") from None
                    continue
                if isinstance(out := _dispatch(ev, on_progress, count),
                              MotionResult):
                    return out
                if ev[0] == "line":
                    last_heard = time.monotonic()
                if out is True:
                    busy = True
                    break
        finally:
            link.abandon()
        if busy:
            wait_until = time.monotonic() + BUSY_RETRY_SECONDS
            while time.monotonic() < wait_until:
                if stopping():
                    raise MotionStopped("the render was stopped")
                if time.monotonic() >= deadline:
                    break
                time.sleep(min(_POLL_SECONDS, BUSY_RETRY_SECONDS))
            if time.monotonic() >= deadline:
                raise MotionFailed("the motion service stayed busy until the timeout")


def ready(url: str | None, timeout: float = 2.0) -> bool:
    """Whether the service answers `GET /healthz` with 200 and `ready: true`.

    False for no URL, a refused connection, a 503 (Chrome or the bundle is
    missing) or anything unreadable. Never raises."""
    if not url:
        return False
    try:
        host, port = _endpoint(url)
        conn = http.client.HTTPConnection(host, port, timeout=timeout)
        try:
            conn.request("GET", "/healthz")
            resp = conn.getresponse()
            data = json.loads(resp.read(4096))
            return resp.status == 200 and isinstance(data, dict) and data.get("ready") is True
        finally:
            conn.close()
    except (OSError, http.client.HTTPException, ValueError, UnicodeError,
            MotionNotAvailable):
        return False


# -- the health probe -------------------------------------------------------
#
# The same shape as `utils.ffmpeg_available`, for the same measured reason: a
# probe on the request path made /healthz the slowest endpoint on the server.
# Here the probe is a network call that can take its full timeout, so the rule
# is stricter: a request NEVER waits on it. Primed at startup; an expired answer
# is served stale while a daemon thread refreshes; a URL never seen is answered
# `False` while a refresh starts.
MOTION_PROBE_TTL = 30.0
_probe: dict[str, tuple[float, bool]] = {}
_refreshing: set[str] = set()
_probe_lock = threading.Lock()


def prime_probe(url: str | None) -> bool:
    """Probe once, synchronously. Call at startup, off the request path."""
    if not url:
        return False
    ok = ready(url)
    _probe[url] = (time.monotonic(), ok)
    return ok


def _refresh(url: str) -> None:
    try:
        prime_probe(url)
    finally:
        with _probe_lock:
            _refreshing.discard(url)


def _refresh_in_background(url: str) -> None:
    with _probe_lock:
        if url in _refreshing:
            return
        _refreshing.add(url)
    threading.Thread(target=_refresh, args=(url,), name="qatf-motion-probe",
                     daemon=True).start()


def probe_ready(url: str | None, max_age: float = MOTION_PROBE_TTL) -> bool:
    """Whether the motion service is ready. Never blocks."""
    if not url:
        return False
    cached = _probe.get(url)
    if cached is None:
        _refresh_in_background(url)
        return False
    if time.monotonic() - cached[0] >= max_age:
        _refresh_in_background(url)
    return cached[1]
