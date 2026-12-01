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

- Going and Interested (D78-1460): anyone who can see an event's corner
  says they are going, or interested, or neither. The counts and the first
  faces ride on every event payload, walled exactly like the corner, and a
  reply never sends a notification.
- Photo folders (D79-13): every occurrence of an event gets its own folder on
  BriteSide's shared Google Drive (backend/drive.py does the Drive work). An
  event stores its series key (series_key_for, the Events page's grouping
  rule held on the server); creating an event makes its folder, renaming or
  re-dating it moves or renames the folder, cancelling it notes the
  cancellation in the folder's description, and every event payload carries
  a `photos` summary. A Drive failure never blocks the event itself.

Documents: `events/{id}`, `reminders/{auto}`, `milestones/{auto}`,
`event_rsvps/{event id}:{digest of the address}`.
"""
import hashlib
import re
from datetime import date, datetime, timedelta, timezone

from flask import Blueprint, Response, g as _rq, has_request_context, jsonify, request

from backend.common import annual_date, as_int, chicago_gap_error, clean_str, media_url_ok
from backend.common import COVER_CHANGED_REFUSAL, COVER_FOCUS_REFUSAL, clean_cover_focus   # RC-A4 (requirements of 2026-10-16, 2.4): an event's cover has a position, as a profile's has
from backend.common import STORAGE_DOWN   # D79-18: the holidays route's storage sentence
from backend import holidays as holidays_mod   # D79-18: national holidays, one source
from backend.moderation import house_rules_refusal   # D78-2107
# D79-13: the series rule (which occurrences make one recurring gathering)
# lives on the server, in the Drive module that names the series folders,
# so the event doc, the photo feed's ?series= and the folder tree agree.
from backend.drive import series_key_for

events_bp = Blueprint('events', __name__)
_deps = {}   # firestore_client, get_current_user, now_iso, safe_print, groups (module), notify, list_employees,
             # calendar_event_sync, calendar_event_update (D79-37), calendar_event_cancel (D78-2155),
             # drive (D79-13: backend/drive.py, the event photo folders)

EVENTS = 'events'
REMINDERS = 'reminders'
MILESTONES = 'milestones'
# D78-1460: one row per person per event, {event_id, email, name, status,
# at}. The id is the event id and a digest of the address (never the address
# itself, the D78-386 rule), so a repeat reply lands on the same row.
RSVPS = 'event_rsvps'
RSVP_STATUSES = ('going', 'interested')
RSVP_FACES = 5

# D78-387: creating an event and editing one obey ONE set of limits. The two
# doors used to disagree (a description saved at 1000 characters came back
# cut to 600 the first time anyone touched the pencil, and a name could grow
# to 120 through the pencil that the create door capped at 80), so the
# numbers live here and both routes read them.
EV_NAME_MAX = 80
EV_DESCRIPTION_MAX = 1000
EV_LOCATION_MAX = 120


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


def _per_request(name, compute):
    """D78-1924: who the viewer is does not change inside one request, so
    their hats and their groups are worked out once per request and reused.
    Listing the events or a calendar month used to ask the groups
    collection again for every group event, and for every day a run
    covers (a month with six group events read it fifteen times). Keyed
    by the signed-in address; outside a request (the seeder) it is simply
    computed."""
    if not has_request_context():
        return compute()
    memo = getattr(_rq, '_events_memo', None)
    if memo is None:
        memo = {}
        _rq._events_memo = memo
    key = (name, _email())
    if key not in memo:
        memo[key] = compute()
    return memo[key]


def _admin():
    """The ORGANIZING hat (editors, leaders, explicit grants): company events,
    milestones and reminders. Never a door into a group's own corner - that is
    _true_admin() or membership (the D78-010 sweep of the leader-hat class)."""
    g = _deps.get('groups')
    return _per_request('admin', lambda: bool(g and g.is_platform_admin()))


def _true_admin():
    """Moderation sight and power over GROUP-scoped things: editors and
    explicit platform_admin_override grants only, never a mere title-leader
    (the D78-010 sweep of the leader-hat class)."""
    g = _deps.get('groups')
    return _per_request('true_admin', lambda: bool(g and g.is_true_admin()))


def _no_db():
    return jsonify({'success': False, 'error': 'Events are temporarily unavailable.'}), 503   # D78-1929


def _drive_step(what, ev, call):
    """D79-13: one best-effort Drive step after an event write. Like the
    calendar invite (D7-21) it never blocks or undoes the event: the Drive
    module answers failures as an error string, and anything it raises is
    logged here and swallowed. Returns the step's (value, error)."""
    dm = _deps.get('drive')
    if not dm or not dm.connected():
        return None, 'not connected'
    try:
        return call(dm, ev) if callable(call) else getattr(dm, call)(ev)
    except Exception as e:
        _log(f'[EVENTS] the photo folder step ({what}) failed, the event is kept: {e!r}')
        return None, repr(e)


def _describe_folder(dm, ev):
    """D79-13: a renamed event's folder description names it anew ("Photos
    from <name> (<day>). Added by people through BriteSide."), leaving the
    folder's own name alone. (ok, error)"""
    fid = ev.get('drive_folder_id') or dm.live_folder_for(ev['id'])
    if not fid:
        return False, 'no folder yet'
    _f, err = dm.update_file(fid, {'description': dm._occurrence_words(ev, (ev.get('status') or 'active') != 'active')})
    if err:
        dm.note_problem('Describing the photo folder of %s failed: %s' % (ev['id'], err))
    return not err, err


def _photos_moved(eid):
    """D79-13: something an open event page shows about its photos changed
    (adding opened or closed), so the photo revision moves and the page's
    15-second poll redraws. Only when Drive is connected; never blocks."""
    dm = _deps.get('drive')
    if not dm or not dm.connected():
        return
    try:
        dm.bump_rev(eid)
    except Exception as e:
        _log(f'[EVENTS] moving the photo revision failed (non-fatal): {e!r}')


def series_events(key):
    """D79-13: every event of one recurring gathering (any status, never a
    milestone), newest start first, for the photo feed's ?series=. Events
    saved before the key was stored are judged by their name."""
    key = series_key_for(key) if key else ''
    if not key or not _db():
        return []
    out = []
    for snap in _db().collection(EVENTS).stream():
        d = snap.to_dict() or {}
        if (d.get('series_key') or series_key_for(d.get('name'))) == key:
            d['id'] = snap.id
            out.append(d)
    out.sort(key=lambda e: (e.get('start') or '', e['id']), reverse=True)
    return out


def group_events(gid):
    """D79-13: the events whose corner belongs to one group (any status), so
    the group's gallery carries the photos added to its own events."""
    if not gid or not _db():
        return []
    out = []
    for snap in _db().collection(EVENTS).where('group_id', '==', gid).stream():
        d = snap.to_dict() or {}
        d['id'] = snap.id
        out.append(d)
    return out


SMALL_WORDS = {'a', 'an', 'and', 'as', 'at', 'but', 'by', 'for', 'in', 'nor',
               'of', 'on', 'or', 'so', 'the', 'to', 'up', 'yet', 'via', 'with'}


def title_case(name):
    """The capitalization requirement: every word capitalized except connecting
    words in the middle ("Move to the Loop Office", "BriteCo Is Founded").
    Words the author already wrote with inner capitals (BriteCo, LLC) keep them."""
    words = (name or '').split()
    out = []
    for i, w in enumerate(words):
        if any(c.isupper() for c in w[1:]):
            # D78-1028: a word with an inner capital stays exactly as written,
            # its first letter included, so 'iPhone' and 'eBay' survive
            # instead of turning into 'IPhone' and 'EBay'.
            out.append(w)
        elif w.lower() in SMALL_WORDS and 0 < i < len(words) - 1:
            out.append(w.lower())
        else:
            out.append(w[0].upper() + w[1:] if w and w[0].isalpha() else w)
    return ' '.join(out)


def _name_digest(name):
    """D78-1023: a short, stable fingerprint of a name, for names written in
    a script the id and the #tag cannot carry."""
    return hashlib.sha1((name or '').encode('utf-8')).hexdigest()[:8]


def slug(name):
    s = re.sub(r'[^a-z0-9]+', '-', (name or '').lower()).strip('-')[:40]
    if re.search(r'[a-z]', s) or not has_word(name):
        return s
    # D78-1023: a name with no Latin letter ('حفلة النهاية 2027') used to
    # collapse to its digits alone, so two different events both became
    # '2027' and the second was refused as a duplicate. Such a name keeps
    # its digits and gains a fingerprint of the whole name. A name that
    # already has a Latin letter is untouched, so no existing id moves.
    return ('event-' + (s[:22] + '-' if s else '') + _name_digest(name))[:40]


def tag_for(name):
    """The event's #tag is the event name itself with spaces and punctuation
    removed, case kept (D4-09: 'exactly as the event name'): 'All-hands
    September' -> '#AllhandsSeptember'. Matching is case-insensitive.
    D78-1023: a name with no Latin letter gets '#Event', its digits and the
    name's fingerprint, never a bare '#2027' that any year would share."""
    t = re.sub(r'[^A-Za-z0-9]+', '', name or '')[:40]
    if re.search(r'[A-Za-z]', t) or not has_word(name):
        return '#' + t
    return '#' + ('Event' + t[:22] + _name_digest(name))[:40]


def has_word(name):
    """D78-1023: true when a name holds at least one letter or digit in any
    script, so '!!!' is refused while an Arabic or Japanese name is not."""
    return any(ch.isalnum() for ch in (name or ''))


def _iso_date(value):
    """A day, or a day and a time: 'YYYY-MM-DD' or 'YYYY-MM-DDTHH:MM'
    (seconds tolerated). D78-388: the shape alone was never enough - the
    value is parsed for real, so 30 February and a 13th month are refused
    at the door instead of being stored and then taking the whole Events
    page down for everyone who opens it."""
    v = clean_str(value, 25)
    if not re.fullmatch(r'\d{4}-\d{2}-\d{2}(T\d{2}:\d{2}(:\d{2})?)?', v):
        return ''
    try:
        datetime.fromisoformat(v)
    except ValueError:
        return ''
    return v


def _bad_date(field):
    """D78-388: the one refusal both event doors speak when a date will not
    read. The person meets it inside the event form, so it says what to do,
    never a field name or a storage format (D78-381's wording, kept)."""
    which = 'start' if field == 'start' else 'end'
    return jsonify({'success': False,
                    'error': 'Pick a date and a time for the event %s.' % which}), 400


def _ends_before_start(start, end):
    """D78-389: true when the event would end before it begins. Two days
    compare as days; a time only decides when both ends carry one."""
    if not (start and end):
        return False
    if start[:10] != end[:10]:
        return end[:10] < start[:10]
    if len(start) > 10 and len(end) > 10:
        return end[11:16] < start[11:16]
    return False


def _ends_before_start_error():
    return jsonify({'success': False, 'error': 'The event ends before it starts. Check the two dates.'}), 400


# CAL-FORMS (D42-27, Required: entries edit where they live, in the same form,
# prefilled): the conference rooms an event may book, read by both event
# doors (connectors.ROOM_CALENDARS holds each one's Google resource).
EV_ROOMS = ('main', 'marketing')
EV_GROUP_REFUSAL = 'Platform admins create company events, and group admins create events for their own groups. Pick your group under "Corner visible to".'   # D78-1929, the create door's sentence


