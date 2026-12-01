"""SEC-2 (security.md B3, B4 and B5): one write limiter shared by every worker.

Two layers, cheapest first. The memory layer is this worker's own sliding
window, held under a lock (the threads of one gunicorn worker share it) and
swept so it never grows with the number of people. The shared layer is one
small Firestore document per key per window, so a limit of 30 is 30 across
both workers and every Cloud Run instance, and a restart forgets nothing; it
is consulted only after the memory layer has said yes, and only for the keys
that ask for it. A refusal costs one read; an admitted write one read and one
merge with Increment. A store that cannot answer never refuses anyone (fail
open: an outage must not stop the company posting), and the memory layer
still holds.

The shared layer is skipped on the local dev store (MemDB): it lives inside
the one process that serves it, so the memory layer already sees every
request there. The proof hands a MemDB to two limiters as if it were the
shared store, which is how two workers meet one Firestore.

client_addr() is the visitor's address for rate limiting and its log lines
only (B3): ProxyFix trusts no forwarded hop (B1.12 rule 3), so on Cloud Run
remote_addr is Google's own front end for everyone, and one limit by it
would throttle the whole company at once. The dev checks never read it.
"""

import hashlib
import math
import os
import threading
import time
from collections import namedtuple
from datetime import datetime, time as dtime, timedelta, timezone

import pytz

COLLECTION = 'rate_counters'

try:   # the real store's sentinel; MemDB matches Increment by class name
    from google.cloud.firestore import Increment as _Increment
except Exception:   # pragma: no cover - the dev box without the client library
    from backend.devstore import Increment as _Increment


def proxy_hops():
    """How many trusted proxies append to X-Forwarded-For in front of the
    app: RATE_LIMIT_PROXY_HOPS when it is a whole number 0 to 5, else 1 on
    Cloud Run (K_SERVICE set: Google's front end appends the visitor) and 0
    anywhere else (the peer itself is the visitor). A Google load balancer in
    front of Cloud Run appends one more, so that setup sets 2."""
    raw = (os.environ.get('RATE_LIMIT_PROXY_HOPS') or '').strip()
    if raw.isdigit() and int(raw) <= 5:
        return int(raw)
    return 1 if os.environ.get('K_SERVICE') else 0


def client_addr(request, hops=None):
    """The visitor's address as the last trusted proxy saw it: the hops-th
    entry from the right of X-Forwarded-For (everything left of it was
    written by the visitor and can say anything). With no hop to trust, or a
    header shorter than the trusted chain, the peer address."""
    hops = proxy_hops() if hops is None else hops
    peer = request.remote_addr or ''
    if hops <= 0:
        return peer
    parts = [p.strip() for p in (request.headers.get('X-Forwarded-For') or '').split(',')]
    parts = [p for p in parts if p]
    if len(parts) < hops:
        return peer
    return parts[-hops][:64]


def _is_memdb(db):
    return type(db).__name__ == 'MemDB'


DAY = 86400
_CHICAGO = pytz.timezone('America/Chicago')


