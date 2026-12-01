"""Event photo folders on Google Drive (D79-13): the Drive client, the folder
tree, upload sessions, verification and the two-way sync.

Every event occurrence has its own folder on BriteSide's shared drive:

    <shared drive>/Events/<Series title>/<YYYY-MM-DD>

People add photos from the occurrence's page. The server opens a resumable
upload session with the uploader's name fixed in the file's metadata; the
bytes travel from the person's device straight to Drive (or, where Google
refuses a browser's PUT at this address, through the relay, which forwards
each chunk and keeps nothing). Only BriteSide and its true admins hold a Drive
role, so ownership (only the uploader deletes, only admins take down) is
enforced here, in the app. Drive and the app stay in step both ways: every
app action writes Drive first, and Drive's change feed brings every change an
admin makes in Drive back into the app.

Collections:
  event_photos/{driveFileId}   one row per photo or video (status live |
                               removed | gone | rejected | outside)
  event_photo_uploads/{id}     one row per upload session (open | done |
                               cancelled | expired | rejected); the session
                               URI leaves the row when it stops being open
  drive_folders/{folderId}     every folder the app knows (events | series |
                               occurrence | sub | probe), so a file's event is
                               found by walking parents without a Drive call
  drive_series/{series key}    {folder_id, title}
  drive_state/main             the connection, the change-feed token, the
                               sync lease, the upload mode, the last check

Every Google call has a timeout (10 s; 60 s for upload traffic) and never
raises: failures come back as an error string the caller turns into words a
person reads, with the technical reason printed to the server log.
"""
import calendar
import hashlib
import json
import os
import re
import secrets
import threading
import time
import uuid
from collections import OrderedDict
from datetime import date, datetime, timedelta, timezone

import requests as http_requests

try:
    from zoneinfo import ZoneInfo
    _CHICAGO = ZoneInfo('America/Chicago')
except Exception:  # pragma: no cover - tzdata is in requirements.txt
    _CHICAGO = timezone(timedelta(hours=-6))

from backend import devstore

try:
    from google.cloud import firestore as _firestore
    from google.api_core import exceptions as _gexc
except Exception:  # pragma: no cover
    _firestore = None
    _gexc = None

_fx = _firestore if _firestore is not None else devstore
_ALREADY_EXISTS = tuple(x for x in (getattr(_gexc, 'AlreadyExists', None), getattr(_gexc, 'Conflict', None),
                                    devstore.AlreadyExists) if x)

API = 'https://www.googleapis.com/drive/v3'
UPLOAD_API = 'https://www.googleapis.com/upload/drive/v3'
SCOPE = 'https://www.googleapis.com/auth/drive'
TIMEOUT = 10
UPLOAD_TIMEOUT = 60
CHUNK_BYTES = 8 * 1024 * 1024                  # a multiple of 256 KiB, under Cloud Run's 32 MiB request cap
PHOTO_MAX = 50 * 1024 * 1024
VIDEO_MAX = 1024 * 1024 * 1024
PICK_MAX = 200
SYNC_EVERY = 15                                 # seconds between change-feed passes
LEASE_SECONDS = 60
SESSION_DAYS = 7                                # Google keeps a resumable session for one week
UNDO_SECONDS = 10
DIRECT_FAIL_LIMIT = 3                           # browser PUTs refused within an hour before the relay takes over
BACKFILL_DAYS = 90
FOLDER_MIME = 'application/vnd.google-apps.folder'

PHOTOS = 'event_photos'
UPLOADS = 'event_photo_uploads'
FOLDERS = 'drive_folders'
SERIES = 'drive_series'
STATE = 'drive_state'
EVENTS = 'events'

FILE_FIELDS = ('id,name,mimeType,parents,trashed,explicitlyTrashed,size,md5Checksum,description,appProperties,'
               'properties,createdTime,modifiedTime,lastModifyingUser(displayName,emailAddress),hasThumbnail,'
               'thumbnailVersion,thumbnailLink,webViewLink,version,imageMediaMetadata(width,height,time),'
               'videoMediaMetadata(width,height,durationMillis)')
CHANGE_FIELDS = 'nextPageToken,newStartPageToken,changes(fileId,removed,time,file(%s))' % FILE_FIELDS

# People-language sentences (D44-43: no plumbing ever reaches a person).
DRIVE_DOWN = "Photos can't be added right now because Google Drive isn't answering. Try again in a few minutes."
CHANGE_DOWN = "Photos can't be changed right now because Google Drive isn't answering. Try again in a few minutes."
NOT_MEDIA = "That file isn't a photo or a video, so it wasn't added."
NOT_WHOLE = "That file didn't arrive whole, so it wasn't added."
PHOTO_TOO_BIG = "That photo is over 50 MB, so it wasn't added."
VIDEO_TOO_BIG = "That video is over 1 GB, so it wasn't added."
DUPLICATE = 'You already added this one.'
EVENTS_FOLDER_WORDS = ('Photos from BriteCo events, gathered through BriteSide. People add them from each '
                       "event's page in BriteSide. Please manage them there so everyone's photos stay in step.")

_deps = {}   # firestore_client, now_iso, safe_print, notify, detect_mime, photo_types

_INSTANCE = uuid.uuid4().hex[:12]
_LOCK = threading.RLock()                       # guards the per-key locks below
_KEY_LOCKS = {}
_LEASE_LOCK = threading.Lock()
_TOKEN = {'value': None, 'exp': 0.0}
_TOKEN_LOCK = threading.Lock()
_SYNC_MEMO = {'at': 0.0}
_REV_CACHE = {}                                 # event id -> (monotonic time, event doc)
REV_CACHE_SECONDS = 5

# Thumbnails and view-size images, per instance (spec 4.7.5): 64 MB, least recently used out.
_THUMBS = OrderedDict()
_THUMB_BYTES = {'n': 0}
THUMB_CACHE_MAX = 64 * 1024 * 1024


# ---------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------
def _db():
    return _deps.get('firestore_client')


def _log(text):
    try:
        (_deps.get('safe_print') or print)(text)
    except Exception:
        pass


def _now_iso():
    f = _deps.get('now_iso')
    return f() if f else datetime.now(_CHICAGO).isoformat()


def _parse(value):
    """An ISO or RFC 3339 time (Drive's '...Z' included) as an aware datetime, or None."""
    if not value or not isinstance(value, str):
        return None
    v = value.strip().replace('Z', '+00:00')
    m = re.match(r'^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(\.\d+)?(.*)$', v)
    if m:
        frac = (m.group(2) or '')[:7].ljust(7, '0') if m.group(2) else ''
        v = m.group(1) + frac + m.group(3)
    try:
        dt = datetime.fromisoformat(v)
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=_CHICAGO)


def _epoch(value):
    dt = _parse(value)
    return dt.timestamp() if dt else 0.0


def _key_lock(key):
    with _LOCK:
        lk = _KEY_LOCKS.get(key)
        if lk is None:
            lk = _KEY_LOCKS[key] = threading.Lock()
        return lk


def _real_env(name):
    """An environment value, or '' for the .env.example placeholder shape (D30-R1)."""
    v = (os.environ.get(name) or '').strip()
    return v if v and '...' not in v else ''


def drive_id():
    return _real_env('BRITESIDE_DRIVE_ID')


def connected():
    """True when this deployment has a shared drive to keep photos in."""
    return bool(drive_id())


def folder_url(fid):
    return 'https://drive.google.com/drive/folders/%s' % fid if fid else ''


def file_url(fid):
    return 'https://drive.google.com/file/d/%s/view' % fid if fid else ''


def _day_words(d):
    """'Thursday, September 10, 2026' (portable: no %-d, which Windows lacks)."""
    return '%s, %s %d, %d' % (d.strftime('%A'), d.strftime('%B'), d.day, d.year)


def _month_day_words(d):
    return '%s, %s %d' % (d.strftime('%A'), d.strftime('%B'), d.day)


def _when_words(value=None):
    """'Thursday, September 10, 2026 at 4:12 PM CT' on Chicago's clock."""
    dt = _parse(value) if value else datetime.now(_CHICAGO)
    dt = (dt or datetime.now(_CHICAGO)).astimezone(_CHICAGO)
    h = dt.hour % 12 or 12
    return '%s at %d:%02d %s CT' % (_day_words(dt), h, dt.minute, 'AM' if dt.hour < 12 else 'PM')


def _start_day(ev):
    try:
        s = str(ev.get('start') or '')[:10]
        return date(int(s[0:4]), int(s[5:7]), int(s[8:10]))
    except (TypeError, ValueError):
        return None


def _today():
    return (_parse(_now_iso()) or datetime.now(_CHICAGO)).astimezone(_CHICAGO).date()


def _q(value):
    """A value quoted for Drive's query language."""
    return "'" + str(value).replace('\\', '\\\\').replace("'", "\\'") + "'"


# The series rule, the same stripping the Events page applies (index.html
# _seriesNorm and renderEvents' seriesKey): years, months, quarters, halves,
# seasons and ordinals leave the name, so "All Hands September 2026" and "All
# Hands December 2026" share the series "all hands".
_YEAR = re.compile(r'\b(19|20)\d{2}\b', re.A)
_MONTHS = re.compile(r'\b(january|february|march|april|may|june|july|august|september|october|november|december|'
                     r'jan|feb|mar|apr|jun|jul|aug|sep|sept|oct|nov|dec)\b', re.A)
_SEASONS = re.compile(r'\b(q[1-4]|h[12]|spring|summer|fall|autumn|winter|first|second|third|fourth)\b', re.A)