def _room_of(value):
    """CAL-FORMS: the conference room an event door was given, read the same
    way by create and by edit (D78-387: one set of rules for both doors).
    Missing, null or empty is no room (''); 'main' and 'marketing' are the
    rooms; anything else is refused in words, never quietly blanked (the
    D78-388 law; the create door used to drop it silently). Answers
    (room, None) or (None, refusal)."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return '', None
    if isinstance(value, str) and value.strip().lower() in EV_ROOMS:
        return value.strip().lower(), None
    return None, (jsonify({'success': False, 'error': 'Pick a conference room from the list.'}), 400)


def _group_choice_refusal(gid):
    """CAL-FORMS: the create door's checks for the corner's group, shared
    with the edit door that moves an event to another group: an event INSIDE
    a group is made by that group's own admins or a true admin, a company
    event by any platform admin (D78-010 sweep), and the group must exist and
    be live (D78-391). Answers the refusal, or None when the choice stands."""
    if gid:
        if not (_true_admin() or gid in _my_admin_groups()):
            return jsonify({'success': False, 'error': EV_GROUP_REFUSAL}), 403
        g_chk = _deps.get('groups')
        g_doc = g_chk._load_group(gid) if g_chk else None
        if not g_doc or (g_doc.get('status') or 'active') != 'active':
            return jsonify({'success': False, 'error': 'Pick a real group for the corner.'}), 400
        return None
    if not _admin():
        return jsonify({'success': False, 'error': EV_GROUP_REFUSAL}), 403
    return None


def _can_edit_event(ev):
    """D78-010 sweep: who may change an event. Over a GROUP's event the
    platform hat narrows to true admins and the group's own admins keep their
    power either way; a company event belongs to the organizing hat. D78-391:
    a group that was archived, declined or never existed degrades to a refusal,
    never to a 500."""
    g_mod = _deps.get('groups')
    gid = ev.get('group_id') or ''
    if (_true_admin() if gid else _admin()):
        return True
    return bool(gid and g_mod and _email() in ((g_mod.enrich(g_mod._load_group(gid) or {}, g_mod._employees(), _email()) or {}).get('admins') or []))


def _corner_holds_posts(eid, ev):
    """CAL-FORMS: true once any post sits in this event's corner: its id in a
    post's event_tags, or its #tag in the post's words (feed._in_corner, the
    rule the corner itself reads by). A scheduled post and a hidden one count,
    since each shows there in time or to its author. Once the corner holds a
    post, the group the event belongs to stays as it is: moving it would show
    those posts to people they were not written for, or hide them from people
    who saw them. A store fault answers True, so a group never moves on a read
    that failed."""
    try:
        from backend import feed as feed_mod
        tag = (ev.get('tag') or '').lstrip('#').lower()
        for snap in _db().collection(feed_mod.POSTS_COLLECTION).stream():
            if feed_mod._in_corner(snap.to_dict() or {}, eid, tag):
                return True
        return False
    except Exception as e:
        _log(f'[EVENTS] reading the corner\'s posts failed, its group stays: {e}')
        return True


def _real_month_day(month, day):
    """D78-1023: a yearly date has to exist in some year. 2000 was a leap
    year, so 29 February stays legal while 30 February and 31 April are
    refused (the milestone doors used to check the day against 31 alone)."""
    try:
        date(2000, int(month), int(day))
        return True
    except (TypeError, ValueError):
        return False


def _first_real_year(year, month, day):
    """D78-1025: the first year from `year` on in which the day exists, so a
    yearly rule never starts on a date like 29 February 2025."""
    for y in range(year, year + 8):
        try:
            date(y, month, day)
            return y
        except ValueError:
            continue
    return year


def _no_such_day_error():
    return jsonify({'success': False, 'error': 'That month does not have that day. Pick another day.'}), 400


def _milestone_year(value):
    """D78-1922: a milestone's first year, read the same way at both doors.
    Empty means no year (None). A year outside 1900 to 2100 is refused: the
    pencil used to store 99999 or -5, and the calendar feed then wrote a
    DTSTART no calendar app accepts, while create quietly dropped such a
    year instead of saying so. Answers (year, None) or (None, refusal)."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return None, None
    y = as_int(value.strip() if isinstance(value, str) else value, 1900, 2100)
    if isinstance(value, bool) or not y:
        return None, (jsonify({'success': False, 'error': 'Pick a first year from 1900 to 2100.'}), 400)
    return y, None


def _cancelled_event_error():
    """D78-2100: a cancelled event is a record, so its words, times and art
    stay as they were when it was called off. The pencil and the photo door
    refuse it in one sentence, with the 409 the double cancel answers
    (D78-1927); the page no longer offers them on a cancelled event."""
    return jsonify({'success': False, 'error': 'This event was cancelled, so it can no longer change.'}), 409


def _milestone_admin_error():
    """D78-1929: the three milestone doors refuse in one complete sentence
    (the old 'Admin access required' fragment was painted in the forms)."""
    return jsonify({'success': False, 'error': 'Only platform admins can change company milestones.'}), 403


def _day(iso):
    """The calendar day inside an ISO value, or None when it holds none."""
    try:
        return date(int(iso[0:4]), int(iso[5:7]), int(iso[8:10]))
    except (TypeError, ValueError, IndexError):
        return None


def _my_groups():
    g = _deps.get('groups')
    # D78-1924: read once per request; each caller gets its own copy.
    return set(_per_request('groups', lambda: frozenset(g.groups_for(_email())) if g else frozenset()))


def _visible_corner(ev):
    # D78-010 class: a group's corner is members-only sight. The title-leader
    # hat does not see in; only membership or a true admin does (moderation).
    gid = ev.get('group_id') or ''
    return (not gid) or gid in _my_groups() or _true_admin()


def _rsvp_key(eid, email):
    """D78-1460: the row id for one person's reply to one event."""
    return '%s:%s' % (eid, _ack_key(email))


def _rsvp_rows(eid=None):
    """D78-1460: the live replies, {event id: [row, ...]}, oldest first.
    One read of the collection serves a whole list; `eid` narrows it to one
    event. A store fault never takes an events page down: it reads as no
    replies and is logged."""
    out = {}
    if not _db():
        return out
    try:
        q = _db().collection(RSVPS)
        if eid:
            q = q.where('event_id', '==', eid)
        for snap in q.stream():
            d = snap.to_dict() or {}
            if d.get('status') in RSVP_STATUSES and d.get('email') and d.get('event_id'):
                out.setdefault(d['event_id'], []).append(d)
    except Exception as e:
        _log(f'[EVENTS] reading replies failed (non-fatal): {e}')
        return {}
    for rows in out.values():
        rows.sort(key=lambda r: r.get('at') or '')
    return out


def _ended(ev):
    """D78-1460: true once the event is over, read on Chicago's clock the
    way the Events list reads it: a timed event when its own end has
    passed, an all-day one when its last day has turned.
    D78-1746: an event with a start time and no end has no end instant, so
    it is over when its own day turns, the list's rule (_evGone). Its start
    used to count as its end, which closed Going and Interested the minute
    the gathering began."""
    end = ev.get('end') or ''
    iso = end or ev.get('start') or ''
    if not iso:
        return False
    now = _now()
    if len(end) > 10:
        return end[:16] < now[:16]
    return iso[:10] < now[:10]


def _rsvp_summary(ev, rows, viewer):
    """D78-1460: what every surface shows for one event: the two counts,
    the viewer's own reply, the first faces (going first, then interested,
    in the order they replied), whether the event is over, and whether a
    reply can still change. None for a milestone, and None for anyone who
    cannot see the corner, so a group event's replies never leak who is in
    the group."""
    if ev.get('milestone') or str(ev.get('id') or '').startswith('ms-'):
        return None
    if not _visible_corner(ev):
        return None
    rows = rows or []
    going = [r for r in rows if r.get('status') == 'going']
    interested = [r for r in rows if r.get('status') == 'interested']
    mine = next((r.get('status') for r in rows if (r.get('email') or '').lower() == viewer), None)
    ended = _ended(ev)
    return {
        'going': len(going), 'interested': len(interested), 'mine': mine,
        'faces': [{'email': r.get('email'), 'name': r.get('name') or r.get('email'), 'status': r.get('status')}
                  for r in (going + interested)[:RSVP_FACES]],
        'past': ended,
        'open': (ev.get('status') or 'active') == 'active' and not ended,
    }


def _calendar_words(cal):
    """D78-1933: the calendar invite's state as a sentence a person reads.
    The stored status (connectors.calendar_event_sync: 'booked', 'waiting:
    ...', 'room busy: ...', 'failed: ...') is a record written for the log,
    and rows already on disk carry older wording ('the moment the Google
    credential is added'), so the words are made here, on the read side,
    for every event old and new. The corner banner and the create toast show
    this and never the stored status."""
    st = str((cal or {}).get('status') or '') if isinstance(cal, dict) else ''
    if not st:
        return ''
    if st == 'booked':
        # D79-37: an invite an edit has reached says it is up to date.
        return ('The calendar invite is up to date with the latest change.' if cal.get('updated_at')
                else 'The calendar invite has gone out.')
    # D79-37 and D78-2155: what an edit or a cancel did to an invite that
    # had already gone out (connectors.calendar_event_update and
    # calendar_event_cancel), each checked before the create-time words
    # below so no update ever reads as a first send.
    if st == 'cancelled':
        return 'The calendar invite was cancelled for everyone.'
    if st.startswith('gone'):
        return 'The calendar invite was deleted in Google Calendar, so this change did not reach it.'
    if st.startswith('update failed'):
        return 'The change could not reach the calendar invite. The team has the details.'
    if st.startswith('cancel failed'):
        return 'The calendar invite could not be cancelled. The team has the details.'
    if st.startswith('waiting') and 'cancellation' in st:
        return 'The calendar invite is cancelled once BriteSide is connected to Google Calendar.'
    if st.startswith('waiting') and 'change' in st:
        return 'The change reaches the calendar invite once BriteSide is connected to Google Calendar.'
    if st.startswith('room busy'):
        room = st[len('room busy:'):].strip().split(' is taken')[0].strip()
        if cal.get('google_event_id'):
            # CAL-FORMS: an edit chose a room that is taken; the invite that
            # went out stays, with no room on it until one is free.
            return ('%s is taken at that time, so the calendar invite holds no room. Pick another time or room.' % room) if room \
                else 'The room is taken at that time, so the calendar invite holds no room. Pick another time or room.'
        return ('%s is taken at that time, so the calendar invite has not gone out. Pick another time or room.' % room) if room \
            else 'The room is taken at that time, so the calendar invite has not gone out. Pick another time or room.'
    if st.startswith('waiting') and 'room' in st:
        if cal.get('google_event_id'):
            return 'The room joins the calendar invite once Google Calendar answers.'   # CAL-FORMS: an edit's new room
        return 'The calendar invite and the room booking go out once Google Calendar answers.'
    if st.startswith('failed'):
        return 'The calendar invite could not be sent. The team has the details.'
    return 'The calendar invite goes out once BriteSide is connected to Google Calendar.'


def _fmt(ev, viewer, rsvp_rows=None):
    ev = dict(ev)
    ev['can_view_corner'] = _visible_corner(ev)
    # D78-1460: every event payload carries its replies, so the corner, the
    # list card, a gathering's page and the calendar read one summary. A
    # caller painting a whole list passes the rows it already read.
    if rsvp_rows is None and ev.get('id') and ev['can_view_corner'] and not ev.get('milestone'):
        rsvp_rows = _rsvp_rows(ev['id']).get(ev['id'], [])
    ev['rsvp'] = _rsvp_summary(ev, rsvp_rows, viewer)
    # D78-1022: a group event's invite now lists the group's members; that
    # list is for the people who can see inside the corner, never the rest.
    cal = ev.get('calendar')
    if not ev['can_view_corner'] and isinstance(cal, dict) and ev.get('group_id') and 'invitees' in cal:
        cal = dict(cal)
        cal['invitees'] = []
        ev['calendar'] = cal
    if isinstance(cal, dict) and cal.get('status'):
        ev['calendar'] = dict(cal, status_text=_calendar_words(cal))   # D78-1933
    ev['is_admin'] = _admin()
    # D79-13: what this event's photos are doing, from the doc already in hand
    # (no extra read): connected, can_add, opens_on, closed, count, rev,
    # folder_state, and folder_url for true admins only. A viewer outside a
    # members-only group's corner learns nothing about its photos (D42), and
    # the Drive folder's id travels only inside the true admins' folder_url.
    dm = _deps.get('drive')
    if dm:
        ph = dm.photo_summary(ev, _true_admin())
        if not ev['can_view_corner']:
            ph = dict(ph, can_add=False, count=0, rev=0)
            ph.pop('folder_url', None)
            ev.pop('photos_count', None)
            ev.pop('photos_rev', None)
        ev['photos'] = ph
    if not _true_admin():
        ev.pop('drive_folder_id', None)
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
        # D78-075: rows once patched by the old edit route carry a stray
        # 'name' beside an untouched 'title'; 'title' stays the truth and
        # 'name' is only a last-resort fallback for such rows.
        out.append({'id': 'ms-' + snap.id, 'name': d.get('title') or d.get('name') or '',
                    'tag': d.get('tag') or tag_for(d.get('title') or d.get('name') or ''),
                    'description': d.get('description') or '',
                    'start': '', 'end': '', 'location': '', 'group_id': '',
                    'milestone': True, 'month': d.get('month'), 'day': d.get('day'), 'year': d.get('year')})
    return out