def window_bounds(window_s, now):
    """The fixed window `now` falls in: (bucket, seconds until it ends). A
    day is BriteCo's own, from midnight to midnight in Chicago (DST kept), so
    "Try again tomorrow" means tomorrow where the company is; every other
    window is counted from the epoch in whole windows."""
    if window_s == DAY:
        here = datetime.fromtimestamp(now, timezone.utc).astimezone(_CHICAGO)
        nxt = _CHICAGO.localize(datetime.combine(here.date() + timedelta(days=1), dtime()))
        return here.date().toordinal(), max(0.0, nxt.timestamp() - now)
    return int(now // window_s), window_s - (now % window_s)


Verdict = namedtuple('Verdict', 'ok retry_after token')


class Limiter:
    """check(key, limit, window_s, cost=1, shared=True) -> Verdict(ok,
    retry_after, token); allow(...) -> bool; refund(token) gives back what an
    admitted check took (the daily bytes of an upload the server then refused)."""

    SWEEP_EVERY = 60.0

    def __init__(self, db_getter, log=print, shared_on_memdb=False):
        self._db = db_getter
        self._log = log
        self._shared_on_memdb = shared_on_memdb
        self._mem = {}            # key -> (window_s, [(t, cost), ...])
        self._told = {}           # key -> (window_s, bucket): the window a refusal of it was last logged in
        self._lock = threading.Lock()
        self._swept = time.time()
        self._warned = 0.0

    def reset(self):
        with self._lock:
            self._mem.clear()
            self._told.clear()

    def _memory_check(self, key, limit, window_s, cost, now):
        """This worker's count. A window shorter than a day slides (no burst
        at a window's edge); the day is the fixed Chicago day the shared layer
        counts too, so both layers turn over at the same midnight. -> (ok,
        retry_s)."""
        with self._lock:
            _w, hits = self._mem.get(key, (window_s, []))
            if window_s >= DAY:
                bucket, left = window_bounds(window_s, now)
                hits = [(t, c) for (t, c) in hits if window_bounds(window_s, t)[0] == bucket]
            else:
                hits = [(t, c) for (t, c) in hits if now - t < window_s]
            used = sum(c for _t, c in hits)
            if used + cost > limit:
                self._mem[key] = (window_s, hits)
                if window_s >= DAY:
                    return False, left
                # the moment enough of the oldest hits have left the window
                need, freed, retry = used + cost - limit, 0, window_s
                for t, c in hits:
                    freed += c
                    if freed >= need:
                        retry = t + window_s - now
                        break
                return False, retry
            hits.append((now, cost))
            self._mem[key] = (window_s, hits)
            if now - self._swept > self.SWEEP_EVERY:
                self._swept = now
                for k in [k for k, (w, h) in self._mem.items() if not h or now - h[-1][0] >= w]:
                    del self._mem[k]
                for k in [k for k, (w, b) in self._told.items() if window_bounds(w, now)[0] != b]:
                    del self._told[k]
            return True, 0

    def _memory_give_back(self, key, t, cost):
        with self._lock:
            w, hits = self._mem.get(key, (None, []))
            if (t, cost) in hits:
                hits.remove((t, cost))

    def _ref(self, doc_id):
        db = self._db() if self._db else None
        if db is None or (_is_memdb(db) and not self._shared_on_memdb):
            return None
        return db.collection(COLLECTION).document(doc_id)

    def _shared_check(self, key, limit, window_s, cost, now):
        """The count every worker and instance shares: the counter is raised
        FIRST (Increment is atomic in the store) and read back, so two workers
        never both take the last place; a count over the limit is put back at
        once and refused. Fail open. -> (ok, retry_s, doc_id or None)."""
        bucket, left = window_bounds(window_s, now)
        doc_id = '%s-%d-%d' % (hashlib.sha256(key.encode('utf-8')).hexdigest()[:40], int(window_s), bucket)
        try:
            ref = self._ref(doc_id)
            if ref is None:
                return True, 0, None
            # expires_at is the field a Firestore TTL policy on rate_counters
            # removes the document by (a whole window after this one ends).
            ref.set({'n': _Increment(cost),
                     'expires_at': datetime.fromtimestamp(now + left + window_s, timezone.utc)}, merge=True)
            snap = ref.get()
            used = (snap.to_dict() or {}).get('n', 0) if snap.exists else 0
            if not isinstance(used, (int, float)) or isinstance(used, bool):
                used = 0
            if used > limit:
                ref.set({'n': _Increment(-cost)}, merge=True)
                return False, left, None
            return True, 0, doc_id
        except Exception as exc:
            if now - self._warned > 60:
                self._warned = now
                self._log(f"[LIMIT] the shared counter could not be read or written ({exc!r}); admitting on this worker's count")
            return True, 0, None

    def check(self, key, limit, window_s, cost=1, shared=True):
        now = time.time()
        ok, retry = self._memory_check(key, limit, window_s, cost, now)
        if not ok:
            return Verdict(False, max(1, int(math.ceil(retry))), None)
        doc_id = None
        if shared:
            ok, retry, doc_id = self._shared_check(key, limit, window_s, cost, now)
            if not ok:
                if cost > 1:
                    # a budget (the daily bytes): what was refused never
                    # counts here either, or this worker would turn away a
                    # smaller upload the shared count still has room for. A
                    # count of one stays, so a script's next try is refused
                    # by memory alone, without a store call.
                    self._memory_give_back(key, now, cost)
                return Verdict(False, max(1, int(math.ceil(retry))), None)
        return Verdict(True, 0, (key, now, cost, doc_id))

    def allow(self, key, limit, window_s, cost=1, shared=True):
        return self.check(key, limit, window_s, cost=cost, shared=shared).ok

    def refund(self, token):
        """Give back what an admitted check took, in both layers."""
        if not token:
            return
        key, t, cost, doc_id = token
        self._memory_give_back(key, t, cost)
        if doc_id:
            try:
                ref = self._ref(doc_id)
                if ref is not None:
                    ref.set({'n': _Increment(-cost)}, merge=True)
            except Exception as exc:
                self._log(f"[LIMIT] a count could not be given back ({exc!r})")

    def first_refusal(self, key, window_s):
        """True once per key per window: a script at full speed writes one
        log line a window, never one a request."""
        b = window_bounds(window_s, time.time())[0]
        with self._lock:
            if self._told.get(key) == (window_s, b):
                return False
            self._told[key] = (window_s, b)
            return True


# The families a person's writes fall in (B4, B1.12 rule 24). Each: the
# limit, its window in seconds, whether the shared counter holds it, and the
# sentence a person reads when they meet it (the app shows the envelope's
# error, never a bare 429). A number and its unit are joined by U+00A0. Every
# number is one tuple here, so a change to a limit is one line.
MB = 1024 * 1024
FAMILIES = {
    # posts and comments, and the writes that put a notification in front of
    # someone else (a nudge, a reminder, a report, a group chat opened for
    # every member, a question to a leader)
    'posts':        (30, 60, True,
                     'That is a lot to send in one minute. Wait a moment, then send it again.'),
    # chat messages: a one-word burst ("ok", "on my way") is a person, so
    # their own family at one a second for a whole minute (design director's
    # ruling, 2026-11-07)
    'messages':     (60, 60, True,
                     'That is a lot of messages in one minute. Wait a moment, then send it again.'),
    'uploads':      (20, 60, True,
                     'That is a lot of uploads in one minute. Wait a moment, then add the rest.'),
    # the bytes a person puts in BriteSide's own media bucket in a Chicago
    # day (B8), counted by the upload's declared length and given back when
    # the upload is refused
    'upload-bytes': (200 * MB, DAY, True,
                     'You have uploaded 200 MB today, the most BriteSide takes from one person in a day. Try again tomorrow.'),
    'reactions':    (120, 60, False,
                     'That is a lot of reactions in one minute. Wait a moment, then try again.'),
    # each preview fetches a stranger's page (security.md F3: 30, cached by URL)
    'link-previews': (30, 60, False,
                      'That is a lot of link previews in one minute. Wait a moment, then try again.'),
    'writes':       (300, 60, False,
                     'That is a lot of changes in one minute. Wait a moment, then try again.'),
}

_POSTS_EXACT = {('POST', '/api/feed/posts'), ('POST', '/api/feed/chats/nudge'), ('POST', '/api/feed/chats/gchat'),
                ('POST', '/api/desk/asks')}
_MESSAGES_EXACT = {('POST', '/api/feed/chats/send'), ('POST', '/api/feed/chats/poll')}
# The uploads: a file into the media bucket, a Tenor GIF copied into it, and
# the opening of event photo uploads (their bytes go to the company's Drive,
# held by eventphotos' own limits: 60 a minute an event, 500 files a day).
_UPLOAD_EXACT = {('POST', '/api/upload-media'), ('POST', '/api/media/gif-import')}
# The bytes of the media bucket, by the request's declared length.
_BYTES_EXACT = {('POST', '/api/upload-media')}
# Doors with a limiter of their own or none to keep: the local dev doors, the
# scheduler's jobs and Drive's notices (their secret or channel token).
_EXEMPT_PREFIXES = ('/api/dev/', '/api/jobs/')
_EXEMPT_EXACT = {'/api/drive/notify'}
WRITE_METHODS = ('POST', 'PUT', 'PATCH', 'DELETE')


def _is_chunk(method, parts):
    """PUT /api/photo-uploads/<uid>/chunk: one piece of an event photo relayed
    to Drive. Its volume is the upload session it belongs to (opened under
    'uploads' and eventphotos' caps, at most the size declared there), so it
    counts against no family; a relay of a large video sends hundreds."""
    return method == 'PUT' and len(parts) == 4 and parts[:2] == ['api', 'photo-uploads'] and parts[3] == 'chunk'


def families_of(method, path):
    """The families one request counts against, most specific first; every
    write a person makes also counts against 'writes'. Reads are limited at
    the edge (B5), except the link preview, which fetches a stranger's page."""
    if method == 'GET':
        return ['link-previews'] if path == '/api/media/og-preview' else []
    if method not in WRITE_METHODS or not path.startswith('/api/'):
        return []
    if path.startswith(_EXEMPT_PREFIXES) or path in _EXEMPT_EXACT:
        return []
    parts = path.strip('/').split('/')
    if _is_chunk(method, parts):
        return []
    fams = []
    if method == 'POST' and ((method, path) in _POSTS_EXACT
                             or (len(parts) == 5 and parts[:3] == ['api', 'feed', 'posts'] and parts[4] in ('comments', 'report'))
                             or (len(parts) == 7 and parts[:3] == ['api', 'feed', 'posts'] and parts[4] == 'comments' and parts[6] == 'report')
                             or (len(parts) == 5 and parts[:3] == ['api', 'desk', 'asks'] and parts[4] == 'remind')):
        fams.append('posts')
    elif (method, path) in _MESSAGES_EXACT:
        fams.append('messages')
    elif (method, path) in _UPLOAD_EXACT or (
            method == 'POST' and len(parts) == 5 and parts[:2] == ['api', 'events'] and parts[3:] == ['photos', 'uploads']):
        fams.append('uploads')
    elif method == 'POST' and parts[-1] in ('react', 'cheer', 'vote'):
        fams.append('reactions')
    if (method, path) in _BYTES_EXACT:
        fams.append('upload-bytes')
    fams.append('writes')
    return fams


def length_required(method, path):
    """A body of file bytes must say how large it is (Content-Length): the
    daily bytes are counted by it, and a body sent in chunks with no length
    would count as nothing while the server read all of it. Every browser
    sends the length for a FormData or Blob body, so only a script meets the
    411."""
    if (method, path) in _BYTES_EXACT:
        return True
    return _is_chunk(method, path.strip('/').split('/'))
