"""Event photo folders (D79-13): the routes people and admins use.

Anyone who can see an event's corner sees its folder photos and adds to them
without writing a post; only the person who added a photo deletes it (with a
10-second Undo); true admins, and a group event's own group admins, take a
photo down with a reason and bring removed photos back while Drive still holds
them. Every route is walled exactly like the corner (events._visible_corner):
a person who cannot see a members-only group's event gets 404 from every one
of these routes, as if the event did not exist.

The Drive work itself lives in backend/drive.py; the reaction and comment
routes on a folder photo belong to backend/eventphoto_social.py.
"""
import re
import time
import uuid
from datetime import datetime, timedelta
from urllib.parse import quote

from flask import Blueprint, Response, jsonify, request, stream_with_context

from backend import drive
from backend.common import STORAGE_DOWN, clean_str

eventphotos_bp = Blueprint('eventphotos', __name__)
_deps = {}   # get_current_user, events (module), groups (module), rate_ok, notify

PAGE_MAX = 60
REMOVAL_REASONS = ('Not from this event', 'Someone asked for it to come down', 'Not in keeping with the house rules',
                   'A duplicate', 'Something else')
NOTE_MAX = 200
_EXT_MIME = {'.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.jpe': 'image/jpeg', '.png': 'image/png', '.gif': 'image/gif',
             '.webp': 'image/webp', '.heic': 'image/heic', '.heif': 'image/heif', '.hif': 'image/heif',
             '.mp4': 'video/mp4', '.m4v': 'video/mp4', '.mov': 'video/quicktime', '.qt': 'video/quicktime',
             '.webm': 'video/webm'}
_MIME_ALIASES = {'image/jpg': 'image/jpeg', 'image/pjpeg': 'image/jpeg', 'image/x-png': 'image/png',
                 'image/heic-sequence': 'image/heic', 'image/heif-sequence': 'image/heif', 'video/x-m4v': 'video/mp4'}
NOT_FOUND_EVENT = 'That event was not found.'
NOT_FOUND_PHOTO = 'That photo was not found.'
NOT_CONNECTED = "BriteSide isn't connected to Google Drive yet."


def _user():
    return _deps['get_current_user']() or {}


def _email():
    return (_user().get('email') or '').strip().lower()


def _name():
    u = _user()
    return u.get('name') or u.get('email') or ''


def _err(status, text, **extra):
    body = {'success': False, 'error': text}
    body.update(extra)
    return jsonify(body), status


def _true_admin():
    g = _deps.get('groups')
    return bool(g and g.is_true_admin())


def _platform_admin():
    g = _deps.get('groups')
    return bool(g and g.is_platform_admin())


def _group_admin(ev):
    """A group event's own admins moderate its photos (the post-moderation rule)."""
    gid = (ev or {}).get('group_id') or ''
    g = _deps.get('groups')
    if not gid or not g:
        return False
    try:
        doc = g._load_group(gid)
        return bool(doc) and _email() in (g.enrich(doc, g._employees(), _email()).get('admins') or [])
    except Exception:
        return False


def can_remove(ev):
    return _true_admin() or _group_admin(ev)


def _visible(ev):
    ev_mod = _deps.get('events')
    return bool(ev and ev_mod and ev_mod._visible_corner(ev))


def _corner(eid):
    """(event, None) or (None, error response). Walled like the corner."""
    if not drive._db():
        return None, _err(503, STORAGE_DOWN)
    ev_mod = _deps.get('events')
    try:
        ev = ev_mod.resolve_corner(eid) if ev_mod else None
    except Exception:
        ev = None
    if not ev or not _visible(ev):
        return None, _err(404, NOT_FOUND_EVENT)
    return ev, None


def load_photo(pid, admin_view=False):
    """(row, event, None) or (None, None, error response). A live photo is
    seen by everyone who can see its event; a removed, deleted-for-good or
    moved-out one only by those who may moderate it."""
    if not drive._db():
        return None, None, _err(503, STORAGE_DOWN)
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', pid or ''):
        return None, None, _err(404, NOT_FOUND_PHOTO)
    row = drive.photo_row(pid)
    if not row or row.get('status') == 'rejected':
        return None, None, _err(404, NOT_FOUND_PHOTO)
    ev = None
    if row.get('event_id'):
        ev_mod = _deps.get('events')
        try:
            ev = ev_mod.resolve_corner(row['event_id']) if ev_mod else None
        except Exception:
            ev = None
    if row.get('status') == 'outside':
        if not _true_admin():
            return None, None, _err(404, NOT_FOUND_PHOTO)
        return row, ev, None
    if not ev or not _visible(ev):
        return None, None, _err(404, NOT_FOUND_PHOTO)
    if row.get('status') != 'live' and not can_remove(ev):
        return None, None, _err(404, NOT_FOUND_PHOTO)
    return row, ev, None


