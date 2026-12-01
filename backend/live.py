"""The live engine's server half (D79-04, the D21-09 cost law).

Every view that shows data other people change refreshes itself on one beat
(every 15 seconds and on every return to the tab, D37-13). Before this module
each view re-read its whole list on its own timer: the feed's 80 posts, every
notification the person has, the whole company's chat collection, an open
thread's entire history, about 1,860 Firestore reads per person per minute on
the feed alone. Now the page asks ONE question per beat, GET /api/live/pulse,
and refetches a list only when its stamp moved.

Stamps. Collection `live` holds three few-field documents split by traffic,
so no single document carries more than its share of Firestore's sustained
one-write-per-second guidance:
    live/posts  posts, celebrations, featured, stand
    live/chats  chats_all, desk
    live/g      groups, events, directory, suggestions, issues, queue,
                reports, audit, platform
Collection `live_u` holds one document per person (its id is the chat read
key of the address, never the address itself): notif, chats, drafts,
desk_mine, ach (ACH-A4: the achievements' earned and seen moments). Every
field is an integer counter; a client only ever compares a value with the
last one it saw.

Where stamps move.
- `finish()` runs after every request (app.py's `_live_after`): a successful
  (2xx) POST, PUT, PATCH or DELETE under /api/ bumps the families its path
  names in LIVE_FAMILIES. LIVE_PRIVATE names every mutating route that bumps
  nothing on purpose. A route in neither list is a defect the smoke suite
  fails on (`classify` answers None for it), so a new route can never forget
  to be live.
- `mark(*families)` and `people(emails, *kinds)` are called by the code that
  wrote (notify(), every chat write, the read marker, feed drafts, the lazy
  publishers that run inside a read). Inside a request they are collected
  and written once, after the handler, as small writes (one per
  global document touched and one per person, all in one batch); outside
  a request (a job, a thread) they write at once.
- Best effort: a stamp write has a 2 second deadline, and an error is logged
  and swallowed. It never fails the write that caused it; a missed stamp
  shows on the next change of that family or the next view entry, and the
  data itself is never lost.

The pulse. GET /api/live/pulse reads the three global documents through a
per-worker cache that lives 3 seconds (a worker's own bump refreshes it at
once), plus the caller's own `live_u` document (one read), and answers
{success, at, build, maintenance, t, u}. `t` is filtered by role: chats_all,
queue and reports for editors; desk and audit for platform admins. A second
pulse from the same person inside 2 seconds is answered from memory. The
pulse also carries what falls due with the clock, because the page no
longer reads the lists that used to carry it: the feed's due work (the
day's seed, scheduled and welcome posts, desk reminders; at most once every
30 seconds per process, D78-2382) and the caller's scheduled chat messages
whose moment has come (listed on their own stamp document, D78-2381).

Cost (D21-09): an idle person costs about 5 reads a minute on the feed
(4 pulses of 1 read, plus their share of the shared 3 second global read)
and about 13 on Messages, against about 1,860 and 4,620 before.
"""
import threading
import time
from datetime import datetime, timezone

from flask import Blueprint, g, has_request_context, jsonify

try:
    from google.cloud import firestore as _gfs
except ImportError:  # pragma: no cover - firestore is in requirements
    _gfs = None

from backend import devstore

live_bp = Blueprint('live', __name__)
_deps = {}

# The sentinel source matches the client in use: the real module's Increment
# for a real client, the stand-in's for the dev store (which also reads the
# real one by class name, D78-2380).
_fx = _gfs if _gfs is not None else devstore

LIVE_COLLECTION = 'live'
LIVE_PEOPLE_COLLECTION = 'live_u'

# The three global stamp documents and the families each one carries.
GLOBAL_DOCS = {
    'posts': ('posts', 'celebrations', 'featured', 'stand'),
    'chats': ('chats_all', 'desk'),
    'g': ('groups', 'events', 'directory', 'suggestions', 'issues', 'queue', 'reports', 'audit', 'platform'),
}
FAMILY_DOC = {fam: doc for doc, fams in GLOBAL_DOCS.items() for fam in fams}
PERSONAL = ('notif', 'chats', 'drafts', 'desk_mine', 'ach')   # ACH-A4: ach, a step earned or a moment seen, so every open device knows