def series_key_for(name):
    k = (name or '').lower()
    k = _MONTHS.sub('', _YEAR.sub('', k))
    k = _SEASONS.sub('', k)
    k = re.sub(r'[^a-z0-9]+', ' ', k).strip()
    if not k:
        # A name made only of dates keeps its own words as its series.
        k = re.sub(r'[^a-z0-9]+', ' ', (name or '').lower()).strip() or 'event'
    return k[:100]


def series_title(key):
    return re.sub(r'\b[a-z]', lambda m: m.group(0).upper(), key or '', flags=re.A)


# ---------------------------------------------------------------------------
# Google: credentials and one never-raising request helper
# ---------------------------------------------------------------------------
def _token():
    """(access token, error). The service-account JSON when one is set (inline
    or a path), otherwise the runtime's own identity (Application Default
    Credentials: on Cloud Run, the service's service account, so no key file
    is kept). Cached until five minutes before it expires."""
    with _TOKEN_LOCK:
        if _TOKEN['value'] and time.time() < _TOKEN['exp'] - 300:
            return _TOKEN['value'], None
        try:
            from google.auth.transport.requests import Request
        except ImportError:
            return None, 'google-auth is not installed on this server'
        try:
            raw = _real_env('GOOGLE_SERVICE_ACCOUNT_JSON')
            if raw:
                from google.oauth2 import service_account
                info = json.loads(raw) if raw.startswith('{') else json.load(open(raw))
                creds = service_account.Credentials.from_service_account_info(info, scopes=[SCOPE])
            else:
                # D78-2079's rule reaches Drive too: a dev server never picks up
                # the machine's own Google sign-in (gcloud's saved login) by
                # accident; the runtime identity is used in dev mode only when
                # BRITESIDE_DEV_USE_CLOUD names 'drive'. Production is unchanged.
                allowed = _deps.get('cloud_allowed')
                if allowed and not allowed('drive'):
                    return None, "the runtime's own Google identity is off in dev mode (set BRITESIDE_DEV_USE_CLOUD=drive to use it)"
                import google.auth
                creds, _project = google.auth.default(scopes=[SCOPE])
            creds.refresh(Request())
            exp = getattr(creds, 'expiry', None)
            _TOKEN['value'] = creds.token
            _TOKEN['exp'] = calendar.timegm(exp.timetuple()) if exp else time.time() + 3000
            return creds.token, None
        except Exception as e:
            return None, '%s: %s' % (type(e).__name__, e)


def _call(method, url, params=None, body=None, data=None, headers=None, timeout=TIMEOUT, auth=True, stream=False):
    """One HTTP call to Google. Returns (response or None, error or None)."""
    h = dict(headers or {})
    if auth:
        tok, err = _token()
        if not tok:
            return None, 'no Google credentials: %s' % err
        h['Authorization'] = 'Bearer ' + tok
    try:
        r = http_requests.request(method, url, params=params, json=body if data is None else None, data=data,
                                  headers=h, timeout=timeout, stream=stream, allow_redirects=False)
        return r, None
    except Exception as e:
        return None, '%s: %s' % (type(e).__name__, e)


def _api(method, path, params=None, body=None, timeout=TIMEOUT):
    """A Drive v3 call. Returns (status, json or {}, error)."""
    p = {'supportsAllDrives': 'true'}
    p.update(params or {})
    r, err = _call(method, API + path, params=p, body=body, timeout=timeout)
    if r is None:
        return 0, {}, err
    try:
        js = r.json() if r.content else {}
    except ValueError:
        js = {}
    if r.status_code >= 400:
        msg = ((js.get('error') or {}).get('message') if isinstance(js.get('error'), dict) else '') or r.text[:200]
        return r.status_code, js, 'Drive answered %d: %s' % (r.status_code, msg)
    return r.status_code, js, None


def _list(q, fields='files(%s)' % FILE_FIELDS, page_size=100):
    """files.list across the shared drive; (files, error)."""
    out, token = [], None
    for _ in range(20):
        params = {'q': q, 'corpora': 'drive', 'driveId': drive_id(), 'includeItemsFromAllDrives': 'true',
                  'fields': 'nextPageToken,' + fields, 'pageSize': str(page_size)}
        if token:
            params['pageToken'] = token
        st, js, err = _api('GET', '/files', params)
        if err:
            return out, err
        out.extend(js.get('files') or [])
        token = js.get('nextPageToken')
        if not token:
            break
    return out, None


def get_file(fid):
    st, js, err = _api('GET', '/files/' + fid, {'fields': FILE_FIELDS})
    return (js if not err else None), err


def update_file(fid, body, add_parents=None, remove_parents=None):
    params = {'fields': FILE_FIELDS}
    if add_parents:
        params['addParents'] = add_parents
    if remove_parents:
        params['removeParents'] = remove_parents
    st, js, err = _api('PATCH', '/files/' + fid, params, body)
    return (js if not err else None), err


# ---------------------------------------------------------------------------
# state
# ---------------------------------------------------------------------------
def _state():
    try:
        snap = _db().collection(STATE).document('main').get()
        return (snap.to_dict() or {}) if snap.exists else {}
    except Exception as e:
        _log('[DRIVE] reading the Drive state failed: %r' % e)
        return {}


def _state_set(patch):
    try:
        _db().collection(STATE).document('main').set(patch, merge=True)
    except Exception as e:
        _log('[DRIVE] saving the Drive state failed: %r' % e)


def _folder_doc(fid):
    if not fid:
        return None
    try:
        snap = _db().collection(FOLDERS).document(fid).get()
        return (snap.to_dict() or {}) if snap.exists else None
    except Exception:
        return None


def _save_folder(fid, doc):
    try:
        _db().collection(FOLDERS).document(fid).set(doc, merge=True)
    except Exception as e:
        _log('[DRIVE] saving folder %s failed: %r' % (fid, e))


def _event(eid):
    if not eid or str(eid).startswith('ms-'):
        return None
    try:
        snap = _db().collection(EVENTS).document(eid).get()
        if not snap.exists:
            return None
        d = snap.to_dict() or {}
        d['id'] = snap.id
        return d
    except Exception:
        return None


def _event_set(eid, patch):
    """Update an event that exists (never a stub for one that does not)."""
    try:
        _db().collection(EVENTS).document(eid).update(patch)
    except Exception as e:
        _log('[DRIVE] saving event %s failed: %r' % (eid, e))
    _REV_CACHE.pop(eid, None)


def note_problem(text):
    """Remember a Drive failure for the admin desk (and the log). A streak of
    failures starts at `error_since` and ends at the next success."""
    _log('[DRIVE] ' + text)
    now = _now_iso()
    st = _state()
    patch = {'last_error': text[:500], 'last_error_at': now}
    if _epoch(st.get('error_since')) <= _epoch(st.get('last_ok_at')):
        patch['error_since'] = now
    _state_set(patch)


def _note_ok(**extra):
    patch = {'last_ok_at': _now_iso()}
    patch.update(extra)
    _state_set(patch)


# ---------------------------------------------------------------------------
# folders
# ---------------------------------------------------------------------------
def _create_folder(name, parent, app_props, description):
    st, js, err = _api('POST', '/files', {'fields': FILE_FIELDS},
                       {'name': name, 'mimeType': FOLDER_MIME, 'parents': [parent],
                        'appProperties': app_props, 'description': description})
    return (js if not err else None), err


def ensure_events_root():
    """The Events folder at the shared drive's top; (folder id, error)."""
    did = drive_id()
    if not did:
        return None, 'not connected'
    with _key_lock('root'):
        st = _state()
        fid = st.get('events_folder_id')
        fd = _folder_doc(fid)
        if fid and fd and not fd.get('trashed'):
            return fid, None
        found, err = _list("%s in parents and appProperties has { key='bs_kind' and value='events' } and trashed = false" % _q(did))
        if err:
            return None, err
        if found:
            f = found[0]
        else:
            f, err = _create_folder('Events', did, {'bs_kind': 'events'}, EVENTS_FOLDER_WORDS)
            if err:
                return None, err
        _save_folder(f['id'], {'kind': 'events', 'event_id': '', 'series_key': '', 'parent_id': did,
                               'name': f.get('name') or 'Events', 'trashed': False, 'created_by_app': not found})
        _state_set({'events_folder_id': f['id']})
        return f['id'], None


def _probe_folder(root):
    with _key_lock('probe'):
        st = _state()
        fid = st.get('probe_folder_id')
        fd = _folder_doc(fid)
        if fid and fd and not fd.get('trashed'):
            return fid, None
        found, err = _list("%s in parents and appProperties has { key='bs_kind' and value='probe' } and trashed = false" % _q(root))
        if err:
            return None, err
        f = found[0] if found else None
        if not f:
            f, err = _create_folder('.briteside-check', root, {'bs_kind': 'probe'},
                                    "BriteSide's connection check sends a small test file here and moves it to the trash at once.")
            if err:
                return None, err
        _save_folder(f['id'], {'kind': 'probe', 'event_id': '', 'series_key': '', 'parent_id': root,
                               'name': '.briteside-check', 'trashed': False, 'created_by_app': True})
        _state_set({'probe_folder_id': f['id']})
        return f['id'], None


def ensure_series_folder(key, title):
    """The folder for a series (one per series key); (folder id, error)."""
    root, err = ensure_events_root()
    if err:
        return None, err
    with _key_lock('series:' + key):
        try:
            snap = _db().collection(SERIES).document(key).get()
            cur = (snap.to_dict() or {}) if snap.exists else {}
        except Exception:
            cur = {}
        fid = cur.get('folder_id')
        fd = _folder_doc(fid)
        if fid and fd and not fd.get('trashed'):
            return fid, None
        found, err = _list("%s in parents and appProperties has { key='bs_series' and value=%s } and trashed = false"
                           % (_q(root), _q(key)))
        if err:
            return None, err
        f = found[0] if found else None
        if not f:
            f, err = _create_folder(title or series_title(key), root, {'bs_kind': 'series', 'bs_series': key},
                                    'Photos from every %s, gathered through BriteSide.' % (title or series_title(key)))
            if err:
                return None, err
        _save_folder(f['id'], {'kind': 'series', 'event_id': '', 'series_key': key, 'parent_id': root,
                               'name': f.get('name') or title, 'trashed': False, 'created_by_app': not found})
        try:
            _db().collection(SERIES).document(key).set({'folder_id': f['id'], 'title': title or series_title(key)})
        except Exception as e:
            _log('[DRIVE] saving series %s failed: %r' % (key, e))
        return f['id'], None