def _urls(row):
    v = int(row.get('thumb_version') or 1)
    base = '/api/event-photos/%s' % row['id']
    return {'thumb_url': '%s/media?size=tile&v=%d' % (base, v), 'view_url': '%s/media?size=view&v=%d' % (base, v),
            'orig_url': '%s/media?size=orig&v=%d' % (base, v), 'download_url': base + '/download'}


def public_photo(row, me=None, moderator=False):
    """A photo row as every client reads it."""
    me = me if me is not None else _email()
    rx = row.get('reactions') or {}
    out = {
        'id': row['id'], 'event_id': row.get('event_id') or '', 'name': row.get('name') or '', 'mime': row.get('mime') or '',
        'kind': row.get('kind') or 'photo', 'size': int(row.get('size') or 0), 'width': int(row.get('width') or 0),
        'height': int(row.get('height') or 0), 'duration_ms': int(row.get('duration_ms') or 0),
        'taken_at': row.get('taken_at') or '', 'uploader_email': row.get('uploader_email') or '',
        'uploader_name': row.get('uploader_name') or row.get('uploader_email') or '', 'source': row.get('source') or 'app',
        'status': row.get('status') or 'live', 'created_at': row.get('created_at') or '',
        'has_thumb': bool(row.get('has_thumb')), 'thumb_version': int(row.get('thumb_version') or 1),
        'reactions': {k: len(v or []) for k, v in rx.items() if v},
        'my_reaction': next((k for k, v in rx.items() if me and me in (v or [])), None),
        'comment_count': int(row.get('comment_count') or 0), 'mine': bool(me) and me == (row.get('uploader_email') or ''),
    }
    out.update(_urls(row))
    if moderator and out['status'] != 'live':
        out.update({'removed_by': row.get('removed_by') or '', 'removed_by_name': row.get('removed_by_name') or '',
                    'removed_where': row.get('removed_where') or '', 'removed_at': row.get('removed_at') or '',
                    'removed_reason': row.get('removed_reason') or '', 'removed_kind': row.get('removed_kind') or ''})
    return out


def feed_item(row, ev):
    """A folder photo in the /api/feed/photos shape, for the galleries that
    merge folder photos with post photos (backend/feed.py feed_photos)."""
    u = _urls(row)
    return {'url': u['thumb_url'], 'thumb_url': u['thumb_url'], 'view_url': u['view_url'], 'source': 'folder',
            'photo_id': row['id'], 'post_id': '', 'media_kind': row.get('kind') or 'photo',
            'author_email': row.get('uploader_email') or '', 'author_name': row.get('uploader_name') or '',
            'created_at': row.get('created_at') or '', 'event_id': (ev or {}).get('id') or row.get('event_id') or '',
            'event_name': (ev or {}).get('name') or '', 'event_tags': [row.get('event_id')] if row.get('event_id') else [],
            'group_id': (ev or {}).get('group_id') or '', 'kind': 'folder', 'locked': bool((ev or {}).get('group_id'))}


def _origin():
    """The browser's own origin (a same-origin POST carries it), else this host."""
    own = request.host_url.rstrip('/')
    o = (request.headers.get('Origin') or '').rstrip('/')
    return o if o and o == own else own


def _public_base():
    base = request.host_url.rstrip('/')
    return base if base.startswith('https://') else ''


def _clean_name(value, mime):
    name = str(value or '').replace('\\', '/').split('/')[-1]
    name = re.sub(r'[\x00-\x1f\x7f]', '', name)
    name = re.sub(r'\s+', ' ', name).strip()[:200]
    if not name:
        ext = next((k for k, v in _EXT_MIME.items() if v == mime), '')
        name = ('video' if mime.startswith('video/') else 'photo') + ext
    return name


def _mime_for(declared, name):
    d = str(declared or '').strip().lower().split(';')[0]
    d = _MIME_ALIASES.get(d, d)
    types = _deps.get('photo_types') or set()
    if d in types:
        return d
    m = re.search(r'(\.[A-Za-z0-9]{1,5})$', str(name or ''))
    return _EXT_MIME.get(m.group(1).lower(), '') if m else ''


def _rate(key, limit, window):
    f = _deps.get('rate_ok')
    return f(key, limit, window) if f else True