def resolve_corner(eid):
    """An event id, a milestone pseudo-id (ms-<id>), or an event TAG (with
    or without '#', any case) -> the corner dict. Tag resolution exists for
    deep links: the router lowercases the location hash, so a shared
    '#event:#AllHandsSeptember2026' arrives here as
    '#allhandsseptember2026' - before this (D21 audit) such links died with
    Event not found while in-app buttons, which pass ids, worked."""
    if not _db():
        return None
    if eid.startswith('ms-'):
        for m in _milestone_corners():
            if m['id'] == eid:
                return m
        return None
    snap = _db().collection(EVENTS).document(eid).get()
    if snap.exists:
        d = snap.to_dict() or {}
        d['id'] = snap.id
        return d
    want = eid.lstrip('#').casefold()
    # D78-392: a cancelled event and the next gathering of the same name
    # share a #tag, so a shared tag link opens the live one; the cancelled
    # corner answers only when it is the sole holder of the tag.
    found = None
    for s2 in _db().collection(EVENTS).stream():
        d2 = s2.to_dict() or {}
        tag = (d2.get('tag') or '').lstrip('#').casefold()
        if tag and tag == want:
            d2['id'] = s2.id
            if d2.get('status', 'active') == 'active':
                return d2
            found = found or d2
    return found


def event_tags_in(text):
    """Event and milestone slugs mentioned as #tags in a text (for corners)."""
    if not _db():
        return []
    found = set(m.lower() for m in re.findall(r'#([A-Za-z0-9][A-Za-z0-9-]{1,40})', text or ''))
    if not found:
        return []
    pool = list_events_raw() + _milestone_corners()
    return [e['id'] for e in pool if (e.get('tag') or '').lstrip('#').lower() in found or e['id'] in found]


# D79-38: the calendar's range limits. A month grid shows six weeks (42
# days, the days of the months either side included) and a week seven, so
# 62 days covers any grid with room to spare while one ask stays small.
CAL_RANGE_MAX_DAYS = 62
CAL_FIRST_DAY = date(1970, 1, 1)
CAL_LAST_DAY = date(2100, 12, 31)
# D78-1030: what is SCHEDULED leads every day. The kind used to sort as a
# plain word, so anniversaries and birthdays came first and a busy day
# pushed its event behind "+N more" in the month grid. Events lead (a run
# of several days first, so its bar stays on top), then by time, then
# milestones, birthdays and anniversaries. The grid, the day panel, the
# week list and the day view all read this one order.
# D79-18: a national holiday is a property of its day, drawn as a day mark
# and never as a chip, so it ranks before everything and never takes an
# event's lane.
CAL_KIND_RANK = {'holiday': -1, 'event': 0, 'milestone': 1, 'birthday': 2, 'anniversary': 3}


def _cal_day_arg(value):
    """D79-38: one day of a calendar range, 'YYYY-MM-DD', or None."""
    v = (value or '').strip()
    if not re.fullmatch(r'\d{4}-\d{2}-\d{2}', v):
        return None
    try:
        return date.fromisoformat(v)
    except ValueError:
        return None


def _calendar_entries(d_from, d_to, viewer, holidays=False):
    """D79-38: everything dated from d_from to d_to (both included), one
    entry per day an item falls on, in the order every calendar view reads
    (D78-1030). Every entry names its own day as `date` ('YYYY-MM-DD'), so
    a range that crosses months, like a six-week month grid whose first
    and last rows belong to the months either side, is never ambiguous;
    `day` stays beside it for the readers of one month. Event entries also
    carry the stored `start` and `end`, the `location` and the `group_id`,
    so a week grid can place and size a block without asking again.
    Walled exactly like the corner: `corner` false and `rsvp` None for an
    event whose group the viewer is not in (D78-270, D78-1460)."""
    entries = []
    rsvp_all = _rsvp_rows()   # D78-1460: one read for the whole range
    for ev in list_events_raw():
        st = ev.get('start') or ''
        d0 = _day(st)
        if not d0:
            continue
        rsvp = _rsvp_summary(ev, rsvp_all.get(ev['id'], []), viewer)   # D78-1460: walled like the corner
        # D78-390: an event that runs over several days is painted on EVERY
        # day it covers, in whichever range is being asked for, and each
        # entry says where in the run it sits so the grid can draw one
        # continuous bar. A four-day offsite used to show on its first day
        # alone, and a run that crossed a month was missing from the second.
        en = ev.get('end') or ''
        d1 = _day(en) or d0
        if d1 < d0:
            d1 = d0
        if (d1 - d0).days > 366:
            d1 = d0 + timedelta(days=366)
        span_days = (d1 - d0).days + 1
        corner = _visible_corner(ev)
        cur = max(d0, d_from)
        while cur <= d1 and cur <= d_to:
            first, last = cur == d0, cur == d1
            entries.append({'kind': 'event', 'date': cur.isoformat(), 'day': cur.day,
                            'label': ev.get('name') or '',
                            'id': ev['id'], 'time': st[11:16] if first else '',
                            'end_time': en[11:16] if (last and _day(en) == cur) else '',
                            # D79-38: the stored values themselves, so a time
                            # grid places the block from its real start and end.
                            'start': st, 'end': en, 'location': ev.get('location') or '',
                            'corner': corner, 'rsvp': rsvp,
                            # D78-1741: the group the event belongs to, so the
                            # calendar offers its pencil by the same rule the
                            # edit route applies (a group's own admins or a
                            # true admin), not to anyone who may create events.
                            'group_id': ev.get('group_id') or '',
                            'span_days': span_days, 'span_start': first, 'span_end': last})
            cur += timedelta(days=1)
    # D78-124: every annual entry sits on the day it actually falls on in
    # its year, so a 29 February date keeps a cell on the grid (28
    # February) in a common year instead of vanishing. D79-38: a range can
    # cross into the next year (a December grid ends in January), so each
    # year the range touches is asked once.
    years = range(d_from.year, d_to.year + 1)

    def _dates_in(m, d):
        out = []
        for y in years:
            occ = annual_date(y, m, d)
            if occ and d_from <= occ <= d_to:
                out.append(occ)
        return out
    for m in _milestone_corners():
        for occ in _dates_in(as_int(m.get('month')), as_int(m.get('day'))):
            entries.append({'kind': 'milestone', 'date': occ.isoformat(), 'day': occ.day,
                            'label': m.get('name') or '', 'id': m['id']})
    admin = _admin()
    for e in _deps['list_employees']():
        if e.get('active') is False:
            continue
        em = (e.get('email') or '').lower()
        nm = e.get('name') or em
        if admin or not e.get('hide_birthday'):
            for occ in _dates_in(as_int(e.get('birthday_month')), as_int(e.get('birthday_day'))):
                entries.append({'kind': 'birthday', 'date': occ.isoformat(), 'day': occ.day,
                                'label': nm, 'email': em})
        ay = as_int(e.get('anniversary_year'))
        for occ in _dates_in(as_int(e.get('anniversary_month')), as_int(e.get('anniversary_day'))):
            # D78-1025: a person's first day at BriteCo is not an anniversary.
            # The join year itself used to pass, and the calendar showed every
            # newcomer's start day as a bare "(anniversary)" worth 0 years. The
            # celebrations rail already counts from the first full year.
            if ay and occ.year <= ay:
                continue
            entries.append({'kind': 'anniversary', 'date': occ.isoformat(), 'day': occ.day,
                            'label': nm, 'email': em, 'years': (occ.year - ay) if ay else None})
    # D79-18: with `holidays` asked for, the national holidays of the
    # countries the team lives in, one entry per holiday per day (merged
    # across countries). The grid asks for them while its "Show national
    # holidays" option is on; a caller that does not ask (a renderer that
    # draws every entry as a chip) is never handed one.
    if holidays:
        for h in holidays_mod.holidays_between(d_from, d_to, _deps['list_employees']()):
            entries.append({'kind': 'holiday', 'date': h['date'], 'day': int(h['date'][8:10]),
                            'label': h['name'], 'id': 'hol-' + h['date'] + '-' + slug(h['name']),
                            'countries': h['countries'], 'estimated': h['estimated']})
    # D78-1030's order, keyed on the entry's own day (D79-38).
    entries.sort(key=lambda x: (x.get('date') or '', CAL_KIND_RANK.get(x.get('kind'), 4),
                                0 if (x.get('span_days') or 1) > 1 else 1,
                                x.get('time') or '', x.get('label') or ''))
    return entries


@events_bp.route('/api/calendar', methods=['GET'])
def calendar_month():
    """D36-09 (required): the central BriteCo calendar - any stretch of days,
    any year forward or back, holding everything with a date: events (the
    office-cleaning kind included - they are events), company milestones,
    birthdays and work anniversaries, plus with `&holidays=1` the team's
    national holidays as day marks (D79-18).

    D79-38: `?from=YYYY-MM-DD&to=YYYY-MM-DD` (both days included, at most
    62 days, within 1970 to 2100) answers exactly the days a grid shows, so
    a month grid's leading and trailing days carry their own entries and a
    week that crosses two months is one ask. `?year=&month=` still answers
    one whole month. Either way the answer is {entries, from, to}, with
    {year, month} too for the month form."""
    if not _db():
        return _no_db()
    if not _email():
        return jsonify({'success': False, 'error': 'Sign in to continue.'}), 401   # D78-2094
    year = month = None
    if request.args.get('from') is not None or request.args.get('to') is not None:
        # D79-38: the range form. Each refusal is a sentence the calendar
        # can paint as it stands.
        d_from = _cal_day_arg(request.args.get('from'))
        d_to = _cal_day_arg(request.args.get('to'))
        if not (d_from and d_to):
            return jsonify({'success': False, 'error': 'Pick a start day and an end day.'}), 400
        if not (CAL_FIRST_DAY <= d_from <= CAL_LAST_DAY and CAL_FIRST_DAY <= d_to <= CAL_LAST_DAY):
            return jsonify({'success': False, 'error': 'Pick days from 1970 to 2100.'}), 400
        if d_to < d_from:
            return jsonify({'success': False, 'error': 'Pick a start day on or before the end day.'}), 400
        if (d_to - d_from).days + 1 > CAL_RANGE_MAX_DAYS:
            return jsonify({'success': False, 'error': 'Ask for %d days or fewer at a time.' % CAL_RANGE_MAX_DAYS}), 400
    else:
        try:
            year = int(request.args.get('year') or 0)
            month = int(request.args.get('month') or 0)
        except ValueError:
            return jsonify({'success': False, 'error': 'Pick a month and a year.'}), 400
        if not (1 <= month <= 12 and 1970 <= year <= 2100):
            return jsonify({'success': False, 'error': 'Pick a month from 1 to 12 and a year from 1970 to 2100.'}), 400   # D78-362
        d_from = date(year, month, 1)
        d_to = date(year + (month == 12), month % 12 + 1, 1) - timedelta(days=1)
    out = {'success': True, 'from': d_from.isoformat(), 'to': d_to.isoformat(),
           'entries': _calendar_entries(d_from, d_to, _email(),
                                        (request.args.get('holidays') or '').strip().lower() in ('1', 'true', 'yes'))}
    if month:
        out.update(year=year, month=month)
    return jsonify(out)