# The pulse's role filter: families only an editor's views read, and families
# only a platform admin's views read. Everyone else never sees them move.
EDITOR_ONLY = ('chats_all', 'queue', 'reports')
ADMIN_ONLY = ('desk', 'audit')

MUTATING = ('POST', 'PUT', 'PATCH', 'DELETE')

# Path patterns are written segment by segment; '*' stands for one segment
# (an id). A pattern matches a path that starts with its segments, and the
# most specific pattern wins (the longest, then the one with the fewest '*').
# The same patterns read Flask's own route table ('<post_id>' is a segment
# like any other), which is how the smoke suite proves every mutating route
# is in one of the two lists.
LIVE_FAMILIES = (
    ('/api/feed/posts', ('posts', 'queue')),          # create, edit, delete: the post and its newsletter twin
    ('/api/feed/posts/*/react', ('posts',)),
    ('/api/feed/posts/*/media/*/react', ('posts',)),
    ('/api/feed/posts/*/comments', ('posts',)),
    ('/api/feed/posts/*/comments/*/report', ('posts', 'reports')),   # CM-1 (D78-2743): a comment's report reaches the desk
    ('/api/feed/posts/*/comments/*/hide', ('posts', 'reports')),     # CM-1 (D78-2742): a hide closes the reports open on it
    ('/api/feed/posts/*/vote', ('posts',)),
    ('/api/feed/posts/*/poll', ('posts',)),
    ('/api/feed/posts/*/stand', ('posts', 'stand')),
    ('/api/feed/posts/*/report', ('posts', 'reports')),
    ('/api/feed/posts/*/schedule', ('posts', 'queue')),
    ('/api/feed/posts/*/category', ('posts', 'audit')),   # KI-1 (D78-2758): a relabel redraws the card; an editor's leaves an audit row
    ('/api/face-asks', ('posts', 'queue')),     # D84-B1-PRIVACY: an Allow returns a held photo to its post and its twin, and every open feed redraws it
    ('/api/face-holds', ('posts',)),            # D84-B1-PRIVACY: the poster's Leave this photo out redraws their card
    ('/api/feed/stand', ('stand', 'posts')),
    ('/api/feed/cheer', ('celebrations', 'posts')),
    ('/api/feed/anniversary-post', ('celebrations', 'posts')),
    ('/api/feed/chats', ('chats_all',)),
    ('/api/feed/chats/ticket-status', ('chats_all', 'desk')),
    ('/api/feed/chats/assign', ('chats_all', 'desk')),
    ('/api/feed/chats/nudge', ('chats_all', 'desk')),
    ('/api/feed/chats/reopen-request', ('chats_all', 'desk')),
    ('/api/feed/dispute', ('desk', 'chats_all')),
    ('/api/feed/feedback', ('desk', 'chats_all')),
    ('/api/feed/reports', ('reports', 'desk', 'posts')),
    ('/api/desk', ('desk', 'chats_all')),
    ('/api/groups', ('groups',)),
    ('/api/groups/*/decision', ('groups', 'desk')),
    ('/api/groups/*/ticket', ('groups', 'desk')),
    ('/api/groups/*/join-request', ('groups', 'desk')),
    ('/api/groups/request', ('groups', 'desk')),
    ('/api/events', ('events',)),
    ('/api/events/*/media', ('events', 'posts')),
    ('/api/events/*/photos/uploads', ('events',)),
    ('/api/milestones', ('events',)),
    ('/api/reminders', ('events',)),
    ('/api/event-photos', ('events', 'posts')),
    ('/api/photo-uploads/*/done', ('events', 'posts')),
    ('/api/drive', ('events',)),
    ('/api/employees', ('directory',)),
    ('/api/editors', ('directory',)),
    ('/api/sync-users', ('directory',)),
    ('/api/jobs/sync-users', ('directory',)),
    ('/api/me/profile', ('directory',)),
    ('/api/admin/roles', ('directory',)),
    ('/api/onboarding', ('directory', 'desk', 'posts')),   # an approval due today publishes its welcome post
    ('/api/admin/platform', ('platform',)),
    ('/api/featured', ('featured',)),
    ('/api/suggestions', ('suggestions', 'desk')),
    ('/api/submit', ('queue',)),
    ('/api/submissions', ('queue',)),
    ('/api/publish-draft', ('issues',)),
    ('/api/send-newsletter', ('issues',)),
    ('/api/delete-published', ('issues',)),
    ('/api/integrations/assembly', ('celebrations', 'posts')),
    ('/api/integrations/calendar', ('events',)),
)

