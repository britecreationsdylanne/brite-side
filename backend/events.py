"""Events, reminders and company milestones (D4-04, D4-06, D4-08, D4-09).

- Events: created by platform admins (editors and leaders). Everyone sees the
  list; an event may belong to a group, in which case its corner (the posts
  tagged with it) is visible to that group's members only. Each event has a
  tag `#<slug>`: any post whose text carries the tag, or that is posted from
  the event page, joins the corner.
- Reminders: platform admins send a reminder to everyone, a group, or named
  people, with a title, a body, an optional image and an optional linked
  event. They sit in a Reminders card on the feed (general feed: every
  reminder aimed at the viewer; group feed: that group's) and arrive as a
  notification too.
- Milestones: company anniversaries (formation, LLC to Inc, ...) set by
  platform admins; celebrated on the day by a system post from the seeder
  and listed on the Events page.

Documents: `events/{id}`, `reminders/{auto}`, `milestones/{auto}`.
"""
import re

from flask import Blueprint, jsonify, request

from backend.common import as_int, clean_str

events_bp = Blueprint('events', __name__)
_deps = {}   # firestore_client, get_current_user, now_iso, safe_print, groups (module), notify, list_employees

EVENTS = 'events'
REMINDERS = 'reminders'
MILESTONES = 'milestones'


def _db():
    return _deps.get('firestore_client')


def _user():
    return _deps['get_current_user']() or {}


def _email():
    return (_user().get('email') or '').strip().lower()


def _now():
    return _deps['now_iso']()


def _log(t):
    _deps['safe_print'](t)


def _admin():
    g = _deps.get('groups')
    return bool(g and g.is_platform_admin())


def _no_db():
    return jsonify({'success': False, 'error': 'Events are temporarily unavailable'}), 503


SMALL_WORDS = {'a', 'an', 'and', 'as', 'at', 'but', 'by', 'for', 'in', 'nor',
               'of', 'on', 'or', 'so', 'the', 'to', 'up', 'yet', 'via', 'with'}


def title_case(name):
    """Dove's capitalization rule: every word capitalized except connecting
    words in the middle ("Move to the Loop Office", "BriteCo Is Founded").
    Words the author already wrote with inner capitals (BriteCo, LLC) keep them."""
    words = (name or '').split()
    out = []
    for i, w in enumerate(words):
        if any(c.isupper() for c in w[1:]):
            out.append(w if w[0].isupper() or not w[0].isalpha() else w[0].upper() + w[1:])
        elif w.lower() in SMALL_WORDS and 0 < i < len(words) - 1:
            out.append(w.lower())
        else:
            out.append(w[0].upper() + w[1:] if w and w[0].isalpha() else w)
    return ' '.join(out)


def slug(name):
    return re.sub(r'[^a-z0-9]+', '-', (name or '').lower()).strip('-')[:40]


def tag_for(name):
    """The event's #tag is the event name itself with spaces and punctuation
    removed, case kept (D4-09: 'exactly as the event name'): 'All-hands
    September' -> '#AllhandsSeptember'. Matching is case-insensitive."""
    return '#' + re.sub(r'[^A-Za-z0-9]+', '', name or '')[:40]


def _iso_date(value):
    v = clean_str(value, 25)
    return v if re.fullmatch(r'\d{4}-\d{2}-\d{2}(T\d{2}:\d{2}(:\d{2})?)?', v) else ''


def _my_groups():
    g = _deps.get('groups')
    return set(g.groups_for(_email())) if g else set()


def _visible_corner(ev):
    gid = ev.get('group_id') or ''
    return (not gid) or gid in _my_groups() or _admin()


def _fmt(ev, viewer):
    ev = dict(ev)
    ev['can_view_corner'] = _visible_corner(ev)
    ev['is_admin'] = _admin()
    return ev


def list_events_raw():
    out = []
    for snap in _db().collection(EVENTS).stream():
        d = snap.to_dict() or {}
        d['id'] = snap.id
        if d.get('status', 'active') == 'active':
            out.append(d)
    out.sort(key=lambda e: e.get('start', ''))
    return out


def _milestone_corners():
    """Milestones are corners too (D6-29): each carries a #tag and gathers
    the posts that greet it, visible to everyone."""
    out = []
    for snap in _db().collection(MILESTONES).stream():
        d = snap.to_dict() or {}
        out.append({'id': 'ms-' + snap.id, 'name': d.get('title') or '',
                    'tag': d.get('tag') or tag_for(d.get('title') or ''),
                    'description': d.get('description') or '',
                    'start': '', 'end': '', 'location': '', 'group_id': '',
                    'milestone': True, 'month': d.get('month'), 'day': d.get('day'), 'year': d.get('year')})
    return out