@events_bp.route('/api/calendar/feed-url', methods=['GET'])
def calendar_feed_url():
    """D37 (Required: subscription only, so that the calendar stays living): tell
    the signed-in app the subscribable feed URL. STATIC-WALL: with
    CALENDAR_FEED_KEY set the URL is this person's own
    (/api/calendar.ics?u=<their address>&key=<their key>, made by app.py's
    calendar_feed_url), fetchable by Google's servers while that person is
    on the roster and active (or an env-list editor) and until the next act
    that ends their sessions, which also hands them a new one (Sign out
    everywhere, a removal, a turn-off or a turn-back-on); without it,
    `configured: false` and the bare feed address
    (signed-in only), so the UI can say what the admin must set. A server
    that was not handed the maker refuses to hand out any key."""
    email = _email()
    if not email:
        return jsonify({'success': False, 'error': 'Sign in to continue.'}), 401
    make = _deps.get('calendar_feed_url')
    own = make(email) if make else ''
    return jsonify({'success': True, 'configured': bool(own),
                    'url': own or (request.host_url.rstrip('/') + '/api/calendar.ics')})


@events_bp.route('/api/holidays', methods=['GET'])
def list_holidays():
    """D79-18: the national holidays of the countries the team lives in,
    from python-holidays (backend/holidays.py): public holidays only,
    observed days included, merged by (date, name) across countries.
    `?from=YYYY-MM-DD&to=YYYY-MM-DD`, both days included, at most 400 days;
    `from` defaults to today in Chicago (the company's day, D42-04) and
    `to` to `from`. Answers {success, from, to, holidays: [{date, name,
    countries, estimated}], people: {country: [emails]}}, where people
    lists the active teammates of each country the holidays name, so a
    holiday can be shown with the teammates it touches."""
    if not _email():
        return jsonify({'success': False, 'error': 'Sign in to see the holidays.'}), 401
    if not holidays_mod.AVAILABLE:
        return jsonify({'success': False, 'error': 'Holidays are temporarily unavailable.'}), 503
    today = _now()[:10]
    raw_from = (request.args.get('from') or '').strip() or today
    raw_to = (request.args.get('to') or '').strip() or raw_from
    start, end = _day(raw_from), _day(raw_to)
    if not (start and end) or len(raw_from) != 10 or len(raw_to) != 10:
        return jsonify({'success': False, 'error': 'Pick a first and a last day for the holidays.'}), 400
    if end < start:
        return jsonify({'success': False, 'error': 'The last day comes before the first day. Check the two dates.'}), 400
    if (end - start).days + 1 > holidays_mod.MAX_RANGE_DAYS:
        return jsonify({'success': False,
                        'error': 'Ask for at most %d days of holidays at a time.' % holidays_mod.MAX_RANGE_DAYS}), 400
    # The roster is read strictly: a storage failure is said as one, never
    # answered as a team with no holidays.
    try:
        roster = _deps['list_employees'](strict=True)
    except TypeError:   # a lister without the strict switch (the seeder, a test stand-in)
        roster = _deps['list_employees']()
    except Exception as e:
        _log(f'[HOLIDAYS] roster read failed: {e!r}')
        return jsonify({'success': False, 'error': STORAGE_DOWN}), 503
    team = holidays_mod.team_countries(roster)
    rows = holidays_mod.holidays_between(start, end, countries=team)
    named = {c for h in rows for c in h['countries']}
    return jsonify({'success': True, 'from': start.isoformat(), 'to': end.isoformat(), 'holidays': rows,
                    'people': {c: team[c] for c in team if c in named}})


@events_bp.route('/api/holidays/countries', methods=['GET'])
def holiday_countries():
    """D79-18: every country with public holidays, by name, sorted: the
    list the Country picker offers. A Country outside it is still saved as
    typed; it simply brings no holidays."""
    if not _email():
        return jsonify({'success': False, 'error': 'Sign in to see the holidays.'}), 401
    if not holidays_mod.AVAILABLE:
        return jsonify({'success': False, 'error': 'Holidays are temporarily unavailable.'}), 503
    return jsonify({'success': True, 'countries': holidays_mod.supported_countries()})


def _ics_escape(t):
    return (t or '').replace('\\', '\\\\').replace(';', '\\;').replace(',', '\\,').replace('\r', '').replace('\n', '\\n')


# D78-1026: America/Chicago as a calendar feed defines it (the US rules since
# 2007: daylight time from the second Sunday of March, standard time from the
# first Sunday of November). Every timed event says TZID=America/Chicago, and
# the standard requires the zone it names to be in the file.
ICS_CHICAGO_VTIMEZONE = [
    'BEGIN:VTIMEZONE', 'TZID:America/Chicago', 'X-LIC-LOCATION:America/Chicago',
    'BEGIN:DAYLIGHT', 'TZOFFSETFROM:-0600', 'TZOFFSETTO:-0500', 'TZNAME:CDT',
    'DTSTART:19700308T020000', 'RRULE:FREQ=YEARLY;BYMONTH=3;BYDAY=2SU', 'END:DAYLIGHT',
    'BEGIN:STANDARD', 'TZOFFSETFROM:-0500', 'TZOFFSETTO:-0600', 'TZNAME:CST',
    'DTSTART:19701101T020000', 'RRULE:FREQ=YEARLY;BYMONTH=11;BYDAY=1SU', 'END:STANDARD',
    'END:VTIMEZONE',
]


def _ics_fold(line):
    """D78-1026: a calendar feed line is at most 75 octets; a longer one
    continues on the next line after a single space. Counted in UTF-8
    bytes and never split inside a character, so a name in any script
    folds cleanly."""
    raw = line.encode('utf-8')
    if len(raw) <= 75:
        return line
    parts, cur, cur_len, limit = [], [], 0, 75
    for ch in line:
        n = len(ch.encode('utf-8'))
        if cur_len + n > limit:
            parts.append(''.join(cur))
            cur, cur_len, limit = [], 0, 74   # a continuation spends one octet on its space
        cur.append(ch)
        cur_len += n
    parts.append(''.join(cur))
    return '\r\n '.join(parts)


@events_bp.route('/api/calendar.ics', methods=['GET'])
def calendar_ics():
    """D36-09: the same calendar as an ICS feed - download it into any
    calendar app, or subscribe Google Calendar to its URL (STATIC-WALL: with
    CALENDAR_FEED_KEY set, a person's own link, `?u=<address>&key=<their
    key>`, is fetchable by Google's servers while that person is on the
    roster and active and their key is current, app.py _calendar_feed_admits;
    otherwise it is signed-in-only)."""
    if not _db():
        return _no_db()
    L = ['BEGIN:VCALENDAR', 'VERSION:2.0', 'PRODID:-//BriteCo//BriteSide//EN',
         'CALSCALE:GREGORIAN', 'X-WR-CALNAME:BriteSide', 'X-WR-TIMEZONE:America/Chicago']
    # D78-1026: the time zone every timed event names is defined in the file
    # itself, for the calendar apps that will not look a zone name up.
    L.extend(ICS_CHICAGO_VTIMEZONE)
    # D78-1026: DTSTAMP is required on every event; one stamp per feed.
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    def vevent(uid, summary, extra):
        L.append('BEGIN:VEVENT')
        L.append('UID:' + uid + '@briteside')
        L.append('DTSTAMP:' + stamp)
        L.append('SUMMARY:' + _ics_escape(summary))
        L.extend(extra)
        L.append('END:VEVENT')
    for ev in list_events_raw():
        st = ev.get('start') or ''
        if len(st) < 10:
            continue
        rows = []
        if len(st) >= 16:
            rows.append('DTSTART;TZID=America/Chicago:' + st[:10].replace('-', '') + 'T' + st[11:16].replace(':', '') + '00')
            en = ev.get('end') or ''
            if len(en) >= 16:
                rows.append('DTEND;TZID=America/Chicago:' + en[:10].replace('-', '') + 'T' + en[11:16].replace(':', '') + '00')
            elif _day(en) and _day(st) and _day(en) >= _day(st):
                # D78-1926: a timed start with a bare last day (17:00 on
                # 1 October through 3 October) runs to the end of that day.
                # The grid paints every covered day, and the feed used to
                # write no end at all, so every subscriber saw one instant.
                # The end is exclusive: midnight as the day after begins.
                rows.append('DTEND;TZID=America/Chicago:' + (_day(en) + timedelta(days=1)).strftime('%Y%m%d') + 'T000000')
        else:
            rows.append('DTSTART;VALUE=DATE:' + st[:10].replace('-', ''))
            # D78-390: an all-day event carries its end too, or every
            # subscriber's calendar shows a four-day offsite as one day.
            # An all-day end is EXCLUSIVE in a calendar feed: the day after
            # the last one the event covers.
            d0 = _day(st)
            d1 = _day(ev.get('end') or '')
            if d0:
                rows.append('DTEND;VALUE=DATE:' + ((d1 if (d1 and d1 >= d0) else d0) + timedelta(days=1)).strftime('%Y%m%d'))
        if ev.get('location'):
            rows.append('LOCATION:' + _ics_escape(ev.get('location')))
        if ev.get('description'):
            rows.append('DESCRIPTION:' + _ics_escape(ev.get('description')))
        vevent('ev-' + ev['id'], ev.get('name') or 'BriteCo event', rows)
    for m in _milestone_corners():
        mo, dy = as_int(m.get('month')), as_int(m.get('day'))
        if not (mo and dy):
            continue
        # D78-1922: a year outside 1900 to 2100 (stored before the doors
        # refused one) never reaches the feed as a DTSTART no calendar reads.
        y0 = _first_real_year(as_int(m.get('year'), 1900, 2100) or 2000, mo, dy)
        # D78-1928: the corner id already reads 'ms-<id>'; prefixing it
        # again wrote 'ms-ms-<id>' into every milestone's UID.
        vevent(m['id'], m.get('name') or 'Milestone',
               [f'DTSTART;VALUE=DATE:{y0:04d}{mo:02d}{dy:02d}', 'RRULE:FREQ=YEARLY'])
    admin = _admin()
    for e in _deps['list_employees']():
        if e.get('active') is False:
            continue
        em = (e.get('email') or '').lower().replace('@', '-at-')
        nm = e.get('name') or em
        bm, bd = as_int(e.get('birthday_month')), as_int(e.get('birthday_day'))
        if bm and bd and (admin or not e.get('hide_birthday')):
            vevent('bd-' + em, nm + "'s birthday",
                   [f'DTSTART;VALUE=DATE:2000{bm:02d}{bd:02d}', 'RRULE:FREQ=YEARLY'])
        am, ad, ay = as_int(e.get('anniversary_month')), as_int(e.get('anniversary_day')), as_int(e.get('anniversary_year'))
        if am and ad:
            # D78-1025: the yearly rule starts a year after the join, so a
            # subscriber's calendar never marks the first day as an anniversary.
            vevent('an-' + em, nm + "'s BriteCo anniversary",
                   [f'DTSTART;VALUE=DATE:{_first_real_year((ay + 1) if ay else 2000, am, ad):04d}{am:02d}{ad:02d}', 'RRULE:FREQ=YEARLY'])
    # D79-18: the team's national holidays, the same ones the grid shows,
    # as all-day entries that never block time (TRANSP:TRANSPARENT). A
    # holiday moves from year to year, so each is its own dated entry, from
    # the start of last year to the end of next year in Chicago; the
    # subscription rolls forward as calendar apps refresh it.
    this_year = int(_now()[:4])
    for h in holidays_mod.holidays_between(date(this_year - 1, 1, 1), date(this_year + 1, 12, 31),
                                           _deps['list_employees']()):
        d0 = _day(h['date'])
        rows = ['DTSTART;VALUE=DATE:' + d0.strftime('%Y%m%d'),
                'DTEND;VALUE=DATE:' + (d0 + timedelta(days=1)).strftime('%Y%m%d'),
                'TRANSP:TRANSPARENT', 'CATEGORIES:Holiday']
        if h['estimated']:
            rows.append('DESCRIPTION:' + _ics_escape('The date can move by a day with the moon.'))
        vevent('hol-' + h['date'] + '-' + slug(h['name']),
               '%s (%s)' % (h['name'], holidays_mod.countries_phrase(h['countries'])), rows)
    L.append('END:VCALENDAR')
    return Response('\r\n'.join(_ics_fold(x) for x in L) + '\r\n', mimetype='text/calendar',
                    headers={'Content-Disposition': 'attachment; filename="briteside.ics"'})