# Mutating routes that bump nothing on purpose: dev tools, pure functions of
# their input (AI drafting, rendering, uploads that only return a link), the
# newsletter builder's own draft, the per-chunk progress of a photo upload,
# and a person's own marks (bookmarks, follows, the bell's read state, saved
# drafts), which the person's own page repaints. Saved drafts still move
# their author's own `drafts` stamp, from the code that writes them, so the
# author's other devices follow.
LIVE_PRIVATE = (
    '/api/dev',
    '/api/generate-game', '/api/generate-joke', '/api/generate-spotlight',
    '/api/rewrite-content', '/api/render-email',
    '/api/upload-media', '/api/media/gif-import',
    '/api/save-game-answer', '/api/send-to-slack',
    '/api/submissions/queue-seen',
    '/api/feed/seed',
    '/api/save-draft', '/api/delete-draft', '/api/auto-build',
    '/api/admin/media/dedupe',
    '/api/media/faces-backfill',   # D84 FD-1: rectangles kept on media_index, which no page shows
    '/api/me/face-choice',         # D84 FC-1: a person's own choice; only their own first-visit stage reads it
    '/api/integrations/assembly/give',   # the gift lands on Assembly; its mirror arrives through the sync
    '/api/feed/posts/*/bookmark', '/api/feed/posts/*/follow',
    '/api/feed/notifications/read', '/api/feed/drafts',
    '/api/feed/view-prefs', '/api/feed/views',   # D78-2648 / D78-2649: a person's remembered sort and saved views
    '/api/photo-uploads/*/chunk', '/api/photo-uploads/*/status',
    '/api/photo-uploads/*/direct-failed', '/api/photo-uploads/*/cancel',
    '/api/jobs/drive-sync',   # D78-2414: the Drive sync marks events itself, only on an import
    '/api/drive/notify',      # D78-2520 (RW3-07): Google's push only moves the sync along; the pass marks events on an import
    # FEED-LIVE (D78-3116): the featured job and a hub's push mark featured themselves, only when an item went live
    '/api/jobs/featured-sync', '/api/jobs/featured-websub',
    '/api/me/achievements',   # ACH-A4: a moment seen and the tour finished are a person's own marks; the route moves their ach stamp itself
    # SEC-3: Sign out everywhere changes nothing anyone's page shows (session_cuts only; the signed-out device learns it on its next request)
    '/api/me/sign-out-everywhere', '/api/employees/sign-out-everywhere',
)


def _segs(path):
    return [s for s in (path or '').split('/') if s]


def _match(pattern, path_segs):
    p = _segs(pattern)
    if len(p) > len(path_segs):
        return False
    for a, b in zip(p, path_segs):
        if a != '*' and a != b:
            return False
    return True


def _specificity(pattern):
    p = _segs(pattern)
    return (len(p), -p.count('*'))


def classify(path):
    """The families a successful write to `path` bumps: a tuple, () for a
    route in LIVE_PRIVATE, None for a route in neither list (a defect the
    smoke suite fails on). The most specific pattern of either list wins."""
    ps = _segs(path)
    best = None
    for pattern, fams in LIVE_FAMILIES:
        if _match(pattern, ps) and (best is None or _specificity(pattern) > best[0]):
            best = (_specificity(pattern), tuple(fams))
    for pattern in LIVE_PRIVATE:
        if _match(pattern, ps) and (best is None or _specificity(pattern) >= best[0]):
            best = (_specificity(pattern), ())
    return None if best is None else best[1]


def _db():
    return _deps.get('firestore_client')


def _log(text):
    (_deps.get('safe_print') or print)(text)


def _now_iso():
    return datetime.now(timezone.utc).isoformat()