# ---------------------------------------------------------------------------
# an occurrence's photos
# ---------------------------------------------------------------------------
@eventphotos_bp.route('/api/events/<eid>/photos', methods=['GET'])
def list_photos(eid):
    """{photos, next_cursor, rev, count, state}: newest added first, 60 a page.
    ?status=removed lists what was taken down or deleted (moderators only)."""
    ev, err = _corner(eid)
    if err:
        return err
    mod = can_remove(ev)
    statuses = ('removed',) if (request.args.get('status') == 'removed' and mod) else ('live',)
    try:
        limit = max(1, min(PAGE_MAX, int(request.args.get('limit') or PAGE_MAX)))
    except ValueError:
        limit = PAGE_MAX
    is_ms = bool(ev.get('milestone')) or str(ev.get('id') or '').startswith('ms-')
    rows = [] if is_ms else drive.rows_for_event(ev['id'], statuses)
    cursor = request.args.get('cursor') or ''
    if cursor:
        try:
            c_at, c_id = cursor.split('|', 1)
            c_at = float(c_at)
            rows = [r for r in rows if (drive._epoch(r.get('created_at')), r['id']) < (c_at, c_id)]
        except ValueError:
            return _err(400, 'That page of photos could not be read. Reload the gallery.')
    page = rows[:limit]
    nxt = ''
    if len(rows) > limit:
        last = page[-1]
        nxt = '%.6f|%s' % (drive._epoch(last.get('created_at')), last['id'])
    me = _email()
    return jsonify({'success': True, 'photos': [public_photo(r, me, mod) for r in page], 'next_cursor': nxt,
                    'rev': int(ev.get('photos_rev') or 0), 'count': int(ev.get('photos_count') or 0),
                    'state': drive.photo_summary(ev, _true_admin())})


@eventphotos_bp.route('/api/events/<eid>/photos/rev', methods=['GET'])
def photos_rev(eid):
    """The 15-second poll: {rev, count}. One read of the event, shared for 5 s;
    it also moves Drive's change feed along when the last pass is 15 s old."""
    if not drive._db():
        return _err(503, STORAGE_DOWN)
    doc = drive.rev_doc(eid)
    if doc is None:
        ev, err = _corner(eid)
        if err:
            return err
        doc = ev
    elif not _visible(doc):
        return _err(404, NOT_FOUND_EVENT)
    if drive.connected():
        try:
            drive.sync_if_due()
        except Exception as e:
            drive._log('[DRIVE] the poll sync failed: %r' % e)
        doc = drive.rev_doc(doc['id']) or doc
    return jsonify({'success': True, 'rev': int(doc.get('photos_rev') or 0), 'count': int(doc.get('photos_count') or 0)})