def resolve_corner(eid):
    """An event id or a milestone pseudo-id (ms-<id>) -> the corner dict."""
    if not _db():
        return None
    if eid.startswith('ms-'):
        for m in _milestone_corners():
            if m['id'] == eid:
                return m
        return None
    snap = _db().collection(EVENTS).document(eid).get()
    if not snap.exists:
        return None
    d = snap.to_dict() or {}
    d['id'] = snap.id
    return d


def event_tags_in(text):
    """Event and milestone slugs mentioned as #tags in a text (for corners)."""
    if not _db():
        return []
    found = set(m.lower() for m in re.findall(r'#([A-Za-z0-9][A-Za-z0-9-]{1,40})', text or ''))
    if not found:
        return []
    pool = list_events_raw() + _milestone_corners()
    return [e['id'] for e in pool if (e.get('tag') or '').lstrip('#').lower() in found or e['id'] in found]


@events_bp.route('/api/events', methods=['GET'])
def list_events():
    if not _db():
        return _no_db()
    try:
        viewer = _email()
        evs = [_fmt(e, viewer) for e in list_events_raw()]
        ms = []
        for snap in _db().collection(MILESTONES).stream():
            d = snap.to_dict() or {}
            d['id'] = snap.id
            ms.append(d)
        ms.sort(key=lambda m: (as_int(m.get('month')), as_int(m.get('day'))))
        return jsonify({'success': True, 'events': evs, 'milestones': ms, 'is_admin': _admin()})
    except Exception as e:
        _log(f'[EVENTS] list error: {e}')
        return jsonify({'success': False, 'error': 'Something went wrong on our side. The team has the details.'}), 500


def _my_admin_groups():
    """Group ids the caller administers (group admins create events for their
    own groups; platform admins for any)."""
    g = _deps.get('groups')
    if not g:
        return []
    out = []
    employees = g._employees()
    email = _email()
    for gid in g.groups_for(email):
        doc = g._load_group(gid)
        if doc and email in (g.enrich(doc, employees, email).get('admins') or []):
            out.append(gid)
    return out


@events_bp.route('/api/events', methods=['POST'])
def create_event():
    """Platform admins create any event; a group admin creates events whose
    corner belongs to a group they administer. Fields: {name, description,
    start, end, location, group_id, in_person, zoom, room}. The name is
    Title-Cased on save (Dove's capitalization rule)."""
    if not _db():
        return _no_db()
    data = request.get_json(silent=True) or {}
    gid = clean_str(data.get('group_id'), 80).lower()
    if not _admin():
        if not (gid and gid in _my_admin_groups()):
            return jsonify({'success': False, 'error': 'Platform admins create company events; group admins create events for their own groups (pick the group under "Corner visible to")'}), 403
    name = title_case(clean_str(data.get('name'), 80))
    if len(name) < 3 or not slug(name):
        return jsonify({'success': False, 'error': 'Give the event a name (3 characters or more)'}), 400
    start = _iso_date(data.get('start'))
    if not start:
        return jsonify({'success': False, 'error': 'start must be YYYY-MM-DD or YYYY-MM-DDTHH:MM'}), 400
    eid = slug(name)
    if _db().collection(EVENTS).document(eid).get().exists:
        return jsonify({'success': False, 'error': 'An event with that name already exists'}), 409
    room = data.get('room') if data.get('room') in ('', 'main', 'marketing') else ''
    doc = {
        'name': name, 'tag': tag_for(name), 'description': clean_str(data.get('description'), 1000),
        'start': start, 'end': _iso_date(data.get('end')), 'location': clean_str(data.get('location'), 120),
        'group_id': gid, 'created_by': _email(), 'created_by_name': _user().get('name') or _email(),
        'created_at': _now(), 'status': 'active',
        'in_person': bool(data.get('in_person')), 'zoom': bool(data.get('zoom')), 'room': room,
    }
    # Google Calendar (D5): fully wired - the moment the Google credential is
    # on the server this books the calendar invite (company calendar +
    # distribution groups, or the creator's calendar + group members), checks
    # the conference room and asks for the Zoom link. Until then the intent
    # is stored on the event and shown as "goes out when Google is connected".
    sync = _deps.get('calendar_event_sync')
    if sync:
        try:
            doc['calendar'] = sync(doc)
        except Exception as e:
            # The calendar side never blocks the event itself (D7-21).
            _log(f'[EVENTS] calendar sync failed, event kept: {e}')
            doc['calendar'] = {'status': 'waiting: calendar sync hit an error; it retries when Google is connected'}
    try:
        _db().collection(EVENTS).document(eid).set(doc)
        g_aud = _deps.get('groups')
        if g_aud:
            g_aud.log_action(gid or 'platform', 'event_created', name)
        doc['id'] = eid
        return jsonify({'success': True, 'event': _fmt(doc, _email())})
    except Exception as e:
        _log(f'[EVENTS] create error: {e}')
        return jsonify({'success': False, 'error': 'Something went wrong on our side. The team has the details.'}), 500