def person_key(email):
    """The id of a person's stamp document: the chat read key of the
    address (dots and the @ replaced), never the address itself."""
    rk = _deps.get('read_key')
    e = (email or '').strip().lower()
    return rk(e) if rk else e.replace('@', '_at_').replace('.', '_')


def _write_kw(db):
    # D79-04: every stamp read and write has a 2 second deadline on the real
    # client (a slow store never holds a write or a pulse); the dev store
    # answers at once and takes no deadline.
    return {} if isinstance(db, devstore.MemDB) else {'timeout': 2.0}


# --------------------------------------------------------------- the writes --

# A per-worker copy of the three global documents, refreshed at most every
# 3 seconds and at once after this worker's own bump (write-through).
_CACHE = {'at': 0.0, 'docs': None}
_CACHE_TTL = 3.0
_CACHE_LOCK = threading.Lock()
# The maintenance state, re-read only when the `platform` stamp moved.
_SETTINGS = {'platform': None, 'maintenance': {'on': False, 'until': None}}
# The per-person memo: a second pulse inside 2 seconds is answered from memory.
_MEMO = {}
_MEMO_TTL = 2.0
_MEMO_MAX = 2000
_WARNED = set()


def _write(families=(), pairs=None):
    """Write stamps as ONE batch: one document per global stamp document
    touched, one per person (pairs: {email: set(kinds)}). A batch is one
    round trip to Firestore and one save of the dev store. set(merge=True)
    with Increment creates a missing document with its counter at 1, so the
    first bump of a family or a person needs no fallback write."""
    db = _db()
    pairs = pairs or {}
    if not db or (not families and not pairs):
        return
    now = _now_iso()
    by_doc = {}
    for fam in families:
        doc = FAMILY_DOC.get(fam)
        if doc:
            by_doc.setdefault(doc, set()).add(fam)
    try:
        writes = []
        for doc, fams in sorted(by_doc.items()):
            patch = {f: _fx.Increment(1) for f in sorted(fams)}
            patch['at'] = now
            writes.append((db.collection(LIVE_COLLECTION).document(doc), patch))
        for email, kinds in sorted(pairs.items()):
            kinds = [k for k in sorted(kinds) if k in PERSONAL]
            if email and kinds:
                patch = {k: _fx.Increment(1) for k in kinds}
                patch['at'] = now
                writes.append((db.collection(LIVE_PEOPLE_COLLECTION).document(person_key(email)), patch))
        for i in range(0, len(writes), 400):   # Firestore's batch holds 500 writes
            batch = db.batch()
            for ref, patch in writes[i:i + 400]:
                batch.set(ref, patch, merge=True)
            batch.commit(**_write_kw(db))
    except Exception as e:
        _log(f'[LIVE] stamps skipped (non-fatal): {e!r}')
    if by_doc:
        with _CACHE_LOCK:
            _CACHE['docs'] = None   # this worker reads its own bump on its next pulse
        _MEMO.clear()            # and so does every person it answered a moment ago
    for email in pairs:
        _MEMO.pop((email or '').lower(), None)


def _pending():
    """The stamps this request has asked for so far (None outside a request)."""
    if not has_request_context():
        return None
    p = getattr(g, '_live_pending', None)
    if p is None:
        p = {'fams': set(), 'people': {}}
        g._live_pending = p
    return p


def mark(*families):
    """Bump global families: after this request, or at once outside one."""
    fams = [f for f in families if f in FAMILY_DOC]
    p = _pending()
    if p is None:
        _write(fams)
    else:
        p['fams'].update(fams)


def people(emails, *kinds):
    """Bump personal stamps (notif, chats, drafts, desk_mine, ach) for every
    address in `emails`: after this request in one batch, or at once
    outside one."""
    kinds = [k for k in kinds if k in PERSONAL]
    if isinstance(emails, str):
        emails = [emails]
    pairs = {}
    for e in emails or ():
        e = (e or '').strip().lower() if isinstance(e, str) else ''
        if e and kinds:
            pairs.setdefault(e, set()).update(kinds)
    if not pairs:
        return
    p = _pending()
    if p is None:
        _write((), pairs)
    else:
        for e, ks in pairs.items():
            p['people'].setdefault(e, set()).update(ks)