@events_bp.route('/api/events', methods=['GET'])
def list_events():
    if not _db():
        return _no_db()
    try:
        viewer = _email()
        rsvp_all = _rsvp_rows()   # D78-1460: one read serves the whole list
        evs = [_fmt(e, viewer, rsvp_all.get(e['id'], [])) for e in list_events_raw()]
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


def _group_member_emails(gid):
    """D78-1022: the members a group event's calendar invite goes to, or
    None for a company event (it invites the distribution groups). Read by
    create, and by an edit that books an invite which never went out
    (D79-37). Callers hold it inside their own guard, so a group that
    cannot be read never blocks the event (D7-21)."""
    if not gid:
        return None
    g_m = _deps.get('groups')
    g_doc_m = g_m._load_group(gid) if g_m else None
    if not g_doc_m:
        return None
    return sorted(set(m for m in (g_m.enrich(g_doc_m, g_m._employees(), _email()).get('members') or [])
                      if isinstance(m, str) and m))


@events_bp.route('/api/events', methods=['POST'])
def create_event():
    """Platform admins create any event; a group admin creates events whose
    corner belongs to a group they administer. Fields: {name, description,
    start, end, location, group_id, in_person, zoom, room}. The name is
    Title-Cased on save (the capitalization requirement); the room is '', 'main'
    or 'marketing' (_room_of, shared with the edit door)."""
    if not _db():
        return _no_db()
    data = request.get_json(silent=True) or {}
    gid = clean_str(data.get('group_id'), 80).lower()
    # D78-010 sweep: an event INSIDE a group's corner is made by that group's
    # own admins or by a true admin; a company event by any platform admin
    # (the organizing hat, which leaders legitimately wear). D78-391: a
    # corner has to belong to a group that exists and is live (an id pointing
    # nowhere made an event whose corner could never resolve). CAL-FORMS: the
    # checks live in _group_choice_refusal, which the edit door reads too
    # when an event moves to another group.
    g_refusal = _group_choice_refusal(gid)
    if g_refusal:
        return g_refusal
    name = title_case(clean_str(data.get('name'), EV_NAME_MAX))
    if len(name) < 3 or not has_word(name):   # D78-1023: any script counts as a name
        return jsonify({'success': False, 'error': 'Give the event a name (3 characters or more).'}), 400   # D78-1929
    _rules = house_rules_refusal([('name', name), ('description', data.get('description')),
                                  ('location', data.get('location'))])   # D78-2107
    if _rules:
        return jsonify({'success': False, 'error': _rules}), 400
    start = _iso_date(data.get('start'))
    if not start:
        return jsonify({'success': False, 'error': 'Pick a start date for the event.'}), 400
    # D78-388: an end that does not read is refused, never quietly blanked -
    # the author was told the event was created and lost the second date.
    raw_end = clean_str(data.get('end'), 25)
    end = _iso_date(raw_end)
    if raw_end and not end:
        return _bad_date('end')
    # D78-886: a time the clocks skip is refused in words, never stored.
    gap = chicago_gap_error(start) or chicago_gap_error(end)
    if gap:
        return jsonify({'success': False, 'error': gap}), 400
    if _ends_before_start(start, end):
        return _ends_before_start_error()   # D78-389
    room, bad_room = _room_of(data.get('room'))   # CAL-FORMS: refused in words, never quietly dropped
    if bad_room:
        return bad_room
    eid = slug(name)
    taken = _db().collection(EVENTS).document(eid).get()
    if taken.exists:
        if (taken.to_dict() or {}).get('status', 'active') == 'active':
            return jsonify({'success': False, 'error': 'An event with that name already exists.'}), 409
        # D78-392: a cancelled event keeps its own id, corner, posts and
        # links for good, so the next gathering of the same name takes the
        # next free id instead of being refused for ever. A live event
        # already holding one of those ids still means the name is taken.
        base, eid = eid[:36], ''
        for n in range(2, 60):
            cand = base + '-' + str(n)
            c_snap = _db().collection(EVENTS).document(cand).get()
            if not c_snap.exists:
                eid = cand
                break
            if (c_snap.to_dict() or {}).get('status', 'active') == 'active' and (c_snap.to_dict() or {}).get('tag') == tag_for(name):
                return jsonify({'success': False, 'error': 'An event with that name already exists.'}), 409
        if not eid:
            return jsonify({'success': False, 'error': 'An event with that name already exists.'}), 409
    doc = {
        'name': name, 'tag': tag_for(name), 'description': clean_str(data.get('description'), EV_DESCRIPTION_MAX),
        'start': start, 'end': end, 'location': clean_str(data.get('location'), EV_LOCATION_MAX),
        'group_id': gid, 'created_by': _email(), 'created_by_name': _user().get('name') or _email(),
        'created_at': _now(), 'status': 'active',
        'in_person': bool(data.get('in_person')), 'zoom': bool(data.get('zoom')), 'room': room,
        'series_key': series_key_for(name),   # D79-13: the recurring gathering it belongs to
    }
    # Google Calendar (D5): fully wired - the moment the Google credential is
    # on the server this books the calendar invite (company calendar +
    # distribution groups, or the creator's calendar + group members), checks
    # the conference room and asks for the Zoom link. Until then the intent
    # is stored on the event and shown as "goes out when Google is connected".
    sync = _deps.get('calendar_event_sync')
    if sync:
        try:
            # D78-1022: a group event invites that group's members. The call
            # used to pass nobody, so every group invite went out empty. The
            # lookup sits inside this try, so a group that cannot be read
            # never blocks the event (D7-21).
            doc['calendar'] = sync(doc, member_emails=_group_member_emails(gid))
        except Exception as e:
            # The calendar side never blocks the event itself (D7-21).
            _log(f'[EVENTS] calendar sync failed, event kept: {e}')
            doc['calendar'] = {'status': 'failed: the calendar step hit an error (see the server log)'}   # D78-1933: the page reads events._calendar_words
    try:
        _db().collection(EVENTS).document(eid).set(doc)
        g_aud = _deps.get('groups')
        if g_aud:
            g_aud.log_action(gid or 'platform', 'event_created', name)
        doc['id'] = eid
        # D79-13: the occurrence's photo folder (Events/<Series>/<date>) is
        # made now, after the event is saved, reusing the series folder an
        # earlier occurrence made. Best-effort: a Drive failure leaves the
        # event saved with drive_folder_state 'waiting' for the sync job.
        # D78-2411 (RW2-04): the folder step never holds the Save answer.
        # The event is marked 'waiting' BEFORE the step starts, the step runs
        # on its own thread, and the answer waits for it at most
        # one second: a Drive that answers (milliseconds)
        # still returns the folder ready, while a Drive that hangs leaves the
        # thread to finish (it writes 'ready' itself) or the minute job to
        # retry the waiting folder. The order makes the race harmless: only
        # the step ever writes 'ready', and nothing writes 'waiting' after it.
        dm_now = _deps.get('drive')
        if dm_now and dm_now.connected():
            import threading
            try:
                _db().collection(EVENTS).document(eid).update({'drive_folder_state': 'waiting'})
                doc['drive_folder_state'] = 'waiting'
            except Exception as e:
                _log(f'[EVENTS] marking the photo folder as waiting failed (non-fatal): {e}')
            got = {}

            def _folder_step(ev_copy=dict(doc)):
                got['fid'], got['err'] = _drive_step('make the folder', ev_copy, 'ensure_occurrence_folder')

            t_folder = threading.Thread(target=_folder_step, name='event-folder-' + eid, daemon=True)
            t_folder.start()
            t_folder.join(1.0)   # the most the Save answer waits for Drive
            if not t_folder.is_alive() and got.get('fid'):
                doc.update({'drive_folder_id': got['fid'], 'drive_folder_state': 'ready'})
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
        return jsonify({'success': False, 'error': 'That event was not found.'}), 404   # D78-1929
    out = _fmt(d, _email())
    # CAL-FORMS: the Edit the event form asks (?edit=1) whether the corner
    # already holds posts, which keeps its group as it is (edit_event's
    # rule). Only the people who may change the event are told, and only
    # when they ask, so the corner's own reads never scan the posts.
    if request.args.get('edit') == '1' and not d.get('milestone') and _can_edit_event(d):
        out['corner_has_posts'] = _corner_holds_posts(d['id'], d)
    return jsonify({'success': True, 'event': out})


def _rsvp_event(eid):
    """D78-1460: the event a reply is about, or the refusal to answer with.
    Only a real event takes a reply (a milestone is celebrated, not
    attended), and only someone who can see its corner may reply or read
    who replied: a group event's list is its members' business."""
    if not _email():
        return None, (jsonify({'success': False, 'error': 'Sign in to continue.'}), 401)
    if eid.startswith('ms-'):
        return None, (jsonify({'success': False, 'error': 'A milestone is celebrated rather than attended, so it takes no Going or Interested.'}), 400)
    snap = _db().collection(EVENTS).document(eid).get()
    if not snap.exists:
        return None, (jsonify({'success': False, 'error': 'That event was not found.'}), 404)   # D78-1929
    ev = snap.to_dict() or {}
    ev['id'] = snap.id
    if not _visible_corner(ev):
        return None, (jsonify({'success': False, 'error': 'This event is for its group\'s members, so only they can reply to it or see who is going.'}), 403)
    return ev, None


@events_bp.route('/api/events/<eid>/rsvp', methods=['POST'])
def event_rsvp(eid):
    """D78-1460: say you are going, interested, or neither.
    {status: 'going' | 'interested' | null}. Idempotent: the same reply twice
    is one row with its first time kept. Walled like the corner. A reply
    sends no notification to anyone. Answers the fresh summary."""
    if not _db():
        return _no_db()
    ev, err = _rsvp_event(eid)
    if err:
        return err
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or 'status' not in data:
        return jsonify({'success': False, 'error': 'Pick Going or Interested.'}), 400
    status = data.get('status')
    if status in ('', None):
        status = None
    elif status not in RSVP_STATUSES:
        return jsonify({'success': False, 'error': 'Pick Going or Interested.'}), 400
    if (ev.get('status') or 'active') != 'active':
        return jsonify({'success': False, 'error': 'This event was cancelled, so it no longer takes replies.'}), 400
    if _ended(ev):
        return jsonify({'success': False, 'error': 'This event is over, so its list of who came is closed.'}), 400
    email = _email()
    ref = _db().collection(RSVPS).document(_rsvp_key(eid, email))
    try:
        snap = ref.get()
        had = (snap.to_dict() or {}) if snap.exists else {}
        if status:
            if had.get('status') != status:
                ref.set({'event_id': eid, 'email': email, 'name': _user().get('name') or email,
                         'status': status, 'at': _now()})
        elif snap.exists:
            ref.delete()
    except Exception as e:
        _log(f'[EVENTS] reply error: {e}')
        return jsonify({'success': False, 'error': 'Something went wrong on our side. The team has the details.'}), 500
    return jsonify({'success': True, 'rsvp': _rsvp_summary(ev, _rsvp_rows(eid).get(eid, []), email)})