@eventphotos_bp.route('/api/events/<eid>/photos/uploads', methods=['POST'])
def open_uploads(eid):
    """{files: [{name, type, size, sha256}]} -> {mode, uploads, refused}.
    One resumable session per file, its name, folder and uploader fixed here.
    In 'direct' mode each upload carries its session URI for the browser to
    send the bytes straight to Drive; in 'relay' mode the browser sends them
    through /api/photo-uploads/<id>/chunk."""
    ev, err = _corner(eid)
    if err:
        return err
    # D84 FC-1 (the D84-B1 security review, F11): every file an album takes is a photo or a video, so its door waits for
    # the adder's answer to Photos of you, as the upload door does (a store that cannot say answers 503)
    from backend import faces as _faces_mod
    _fw = _faces_mod.wall(_email())
    if _fw:
        return _fw
    body = request.get_json(silent=True) or {}
    files = body.get('files')
    if not isinstance(files, list) or not files:
        return _err(400, 'Pick at least one photo or video to add.')
    if len(files) > drive.PICK_MAX:
        return _err(400, 'Add up to 200 photos and videos at a time.')
    state = drive.adding_state(ev)
    if state == 'not_connected':
        return _err(503, drive.DRIVE_DOWN)
    if state:
        return _err(403, drive.not_open_words(ev, state), closed=state)
    me, my_name = _email(), _name()
    if not _rate('ep-open:%s:%s' % (me, ev['id']), 60, 60):
        return _err(429, "That's a lot of photos at once. Wait a minute, then add the rest.")
    folder, ferr = drive.ensure_occurrence_folder(ev)
    if not folder:
        return _err(503, drive.DRIVE_DOWN)
    mode = drive.upload_mode()
    origin = _origin()
    types = _deps.get('photo_types') or set()
    mine = set(r.get('sha256') for r in drive.rows_for_event(ev['id']) if r.get('uploader_email') == me and r.get('sha256'))
    uploads, refused, seen = [], [], set()
    key = drive.series_key_for(ev.get('name'))
    down = False
    for item in files:
        item = item if isinstance(item, dict) else {}
        mime = _mime_for(item.get('type'), item.get('name'))
        name = _clean_name(item.get('name'), mime or 'image/jpeg')
        try:
            size = int(item.get('size'))
        except (TypeError, ValueError):
            size = -1
        sha = str(item.get('sha256') or '').strip().lower()
        sha = sha if re.fullmatch(r'[0-9a-f]{64}', sha) else ''
        if down:
            refused.append({'name': name, 'reason': drive.DRIVE_DOWN})
            continue
        if mime not in types:
            refused.append({'name': name, 'reason': drive.NOT_MEDIA})
            continue
        if size <= 0:
            refused.append({'name': name, 'reason': "That file is empty, so it wasn't added."})
            continue
        too = drive.size_refusal(mime, size)
        if too:
            refused.append({'name': name, 'reason': too})
            continue
        if sha and (sha in mine or sha in seen):
            refused.append({'name': name, 'reason': drive.DUPLICATE})
            continue
        if not _rate('ep-day:%s:%s' % (me, ev['id']), 500, 86400):
            refused.append({'name': name, 'reason': "You've added 500 photos to this event today, the most one day takes. Add the rest tomorrow."})
            continue
        uid = uuid.uuid4().hex
        meta = {'name': name, 'description': drive.added_words(my_name, me),
                'appProperties': {'bs_up': uid, 'bs_by': me[:110], 'bs_ev': ev['id'], 'bs_rev': '1'},
                'properties': {'briteside_uploader': me[:100]}}
        uri, oerr = drive.open_session(folder, meta, mime, size, origin)
        if not uri:
            drive.note_problem('Opening an upload for %s failed: %s' % (ev['id'], oerr))
            down = True
            refused.append({'name': name, 'reason': drive.DRIVE_DOWN})
            continue
        try:
            drive._uploads_ref(uid).set({
                'kind': 'photo', 'event_id': ev['id'], 'series_key': key, 'folder_id': folder, 'email': me,
                'uploader_name': my_name, 'name': name, 'mime': mime, 'size': size, 'sha256': sha,
                'session_uri': uri, 'origin': origin, 'mode': mode, 'status': 'open', 'created_at': drive._now_iso()})
        except Exception as e:
            drive._log('[DRIVE] saving upload %s failed: %r' % (uid, e))
            drive.cancel_session(uri)
            refused.append({'name': name, 'reason': drive.DRIVE_DOWN})
            continue
        entry = {'upload_id': uid, 'name': name, 'size': size, 'mime': mime, 'chunk_bytes': drive.CHUNK_BYTES}
        if mode == 'direct':
            entry['session_uri'] = uri
        uploads.append(entry)
        if sha:
            seen.add(sha)
    if not uploads and down:
        return _err(503, drive.DRIVE_DOWN, refused=refused)
    return jsonify({'success': True, 'mode': mode, 'uploads': uploads, 'refused': refused})


# ---------------------------------------------------------------------------
# one upload: relay, status, done, cancel, a refused direct PUT
# ---------------------------------------------------------------------------
def _my_upload(uid, need_open=True):
    """(row, None) for the signed-in person's own upload, else (None, error)."""
    if not drive._db():
        return None, _err(503, STORAGE_DOWN)
    if not re.fullmatch(r'[0-9a-f]{32}', uid or ''):
        return None, _err(404, 'That upload was not found.')
    try:
        snap = drive._uploads_ref(uid).get()
        up = (snap.to_dict() or {}) if snap.exists else None
    except Exception:
        return None, _err(503, STORAGE_DOWN)
    if not up or up.get('kind') == 'probe' or (up.get('email') or '') != _email():
        return None, _err(404, 'That upload was not found.')
    if need_open and up.get('status') != 'open':
        if up.get('status') == 'expired':
            return None, _err(410, 'This upload waited too long. Add the photo again.')
        if up.get('status') == 'rejected':
            return None, _err(400, up.get('refusal') or drive.NOT_MEDIA)
        if up.get('status') == 'done':
            return None, _err(409, 'That photo is already in.', photo_id=up.get('drive_file_id') or '')
        return None, _err(409, 'That upload was stopped, so the photo was not added.')
    if not drive.connected():
        return None, _err(503, drive.DRIVE_DOWN)
    return up, None


def _finished(uid, up, file_res=None):
    row, refusal, code = drive.finish_upload(uid, up, file_res)
    if not row:
        return _err(code, refusal)
    return jsonify({'success': True, 'done': True, 'received': int(up.get('size') or 0), 'photo': public_photo(row)})