@events_bp.route('/api/events/<eid>', methods=['GET'])
def get_event(eid):
    if not _db():
        return _no_db()
    d = resolve_corner(eid)
    if not d:
        return jsonify({'success': False, 'error': 'Event not found'}), 404
    return jsonify({'success': True, 'event': _fmt(d, _email())})


@events_bp.route('/api/events/<eid>', methods=['DELETE'])
def cancel_event(eid):
    if not _db():
        return _no_db()
    if not _admin():
        return jsonify({'success': False, 'error': 'Admin access required'}), 403
    ref = _db().collection(EVENTS).document(eid)
    if not ref.get().exists:
        return jsonify({'success': False, 'error': 'Event not found'}), 404
    ref.update({'status': 'cancelled', 'cancelled_by': _email(), 'cancelled_at': _now()})
    g_aud = _deps.get('groups')
    if g_aud:
        g_aud.log_action('platform', 'event_cancelled', eid)
    return jsonify({'success': True})


# ---------------------------------------------------------------- reminders ----

@events_bp.route('/api/reminders/<rid>/ack', methods=['POST'])
def ack_reminder(rid):
    """One-click acknowledgement (only when the sender asked for it). The
    sender is notified and sees who has and has not, inside the reminder."""
    if not _db():
        return _no_db()
    email = _email()
    ref = _db().collection(REMINDERS).document(rid)
    snap = ref.get()
    if not snap.exists:
        return jsonify({'success': False, 'error': 'Reminder not found'}), 404
    d = snap.to_dict() or {}
    if not d.get('ack_requested'):
        return jsonify({'success': False, 'error': 'This reminder does not ask for acknowledgements'}), 400
    acks = d.get('acks') or {}
    key = email.replace('.', '_')
    if key not in acks:
        acks[key] = _now()
        ref.update({'acks': acks})
        notify = _deps.get('notify')
        if notify and d.get('created_by'):
            notify(d['created_by'], 'reminder', f'{_user().get("name") or email} acknowledged "{d.get("title")}".', None, link='view:feed')
    return jsonify({'success': True})


@events_bp.route('/api/reminders', methods=['GET'])
def list_reminders():
    """Reminders aimed at the viewer (everyone / their groups / them by name);
    `?group=<id>` narrows to that group's reminders."""
    if not _db():
        return _no_db()
    viewer = _email()
    group = (request.args.get('group') or '').strip().lower()
    mine = _my_groups()
    out = []
    for snap in _db().collection(REMINDERS).stream():
        d = snap.to_dict() or {}
        d['id'] = snap.id
        aud = d.get('audience') or {}
        kind, ids = aud.get('type', 'all'), aud.get('ids') or []
        if group:
            if not (kind == 'group' and group in ids):
                continue
        else:
            if kind == 'group' and not (set(ids) & mine):
                continue
            if kind == 'people' and viewer not in ids:
                continue
        if d.get('expires') and d['expires'] < _now()[:10]:
            continue
        out.append(d)
    out.sort(key=lambda r: r.get('created_at', ''), reverse=True)
    return jsonify({'success': True, 'reminders': out[:20]})