@events_bp.route('/api/events/<eid>/rsvps', methods=['GET'])
def event_rsvp_list(eid):
    """D78-1460: everyone who replied, for the list behind the count.
    {going: [{email, name, at}], interested: [...]}, oldest reply first.
    The same wall as replying."""
    if not _db():
        return _no_db()
    ev, err = _rsvp_event(eid)
    if err:
        return err
    rows = _rsvp_rows(eid).get(eid, [])
    pick = lambda k: [{'email': r.get('email'), 'name': r.get('name') or r.get('email'), 'at': r.get('at') or ''}
                      for r in rows if r.get('status') == k]
    return jsonify({'success': True, 'name': ev.get('name') or '', 'past': _ended(ev),
                    'going': pick('going'), 'interested': pick('interested')})


@events_bp.route('/api/events/<eid>', methods=['DELETE'])
def cancel_event(eid):
    if not _db():
        return _no_db()
    ref = _db().collection(EVENTS).document(eid)
    snap = ref.get()
    if not snap.exists:
        return jsonify({'success': False, 'error': 'That event was not found.'}), 404   # D78-1929
    ev = snap.to_dict() or {}
    # D78-010 sweep: a GROUP's event is cancelled by that group's own admins
    # or a true admin; a company event by any platform admin (organizing).
    if ev.get('group_id'):
        g_own = _deps.get('groups')
        owns = _true_admin() or (g_own and _email() in ((g_own.enrich(g_own._load_group(ev['group_id']) or {}, g_own._employees(), _email()) or {}).get('admins') or []))
        if not owns:
            return jsonify({'success': False, 'error': "Only the group's admins can cancel this event."}), 403   # D78-1929
    elif not _admin():
        return jsonify({'success': False, 'error': 'Only platform admins can cancel a company event.'}), 403   # D78-1929
    # D78-1927: cancelling twice is refused. The second call used to answer
    # success, overwrite who cancelled it and when, and write a second row
    # on the audit trail.
    if (ev.get('status') or 'active') != 'active':
        return jsonify({'success': False, 'error': 'This event was already cancelled.'}), 409
    ref.update({'status': 'cancelled', 'cancelled_by': _email(), 'cancelled_at': _now()})
    # D78-2155: the Google invite that went out is cancelled for everyone
    # too (connectors.calendar_event_cancel), so nobody's own calendar
    # still holds a gathering that was called off. Best-effort after the
    # cancel is saved, which it never undoes (D7-21); an event whose invite
    # never went out has nothing to take back.
    cxl = _deps.get('calendar_event_cancel')
    if cxl:
        try:
            cal_x = cxl(dict(ev, id=eid))
        except Exception as e:
            _log(f'[EVENTS] calendar cancel failed, cancel kept: {e}')
            cal_x = dict(ev.get('calendar') or {}, status='cancel failed: the calendar step hit an error (see the server log)') \
                if isinstance(ev.get('calendar'), dict) and ev['calendar'].get('google_event_id') else None
        if isinstance(cal_x, dict):
            try:
                ref.update({'calendar': cal_x})
            except Exception as e:
                _log(f'[EVENTS] storing the calendar status failed (non-fatal): {e}')
    # D78-1027: the reminder notifications that point at this event learn it
    # was cancelled, so the row in everyone's bell says so instead of reading
    # as a live invitation. The link stays: the corner itself now tells the
    # truth. A failure here never undoes the cancel.
    # D78-2413 (RW2-10): every rewritten row moves its owner's own notif
    # stamp (the live engine's people helper), so an open bell repaints the
    # row as cancelled at once instead of reading it as a live invitation
    # until the next full reload.
    owners = set()
    try:
        for n_snap in _db().collection('notifications').where('link', '==', 'event:' + eid).stream():
            n_row = n_snap.to_dict() or {}
            if not n_row.get('event_cancelled'):
                _db().collection('notifications').document(n_snap.id).update({'event_cancelled': True})
                if n_row.get('user_email'):
                    owners.add(n_row['user_email'])
    except Exception as e:
        _log(f'[EVENTS] marking notifications for a cancelled event failed (non-fatal): {e}')
    if owners:
        try:
            from backend import live as live_mod
            live_mod.people(sorted(owners), 'notif')
        except Exception as e:
            _log(f'[EVENTS] moving the bell stamps for a cancelled event failed (non-fatal): {e}')
    # D79-13: a cancelled event keeps its photo folder and the photos in it;
    # the folder's description gains "This event was cancelled." Best-effort
    # after the cancel is saved. Moving the photo revision tells an open
    # page that adding photos has closed.
    _drive_step('note the cancellation', dict(ev, id=eid, status='cancelled'), 'note_cancelled')
    _photos_moved(eid)
    g_aud = _deps.get('groups')
    if g_aud:
        g_aud.log_action('platform', 'event_cancelled', ev.get('name') or eid, '', target_id=eid)
    return jsonify({'success': True})


@events_bp.route('/api/events/<eid>', methods=['PATCH'])
def edit_event(eid):
    """D42-27 (required): entries are editable where they live - the calendar
    included. Platform admins, or the owning group's admins, may change
    the display name, times, location and description, and (CAL-FORMS, the
    Edit the event form is now the New event form, prefilled) the invite's
    choices: in_person, zoom and room, and the corner's group while its
    corner holds no post. The event's id and #tag stay STABLE so its
    corner, posts and links never break."""
    if not _db():
        return _no_db()
    ref = _db().collection(EVENTS).document(eid)
    snap = ref.get()
    if not snap.exists:
        return jsonify({'success': False, 'error': 'That event was not found.'}), 404   # D78-1929
    ev = snap.to_dict() or {}
    g_mod = _deps.get('groups')
    # D78-010 sweep: over a GROUP's event the platform hat narrows to true
    # admins; the group's own admins keep their power either way.
    # D78-391: a group that was archived, declined or never existed leaves a
    # stale id on the event; the lookup degrades to the 403 refusal the way
    # event_media's already does, never to a 500. (CAL-FORMS: _can_edit_event,
    # which the edit form's read asks too.)
    if not _can_edit_event(ev):
        # D78-1929: a complete sentence that says who can, painted in the
        # Edit the event form.
        return jsonify({'success': False, 'error': ("Only the group's admins can change this event." if ev.get('group_id')
                                                    else 'Only platform admins can change a company event.')}), 403
    if (ev.get('status') or 'active') != 'active':
        return _cancelled_event_error()   # D78-2100
    data = request.get_json(silent=True) or {}
    _rules = house_rules_refusal([('name', data.get('name')), ('description', data.get('description')),
                                  ('location', data.get('location'))])   # D78-2107: the create door's check
    if _rules:
        return jsonify({'success': False, 'error': _rules}), 400
    patch = {}
    # D78-387: the pencil obeys create's rules exactly - the same grammar for
    # the dates (an all-day event could not be saved at all, because this
    # door demanded a time create never asked for) and the same limits for
    # the words (a 1000-character description came back cut to 600).
    if isinstance(data.get('name'), str) and data['name'].strip():
        new_name = title_case(clean_str(data['name'], EV_NAME_MAX))
        # D78-1919: a name with no letter or digit in any script ('!!!',
        # '- - -') is refused here as at the create door (has_word).
        if len(new_name) < 3 or not has_word(new_name):
            return jsonify({'success': False, 'error': 'Give the event a name (3 characters or more).'}), 400   # D78-1929
        patch['name'] = new_name
    for f in ('start', 'end'):
        if isinstance(data.get(f), str):
            raw = clean_str(data[f], 25)
            v = _iso_date(raw)
            if f == 'start' and not raw:
                # D78-1918: only the end may be cleared. An empty start
                # was stored, and the event then vanished from the Events
                # page, the calendar and the feed while it stayed live.
                # Same words as the create door.
                return jsonify({'success': False, 'error': 'Pick a start date for the event.'}), 400
            if raw and not v:
                # D78-381: the person reads this inside the Edit the event
                # form, so it says what to do, not the field name and the
                # storage format. Same words as the create door.
                return _bad_date(f)
            if chicago_gap_error(v):
                return jsonify({'success': False, 'error': chicago_gap_error(v)}), 400   # D78-886
            patch[f] = v
    if isinstance(data.get('location'), str):
        patch['location'] = clean_str(data['location'], EV_LOCATION_MAX)
    if isinstance(data.get('description'), str):
        patch['description'] = clean_str(data['description'], EV_DESCRIPTION_MAX)
    # CAL-FORMS (D42-27): the invite's choices change where they were made,
    # under the create door's own reading: the two flags as create stores
    # them, the room through _room_of (refused in words when it is not one of
    # the rooms), each left as it is when the edit does not name it.
    for f in ('in_person', 'zoom'):
        if f in data and data.get(f) is not None:
            patch[f] = bool(data.get(f))
    if data.get('room') is not None:
        room, bad_room = _room_of(data.get('room'))
        if bad_room:
            return bad_room
        patch['room'] = room
    # CAL-FORMS: the corner's group moves only under the create door's checks
    # (who may put a corner in that group, and the group is real and live),
    # and only while the corner holds no post (_corner_holds_posts: a move
    # would show those posts to people they were not written for, or take
    # them from people who saw them). A group_id equal to the stored one is
    # no change, so the form sending every field never trips the rule.
    if data.get('group_id') is not None:
        new_gid = clean_str(data.get('group_id'), 80).lower()
        if new_gid != (ev.get('group_id') or '').lower():
            g_refusal = _group_choice_refusal(new_gid)
            if g_refusal:
                return g_refusal
            if _corner_holds_posts(eid, ev):
                return jsonify({'success': False,
                                'error': 'Its corner already holds posts, so the group it belongs to stays as it is.'}), 409
            patch['group_id'] = new_gid
    if not patch:
        return jsonify({'success': False, 'error': 'There is nothing to change.'}), 400   # D78-1929
    # D78-389: the wall compares what the event will actually hold, so a
    # patch that moves only one end is judged against the stored other.
    if _ends_before_start(patch.get('start', ev.get('start') or ''), patch.get('end', ev.get('end') or '')):
        return _ends_before_start_error()
    # D79-37: which details the edit really changes. The Edit the event form
    # sends every field each time, so a field counts only when its value
    # differs from what is stored. CAL-FORMS: the invite's choices and the
    # corner's group count the same way, so the invite follows them too.
    changed = [f for f in ('name', 'start', 'end', 'location', 'description', 'room', 'group_id')
               if f in patch and (patch[f] or '') != (ev.get(f) or '')]
    changed += [f for f in ('in_person', 'zoom') if f in patch and bool(patch[f]) != bool(ev.get(f))]
    # D79-13: a new name may put the event in another recurring gathering.
    if 'name' in patch:
        patch['series_key'] = series_key_for(patch['name'])
    patch['updated_at'] = _now()
    patch['updated_by'] = _email()
    ref.update(patch)
    out = ref.get().to_dict() or {}
    out['id'] = eid
    # D79-37 and D79-05 (the two-way law, the half that sends): the Google
    # invite follows the edit. A live event whose details changed hands its
    # new state to connectors.calendar_event_update, which patches the
    # invite that went out (or books it now, when it never went out) and
    # answers the status to keep. Best-effort after the write: the edit is
    # already saved and never fails on the calendar side (D7-21), and a
    # cancelled event's invite is left as its cancel left it. CAL-FORMS: an
    # invite booked anew (it never went out, or its corner moved to another
    # group, now or in an edit Google did not hear) is handed the members of
    # the group it is for.
    upd = _deps.get('calendar_event_update')
    if upd and changed and (out.get('status') or 'active') == 'active':
        try:
            c0 = out.get('calendar') if isinstance(out.get('calendar'), dict) else {}
            books = not c0.get('google_event_id') or 'group_id' in changed or c0.get('rebook')
            cal = upd(out, changed=changed, member_emails=_group_member_emails(out.get('group_id')) if books else None)
        except Exception as e:
            _log(f'[EVENTS] calendar update failed, edit kept: {e}')
            cal = dict(out.get('calendar') or {}) if isinstance(out.get('calendar'), dict) else {}
            cal['status'] = 'update failed: the calendar step hit an error (see the server log)'
        if isinstance(cal, dict):
            try:
                ref.update({'calendar': cal})
                out['calendar'] = cal
            except Exception as e:
                _log(f'[EVENTS] storing the calendar status failed (non-fatal): {e}')
    # D79-13: the photo folder follows the edit (the app-to-Drive half of the
    # two-way law). A name that lands in another gathering moves the folder
    # under that gathering's series folder; a new start day renames it to the
    # new date; a new name in the same gathering rewrites only the folder's
    # description (a name an admin gave the folder in Drive is kept). Every
    # step is best-effort after the saved edit (D7-21).
    moved_day = 'start' in changed and (patch['start'] or '')[:10] != (ev.get('start') or '')[:10]
    if 'name' in changed:
        if (ev.get('series_key') or series_key_for(ev.get('name'))) != out.get('series_key'):
            _drive_step('move the folder', dict(out), 'move_occurrence')
        elif not moved_day:
            _drive_step('describe the folder', dict(out), _describe_folder)
    if moved_day:
        _drive_step('rename the folder', dict(out), 'rename_occurrence')
        _photos_moved(eid)   # adding may open or close with the new day
    if g_mod:
        # D78-1930: the trail names the event the way people do, and keeps
        # its id in its own field, like the create and cancel rows.
        g_mod.log_action('platform', 'event_edited', out.get('name') or eid,
                         ', '.join(sorted(k for k in patch.keys() if k != 'series_key')), target_id=eid)   # D79-13: the derived key is not an edit
    # D79-37: the answer is the event as every other door paints it
    # (_fmt), so the invite's state arrives as a sentence (status_text)
    # beside the saved details, exactly as the create door answers.
    return jsonify({'success': True, 'event': _fmt(out, _email())})