def _occurrence_words(ev, cancelled=False):
    d = _start_day(ev)
    words = 'Photos from %s%s. Added by people through BriteSide.' % (
        ev.get('name') or 'this event', (' (%s)' % _day_words(d)) if d else '')
    return words + (' This event was cancelled.' if cancelled else '')


def _occurrence_name(ev, series_fid, own_fid=None):
    d = _start_day(ev)
    base = d.isoformat() if d else (ev.get('id') or 'event')
    taken, _err = _list("%s in parents and mimeType = %s and trashed = false" % (_q(series_fid), _q(FOLDER_MIME)),
                        fields='files(id,name)')
    names = set(f.get('name') for f in taken if f.get('id') != own_fid)
    name, n = base, 2
    while name in names:
        name = '%s (%d)' % (base, n)
        n += 1
    return name


def live_folder_for(eid):
    """The event's live occurrence folder id from the app's own records, or None."""
    try:
        for snap in _db().collection(FOLDERS).where('event_id', '==', eid).stream():
            d = snap.to_dict() or {}
            if d.get('kind') == 'occurrence' and not d.get('trashed'):
                return snap.id
    except Exception:
        return None
    return None


def _forget_missing_parents(series, key):
    """D78-2384: the series and Events folders the app has on record for a
    series, checked against Drive; any Drive no longer holds (404) is marked
    gone so the next ensure makes it again. True when one was forgotten."""
    cands = [series, _state().get('events_folder_id')]
    try:
        snap = _db().collection(SERIES).document(key).get()
        cands.append(((snap.to_dict() or {}) if snap.exists else {}).get('folder_id'))
    except Exception:
        pass
    forgot = False
    for fid in dict.fromkeys(c for c in cands if c):
        _f, err = get_file(fid)
        if err and 'Drive answered 404' in err:
            _save_folder(fid, {'trashed': True, 'gone': True})
            forgot = True
    return forgot


def ensure_occurrence_folder(ev, force_new=False):
    """The occurrence's folder, made on first need; (folder id, error).
    Milestones get none (they are greeted by posts, not photographed).
    A Drive failure never blocks anything: the event reads 'waiting' and the
    sync job tries again."""
    if not ev or ev.get('milestone') or str(ev.get('id') or '').startswith('ms-'):
        return None, 'milestone'
    if not connected():
        return None, 'not connected'
    eid = ev['id']
    with _key_lock('occ:' + eid):
        if not force_new:
            fid = ev.get('drive_folder_id')
            fd = _folder_doc(fid)
            if fid and fd and not fd.get('trashed'):
                return fid, None
            fid = live_folder_for(eid)
            if fid:
                _event_set(eid, {'drive_folder_id': fid, 'drive_folder_state': 'ready'})
                return fid, None
        key = series_key_for(ev.get('name'))
        for attempt in (1, 2):
            series, err = ensure_series_folder(key, series_title(key))
            f = None
            if not err and not force_new:
                found, err = _list("%s in parents and appProperties has { key='bs_ev' and value=%s } and trashed = false"
                                   % (_q(series), _q(eid)))
                f = found[0] if (found and not err) else None
            if not err and not f:
                f, err = _create_folder(_occurrence_name(ev, series), series, {'bs_kind': 'occurrence', 'bs_ev': eid},
                                        _occurrence_words(ev, (ev.get('status') or 'active') != 'active'))
            # D78-2384: a series or Events folder deleted for good in Drive
            # before the change feed told the app (the feed starts at the
            # first sync pass, so a deletion before it is never heard) left
            # the app's record pointing at nothing, and every retry of the
            # occurrence folder failed on it for ever. When Drive answers
            # 404, the recorded parents are asked once; the ones Drive no
            # longer holds are forgotten and the folder is made afresh.
            if (err or not f) and attempt == 1 and 'Drive answered 404' in str(err or '') \
                    and _forget_missing_parents(series, key):
                continue
            break
        if err or not f:
            note_problem('Making the photo folder for %s failed: %s' % (eid, err))
            _event_set(eid, {'drive_folder_state': 'waiting', 'series_key': key})
            return None, err or 'no folder'
        _save_folder(f['id'], {'kind': 'occurrence', 'event_id': eid, 'series_key': key, 'parent_id': series,
                               'name': f.get('name') or '', 'trashed': False, 'created_by_app': True})
        _event_set(eid, {'drive_folder_id': f['id'], 'drive_folder_state': 'ready', 'series_key': key})
        return f['id'], None


def _trash_series_if_empty(series_fid):
    fd = _folder_doc(series_fid)
    if not fd or fd.get('kind') != 'series' or not fd.get('created_by_app') or fd.get('trashed'):
        return
    kids, err = _list('%s in parents and trashed = false' % _q(series_fid), fields='files(id)', page_size=1)
    if err or kids:
        return
    f, err = update_file(series_fid, {'trashed': True})
    if not err:
        _save_folder(series_fid, {'trashed': True})
        try:
            _db().collection(SERIES).document(fd.get('series_key') or '').delete()
        except Exception:
            pass


def move_occurrence(ev):
    """The event was renamed into another series: its folder moves under the
    new series folder (made if needed), and an app-made series folder left
    empty goes to Drive's trash. Best-effort; (ok, error)."""
    if not connected() or not ev or not ev.get('id'):
        return False, 'not connected'
    fid = ev.get('drive_folder_id') or live_folder_for(ev['id'])
    fd = _folder_doc(fid)
    if not fid or not fd:
        return False, 'no folder yet'
    key = series_key_for(ev.get('name'))
    if fd.get('series_key') == key:
        return True, None
    old = fd.get('parent_id')
    # D78-2412 (RW2-05): the D78-2384 retry, for a move. A series or Events
    # folder deleted for good in Drive before the change feed told the app
    # left the app's record pointing at nothing, so the move failed on
    # Drive's 404 and the folder stayed under the old gathering until a
    # later rename. On that 404 the recorded parents are asked once, the
    # ones Drive no longer holds are forgotten, and the series folder is
    # made afresh before the one retry of the move.
    for attempt in (1, 2):
        series, err = ensure_series_folder(key, series_title(key))
        f = None
        if not err:
            f, err = update_file(fid, {'description': _occurrence_words(ev, (ev.get('status') or 'active') != 'active')},
                                 add_parents=series, remove_parents=old)
        if err and attempt == 1 and 'Drive answered 404' in str(err) and _forget_missing_parents(series, key):
            continue
        break
    if err:
        note_problem('Moving the photo folder of %s failed: %s' % (ev['id'], err))
        return False, err
    _save_folder(fid, {'parent_id': series, 'series_key': key})
    _event_set(ev['id'], {'series_key': key})
    try:
        for snap in _db().collection(PHOTOS).where('event_id', '==', ev['id']).stream():
            _db().collection(PHOTOS).document(snap.id).set({'series_key': key}, merge=True)
    except Exception:
        pass
    if old:
        _trash_series_if_empty(old)
    return True, None


def rename_occurrence(ev):
    """The event's date changed: its folder takes the new date as its name."""
    if not connected() or not ev or not ev.get('id'):
        return False, 'not connected'
    fid = ev.get('drive_folder_id') or live_folder_for(ev['id'])
    fd = _folder_doc(fid)
    if not fid or not fd:
        return False, 'no folder yet'
    name = _occurrence_name(ev, fd.get('parent_id'), own_fid=fid)
    f, err = update_file(fid, {'name': name, 'description': _occurrence_words(ev, (ev.get('status') or 'active') != 'active')})
    if err:
        note_problem('Renaming the photo folder of %s failed: %s' % (ev['id'], err))
        return False, err
    _save_folder(fid, {'name': name})
    return True, None


def note_cancelled(ev):
    """A cancelled event keeps its folder; its description says so."""
    if not connected() or not ev or not ev.get('id'):
        return False, 'not connected'
    fid = ev.get('drive_folder_id') or live_folder_for(ev['id'])
    if not fid:
        return False, 'no folder yet'
    f, err = update_file(fid, {'description': _occurrence_words(ev, True)})
    if err:
        note_problem('Marking the photo folder of %s cancelled failed: %s' % (ev['id'], err))
    return not err, err


# ---------------------------------------------------------------------------
# upload sessions
# ---------------------------------------------------------------------------
def added_words(name, email, when=None):
    """The human line in Drive's details pane: who really added the file."""
    who = ('%s (%s)' % (name, email)) if name and email and name != email else (name or email or 'someone')
    return 'Added through BriteSide by %s on %s.' % (who, _when_words(when))


def added_in_drive_words(name, when=None):
    return 'Added in Drive by %s on %s.' % (name or 'someone', _when_words(when))