def bump(*families):
    """The spec's name for an immediate global bump (jobs and threads)."""
    _write([f for f in families if f in FAMILY_DOC])


def bump_people(emails, *kinds):
    """The spec's name for personal bumps; deferred inside a request."""
    people(emails, *kinds)


def will_bump(method, path, status):
    """D78-2644: the global families finish() will move for this request, read before it runs (the feed
    view's index counts its own writes' stamps with it, so they never read as another process's news)."""
    try:
        p = getattr(g, '_live_pending', None) if has_request_context() else None
        fams = set(p['fams']) if p else set()
        if method in MUTATING and (path or '').startswith('/api/') and 200 <= int(status) < 300:
            fams.update(classify(path) or ())
        return fams
    except Exception:
        return set()


def finish(method, path, status):
    """app.py's `_live_after`: write everything this request asked for, plus
    the families a successful write to its path names. Never raises."""
    try:
        p = getattr(g, '_live_pending', None) if has_request_context() else None
        fams = set(p['fams']) if p else set()
        ppl = dict(p['people']) if p else {}
        if has_request_context():
            g._live_pending = None
        if method in MUTATING and (path or '').startswith('/api/') and 200 <= int(status) < 300:
            got = classify(path)
            if got is None:
                if path not in _WARNED:
                    _WARNED.add(path)
                    _log(f'[LIVE] {method} {path} is in neither LIVE_FAMILIES nor LIVE_PRIVATE; nothing was bumped.')
            else:
                fams.update(got)
        _write(fams, ppl)
    except Exception as e:
        _log(f'[LIVE] finish skipped (non-fatal): {e!r}')


# ---------------------------------------------------------------- the pulse --

def _globals():
    """The three global documents as {family: counter}, through the cache."""
    now = time.monotonic()
    with _CACHE_LOCK:
        if _CACHE['docs'] is not None and now - _CACHE['at'] < _CACHE_TTL:
            return _CACHE['docs']
    out = {}
    db = _db()
    if db:
        refs = [db.collection(LIVE_COLLECTION).document(d) for d in sorted(GLOBAL_DOCS)]
        try:
            for snap in db.get_all(refs, **_write_kw(db)):
                d = (snap.to_dict() or {}) if snap.exists else {}
                for fam in GLOBAL_DOCS.get(snap.id, ()):
                    v = d.get(fam)
                    out[fam] = v if isinstance(v, int) and not isinstance(v, bool) else 0
        except Exception as e:
            _log(f'[LIVE] pulse read skipped (non-fatal): {e!r}')
            with _CACHE_LOCK:
                if _CACHE['docs'] is not None:
                    return _CACHE['docs']
    for fam in FAMILY_DOC:
        out.setdefault(fam, 0)
    with _CACHE_LOCK:
        _CACHE['docs'] = out
        _CACHE['at'] = time.monotonic()
    return out


def _maintenance(platform_stamp):
    """{on, until} from platform_settings/main, re-read only when the
    `platform` stamp moved since the last read on this worker."""
    if _SETTINGS['platform'] != platform_stamp:
        try:
            st = (_deps.get('platform_settings') or (lambda: {}))() or {}
            m = st.get('maintenance') if isinstance(st.get('maintenance'), dict) else {}
            _SETTINGS['maintenance'] = {'on': bool(m.get('on')), 'until': m.get('until') or None}
            _SETTINGS['platform'] = platform_stamp
        except Exception as e:
            _log(f'[LIVE] maintenance read skipped (non-fatal): {e!r}')
    return dict(_SETTINGS['maintenance'])


def schedule(emails, when, tid):
    """D78-2381: a chat message scheduled for `when` (the thread's own
    local time, as chat_send stores it) is listed on the stamp document of
    everyone in its conversation. A scheduled message used to be delivered
    only by a participant's read of the thread list, which the live page now
    makes only when a stamp moved, so it could wait for hours; now the first
    pulse of anyone in the conversation after its moment delivers it, at the
    cost of no extra read (the pulse reads that document anyway)."""
    db = _db()
    item = '%s|%s' % (when, tid)
    pairs = sorted(set((e or '').strip().lower() for e in emails or () if isinstance(e, str) and e.strip()))
    if not db or not when or not tid or not pairs:
        return
    try:
        batch = db.batch()
        for e in pairs[:400]:
            batch.set(db.collection(LIVE_PEOPLE_COLLECTION).document(person_key(e)),
                      {'sched': _fx.ArrayUnion([item])}, merge=True)
        batch.commit(**_write_kw(db))
    except Exception as e:
        _log(f'[LIVE] scheduled delivery note skipped (non-fatal): {e!r}')