@events_bp.route('/api/milestones/<mid>', methods=['PATCH'])
def edit_milestone(mid):
    """D42-27: milestones edit in place too (platform admins)."""
    if not _db():
        return _no_db()
    if not _admin():
        return _milestone_admin_error()   # D78-1929
    ref = _db().collection(MILESTONES).document(mid)
    if not ref.get().exists:
        return jsonify({'success': False, 'error': 'That milestone was not found.'}), 404   # D78-1929
    data = request.get_json(silent=True) or {}
    _rules = house_rules_refusal([('title', data.get('title')), ('title', data.get('name')),
                                  ('description', data.get('description'))])   # D78-2107
    if _rules:
        return jsonify({'success': False, 'error': _rules}), 400
    patch = {}
    # D78-074/D78-075: a milestone's label is stored under 'title'
    # (create_milestone writes it, every reader reads it). 'name' stays
    # accepted as an alias for older callers, but the write always lands
    # on 'title' - patching a field nothing reads was a silent no-op.
    label = data.get('title') if isinstance(data.get('title'), str) and data['title'].strip() else data.get('name')
    if isinstance(label, str) and label.strip():
        title = title_case(clean_str(label, 120))
        # D78-1923: a title with no letter or digit ('!!!') is refused at
        # both milestone doors, as at the event doors; it minted a bare '#'
        # tag no post could ever match.
        if len(title) < 3 or not has_word(title):
            return jsonify({'success': False, 'error': 'Give the milestone a title (3 characters or more).'}), 400   # D78-1929
        patch['title'] = title
    if isinstance(data.get('description'), str):
        patch['description'] = clean_str(data.get('description'), 600)
    if data.get('month') is not None:
        mo = as_int(data.get('month'))
        if not 1 <= mo <= 12:
            return jsonify({'success': False, 'error': 'The month is 1 to 12.'}), 400   # D78-362
        patch['month'] = mo
    if data.get('day') is not None:
        dy = as_int(data.get('day'))
        if not 1 <= dy <= 31:
            return jsonify({'success': False, 'error': 'The day is 1 to 31.'}), 400   # D78-362
        patch['day'] = dy
    if data.get('year') is not None:
        year, bad_year = _milestone_year(data.get('year'))   # D78-1922
        if bad_year:
            return bad_year
        patch['year'] = year
    if not patch:
        return jsonify({'success': False, 'error': 'There is nothing to change.'}), 400   # D78-1929
    # D78-1023: the month and the day are judged as the pair the milestone
    # will actually hold, so moving only one of them cannot make 30 February.
    if 'month' in patch or 'day' in patch:
        stored = ref.get().to_dict() or {}
        if not _real_month_day(patch.get('month', stored.get('month')), patch.get('day', stored.get('day'))):
            return _no_such_day_error()
    ref.update(patch)
    g_aud = _deps.get('groups')
    out = ref.get().to_dict() or {}
    if g_aud:
        # D78-130: the trail names the milestone, not its id.
        g_aud.log_action('platform', 'milestone_edited', out.get('title') or mid,
                         ', '.join(sorted(patch.keys())), target_id=mid)
    out['id'] = mid
    return jsonify({'success': True, 'milestone': out})


# ---------------------------------------------------------------- reminders ----

@events_bp.route('/api/events/<eid>/media', methods=['POST'])
def event_media(eid):
    """D38 (required): events wear a photo and a cover like groups do -
    {photo_url?, cover_url?, cover_focus?}, changeable by platform admins or the
    owning group's admins; '' clears one. RC-A4 (requirements of 2026-10-16, 2.4): cover_focus is
    where the picture sits in the band, 0 its top to 100 its foot; a different
    cover starts centred, and a request naming both keeps the place it names.
    cover_focus_for names the picture placed: when it is no longer the cover the
    request answers 409, and the place it already has is no change (400), as on
    a group."""
    if not _db():
        return _no_db()
    ref = _db().collection(EVENTS).document(eid)
    snap = ref.get()
    if not snap.exists:
        return jsonify({'success': False, 'error': 'That event was not found.'}), 404   # D78-1929
    ev = snap.to_dict() or {}
    gmod = _deps.get('groups')
    # D78-010 sweep: art on a GROUP's event is for its own admins and true
    # admins; on a company event the organizing hat stays enough.
    allowed = _true_admin() if ev.get('group_id') else _admin()
    if not allowed and gmod and ev.get('group_id'):
        g = gmod.enrich(gmod._load_group(ev['group_id']) or {}, gmod._employees(), _email())
        allowed = _email() in (g.get('admins') or [])
    if not allowed:
        return jsonify({'success': False, 'error': 'Only platform admins or the group\'s admins can change this event\'s photo and cover.'}), 403   # D78-1929
    if (ev.get('status') or 'active') != 'active':
        return _cancelled_event_error()   # D78-2100
    data = request.get_json(silent=True) or {}
    patch = {}
    for key in ('photo_url', 'cover_url'):
        if key in data:
            u = data.get(key)
            if u in ('', None):
                patch[key] = None
            elif media_url_ok(u):   # D78-385: one home for the pipeline rule
                patch[key] = u.strip()
            else:
                return jsonify({'success': False, 'error': 'That image did not come through an upload here. Upload it again.'}), 400   # D78-1929, D78-2092: the groups door's words, no pipeline
    if 'cover_url' in patch and (patch['cover_url'] or '') != (ev.get('cover_url') or ''):
        patch['cover_focus'] = 50
    if 'cover_focus' in data:
        focus = clean_cover_focus(data.get('cover_focus'))
        if focus is None:
            return jsonify({'success': False, 'error': COVER_FOCUS_REFUSAL}), 400
        named = data.get('cover_focus_for')
        if 'cover_url' not in patch and isinstance(named, str) and named.strip() != (ev.get('cover_url') or ''):
            return jsonify({'success': False, 'error': COVER_CHANGED_REFUSAL}), 409
        if not patch.get('cover_url', ev.get('cover_url')):
            return jsonify({'success': False, 'error': 'This event has no cover photo to place.'}), 400
        # the group route's rule: the place it already has is no change (both answer 400 with nothing else to write)
        was = ev.get('cover_focus')
        was = was if isinstance(was, int) and not isinstance(was, bool) and 0 <= was <= 100 else 50
        if 'cover_url' in patch or focus != was:
            patch['cover_focus'] = focus
    if not patch:
        return jsonify({'success': False, 'error': 'There is nothing to change.'}), 400   # D78-1929
    # D84 FC-1 (the D84-B1 security review, F11): a new photo or cover waits for its setter's answer to Photos of you
    from backend import faces as _faces_mod
    _fw = _faces_mod.wall(_email(), [patch[k] for k in ('photo_url', 'cover_url') if patch.get(k) and patch[k] != (ev.get(k) or '')])
    if _fw:
        return _fw
    ref.update(patch)
    if gmod:
        # D78-1930: named by the event's name, its id kept beside it.
        gmod.log_action('platform', 'event_art_changed', ev.get('name') or eid, ' '.join(k for k in patch if k != 'cover_focus') or 'cover position', target_id=eid)
    return jsonify({'success': True})


def _ack_key(email):
    """D78-386: the acks map is keyed by a hex digest of the address, the way
    a photo's media key already is - never by the address itself. The store
    reads every update() key as a FIELD PATH, and an unquoted segment holding
    '@' or '-' (every roster address, and every hyphenated surname) raises
    before the write ever lands, so acknowledging answered 500 on the real
    store while the local stand-in swallowed it. The address rides in the
    value instead."""
    return hashlib.sha1((email or '').encode('utf-8')).hexdigest()[:16]