def open_session(folder_id, meta, mime, size, origin):
    """Open a resumable session whose metadata (name, folder, uploader) the
    server fixes. The session URI lets its holder send bytes for this one
    file and nothing else. The browser's own Origin is sent, so Google's
    upload front end answers that origin's PUTs (spec 4.3). (uri, error)."""
    body = dict(meta, parents=[folder_id], mimeType=mime)
    headers = {'Content-Type': 'application/json; charset=UTF-8', 'X-Upload-Content-Type': mime,
               'X-Upload-Content-Length': str(int(size))}
    if origin:
        headers['Origin'] = origin
    r, err = _call('POST', UPLOAD_API + '/files', params={'uploadType': 'resumable', 'supportsAllDrives': 'true',
                                                          'fields': FILE_FIELDS},
                   body=body, headers=headers, timeout=UPLOAD_TIMEOUT)
    if r is None:
        return None, err
    loc = r.headers.get('Location')
    if r.status_code != 200 or not loc:
        return None, 'Drive answered %d opening an upload: %s' % (r.status_code, r.text[:200])
    return loc, None


def _session_answer(r, err):
    """{'state': done|partial|expired|error, ...}; a failure's technical reason
    rides under 'why' (never 'error': that key is for the words a person reads)."""
    if r is None:
        return {'state': 'error', 'why': err}
    if r.status_code in (200, 201):
        try:
            return {'state': 'done', 'file': r.json()}
        except ValueError:
            return {'state': 'error', 'why': 'Drive finished the upload without saying which file it made'}
    if r.status_code == 308:
        m = re.match(r'bytes=0-(\d+)', r.headers.get('Range') or '')
        return {'state': 'partial', 'received': (int(m.group(1)) + 1) if m else 0}
    if r.status_code in (404, 410):
        return {'state': 'expired'}
    return {'state': 'error', 'why': 'Drive answered %d: %s' % (r.status_code, r.text[:200])}


def session_status(uri, size):
    """How far a session got: {'state': partial|done|expired|error, ...}."""
    r, err = _call('PUT', uri, data=b'', headers={'Content-Range': 'bytes */%d' % int(size), 'Content-Length': '0'},
                   timeout=TIMEOUT, auth=False)
    return _session_answer(r, err)


def relay_chunk(uri, body, content_range):
    """The relay: one chunk forwarded to the session as it came, nothing kept."""
    r, err = _call('PUT', uri, data=body, headers={'Content-Range': content_range, 'Content-Length': str(len(body))},
                   timeout=UPLOAD_TIMEOUT, auth=False)
    return _session_answer(r, err)


def cancel_session(uri):
    if uri:
        _call('DELETE', uri, timeout=TIMEOUT, auth=False)


def read_head(fid, n=4096):
    """The first n bytes of a file (the magic-byte check, D78-117)."""
    r, err = _call('GET', API + '/files/' + fid, params={'alt': 'media', 'supportsAllDrives': 'true'},
                   headers={'Range': 'bytes=0-%d' % (n - 1)}, timeout=TIMEOUT)
    if r is None:
        return None, err
    if r.status_code not in (200, 206):
        return None, 'Drive answered %d reading the file' % r.status_code
    return r.content[:n], None


def media_kind(mime):
    return 'video' if (mime or '').startswith('video/') else 'photo'


def size_refusal(mime, size):
    if media_kind(mime) == 'video':
        return VIDEO_TOO_BIG if size > VIDEO_MAX else ''
    return PHOTO_TOO_BIG if size > PHOTO_MAX else ''


def trash(fid, extra=None):
    """Move a file to Drive's trash (30 days there before Drive deletes it)."""
    body = {'trashed': True}
    if extra:
        body['appProperties'] = extra
    f, err = update_file(fid, body)
    return f, err


def untrash(fid, extra=None):
    body = {'trashed': False}
    if extra:
        body['appProperties'] = extra
    return update_file(fid, body)


def _uploads_ref(uid):
    return _db().collection(UPLOADS).document(uid)


def _photo_ref(pid):
    return _db().collection(PHOTOS).document(pid)


def _history(row, what, by='', by_name='', where='app', at=None):
    h = list(row.get('history') or [])
    h.append({'at': at or _now_iso(), 'by': by or '', 'by_name': by_name or '', 'what': what, 'where': where})
    return h[-50:]


def _drop_session(uid, patch):
    patch = dict(patch)
    patch['session_uri'] = _fx.DELETE_FIELD
    try:
        _uploads_ref(uid).update(patch)
    except Exception as e:
        _log('[DRIVE] updating upload %s failed: %r' % (uid, e))


def finish_upload(uid, up, file_res=None):
    """The one path that turns a finished session into a photo, from the
    uploader's /done, the relay's last chunk, or the sync seeing the file
    first. Idempotent. Verifies the file the way the post pipeline does
    (D78-117): the bytes' own type, the declared size, the upload id Drive
    carries, and the folder. A file that fails goes to Drive's trash.
    Returns (row, refusal sentence, http status)."""
    with _key_lock('up:' + uid):
        try:
            snap = _uploads_ref(uid).get()
            up = (snap.to_dict() or {}) if snap.exists else (up or {})
        except Exception:
            up = up or {}
        if up.get('status') == 'done' and up.get('drive_file_id'):
            row = photo_row(up['drive_file_id'])
            if row:
                return row, None, 200
        if up.get('status') == 'rejected':
            return None, up.get('refusal') or NOT_MEDIA, 400
        if up.get('status') in ('cancelled', 'expired'):
            return None, 'That upload was stopped, so the photo was not added.', 409
        if file_res is None:
            st = session_status(up.get('session_uri'), up.get('size') or 0) if up.get('session_uri') else {'state': 'error'}
            if st['state'] == 'partial':
                return None, 'That photo has not finished uploading yet.', 409
            if st['state'] == 'expired':
                _drop_session(uid, {'status': 'expired'})
                return None, 'This upload waited too long. Add the photo again.', 410
            if st['state'] != 'done':
                note_problem('Checking upload %s failed: %s' % (uid, st.get('why')))
                return None, DRIVE_DOWN, 503
            file_res = st['file']
        fid = file_res.get('id')
        if not fid:
            return None, DRIVE_DOWN, 503
        existing = photo_row(fid)
        if existing:
            return existing, None, 200
        f, err = get_file(fid)
        if err or not f:
            note_problem('Reading the new file %s failed: %s' % (fid, err))
            return None, DRIVE_DOWN, 503
        ap = f.get('appProperties') or {}
        if ap.get('bs_up') != uid:
            # Never trash a file this upload did not make: a mismatch is a
            # wrong id, and the file belongs to someone else (P5).
            _log('[DRIVE] upload %s pointed at file %s, which carries upload %r' % (uid, fid, ap.get('bs_up')))
            return None, 'That file does not belong to this upload.', 400
        head, err = read_head(fid)
        if head is None:
            note_problem('Reading the start of %s failed: %s' % (fid, err))
            return None, DRIVE_DOWN, 503
        detect = _deps.get('detect_mime')
        allowed = _deps.get('photo_types') or set()
        mime = detect(head) if detect else ''
        size = int(f.get('size') or 0)
        refusal = ''
        if mime not in allowed:
            refusal = NOT_MEDIA
        elif size != int(up.get('size') or -1):
            refusal = NOT_WHOLE
        else:
            refusal = size_refusal(mime, size)
        if refusal:
            trash(fid, {'bs_rej': '1'})
            _drop_session(uid, {'status': 'rejected', 'drive_file_id': fid, 'refusal': refusal, 'updated_at': _now_iso()})
            _log('[DRIVE] upload %s refused (%s): the bytes read as %r, %d bytes against %r declared'
                 % (uid, refusal, mime, size, up.get('size')))
            return None, refusal, 400
        now = _now_iso()
        img = f.get('imageMediaMetadata') or {}
        vid = f.get('videoMediaMetadata') or {}
        row = {
            'event_id': up.get('event_id') or ap.get('bs_ev') or '', 'series_key': up.get('series_key') or '',
            'folder_id': (f.get('parents') or [''])[0], 'name': f.get('name') or up.get('name') or '',
            'mime': mime, 'kind': media_kind(mime), 'size': size,
            'width': int(img.get('width') or vid.get('width') or 0), 'height': int(img.get('height') or vid.get('height') or 0),
            'duration_ms': int(vid.get('durationMillis') or 0), 'taken_at': img.get('time') or '',
            'md5': f.get('md5Checksum') or '', 'sha256': up.get('sha256') or '',
            'uploader_email': up.get('email') or ap.get('bs_by') or '', 'uploader_name': up.get('uploader_name') or '',
            'source': 'app', 'status': 'live', 'created_at': now, 'updated_at': now,
            'drive_modified_at': f.get('modifiedTime') or '', 'thumb_version': 1,
            'has_thumb': bool(f.get('hasThumbnail')), 'drive_thumb_version': str(f.get('thumbnailVersion') or ''),
            'rev': 1, 'reactions': {}, 'comment_count': 0, 'upload_id': uid,
            'history': [{'at': now, 'by': up.get('email') or '', 'by_name': up.get('uploader_name') or '',
                         'what': 'Added through BriteSide.', 'where': 'app'}],
        }
        try:
            _photo_ref(fid).create(row)
        except _ALREADY_EXISTS:
            return photo_row(fid), None, 200
        except Exception as e:
            _log('[DRIVE] saving photo %s failed: %r' % (fid, e))
            return None, DRIVE_DOWN, 503
        _drop_session(uid, {'status': 'done', 'drive_file_id': fid, 'updated_at': now})
        bump_rev(row['event_id'])
        row['id'] = fid
        return row, None, 200


def photo_row(pid):
    try:
        snap = _photo_ref(pid).get()
        if not snap.exists:
            return None
        d = snap.to_dict() or {}
        d['id'] = snap.id
        return d
    except Exception:
        return None