@eventphotos_bp.route('/api/photo-uploads/<uid>/chunk', methods=['PUT'])
def relay_chunk(uid):
    """The relay, for addresses where Google refuses a browser's PUT: each
    chunk (8 MB at most, with Content-Range) goes straight on to the session
    and nothing is kept, not on disk and not in storage."""
    up, err = _my_upload(uid)
    if err:
        return err
    m = re.fullmatch(r'bytes (\d+)-(\d+)/(\d+)', request.headers.get('Content-Range') or '')
    if not m:
        return _err(400, 'That piece of the upload came without its place in the file.')
    a, b, total = int(m.group(1)), int(m.group(2)), int(m.group(3))
    n = request.content_length
    if n is None or n > drive.CHUNK_BYTES:
        return _err(413, 'Each piece of an upload is 8 MB at most.')
    if total != int(up.get('size') or -1) or b < a or b - a + 1 != n:
        return _err(400, 'That piece of the upload does not fit the file it belongs to.')
    chunk = request.get_data(cache=False)
    if len(chunk) != n:
        return _err(400, 'That piece of the upload arrived short.')
    if up.get('mode') != 'relay':
        try:
            drive._uploads_ref(uid).update({'mode': 'relay'})
        except Exception:
            pass
    res = drive.relay_chunk(up['session_uri'], chunk, 'bytes %d-%d/%d' % (a, b, total))
    if res['state'] == 'partial':
        return jsonify({'success': True, 'done': False, 'received': res['received']})
    if res['state'] == 'done':
        return _finished(uid, up, res['file'])
    if res['state'] == 'expired':
        drive._drop_session(uid, {'status': 'expired', 'updated_at': drive._now_iso()})
        return _err(410, 'This upload waited too long. Add the photo again.')
    drive.note_problem('Relaying upload %s failed: %s' % (uid, res.get('why')))
    return _err(503, drive.DRIVE_DOWN)


@eventphotos_bp.route('/api/photo-uploads/<uid>/status', methods=['POST'])
def upload_status(uid):
    """How far Drive got ({received}); the resume point after a lost connection."""
    up, err = _my_upload(uid)
    if err:
        return err
    res = drive.session_status(up['session_uri'], up.get('size') or 0)
    if res['state'] == 'partial':
        return jsonify({'success': True, 'done': False, 'received': res['received']})
    if res['state'] == 'done':
        return _finished(uid, up, res['file'])
    if res['state'] == 'expired':
        drive._drop_session(uid, {'status': 'expired', 'updated_at': drive._now_iso()})
        return _err(410, 'This upload waited too long. Add the photo again.')
    drive.note_problem('Asking about upload %s failed: %s' % (uid, res.get('why')))
    return _err(503, drive.DRIVE_DOWN)


@eventphotos_bp.route('/api/photo-uploads/<uid>/done', methods=['POST'])
def upload_done(uid):
    """The browser finished sending. The session itself (never an id the
    browser names) says which file Drive made; the file is then checked
    (its bytes' own type, its size, the upload it carries) and becomes a
    photo, or goes to Drive's trash with the reason in words."""
    up, err = _my_upload(uid, need_open=False)
    if err:
        return err
    if up.get('status') == 'done' and up.get('drive_file_id'):
        row = drive.photo_row(up['drive_file_id'])
        if row:
            return jsonify({'success': True, 'done': True, 'received': int(up.get('size') or 0), 'photo': public_photo(row)})
    if up.get('status') in ('rejected',):
        return _err(400, up.get('refusal') or drive.NOT_MEDIA)
    if up.get('status') in ('cancelled', 'expired'):
        return _err(409, 'That upload was stopped, so the photo was not added.')
    if not drive.connected():
        return _err(503, drive.DRIVE_DOWN)
    return _finished(uid, up)


@eventphotos_bp.route('/api/photo-uploads/<uid>/cancel', methods=['POST'])
def upload_cancel(uid):
    """Stop one upload. Drive makes a file only when its last byte lands, so a
    stopped upload never appears; one that lands anyway is trashed by the sync."""
    up, err = _my_upload(uid, need_open=False)
    if err:
        return err
    if up.get('status') == 'done':
        return _err(409, 'That photo is already in. Delete it from the photo instead.')
    if up.get('status') == 'open':
        drive.cancel_session(up.get('session_uri'))
        drive._drop_session(uid, {'status': 'cancelled', 'updated_at': drive._now_iso()})
    return jsonify({'success': True})


@eventphotos_bp.route('/api/photo-uploads/<uid>/direct-failed', methods=['POST'])
def upload_direct_failed(uid):
    """The browser's PUT to Drive failed at the network level (the CORS
    signature): this upload carries on through the relay, and three such
    failures within an hour send every upload through it."""
    up, err = _my_upload(uid)
    if err:
        return err
    try:
        drive._uploads_ref(uid).update({'mode': 'relay'})
    except Exception:
        pass
    return jsonify({'success': True, 'mode': 'relay', 'upload_mode': drive.record_direct_failure()})