def _ack_emails(acks):
    """Every address that has acknowledged. A row written before D78-386 is
    keyed by the mangled address and holds a bare timestamp; both shapes
    read the same here."""
    out = []
    for k, v in (acks or {}).items():
        if isinstance(v, dict) and v.get('email'):
            out.append(str(v['email']).strip().lower())
        else:
            out.append(str(k).replace('_', '.').strip().lower())
    return out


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
        return jsonify({'success': False, 'error': 'That reminder was not found.'}), 404   # D78-1929
    d = snap.to_dict() or {}
    if not d.get('ack_requested'):
        return jsonify({'success': False, 'error': 'This reminder does not ask for acknowledgements.'}), 400   # D78-1929
    # The audience wall (D30-R2): only someone the reminder was aimed at can
    # acknowledge it, so the sender's who-acknowledged view never shows a
    # stranger. Same audience rules as list_reminders.
    aud = d.get('audience') or {}
    kind, ids = aud.get('type', 'all'), aud.get('ids') or []
    # D78-010 class: a group-aimed reminder is members-only sight, so the
    # audience wall admits members and true admins, never the leader hat.
    if kind == 'group' and not (set(ids) & _my_groups()) and not _true_admin():
        return jsonify({'success': False, 'error': 'That reminder was not found.'}), 404
    # D78-1921: a reminder aimed at named people is acknowledged by those
    # people only. Every platform admin (the leader hat) used to pass here
    # while the list hid the reminder from them, so the sender's receipt
    # strip could name a stranger. The same wall list_reminders applies.
    if kind == 'people' and email not in ids:
        return jsonify({'success': False, 'error': 'That reminder was not found.'}), 404
    acks = d.get('acks') or {}
    key = _ack_key(email)   # D78-386: a digest, never the address itself
    if key not in acks and email not in _ack_emails(acks):
        # Dotted single-key write (D30-R2): concurrent acknowledgers merge
        # instead of clobbering each other's stamps.
        ref.update({f'acks.{key}': {'email': email, 'at': _now()}})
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
    # D34-10 (required): `?event=<id>` narrows to that event's reminders, so a
    # reminder also lives in the corner it was meant for.
    event = (request.args.get('event') or '').strip()
    mine = _my_groups()
    # D78-1931: the ?group= wall is judged once, before any reminder is
    # read. Inside the loop it answered 200 with an empty list to an
    # outsider whenever no reminder existed yet, and 403 otherwise.
    # D30-R1 F6: the viewer must BELONG to the asked-for group (or be an
    # editor) - group-audience reminders are members-only, same wall as the
    # group's posts and corner (D78-010 class: members-only sight).
    if group and group not in mine and not _true_admin():
        return jsonify({'success': False, 'error': "Only the group's members can see its reminders."}), 403   # D78-1929
    out = []
    _ev_dates = {}
    _ev_cancelled = {}
    _ev_start = {}
    for snap in _db().collection(REMINDERS).stream():
        d = snap.to_dict() or {}
        d['id'] = snap.id
        if event and d.get('event_id') != event:
            continue
        aud = d.get('audience') or {}
        kind, ids = aud.get('type', 'all'), aud.get('ids') or []
        if group:
            # The membership wall above has already been passed (D78-1931).
            if not (kind == 'group' and group in ids):
                continue
        else:
            # D78-393: the person who SENT a reminder always sees it, even
            # when it went to a group they are not in - the acknowledgement
            # receipt and the Remove door live nowhere else. The
            # members-only wall for everyone else is untouched, and the
            # `?group=` branch above keeps D30-R1 F6 exactly as it was.
            mine_own = (d.get('created_by') or '').strip().lower() == viewer
            if not mine_own:
                if kind == 'group' and not (set(ids) & mine):
                    continue
                if kind == 'people' and viewer not in ids:
                    continue
        if d.get('expires') and d['expires'] < _now()[:10]:
            continue
        # D34-10 (required): a reminder tied to an event retires on its own
        # once the event's date has been surpassed.
        if d.get('event_id'):
            eid2 = d['event_id']
            if eid2 not in _ev_dates:
                esnap = _db().collection(EVENTS).document(eid2).get()
                ed = (esnap.to_dict() or {}) if esnap.exists else {}
                _ev_dates[eid2] = (ed.get('end') or ed.get('start') or '')[:10]
                _ev_cancelled[eid2] = ed.get('status') == 'cancelled'
                _ev_start[eid2] = ed.get('start') or ''
            if _ev_dates[eid2] and _ev_dates[eid2] < _now()[:10]:
                continue
            # D78-1027: a reminder for an event that was called off says so.
            if _ev_cancelled.get(eid2):
                d['event_cancelled'] = True
            # RC-A4 (BUILD-SPEC a4 2.3): the event's own start (the Chicago
            # wall date, with its time when it has one), so the reminder's
            # date tile reads the day it happens from the event already read
            # here, never from a second request.
            d['event_start'] = _ev_start.get(eid2) or ''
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
        return jsonify({'success': False, 'error': 'Only platform admins can send reminders.'}), 403   # D78-1929
    data = request.get_json(silent=True) or {}
    title = clean_str(data.get('title'), 120)
    if len(title) < 3:
        return jsonify({'success': False, 'error': 'Give the reminder a title (3 characters or more).'}), 400   # D78-1929
    _rules = house_rules_refusal([('title', title), ('message', data.get('body'))])   # D78-2107
    if _rules:
        return jsonify({'success': False, 'error': _rules}), 400
    aud = data.get('audience') if isinstance(data.get('audience'), dict) else {'type': 'all'}
    kind = aud.get('type') if aud.get('type') in ('all', 'group', 'people') else 'all'
    ids = [i.strip().lower() for i in (aud.get('ids') or []) if isinstance(i, str)][:100] if kind != 'all' else []
    if kind != 'all' and not ids:
        return jsonify({'success': False, 'error': 'Pick at least one group or person.'}), 400   # D78-1929
    # D78-385: a reminder aimed at an address nobody holds, or at a group
    # that does not exist, reaches no one - and the sender was told it went
    # out. The audience is checked against the roster and the group list,
    # and the refusal names who fell out.
    aud_docs = {}
    if kind == 'people':
        roster = set((e.get('email') or '').strip().lower() for e in _deps['list_employees']() if e.get('active') is not False)
        dropped = [i for i in ids if i not in roster]
        if dropped:
            return jsonify({'success': False, 'error': 'Pick people on the roster. Nobody here goes by ' + ', '.join(dropped[:5]) + '.'}), 400
    elif kind == 'group':
        g_look = _deps.get('groups')
        dropped = []
        for i in ids:
            g_doc = g_look._load_group(i) if g_look else None
            if not (g_doc and (g_doc.get('status') or 'active') == 'active'):
                dropped.append(i)
            else:
                aud_docs[i] = g_doc   # D78-1925: read once, reused for the recipients
        if dropped:
            return jsonify({'success': False, 'error': 'Pick groups that exist. There is no group called ' + ', '.join(dropped[:5]) + '.'}), 400
    if kind == 'group' and not _true_admin():
        # D78-010 sweep: writing INTO a group's rail follows membership - a
        # leader aims a reminder only at the groups they are actually in.
        mine_r = _my_groups()
        if any(i not in mine_r for i in ids):
            return jsonify({'success': False, 'error': 'You can aim a reminder only at the groups you are in.'}), 403
    event_id = clean_str(data.get('event_id'), 60)
    ev = None
    if event_id:
        snap = _db().collection(EVENTS).document(event_id).get()
        if not snap.exists:
            return jsonify({'success': False, 'error': 'That event does not exist.'}), 400   # D78-1929
        ev = snap.to_dict() or {}
        # D78-1105: GET /api/reminders retires a reminder the moment its
        # event's day has passed (D34-10), so one tied to a past event was
        # answered 'sent' and then shown to nobody. It is refused here with
        # the reason, on the same Chicago day the list reads.
        if ((ev.get('end') or ev.get('start') or '')[:10] or '9999') < _now()[:10]:
            return jsonify({'success': False, 'error': 'That event has already happened, so a reminder about it would never be seen. Pick an event that is still ahead.'}), 400
    expires = _iso_date(data.get('expires'))[:10]
    if clean_str(data.get('expires'), 25) and not expires:
        return jsonify({'success': False, 'error': 'Show until needs a real date.'}), 400
    if expires and expires < _now()[:10]:
        # D78-1105: the same retirement rule for a Show until day in the past.
        return jsonify({'success': False, 'error': 'Show until has to be today or later.'}), 400
    image = clean_str(data.get('image'), 2000)
    # D78-385: an outside link used to vanish with a 200, and the sender
    # believed the picture went out with the reminder. It is refused here,
    # in the same words the event and group art doors already use.
    if image and not media_url_ok(image):
        return jsonify({'success': False, 'error': 'That image did not come through an upload here. Upload it again.'}), 400   # D78-1929, D78-2092: the groups door's words, no pipeline
    if image:   # D84 FC-1 (the D84-B1 security review, F11): a reminder's picture waits for Photos of you
        from backend import faces as _faces_mod
        _fw = _faces_mod.wall(_email(), [image])
        if _fw:
            return _fw
    doc = {
        'title': title, 'tag': tag_for(title), 'body': clean_str(data.get('body'), 1500), 'image': image,
        'event_id': event_id, 'event_name': (ev or {}).get('name', ''),
        'audience': {'type': kind, 'ids': ids}, 'expires': expires,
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
                roster = set((e.get('email') or '').lower() for e in _deps['list_employees']()
                             if e.get('email') and e.get('active') is not False)
                if kind == 'all':
                    recipients = roster
                else:
                    # D78-1925: the members are read from each group once
                    # (the documents the audience check above already
                    # loaded), the way create_event reads its invitees. The
                    # old loop asked the groups collection once for every
                    # person on the roster (64 reads for one send). Only
                    # active roster addresses are told, as before.
                    g = _deps.get('groups')
                    members = set()
                    if g:
                        employees = g._employees()
                        for g_doc in aud_docs.values():
                            members |= set(m.lower() for m in (g.enrich(g_doc, employees, _email()).get('members') or [])
                                           if isinstance(m, str) and m)
                    recipients = roster & members
            for em in list(recipients)[:400]:
                notify(em, 'reminder', f'Reminder: {title}' + (f' ({doc["event_name"]})' if doc['event_name'] else ''), None,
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
        return jsonify({'success': False, 'error': 'Only platform admins can remove reminders.'}), 403   # D78-1929
    ref = _db().collection(REMINDERS).document(rid)
    snap = ref.get()
    if not snap.exists:
        return jsonify({'success': False, 'error': 'That reminder was not found.'}), 404   # D78-1929
    # D78-1920: removing a reminder follows the same walls as seeing it. A
    # title-leader (the organizing hat) used to remove a group's reminder
    # for the whole group while being unable to see it or acknowledge it.
    # The sender, a true admin, a member of one of its groups, or someone
    # it names may remove it; a reminder to everyone stays with every
    # platform admin.
    d = snap.to_dict() or {}
    aud = d.get('audience') or {}
    kind, ids = aud.get('type', 'all'), aud.get('ids') or []
    sender = (d.get('created_by') or '').strip().lower() == _email()
    if kind == 'group' and not (sender or _true_admin() or (set(ids) & _my_groups())):
        return jsonify({'success': False, 'error': 'You can remove only the reminders of the groups you are in.'}), 403
    if kind == 'people' and not (sender or _true_admin() or _email() in ids):
        return jsonify({'success': False, 'error': 'You can remove only the reminders you sent or that were sent to you.'}), 403
    ref.delete()
    return jsonify({'success': True})


# --------------------------------------------------------------- milestones ----

@events_bp.route('/api/milestones', methods=['POST'])
def create_milestone():
    """Platform admins: {title, month, day, year, description}."""
    if not _db():
        return _no_db()
    if not _admin():
        return _milestone_admin_error()   # D78-1929
    data = request.get_json(silent=True) or {}
    title = title_case(clean_str(data.get('title'), 120))
    # every milestone is a corner with its own #tag (D6-29)
    month, day = as_int(data.get('month'), 1, 12), as_int(data.get('day'), 1, 31)
    if not month or not day:
        return jsonify({'success': False, 'error': 'Give the milestone a title, a month and a day.'}), 400
    # D78-1923: a title with no letter or digit is refused, as at the event
    # doors, in the same words as the milestone pencil.
    if len(title) < 3 or not has_word(title):
        return jsonify({'success': False, 'error': 'Give the milestone a title (3 characters or more).'}), 400
    _rules = house_rules_refusal([('title', title), ('description', data.get('description'))])   # D78-2107
    if _rules:
        return jsonify({'success': False, 'error': _rules}), 400
    if not _real_month_day(month, day):
        return _no_such_day_error()   # D78-1023
    year, bad_year = _milestone_year(data.get('year'))   # D78-1922: refused, never quietly dropped
    if bad_year:
        return bad_year
    doc = {'title': title, 'month': month, 'day': day, 'year': year,
           'description': clean_str(data.get('description'), 600), 'created_by': _email(), 'created_at': _now()}
    _, ref = _db().collection(MILESTONES).add(doc)
    doc['id'] = ref.id
    return jsonify({'success': True, 'milestone': doc})


@events_bp.route('/api/milestones/<mid>', methods=['DELETE'])
def delete_milestone(mid):
    if not _db():
        return _no_db()
    if not _admin():
        return _milestone_admin_error()   # D78-1929
    ref = _db().collection(MILESTONES).document(mid)
    if not ref.get().exists:
        return jsonify({'success': False, 'error': 'That milestone was not found.'}), 404   # D78-1929
    ref.delete()
    return jsonify({'success': True})


def milestones_today(today):
    """For the seeder: milestones falling on `today` (a date)."""
    if not _db():
        return []
    out = []
    for snap in _db().collection(MILESTONES).stream():
        d = snap.to_dict() or {}
        # D78-124: an annual date lands on
        # its nearest real day, so a 29 February milestone is marked on
        # 28 February in a common year instead of skipping three years.
        occ = annual_date(today.year, as_int(d.get('month')), as_int(d.get('day')))
        if occ and occ.month == today.month and occ.day == today.day:
            d['id'] = snap.id
            out.append(d)
    return out