# ---------------------------------------------------------------------------
# counts and the live rhythm
# ---------------------------------------------------------------------------
def _hidden_folders(eid):
    """Folder ids under a trashed occurrence folder of this event: their photos hide."""
    try:
        docs = {s.id: (s.to_dict() or {}) for s in _db().collection(FOLDERS).where('event_id', '==', eid).stream()}
    except Exception:
        return set()
    hidden = set()
    for fid in docs:
        seen, cur = set(), fid
        while cur and cur not in seen and cur in docs:
            seen.add(cur)
            if docs[cur].get('trashed'):
                hidden.add(fid)
                break
            cur = docs[cur].get('parent_id')
    return hidden


def rows_for_event(eid, statuses=('live',)):
    """The event's photo rows, newest added first, minus any whose folder is in Drive's trash."""
    try:
        rows = []
        for snap in _db().collection(PHOTOS).where('event_id', '==', eid).stream():
            d = snap.to_dict() or {}
            d['id'] = snap.id
            if d.get('status') in statuses:
                rows.append(d)
    except Exception as e:
        _log('[DRIVE] reading the photos of %s failed: %r' % (eid, e))
        return []
    hidden = _hidden_folders(eid) if rows else set()
    rows = [r for r in rows if r.get('folder_id') not in hidden]
    rows.sort(key=lambda r: (_epoch(r.get('created_at')), r['id']), reverse=True)
    return rows


_BUMPS = {'n': 0}   # D78-2414: how many gallery revisions this process has moved (sync_pass reads it)


def bump_rev(eid):
    """Anything that changes what an event's gallery shows moves its revision."""
    if not eid:
        return
    _BUMPS['n'] += 1
    n = len(rows_for_event(eid))
    try:
        ref = _db().collection(EVENTS).document(eid)
        if ref.get().exists:
            ref.update({'photos_rev': _fx.Increment(1), 'photos_count': n})
    except Exception as e:
        _log('[DRIVE] moving the photo revision of %s failed: %r' % (eid, e))
    _REV_CACHE.pop(eid, None)


def rev_doc(eid):
    """The event doc for the 15 s poll: one read, shared by this instance for 5 s."""
    hit = _REV_CACHE.get(eid)
    if hit and time.monotonic() - hit[0] < REV_CACHE_SECONDS:
        return hit[1]
    try:
        snap = _db().collection(EVENTS).document(eid).get()
        d = (snap.to_dict() or {}) if snap.exists else None
    except Exception:
        return None
    if d is not None:
        d['id'] = eid
        _REV_CACHE[eid] = (time.monotonic(), d)
    return d


def adding_state(ev):
    """('' when photos can be added, else 'milestone' | 'cancelled' |
    'not_started' | 'not_connected')."""
    if not ev or ev.get('milestone') or str(ev.get('id') or '').startswith('ms-'):
        return 'milestone'
    if (ev.get('status') or 'active') != 'active':
        return 'cancelled'
    d = _start_day(ev)
    if d and _today() < d:
        return 'not_started'
    if not connected():
        return 'not_connected'
    return ''


def not_open_words(ev, state):
    if state == 'milestone':
        return 'A milestone keeps its photos in the posts that greet it.'
    if state == 'cancelled':
        return 'This event was cancelled, so no new photos can be added. The photos already here stay.'
    if state == 'not_started':
        d = _start_day(ev)
        return ('Photos from this event gather here. Adding them opens on %s, the day it starts.' % _month_day_words(d)) if d \
            else 'Photos from this event gather here once it starts.'
    return DRIVE_DOWN


def answering():
    """False from a Drive failure until the next call that works."""
    st = _state()
    return not (st.get('error_since') and _epoch(st.get('error_since')) > _epoch(st.get('last_ok_at')))


def photo_summary(ev, true_admin=False):
    """What every event payload says about its photos (events._fmt carries it)."""
    state = adding_state(ev)
    closed = state if state in ('milestone', 'cancelled', 'not_started') else ''
    d = _start_day(ev)
    out = {'connected': connected(), 'can_add': state == '', 'closed': closed,
           'opens_on': d.isoformat() if (state == 'not_started' and d) else '',
           'count': int(ev.get('photos_count') or 0), 'rev': int(ev.get('photos_rev') or 0),
           'folder_state': ev.get('drive_folder_state') or ('ready' if ev.get('drive_folder_id') else 'none')}
    if true_admin and ev.get('drive_folder_id') and connected():
        out['folder_url'] = folder_url(ev['drive_folder_id'])
    return out


# ---------------------------------------------------------------------------
# thumbnails and originals
# ---------------------------------------------------------------------------
def _thumb_url_ok(u):
    """Only Google's own thumbnail hosts receive the access token."""
    try:
        from urllib.parse import urlsplit
        p = urlsplit(u or '')
    except Exception:
        return False
    host = (p.hostname or '').lower()
    return p.scheme == 'https' and (host == 'googleusercontent.com' or host.endswith('.googleusercontent.com')
                                    or host == 'drive.google.com' or host == 'docs.google.com')


def _cache_get(key):
    with _LOCK:
        hit = _THUMBS.get(key)
        if hit is not None:
            _THUMBS.move_to_end(key)
        return hit


def _cache_put(key, value):
    with _LOCK:
        if key in _THUMBS:
            return
        _THUMBS[key] = value
        _THUMB_BYTES['n'] += len(value[0])
        while _THUMB_BYTES['n'] > THUMB_CACHE_MAX and _THUMBS:
            _k, v = _THUMBS.popitem(last=False)
            _THUMB_BYTES['n'] -= len(v[0])


def fetch_thumb(row, size):
    """(bytes, content type) of a tile (480 px) or view-size (2048 px) image,
    or (None, reason). Drive's own thumbnail first; for a browser-viewable
    photo Drive has not thumbnailed yet, the server resizes the original."""
    px = 480 if size == 'tile' else 2048
    key = (row['id'], px, row.get('thumb_version') or 1)
    hit = _cache_get(key)
    if hit:
        return hit
    f, err = get_file(row['id'])
    if err or not f:
        return None, err or 'no file'
    link = f.get('thumbnailLink') or ''
    if link and _thumb_url_ok(link):
        big = re.sub(r'=s\d+(-[a-z0-9-]+)?$', '=s%d' % px, link) if re.search(r'=s\d+', link) else link + '=s%d' % px
        tok, terr = _token()
        r, err = _call('GET', big, timeout=TIMEOUT, auth=False, headers={'Authorization': 'Bearer ' + tok} if tok else None)
        if r is not None and r.status_code == 200 and (r.headers.get('Content-Type') or '').startswith('image/'):
            out = (r.content, r.headers.get('Content-Type').split(';')[0])
            _cache_put(key, out)
            return out
    if row.get('mime') in ('image/jpeg', 'image/png', 'image/webp', 'image/gif') and int(row.get('size') or 0) <= 15 * 1024 * 1024:
        r, err = _call('GET', API + '/files/' + row['id'], params={'alt': 'media', 'supportsAllDrives': 'true'}, timeout=UPLOAD_TIMEOUT)
        if r is not None and r.status_code == 200:
            try:
                import io
                from PIL import Image, ImageOps
                im = ImageOps.exif_transpose(Image.open(io.BytesIO(r.content)))
                im = im.convert('RGB')
                im.thumbnail((px, px))
                buf = io.BytesIO()
                im.save(buf, 'JPEG', quality=84)
                out = (buf.getvalue(), 'image/jpeg')
                _cache_put(key, out)
                return out
            except Exception as e:
                return None, 'resize failed: %r' % e
    return None, 'Drive is still preparing this photo'


def stream_original(fid, range_header=None):
    """The untouched original, streamed with Range support; (response, error)."""
    headers = {'Range': range_header} if range_header else None
    r, err = _call('GET', API + '/files/' + fid, params={'alt': 'media', 'supportsAllDrives': 'true'},
                   headers=headers, timeout=UPLOAD_TIMEOUT, stream=True)
    if r is None:
        return None, err
    if r.status_code not in (200, 206, 416):
        r.close()
        return None, 'Drive answered %d' % r.status_code
    return r, None


# ---------------------------------------------------------------------------
# the two-way sync: Drive's change feed back into the app
# ---------------------------------------------------------------------------
def _firestore_db(db):
    return bool(_firestore is not None and hasattr(db, 'transaction')
                and type(db).__module__.startswith('google.cloud.firestore'))


def _take_lease():
    """One sync pass at a time across every instance: a lease on drive_state/main
    taken in a Firestore transaction (on the local store, which lives in one
    process, the process lock is the whole truth)."""
    if not _LEASE_LOCK.acquire(blocking=False):
        return False
    db = _db()
    now = time.time()
    try:
        ref = db.collection(STATE).document('main')
        if _firestore_db(db):
            @_firestore.transactional
            def _tx(tx):
                snap = ref.get(transaction=tx)
                d = (snap.to_dict() or {}) if snap.exists else {}
                if float(d.get('sync_lease_until') or 0) > now and d.get('sync_lease_owner') != _INSTANCE:
                    return False
                tx.set(ref, {'sync_lease_until': now + LEASE_SECONDS, 'sync_lease_owner': _INSTANCE}, merge=True)
                return True
            ok = _tx(db.transaction())
        else:
            d = _state()
            ok = not (float(d.get('sync_lease_until') or 0) > now and d.get('sync_lease_owner') != _INSTANCE)
            if ok:
                _state_set({'sync_lease_until': now + LEASE_SECONDS, 'sync_lease_owner': _INSTANCE})
    except Exception as e:
        _log('[DRIVE] taking the sync lease failed: %r' % e)
        ok = False
    if not ok:
        _LEASE_LOCK.release()
    return ok


def _release_lease():
    _state_set({'sync_lease_until': 0, 'sync_lease_owner': ''})
    try:
        _LEASE_LOCK.release()
    except RuntimeError:
        pass