# ---------------------------------------------------------------------------
# one photo
# ---------------------------------------------------------------------------
@eventphotos_bp.route('/api/event-photos/<pid>', methods=['GET'])
def get_photo(pid):
    row, ev, err = load_photo(pid)
    if err:
        return err
    me = _email()
    mod = can_remove(ev) if ev else _true_admin()
    out = {'success': True, 'photo': public_photo(row, me, mod),
           'event': {'id': (ev or {}).get('id') or '', 'name': (ev or {}).get('name') or '', 'start': (ev or {}).get('start') or ''},
           'can_delete': row.get('status') == 'live' and me == (row.get('uploader_email') or ''),
           'can_remove': row.get('status') == 'live' and mod,
           'can_restore': _can_restore(row, ev)}
    if _true_admin() and drive.connected():
        out['drive_url'] = drive.file_url(row['id'])
    if mod:
        out['history'] = row.get('history') or []
    return jsonify(out)


def _can_restore(row, ev):
    if row.get('status') != 'removed':
        return False
    if ev and can_remove(ev):
        return True
    return (row.get('removed_kind') == 'deleted' and (row.get('removed_by') or '') == _email()
            and time.time() < drive._epoch(row.get('undo_until')))


def _cache_headers(resp):
    resp.headers['Cache-Control'] = 'private, max-age=86400, immutable'
    resp.headers['X-Content-Type-Options'] = 'nosniff'
    return resp


def _disposition(kind, name):
    ascii_name = re.sub(r'[^A-Za-z0-9._ -]', '_', name or 'photo')[:150] or 'photo'
    return '%s; filename="%s"; filename*=UTF-8\'\'%s' % (kind, ascii_name, quote(name or 'photo', safe=''))


def _original(row, attachment):
    r, err = drive.stream_original(row['id'], None if attachment else request.headers.get('Range'))
    if r is None:
        drive._log('[DRIVE] streaming %s failed: %s' % (row['id'], err))
        return _err(503, "This photo can't be shown right now.")
    if r.status_code == 416:
        r.close()
        return Response(status=416, headers={'Content-Range': r.headers.get('Content-Range') or ''})
    headers = {'Content-Type': row.get('mime') or 'application/octet-stream', 'Accept-Ranges': 'bytes',
               'Content-Disposition': _disposition('attachment' if attachment else 'inline', row.get('name'))}
    for h in ('Content-Length', 'Content-Range'):
        if r.headers.get(h):
            headers[h] = r.headers[h]

    def body():
        try:
            for part in r.iter_content(65536):
                if part:
                    yield part
        finally:
            r.close()
    resp = Response(stream_with_context(body()), status=r.status_code, headers=headers, direct_passthrough=True)
    if attachment:
        resp.headers['X-Content-Type-Options'] = 'nosniff'
        resp.headers['Cache-Control'] = 'private, no-store'
        return resp
    return _cache_headers(resp)


@eventphotos_bp.route('/api/event-photos/<pid>/media', methods=['GET'])
def photo_media(pid):
    """?size=tile (480 px) | view (2048 px) | orig (the untouched file, Range
    supported). Cached by browsers for a day under the versioned URL."""
    row, ev, err = load_photo(pid)
    if err:
        return err
    if row.get('status') == 'gone':
        return _err(410, 'Drive no longer holds this photo.')
    if not drive.connected():
        return _err(503, "This photo can't be shown right now.")
    size = request.args.get('size') or 'tile'
    if size == 'orig':
        return _original(row, False)
    if size not in ('tile', 'view'):
        return _err(400, 'Pick a tile, view or original size.')
    got = drive.fetch_thumb(row, size)
    if not got or got[0] is None:
        return _err(404, 'Drive is still preparing this photo.', preparing=True)
    resp = Response(got[0], mimetype=got[1])
    return _cache_headers(resp)


@eventphotos_bp.route('/api/event-photos/<pid>/download', methods=['GET'])
def photo_download(pid):
    """The untouched original as a download, under its own name."""
    row, ev, err = load_photo(pid)
    if err:
        return err
    if row.get('status') == 'gone':
        return _err(410, 'Drive no longer holds this photo.')
    if not drive.connected():
        return _err(503, "This photo can't be downloaded right now.")
    return _original(row, True)


def _write_drive_then_row(row, trashed, extra_props, patch, what):
    """Drive first (stamped with the next revision, so the sync knows its own
    echo), then the row. Returns an error response or None."""
    rev = int(row.get('rev') or 1) + 1
    props = {'bs_rev': str(rev)}
    props.update(extra_props or {})
    f, err = (drive.trash if trashed else drive.untrash)(row['id'], props)
    if err:
        if ' 404' in err or 'answered 404' in err:
            drive._photo_ref(row['id']).set({'status': 'gone', 'rev': rev, 'updated_at': drive._now_iso(),
                                            'history': drive._history(row, 'Deleted for good in Drive.', where='drive')}, merge=True)
            drive.bump_rev(row.get('event_id'))
            return _err(410, 'Drive no longer holds this photo.')
        drive.note_problem('Changing photo %s failed: %s' % (row['id'], err))
        return _err(503, drive.CHANGE_DOWN)
    patch = dict(patch, rev=rev, updated_at=drive._now_iso(), history=drive._history(row, what, _email(), _name()))
    drive._photo_ref(row['id']).set(patch, merge=True)
    drive.bump_rev(row.get('event_id'))
    return None