def _flush():
    """Write the stamps this request has asked for so far, now (the pulse
    answers with the caller's own stamp after a delivery it made)."""
    p = getattr(g, '_live_pending', None) if has_request_context() else None
    if p:
        g._live_pending = None
        _write(set(p['fams']), dict(p['people']))


def _mine(email):
    out = {k: 0 for k in PERSONAL}
    db = _db()
    if not db or not email:
        return out
    try:
        ref = db.collection(LIVE_PEOPLE_COLLECTION).document(person_key(email))
        snap = ref.get(**_write_kw(db))
        d = (snap.to_dict() or {}) if snap.exists else {}
        due = _due(d.get('sched'))
        if due:
            # D78-2381: deliver what has come due, take it off the list, and
            # read the document again so the answer carries the moved stamp.
            deliver = _deps.get('deliver_due_chat')
            for item in due:
                try:
                    if deliver:
                        deliver(item.split('|', 1)[1])
                except Exception as e:
                    _log(f'[LIVE] scheduled delivery skipped (non-fatal): {e!r}')
            ref.update({'sched': _fx.ArrayRemove(due)})
            _flush()
            snap = ref.get(**_write_kw(db))
            d = (snap.to_dict() or {}) if snap.exists else {}
        for k in PERSONAL:
            v = d.get(k)
            out[k] = v if isinstance(v, int) and not isinstance(v, bool) else 0
    except Exception as e:
        _log(f'[LIVE] personal pulse read skipped (non-fatal): {e!r}')
    return out


def _due(items):
    """The listed scheduled deliveries whose moment has come."""
    if not isinstance(items, list) or not items:
        return []
    now = (_deps.get('now_iso') or _now_iso)()
    out = []
    for x in items:
        if isinstance(x, str) and '|' in x:
            when = x.split('|', 1)[0]
            if when and when <= now[:len(when)]:
                out.append(x)
    return out


@live_bp.route('/api/live/pulse', methods=['GET'])
def pulse():
    """One question per beat: did anything this person can see change?"""
    user = _deps['get_current_user']() or {}
    email = (user.get('email') or '').strip().lower()
    if not email:
        return jsonify({'success': False, 'error': 'Sign in to continue.'}), 401
    if not _db():
        return jsonify({'success': False, 'error': 'BriteSide cannot reach its storage right now. Try again in a moment.'}), 503
    now = time.monotonic()
    memo = _MEMO.get(email)
    if memo and now - memo[0] < _MEMO_TTL:
        return jsonify(memo[1])
    editor = bool(_deps['is_editor'](user))
    try:
        admin = editor or bool(_deps['is_platform_admin'](user))
    except Exception:
        admin = editor
    # D78-2382: what falls due with the clock (the day's seed, scheduled and
    # welcome posts, desk reminders) goes off on the beat, throttled per
    # process by its owner, and its stamps are written before they are read.
    try:
        (_deps.get('due_work') or (lambda: None))()
    except Exception as e:
        _log(f'[LIVE] due work skipped (non-fatal): {e!r}')
    _flush()
    glob = _globals()
    t = {}
    for fam, v in glob.items():
        if fam in EDITOR_ONLY and not editor:
            continue
        if fam in ADMIN_ONLY and not admin:
            continue
        t[fam] = v
    body = {
        'success': True,
        'at': _now_iso(),
        'build': (_deps.get('app_build') or (lambda: ''))(),
        'maintenance': _maintenance(glob.get('platform', 0)),
        't': t,
        'u': _mine(email),
    }
    if len(_MEMO) >= _MEMO_MAX:
        _MEMO.clear()
    _MEMO[email] = (now, body)
    return jsonify(body)