def sync_if_due():
    """Called by every gallery poll: one pass when the last is older than 15 s."""
    if not connected():
        return {'ran': False, 'reason': 'not connected'}
    now = time.time()
    if now - _SYNC_MEMO['at'] < SYNC_EVERY:
        return {'ran': False, 'reason': 'recent'}
    last = _epoch(_state().get('last_sync_at'))
    if now - last < SYNC_EVERY:
        _SYNC_MEMO['at'] = last
        return {'ran': False, 'reason': 'recent'}
    return sync_pass()


def sync_pass(max_pages=20):
    """Read Drive's change feed from the saved page token and bring every
    change into the app. {ran, changes, reason?}."""
    if not connected():
        return {'ran': False, 'reason': 'not connected'}
    if not _take_lease():
        return {'ran': False, 'reason': 'lease'}
    n = 0
    try:
        st = _state()
        token = st.get('page_token')
        if not token:
            s, js, err = _api('GET', '/changes/startPageToken', {'driveId': drive_id()})
            if err:
                note_problem('Starting to follow the change feed failed: %s' % err)
                return {'ran': True, 'changes': 0, 'error': err}
            _note_ok(page_token=js.get('startPageToken'), last_sync_at=_now_iso())
            _SYNC_MEMO['at'] = time.time()
            return {'ran': True, 'changes': 0}
        ctx = {'folders': {}}
        rev_before = _BUMPS['n']
        for _ in range(max_pages):
            s, js, err = _api('GET', '/changes', {
                'pageToken': token, 'driveId': drive_id(), 'includeItemsFromAllDrives': 'true', 'includeRemoved': 'true',
                'spaces': 'drive', 'pageSize': '100', 'fields': CHANGE_FIELDS})
            if err:
                if s in (400, 404, 410) and 'pageToken' in (err or ''):
                    _state_set({'page_token': ''})
                note_problem('Following the change feed failed: %s' % err)
                return {'ran': True, 'changes': n, 'error': err}
            for ch in js.get('changes') or []:
                try:
                    _apply_change(ch, ctx)
                except Exception as e:
                    _log('[DRIVE] applying a change to %s failed: %r' % (ch.get('fileId'), e))
                n += 1
            if js.get('nextPageToken'):
                token = js['nextPageToken']
                _state_set({'page_token': token})
                continue
            token = js.get('newStartPageToken') or token
            break
        _note_ok(page_token=token, last_sync_at=_now_iso())
        _SYNC_MEMO['at'] = time.time()
        # D78-2414 (RW2-10): the live engine's events family moves only when
        # this pass brought something into the app (a gallery's revision
        # moved), so the minute job and the 15-second poll stop repainting
        # every open Events page when Drive had nothing new. The job route
        # sits in LIVE_PRIVATE for the same reason.
        if _BUMPS['n'] != rev_before:
            try:
                from backend import live as live_mod
                live_mod.mark('events')
            except Exception as e:
                _log('[DRIVE] moving the events stamp failed (non-fatal): %r' % e)
        return {'ran': True, 'changes': n}
    finally:
        _release_lease()


def _who(f):
    u = f.get('lastModifyingUser') or {}
    email = (u.get('emailAddress') or '').lower()
    name = u.get('displayName') or email
    if email.endswith('.gserviceaccount.com'):
        return '', 'BriteSide'
    return email, name or 'someone in Drive'


def _event_for_folder(fid, ctx):
    """(event id, kind) for a folder id, walking the app's own folder records."""
    seen = set()
    cur = fid
    while cur and cur not in seen:
        seen.add(cur)
        d = ctx['folders'].get(cur)
        if d is None:
            d = _folder_doc(cur) or {}
            ctx['folders'][cur] = d
        if not d:
            return '', ''
        if d.get('kind') in ('occurrence', 'sub'):
            return d.get('event_id') or '', d.get('kind')
        if d.get('kind') in ('events', 'series', 'probe'):
            return '', d.get('kind')
        cur = d.get('parent_id')
    return '', ''


def _apply_change(ch, ctx):
    fid = ch.get('fileId')
    f = ch.get('file') or {}
    if ch.get('removed') or not f:
        return _gone(fid)
    if f.get('mimeType') == FOLDER_MIME:
        return _folder_changed(f, ctx)
    return _file_changed(f, ctx, ch.get('time'))


def _gone(fid):
    row = photo_row(fid)
    if row and row.get('status') != 'gone':
        _photo_ref(fid).set({'status': 'gone', 'updated_at': _now_iso(), 'rev': int(row.get('rev') or 1) + 1,
                             'history': _history(row, 'Deleted for good in Drive.', where='drive')}, merge=True)
        bump_rev(row.get('event_id'))
        return 'gone'
    fd = _folder_doc(fid)
    if fd and not fd.get('gone'):
        _save_folder(fid, {'trashed': True, 'gone': True})
        if fd.get('kind') == 'occurrence' and fd.get('event_id'):
            _occurrence_folder_state(fd['event_id'])
        return 'folder gone'
    return 'unknown'


def _occurrence_folder_state(eid):
    ev = _event(eid)
    if not ev:
        return
    live = live_folder_for(eid)
    if live:
        _event_set(eid, {'drive_folder_id': live, 'drive_folder_state': 'ready'})
    else:
        _event_set(eid, {'drive_folder_state': 'missing'})
    bump_rev(eid)


def _folder_changed(f, ctx):
    fid = f['id']
    parent = (f.get('parents') or [''])[0]
    trashed = bool(f.get('trashed'))
    fd = _folder_doc(fid)
    if fd:
        was_event = fd.get('event_id') or ''
        patch = {'name': f.get('name') or fd.get('name') or '', 'trashed': trashed, 'parent_id': parent}
        if fd.get('kind') == 'sub':
            ev_id, _k = _event_for_folder(parent, ctx)
            patch['event_id'] = ev_id
        _save_folder(fid, patch)
        ctx['folders'][fid] = dict(fd, **patch)
        if fd.get('kind') == 'occurrence' and bool(fd.get('trashed')) != trashed:
            _occurrence_folder_state(fd.get('event_id'))
        elif fd.get('kind') == 'sub' and (bool(fd.get('trashed')) != trashed or was_event != patch.get('event_id')):
            _refile_rows_in(fid, patch.get('event_id') or '', was_event, ctx)
        return 'folder'
    ev_id, kind = _event_for_folder(parent, ctx)
    if ev_id:
        # A folder an admin made inside an occurrence folder: its files belong to that event.
        doc = {'kind': 'sub', 'event_id': ev_id, 'series_key': '', 'parent_id': parent, 'name': f.get('name') or '',
               'trashed': trashed, 'created_by_app': False}
        _save_folder(fid, doc)
        ctx['folders'][fid] = doc
        return 'subfolder'
    return 'ignored'


def _refile_rows_in(folder_fid, new_eid, old_eid, ctx):
    try:
        rows = [(s.id, s.to_dict() or {}) for s in _db().collection(PHOTOS).where('folder_id', '==', folder_fid).stream()]
    except Exception:
        return
    for pid, row in rows:
        if row.get('status') in ('gone', 'rejected'):
            continue
        patch = {'event_id': new_eid or row.get('event_id'), 'updated_at': _now_iso()}
        if not new_eid:
            patch['status'] = 'outside'
        elif row.get('status') == 'outside':
            patch['status'] = 'live'
        _photo_ref(pid).set(patch, merge=True)
    bump_rev(old_eid)
    if new_eid and new_eid != old_eid:
        bump_rev(new_eid)


def _event_name(eid):
    ev = _event(eid)
    return (ev or {}).get('name') or 'an event'