@eventphotos_bp.route('/api/event-photos/<pid>', methods=['DELETE'])
def delete_photo(pid):
    """The uploader deletes their own photo: it goes to Drive's trash and
    leaves the event for everyone, with 10 seconds to Undo."""
    row, ev, err = load_photo(pid)
    if err:
        return err
    if (row.get('uploader_email') or '') != _email():
        return _err(403, 'Only the person who added a photo can delete it.')
    if row.get('status') != 'live':
        return _err(409, 'That photo was already taken down.')
    if not drive.connected():
        return _err(503, drive.CHANGE_DOWN)
    until = (datetime.now(drive._CHICAGO) + timedelta(seconds=drive.UNDO_SECONDS)).isoformat()
    bad = _write_drive_then_row(row, True, {'bs_del': '1'}, {
        'status': 'removed', 'removed_kind': 'deleted', 'removed_by': _email(), 'removed_by_name': _name(),
        'removed_where': 'app', 'removed_at': drive._now_iso(), 'removed_reason': '', 'undo_until': until},
        'Deleted by %s.' % (_name() or 'the person who added it'))
    if bad:
        return bad
    return jsonify({'success': True, 'undo_until': until})


@eventphotos_bp.route('/api/event-photos/<pid>/restore', methods=['POST'])
def restore_photo(pid):
    """Bring a removed photo back while Drive still holds it in its trash:
    true admins and a group event's admins any time, the uploader through the
    10-second Undo of their own delete."""
    row, ev, err = load_photo(pid)
    if err:
        # The uploader's own deleted photo is not visible to them any more,
        # but their Undo must still reach it.
        r2 = drive.photo_row(pid) if re.fullmatch(r'[A-Za-z0-9_-]{1,128}', pid or '') else None
        if not (r2 and r2.get('status') == 'removed' and (r2.get('removed_by') or '') == _email()
                and r2.get('removed_kind') == 'deleted'):
            return err
        row, ev = r2, None
        ev_mod = _deps.get('events')
        try:
            ev = ev_mod.resolve_corner(row.get('event_id') or '') if ev_mod else None
        except Exception:
            ev = None
        if not ev or not _visible(ev):
            return _err(404, NOT_FOUND_PHOTO)
    if row.get('status') == 'gone':
        return _err(410, "Drive no longer holds this photo, so it can't come back.")
    if row.get('status') != 'removed':
        return _err(409, 'That photo is already up.')
    if not _can_restore(row, ev):
        if row.get('removed_kind') == 'deleted' and (row.get('removed_by') or '') == _email():
            return _err(403, 'The moment to undo has passed. An admin can still bring the photo back.')
        return _err(403, 'Only admins can bring back a photo that was taken down.')
    if not drive.connected():
        return _err(503, drive.CHANGE_DOWN)
    who = _name() or 'an admin'
    what = 'Brought back by %s.' % who if row.get('removed_kind') != 'deleted' or (row.get('removed_by') or '') != _email() \
        else 'Undone by %s.' % who
    bad = _write_drive_then_row(row, False, {'bs_rm': None, 'bs_del': None}, {
        'status': 'live', 'removed_kind': '', 'removed_by': '', 'removed_by_name': '', 'removed_where': '',
        'removed_at': '', 'removed_reason': '', 'undo_until': ''}, what)
    if bad:
        return bad
    return jsonify({'success': True, 'photo': public_photo(dict(drive.photo_row(pid) or row, id=pid))})