@events_bp.route('/api/reminders', methods=['POST'])
def create_reminder():
    """Platform admins: {title, body, image (allowed media URL), event_id,
    audience: {type: all|group|people, ids: [..]}, expires (YYYY-MM-DD)}."""
    if not _db():
        return _no_db()
    if not _admin():
        return jsonify({'success': False, 'error': 'Admin access required'}), 403
    data = request.get_json(silent=True) or {}
    title = clean_str(data.get('title'), 120)
    if len(title) < 3:
        return jsonify({'success': False, 'error': 'Give the reminder a title'}), 400
    aud = data.get('audience') if isinstance(data.get('audience'), dict) else {'type': 'all'}
    kind = aud.get('type') if aud.get('type') in ('all', 'group', 'people') else 'all'
    ids = [i.strip().lower() for i in (aud.get('ids') or []) if isinstance(i, str)][:100] if kind != 'all' else []
    if kind != 'all' and not ids:
        return jsonify({'success': False, 'error': 'Pick at least one group or person'}), 400
    event_id = clean_str(data.get('event_id'), 60)
    ev = None
    if event_id:
        snap = _db().collection(EVENTS).document(event_id).get()
        if not snap.exists:
            return jsonify({'success': False, 'error': 'That event does not exist'}), 400
        ev = snap.to_dict() or {}
    image = clean_str(data.get('image'), 2000)
    if image and not (image.startswith('https://storage.googleapis.com/') or image.startswith('/static/') or image.startswith('data:image/')):
        image = ''
    doc = {
        'title': title, 'tag': tag_for(title), 'body': clean_str(data.get('body'), 1500), 'image': image,
        'event_id': event_id, 'event_name': (ev or {}).get('name', ''),
        'audience': {'type': kind, 'ids': ids}, 'expires': _iso_date(data.get('expires'))[:10],
        'ack_requested': bool(data.get('ack')), 'acks': {},
        'created_by': _email(), 'created_by_name': _user().get('name') or _email(), 'created_at': _now(),
    }
    try:
        _, ref = _db().collection(REMINDERS).add(doc)
        # Everyone in the audience gets a notification too.
        notify = _deps.get('notify')
        if notify:
            recipients = set()
            if kind == 'people':
                recipients = set(ids)
            else:
                g = _deps.get('groups')
                for e in _deps['list_employees']():
                    em = (e.get('email') or '').lower()
                    if not em or e.get('active') is False:
                        continue
                    if kind == 'all' or (g and set(g.groups_for(em)) & set(ids)):
                        recipients.add(em)
            for em in list(recipients)[:400]:
                notify(em, 'reminder', f'Reminder: {title}' + (f' - {doc["event_name"]}' if doc['event_name'] else ''), None,
                       link=('event:' + event_id) if event_id else 'view:feed')
        doc['id'] = ref.id
        return jsonify({'success': True, 'reminder': doc})
    except Exception as e:
        _log(f'[EVENTS] reminder error: {e}')
        return jsonify({'success': False, 'error': 'Something went wrong on our side. The team has the details.'}), 500


@events_bp.route('/api/reminders/<rid>', methods=['DELETE'])
def delete_reminder(rid):
    if not _db():
        return _no_db()
    if not _admin():
        return jsonify({'success': False, 'error': 'Admin access required'}), 403
    ref = _db().collection(REMINDERS).document(rid)
    if not ref.get().exists:
        return jsonify({'success': False, 'error': 'Reminder not found'}), 404
    ref.delete()
    return jsonify({'success': True})


# --------------------------------------------------------------- milestones ----

@events_bp.route('/api/milestones', methods=['POST'])
def create_milestone():
    """Platform admins: {title, month, day, year, description}."""
    if not _db():
        return _no_db()
    if not _admin():
        return jsonify({'success': False, 'error': 'Admin access required'}), 403
    data = request.get_json(silent=True) or {}
    title = title_case(clean_str(data.get('title'), 120))
    # every milestone is a corner with its own #tag (D6-29)
    month, day = as_int(data.get('month'), 1, 12), as_int(data.get('day'), 1, 31)
    if len(title) < 3 or not month or not day:
        return jsonify({'success': False, 'error': 'title, month (1-12) and day (1-31) are required'}), 400
    doc = {'title': title, 'month': month, 'day': day, 'year': as_int(data.get('year'), 1900, 2100) or None,
           'description': clean_str(data.get('description'), 600), 'created_by': _email(), 'created_at': _now()}
    _, ref = _db().collection(MILESTONES).add(doc)
    doc['id'] = ref.id
    return jsonify({'success': True, 'milestone': doc})


@events_bp.route('/api/milestones/<mid>', methods=['DELETE'])
def delete_milestone(mid):
    if not _db():
        return _no_db()
    if not _admin():
        return jsonify({'success': False, 'error': 'Admin access required'}), 403
    ref = _db().collection(MILESTONES).document(mid)
    if not ref.get().exists:
        return jsonify({'success': False, 'error': 'Milestone not found'}), 404
    ref.delete()
    return jsonify({'success': True})


def milestones_today(today):
    """For the seeder: milestones falling on `today` (a date)."""
    if not _db():
        return []
    out = []
    for snap in _db().collection(MILESTONES).stream():
        d = snap.to_dict() or {}
        if as_int(d.get('month')) == today.month and as_int(d.get('day')) == today.day:
            d['id'] = snap.id
            out.append(d)
    return out