def _file_changed(f, ctx, change_time=None):
    fid = f['id']
    parent = (f.get('parents') or [''])[0]
    ev_id, kind = _event_for_folder(parent, ctx)
    row = photo_row(fid)
    ap = f.get('appProperties') or {}
    who_email, who_name = _who(f)
    now = _now_iso()
    if row is None:
        if f.get('trashed') or not ev_id:
            return 'ignored'
        uid = ap.get('bs_up')
        if uid:
            try:
                snap = _uploads_ref(uid).get()
                up = (snap.to_dict() or {}) if snap.exists else None
            except Exception:
                up = None
            if up is not None:
                if up.get('status') in ('cancelled', 'expired'):
                    trash(fid, {'bs_rej': '1'})       # the person stopped it: it never shows
                    return 'cancelled upload'
                if up.get('status') == 'open':
                    finish_upload(uid, up, f)
                    return 'finished upload'
                return 'known upload'
        return _drive_added(f, ev_id, who_email, who_name)
    if row.get('status') in ('gone', 'rejected'):
        return 'closed'
    try:
        ahead = int(ap.get('bs_rev') or 0) > int(row.get('rev') or 0)
    except ValueError:
        ahead = False
    if ahead and time.time() - _epoch(change_time or f.get('modifiedTime')) < 60:
        # The app's own change, stamped in Drive first: the route that made it
        # writes the row. A minute on, a row write that never landed is lost,
        # and Drive's state is taken as the truth below.
        return 'own write in flight'
    patch, events_touched = {}, {row.get('event_id')}
    hist = list(row.get('history') or [])
    rev = int(row.get('rev') or 1)
    notify_uploader = None

    def note(what):
        hist.append({'at': now, 'by': who_email, 'by_name': who_name, 'what': what, 'where': 'drive'})

    trashed = bool(f.get('trashed'))
    if trashed and row.get('status') in ('live', 'outside'):
        patch.update({'status': 'removed', 'removed_by': who_email, 'removed_by_name': who_name, 'removed_where': 'drive',
                      'removed_at': now, 'removed_reason': ''})
        note('Removed in Drive by %s.' % who_name)
        if row.get('status') == 'live' and ev_id and who_email:
            notify_uploader = 'Your photo was taken down from %s in Google Drive by %s.' % (_event_name(row.get('event_id')), who_name)
    elif not trashed and row.get('status') == 'removed':
        patch.update({'status': 'live' if ev_id else 'outside', 'undo_until': ''})
        note('Restored in Drive by %s.' % who_name)
    if (f.get('name') or '') and f.get('name') != row.get('name'):
        note('Renamed in Drive by %s, from %s to %s.' % (who_name, row.get('name') or 'an unnamed file', f.get('name')))
        patch['name'] = f.get('name')
    if parent and parent != row.get('folder_id'):
        patch['folder_id'] = parent
        if ev_id and ev_id != row.get('event_id'):
            note('Moved in Drive by %s from %s to %s.' % (who_name, _event_name(row.get('event_id')), _event_name(ev_id)))
            patch['event_id'] = ev_id
            events_touched.add(ev_id)
        elif not ev_id:
            note('Moved out of the event folders in Drive by %s.' % who_name)
            if patch.get('status', row.get('status')) == 'live':
                patch['status'] = 'outside'
        if ev_id and patch.get('status', row.get('status')) == 'outside':
            patch['status'] = 'live'
    md5 = f.get('md5Checksum') or ''
    if md5 and row.get('md5') and md5 != row.get('md5'):
        img = f.get('imageMediaMetadata') or {}
        patch.update({'md5': md5, 'size': int(f.get('size') or row.get('size') or 0),
                      'thumb_version': int(row.get('thumb_version') or 1) + 1,
                      'width': int(img.get('width') or row.get('width') or 0), 'height': int(img.get('height') or row.get('height') or 0)})
        note('A new version was added in Drive by %s.' % who_name)
    tv = str(f.get('thumbnailVersion') or '')
    if bool(f.get('hasThumbnail')) != bool(row.get('has_thumb')) or (tv and tv != str(row.get('drive_thumb_version') or '')):
        patch.update({'has_thumb': bool(f.get('hasThumbnail')), 'drive_thumb_version': tv})
        if 'thumb_version' not in patch and row.get('drive_thumb_version'):
            patch['thumb_version'] = int(row.get('thumb_version') or 1) + 1
    desc = f.get('description') or ''
    if not desc.startswith('Added through BriteSide by') and not desc.startswith('Added in Drive by') and not trashed:
        first = added_words(row.get('uploader_name'), row.get('uploader_email'), row.get('created_at')) if row.get('source') == 'app' \
            else added_in_drive_words(row.get('uploader_name'), row.get('created_at'))
        update_file(fid, {'description': (first + ('\n\n' + desc if desc else ''))})
    if not patch:
        return 'same'
    patch.update({'history': hist[-50:], 'updated_at': now, 'drive_modified_at': f.get('modifiedTime') or '', 'rev': rev + 1})
    _photo_ref(fid).set(patch, merge=True)
    if 'event_id' in patch:
        update_file(fid, {'appProperties': {'bs_ev': patch['event_id'], 'bs_rev': str(rev + 1)}})
    for e in events_touched:
        bump_rev(e)
    if notify_uploader:
        _notify(row.get('uploader_email'), notify_uploader, row.get('event_id'), who_name, who_email)
    return 'changed'


def _drive_added(f, ev_id, who_email, who_name):
    """A file an admin put straight into an occurrence folder (or a folder
    inside one): it joins the event, credited to the person who added it, and
    Drive is told the same thing the app knows."""
    fid = f['id']
    head, err = read_head(fid)
    detect = _deps.get('detect_mime')
    mime = detect(head) if (head and detect) else ''
    if mime not in (_deps.get('photo_types') or set()):
        return 'not media'          # an admin's own document stays theirs, untouched
    now = _now_iso()
    img = f.get('imageMediaMetadata') or {}
    vid = f.get('videoMediaMetadata') or {}
    created = f.get('createdTime') or now
    row = {
        'event_id': ev_id, 'series_key': '', 'folder_id': (f.get('parents') or [''])[0], 'name': f.get('name') or '',
        'mime': mime, 'kind': media_kind(mime), 'size': int(f.get('size') or 0),
        'width': int(img.get('width') or vid.get('width') or 0), 'height': int(img.get('height') or vid.get('height') or 0),
        'duration_ms': int(vid.get('durationMillis') or 0), 'taken_at': img.get('time') or '',
        'md5': f.get('md5Checksum') or '', 'sha256': '', 'uploader_email': who_email, 'uploader_name': who_name,
        'source': 'drive', 'status': 'live', 'created_at': now, 'updated_at': now,
        'drive_modified_at': f.get('modifiedTime') or '', 'thumb_version': 1, 'has_thumb': bool(f.get('hasThumbnail')),
        'drive_thumb_version': str(f.get('thumbnailVersion') or ''), 'rev': 1, 'reactions': {}, 'comment_count': 0,
        'history': [{'at': now, 'by': who_email, 'by_name': who_name, 'what': 'Added in Drive by %s.' % who_name, 'where': 'drive'}],
    }
    try:
        _photo_ref(fid).create(row)
    except _ALREADY_EXISTS:
        return 'raced'
    desc = f.get('description') or ''
    props = {'bs_by': who_email, 'bs_ev': ev_id, 'bs_rev': '1'}
    update_file(fid, {'appProperties': props, 'properties': {'briteside_uploader': who_email},
                      'description': added_in_drive_words(who_name, created) + ('\n\n' + desc if desc else '')})
    bump_rev(ev_id)
    return 'added from Drive'


def _notify(recipient, text, eid, actor_name, actor_email):
    fn = _deps.get('notify')
    if not fn or not recipient:
        return
    ev = _event(eid) or {}
    try:
        fn(recipient, 'photo_removed', text, None, actor_name=actor_name or 'BriteSide',
           actor_email=actor_email or 'briteside@brite.co', link='event:' + eid if eid else None,
           group_id=ev.get('group_id') or None)
    except Exception as e:
        _log('[DRIVE] telling %s about a photo failed: %r' % (recipient, e))


# ---------------------------------------------------------------------------
# push notifications (an accelerator; the minute job is the guarantee)
# ---------------------------------------------------------------------------
def watch_changes(public_base):
    """Open a changes.watch channel to /api/drive/notify when BriteSide runs
    on HTTPS (Google delivers only to a valid certificate)."""
    if not public_base or not public_base.startswith('https://') or not connected():
        return False, 'push needs an https address'
    st = _state()
    token = st.get('page_token')
    if not token:
        return False, 'no page token yet'
    chan = str(uuid.uuid4())
    secret = secrets.token_urlsafe(32)
    exp = int((time.time() + 7 * 86400 - 60) * 1000)
    s, js, err = _api('POST', '/changes/watch', {'pageToken': token, 'driveId': drive_id(), 'includeItemsFromAllDrives': 'true',
                                                 'includeRemoved': 'true', 'spaces': 'drive'},
                      {'id': chan, 'type': 'web_hook', 'address': public_base.rstrip('/') + '/api/drive/notify',
                       'token': secret, 'expiration': exp})
    if err:
        note_problem('Asking Drive to announce its changes failed: %s' % err)
        return False, err
    old = (st.get('channel_id'), st.get('channel_resource_id'))
    _state_set({'channel_id': chan, 'channel_resource_id': js.get('resourceId') or '', 'channel_token': secret,
                'channel_expires': int(js.get('expiration') or exp) / 1000.0, 'public_base': public_base.rstrip('/')})
    if old[0] and old[1]:
        _api('POST', '/channels/stop', None, {'id': old[0], 'resourceId': old[1]})
    return True, None


def renew_channel():
    st = _state()
    if not st.get('public_base') or not st.get('channel_id'):
        return False
    if float(st.get('channel_expires') or 0) - time.time() > 86400:
        return False
    ok, _err = watch_changes(st['public_base'])
    return ok


def channel_token_ok(provided):
    want = _state().get('channel_token') or ''
    return bool(want and provided and secrets.compare_digest(str(provided), str(want)))


# ---------------------------------------------------------------------------
# the minute job, the connection check and the admin desk's facts
# ---------------------------------------------------------------------------
def expire_sessions():
    n = 0
    cut = time.time() - SESSION_DAYS * 86400
    try:
        for snap in _db().collection(UPLOADS).where('status', '==', 'open').stream():
            d = snap.to_dict() or {}
            if _epoch(d.get('created_at')) < cut:
                _drop_session(snap.id, {'status': 'expired', 'updated_at': _now_iso()})
                n += 1
    except Exception as e:
        _log('[DRIVE] expiring upload sessions failed: %r' % e)
    return n


def retry_waiting_folders():
    n = 0
    try:
        for snap in _db().collection(EVENTS).where('drive_folder_state', '==', 'waiting').stream():
            ev = snap.to_dict() or {}
            ev['id'] = snap.id
            if (ev.get('status') or 'active') == 'active' and ensure_occurrence_folder(ev)[0]:
                n += 1
    except Exception as e:
        _log('[DRIVE] retrying waiting folders failed: %r' % e)
    return n


def refresh_totals():
    t = {'photos': 0, 'videos': 0, 'events': 0, 'bytes': 0}
    evs = set()
    try:
        for snap in _db().collection(PHOTOS).where('status', '==', 'live').stream():
            d = snap.to_dict() or {}
            t['videos' if d.get('kind') == 'video' else 'photos'] += 1
            t['bytes'] += int(d.get('size') or 0)
        for snap in _db().collection(FOLDERS).where('kind', '==', 'occurrence').stream():
            d = snap.to_dict() or {}
            if not d.get('trashed') and d.get('event_id'):
                evs.add(d['event_id'])
    except Exception as e:
        _log('[DRIVE] counting the photos failed: %r' % e)
    t['events'] = len(evs)
    _state_set({'totals': t, 'totals_at': _now_iso()})
    return t