@eventphotos_bp.route('/api/event-photos/<pid>/remove', methods=['POST'])
def remove_photo(pid):
    """Take a photo down (moderation): {reason, note}. True admins, and a
    group event's own admins. The uploader is told who and why."""
    row, ev, err = load_photo(pid)
    if err:
        return err
    if not ev or not can_remove(ev):
        return _err(403, "Only admins can take down someone else's photo.")
    if row.get('status') != 'live':
        return _err(409, 'That photo was already taken down.')
    data = request.get_json(silent=True) or {}
    reason = data.get('reason') if data.get('reason') in REMOVAL_REASONS else ''
    if not reason:
        return _err(400, 'Pick a reason for taking the photo down.')
    note = clean_str(data.get('note'), NOTE_MAX)
    if reason == 'Something else' and not note:
        return _err(400, 'Say why in a few words.')
    said = note if reason == 'Something else' else reason
    said = said.rstrip()
    said_sentence = said if said[-1:] in '.!?' else said + '.'
    if not drive.connected():
        return _err(503, drive.CHANGE_DOWN)
    me, who = _email(), _name() or 'an admin'
    bad = _write_drive_then_row(row, True, {'bs_rm': me[:110]}, {
        'status': 'removed', 'removed_kind': 'taken_down', 'removed_by': me, 'removed_by_name': who,
        'removed_where': 'app', 'removed_at': drive._now_iso(), 'removed_reason': said, 'undo_until': ''},
        'Taken down by %s. The reason given: %s' % (who, said_sentence))
    if bad:
        return bad
    notify = _deps.get('notify')
    if notify and row.get('uploader_email'):
        try:
            notify(row['uploader_email'], 'photo_removed',
                   'Your photo was taken down from %s by %s. The reason given: %s' % (ev.get('name') or 'an event', who, said_sentence),
                   None, link='event:' + ev['id'], group_id=ev.get('group_id') or None)
        except Exception as e:
            drive._log('[DRIVE] telling the uploader about a takedown failed: %r' % e)
    return jsonify({'success': True})


# ---------------------------------------------------------------------------
# the admin desk: status, the connection check, a new folder, Google's pings
# ---------------------------------------------------------------------------
@eventphotos_bp.route('/api/drive/status', methods=['GET'])
def drive_status():
    if not _platform_admin():
        return _err(403, 'Only platform admins can see how event photo folders stand.')
    if not drive._db():
        return _err(503, STORAGE_DOWN)
    return jsonify(dict(drive.status(), success=True))


@eventphotos_bp.route('/api/drive/check', methods=['POST'])
def drive_check():
    """Check the connection: every step in words, plus a 1 KiB test upload the
    browser sends straight to Drive (then /api/drive/check/<id>/done)."""
    if not _true_admin():
        return _err(403, 'Only admins can check the Google Drive connection.')
    if not drive._db():
        return _err(503, STORAGE_DOWN)
    if not drive.connected():
        return _err(503, NOT_CONNECTED)
    steps, probe = drive.check_start(_origin(), _public_base(), _email())
    return jsonify({'success': True, 'steps': steps, 'probe': probe})


@eventphotos_bp.route('/api/drive/check/<uid>/done', methods=['POST'])
def drive_check_done(uid):
    """{ok: true} when the browser's PUT of the test file worked, {ok: false}
    when it failed at the network level; the server then proves the relay."""
    if not _true_admin():
        return _err(403, 'Only admins can check the Google Drive connection.')
    if not drive.connected():
        return _err(503, NOT_CONNECTED)
    if not re.fullmatch(r'chk[0-9a-f]{24}', uid or ''):
        return _err(404, 'That check was not found.')
    data = request.get_json(silent=True) or {}
    mode, steps = drive.check_finish(uid, data.get('ok') is True)
    if steps is None:
        return _err(404, 'That check was not found.')
    return jsonify({'success': True, 'mode': mode, 'steps': steps})


@eventphotos_bp.route('/api/drive/folders/<eid>', methods=['POST'])
def drive_new_folder(eid):
    """Make a new photo folder for an occurrence whose folder went to Drive's trash."""
    if not _true_admin():
        return _err(403, 'Only admins can make a photo folder.')
    ev, err = _corner(eid)
    if err:
        return err
    if not drive.connected():
        return _err(503, NOT_CONNECTED)
    state = drive.adding_state(ev)
    if state in ('milestone', 'cancelled'):
        return _err(400, drive.not_open_words(ev, state))
    fid, ferr = drive.ensure_occurrence_folder(ev, force_new=bool(drive.photo_summary(ev)['folder_state'] == 'missing'))
    if not fid:
        return _err(503, drive.CHANGE_DOWN)
    drive.bump_rev(ev['id'])
    return jsonify({'success': True, 'folder_url': drive.folder_url(fid)})


@eventphotos_bp.route('/api/drive/notify', methods=['POST'])
def drive_notify():
    """Google's change notification (only when BriteSide runs on HTTPS). The
    body is always empty; the channel token proves it is ours. It only moves
    the sync along; the minute job is the guarantee."""
    if not drive._db() or not drive.channel_token_ok(request.headers.get('X-Goog-Channel-Token')):
        return _err(401, 'Unknown channel.')
    if (request.headers.get('X-Goog-Resource-State') or '') != 'sync':
        try:
            drive.sync_if_due()
        except Exception as e:
            drive._log('[DRIVE] the push sync failed: %r' % e)
    return Response(status=200)