def run_job():
    """POST /api/jobs/drive-sync, every minute from Cloud Scheduler."""
    res = sync_pass()
    out = {'synced': bool(res.get('ran')), 'changes': res.get('changes', 0)}
    if res.get('reason'):
        out['skipped'] = res['reason']
    out['expired'] = expire_sessions()
    out['folders_made'] = retry_waiting_folders()
    out['channel_renewed'] = renew_channel()
    refresh_totals()
    return out


def backfill_folders():
    """Folders for every active event from the last 90 days onward (never for
    years-old gatherings nobody photographs again)."""
    n = 0
    cut = _today() - timedelta(days=BACKFILL_DAYS)
    try:
        for snap in _db().collection(EVENTS).where('status', '==', 'active').stream():
            ev = snap.to_dict() or {}
            ev['id'] = snap.id
            d = _start_day(ev)
            if d and d >= cut and not ev.get('drive_folder_id'):
                if ensure_occurrence_folder(ev)[0]:
                    n += 1
    except Exception as e:
        _log('[DRIVE] making folders for recent events failed: %r' % e)
    return n


def record_direct_failure():
    """A browser's PUT was refused at the network level. Three within an hour
    and every upload goes through the relay; the admin desk says so."""
    st = _state()
    now = time.time()
    fails = [t for t in (st.get('direct_failures') or []) if now - float(t) < 3600] + [now]
    patch = {'direct_failures': fails[-20:]}
    if len(fails) >= DIRECT_FAIL_LIMIT and st.get('upload_mode', 'direct') != 'relay':
        patch['upload_mode'] = 'relay'
        patch['mode_changed_at'] = _now_iso()
    _state_set(patch)
    return patch.get('upload_mode') or st.get('upload_mode') or 'direct'


def upload_mode():
    return _state().get('upload_mode') or 'direct'


def check_passed():
    st = _state()
    return bool(connected() and st.get('check_ok'))


def status():
    """The Administration desk's Event photo folders section (platform admins)."""
    st = _state()
    out = {'connected': connected(), 'state': 'not_connected'}
    if not connected():
        return out
    problems = []
    if st.get('check_ok') is False and st.get('check_problem'):
        problems.append(st.get('check_problem'))
    if not answering() and st.get('last_error'):
        problems.append("Google Drive stopped answering BriteSide, so new photos can't be added until it does.")
    out.update({'state': 'broken' if problems else ('connected' if st.get('check_ok') else 'unchecked'),
                'problem': problems[0] if problems else '', 'drive_name': st.get('drive_name') or '',
                'checked_at': st.get('checked_at') or '', 'last_sync_at': st.get('last_sync_at') or '',
                'upload_mode': st.get('upload_mode') or 'direct', 'steps': st.get('check_steps') or [],
                'totals': st.get('totals') or refresh_totals(),
                'events_folder_url': folder_url(st.get('events_folder_id')), 'push': bool(st.get('channel_id'))})
    look = []
    try:
        for snap in _db().collection(FOLDERS).where('kind', '==', 'occurrence').stream():
            d = snap.to_dict() or {}
            if d.get('trashed') and not d.get('gone') and d.get('event_id') and not live_folder_for(d['event_id']):
                look.append({'kind': 'folder_trashed', 'event_id': d['event_id'], 'event_name': _event_name(d['event_id']),
                             'folder_url': folder_url(snap.id)})
        for snap in _db().collection(PHOTOS).where('status', '==', 'outside').stream():
            d = snap.to_dict() or {}
            look.append({'kind': 'outside', 'photo_id': snap.id, 'name': d.get('name') or '', 'drive_url': file_url(snap.id)})
    except Exception as e:
        _log('[DRIVE] listing what needs a look failed: %r' % e)
    fails = [t for t in (st.get('direct_failures') or []) if time.time() - float(t) < 3600]
    if len(fails) >= DIRECT_FAIL_LIMIT:
        look.append({'kind': 'direct_failures', 'count': len(fails)})
    if not answering() and time.time() - _epoch(st.get('error_since')) >= 600:
        look.append({'kind': 'sync_error', 'since': st.get('error_since')})
    out['needs_look'] = look
    return out


STEP_SIGNED_IN = 'BriteSide signed in to Google.'
STEP_DRIVE = "BriteSide's shared drive is reachable."
STEP_ROOT = 'The Events folder is ready.'
STEP_DIRECT = 'A test photo went straight from this browser to Drive.'
STEP_RELAY = ("Google won't take photos straight from browsers at this address, so they pass through BriteSide on "
              'their way to Drive. Nothing is kept on the way.')
STEP_FEED = "Drive's change feed is being followed."


def _step(state, text):
    return {'state': state, 'text': text}


def check_start(origin, public_base, uploader):
    """The connection check (4.10): every step in words, the Events folder
    made, recent events given their folders, the change feed started, and a
    1 KiB test session for the browser to send straight to Drive."""
    steps = []
    tok, err = _token()
    if not tok:
        _log('[DRIVE] check: no token: %s' % err)
        steps.append(_step('fail', 'BriteSide could not sign in to Google, so nothing else could be checked.'))
        return _check_save(steps, False), None
    steps.append(_step('ok', STEP_SIGNED_IN))
    s, js, err = _api('GET', '/drives/' + drive_id(), {'fields': 'id,name'})
    if err:
        _log('[DRIVE] check: the shared drive: %s' % err)
        steps.append(_step('fail', 'BriteSide can reach Google but not the shared drive. Add BriteSide to the shared drive as a Content manager.'))
        return _check_save(steps, False), None
    _state_set({'drive_name': js.get('name') or ''})
    steps.append(_step('ok', STEP_DRIVE))
    root, err = ensure_events_root()
    if err:
        _log('[DRIVE] check: the Events folder: %s' % err)
        steps.append(_step('fail', 'BriteSide could not make the Events folder in the shared drive. Check that BriteSide is a Content manager there.'))
        return _check_save(steps, False), None
    steps.append(_step('ok', STEP_ROOT))
    probe = None
    pf, err = _probe_folder(root)
    uid = 'chk' + secrets.token_hex(12)
    uri = None
    if not err:
        uri, err = open_session(pf, {'name': 'connection-check.bin', 'appProperties': {'bs_up': uid, 'bs_kind': 'probe'},
                                     'description': 'A test file from BriteSide\'s connection check.'},
                                'application/octet-stream', 1024, origin)
    if uri:
        try:
            _uploads_ref(uid).set({'kind': 'probe', 'event_id': '', 'email': uploader, 'name': 'connection-check.bin',
                                   'mime': 'application/octet-stream', 'size': 1024, 'sha256': '', 'session_uri': uri,
                                   'origin': origin, 'mode': 'direct', 'status': 'open', 'created_at': _now_iso()})
        except Exception as e:
            _log('[DRIVE] saving the check upload failed: %r' % e)
        probe = {'upload_id': uid, 'session_uri': uri, 'size': 1024, 'mime': 'application/octet-stream'}
        steps.append(_step('wait', 'A test photo is on its way from this browser to Drive.'))
    else:
        _log('[DRIVE] check: opening the test upload: %s' % err)
        steps.append(_step('fail', 'Drive would not open a test upload in the Events folder.'))
    res = sync_pass() if not _state().get('page_token') else {'ran': True}
    if res.get('error'):
        steps.append(_step('fail', "BriteSide could not read Drive's change feed."))
    else:
        steps.append(_step('ok', STEP_FEED))
        if public_base and public_base.startswith('https://') and not _state().get('channel_id'):
            watch_changes(public_base)
    backfill_folders()
    ok = all(s['state'] in ('ok', 'wait') for s in steps)
    return _check_save(steps, ok if not probe else None), probe


def _check_save(steps, ok):
    patch = {'check_steps': steps, 'checked_at': _now_iso()}
    fails = [s['text'] for s in steps if s['state'] == 'fail']
    if ok is not None or fails:
        patch['check_ok'] = bool(ok) and not fails
        patch['check_problem'] = fails[0] if fails else ''
    _state_set(patch)
    return steps


def check_finish(uid, browser_ok):
    """The browser's PUT of the test file came back (or failed at the network
    level). A failure proves the relay instead; the file is trashed either way."""
    try:
        snap = _uploads_ref(uid).get()
        up = (snap.to_dict() or {}) if snap.exists else None
    except Exception:
        up = None
    if not up or up.get('kind') != 'probe':
        return None, None
    steps = [s for s in (_state().get('check_steps') or []) if s.get('state') != 'wait']
    uri = up.get('session_uri')
    st = session_status(uri, 1024) if uri else {'state': 'error', 'why': 'no session'}
    mode = None
    if browser_ok and st['state'] == 'done':
        mode = 'direct'
        steps.insert(min(3, len(steps)), _step('ok', STEP_DIRECT))
    else:
        if st['state'] == 'partial':
            st = relay_chunk(uri, b'\0' * (1024 - st['received']), 'bytes %d-1023/1024' % st['received'])
        if st['state'] == 'done':
            mode = 'relay'
            steps.insert(min(3, len(steps)), _step('warn', STEP_RELAY))
        else:
            _log('[DRIVE] check: the relayed test file failed: %s' % st)
            steps.insert(min(3, len(steps)), _step('fail', 'Photos could not reach Drive from this browser or through BriteSide.'))
    if st.get('state') == 'done' and (st.get('file') or {}).get('id'):
        trash(st['file']['id'])
    _drop_session(uid, {'status': 'done' if mode else 'cancelled', 'updated_at': _now_iso()})
    patch = {}
    if mode:
        patch['upload_mode'] = mode
        if mode == 'direct':
            patch['direct_failures'] = []
    _state_set(patch)
    fails = [s for s in steps if s['state'] == 'fail']
    _check_save(steps, not fails)
    return (mode or upload_mode()), steps
